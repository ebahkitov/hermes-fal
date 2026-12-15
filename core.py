"""Bounded FAL queue client. No automatic inference retries; no credentials on disk."""
import hashlib
import http.client
from contextlib import closing, contextmanager
import json
import math
from pathlib import Path
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

from .budget import reserve_budget
from .pricing import preflight, input_estimate, PreflightError
from .catalog import DEFAULT_SETTINGS, MODEL_BY_ID, dimensions, normalize_settings, resolve_settings
from .multimodal import prepare_generation
from .media import image_dimensions

MODEL = 'fal-ai/flux-2/klein/9b'
SIZES = {'square': (1024, 1024), 'landscape': (1152, 768), 'portrait': (768, 1152)}
MAX_ESTIMATE_USD = 0.02
QUEUE = 'https://queue.fal.run/'


from .contracts import VIDEO
from .specialists import SPECIAL


def supported_endpoints():
    return {VIDEO, *SPECIAL.values()} | {endpoint for row in MODEL_BY_ID.values()
            for endpoint in (row['id'], row.get('edit_endpoint')) if endpoint}


class SafeError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def queue_urls(request_id, status_url, response_url, model=MODEL):
    if model not in supported_endpoints():
        raise SafeError('unsupported_model')
    if not isinstance(request_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', request_id):
        raise SafeError('invalid_queue_receipt')
    roots = [QUEUE + prefix + '/requests/' + request_id
             for prefix in {model, '/'.join(model.split('/')[:2])}]
    if response_url not in roots or status_url != response_url + '/status':
        raise SafeError('untrusted_queue_url')
    return status_url, response_url


def media_url(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        return (parsed.scheme == 'https' and parsed.port in (None, 443)
                and not parsed.username and not parsed.password
                and (parsed.hostname == 'fal.media' or (parsed.hostname or '').endswith('.fal.media')))
    except ValueError:
        return False


def specialist_estimate(model, payload, row):
    """Only for the four reviewed FAL unit schedules when input estimates are unsupported."""
    import base64
    from decimal import Decimal
    from .media import dimensions_from_header, MAX_HEADER_BYTES
    unit=row['unit']
    price=Decimal(str(row['unit_price']))
    if not price.is_finite() or price<=0 or row['currency']!='USD':
        raise SafeError('invalid_specialist_tariff')
    quantity=1
    if model==SPECIAL['layers'] and unit=='images':
        # One input image, with up to N extra output layers. Reserve for both interpretations.
        quantity=payload['num_layers']+1
    elif model==SPECIAL['ideogram'] and unit=='images' and price==Decimal('0.03'):
        speed=payload.get('rendering_speed','BALANCED')
        quantity={'TURBO':1,'BALANCED':2,'QUALITY':3}[speed]*payload.get('num_images',1)
    elif model==SPECIAL['recraft'] and unit=='images' and price==Decimal('0.04'):
        quantity=2 if payload.get('style','').startswith('vector_illustration') else 1
    elif model==SPECIAL['clarity'] and unit=='megapixels':
        try:
            prefix,data=payload['image_url'].split(',',1)
            if prefix not in ('data:image/png;base64','data:image/webp;base64','data:image/jpeg;base64'):
                raise ValueError()
            w,h=dimensions_from_header(base64.b64decode(data,validate=True)[:MAX_HEADER_BYTES])
            scale=payload['upscale_factor']
            quantity=math.ceil(math.ceil(w*scale)*math.ceil(h*scale)/1000000)
        except Exception:
            raise SafeError('unverified_upscale_size') from None
    else:
        raise SafeError('estimate_not_supported')
    amount=price*quantity
    return dict(currency='USD',unit_price=float(price),unit=unit,estimated_usd=float(amount),
                planning_usd=float(amount*2),pricing_source='reviewed_unit_schedule',
                tariff_signature=f'{model}:{unit}:{price}',planned_units=quantity)


class Client:
    def __init__(self, key):
        self.key = key
        self.vault=None

    def protected(self,payload):
        if self.vault is None:
            return payload
        try:
            return self.vault.payload(payload)
        except Exception:
            raise SafeError('private_upload_failed') from None

    def quote(self, payload, model=MODEL, max_estimate_usd=MAX_ESTIMATE_USD, *, planning_cache=None):
        if model not in supported_endpoints():
            raise SafeError('unsupported_model')
        self.validate_request(payload, model)
        result=(planning_cache or {}).get(model)
        if result is None:
            for delay in (0,1,3,8):
                if delay:
                    time.sleep(delay)
                result=preflight(model,self.key)
                if result.get('error') not in ('http_429','network_error','http_503'):
                    break
            if planning_cache is not None and result.get('ok'):
                planning_cache[model]=result
        if not result.get('ok') or len(result.get('prices', [])) != 1:
            raise SafeError('pricing_or_model_unavailable')
        row = result['prices'][0]
        if row['currency'] != 'USD':
            raise SafeError('unsupported_billing_unit')
        if model == VIDEO:
            price = row['unit_price']
            if row['unit'] != 'videos' or not 0 < price <= max_estimate_usd:
                raise SafeError('video_tariff_unavailable_or_over_limit')
            return dict(row, estimated_usd=price, planning_usd=price)
        if model in SPECIAL.values() or row['unit'] != 'megapixels':
            try:
                quote = input_estimate(model, self.key, self.protected(payload))
            except PreflightError as error:
                if str(error)!='estimate_not_supported' or model not in SPECIAL.values():
                    raise SafeError(str(error)) from None
                quote=specialist_estimate(model,payload,row)
            if payload.get('output_format')=='gif':
                # Provider GIF token estimates can differ materially from billing.
                quote=dict(quote,planning_usd=round(8*quote['estimated_usd'],9),reserve_factor=8)
            if quote['planning_usd'] > max_estimate_usd:
                raise SafeError('estimate_exceeds_local_limit')
            return quote
        from .pricing import mp_units
        units=mp_units(model,payload)
        estimate = round(units * row['unit_price'], 8)
        if estimate > max_estimate_usd:
            raise SafeError('estimate_exceeds_local_limit')
        return {'unit_price': row['unit_price'], 'unit': row['unit'], 'currency': 'USD',
                'estimated_usd': estimate, 'planning_usd':estimate, 'rounded_megapixels': units}

    def validate_request(self,payload,model):
        from .contracts import load_live_contract, validate_request_values
        try:
            validate_request_values(payload,load_live_contract(model))
        except Exception:
            raise SafeError('provider_contract_changed_or_unavailable') from None

    def request(self, method, url, payload=None):
        # Keyed requests can go only to this queue origin; redirects are never followed.
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc != 'queue.fal.run'
                or parsed.query or parsed.fragment or '/..' in parsed.path):
            raise SafeError('untrusted_queue_url')
        if method == 'POST':
            if url not in {QUEUE + model for model in supported_endpoints()}:
                raise SafeError('unsupported_submit_url')
        else:
            roots = {prefix for model in supported_endpoints()
                     for prefix in (model, '/'.join(model.split('/')[:2]))}
            allowed = any(re.fullmatch('/' + re.escape(root) +
                                      r'/requests/[a-zA-Z0-9_-]{1,128}(?:/status)?', parsed.path)
                          for root in roots)
            if method != 'GET' or not allowed:
                raise SafeError('unsupported_request')
        # Only the pricing API needs vault URLs. Inference workers cannot
        # read owner-only URLs. Send validated image data inline, retaining
        # private output headers and never falling back to public links.
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=body, method=method, headers={
            'Authorization': 'Key ' + self.key, 'Content-Type': 'application/json',
            'Accept': 'application/json'})
        if self.vault is not None:
            from .privacy import HEADERS
            for name,value in HEADERS.items():
                req.add_header(name,value)
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=30) as response:
                raw = response.read(1024 * 1024 + 1)
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise SafeError('queue_http_' + str(code)) from None
        except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException):
            raise SafeError('queue_network_error') from None
        if len(raw) > 1024 * 1024:
            raise SafeError('queue_response_too_large')
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise SafeError('invalid_queue_json') from None
        if not isinstance(result, dict):
            raise SafeError('invalid_queue_response')
        return result


class BudgetExceeded(Exception):
    pass


class Journal:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'requests.sqlite3'
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS unresolved (payload TEXT PRIMARY KEY, job TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS grants (session TEXT PRIMARY KEY, profile TEXT, revision INTEGER NOT NULL DEFAULT 0)')

    def consent_state(self, session):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO grants(session) VALUES (?)', (session,))
            return db.execute('SELECT profile, revision FROM grants WHERE session=?', (session,)).fetchone()

    def grant_consent(self, session, profile, expected_revision):
        with self.connect() as db:
            return bool(db.execute('UPDATE grants SET profile=? WHERE session=? AND revision=?',
                                   (profile, session, expected_revision)).rowcount)

    def revoke_consent(self, session):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO grants(session) VALUES (?)', (session,))
            db.execute('UPDATE grants SET profile=NULL, revision=revision+1 WHERE session=?', (session,))

    def consent_status(self, session):
        with self.connect() as db:
            row = db.execute('SELECT profile FROM grants WHERE session=?', (session,)).fetchone()
        return bool(row and row[0])

    def revoke_all_consents(self):
        with self.connect() as db:
            db.execute('UPDATE grants SET profile=NULL, revision=revision+1')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def unresolved(self, payload_hash):
        with self.connect() as db:
            row = db.execute('SELECT job FROM unresolved WHERE payload=?', (payload_hash,)).fetchone()
        return row[0] if row else None

    def get(self, job_id):
        with self.connect() as db:
            row = db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def reserve(self, job_id, record):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if 'consent_profile' in record:
                grant = db.execute('SELECT profile, revision FROM grants WHERE session=?',
                                   (record['session'],)).fetchone()
                if grant != (record['consent_profile'], record['consent_revision']):
                    return False
            if db.execute('SELECT job FROM unresolved WHERE payload=?', (record['payload_hash'],)).fetchone():
                return False
            changed = db.execute('INSERT OR IGNORE INTO jobs VALUES (?, ?)',
                                 (job_id, json.dumps(record))).rowcount
            if changed:
                from .studio import check_limit
                if not check_limit(db, record):
                    raise BudgetExceeded()
                if (self.path.parent / 'budget-1usd.enabled').is_file():
                    quote = record.get('quote', {})
                    try:
                        allowed = reserve_budget(db, job_id, quote.get('planning_usd', quote.get('estimated_usd')))
                    except ValueError:
                        allowed = False
                    if not allowed:
                        raise BudgetExceeded()
                db.execute('INSERT INTO unresolved VALUES (?, ?)', (record['payload_hash'], job_id))
        return bool(changed)

    def put(self, job_id, record):
        with self.connect() as db:
            # A second status poll may finish after the first one delivered the result.
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row:
                return
            current = json.loads(row[0])
            if current['state'] == 'COMPLETED' or (
                current['state'] == 'FAILED' and current.get('error') != 'missing_image_dimensions'
            ):
                return
            db.execute('UPDATE jobs SET record=? WHERE id=?', (json.dumps(record), job_id))
            if record['state'] in ('COMPLETED', 'FAILED'):
                db.execute('DELETE FROM unresolved WHERE job=?', (job_id,))


def failure(error, **extra):
    return {'success': False, 'image': None, 'error_type': error, 'error': error,
            'provider': 'fal-safe', **extra}


class Engine:
    def __init__(self, client, journal, consent, session, *, clock=time.monotonic, sleep=time.sleep):
        self.budget = None
        self.client, self.journal, self.consent, self.session = client, journal, consent, session
        self.clock, self.sleep = clock, sleep

    def generate(self, prompt, aspect_ratio=None, *, model=None, settings=None, request_token=None,
                 requested_resolution=None, images=None, mask=None, **kwargs):
        prepared = self.prepare(prompt, aspect_ratio, model=model, settings=settings,
                                requested_resolution=requested_resolution, images=images, mask=mask, **kwargs)
        if 'error_type' in prepared:
            return prepared
        return self._submit(prepared, request_token, images, mask)

    def prepare(self, prompt, aspect_ratio=None, *, model=None, settings=None,
                 requested_resolution=None,
                 images=None, mask=None, image_url=None, reference_image_urls=None, **kwargs):
        if image_url or reference_image_urls:
            return failure('editing_not_supported')
        if kwargs.get('upscale'):
            return failure('upscale_not_supported')
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
            return failure('invalid_prompt')
        if not self.session or self.session == 'default':
            return failure('session_identity_required')
        if settings is not None and not isinstance(settings, dict):
            return failure('invalid_settings', inference_submitted=False)
        try:
            if settings is not None and not isinstance(settings,dict):
                return failure('invalid_settings',inference_submitted=False)
            effective = dict(settings or {})
            if model is not None:
                effective['model'] = model
            if aspect_ratio is not None:
                effective['aspect_ratio'] = aspect_ratio
            # Size explicitly present in an image request must never be silently reduced.
            # This also catches common 8K/4K prompt tokens if an agent omitted the field.
            hints = {int(number) * 1024 for number in re.findall(r'(?<!\w)([248])\s*[kк](?!\w)', prompt, re.I)}
            explicit = re.findall(r'(?<!\d)(\d{3,5})\s*[xх×]\s*(\d{3,5})(?!\d)', prompt, re.I)
            if explicit:
                hints.update(max(int(w), int(h)) for w, h in explicit)
            if hints:
                if len(hints) != 1:
                    raise ValueError('ambiguous_requested_resolution')
                prompt_resolution = next(iter(hints))
                if requested_resolution is not None and requested_resolution != prompt_resolution:
                    raise ValueError('requested_resolution_conflicts_with_prompt')
                requested_resolution = prompt_resolution
            opts=kwargs.get('render',{})
            if 'width' in opts and requested_resolution is not None and max(opts['width'],opts['height'])!=requested_resolution:
                raise ValueError('conflicting_exact_dimensions')
            prepared = prepare_generation(effective, prompt.strip(), images, mask, None if 'width' in opts else requested_resolution)
            from .native_photo import apply
            apply(prepared,kwargs.get('native'))
            if opts:
                from . import render
                render.apply(prepared,opts)
            if prepared['payload'].get('output_format')=='gif':
                frames=prepared['payload'].setdefault('frame_count',4)
                prepared['native']['frame_count']=frames
                if prepared['width']*prepared['height']*frames*prepared['settings']['num_images']>8294400:
                    raise ValueError('gif_frame_pixel_budget')
            if kwargs.get('markup'):
                if (prepared['model'] not in ('openai/gpt-image-2.6/sunburst/edit','openai/gpt-image-2.6/flare/edit')
                        or mask or not images):
                    raise ValueError('unsupported_markup')
                prepared['payload']['markup_image_url']=kwargs['markup']
                prepared['markup']=True
            settings = prepared['settings']
            width, height = prepared['width'], prepared['height']
            if explicit and any((int(w), int(h)) != (width, height) for w, h in explicit):
                raise ValueError('requested_dimensions_conflict_with_saved_aspect_ratio')
        except (ValueError, TypeError) as error:
            return failure(str(error) if isinstance(error, ValueError) else 'invalid_settings',
                           inference_submitted=False)
        return prepared

    def video(self, prompt, limit, request_token=None):
        if not self.session or self.session == 'default':
            return failure('session_identity_required')
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
            return failure('invalid_prompt')
        if type(limit) not in (int, float) or not .001 <= limit <= 10:
            return failure('invalid_cost_limit')
        settings = dict(aspect_ratio='16:9', resolution='580p', quality='standard',
                        num_images=1, output_format='mp4', max_estimate_usd=limit)
        payload = dict(prompt=prompt.strip(), resolution='580p', aspect_ratio='16:9',
                       num_frames=81, frames_per_second=24, num_inference_steps=40,
                       enable_safety_checker=True, enable_output_safety_checker=True)
        return self._submit(dict(model=VIDEO, settings=settings, steps=40, payload=payload,
                                 width=None, height=None, requires_nsfw_flags=False,
                                 safety_policy='wan_input_output'), request_token, None, None)

    def _submit(self, prepared, request_token, images, mask, *, batch=None, switch=None):
        settings = prepared['settings']
        width, height = prepared['width'], prepared['height']
        model, aspect_ratio = prepared['model'], settings['aspect_ratio']
        count = settings['num_images']
        steps = prepared['steps']
        payload = dict(prepared['payload'])
        if model not in (VIDEO,SPECIAL['upscale'],SPECIAL['recraft']):
            payload['sync_mode'] = False
        if (self.journal.path.parent/'budget-1usd.enabled').is_file() and payload.get('enable_safety_checker') is not True:
            return failure('test_mode_requires_explicit_safety_checker', inference_submitted=False)
        if request_token is not None and (not isinstance(request_token, str) or not request_token or len(request_token) > 512):
            return failure('invalid_request_token', inference_submitted=False)
        identity = ['tool_call', self.session, request_token] if request_token is not None else [self.session, model, payload]
        digest = hashlib.sha256(json.dumps(identity,
                                          sort_keys=True).encode()).hexdigest()
        payload_hash = hashlib.sha256(json.dumps([model, payload], sort_keys=True).encode()).hexdigest()
        # Old versions fingerprinted only payload. Keep their unresolved barrier during migration.
        legacy_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        prior = self.journal.get(digest)
        if prior:
            if request_token is not None and payload_hash not in (prior['payload_hash'],prior.get('original_hash')):
                return failure('request_token_reused_with_different_input', inference_submitted=False)
            return self.recover(digest)
        unresolved = self.journal.unresolved(payload_hash) or (self.journal.unresolved(legacy_hash) if model == MODEL else None)
        if unresolved:
            return self.recover(unresolved)
        limit=settings['max_estimate_usd']
        policy=self.budget if request_token and model!=VIDEO else None
        quote_limit=10 if policy else limit
        extra_notice=''
        detail={}
        try:
            if policy and not policy.active():
                return failure('settings_changed_request_new_confirmation',inference_submitted=False)
            quote=batch[0] if batch is not None and type(self.client) is Client else self.client.quote(payload,model=model,max_estimate_usd=quote_limit)
            if policy:
                from .cost_policy import breakdown, cheaper, explanation
                detail=breakdown(quote,limit)
                if switch:
                    if switch[0]!=quote:
                        return failure('price_changed_request_new_confirmation',inference_submitted=False)
                    extra_notice=switch[1]
                if detail['excess_usd'] and batch is None and not switch:
                    extra_notice=f"Исходная модель {model}. "+explanation(quote,limit)
                    choice=cheaper(self,[(prepared,images or [],quote)],mask)
                    if choice:
                        alternative,_,price=choice[0]
                        return self._submit(alternative,request_token,images,mask,
                            switch=(price,extra_notice+'Предлагается более дешёвая модель. ',payload_hash))
                if detail['planning_usd']>policy.ceiling:
                    return failure('estimate_exceeds_local_limit',inference_submitted=False,
                                   ceiling_usd=policy.ceiling,**detail)
                if detail['excess_usd'] and batch is None:
                    from .studio import options, totals
                    from decimal import Decimal
                    cap=options(self.journal,self.session)['cap']
                    if cap is not None:
                        with self.journal.connect() as db:
                            if totals(db,self.session)[1]+Decimal(str(detail['planning_usd']))>Decimal(str(cap)):
                                return failure('local_budget_exhausted_or_invalid',inference_submitted=False,**detail)
        except SafeError as error:
            return failure(str(error), inference_submitted=False)
        profile = {'model': model, 'steps': steps, 'quality': settings['quality'],
                   'width': width, 'height': height, 'num_images': count,
                   'resolution': settings['resolution'], 'aspect_ratio': aspect_ratio,
                   'reference_count':len(images or []), 'mask':bool(mask),
                   'safety_policy':prepared['safety_policy'],
                   'output_format': settings['output_format'],
                   'tariff':{key:quote.get(key) for key in ('currency','unit','unit_price','tariff_signature')},
                   'max_estimate_usd': settings['max_estimate_usd']}
        if prepared.get('native') or prepared.get('markup'):
            profile['native']=prepared.get('native',{})
            profile['markup']=bool(prepared.get('markup'))
        profile_hash = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
        previous_profile, revision = self.journal.consent_state(self.session)
        size_label = 'Размер по параметрам инструмента' if model in SPECIAL.values() else 'Видео 580p, 16:9, 81 кадр, 24 кадра/с' if model == VIDEO else (f'{width}×{height}' if width and height else
                      ('0.5K' if settings['resolution']==512 else f'{settings["resolution"]//1024}K')+' (уровень площади)')
        price_label = (f'{quote["unit_price"]} USD/MP; {quote["rounded_megapixels"]} MP с округлением вверх'
                       if 'rounded_megapixels' in quote else
                       f'Расчёт FAL по входным данным; резерв 2×: {quote.get("planning_usd")} USD')
        if quote.get('pricing_source')=='reviewed_unit_schedule':
            price_label=(f"Оценка по тарифу FAL, до {quote['planned_units']} ед. × ${quote['unit_price']}. "
                         f"Резерв ${quote['planning_usd']}. Точный расчёт FAL недоступен.")
        if payload.get('output_format')=='gif':
            price_label=f"GIF, {payload['frame_count']} кадров. Резерв 8×: ${quote['planning_usd']}. Списание может превысить оценку."
        if model == 'fal-ai/flux-2/klein/9b/edit':
            price_label += ' с учётом входных фото'
        if model == VIDEO:
            price_label = f"{quote['unit_price']} USD за ролик"
        from .routing import geometry_notice
        notice = (('Размер результата может отличаться от запроса. ' if geometry_notice(model) else '') + f'FAL: {count} шт.; оценка {quote["estimated_usd"]} USD за запрос.\n'
                  f'{size_label}, {settings["output_format"].upper()}; фильтр ВКЛЮЧЁН; без дополнительного апскейла.\n'
                  f'Модель: {model}; качество: {settings["quality"]}'+(f', {steps} шагов' if steps else '')+'.\n'
                  f'Референсов: {len(images or [])}; маска: {"да" if mask else "нет"}.\n'
                  f'Цена: {price_label}. Порог за запрос: {settings["max_estimate_usd"]} USD.\n'
                  'Это оценка по текущему тарифу, не жёсткий лимит биллинга FAL. '
                  'Разрешить эту и следующие запрошенные вами генерации В ЭТОМ ЧАТЕ без повторного '
                  'подтверждения при тех же модели, качестве, размере, количестве, формате и тарифе? '
                  'Каждый новый запрос оплачивается отдельно. При изменении параметров или тарифа '
                  'согласие будет запрошено снова. Автоматического повтора отправки нет.\n'
                  'Промпт (данные изображения):\n' + json.dumps(payload['prompt'], ensure_ascii=False))
        if model == VIDEO:
            notice = notice.split('Разрешить эту')[0] + 'Разрешить одно видео?\n' + json.dumps(payload['prompt'], ensure_ascii=False)
        if batch is not None:
            if batch != (quote, (previous_profile, revision)):
                return failure('batch_quote_or_settings_changed', inference_submitted=False)
            # Journal.reserve still checks this revision atomically. No reusable grant.
            profile_hash = previous_profile
        custom = 'native' in profile
        if custom:
            notice = notice.split('Разрешить эту')[0] + 'Только этот запрос. Разметка PNG: ' + ('да' if profile['markup'] else 'нет') + '\n' + json.dumps(profile['native'],ensure_ascii=False) + '\n' + json.dumps(payload['prompt'],ensure_ascii=False)
        once=bool(extra_notice) or custom
        if extra_notice:
            if not custom:
                notice=notice.split('Разрешить эту')[0]+json.dumps(payload['prompt'],ensure_ascii=False)
            notice=extra_notice+'Разрешить только этот запрос без изменения лимитов?\n'+notice
        if prepared.get('outside_stack'):
            notice='Разовый инструмент вне набора. Набор и лимиты не изменятся.\n'+notice
        chat_scope=policy.scope if policy and batch is None and not prepared.get('outside_stack') else None
        if quote.get('pricing_source')=='reviewed_unit_schedule' or payload.get('output_format')=='gif':
            chat_scope=None
            once=True
        if chat_scope:
            profile_hash,terms=chat_scope
            if previous_profile==profile_hash and detail.get('excess_usd'):
                return failure('estimate_exceeds_local_limit',inference_submitted=False,**detail)
            once=False
            notice=terms+extra_notice+notice[notice.index('FAL: '):].split('Это оценка по текущему тарифу')[0]+'Оценка не гарантирует сумму списания.'
            notice+= '\n'+json.dumps([profile.get('native',{}),payload['prompt']],ensure_ascii=False)
        needs_consent = batch is None and (once or model == VIDEO or previous_profile != profile_hash)
        if needs_consent and self.consent(notice) != 'accept':
            return failure('cost_consent_declined', inference_submitted=False,**detail)
        try:
            if self.client.quote(payload, model=model, max_estimate_usd=quote_limit) != quote:
                self.journal.revoke_consent(self.session)
                return failure('price_changed_request_new_confirmation', inference_submitted=False)
        except SafeError as error:
            return failure(str(error), inference_submitted=False)
        if policy and not policy.active():
            return failure('settings_changed_request_new_confirmation',inference_submitted=False)
        if once and batch is None:
            # One request only. Journal.reserve still compares the original grant and revision.
            profile_hash=previous_profile
        if needs_consent and not once and not self.journal.grant_consent(self.session, profile_hash, revision):
            return failure('settings_changed_request_new_confirmation', inference_submitted=False)
        record = {'state': 'SUBMITTING', 'model': model, 'aspect_ratio': aspect_ratio,
                  'quote': quote, 'safety_checker': True, 'created_at': time.time(),
                  'payload_hash': payload_hash, 'requested_size': {'width':width,'height':height},
                  'safety_policy':prepared['safety_policy'], 'requires_nsfw_flags':prepared['requires_nsfw_flags'],
                  'reference_count':len(images or []),
                  'num_images': count, 'settings': settings, 'session': self.session,
                  'consent_profile': profile_hash, 'consent_revision': revision}
        if getattr(self.client,'vault',None) is not None:
            record['private_media']=True
        if once or (batch is not None and (prepared.get('order_only') or not (policy and policy.scope))):
            record['one_time']=True
        if switch:
            record['original_hash']=switch[2]
        from .studio import options
        if options(self.journal, self.session)['remember']:
            record['prompt'] = payload['prompt']
        # Durable reservation before POST; concurrent retries cannot both submit.
        try:
            reserved = self.journal.reserve(digest, record)
        except BudgetExceeded:
            return failure('local_budget_exhausted_or_invalid', inference_submitted=False)
        if not reserved:
            prior_job = self.journal.unresolved(payload_hash)
            existing = self.journal.get(digest)
            if request_token is not None and existing and existing['payload_hash'] != payload_hash:
                return failure('request_token_reused_with_different_input', inference_submitted=False)
            if prior_job or existing:
                return self.recover(prior_job or digest)
            return failure('settings_changed_request_new_confirmation', inference_submitted=False)
        try:
            receipt = self.client.request('POST', QUEUE + model, payload)
            status_url, response_url = queue_urls(receipt.get('request_id'),
                                                 receipt.get('status_url'), receipt.get('response_url'), model)
            record.update(state='PENDING', request_id=receipt['request_id'],
                          status_url=status_url, response_url=response_url)
            self.journal.put(digest, record)
        except SafeError as error:
            record.update(state='SUBMISSION_UNKNOWN', error=str(error))
            self.journal.put(digest, record)
            return failure('submission_unknown_do_not_resubmit', job_id=digest,
                           inference_submitted='unknown')
        return self.recover(digest)

    def recover(self, job_id, *, wait_seconds=40):
        if not isinstance(job_id, str) or not re.fullmatch(r'[a-f0-9]{64}', job_id):
            return failure('invalid_job_id')
        record = self.journal.get(job_id)
        if not record:
            return failure('job_not_found')
        if not record.get('session') or record['session'] != self.session:
            return failure('job_not_found_in_this_chat', inference_submitted=False)
        if record['state'] == 'COMPLETED':
            return record['result']
        if record['state'] in ('SUBMITTING', 'SUBMISSION_UNKNOWN'):
            return failure('submission_unknown_do_not_resubmit', job_id=job_id,
                           inference_submitted='unknown')
        if record['state'] == 'FAILED' and record.get('error') != 'missing_image_dimensions':
            return failure(record.get('error', 'generation_failed'), job_id=job_id,
                           request_id=record.get('request_id'), inference_submitted=True)
        end = self.clock() + wait_seconds
        try:
            status_url, response_url = queue_urls(record['request_id'], record['status_url'], record['response_url'], record['model'])
            while True:
                status = self.client.request('GET', status_url)
                if status.get('status') == 'COMPLETED':
                    result = self.client.request('GET', response_url)
                    if record['model'] == VIDEO:
                        video = result.get('video')
                        if (result.get('error') or not isinstance(video, dict)
                                or not media_url(video.get('url'))
                                or video.get('content_type') not in (None, 'video/mp4')
                                or result.get('has_nsfw_concepts', False) is not False):
                            raise SafeError('invalid_or_failed_generation_result')
                        response = dict(success=True, video=video['url'], job_id=job_id,
                                        request_id=record['request_id'], model=VIDEO,
                                        provider='fal-safe', modality='video', safety_checker=True,
                                        estimated_cost=record['quote'], actual_cost=None)
                        record.update(state='COMPLETED', result=response)
                        self.journal.put(job_id, record)
                        return response
                    images, flags = result.get('images'), result.get('has_nsfw_concepts')
                    count = record.get('num_images', 1)
                    if record['model'] in (SPECIAL['upscale'],SPECIAL['clarity']) and isinstance(result.get('image'),dict):
                        images=[result['image']]
                    if record['model']==SPECIAL['layers'] and isinstance(images,list) and 1<=len(images)<=11:
                        count=len(images)
                    partial=(record['model'] not in SPECIAL.values() and isinstance(images,list)
                             and 0<len(images)<count)
                    expected=count
                    if partial:
                        count=len(images)
                    needs_flags = record.get('requires_nsfw_flags', True)
                    if (result.get('error') or ((needs_flags or flags is not None)
                            and (not isinstance(flags, list) or len(flags) != count
                                 or any(type(flag) is not bool for flag in flags)))):
                        raise SafeError('invalid_or_failed_generation_result')
                    if flags and any(flags):
                        raise SafeError('content_blocked_by_safety_checker')
                    if (not isinstance(images, list) or len(images) != count
                            or any(not isinstance(image, dict) or not media_url(image.get('url')) for image in images)):
                        raise SafeError('invalid_image_result')
                    local=[]
                    for item in images:
                        if record.get('private_media'):
                            from .privacy import Vault
                            try:
                                vault=self.client.vault or Vault(self.client.key,self.journal.path.parent)
                                if record.get('settings',{}).get('output_format')=='svg':
                                    path,(item['width'],item['height'])=vault.save(item['url'],svg=True)
                                else:
                                    path,(item['width'],item['height'])=vault.save(item['url'])
                                local.append(str(path))
                            except Exception:
                                raise SafeError('private_result_not_ready') from None
                        if record.get('settings',{}).get('output_format')=='svg':
                            for k in ('width','height'):
                                if type(item.get(k)) is not int or item[k]<=0:
                                    item[k]=None
                            continue
                        if any(type(item.get(k)) is not int or item[k] <= 0 for k in ('width','height')):
                            try:
                                item['width'],item['height']=image_dimensions(item['url'])
                            except Exception:
                                raise SafeError('missing_image_dimensions') from None
                    image = images[0]
                    clean_images = [{k: item[k] for k in ('url', 'width', 'height')} for item in images]
                    response = {'success': True, 'image': image['url'], 'images': clean_images, 'model': record['model'],
                                'provider': 'fal-safe', 'aspect_ratio': record['aspect_ratio'],
                                'modality': 'edit' if record.get('reference_count') else 'text', 'request_id': record['request_id'], 'job_id': job_id,
                                'safety_checker': True, 'has_nsfw_concepts': flags,
                                'safety_policy':record.get('safety_policy','enable_safety_checker_true'),
                                'width': image['width'], 'height': image['height'],
                                'requested_size': record['requested_size'],
                                'size_matches_request': (all(item[k] == record['requested_size'][k]
                                                            for item in images for k in ('width', 'height'))
                                     if all(record['requested_size'].get(k) is not None for k in ('width','height')) else None),
                                'estimated_cost': record['quote'], 'actual_cost': None,
                                'cost_consent': 'one_time' if record.get('one_time') else 'chat_profile', 'upscaled': False}
                    if partial:
                        response.update(partial=True,expected_images=expected,received_images=count,
                                        retry_generation=False)
                    if local:
                        response['local_files']=local
                        response['display_hint']='Use local_files for display. CDN links are owner-only.'
                    if record['model'] in (SPECIAL['upscale'],SPECIAL['clarity']):
                        response['upscaled']=True
                    if record['model']==SPECIAL['layers']:
                        response['modality']='layers'
                    if type(result.get('seed')) is int:
                        response['seed']=result['seed']
                    if isinstance(result.get('description'),str):
                        response['model_description']=result['description'][:4000]
                    response['output_format']=record.get('settings',{}).get('output_format')
                    record.update(state='COMPLETED', result=response)
                    self.journal.put(job_id, record)
                    return response
                if status.get('status') not in ('IN_QUEUE', 'IN_PROGRESS'):
                    raise SafeError('unexpected_queue_state')
                if self.clock() >= end:
                    break
                self.sleep(2)
        except SafeError as error:
            message = str(error)
            # Missing dimensions can be transient. Keep the PENDING receipt and
            # unresolved reservation so a fresh tool token can only poll it.
            if message in ('content_blocked_by_safety_checker', 'invalid_or_failed_generation_result',
                           'invalid_image_result'):
                record.update(state='FAILED', error=message)
                self.journal.put(job_id, record)
            return failure(message, job_id=job_id, request_id=record['request_id'],
                           inference_submitted=True, retry='Use fal_safe_status; never submit again blindly.')
        return failure('generation_pending', job_id=job_id, request_id=record['request_id'],
                       inference_submitted=True, retry='Use fal_safe_status; do not generate again.')
