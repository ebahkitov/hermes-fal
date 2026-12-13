"""Catalog GET/cache/favorite contracts. No service credentials or inference."""
import importlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

package = types.ModuleType('fal_discovery_test')
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
discovery = importlib.import_module('fal_discovery_test.discovery')
NANO = 'google/nano-banana-3'
FLARE = 'openai/gpt-image-2.6/flare/text-to-image'


def model(endpoint, category, display=None):
    return {'endpoint_id': endpoint, 'metadata': {'display_name': display or endpoint,
            'category': category, 'status': 'active', 'description': 'Public model description',
            'is_favorited': True, 'private_fixture_field': 'must-not-copy'}}


class FetchFixture:
    def __init__(self):
        self.calls = []
        self.error = False
        self.price_error = False
        self.rows = [model(NANO, 'text-to-image'), model(NANO+'/edit', 'image-to-image'),
                     model('google/nano-banana-99', 'text-to-image'),
                     model('google/nano-banana-99/edit', 'image-to-image'),
                     model('fal-ai/flux/dev', 'text-to-image'),
                     model('fal-ai/flux/dev/edit', 'image-to-image'),
                     model('google/nano-banana-100', 'text-to-image')]

    def __call__(self, resource, params, key):
        self.calls.append((resource, dict(params)))
        if self.error:
            raise discovery.DiscoveryError('catalog_http_503')
        if resource == 'models':
            return {'models': list(self.rows), 'has_more': False, 'next_cursor': None}
        if self.price_error:
            raise discovery.DiscoveryError('catalog_http_403')
        return {'prices': [{'endpoint_id': endpoint, 'unit_price': 1, 'unit': 'units', 'currency': 'USD'}
                           for endpoint in params['endpoint_id']]}


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.fetch = FetchFixture()
        self.now = 100000
        self.supported = {NANO: {'display': 'Nano Banana 3', 'editing': True}}
        self.service = self.open_service()

    def open_service(self, **kwargs):
        options = {'supported_models':self.supported,'fetch':self.fetch,'clock':lambda:self.now,
                   'contractloader':lambda endpoint:{'endpoint':endpoint},
                   'contractvalidator':lambda endpoint,schema:{'properties':{'quality':{'enum':['low']}}}, **kwargs}
        return discovery.Discovery(self.directory, lambda: 'fixture-key-not-real', **options)

    def test_generation_only_endpoint_is_not_an_editor(self):
        endpoint = 'fal-ai/flux/schnell'
        self.fetch.rows.append(model(endpoint, 'text-to-image'))
        self.supported[endpoint] = dict(display='Schnell', editing=False)
        result = self.open_service().snapshot(refresh=True)
        row = next(item for item in result['models'] if item['id']==endpoint)
        self.assertTrue(row['supported'])
        self.assertIsNone(row['edit_endpoint'])
        self.assertEqual(list(row['provider_options']), ['generate'])

    def test_only_generation_edit_pairs_appear_and_new_models_start_unselected(self):
        result = self.service.snapshot()
        rows = {row['id']: row for row in result['models']}
        self.assertEqual(set(rows), {NANO, 'google/nano-banana-99'})
        self.assertTrue(rows[NANO]['supported'])
        self.assertFalse(rows['google/nano-banana-99']['supported'])
        self.assertEqual(rows['google/nano-banana-99']['reason'], 'adapter_not_verified')
        self.assertEqual(result['enabled_ids'], [NANO])
        self.assertIn('не за картинку', rows[NANO]['price_note'])
        self.assertEqual(rows[NANO]['prices'], [{'unit_price': 1, 'unit': 'units', 'currency': 'USD'}])
        raw = self.service.path.read_bytes()
        self.assertNotIn(b'fixture-key-not-real', raw)
        self.assertNotIn(b'private_fixture_field', raw)
        self.assertNotIn(b'is_favorited', raw)

    def test_refresh_never_adds_new_adapter_to_saved_choices(self):
        self.service.snapshot()
        self.service.set_enabled([])
        self.supported[FLARE] = {'display': 'Flare', 'editing': True}
        self.fetch.rows.extend([model(FLARE, 'text-to-image'),
                                model(discovery.KNOWN_PAIRS[FLARE], 'image-to-image')])
        result = self.service.snapshot(refresh=True)
        self.assertEqual(result['enabled_ids'], [])
        self.assertTrue(next(row for row in result['models'] if row['id'] == FLARE)['supported'])

    def test_favorites_survive_reload_and_do_not_mutate_chat_settings(self):
        self.service.snapshot()
        self.service.set_enabled([])
        self.assertEqual(self.open_service().snapshot()['enabled_ids'], [])
        with self.service.connect() as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [('state',)])
        self.assertFalse((self.directory/'preferences.sqlite3').exists())
        self.assertFalse((self.directory/'requests.sqlite3').exists())

    def test_unknown_unsupported_and_duplicate_ids_cannot_be_enabled(self):
        self.service.snapshot()
        for invalid in (['google/nano-banana-99'], ['https://evil.invalid'], [NANO,NANO], 'all', [True]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.service.set_enabled(invalid)
        self.assertEqual(self.service.snapshot()['enabled_ids'], [NANO])

    def test_cache_ttl_and_manual_refresh(self):
        first = self.service.snapshot()
        calls = len(self.fetch.calls)
        self.now += discovery.TTL_SECONDS - 1
        self.assertEqual(self.service.snapshot()['updated_at'], first['updated_at'])
        self.assertEqual(len(self.fetch.calls), calls)
        self.now += 1
        self.assertFalse(self.service.snapshot()['stale'])
        self.assertGreater(len(self.fetch.calls), calls)
        calls = len(self.fetch.calls)
        self.service.snapshot(refresh=True)
        self.assertGreater(len(self.fetch.calls), calls)

    def test_outage_retains_cache_and_choices_but_marks_stale(self):
        first = self.service.snapshot()
        self.service.set_enabled([])
        self.fetch.error = True
        self.now += discovery.TTL_SECONDS
        result = self.service.snapshot()
        self.assertEqual(result['models'], first['models'])
        self.assertEqual(result['enabled_ids'], [])
        self.assertTrue(result['stale'])
        self.assertEqual(result['error'], 'catalog_http_503')

    def test_pricing_error_is_not_a_zero_price(self):
        self.fetch.price_error = True
        result = self.service.snapshot()
        row = next(row for row in result['models'] if row['id'] == NANO)
        self.assertIsNone(row['prices'])
        self.assertEqual(result['error'], 'catalog_http_403')

    def test_no_key_uses_reviewed_static_models_without_network(self):
        service = discovery.Discovery(self.directory, lambda: '', supported_models=self.supported,
                                      fetch=self.fetch, clock=lambda: self.now)
        result = service.snapshot()
        self.assertEqual(self.fetch.calls, [])
        self.assertEqual(result['models'][0]['id'], NANO)
        self.assertIsNone(result['models'][0]['prices'])
        self.assertTrue(result['stale'])
        self.assertEqual(result['error'], 'missing_FAL_KEY')

    def test_cursor_keeps_filters_and_is_not_replayed_forever(self):
        calls = []
        def pages(resource, params, key):
            calls.append(dict(params))
            if params.get('cursor'):
                return {'models': [model(NANO+'/edit', 'image-to-image')], 'has_more':False}
            return {'models': [model(NANO,'text-to-image')], 'has_more':True,'next_cursor':'page-2'}
        service = discovery.Discovery(self.directory, lambda:'fixture', supported_models=self.supported,
                                      fetch=pages, clock=lambda:self.now)
        rows = service._pages('nano banana', 'fixture')
        self.assertEqual(len(rows), 2)
        self.assertEqual(calls, [{'q':'nano banana','status':'active','limit':100},
                                 {'q':'nano banana','status':'active','limit':100,'cursor':'page-2'}])
        service.fetch = lambda *args: {'models': [], 'has_more':True,'next_cursor':'same'}
        with self.assertRaisesRegex(discovery.DiscoveryError, 'cursor'):
            service._pages('nano banana', 'fixture')

    def test_transport_refuses_arbitrary_resources_and_redirects(self):
        with patch.object(discovery.urllib.request, 'build_opener', side_effect=AssertionError('network')):
            for resource in ('inference', 'models/../keys', 'https://evil.invalid'):
                with self.subTest(resource=resource), self.assertRaises(discovery.DiscoveryError):
                    discovery.read_catalog(resource, {}, 'fixture')
        self.assertIsNone(discovery.NoRedirect().redirect_request(None,None,302,'found',{},'https://evil.invalid'))

    def test_preview_runs_only_on_refresh_for_reviewed_models_and_is_not_raw_unit_price(self):
        calls = []
        def preview(model_id):
            calls.append(model_id)
            return {'estimated_usd':0.0395,'planning_usd':0.079,'currency':'USD',
                    'settings_label':'1 картинка, 1K, быстро', 'private_key':'must-not-cache'}
        service = self.open_service(previewer=preview)
        result = service.snapshot()
        self.assertEqual(calls, [NANO])
        row = next(row for row in result['models'] if row['id'] == NANO)
        self.assertEqual(row['prices'][0]['unit_price'], 1)
        self.assertEqual(row['price_preview']['estimated_usd'], 0.0395)
        self.assertNotIn('private_key', row['price_preview'])
        service.snapshot()
        self.assertEqual(calls, [NANO])
        service.snapshot(refresh=True)
        self.assertEqual(calls, [NANO,NANO])

    def test_preview_failure_or_unknown_cost_is_unavailable_not_zero(self):
        def unavailable(model_id):
            raise RuntimeError('fixture-secret-must-not-leak')
        service = self.open_service(previewer=unavailable)
        result = service.snapshot()
        row = next(row for row in result['models'] if row['id'] == NANO)
        self.assertIsNone(row['price_preview'])
        self.assertEqual(row['price_preview_error'], 'price_preview_unavailable')

        self.assertNotIn('fixture-secret-must-not-leak', json.dumps(result))
        service.previewer = lambda model_id: {'estimated_usd':None,'planning_usd':None,'currency':'USD'}
        row = next(row for row in service.snapshot(refresh=True)['models'] if row['id'] == NANO)
        self.assertIsNone(row['price_preview'])
        self.assertEqual(row['price_preview_error'], 'price_preview_unavailable')

    def test_gpt_versions_are_reviewed_separately_but_not_automatically_selected(self):
        older = ('openai/gpt-image-2', 'openai/gpt-image-2.5/sunburst/text-to-image',
                 'openai/gpt-image-2.5/flare/text-to-image')
        for model_id in older:
            self.supported[model_id] = {'display':model_id, 'editing':True}
            self.fetch.rows.extend([model(model_id, 'text-to-image'),
                                    model(discovery.KNOWN_PAIRS[model_id], 'image-to-image')])
        result = self.service.snapshot()
        self.assertEqual(result['enabled_ids'], [NANO])
        rows = {row['id']:row for row in result['models']}
        self.assertEqual((rows[older[0]]['family'],rows[older[0]]['version'],rows[older[0]]['variant']),
                         ('GPT Image','2.0','Стандарт'))
        self.assertEqual((rows[older[1]]['version'],rows[older[1]]['variant']), ('2.5','Sunburst'))
        self.assertEqual((rows[older[2]]['version'],rows[older[2]]['variant']), ('2.5','Flare'))
        self.assertTrue(all(rows[model_id]['supported'] for model_id in older))
        self.assertEqual(self.service.set_enabled([older[0]])['enabled_ids'], [older[0]])

    def test_family_hierarchy_keeps_versions_and_variants_distinct(self):
        self.assertEqual(discovery.hierarchy(FLARE), {'family':'GPT Image','version':'2.6','variant':'Flare'})
        self.assertEqual(discovery.hierarchy(NANO), {'family':'Nano Banana','version':'3','variant':'Стандарт'})
        self.assertEqual(discovery.hierarchy('fal-ai/nano-banana-pro')['version'], 'Pro')
        self.assertEqual(discovery.hierarchy('bytedance/seedream/v5/pro/text-to-image'),
                         {'family':'Seedream','version':'5','variant':'Pro'})
        self.assertEqual(len(discovery.DEFAULT_ENABLED_IDS), 5)
        self.assertNotIn('openai/gpt-image-2', discovery.DEFAULT_ENABLED_IDS)

    def test_nano2_explains_unavailable_generation_estimate(self):
        nano2 = 'fal-ai/nano-banana-2'
        self.fetch.rows.extend([model(nano2,'text-to-image'),model(nano2+'/edit','image-to-image')])
        row = next(row for row in self.service.snapshot()['models'] if row['id']==nano2)
        self.assertFalse(row['supported'])
        self.assertEqual(row['reason'], 'generation_estimate_not_supported')

    def test_contract_regression_disables_model_without_rewriting_saved_choices(self):
        service = self.open_service()
        self.assertTrue(service.snapshot()['models'][0]['contract_verified'])
        self.assertEqual(service.snapshot()['enabled_ids'], [NANO])
        def changed(endpoint, schema):
            raise ValueError('fixture removed safety checker')
        service.contractvalidator = changed
        result = service.snapshot(refresh=True)
        row = next(row for row in result['models'] if row['id'] == NANO)
        self.assertFalse(row['supported'])
        self.assertFalse(row['contract_verified'])
        self.assertEqual(row['reason'], 'model_contract_incompatible')
        self.assertIsNone(row['provider_options'])
        self.assertEqual(result['enabled_ids'], [NANO])
        retained = service.set_enabled([NANO])
        self.assertEqual(retained['enabled_ids'], [NANO])
        self.assertFalse(next(model for model in retained['models'] if model['id']==NANO)['supported'])

    def test_outage_retains_prior_favorite_while_saving_another_choice(self):
        self.supported[FLARE] = {'display':'Flare','editing':True}
        self.fetch.rows.extend([model(FLARE,'text-to-image'),
                                model(discovery.KNOWN_PAIRS[FLARE],'image-to-image')])
        service = self.open_service()
        service.snapshot()
        service.set_enabled([NANO])
        def partial_outage(endpoint):
            if endpoint.startswith(NANO):
                raise discovery.DiscoveryError('contract_network_error')
            return {'endpoint':endpoint}
        service.contractloader = partial_outage
        service.snapshot(refresh=True)
        result = service.set_enabled([NANO,FLARE])
        self.assertEqual(result['enabled_ids'], [NANO,FLARE])
        rows = {row['id']:row for row in result['models']}
        self.assertFalse(rows[NANO]['supported'])
        self.assertTrue(rows[FLARE]['supported'])
        # Removing the unavailable favorite is allowed; adding it back is a new choice.
        service.set_enabled([FLARE])
        with self.assertRaisesRegex(ValueError, 'contract'):
            service.set_enabled([NANO,FLARE])
        self.assertEqual(service.snapshot()['enabled_ids'], [FLARE])

    def test_stale_unknown_persisted_id_cannot_be_grandfathered_into_choices(self):
        service = self.open_service()
        service.snapshot()
        unknown = 'google/nano-banana-99'
        service._write('enabled_ids', [NANO,unknown])
        with self.assertRaisesRegex(ValueError, 'adapter'):
            service.set_enabled([NANO,unknown])
        self.assertEqual(service.set_enabled([NANO])['enabled_ids'], [NANO])

    def test_new_unavailable_known_model_still_requires_verified_contract(self):
        self.supported[FLARE] = {'display':'Flare','editing':True}
        self.fetch.rows.extend([model(FLARE,'text-to-image'),
                                model(discovery.KNOWN_PAIRS[FLARE],'image-to-image')])
        service = self.open_service()
        service.snapshot()
        service.set_enabled([NANO])
        def fail_flare(endpoint):
            if '/flare/' in endpoint:
                raise discovery.DiscoveryError('contract_network_error')
            return {'endpoint':endpoint}
        service.contractloader = fail_flare
        service.snapshot(refresh=True)
        with self.assertRaisesRegex(ValueError, 'contract'):
            service.set_enabled([NANO,FLARE])
        self.assertEqual(service.snapshot()['enabled_ids'], [NANO])

    def test_contract_options_are_cached_for_each_endpoint_within_ttl(self):
        calls = []
        def load(endpoint):
            calls.append(endpoint)
            return {'endpoint':endpoint}
        service = self.open_service(contractloader=load)
        result = service.snapshot()
        self.assertEqual(calls, [NANO,NANO+'/edit'])
        row = next(row for row in result['models'] if row['id'] == NANO)
        self.assertEqual(set(row['provider_options']), {'generate','edit'})
        self.assertEqual(set(row['contract_hashes']), {'generate','edit'})
        self.assertTrue(all(len(value)==64 for value in row['contract_hashes'].values()))
        service.snapshot()
        self.assertEqual(calls, [NANO,NANO+'/edit'])

    def test_contract_unavailable_does_not_run_price_previewer(self):
        calls = []
        def unavailable(endpoint):
            raise discovery.DiscoveryError('contract_network_error')
        service = self.open_service(contractloader=unavailable,previewer=lambda model_id:calls.append(model_id))
        result = service.snapshot()
        row = next(row for row in result['models'] if row['id']==NANO)
        self.assertEqual(row['reason'], 'model_contract_unavailable')
        self.assertFalse(row['supported'])
        self.assertEqual(calls, [])

    def test_public_contract_fetch_is_fixed_origin_get_without_api_key(self):
        captured = []
        class Opener:
            def open(self, request, timeout):
                captured.append(request)
                return io.BytesIO(b'{"openapi":"3.1.0"}')
        with patch.object(discovery.urllib.request, 'build_opener', return_value=Opener()):
            self.assertEqual(discovery.load_contract(NANO), {'openapi':'3.1.0'})
        request = captured[0]
        self.assertEqual(request.get_method(), 'GET')
        self.assertEqual(request.full_url, 'https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=google%2Fnano-banana-3')
        self.assertIsNone(request.get_header('Authorization'))
        with patch.object(discovery.urllib.request, 'build_opener', side_effect=AssertionError('network')):
            for endpoint in ('https://evil.invalid','fal-ai/../private','fal-ai//unknown'):
                with self.subTest(endpoint=endpoint), self.assertRaises(discovery.DiscoveryError):
                    discovery.load_contract(endpoint)


if __name__ == '__main__':
    unittest.main()
