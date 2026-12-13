"""FAL for Hermes: scoped settings, mandatory filtering, chat cost consent."""
import json
from .image_source import source,guide,native,image_request
from collections import OrderedDict
from threading import RLock
from pathlib import Path
from agent.image_gen_provider import ImageGenProvider
from agent.secret_scope import get_secret
from .core import Client, Engine, Journal, MODEL, failure, SafeError
from .catalog import MODEL_CATALOG, DEFAULT_SETTINGS, normalize_settings
from .settings import Preferences, canonical_session
from .discovery import Discovery
from .quotes import preview_quote
from .references import prepare_references
from .metadata import live_controls


def key_available():
    try:
        return bool((get_secret('FAL_KEY') or '').strip())
    except Exception:
        return False


def data_directory():
    from hermes_constants import get_hermes_home
    return get_hermes_home() / 'plugin-data' / 'fal-safe'


def catalog_service():
    # Resolve a profile-scoped credential before the discovery worker pool starts.
    key=get_secret('FAL_KEY') or ''
    return Discovery(data_directory(), lambda:key,
        previewer=lambda model:preview_quote(data_directory(),{**DEFAULT_SETTINGS,'model':model,
            'quality':'fast','resolution':'auto','num_images':1},key))


def price_preview(settings):
    return preview_quote(data_directory(),settings,get_secret('FAL_KEY') or '')


def chat_identity():
    from approval.context import get_current_session_key
    return canonical_session(get_current_session_key())


def interactive_chat_allowed():
    # A saved chat grant must never become authorization for cron or autonomous wake-ups.
    try:
        from approval import context
        return not (context._no_user_can_answer() or context._is_unattended_turn_approval_context())
    except Exception:
        return False


def make_engine(session=None):
    from approval.prompt import request_elicitation_consent
    def consent(notice):
        return request_elicitation_consent(notice, 'Расходы FAL в этом чате',
            title='Разрешить генерацию с этими параметрами?', surface='fal-safe-cost', remember_key=None)
    return Engine(Client(get_secret('FAL_KEY') or ''), Journal(data_directory()),
                  consent, session or chat_identity())


class FalSafeProvider(ImageGenProvider):
    @property
    def name(self):
        return 'fal-safe'
    @property
    def display_name(self):
        return 'FAL'
    def is_available(self):
        return key_available()
    def list_models(self):
        return MODEL_CATALOG
    def capabilities(self):
        return {'modalities': ['text'], 'max_reference_images': 0, 'supports_upscale': False}
    def generate(self, prompt, aspect_ratio=None, **kwargs):
        if not interactive_chat_allowed():
            return failure('interactive_chat_required', inference_submitted=False)
        if not self.is_available():
            return failure('missing_FAL_KEY', inference_submitted=False)
        session=chat_identity()
        if source(data_directory(),session)!='fal':
            return failure('fal_disabled_for_chat',inference_submitted=False)
        if kwargs.get('reference_image_urls') or kwargs.get('image_url') or kwargs.get('upscale'):
            return failure('use_fal_safe_generate_with_saved_settings',inference_submitted=False)
        settings=self.preferences().effective(session)
        if aspect_ratio and aspect_ratio!=settings['aspect_ratio']:
            return failure('chat_settings_mismatch',inference_submitted=False)
        from approval.context import _approval_tool_call_id
        return make_engine(session).generate(prompt,settings=settings,request_token=_approval_tool_call_id.get() or None)


def register(ctx):
    provider=FalSafeProvider()
    ctx.register_skill('fal-images', Path(__file__).parent / 'skills' / 'fal-images' / 'SKILL.md',
                       description='Создание изображений FAL с настройками текущего чата.')
    def preferences():
        return Preferences(data_directory(), ctx, Journal(data_directory()), key_available)

    provider.preferences=preferences
    ctx.register_image_gen_provider(provider)
    turns=OrderedDict()
    lock=RLock()
    def turn_key(session_id, turn_id, task_id):
        # Turn identifiers may be reused by independent chat sessions.
        return (session_id, turn_id or task_id or session_id)

    def before(user_message='',session_id='',turn_id='',task_id='',**kw):
        ident=turn_key(session_id, turn_id, task_id)
        with lock:
            turns.pop(ident,None)
        import re
        video = isinstance(user_message, str) and re.search(
            r'(?i)^(?:пожалуйста[, ]+|please )?(?:создай|сгенерируй|сделай|generate|create|make)\s+(?:a |an |короткое |short )?(?:видео|ролик|video)\b',
            user_message.strip())
        if not video and not image_request(user_message):return
        try:sid=chat_identity()
        except Exception:sid=session_id
        mode=source(data_directory(),sid)
        if video:
            if mode != 'fal':
                return {'context':'FAL video is off. Ask the user to enable FAL in this chat. No paid fallback.'}
            mode='video'
        with lock:
            turns[ident]=mode
            if len(turns)>512:turns.popitem(last=False)
        return guide(mode)

    def guard(tool_name='',session_id='',turn_id='',task_id='',**kw):
        with lock:mode=turns.get(turn_key(session_id, turn_id, task_id))
        if not mode:return
        target='chat_image_generate' if mode=='chat' else 'fal_safe_generate'
        if tool_name in (target,'clarify','vision_analyze','fal_safe_status','tool_search','tool_describe'):return
        if tool_name=='tool_call':
            args=kw.get('args') or {}
            calls=args.get('calls') if isinstance(args,dict) else None
            if isinstance(calls,list) and len(calls)==1 and isinstance(calls[0],dict) and calls[0].get('name')==target:return
        if tool_name:
            return dict(action='block',message=guide(mode)['context'])

    def image_tools(request,session_id='',turn_id='',task_id='',**kw):
        with lock:mode=turns.get(turn_key(session_id, turn_id, task_id))
        if not mode or not isinstance(request.get('tools'),list):return
        target='chat_image_generate' if mode=='chat' else 'fal_safe_generate'
        allowed={target,'clarify','vision_analyze','fal_safe_status'}
        tools=[tool for tool in request['tools'] if isinstance(tool,dict) and
               (tool.get('name') or (tool.get('function') or {}).get('name')) in allowed]
        if not any((t.get('name') or (t.get('function') or {}).get('name'))==target for t in tools):
            tools.extend(t for t in request['tools'] if isinstance(t,dict) and
                (t.get('name') or (t.get('function') or {}).get('name')) in {'tool_search','tool_describe','tool_call'})
        return {'request':dict(request,tools=tools),'source':'fal-safe','reason':'chat image source'}
    ctx.register_middleware('llm_request',image_tools)
    ctx.register_hook('pre_llm_call',before)
    ctx.register_hook('pre_tool_call',guard)

    def via_chat(args,**kw):
        if not interactive_chat_allowed() or source(data_directory(),chat_identity())!='chat':
            return json.dumps(failure('chat_image_mode_required',inference_submitted=False))
        from agent.image_gen_registry import get_provider,list_providers,get_active_provider
        try:
            return json.dumps(native(args,get_provider,list_providers,getattr(get_active_provider(),'name',None)),ensure_ascii=False)
        except Exception:return json.dumps(failure('chat_image_unknown_do_not_retry'))

    description='Create one image via the available Hermes image provider in chat mode. ChatGPT preferred. Include typography in the prompt. No FAL fallback. References must be explicit user image attachments.'
    ctx.register_tool(name='chat_image_generate',toolset='fal_safe',handler=via_chat,description=description,
        schema={'name':'chat_image_generate','description':description,'parameters':{'type':'object','additionalProperties':False,
        'properties':{'prompt':{'type':'string'},'aspect_ratio':{'type':'string','enum':['square','portrait','landscape']},
        'reference_images':{'type':'array','maxItems':16,'items':{'type':'string'}}},'required':['prompt']}})

    def generate(args, **kwargs):
        if not interactive_chat_allowed():
            return json.dumps(failure('interactive_chat_required', inference_submitted=False))
        if not key_available():
            return json.dumps(failure('missing_FAL_KEY', inference_submitted=False))
        session = chat_identity()
        if source(data_directory(),session)!='fal':
            return json.dumps(failure('fal_disabled_for_chat',inference_submitted=False))
        settings = preferences().effective(session)
        try:
            from approval.context import _approval_tool_call_id
            request_token = _approval_tool_call_id.get() or None
        except (ImportError, AttributeError):
            request_token = None
        if args.get('media', 'image') == 'video':
            if set(args) - {'prompt', 'media'}:
                return json.dumps(failure('video_text_only', inference_submitted=False))
            return json.dumps(make_engine(session).video(args.get('prompt'), settings['max_estimate_usd'], request_token))
        if args.get('media', 'image') != 'image':
            return json.dumps(failure('invalid_media', inference_submitted=False))
        extra={}
        if args.get('reference_images') or args.get('mask_image'):
            try:
                images, mask = prepare_references(args.get('reference_images'),args.get('mask_image'),task_id=kwargs.get('task_id'))
                extra={'images':images,'mask':mask}
            except Exception:
                return json.dumps(failure('reference_image_unavailable_or_unsafe',inference_submitted=False))
        result = make_engine(session).generate(args.get('prompt'), settings=settings, request_token=request_token,
                                               requested_resolution=args.get('requested_resolution'), **extra)
        if result.get('error_type')=='estimate_http_413':
            result['display_hint']=('FAL rejected the price estimate before inference. Do not retry or remove references. '
                                    'Ask for smaller JPEG attachments or suggest switching to ChatGPT in the FAL panel. '
                                    'Do not claim a verified billing outcome.')
        if result.get('success'):
            result['display_hint'] = 'Display only the generated images. Do not append request IDs, safety flags, dimensions or diagnostic captions unless asked. Do not claim a visual inspection you did not perform.'
            if result.get('size_matches_request') is False:
                result['display_hint']='Show the image and clearly explain that FAL returned a different pixel size than requested. Do not retry automatically.'
        return json.dumps(result, ensure_ascii=False)

    ctx.register_tool(name='fal_safe_generate', toolset='fal_safe', handler=generate, requires_env=['FAL_KEY'],
        description='Create a short Wan video from text or FAL images using saved chat settings, mandatory safety and chat cost consent.', emoji='🎨',
        schema={'name': 'fal_safe_generate',
                'description': 'For explicit video requests use media=video with prompt only. Otherwise generate or edit images using saved FAL settings for THIS chat. Include reference_images ONLY from images explicitly attached/identified by the user for this request. Safety always ON. First use asks for human cost consent; same settings and tariff reuse that chat consent. Model, quality, size, references count or output count changes require confirmation again. No hidden retries: use fal_safe_status. No upscale. Display images without technical captions.',
                'parameters': {'type': 'object', 'properties': {
                    'prompt': {'type': 'string', 'minLength': 1, 'maxLength': 4000},
                    'media': {'type':'string','enum':['image','video'],
                              'description':'Default image. Only for explicit text-to-video requests use video (Wan, 580p, 16:9, 81 frames, prompt only).'},
                    'requested_resolution': {'type': 'integer', 'minimum': 512, 'maximum': 16384,
                        'description': 'Size ONLY when explicitly requested (8K=8192; Nano uses native pixel-area tiers). Never omit or shrink to fit settings. Unsupported sizes stop without payment.'},
                    'reference_images': {'type':'array','maxItems':16,'items':{'type':'string','maxLength':4096},
                        'description':'User-provided image attachment paths or URLs to edit/use as references. Never select unrelated files. Model-specific limits are enforced; images are not truncated.'},
                    'mask_image':{'type':'string','maxLength':4096,'description':'Optional user-provided lossless PNG mask for the first reference, where supported.'}},
                               'required': ['prompt'], 'additionalProperties': False}})

    def status(args, **kwargs):
        if not key_available():
            return json.dumps(failure('missing_FAL_KEY'))
        return json.dumps(make_engine().recover(args.get('job_id'), wait_seconds=0))
    ctx.register_tool(name='fal_safe_status', toolset='fal_safe', handler=status, requires_env=['FAL_KEY'],
        description='Recover an existing FAL job without a new paid request.',
        schema={'name': 'fal_safe_status', 'description': 'Read an existing FAL job; never generates or charges again.',
                'parameters': {'type': 'object', 'properties': {'job_id': {'type': 'string'}},
                               'required': ['job_id'], 'additionalProperties': False}})

    def studio(params, *, session_id, **kwargs):
        from .studio import run
        sid = canonical_session(session_id)
        if source(data_directory(), sid) != 'fal':
            raise ValueError('fal_disabled_for_chat')
        return run(Journal(data_directory()), sid, params, get_secret('FAL_KEY') or '')
    ctx.register_rpc('studio', studio)

    def enrich(snapshot):
        snapshot['image_source']=source(data_directory(),snapshot['session_id'])
        if snapshot['image_source']=='chat':
            snapshot['enabled_ids']=[]
            return snapshot
        try:
            remote=catalog_service().snapshot()
            snapshot['enabled_ids']=remote['enabled_ids']
            snapshot['catalog']=live_controls(snapshot['catalog'],remote)
        except Exception:
            snapshot['enabled_ids']=[]
            snapshot['catalog_error']='catalog_unavailable'
        try:
            snapshot['price_preview']=price_preview(snapshot['settings'])
        except Exception:
            snapshot['price_preview']=None
            snapshot['price_error']='price_preview_unavailable'
        return snapshot
    def get_settings(params, *, session_id, **kwargs):
        return enrich(preferences().snapshot(session_id))
    def set_settings(params, *, session_id, **kwargs):
        if 'image_source' in params:
            mode=params['image_source']
            if mode not in ('chat','fal') or params.get('scope')!='chat':raise ValueError('invalid_image_source')
            pref=preferences()
            if source(data_directory(),session_id)!=mode:
                pref.journal.revoke_consent(canonical_session(session_id))
                source(data_directory(),session_id,mode)
            return enrich(pref.snapshot(session_id))
        return enrich(preferences().set(session_id, params.get('values'), params.get('scope', 'chat')))
    def reset_settings(params, *, session_id, **kwargs):
        return enrich(preferences().reset(session_id))
    def revoke_settings(params, *, session_id, **kwargs):
        return enrich(preferences().revoke(session_id))
    def preview_settings(params, *, session_id, **kwargs):
        canonical_session(session_id)
        if source(data_directory(),session_id)!='fal':
            return {'session_id':session_id,'price_preview':None,'price_error':'fal_disabled_for_chat'}
        values=params.get('values')
        if not isinstance(values,dict):
            raise ValueError('Не выбраны параметры для оценки.')
        settings=normalize_settings({**preferences().effective(session_id),**values})
        try:
            quote=price_preview(settings)
            error=None if quote is not None else 'price_preview_unavailable'
        except SafeError as failure_reason:
            quote=None;error=str(failure_reason)
        except Exception:
            quote=None;error='price_preview_unavailable'
        return {'session_id':session_id,'price_preview':quote,'price_error':error}
    ctx.register_rpc('settings.get', get_settings)
    ctx.register_rpc('settings.set', set_settings)
    ctx.register_rpc('settings.reset', reset_settings)
    ctx.register_rpc('settings.revoke', revoke_settings)
    ctx.register_rpc('settings.preview',preview_settings)
    def billing_configured():
        try:return bool((get_secret('FAL_BILLING_KEY') or '').strip())
        except Exception:return False
    def get_catalog(params,**kwargs):
        result=catalog_service().snapshot(refresh=params.get('refresh') is True)
        result['billing_key_configured']=billing_configured()
        return result
    ctx.register_rpc('catalog.get',get_catalog)
    def set_catalog(params,**kwargs):
        result=catalog_service().set_enabled(params.get('enabled_ids'))
        result['billing_key_configured']=billing_configured()
        return result
    ctx.register_rpc('catalog.set',set_catalog)
    def get_billing(params,*,session_id=None,**kwargs):
        from .billing import BillingClient
        from datetime import datetime,timezone
        import time
        key=get_secret('FAL_BILLING_KEY') or ''
        if not key:
            return {'status':'not_configured','events':[],'currency':'USD','cost_total':None,'billing_key_configured':False}
        journal=Journal(data_directory())
        sid=canonical_session(session_id) if session_id else None
        now=time.time()
        with journal.connect() as db:
            records=[json.loads(row[0]) for row in db.execute('SELECT record FROM jobs')]
        records=[record for record in records if record.get('request_id') and now-30*86400<=record.get('created_at',0)<=now
                 and (sid is None or record.get('session')==sid)]
        records=sorted(records,key=lambda record:record['created_at'],reverse=True)[:50]
        if not records:
            return {'status':'no_requests','events':[],'currency':'USD','cost_total':None,'billing_key_configured':True}
        start=datetime.fromtimestamp(min(record['created_at'] for record in records)-60,timezone.utc)
        result=BillingClient(key).read([record['request_id'] for record in records],start.isoformat(),datetime.fromtimestamp(now,timezone.utc).isoformat())
        result['billing_key_configured']=True
        result['scope']='Только запросы плагина за последние 30 дней, не более 50.'
        return result
    ctx.register_rpc('billing.get',get_billing)
