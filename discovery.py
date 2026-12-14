"""Read-only discovery and user-selected quick-menu models. Never submits inference.

New catalog entries are informational until their adapter is reviewed in this
plugin. Refreshing metadata/prices never adds a model to a saved quick menu.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
import hashlib
import math
from pathlib import Path
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

TTL_SECONDS = 12 * 60 * 60
API_ROOT = 'https://api.fal.ai/v1/'
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
GENERATE_ONLY = frozenset({'fal-ai/flux/schnell', 'fal-ai/flux/dev', 'fal-ai/flux/krea',
                           'fal-ai/z-image/turbo', 'fal-ai/qwen-image', 'fal-ai/flux-2',
                           'fal-ai/flux-2/klein/9b/base'})
KNOWN_PAIRS = {
    **dict.fromkeys(GENERATE_ONLY),
    'google/nano-banana-3': 'google/nano-banana-3/edit',
    'openai/gpt-image-2.6/sunburst/text-to-image': 'openai/gpt-image-2.6/sunburst/edit',
    'openai/gpt-image-2.6/flare/text-to-image': 'openai/gpt-image-2.6/flare/edit',
    'bytedance/seedream/v5/pro/text-to-image': 'bytedance/seedream/v5/pro/edit',
    'fal-ai/flux-2/klein/9b': 'fal-ai/flux-2/klein/9b/edit',
    'openai/gpt-image-2': 'openai/gpt-image-2/edit',
    'openai/gpt-image-2.5/sunburst/text-to-image': 'openai/gpt-image-2.5/sunburst/edit',
    'openai/gpt-image-2.5/flare/text-to-image': 'openai/gpt-image-2.5/flare/edit',
    'fal-ai/nano-banana-pro':'fal-ai/nano-banana-pro/edit',
}
DEFAULT_ENABLED_IDS = (
    'google/nano-banana-3',
    'openai/gpt-image-2.6/sunburst/text-to-image',
    'fal-ai/flux/schnell',
    'bytedance/seedream/v5/pro/text-to-image',
    'fal-ai/flux-2/klein/9b',
)
UNSUPPORTED_REASONS = {
    # Its edit endpoint estimates successfully, but the paired generation endpoint
    # currently returns not_supported. Do not treat 0.08 USD/unit as a quote.
    'fal-ai/nano-banana-2': 'generation_estimate_not_supported',
}
QUERIES = ('nano banana', 'gpt image', 'seedream', 'flux-2/klein/9b')


class DiscoveryError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def valid_id(value):
    return (isinstance(value, str) and len(value) <= 240 and '/' in value
            and re.fullmatch(r'[a-z0-9][a-z0-9._/-]*', value) is not None
            and all(part not in ('', '.', '..') for part in value.split('/')))


def read_catalog(resource, params, key):
    """Only fixed Platform API GET origins; credentials never follow redirects."""
    if resource not in ('models', 'models/pricing'):
        raise DiscoveryError('unsupported_catalog_resource')
    request = urllib.request.Request(API_ROOT + resource + '?' + urllib.parse.urlencode(params, doseq=True),
        headers={'Authorization': 'Key ' + key, 'Accept': 'application/json'}, method='GET')
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=20) as reply:
            data = reply.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise DiscoveryError('catalog_http_' + str(code)) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise DiscoveryError('catalog_network_error') from None
    if len(data) > MAX_RESPONSE_BYTES:
        raise DiscoveryError('catalog_response_too_large')
    try:
        value = json.loads(data)
    except (ValueError, UnicodeError):
        raise DiscoveryError('invalid_catalog_json') from None
    if not isinstance(value, dict):
        raise DiscoveryError('invalid_catalog_shape')
    return value


def load_contract(endpoint):
    """Fetch one public schema from the fixed FAL origin; no API key is sent."""
    if not valid_id(endpoint):
        raise DiscoveryError('invalid_contract_endpoint')
    url = 'https://fal.ai/api/openapi/queue/openapi.json?' + urllib.parse.urlencode({'endpoint_id': endpoint})
    request = urllib.request.Request(url, headers={'Accept': 'application/json'}, method='GET')
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=20) as reply:
            data = reply.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise DiscoveryError('contract_http_' + str(code)) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise DiscoveryError('contract_network_error') from None
    if len(data) > MAX_RESPONSE_BYTES:
        raise DiscoveryError('contract_response_too_large')
    try:
        value = json.loads(data)
    except (ValueError, UnicodeError):
        raise DiscoveryError('invalid_contract_json') from None
    if not isinstance(value, dict):
        raise DiscoveryError('invalid_contract_shape')
    return value


def reviewed_contract_options(endpoint, schema):
    from .contracts import validate_contract, supported_contract_options
    return supported_contract_options(endpoint, validate_contract(endpoint, schema))


def family(model_id):
    if 'nano-banana' in model_id:
        return 'Nano Banana'
    if 'gpt-image' in model_id:
        return 'GPT Image'
    if 'seedream' in model_id:
        return 'Seedream'
    if model_id.startswith('fal-ai/flux-2/klein/'):
        return 'FLUX.2 klein'
    if model_id in GENERATE_ONLY:
        return model_id.split('/')[-1].upper()
    return None


def hierarchy(model_id):
    """Stable display grouping: family → model version → named variant.

    Endpoint IDs remain authoritative. Group labels never select a model or
    translate an unsupported new version into an older reviewed adapter.
    """
    group = family(model_id)
    version, variant = 'Другая версия', 'Стандарт'
    if group == 'GPT Image':
        match = re.search(r'gpt-image-(\d+(?:\.\d+)?)', model_id)
        if match:
            version = match[1] if '.' in match[1] else match[1] + '.0'
        if '/sunburst/' in model_id:
            variant = 'Sunburst'
        elif '/flare/' in model_id:
            variant = 'Flare'
    elif group == 'Nano Banana':
        match = re.search(r'nano-banana(?:-(\d+(?:\.\d+)?|pro|lite))?(?:/|$)', model_id)
        if match:
            version = (match[1] or '1').title()
    elif group == 'Seedream':
        match = re.search(r'/seedream/v(\d+(?:\.\d+)?)(?:/(pro|flash|lite))?', model_id)
        if match:
            version = match[1]
            variant = match[2].title() if match[2] else 'Стандарт'
    elif group == 'FLUX.2 klein':
        version = '2'
        match = re.search(r'/klein/([^/]+)', model_id)
        variant = 'klein ' + (match[1].upper() if match else '')
        if '/base' in model_id:
            variant += ' Base'
    return {'family': group, 'version': version, 'variant': variant}


def _supported_models():
    # Import lazily: the metadata reader must not initialize the Hermes plugin.
    from .catalog import MODEL_BY_ID
    return {key: value for key, value in MODEL_BY_ID.items()
            if key in GENERATE_ONLY or (key in KNOWN_PAIRS and value.get('editing') is True)}


class Discovery:
    def __init__(self, directory, keygetter, *, supported_models=None, previewer=None, fetch=read_catalog,
                 contractloader=load_contract, contractvalidator=reviewed_contract_options, clock=time.time):
        self.keygetter, self.fetch, self.clock = keygetter, fetch, clock
        self.supported_models = supported_models
        self.previewer = previewer
        self.contractloader, self.contractvalidator = contractloader, contractvalidator
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'catalog.sqlite3'
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, value TEXT NOT NULL)')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=20)) as db, db:
            yield db

    def _supported(self):
        models = _supported_models() if self.supported_models is None else self.supported_models
        return {key: value for key, value in models.items() if key in KNOWN_PAIRS}

    def _read(self, name, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM state WHERE name=?', (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def _write(self, name, value):
        with self.connect() as db:
            db.execute('INSERT INTO state VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',
                       (name, json.dumps(value, ensure_ascii=False)))

    def _pages(self, query, key):
        result, cursor, seen = [], None, set()
        for _ in range(20):
            params = {'q': query, 'status': 'active', 'limit': 100}
            if cursor:
                params['cursor'] = cursor
            page = self.fetch('models', params, key)
            if not isinstance(page.get('models'), list):
                raise DiscoveryError('invalid_catalog_shape')
            result.extend(page['models'])
            if not page.get('has_more'):
                return result
            cursor = page.get('next_cursor')
            if not isinstance(cursor, str) or not cursor or len(cursor) > 4096 or cursor in seen:
                raise DiscoveryError('invalid_catalog_cursor')
            seen.add(cursor)
        raise DiscoveryError('catalog_page_limit')

    def rates(self, ids, key, *, isolate_missing=False):
        prices, price_error = {}, None
        from collections import deque
        pending=deque(ids[i:i+50] for i in range(0,len(ids),50))
        splits=3 if isolate_missing else 0
        while pending:
            group=pending.popleft()
            try:
                page = self.fetch('models/pricing', {'endpoint_id': group}, key)
                if not isinstance(page.get('prices'), list):
                    raise DiscoveryError('invalid_pricing_shape')
                for item in page['prices']:
                    if not isinstance(item, dict) or item.get('endpoint_id') not in group:
                        continue
                    amount, unit, currency = item.get('unit_price'), item.get('unit'), item.get('currency')
                    if (type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0
                            or not isinstance(unit, str) or not unit.strip()
                            or not isinstance(currency, str) or re.fullmatch(r'[A-Z]{3}', currency) is None):
                        continue
                    prices.setdefault(item['endpoint_id'], []).append({'unit_price': amount, 'unit': unit,
                                                                      'currency': currency})
            except DiscoveryError as error:
                price_error = str(error)
                if price_error=='catalog_http_404' and len(group)>1 and splits:
                    mid=len(group)//2
                    pending.extend([group[:mid],group[mid:]])
                    splits-=1
                elif isolate_missing and price_error!='catalog_http_404':
                    break
        return prices, price_error

    def _refresh(self, key):
        with ThreadPoolExecutor(max_workers=4) as executor:
            pages = list(executor.map(lambda query: self._pages(query, key), QUERIES))
        extra = sorted(set(self._supported()).intersection(GENERATE_ONLY))
        if extra:
            page = self.fetch('models', {'endpoint_id': extra, 'status': 'active', 'limit': 100}, key)
            if not isinstance(page.get('models'), list):
                raise DiscoveryError('invalid_catalog_shape')
            pages.append(page['models'])
        metadata = {}
        for page in pages:
            for item in page:
                if not isinstance(item, dict) or not valid_id(item.get('endpoint_id')):
                    continue
                info = item.get('metadata')
                if not isinstance(info, dict) or info.get('status') != 'active':
                    continue
                model_id = item['endpoint_id']
                if model_id in GENERATE_ONLY and model_id not in extra:
                    continue
                if family(model_id) is None or info.get('category') not in ('text-to-image', 'image-to-image', 'image-editing'):
                    continue
                metadata[model_id] = {'id': model_id, 'display': str(info.get('display_name') or model_id)[:200],
                                      'category': info['category'], 'description': str(info.get('description') or '')[:1600]}
        models = []
        for model_id, info in metadata.items():
            if info['category'] != 'text-to-image':
                continue
            candidates = [model_id + '/edit']
            if model_id.endswith('/text-to-image'):
                candidates.insert(0, model_id[:-len('/text-to-image')] + '/edit')
            edit = next((candidate for candidate in candidates if candidate in metadata
                         and metadata[candidate]['category'] in ('image-to-image', 'image-editing')), None)
            if model_id in GENERATE_ONLY:
                edit = None
            if edit or model_id in GENERATE_ONLY:
                models.append({**info, **hierarchy(model_id), 'generate_endpoint': model_id,
                               'edit_endpoint': edit})
        ids = sorted({endpoint for row in models for endpoint in (row['id'], row['edit_endpoint']) if endpoint})
        prices, price_error = self.rates(ids, key)
        for row in models:
            row['prices'] = prices.get(row['id'])
            row['edit_prices'] = prices.get(row['edit_endpoint'])
            row['price_note'] = ('Цена за единицу биллинга, не за картинку. Итог зависит от запроса.'
                                 if any(p.get('unit') == 'units' for p in (row['prices'] or [])) else
                                 'Итог зависит от параметров и числа изображений; оценка проверяется перед запуском.')
            row['price_preview'] = None
            row['price_preview_error'] = None
            row['contract_verified'] = False
            row['contract_error'] = None
            row['provider_options'] = None
        supported = self._supported()
        reviewed = [row for row in models if row['id'] in supported
                    and row['edit_endpoint'] == KNOWN_PAIRS.get(row['id'])]
        def verify_contracts(row):
            options, hashes = {}, {}
            try:
                for mode, endpoint in (('generate',row['generate_endpoint']),('edit',row['edit_endpoint'])):
                    if mode == 'edit' and row['id'] in GENERATE_ONLY:
                        continue
                    schema = self.contractloader(endpoint)
                    options[mode] = self.contractvalidator(endpoint, schema)
                    if not isinstance(options[mode], dict):
                        raise ValueError('invalid_validated_contract')
                    hashes[mode] = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
                row['provider_options'], row['contract_hashes'] = options, hashes
                row['contract_verified'] = True
                row['contract_checked_at'] = self.clock()
            except DiscoveryError:
                row['contract_error'] = 'model_contract_unavailable'
            except Exception:
                row['contract_error'] = 'model_contract_incompatible'
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(verify_contracts, reviewed))
        if self.previewer is not None:
            selected = [row for row in reviewed if row['contract_verified']]
            def preview(row):
                try:
                    result = self.previewer(row['id'])
                    if not isinstance(result, dict) or result.get('currency') != 'USD':
                        raise ValueError('invalid_price_preview')
                    for field in ('estimated_usd', 'planning_usd'):
                        amount = result.get(field)
                        if type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0:
                            raise ValueError('invalid_price_preview')
                    # The callback can hold a secret-bearing client. Never cache arbitrary fields.
                    allowed = ('estimated_usd', 'planning_usd', 'currency', 'settings_label',
                               'confidence', 'source', 'mode', 'note', 'complete')
                    row['price_preview'] = {name: result[name] for name in allowed if name in result}
                except Exception:
                    row['price_preview_error'] = 'price_preview_unavailable'
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(preview, selected))
        result = {'generation_only': 2, 'models': sorted(models, key=lambda row: (row['family'], row['display'].casefold(), row['id'])),
                  'updated_at': self.clock(), 'price_error': price_error}
        self._write('cache', result)
        return result

    def snapshot(self, refresh=False):
        if type(refresh) is not bool:
            raise ValueError('invalid_refresh')
        supported = self._supported()
        cached = self._read('cache', {'models': [], 'updated_at': None})
        error = None
        expired = cached['updated_at'] is None or self.clock() - cached['updated_at'] >= TTL_SECONDS
        # A cache produced before live contract validation is not sufficient to enable adapters.
        if any(row['id'] in supported and 'contract_verified' not in row for row in cached['models']):
            expired = True
        if cached.get('generation_only') != 2 and set(supported).intersection(GENERATE_ONLY):
            expired = True
        if refresh or expired:
            try:
                key = self.keygetter()
                if not isinstance(key, str) or not key.strip():
                    raise DiscoveryError('missing_FAL_KEY')
                cached = self._refresh(key)
            except DiscoveryError as caught:
                error = str(caught)
            except Exception:
                error = 'catalog_unavailable'
        rows = {row['id']: dict(row) for row in cached['models']}
        for model_id, model in supported.items():
            rows.setdefault(model_id, {'id': model_id, 'display': model.get('display', model_id),
                'family': family(model_id), 'generate_endpoint': model_id,
                'edit_endpoint': KNOWN_PAIRS[model_id], 'prices': None, 'edit_prices': None,
                'description': '', 'price_note': 'Цена недоступна; перед запуском нужна актуальная оценка.',
                'price_preview': None, 'price_preview_error': None, 'contract_verified':False,
                'contract_error':'model_contract_not_verified', 'provider_options':None})
        for row in rows.values():
            # Enrich a cache from an older plugin without forcing a network refresh.
            row.update(hierarchy(row['id']))
            reviewed = row['id'] in supported and row['edit_endpoint'] == KNOWN_PAIRS.get(row['id'])
            row['supported'] = reviewed and row.get('contract_verified') is True and not row.get('contract_error')
            row['reason'] = None if row['supported'] else (row.get('contract_error') or 'model_contract_not_verified'
                                                        if reviewed else UNSUPPORTED_REASONS.get(row['id'], 'adapter_not_verified'))
        # Initialize once. Subsequent adapter/catalog updates leave the user's choices intact.
        with self.connect() as db:
            initial = [model_id for model_id in DEFAULT_ENABLED_IDS if model_id in supported]
            db.execute('INSERT OR IGNORE INTO state VALUES (?, ?)', ('enabled_ids', json.dumps(initial)))
        selected = self._read('enabled_ids', [])
        return {'models': sorted(rows.values(), key=lambda row: (row['family'] or '', row['display'].casefold(), row['id'])),
                'enabled_ids': selected, 'updated_at': cached['updated_at'],
                'stale': cached['updated_at'] is None or self.clock() - cached['updated_at'] >= TTL_SECONDS,
                'error': error or cached.get('price_error')}

    def set_enabled(self, ids):
        if not isinstance(ids, list) or len(ids) > 100 or any(not valid_id(value) for value in ids):
            raise ValueError('invalid_enabled_models')
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate_enabled_models')
        supported = set(self._supported())
        with self.connect() as db:
            # Serialize retained-choice validation with the write: a stale settings
            # window cannot revive a choice removed while its contract was unavailable.
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT value FROM state WHERE name=?', ('enabled_ids',)).fetchone()
            previous = json.loads(prior[0]) if prior else []
            retained = set(previous).intersection(KNOWN_PAIRS)
            added = set(ids) - retained
            if added - supported:
                raise ValueError('model_adapter_not_verified')
            row = db.execute('SELECT value FROM state WHERE name=?', ('cache',)).fetchone()
            cached = json.loads(row[0]) if row else {'models':[]}
            verified = {model['id'] for model in cached['models']
                        if model.get('contract_verified') is True and not model.get('contract_error')}
            if added - verified:
                raise ValueError('model_contract_not_verified')
            db.execute('INSERT INTO state VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',
                       ('enabled_ids', json.dumps(ids)))
        return self.snapshot()
