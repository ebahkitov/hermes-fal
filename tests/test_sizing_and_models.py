"""User-visible size promises and expanded queue routes, without network/inference."""
import tempfile
import unittest
from unittest.mock import patch

from test_core import FakeClient, LegacyEngine, core


class ModelClient(FakeClient):
    def request(self, method, url, payload=None):
        result = super().request(method, url, payload)
        if method == 'POST':
            result.update(status_url=url + '/requests/test-123/status',
                          response_url=url + '/requests/test-123')
        return result


class SizingAndModelsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.client = ModelClient()
        self.consents = []
        self.engine = LegacyEngine(self.client, core.Journal(temp.name),
                                  lambda notice: self.consents.append(notice) or 'accept', 'size-chat')

    def test_auto_resolves_explicit_supported_size_and_reprompts_on_size_change(self):
        for size in (800, 1024):
            result = self.engine.generate('blue teapot', settings={'resolution': 'auto'},
                                          requested_resolution=size, request_token=str(size))
            self.assertTrue(result['success'], result)
            self.assertEqual(self.client.latest_payload['image_size'], {'width': size, 'height': size})
        self.assertEqual(len(self.consents), 2)

    def test_8k_never_becomes_a_smaller_paid_image(self):
        for mode in ('auto', 'max', 512):
            for arguments in ({'prompt': 'teapot', 'requested_resolution': 8192},
                              {'prompt': 'teapot in 8K'}, {'prompt': 'teapot 7680×4320'}):
                with self.subTest(mode=mode, arguments=arguments):
                    result = self.engine.generate(settings={'resolution': mode}, **arguments)
                    self.assertFalse(result['success'])
                    self.assertIs(result['inference_submitted'], False)
        self.assertEqual(self.client.quotes, 0)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.consents, [])

    def test_agent_cannot_reduce_size_explicit_in_prompt(self):
        result = self.engine.generate('blue teapot in 8K', settings={'resolution': 'auto'},
                                      requested_resolution=1024)
        self.assertEqual(result['error_type'], 'requested_resolution_conflicts_with_prompt')
        self.assertEqual(self.client.calls, [])

    def test_fixed_size_conflict_stops_before_quote(self):
        result = self.engine.generate('teapot', settings={'resolution': 512}, requested_resolution=1024)
        self.assertEqual(result['error_type'], 'requested_resolution_conflicts_with_saved_settings')
        self.assertEqual(self.client.quotes, 0)

    def test_explicit_dimensions_do_not_silently_change_aspect(self):
        result = self.engine.generate('teapot 1024×768', settings={'resolution': 'auto'})
        self.assertEqual(result['error_type'], 'requested_dimensions_conflict_with_saved_aspect_ratio')
        self.assertEqual(self.client.calls, [])
        result = self.engine.generate('teapot 1024×768', settings={'resolution': 'auto', 'aspect_ratio':'4:3'})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.client.latest_payload['image_size'], {'width':1024, 'height':768})

    def test_all_catalog_models_keep_safety_and_use_their_own_queue_receipts(self):
        models = [row['id'] for row in core.MODEL_BY_ID.values() if row['family']=='diffusion']
        self.assertEqual(len(models), 8)
        for model in models:
            with self.subTest(model=model):
                result = self.engine.generate('blue teapot', settings={'model':model}, request_token=model)
                self.assertTrue(result['success'], result)
                self.assertIs(self.client.latest_payload['enable_safety_checker'], True)
                self.assertTrue(all(flag is False for flag in result['has_nsfw_concepts']))

    def test_receipt_from_another_model_family_is_not_trusted(self):
        for model in ('fal-ai/z-image/turbo', 'fal-ai/qwen-image', 'fal-ai/flux/dev'):
            with self.subTest(model=model), self.assertRaises(core.SafeError):
                core.queue_urls('test-123', core.QUEUE+'fal-ai/flux-2/requests/test-123/status',
                                core.QUEUE+'fal-ai/flux-2/requests/test-123', model)

    def test_arbitrary_queue_get_paths_are_rejected_before_network(self):
        client = core.Client('unit-test-key')
        with patch.object(core.urllib.request, 'build_opener', side_effect=AssertionError('network')):
            for path in ('fal-ai/flux-2/anything', 'fal-ai/flux/dev/requests/test-123/extra',
                         'fal-ai/unknown/requests/test-123'):
                with self.subTest(path=path), self.assertRaises(core.SafeError):
                    client.request('GET', core.QUEUE+path)


if __name__ == '__main__':
    unittest.main()
