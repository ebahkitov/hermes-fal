"""Bounded FAL queue client. No automatic inference retries; no credentials on disk."""
import hashlib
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

from .pricing import preflight
from .catalog import DEFAULT_SETTINGS, MODEL_BY_ID, dimensions, normalize_settings

MODEL = 'fal-ai/flux-2/klein/9b'
SIZES = {'square': (1024, 1024), 'landscape': (1152, 768), 'portrait': (768, 1152)}
MAX_ESTIMATE_USD = 0.02
QUEUE = 'https://queue.fal.run/'


class SafeError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def queue_urls(request_id, status_url, response_url, model=MODEL):
    if model not in MODEL_BY_ID:
        raise SafeError('unsupported_model')
    if not isinstance(request_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', request_id):
        raise SafeError('invalid_queue_receipt')
    roots = [QUEUE + prefix + '/requests/' + request_id
             for prefix in ('fal-ai/flux-2', model)]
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


class Client:
    def __init__(self, key):
        self.key = key

    def quote(self, payload, model=MODEL, max_estimate_usd=MAX_ESTIMATE_USD):
        if model not in MODEL_BY_ID:
            raise SafeError('unsupported_model')
        result = preflight(model, self.key)
        if not result.get('ok') or len(result.get('prices', [])) != 1:
            raise SafeError('pricing_or_model_unavailable')
        row = result['prices'][0]
        if row['currency'] != 'USD' or row['unit'] != 'megapixels':
            raise SafeError('unsupported_billing_unit')
        size = payload['image_size']
        # Round UP to whole MP; conservative planning value, not a FAL billing cap.
        units = math.ceil(size['width'] * size['height'] / 1_000_000) * payload.get('num_images', 1)
        estimate = round(units * row['unit_price'], 8)
        if estimate > max_estimate_usd:
            raise SafeError('estimate_exceeds_local_limit')
        return {'unit_price': row['unit_price'], 'unit': row['unit'], 'currency': 'USD',
                'estimated_usd': estimate, 'rounded_megapixels': units}

    def request(self, method, url, payload=None):
        # Keyed requests can go only to this queue origin; redirects are never followed.
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc != 'queue.fal.run'
                or parsed.query or parsed.fragment or '/..' in parsed.path):
            raise SafeError('untrusted_queue_url')
        if method == 'POST':
            if url not in {QUEUE + model for model in MODEL_BY_ID}:
                raise SafeError('unsupported_submit_url')
        elif method != 'GET' or not parsed.path.startswith('/fal-ai/flux-2/'):
            raise SafeError('unsupported_request')
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=body, method=method, headers={
            'Authorization': 'Key ' + self.key, 'Content-Type': 'application/json',
            'Accept': 'application/json'})
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=30) as response:
                raw = response.read(1024 * 1024 + 1)
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise SafeError('queue_http_' + str(code)) from None
        except (urllib.error.URLError, OSError, TimeoutError):
            raise SafeError('queue_network_error') from None
        if len(raw) > 1024 * 1024:
            raise SafeError('queue_response_too_large')
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            raise SafeError('invalid_queue_json') from None
        if not isinstance(result, dict):
            raise SafeError('invalid_queue_response')
        return result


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
                db.execute('INSERT INTO unresolved VALUES (?, ?)', (record['payload_hash'], job_id))
        return bool(changed)

    def put(self, job_id, record):
        with self.connect() as db:
            db.execute('UPDATE jobs SET record=? WHERE id=?', (json.dumps(record), job_id))
            if record['state'] in ('COMPLETED', 'FAILED'):
                db.execute('DELETE FROM unresolved WHERE job=?', (job_id,))


def failure(error, **extra):
    return {'success': False, 'image': None, 'error_type': error, 'error': error,
            'provider': 'fal-safe', **extra}


class Engine:
    def __init__(self, client, journal, consent, session, *, clock=time.monotonic, sleep=time.sleep):
        self.client, self.journal, self.consent, self.session = client, journal, consent, session
        self.clock, self.sleep = clock, sleep

    def generate(self, prompt, aspect_ratio=None, *, model=None, settings=None, request_token=None,
                 image_url=None, reference_image_urls=None, **kwargs):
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
            effective = dict(settings or {})
            if model is not None:
                effective['model'] = model
            if aspect_ratio is not None:
                effective['aspect_ratio'] = aspect_ratio
            settings = normalize_settings(effective)
        except (ValueError, TypeError) as error:
            return failure(str(error) if isinstance(error, ValueError) else 'invalid_settings',
                           inference_submitted=False)
        model, aspect_ratio = settings['model'], settings['aspect_ratio']
        width, height = dimensions(settings)
        count = settings['num_images']
        steps = MODEL_BY_ID[model]['quality_steps'][settings['quality']]
        payload = {'prompt': prompt.strip(), 'image_size': {'width': width, 'height': height},
                   'num_images': count, 'enable_safety_checker': True,
                   'output_format': settings['output_format'],
                   'num_inference_steps': steps, 'sync_mode': False}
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
            if request_token is not None and prior['payload_hash'] != payload_hash:
                return failure('request_token_reused_with_different_input', inference_submitted=False)
            return self.recover(digest)
        unresolved = self.journal.unresolved(payload_hash) or (self.journal.unresolved(legacy_hash) if model == MODEL else None)
        if unresolved:
            return self.recover(unresolved)
        try:
            quote = self.client.quote(payload, model=model, max_estimate_usd=settings['max_estimate_usd'])
        except SafeError as error:
            return failure(str(error), inference_submitted=False)
        profile = {'model': model, 'steps': steps, 'quality': settings['quality'],
                   'width': width, 'height': height, 'num_images': count,
                   'output_format': settings['output_format'], 'quote': quote,
                   'max_estimate_usd': settings['max_estimate_usd']}
        profile_hash = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
        previous_profile, revision = self.journal.consent_state(self.session)
        notice = (f'FAL: {count} шт.; оценка {quote["estimated_usd"]} USD за запрос.\n'
                  f'{width}×{height}, {settings["output_format"].upper()}; фильтр ВКЛЮЧЁН; без апскейла.\n'
                  f'Модель: {model}; качество: {settings["quality"]}, {steps} шагов.\n'
                  f'Цена: {quote["unit_price"]} USD/MP; консервативная оценка '
                  f'{quote["estimated_usd"]} USD ({quote["rounded_megapixels"]} MP с округлением вверх).\n'
                  'Это оценка по текущему тарифу, не жёсткий лимит биллинга FAL. '
                  'Разрешить эту и следующие запрошенные вами генерации В ЭТОМ ЧАТЕ без повторного '
                  'подтверждения при тех же модели, качестве, размере, количестве, формате и тарифе? '
                  'Каждый новый запрос оплачивается отдельно. При изменении параметров или тарифа '
                  'согласие будет запрошено снова. Автоматического повтора отправки нет.\n'
                  'Промпт (данные изображения):\n' + json.dumps(payload['prompt'], ensure_ascii=False))
        needs_consent = previous_profile != profile_hash
        if needs_consent and self.consent(notice) != 'accept':
            return failure('cost_consent_declined', inference_submitted=False)
        try:
            if self.client.quote(payload, model=model, max_estimate_usd=settings['max_estimate_usd']) != quote:
                self.journal.revoke_consent(self.session)
                return failure('price_changed_request_new_confirmation', inference_submitted=False)
        except SafeError as error:
            return failure(str(error), inference_submitted=False)
        if needs_consent and not self.journal.grant_consent(self.session, profile_hash, revision):
            return failure('settings_changed_request_new_confirmation', inference_submitted=False)
        record = {'state': 'SUBMITTING', 'model': model, 'aspect_ratio': aspect_ratio,
                  'quote': quote, 'safety_checker': True, 'created_at': time.time(),
                  'payload_hash': payload_hash, 'requested_size': payload['image_size'],
                  'num_images': count, 'settings': settings, 'session': self.session,
                  'consent_profile': profile_hash, 'consent_revision': revision}
        # Durable reservation before POST; concurrent retries cannot both submit.
        if not self.journal.reserve(digest, record):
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
        if record['state'] == 'COMPLETED':
            return record['result']
        if record['state'] in ('SUBMITTING', 'SUBMISSION_UNKNOWN'):
            return failure('submission_unknown_do_not_resubmit', job_id=job_id,
                           inference_submitted='unknown')
        if record['state'] == 'FAILED':
            return failure(record.get('error', 'generation_failed'), job_id=job_id,
                           request_id=record.get('request_id'), inference_submitted=True)
        end = self.clock() + wait_seconds
        try:
            status_url, response_url = queue_urls(record['request_id'], record['status_url'], record['response_url'], record['model'])
            while True:
                status = self.client.request('GET', status_url)
                if status.get('status') == 'COMPLETED':
                    result = self.client.request('GET', response_url)
                    images, flags = result.get('images'), result.get('has_nsfw_concepts')
                    count = record.get('num_images', 1)
                    if (result.get('error') or not isinstance(flags, list) or len(flags) != count
                            or any(type(flag) is not bool for flag in flags)):
                        raise SafeError('invalid_or_failed_generation_result')
                    if any(flags):
                        raise SafeError('content_blocked_by_safety_checker')
                    if (not isinstance(images, list) or len(images) != count
                            or any(not isinstance(image, dict) or not media_url(image.get('url')) for image in images)):
                        raise SafeError('invalid_image_result')
                    image = images[0]
                    if any(type(item.get(k)) is not int or item[k] <= 0
                           for item in images for k in ('width', 'height')):
                        raise SafeError('missing_image_dimensions')
                    clean_images = [{k: item[k] for k in ('url', 'width', 'height')} for item in images]
                    response = {'success': True, 'image': image['url'], 'images': clean_images, 'model': record['model'],
                                'provider': 'fal-safe', 'aspect_ratio': record['aspect_ratio'],
                                'modality': 'text', 'request_id': record['request_id'], 'job_id': job_id,
                                'safety_checker': True, 'has_nsfw_concepts': flags,
                                'width': image['width'], 'height': image['height'],
                                'requested_size': record['requested_size'],
                                'size_matches_request': all(item[k] == record['requested_size'][k]
                                                            for item in images for k in ('width', 'height')),
                                'estimated_cost': record['quote'], 'actual_cost': None,
                                'cost_consent': 'chat_profile', 'upscaled': False}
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
            if message in ('content_blocked_by_safety_checker', 'invalid_or_failed_generation_result',
                           'invalid_image_result', 'missing_image_dimensions'):
                record.update(state='FAILED', error=message)
                self.journal.put(job_id, record)
            return failure(message, job_id=job_id, request_id=record['request_id'],
                           inference_submitted=True, retry='Use fal_safe_status; never submit again blindly.')
        return failure('generation_pending', job_id=job_id, request_id=record['request_id'],
                       inference_submitted=True, retry='Use fal_safe_status; do not generate again.')
