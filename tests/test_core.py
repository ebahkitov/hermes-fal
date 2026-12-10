import concurrent.futures
import importlib
import json
import math
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

package = types.ModuleType('fal_safe_test')
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
core = importlib.import_module('fal_safe_test.core')


LEGACY_SETTINGS = dict(model='fal-ai/flux-2/klein/9b', quality='fast', resolution=512,
                       aspect_ratio='square', num_images=1, output_format='png', max_estimate_usd=.02)


class LegacyEngine(core.Engine):
    """Existing consent/retry tests target an explicit unchanged diffusion profile."""
    def generate(self, *args, settings=None, **kwargs):
        if settings is None or isinstance(settings,dict):
            settings={**LEGACY_SETTINGS,**(settings or {})}
        return super().generate(*args,settings=settings,**kwargs)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.quotes = 0
        self.quote_error = False
        self.price_changed = False
        self.submit_error = False
        self.pending = False
        self.bad_receipt = False
        self.flags = [False]
        self.auto_flags = True
        self.result_error = False
        self.url = 'https://v3b.fal.media/files/example.png'
        self.unit_price = 0.006
        self.latest_payload = None
        self.latest_model = None

    def quote(self, payload, model=core.MODEL, max_estimate_usd=0.02):
        self.quotes += 1
        if self.quote_error:
            raise core.SafeError('pricing_or_model_unavailable')
        size = payload.get('image_size', {'width':1024,'height':1024})
        units = math.ceil(size['width'] * size['height'] / 1_000_000) * payload.get('num_images', 1)
        price = self.unit_price * (1.5 if self.price_changed and self.quotes > 1 else 1)
        estimate = round(units * price, 8)
        if estimate > max_estimate_usd:
            raise core.SafeError('estimate_exceeds_local_limit')
        return {'unit_price': price, 'estimated_usd': estimate,
                'rounded_megapixels': units, 'unit': 'megapixels', 'currency': 'USD'}

    def request(self, method, url, payload=None):
        self.calls.append((method, url, payload))
        if method == 'POST':
            self.latest_payload = payload
            self.latest_model = url.removeprefix(core.QUEUE)
            if self.submit_error:
                raise core.SafeError('queue_network_error')
            base = 'https://attacker.example/' if self.bad_receipt else core.QUEUE
            endpoint = url.removeprefix(core.QUEUE)
            return {'request_id': 'test-123',
                    'status_url': base + endpoint + '/requests/test-123/status',
                    'response_url': base + endpoint + '/requests/test-123'}
        if url.endswith('/status'):
            return {'status': 'IN_QUEUE' if self.pending else 'COMPLETED'}
        if self.result_error:
            return {'error': 'upstream error'}
        count = self.latest_payload.get('num_images', 1)
        size = self.latest_payload.get('image_size',{'width':1024,'height':1024})
        flags = [False] * count if self.auto_flags and self.flags == [False] else self.flags
        return {'images': [{'url': self.url, **size} for _ in range(count)],
                'has_nsfw_concepts': flags}


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = FakeClient()
        self.journal = core.Journal(self.temp.name)
        self.notices = []

    def engine(self, choice='accept', session='test-session'):
        def consent(notice):
            self.notices.append(notice)
            return choice
        return LegacyEngine(self.client, self.journal, consent, session)

    def test_denial_timeout_no_submit(self):
        for choice in ('decline', 'cancel', None):
            result = self.engine(choice).generate('a blue teapot', 'square')
            self.assertEqual(result['error_type'], 'cost_consent_declined')
        self.assertEqual(self.client.calls, [])
        self.assertIn('0.006 USD', self.notices[0])
        self.assertIn('0.006 USD', self.notices[0].splitlines()[0])

    def test_filter_fixed_single_no_upscale_and_reuse(self):
        engine = self.engine()
        first = engine.generate('a blue teapot', 'square', enable_safety_checker=False, num_images=4)
        self.assertTrue(first['success'])
        self.assertTrue(first['safety_checker'])
        post = self.client.calls[0][2]
        self.assertIs(post['enable_safety_checker'], True)
        self.assertEqual(post['num_images'], 1)
        self.assertEqual(post['num_inference_steps'], 4)
        self.assertEqual(post['image_size'], {'width': 512, 'height': 512})
        self.assertNotIn('upscale', post)
        self.assertEqual(engine.generate('a blue teapot', 'square'), first)
        self.assertEqual(len([c for c in self.client.calls if c[0] == 'POST']), 1)
        self.assertEqual(len(self.notices), 1)

    def test_pricing_failed_or_changed_no_submit(self):
        self.client.quote_error = True
        self.assertFalse(self.engine().generate('teapot')['success'])
        self.assertEqual(self.notices, [])
        self.client.quote_error = False
        self.client.quotes = 0
        self.client.price_changed = True
        self.assertEqual(self.engine().generate('teapot')['error_type'], 'price_changed_request_new_confirmation')
        self.assertEqual(self.client.calls, [])

    def test_submit_unknown_survives_restart_and_new_session(self):
        self.client.submit_error = True
        first = self.engine().generate('teapot')
        self.assertEqual(first['error_type'], 'submission_unknown_do_not_resubmit')
        self.journal = core.Journal(self.temp.name)
        second = self.engine(session='new-session').generate('teapot')
        self.assertFalse(second['success'])
        self.assertEqual(second['error_type'],'job_not_found_in_this_chat')
        self.assertNotIn('job_id',second)
        self.assertFalse(second.get('image'))
        self.assertNotIn('request_id',second)
        original = self.engine().generate('teapot')
        self.assertEqual(original['job_id'], first['job_id'])
        self.assertEqual(original['error_type'],'submission_unknown_do_not_resubmit')
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(len([call for call in self.client.calls if call[0]=='POST']),1)
        self.assertEqual(len(self.notices), 1)

    def test_pending_recover_get_only(self):
        self.client.pending = True
        engine = self.engine()
        engine.clock = lambda: 0
        engine.sleep = lambda seconds: None
        # Force the first pending status to exhaust the wait budget.
        clock = iter([0, 100])
        engine.clock = lambda: next(clock)
        pending = engine.generate('teapot', 'square')
        self.assertEqual(pending['error_type'], 'generation_pending')
        self.client.pending = False
        result = self.engine().recover(pending['job_id'], wait_seconds=0)
        self.assertTrue(result['success'])
        self.assertEqual(len([c for c in self.client.calls if c[0] == 'POST']), 1)

    def test_receipt_host_rejected_without_get(self):
        self.client.bad_receipt = True
        result = self.engine().generate('teapot')
        self.assertEqual(result['error_type'], 'submission_unknown_do_not_resubmit')
        self.assertEqual(len(self.client.calls), 1)

    def test_safety_flag_and_completed_error_not_success(self):
        self.client.flags = [True]
        first = self.engine().generate('teapot')
        self.assertEqual(first['error_type'], 'content_blocked_by_safety_checker')
        self.assertIsNone(first['image'])
        self.client.result_error = True
        second = self.engine().generate('second teapot')
        self.assertEqual(second['error_type'], 'invalid_or_failed_generation_result')

    def test_missing_safety_result_and_bad_media(self):
        self.client.flags = None
        self.assertFalse(self.engine().generate('teapot')['success'])
        self.client.flags = [False]
        self.client.url = 'https://fal.media.attacker.example/test.png'
        self.assertEqual(self.engine().generate('other teapot')['error_type'], 'invalid_image_result')

    def test_unsupported_inputs_no_network_or_consent(self):
        for options in ({'image_url': 'https://example.com/image.png'}, {'upscale': True},
                        {'model': 'different-model'}, {'aspect_ratio': '800x800'}):
            self.assertFalse(self.engine().generate('teapot', **options)['success'])
        self.assertFalse(self.engine(session='default').generate('teapot')['success'])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.notices, [])

    def test_atomic_reservation(self):
        record = {'state': 'SUBMITTING', 'payload_hash': 'same-payload'}
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda i: self.journal.reserve(str(i), record), range(4)))
        self.assertEqual(sum(results), 1)

    def test_rounding_and_local_limit_live_quote_contract(self):
        client = core.Client('fake-test-key')
        payload = {'image_size': {'width': 1024, 'height': 1024}}
        data = {'ok': True, 'prices': [{'unit_price': 0.006, 'unit': 'megapixels', 'currency': 'USD'}]}
        with patch.object(client, 'validate_request', return_value=None), patch.object(core, 'preflight', return_value=data):
            self.assertEqual(client.quote(payload)['estimated_usd'], 0.012)
            data['prices'][0]['unit_price'] = 1
            with self.assertRaises(core.SafeError):
                client.quote(payload)
            data['prices'][0]['unit'] = 'seconds'
            with self.assertRaises(core.SafeError):
                client.quote(payload)

    def test_key_cannot_follow_foreign_origin_or_submit_other_model(self):
        client = core.Client('fake-test-key')
        for method, url in [('GET', 'https://attacker.example/request'),
                            ('POST', core.QUEUE + 'fal-ai/another-model')]:
            with self.assertRaises(core.SafeError):
                client.request(method, url, {})

    def test_chat_consent_covers_different_prompts(self):
        engine = self.engine()
        self.assertTrue(engine.generate('blue teapot', request_token='call-1')['success'])
        self.assertTrue(engine.generate('red teapot', request_token='call-2')['success'])
        self.assertEqual(len(self.notices), 1)
        self.assertIn('следующие', self.notices[0])
        self.assertIn('В ЭТОМ ЧАТЕ', self.notices[0])
        self.assertEqual(len([c for c in self.client.calls if c[0] == 'POST']), 2)

    def test_changed_profile_asks_again_and_return_to_original_asks(self):
        engine = self.engine()
        self.assertTrue(engine.generate('base', request_token='initial')['success'])
        options = [
            {'quality': 'high'}, {'resolution': 768}, {'num_images': 2, 'max_estimate_usd': 0.1},
            {'model': 'fal-ai/flux-2'}, {'output_format': 'webp'}, {'aspect_ratio': 'portrait'},
        ]
        for index, option in enumerate(options):
            before = len(self.notices)
            changed = engine.generate('different ' + str(index), settings=option,
                                      request_token='changed-' + str(index))
            self.assertTrue(changed['success'], changed)
            self.assertEqual(len(self.notices), before + 1)
            restored = engine.generate('restored ' + str(index), request_token='restored-' + str(index))
            self.assertTrue(restored['success'], restored)
            self.assertEqual(len(self.notices), before + 2)

    def test_tariff_and_new_chat_ask_again(self):
        engine = self.engine()
        self.assertTrue(engine.generate('first', request_token='1')['success'])
        self.client.unit_price = 0.007
        self.assertTrue(engine.generate('second', request_token='2')['success'])
        self.assertEqual(len(self.notices), 2)
        self.assertTrue(self.engine(session='new-chat').generate('third', request_token='3')['success'])
        self.assertEqual(len(self.notices), 3)

    def test_same_token_reuses_and_different_token_regenerates(self):
        engine = self.engine()
        first = engine.generate('same prompt', request_token='call-one')
        self.assertTrue(first['success'])
        self.assertEqual(engine.generate('same prompt', request_token='call-one'), first)
        different = engine.generate('same prompt', request_token='call-two')
        self.assertTrue(different['success'])
        self.assertNotEqual(first['job_id'], different['job_id'])
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(len([c for c in self.client.calls if c[0] == 'POST']), 2)
        self.assertEqual(engine.generate('changed prompt', request_token='call-one')['error_type'],
                         'request_token_reused_with_different_input')
        self.assertEqual(len([c for c in self.client.calls if c[0] == 'POST']), 2)

    def test_multi_images_and_filter_true_for_every_model(self):
        models = [row['id'] for row in core.MODEL_BY_ID.values() if row['family']=='diffusion']
        self.assertEqual(len(models),8)
        for index, model in enumerate(models):
            response = self.engine().generate('set ' + str(index),
                settings={'model': model, 'num_images': 3, 'quality': 'high', 'max_estimate_usd': 1},
                request_token='set-' + str(index))
            self.assertTrue(response['success'], response)
            self.assertEqual(len(response['images']), 3)
            self.assertEqual(response['has_nsfw_concepts'], [False] * 3)
            post = [c for c in self.client.calls if c[0] == 'POST'][-1]
            self.assertEqual(post[1], core.QUEUE + model)
            self.assertIs(post[2]['enable_safety_checker'], True)
            self.assertEqual(post[2]['num_images'], 3)

    def test_one_unsafe_or_missing_flag_blocks_batch(self):
        self.client.auto_flags = False
        self.client.flags = [False, True]
        result = self.engine().generate('batch', settings={'num_images': 2, 'max_estimate_usd': 1})
        self.assertEqual(result['error_type'], 'content_blocked_by_safety_checker')
        self.assertIsNone(result['image'])
        self.client.flags = [False]
        result = self.engine().generate('another batch', settings={'num_images': 2, 'max_estimate_usd': 1})
        self.assertEqual(result['error_type'], 'invalid_or_failed_generation_result')

    def test_explicit_revoke_and_revoke_while_card_open(self):
        engine = self.engine()
        self.assertTrue(engine.generate('first')['success'])
        self.journal.revoke_consent('test-session')
        self.assertTrue(engine.generate('second')['success'])
        self.assertEqual(len(self.notices), 2)
        self.journal.revoke_consent('test-session')
        engine.consent = lambda notice: (self.journal.revoke_consent('test-session') or 'accept')
        before = len(self.client.calls)
        changed = engine.generate('settings changed while consent open')
        self.assertEqual(changed['error_type'], 'settings_changed_request_new_confirmation')
        self.assertEqual(len(self.client.calls), before)

    def test_invalid_settings_no_requests(self):
        invalid = [[], {'model': []}, {'resolution': True}, {'num_images': True},
                   {'resolution': 700}, {'max_estimate_usd': float('nan')}, {'enable_safety_checker': False},
                   {'model': 'fal-ai/flux-2', 'resolution': 512, 'aspect_ratio': 'landscape'}]
        for settings in invalid:
            self.assertFalse(self.engine().generate('teapot', settings=settings)['success'])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.notices, [])

    def test_consent_status_and_global_revoke(self):
        self.assertFalse(self.journal.consent_status('test-session'))
        self.engine().generate('one')
        self.engine(session='another-session').generate('two')
        self.assertTrue(self.journal.consent_status('test-session'))
        self.assertTrue(self.journal.consent_status('another-session'))
        self.journal.revoke_all_consents()
        self.assertFalse(self.journal.consent_status('test-session'))
        self.assertFalse(self.journal.consent_status('another-session'))
        before = len(self.notices)
        self.engine().generate('three')
        self.assertEqual(len(self.notices), before + 1)

    def test_queue_urls_restrict_model_and_match_receipt(self):
        for model in core.MODEL_BY_ID:
            response = core.QUEUE + model + '/requests/test-123'
            self.assertEqual(core.queue_urls('test-123', response + '/status', response, model),
                             (response + '/status', response))
        with self.assertRaises(core.SafeError):
            core.queue_urls('test-123', core.QUEUE + 'attacker/status', core.QUEUE + 'attacker', core.MODEL)

    def test_batch_quote_multiplies_rounded_mp_and_reads_selected_model(self):
        client = core.Client('fake-test-key')
        payload = {'image_size': {'width': 1024, 'height': 1024}, 'num_images': 3}
        data = {'ok': True, 'prices': [{'unit_price': 0.011, 'unit': 'megapixels', 'currency': 'USD'}]}
        with patch.object(client, 'validate_request', return_value=None) as validate, patch.object(core, 'preflight', return_value=data) as lookup:
            quote = client.quote(payload, model='fal-ai/flux-2/klein/9b/base', max_estimate_usd=1)
        lookup.assert_called_once_with('fal-ai/flux-2/klein/9b/base', 'fake-test-key')
        validate.assert_called_once_with(payload,'fal-ai/flux-2/klein/9b/base')
        self.assertEqual(quote['rounded_megapixels'], 6)
        self.assertEqual(quote['estimated_usd'], 0.066)


class MultimodalEngineTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.client=FakeClient()
        self.client.flags=None  # These contracts do not promise per-output NSFW flags.
        self.notices=[]
        self.engine=core.Engine(self.client,core.Journal(temp.name),
            lambda notice:self.notices.append(notice) or 'accept','multimodal-chat')
        self.image='data:image/png;base64,dGVzdA=='

    def test_primary_non_diffusion_outputs_require_safety_payload_but_not_fake_flags(self):
        models=[row for row in core.MODEL_BY_ID.values() if row.get('primary') and row['family']!='diffusion']
        self.assertEqual(len(models),4)
        for row in models:
            with self.subTest(model=row['id']):
                result=self.engine.generate('blue teapot',settings={'model':row['id']},request_token=row['id'])
                self.assertTrue(result['success'],result)
                self.assertIsNone(result['has_nsfw_concepts'])
                self.assertIsNone(result['actual_cost'])
                if row['family']=='nano3':
                    self.assertEqual(self.client.latest_payload['safety_tolerance'],'1')
                    self.assertIs(self.client.latest_payload['limit_generations'],True)
                    self.assertIsNone(result['size_matches_request'])
                else:
                    self.assertIs(self.client.latest_payload['enable_safety_checker'],True)
                    self.assertIs(result['size_matches_request'],True)

    def test_new_default_reuses_consent_for_new_prompt_but_reconfirms_quality_and_edit(self):
        for prompt,settings,images in [('blue teapot',{},None),('red teapot',{},None),
                                       ('green teapot',{'quality':'high'},None),
                                       ('make it blue',{'quality':'high'},[self.image])]:
            result=self.engine.generate(prompt,settings=settings,images=images,request_token=prompt)
            self.assertTrue(result['success'],result)
        self.assertEqual(len(self.notices),3)
        self.assertEqual(len([call for call in self.client.calls if call[0]=='POST']),4)
        self.assertEqual(result['modality'],'edit')
        self.assertEqual(result['model'],'google/nano-banana-3/edit')

    def test_unsupported_reference_count_and_mask_fail_before_quote_or_post(self):
        for kwargs in ({'images':[self.image]*5}, {'mask':self.image},
                       {'settings':{'model':'bytedance/seedream/v5/pro/text-to-image'},'images':[self.image],'mask':self.image}):
            result=self.engine.generate('blue teapot',**kwargs)
            self.assertFalse(result['success'])
            self.assertIs(result['inference_submitted'],False)
        self.assertEqual(self.client.quotes,0)
        self.assertEqual(self.client.calls,[])
        self.assertEqual(self.notices,[])

    def test_nano_native_8k_is_preserved_and_decline_never_submits(self):
        self.engine.consent=lambda notice:self.notices.append(notice) or 'decline'
        result=self.engine.generate('blue teapot in 8K')
        self.assertEqual(result['error_type'],'cost_consent_declined')
        self.assertEqual(self.client.calls,[])
        self.assertIn('8K',self.notices[0])


if __name__ == '__main__':
    unittest.main()
