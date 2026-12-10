"""FAL for Hermes: scoped settings, mandatory filtering, chat cost consent."""
import json
from pathlib import Path
from agent.image_gen_provider import ImageGenProvider
from agent.secret_scope import get_secret
from .core import Client, Engine, Journal, MODEL, failure
from .catalog import MODEL_CATALOG
from .settings import Preferences, canonical_session


def key_available():
    try:
        return bool((get_secret('FAL_KEY') or '').strip())
    except Exception:
        return False


def data_directory():
    from hermes_constants import get_hermes_home
    return get_hermes_home() / 'plugin-data' / 'fal-safe'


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
        return request_elicitation_consent(notice, 'Расходы на изображения в этом чате',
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
        return make_engine().generate(prompt, aspect_ratio, **kwargs)


def register(ctx):
    ctx.register_image_gen_provider(FalSafeProvider())
    ctx.register_skill('fal-images', Path(__file__).parent / 'skills' / 'fal-images' / 'SKILL.md',
                       description='Создание изображений FAL с настройками текущего чата.')
    def preferences():
        return Preferences(data_directory(), ctx, Journal(data_directory()), key_available)

    def generate(args, **kwargs):
        if not interactive_chat_allowed():
            return json.dumps(failure('interactive_chat_required', inference_submitted=False))
        if not key_available():
            return json.dumps(failure('missing_FAL_KEY', inference_submitted=False))
        session = chat_identity()
        settings = preferences().effective(session)
        try:
            from approval.context import _approval_tool_call_id
            request_token = _approval_tool_call_id.get() or None
        except (ImportError, AttributeError):
            request_token = None
        result = make_engine(session).generate(args.get('prompt'), settings=settings, request_token=request_token)
        if result.get('success'):
            result['display_hint'] = 'Display only the generated images. Do not append request IDs, safety flags, dimensions or diagnostic captions unless asked. Do not claim a visual inspection you did not perform.'
        return json.dumps(result, ensure_ascii=False)

    ctx.register_tool(name='fal_safe_generate', toolset='fal_safe', handler=generate, requires_env=['FAL_KEY'],
        description='Create FAL images using saved chat settings, mandatory safety and chat cost consent.', emoji='🎨',
        schema={'name': 'fal_safe_generate',
                'description': 'Generate images using saved FAL settings for THIS chat. Safety always ON. First use asks for human cost consent; same settings and tariff reuse that chat consent. Model, quality, size or count changes require confirmation again. No hidden retries: use fal_safe_status. No edit/upscale. Display images without technical captions.',
                'parameters': {'type': 'object', 'properties': {
                    'prompt': {'type': 'string', 'minLength': 1, 'maxLength': 4000}},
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

    def get_settings(params, *, session_id, **kwargs):
        return preferences().snapshot(session_id)
    def set_settings(params, *, session_id, **kwargs):
        return preferences().set(session_id, params.get('values'), params.get('scope', 'chat'))
    def reset_settings(params, *, session_id, **kwargs):
        return preferences().reset(session_id)
    def revoke_settings(params, *, session_id, **kwargs):
        return preferences().revoke(session_id)
    ctx.register_rpc('settings.get', get_settings)
    ctx.register_rpc('settings.set', set_settings)
    ctx.register_rpc('settings.reset', reset_settings)
    ctx.register_rpc('settings.revoke', revoke_settings)
