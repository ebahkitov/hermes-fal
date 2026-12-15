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
        settings=self.preferences().stack(session)[0]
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

    providers=OrderedDict()
    bindings=OrderedDict()
    paired_calls=OrderedDict()
    image_names={'image_generate','image_gen','generate_image','image_generation','chat_image_generate','fal_safe_generate'}
    def cache(mapping,key,value):
        with lock:
            mapping[key]=value
            mapping.move_to_end(key)
            if len(mapping)>512:
                mapping.popitem(last=False)

    def policy(mode):
        if mode=='missing':
            return {'context':'FAL is the only allowed image source. Stop now. Tell the user to open FAL → Ключ и настройки and add FAL_KEY in this profile. Do not request the key in chat, plan, retry or use other tools.'}
        return guide(mode)

    def scope_id(session_id):
        try:
            sid=chat_identity()
        except Exception:
            return session_id
        return session_id if session_id and sid=='default' else sid

    def before(user_message='',session_id='',turn_id='',task_id='',**kw):
        ident=turn_key(session_id,turn_id,task_id)
        with lock:
            turns.pop(ident,None)
            providers.pop(ident,None)
        import re
        video=isinstance(user_message,str) and re.search(
            r'(?i)^(?:пожалуйста[, ]+|please )?(?:создай|сгенерируй|сделай|generate|create|make)\s+(?:a |an |короткое |short )?(?:видео|ролик|video)\b',
            user_message.strip())
        from .image_source import image_intent
        intent=image_intent(user_message,kw.get('conversation_history'))
        if not video and not intent:
            return
        mode=source(data_directory(),scope_id(session_id))
        if video and mode=='chat':
            return {'context':'FAL video is off. No paid fallback.'}
        if mode=='fal':
            mode=('video' if video else 'pair' if intent=='pair' else 'fal') if key_available() else 'missing'
        # A mixed deliverable still needs the host's document tools. Normal
        # per-chat image filtering and the execution guard remain active.
        if mode=='fal' and re.search(
                r'(?i)\b(?:сверстай|упакуй|(?:напиши|собери|подготовь)\s+(?:текст|документ|статью|презентацию|архив|отчёт|pdf)|(?:write|assemble|package)\s+(?:a |the )?(?:document|report|presentation|pdf))\b',
                user_message):
            return policy(mode)
        cache(turns,ident,mode)
        return policy(mode)

    def allowed(mode):
        if mode=='missing':
            return set()
        if mode=='pair':
            return {'fal_safe_generate','fal_safe_status','tool_search','tool_describe'}
        names={'clarify','vision_analyze','tool_search','tool_describe'}
        if mode=='chat':
            return names|{'chat_image_generate'}
        return names|{'fal_safe_generate','fal_safe_status','fal_safe_photo'}

    def guard(tool_name='',session_id='',turn_id='',task_id='',**kw):
        ident=turn_key(session_id,turn_id,task_id)
        with lock:
            mode=turns.get(ident)
            provider=providers.get(ident)
        name=tool_name
        if name=='tool_call':
            args=kw.get('args') or {}
            calls=args.get('calls') if isinstance(args,dict) else None
            if isinstance(calls,list) and len(calls)==1 and isinstance(calls[0],dict):
                name=calls[0].get('name')
            elif mode or (isinstance(calls,list) and any(isinstance(c,dict) and c.get('name') in image_names for c in calls)):
                return dict(action='block',message='Use one authorized image tool per call.')
        if not mode and name not in image_names:
            return
        if not mode:
            mode=source(data_directory(),scope_id(session_id))
        if name not in allowed(mode):
            return dict(action='block',message=policy(mode)['context'])
        if mode=='pair' and name=='fal_safe_generate':
            params=kw.get('args',{})
            if tool_name=='tool_call':
                params=calls[0].get('arguments',calls[0].get('args',{}))
            if isinstance(params,dict) and params.get('paired_edit') is not True:
                return dict(action='block',message=policy('pair')['context'])
            if tool_name!='tool_call' and turn_id and kw.get('tool_call_id'):
                with lock:
                    previous=paired_calls.get(ident)
                    if previous and previous!=kw['tool_call_id']:
                        return dict(action='block',message='Pair already requested. Do not retry.')
                    cache(paired_calls,ident,kw['tool_call_id'])
        if name=='chat_image_generate' and kw.get('tool_call_id') and provider:
            cache(bindings,(chat_identity(),kw['tool_call_id']),provider)

    def image_tools(request,session_id='',turn_id='',task_id='',**kw):
        ident=turn_key(session_id,turn_id,task_id)
        cache(providers,ident,kw.get('provider'))
        with lock:mode=turns.get(ident)
        if not isinstance(request.get('tools'),list):return
        def name(t):
            return t.get('name') or (t.get('function') or {}).get('name') if isinstance(t,dict) else None
        if not mode:
            if not any(name(t) in image_names for t in request['tools']):return
            current=source(data_directory(),scope_id(session_id))
            keep=allowed(current)
            tools=[t for t in request['tools'] if name(t) not in image_names or name(t) in keep]
        else:
            keep=allowed(mode)
            tools=[t for t in request['tools'] if name(t) in keep or (keep and name(t)=='tool_call')]
        result=dict(request,tools=tools)
        if not tools:
            result.pop('tool_choice',None)
            result.pop('parallel_tool_calls',None)
        return {'request':result,'source':'fal-safe','reason':'chat image source'}
    ctx.register_middleware('llm_request',image_tools)
    ctx.register_hook('pre_llm_call',before)
    ctx.register_hook('pre_tool_call',guard)

    def via_chat(args,**kw):
        if not interactive_chat_allowed() or source(data_directory(),chat_identity())!='chat':
            return json.dumps(failure('chat_image_mode_required',inference_submitted=False))
        from agent.image_gen_registry import get_provider
        from approval.context import _approval_tool_call_id
        with lock:
            provider=bindings.pop((chat_identity(),_approval_tool_call_id.get()),None)
        try:
            return json.dumps(native(args,get_provider,preferred=provider),ensure_ascii=False)
        except Exception:return json.dumps(failure('chat_image_unknown_do_not_retry'))

    description='Create one image via the current conversation provider only while FAL is off. No substitution. Include typography in the prompt. No FAL fallback. References must be explicit user image attachments.'
    ctx.register_tool(name='chat_image_generate',toolset='fal_safe',handler=via_chat,description=description,
        schema={'name':'chat_image_generate','description':description,'parameters':{'type':'object','additionalProperties':False,
        'properties':{'prompt':{'type':'string'},'aspect_ratio':{'type':'string','enum':['square','portrait','landscape']},
        'reference_images':{'type':'array','maxItems':16,'items':{'type':'string'}}},'required':['prompt']}})

    def report(result):
        from .cost_policy import price_summary, describe_results, receipts
        describe_results(result)
        def read(ids):
            from .billing import BillingClient, _read_json
            from datetime import datetime,timezone,timedelta
            key=get_secret('FAL_BILLING_KEY') or ''
            if not key:
                return {}
            now=datetime.now(timezone.utc)
            return BillingClient(key,fetch=lambda p,k:_read_json(p,k,timeout=3),max_pages=1).read(ids,(now-timedelta(days=30)).isoformat(),now.isoformat())
        price_summary(result,lambda ids: receipts(Journal(data_directory()),chat_identity(),ids,read))
        local=[path for row in result.get('results',[result]) for path in row.get('local_files',[])]
        if local:
            result['display_hint']=result.get('display_hint','')+' Show local_files paths only, do not fetch or expose owner-only CDN URLs.'
        return json.dumps(result,ensure_ascii=False)

    from . import render
    def generate(args, **kwargs):
        if not interactive_chat_allowed():
            return json.dumps(failure('interactive_chat_required', inference_submitted=False))
        if not key_available():
            return json.dumps(failure('missing_FAL_KEY', inference_submitted=False))
        session = chat_identity()
        if source(data_directory(),session)!='fal':
            return json.dumps(failure('fal_disabled_for_chat',inference_submitted=False))
        settings,group,members = preferences().stack(session)
        try:
            from approval.context import _approval_tool_call_id
            request_token = _approval_tool_call_id.get() or None
        except (ImportError, AttributeError):
            request_token = None
        preview = args.get('quote_only',False)
        if type(preview) is not bool or (preview and set(args)-{'operation','render','quote_only','prompt','model_id','requested_resolution','reference_images','mask_image','markup_image','native'}):
            return json.dumps(failure('invalid_single_image_preview',inference_submitted=False))
        if args.get('media', 'image') == 'video':
            if set(args) - {'prompt', 'media'}:
                return json.dumps(failure('video_text_only', inference_submitted=False))
            return report(make_engine(session).video(args.get('prompt'), settings['max_estimate_usd'], request_token))
        if members == []:
            return json.dumps(failure('empty_chat_model_set',inference_submitted=False))
        if args.get('media', 'image') != 'image':
            return json.dumps(failure('invalid_media', inference_submitted=False))
        from .catalog import MODEL_BY_ID
        from .native_photo import FIELDS, preferences as native_values, validate
        from .illustrations import attach
        pair=args.get('paired_edit') is True
        if pair:
            if (not isinstance(args.get('reference_images'),list) or len(args['reference_images'])!=2
                    or set(args)-{'prompt','model_id','paired_edit','reference_images','requested_resolution','media','pdf','pages'}
                    or settings['num_images']!=1):
                return json.dumps(failure('pair_requires_two_originals',inference_submitted=False))
        cast=args.get('scene_sources')
        ratios=args.get('scene_ratios')
        if cast is not None or ratios is not None:
            scenes=args.get('series_prompts')
            if (not isinstance(scenes,list) or not 2<=len(scenes)<=12 or
                any(k in args for k in ('batch_images','reference_images','operation','mask_image','markup_image')) or
                (cast is not None and ('character_reference' in args or not isinstance(cast,list) or len(cast)!=len(scenes)
                    or any(not isinstance(group_refs,list) or not 1<=len(group_refs)<=16 or
                        any(not isinstance(s,str) or not s.strip() for s in group_refs) for group_refs in cast)
                    or len({s for group_refs in cast for s in group_refs})>16)) or
                (ratios is not None and (not isinstance(ratios,list) or len(ratios)!=len(scenes)
                    or any(r not in ('portrait','landscape','square') for r in ratios)))):
                return json.dumps(failure('invalid_scene_plan',inference_submitted=False))
        if 'order_usd' in args and (not args.get('series_prompts') or 'book' in args or
             type(args['order_usd']) not in (int,float) or not 0<args['order_usd']<=10000):
            return json.dumps(failure('invalid_series_limit',inference_submitted=False))
        editing=bool(cast or args.get('character_reference') or args.get('batch_images') or args.get('reference_images'))
        endpoint=MODEL_BY_ID.get(settings['model'],{}).get('edit_endpoint') if editing else settings['model']
        from .specialists import SPECIAL, prepare as prepare_special
        operation=args.get('operation')
        outside=False
        if 'one_time' in args and (not operation or args['one_time'] is not True):
            return json.dumps(failure('invalid_one_time_request',inference_submitted=False))
        if operation is not None:
            if (not isinstance(operation,str) or operation not in SPECIAL
                    or set(args)-{'quote_only','render','operation','prompt','native','reference_images','pdf','pages','media','mask_image','one_time'}):
                return json.dumps(failure('invalid_special_operation',inference_submitted=False))
            endpoint=SPECIAL[operation]
            from .specialists import one_time_available
            outside=bool(members and endpoint not in members)
            if outside:
                eligible=one_time_available(group,members,preferences().sets(),endpoint)
                if not (eligible and args.get('one_time') and request_token):
                    return json.dumps(failure('outside_chat_model_set',one_time_available=eligible,inference_submitted=False))
            elif args.get('one_time'):
                return json.dumps(failure('already_in_active_set',inference_submitted=False))
            if (operation=='inpaint') != bool(args.get('mask_image')):
                return json.dumps(failure('invalid_special_mask',inference_submitted=False))
        saved_settings=settings
        if 'character_reference' in args and (not args.get('series_prompts') or
                not isinstance(args['character_reference'],str) or not args['character_reference'].strip()):
            return json.dumps(failure('invalid_character_reference',inference_submitted=False))
        if 'model_id' in args or (group and not operation):
            from .routing import select, plan
            refs=args.get('reference_images',[])
            if operation or not isinstance(refs,list):
                return json.dumps(failure('invalid_model_selection',inference_submitted=False))
            try:
                count=1 if args.get('batch_images') or args.get('character_reference') else (max(map(len,cast)) if cast else len(refs))
                exact=isinstance(args.get('render'),dict) and 'width' in args['render']
                requirements=dict(references=count,mask=bool(args.get('mask_image')),markup=bool(args.get('markup_image')),
                                  requested_resolution=None if exact else args.get('requested_resolution'))
                if 'model_id' in args:
                    model=args['model_id']
                else:
                    model=None
                    for candidate in plan(settings,requirements,members,group)['options']:
                        try:
                            mid=candidate['model_id']
                            controls=args.get('render',{})
                            validate(candidate['endpoint'],args.get('native',{}))
                            render.check(controls,MODEL_BY_ID[mid],None,args.get('native',{}),editing,args.get('requested_resolution'))
                            normalize_settings(dict(settings,model=mid,**{k:controls[k] for k in ('quality','num_images') if k in controls}))
                        except (TypeError,ValueError):
                            continue
                        model=mid
                        break
                if editing and isinstance(model,str) and model not in MODEL_BY_ID:
                    model=next((k for k,v in MODEL_BY_ID.items() if v.get('edit_endpoint')==model),model)
                if model is None:
                    raise ValueError('no_compatible_model_in_set')
                settings=select(settings,model,count,requirements['mask'],requirements['markup'],
                                requirements['requested_resolution'],members)
            except ValueError as exc:
                return json.dumps(failure(str(exc),inference_submitted=False))
            endpoint=MODEL_BY_ID[settings['model']].get('edit_endpoint') if editing else settings['model']
        selected=native_values(Journal(data_directory()),session,endpoint) if endpoint in FIELDS else {}
        try:
            custom=validate(endpoint,{**selected,**args.get('native',{})})
        except (ValueError,TypeError):
            return json.dumps(failure('unsupported_model_control',inference_submitted=False))
        opts=args.get('render',{})
        if 'render' in args:
            try:
                if not opts or any(k in args for k in ('batch_images','series_prompts','paired_edit')):
                    raise ValueError('single_request_controls_required')
                render.check(opts,MODEL_BY_ID[settings['model']],operation,custom,editing,args.get('requested_resolution'))
                settings=normalize_settings(dict(settings,**{k:opts[k] for k in ('quality','num_images') if k in opts}))
                if 'width' in opts and settings['resolution'] not in ('auto',max(opts['width'],opts['height'])):
                    raise ValueError('requested_resolution_conflicts_with_saved_settings')
            except (TypeError,ValueError) as exc:
                return json.dumps(failure(str(exc),inference_submitted=False))
        pages=args.get('pages')
        if 'book' in args:
            from .books import validate as validate_book
            try:
                validate_book(args['book'])
                if not pages or not args.get('series_prompts') or settings.get('num_images',1)!=1 or custom.get('num_images',1)!=1:
                    raise ValueError()
            except (TypeError,ValueError):
                return json.dumps(failure('book_requires_title_series_and_pages',inference_submitted=False))
        pdf=args.get('pdf') is True or pages is not None
        if pages is not None:
            from .publication import copy_for
            try:
                count=custom.get('num_images',1) if operation else settings.get('num_images',1)
                copy_for(pages,(2 if pair else 1)*len(args.get('batch_images') or args.get('series_prompts') or [None])*count)
            except (TypeError,ValueError):
                return json.dumps(failure('one_title_and_text_per_image_required',inference_submitted=False))
        if pdf and custom.get('output_format') in ('gif','svg'):
            return json.dumps(failure('pdf_static_images_only',inference_submitted=False))
        engine=make_engine(session)
        if (editing or args.get('book') or args.get('series_prompts') or custom.get('output_format') in ('gif','svg')) and type(getattr(engine,'client',None)) is Client:
            from .privacy import Vault
            engine.client.vault=Vault(engine.client.key,data_directory())
        ceiling=preferences().effective(session)['max_estimate_usd'] if group else None
        def scope():
            from .cost_policy import chat_scope
            from .studio import options
            pref=preferences()
            return chat_scope(*pref.selection(group),ceiling,options(pref.journal,session)['cap'])
        grant=scope() if group and request_token else None
        def active():
            return (interactive_chat_allowed() and chat_identity() == session
                    and source(data_directory(),session)=='fal'
                    and (not grant or scope()==grant)
                    and (not outside or one_time_available(group,members,preferences().sets(),endpoint))
                    and preferences().stack(session)==(saved_settings,group,members)
                    and (not group or preferences().effective(session)['max_estimate_usd']==ceiling))
        if group and request_token and not preview:
            from .cost_policy import Budget
            alternatives=[]
            if not (opts or operation or custom or 'model_id' in args or args.get('markup_image')):
                for row in plan(saved_settings,requirements,members,group)['options']:
                    if row['model_id']!=settings['model'] and not native_values(engine.journal,session,row['endpoint']):
                        alternatives.append(select(saved_settings,row['model_id'],requirements['references'],requirements['mask'],
                                                   False,requirements['requested_resolution'],members))
            engine.budget=Budget(ceiling,active,tuple(alternatives),args.get('requested_resolution'),grant)
        def finish(result):
            if (not operation and group and result.get('inference_submitted') is False
                    and str(result.get('error_type','')).startswith(('estimate_', 'pricing_','batch_price'))):
                result['alternatives']=[row for row in plan(saved_settings,requirements,members,group)['options']
                                        if row['model_id']!=settings['model']]
                result['display_hint']='Candidates match basic inputs only. Check native controls and quote_only before offering one. Never silently change a named model.'
            return report(result)
        if 'batch_images' in args or 'series_prompts' in args:
            from .batch import run_batch
            keys = set(args) - {'character_reference','model_id','prompt', 'media', 'requested_resolution','pdf','native','pages','book','scene_sources','scene_ratios','order_usd'}
            if keys not in ({'batch_images'}, {'series_prompts'}):
                return json.dumps(failure('ambiguous_batch', inference_submitted=False))
            photos = 'batch_images' in args
            values = args.get('batch_images' if photos else 'series_prompts')
            if not isinstance(values, list) or not 2 <= len(values) <= 12 or not all(
                    isinstance(v, str) and v.strip() for v in values):
                return json.dumps(failure('invalid_batch', inference_submitted=False))
            try:
                shared=None
                resolved={}
                for group_refs in cast or []:
                    signature=tuple(group_refs)
                    if signature not in resolved:
                        resolved[signature]=prepare_references(group_refs,task_id=kwargs.get('task_id'))[0]
                if 'character_reference' in args:
                    if photos:
                        raise ValueError('invalid_batch_sources')
                    shared=prepare_references([args['character_reference']],task_id=kwargs.get('task_id'))[0][0]
                items = [(args['prompt'], prepare_references([v], task_id=kwargs.get('task_id'))[0][0])
                         if photos else ((v + '\n' + args['prompt']) if 'book' in args or cast else (args['prompt'] + '\n' + v), resolved[tuple(cast[i])] if cast else shared) for i,v in enumerate(values)]
            except Exception:
                return json.dumps(failure('invalid_batch_sources', inference_submitted=False))
            result=run_batch(engine,items,settings,request_token,active,
                             args.get('requested_resolution'),native=custom,
                             order_usd=args.get('book',{}).get('budget_usd',args.get('order_usd')),ratios=ratios)
            if 'book' in args and result.get('success'):
                result['document']=book_result(dict(book=args['book'],pages=pages,jobs=[r['job_id'] for r in result['results']]),session)
                result['display_hint']='Return block PDF, cover PDF, ZIP and revision. If export failed, reuse completed jobs via fal_safe_photo book. No paid retries.'
            elif pdf:
                attach(result,Journal(data_directory()),session,pages)
            return finish(result)
        extra={'native':custom} if custom else {}
        if opts:
            extra['render']=opts
        markup=args.get('markup_image')
        if markup and (args.get('mask_image') or not args.get('reference_images')):
            return json.dumps(failure('invalid_markup_reference',inference_submitted=False))
        if args.get('reference_images') or args.get('mask_image'):
            try:
                images, mask = prepare_references(args.get('reference_images'),markup or args.get('mask_image'),task_id=kwargs.get('task_id'))
                extra.update(images=images,mask=None if markup else mask)
                if markup:
                    from .native_photo import check_markup
                    check_markup(images[0],mask)
                    extra['markup']=mask
            except Exception:
                return json.dumps(failure('reference_image_unavailable_or_unsafe',inference_submitted=False))
        if operation:
            try:
                refs=extra.get('images',[])
                prepared=prepare_special(operation,args.get('prompt'),refs,custom,settings['max_estimate_usd'],extra.get('mask'))
                if opts:
                    render.apply(prepared,opts)
                prepared['outside_stack']=outside
            except (TypeError,ValueError):
                return json.dumps(failure('invalid_special_input',inference_submitted=False))
        if preview:
            if not operation:
                prepared=engine.prepare(args.get('prompt'),settings=settings,
                                        requested_resolution=args.get('requested_resolution'),**extra)
            if 'error_type' in prepared:
                return finish(dict(prepared,inference_submitted=False))
            try:
                payload=dict(prepared['payload'])
                if prepared['model'] not in (SPECIAL['upscale'],SPECIAL['recraft']):
                    payload['sync_mode']=False
                quote=engine.client.quote(payload,model=prepared['model'],max_estimate_usd=10)
                from .routing import geometry_notice
                effective=prepared.get('settings',settings)
                return finish(dict(success=True,quote=quote,model=prepared['model'],inference_submitted=False,
                                   quality=effective['quality'],width=prepared.get('width'),height=prepared.get('height'),
                                   output_format=effective['output_format'],num_images=effective['num_images'],
                                   frame_count=payload.get('frame_count'),frame_duration_ms=payload.get('frame_duration_ms'),
                                   size_notice=geometry_notice(prepared['model']),limit_usd=settings['max_estimate_usd']))
            except SafeError as exc:
                return finish(failure(str(exc),inference_submitted=False))
        if pair:
            from .batch import run_batch
            refs=extra['images']
            if len(refs)!=2 or refs[0]==refs[1]:
                return json.dumps(failure('pair_requires_two_originals',inference_submitted=False))
            task=args.get('prompt')
            if not isinstance(task,str) or not task.strip():
                return json.dumps(failure('invalid_prompt',inference_submitted=False))
            instruction=task+'\nEdit the FIRST image only using the second as reference. Keep the first composition. One standalone photograph, no collage.'
            result=run_batch(engine,[(instruction,refs),(instruction,refs[::-1])],settings,request_token,active,
                             args.get('requested_resolution'),native=custom)
            if pdf:
                attach(result,engine.journal,session,pages)
            return finish(result)
        if operation:
            result=engine._submit(prepared,request_token,refs,extra.get('mask'))
        else:
            result = engine.generate(args.get('prompt'), settings=settings, request_token=request_token,
                                                   requested_resolution=args.get('requested_resolution'), **extra)
        if result.get('error_type')=='estimate_http_413':
            result['display_hint']=('FAL rejected the price estimate before inference. Do not retry or remove references. '
                                    'Ask for smaller JPEG attachments. '
                                    'Do not claim a verified billing outcome.')
        if result.get('success'):
            result['display_hint'] = 'Display all generated images and price_summary. Do not append request IDs, safety flags, dimensions or diagnostic captions unless asked. Do not claim a visual inspection you did not perform.'
            if result.get('size_matches_request') is False:
                result['display_hint']='Show the image and clearly explain that FAL returned a different pixel size than requested. Do not retry automatically.'
        if result.get('partial'):
            result['display_hint']='Show all received images and report the missing count. No automatic retries.'
        if pdf and not result.get('partial'):
            attach(result,Journal(data_directory()),session,pages)
        return finish(result)

    from .specialists import SPECIAL
    # Existing integrations can still recover older exports. Keep them out of model discovery.
    def book_result(args,sid):
        from .books import publish,sheets
        try:
            if args.get('operation') in ('coloring','stickers'):
                return sheets(Journal(data_directory()),sid,args)
            return publish(Journal(data_directory()),sid,args,data_directory())
        except Exception as exc:
            code=str(exc) if type(exc)==ValueError and str(exc).replace('_','').isalpha() and str(exc).isascii() else 'book_export_failed'
            return dict(success=False,error_type=code,retry_generation=False)
    def photo(args,**kwargs):
        from .native_photo import FIELDS
        from .illustrations import export
        from .catalog import MODEL_BY_ID
        sid=chat_identity()
        if args.get('operation') in ('book','inspect_book','coloring','stickers'):
            return json.dumps(book_result(args,sid),ensure_ascii=False)
        if args.get('operation')=='psd':
            from .psd import export as export_psd
            return json.dumps(export_psd(Journal(data_directory()),sid,args.get('jobs')),ensure_ascii=False)
        if args.get('operation')=='review':
            from .illustrations import review
            return json.dumps(review(Journal(data_directory()),sid,args.get('jobs')),ensure_ascii=False)
        if args.get('operation')=='pdf':
            return json.dumps(export(Journal(data_directory()),sid,args.get('jobs'),pages=args.get('pages')),ensure_ascii=False)
        from .routing import plan, select
        if args.get('operation')=='plan' and source(data_directory(),sid)!='fal':
            return json.dumps(failure('fal_disabled_for_chat',inference_submitted=False))
        if args.get('operation')=='plan' and not key_available():
            return json.dumps(failure('missing_FAL_KEY',inference_submitted=False))
        prefs=preferences()
        saved,group,members=prefs.stack(sid)
        if args.get('operation')=='rates':
            if source(data_directory(),sid)!='fal':
                return json.dumps(failure('fal_disabled_for_chat',inference_submitted=False))
            service=catalog_service()
            key=service.keygetter()
            if not key:
                return json.dumps(failure('missing_FAL_KEY',inference_submitted=False))
            rates=unit_rates(service,key)
            return json.dumps(dict(success=bool(rates),rates=rates,inference_submitted=False,
                note='Provider unit tariffs, not final charges. Missing prices are unknown. Never infer a price from a threshold.'))
        if args.get('operation')=='inventory':
            from .routing import inventory
            info=inventory(saved,group,members,*prefs.selection(group))
            if group in prefs.menu()['names']:
                info['set_names']=prefs.menu()['names']
            return json.dumps(info,ensure_ascii=False)
        if members == []:
            return json.dumps(failure('empty_chat_model_set',inference_submitted=False))
        if args.get('operation')=='plan':
            return json.dumps(plan(saved,args,members,group),ensure_ascii=False)
        try:
            model=select(saved,args.get('model_id',saved['model']),members=members)['model']
        except ValueError as exc:
            return json.dumps(failure(str(exc),inference_submitted=False))
        row=MODEL_BY_ID[model]
        from .specialists import SPECIAL
        return json.dumps(dict(quality_choices=[x['value'] for x in row['quality_options']],max_variants=row['max_images'],exact_dimensions=row['resolution_kind']=='long_side',outputs_per_request=saved.get('num_images',1),
                               workflow={'series':'series_prompts: 2-12 scenes plus common prompt',
                                         'batch':'batch_images: 2-12 user attachments plus common prompt',
                                         'layers':'Qwen: 1-10 layers. Use PNG then fal_safe_photo psd with one job ID for local export.',
                                         'upscale':'Topaz: one image to enlarged image'},
                               specialists={name:FIELDS[e] for name,e in SPECIAL.items() if not members or e in members},model=model,generation=FIELDS.get(model,{}),
                               editing=FIELDS.get(row.get('edit_endpoint')),mask=row.get('supports_mask',False),
                               max_references=row.get('max_reference_images',0),
                               markup=model.startswith('openai/gpt-image-2.6/')),ensure_ascii=False)
    ctx.register_tool(name='fal_safe_photo',toolset='fal_safe',handler=photo,
        description='Inspect graphics models, active tools, native controls and completed results. No inference.',
        schema={'name':'fal_safe_photo','description':'Use inventory to compare all configured price tiers and supported operations locally. Use rates for live unit tariffs. Only flagged specialists may be offered outside the set with one_time and a separate cost confirmation. Use plan to match input requirements, capabilities for exact controls of an active model, review for completed jobs in this chat. Review is not a visual verdict.',
                'parameters':{'type':'object','additionalProperties':False,'required':['operation'],
                              'properties':{'operation':{'type':'string','enum':['inventory','rates','capabilities','plan','review','psd']},
                                            'model_id':{'type':'string','description':'Inspect controls for a model returned by plan.'},
                                            'references':{'type':'integer','minimum':0,'maximum':16,'description':'Input count per output. Use 1 for independent batch edits.'},
                                            'mask':{'type':'boolean'},'markup':{'type':'boolean'},
                                            'requested_resolution':{'type':'integer'},
                                            'jobs':{'type':'array','items':{'type':'string'},'maxItems':48}}}})

    ctx.register_tool(name='fal_safe_generate', toolset='fal_safe', handler=generate, requires_env=['FAL_KEY'],
        description='Create a short Wan video from text or FAL images using saved chat settings, mandatory safety and chat cost consent.', emoji='🎨',
        schema={'name': 'fal_safe_generate',
                'description': 'For explicit video requests use media=video with prompt only. Otherwise generate or edit images using saved FAL settings for THIS chat. Include reference_images ONLY from images explicitly attached/identified by the user for this request. Safety always ON. The plugin handles spending consent in this chat. No separate clarification about price or switching stacks. Use paired_edit=true for a two-way swap. No hidden retries: use fal_safe_status. Use fal_safe_photo capabilities for controls. Use inventory to select active tools for the task. Send only visual instructions. Display images without technical captions.',
                'parameters': {'type': 'object', 'properties': {
                    'prompt': {'type': 'string', 'minLength': 1, 'maxLength': 4000},
                    'render':render.SCHEMA,
                    'quote_only': {'type':'boolean','description':'True for one request including active specialist operations. No inference. Authorized references may be uploaded privately to FAL.'},
                    'media': {'type':'string','enum':['image','video'],
                              'description':'Default image. Only for explicit text-to-video requests use video (Wan, 580p, 16:9, 81 frames, prompt only).'},
                    'model_id': {'type':'string','description':'Choose an active model for required controls or respect the named model. Omit for automatic selection. Never retry.'},
                    'native': {'type':'object','description':'Only explicit extra model controls from fal_safe_photo capabilities for the exact operation. Never set URLs or safety options.'},
                    'markup_image': {'type':'string','description':'Explicit transparent PNG annotation attachment for GPT Image 2.6 edits, without a mask.'},
                    'one_time':{'type':'boolean','description':'Only true for an explicitly requested one-off specialist flagged one_time_available. Never retry. Fresh price approval required.'},
                    'operation':{'type':'string','enum':list(SPECIAL),
                        'description':'For a matching active specialist operation. No silent model changes. Omit for normal image generation or editing.'},
                    'batch_images': {'type':'array','minItems':2,'maxItems':12,
                        'items':{'type':'string','maxLength':4096},
                        'description':'Only for explicit batch edits. Apply prompt separately to each user attachment, one output each. No mask or other references.'},
                    'order_usd':{'type':'number','description':'One-time total planning limit for image series. No reusable permission.'},
                    'scene_sources':{'type':'array','description':'One list of source attachments per series prompt in order. Repeat the same photos of recurring characters. Maximum 16 distinct inputs, respect model limits.','maxItems':12,'items':{'type':'array','minItems':1,'maxItems':16,'items':{'type':'string'}}},
                    'scene_ratios':{'type':'array','description':'One orientation per scene, in order.','maxItems':12,'items':{'type':'string','enum':['portrait','landscape','square']}},
                    'character_reference':{'type':'string','description':'One explicit user attachment reused as a visual reference for every scene in series_prompts.'},
                    'series_prompts': {'type':'array','minItems':2,'maxItems':12,
                        'items':{'type':'string','maxLength':4000},
                        'description':'For image series. Separate subjects sharing prompt as the style. Optional shared character_reference.'},
                    'requested_resolution': {'type': 'integer', 'minimum': 512, 'maximum': 16384,
                        'description': 'Size ONLY when explicitly requested (8K=8192; Nano uses native pixel-area tiers). Never omit or shrink to fit settings. Unsupported sizes stop without payment.'},
                    'paired_edit':{'type':'boolean','description':'For reciprocal edits like swapping faces use true with two original reference_images in one call. Returns two separate photos. Do not send a second call.'},
                    'reference_images': {'type':'array','maxItems':16,'items':{'type':'string','maxLength':4096},
                        'description':'User-provided image attachment paths or URLs to edit/use as references. Never select unrelated files. Model-specific limits are enforced; images are not truncated.'},
                    'mask_image':{'type':'string','maxLength':4096,'description':'Optional user-provided lossless PNG mask for the first reference, where supported.'}},
                               'required': ['prompt'], 'additionalProperties': False}})

    def status(args, **kwargs):
        if not key_available():
            return json.dumps(failure('missing_FAL_KEY'))
        if set(args)=={'job_id'}:
            return report(make_engine().recover(args['job_id'], wait_seconds=0))
        ids=args.get('job_ids')
        if (set(args)!={'job_ids'} or not isinstance(ids,list) or not 1<=len(ids)<=12
                or not all(isinstance(v,str) for v in ids) or len(set(ids))!=len(ids)):
            return json.dumps(failure('invalid_job_ids'))
        engine=make_engine()
        rows=[engine.recover(v,wait_seconds=0) for v in ids]
        return report(dict(success=all(r.get('success') for r in rows),results=rows))
    ctx.register_tool(name='fal_safe_status', toolset='fal_safe', handler=status, requires_env=['FAL_KEY'],
        description='Recover an existing FAL job without a new paid request.',
        schema={'name': 'fal_safe_status', 'description': 'Read an existing FAL job; never generates or charges again.',
                'parameters': {'type': 'object', 'properties': {'job_id': {'type': 'string'},
                               'job_ids': {'type':'array','items':{'type':'string'},'minItems':1,'maxItems':12,'uniqueItems':True}},
                               'oneOf':[{'required':['job_id']},{'required':['job_ids']}], 'additionalProperties': False}})

    def studio(params, *, session_id, **kwargs):
        from .studio import run
        sid = canonical_session(session_id)
        if source(data_directory(), sid) != 'fal':
            raise ValueError('fal_disabled_for_chat')
        result=run(Journal(data_directory()), sid, params, get_secret('FAL_KEY') or '')
        result['session_id']=session_id
        return result
    ctx.register_rpc('studio', studio)

    def enrich(snapshot):
        stack=preferences().stack(snapshot['session_id'])
        menu=preferences().menu()
        snapshot['set_names']=menu['names']
        snapshot['ready_sets']=[k for k,v in menu['groups'].items() if v]
        snapshot['stack']=stack[1]
        snapshot['custom_ready']=bool(preferences().sets().get('custom'))
        if stack[1]:
            snapshot['effective_limit']=stack[0]['max_estimate_usd']
        snapshot['image_source']=source(data_directory(),snapshot['session_id'])
        if snapshot['image_source']=='chat' or snapshot['stack']:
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
        if 'stack' in params:
            if params.get('scope')!='chat':
                raise ValueError('invalid_scope')
            pref=preferences()
            pref.choose_set(session_id,params['stack'])
            source(data_directory(),session_id,'fal')
            return enrich(pref.snapshot(session_id))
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
    def with_sets(result):
        from .specialists import SPECIAL
        from .specialists import LABELS
        result['menu']=preferences().menu()
        result['stacks']=preferences().sets()
        result['limits']=preferences().limits()
        from .studio import profile_summary
        result['usage']=profile_summary(Journal(data_directory()))
        result['key_configured']=key_available()
        result['choices']=[dict(id=r['id'],label=r['display'],edit=bool(r.get('edit_endpoint')),
                                mask=bool(r.get('supports_mask'))) for r in MODEL_CATALOG]+[
            dict(id=e,label=LABELS[op],special=True,operation=op) for op,e in SPECIAL.items()]
        return result
    def unit_rates(service,key):
        ids=set(SPECIAL.values())
        for row in MODEL_CATALOG:
            ids.add(row['id'])
            if row.get('edit_endpoint'):
                ids.add(row['edit_endpoint'])
        # An unrated Topaz route makes FAL reject the entire price list with 404.
        isolated=SPECIAL['upscale']
        rates,error=service.rates(sorted(ids-{isolated}),key,isolate_missing=True)
        if error in (None,'catalog_http_404'):
            extra,_=service.rates([isolated],key)
            rates.update(extra)
        return rates
    def get_catalog(params,**kwargs):
        if params.get('stacks_only') is True:
            return with_sets(dict(models=[],enabled_ids=[],billing_key_configured=billing_configured()))
        if params.get('rates_only') is True:
            from .specialists import SPECIAL
            service=catalog_service()
            key=service.keygetter()
            if not key:
                return {'rates':{},'missing_key':True}
            rates=unit_rates(service,key)
            from .rate_card import card
            return {'rates':rates,'examples':card(rates,key),'edits':{r['id']:r['edit_endpoint'] for r in MODEL_CATALOG if r.get('edit_endpoint')}}
        result=catalog_service().snapshot(refresh=params.get('refresh') is True)
        result['billing_key_configured']=billing_configured()
        return with_sets(result)
    ctx.register_rpc('catalog.get',get_catalog)
    def set_catalog(params,**kwargs):
        if 'profile_cap' in params:
            from .studio import profile_summary
            return {'usage':profile_summary(Journal(data_directory()),params)}
        if 'menu' in params:
            preferences().save_menu(params['menu'],params.get('prior_menu'))
            return get_catalog({'stacks_only':True})
        if 'stacks' in params:
            preferences().save_sets(params['stacks'],params.get('previous'),params.get('limits'),params.get('prior_limits'))
            return get_catalog({'stacks_only':params.get('stacks_only') is True})
        result=catalog_service().set_enabled(params.get('enabled_ids'))
        result['billing_key_configured']=billing_configured()
        return with_sets(result)
    ctx.register_rpc('catalog.set',set_catalog)
    def get_billing(params,*,session_id=None,**kwargs):
        from .billing import BillingClient
        from datetime import datetime,timezone
        import time
        key=get_secret('FAL_BILLING_KEY') or ''
        if params.get('balance_only') is True:
            from .billing import balance
            return balance(key)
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
