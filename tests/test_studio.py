import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_core import core, FakeClient

studio = importlib.import_module(core.__package__ + '.studio')


class Wan(FakeClient):
    def request(self, method, url, payload=None):
        value = super().request(method, url, payload)
        if method == 'GET' and not url.endswith('/status'):
            return {'video': {'url': self.link}}
        return value

    link = 'https://v3.fal.media/file.mp4'


class Studio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.j = core.Journal(Path(tmp.name))
        self.client = Wan()
        self.engine = core.Engine(self.client, self.j, lambda n: 'accept', 'one')

    def rpc(self, action='list', sid='one', **values):
        return studio.run(self.j, sid, dict(action=action, **values), '')

    def test_video_replay(self):
        result = self.engine.video('test', .2, 'id')
        self.assertEqual(result['video'], Wan.link)
        self.assertEqual(result, self.engine.video('test', .2, 'id'))
        self.assertTrue(self.client.latest_payload['enable_output_safety_checker'])
        self.assertTrue(self.client.latest_payload['enable_safety_checker'])
        self.assertEqual(sum(m == 'POST' for m, *_ in self.client.calls), 1)
        self.assertIsNone(self.rpc()['items'][0]['prompt'])

    def test_video_decline(self):
        self.engine.consent = lambda n: 'decline'
        self.assertFalse(self.engine.video('test', .2)['success'])
        self.assertEqual(self.client.calls, [])

    def test_video_bad_media(self):
        self.client.link = 'https://example.com/file.mp4'
        self.assertFalse(self.engine.video('test', .2)['success'])
        self.assertEqual(self.rpc()['items'], [])

    def test_gallery_scope(self):
        self.rpc('options', remember=True, cap=1)
        job = self.engine.video('test', .2)['job_id']
        self.assertEqual(self.rpc()['items'][0]['prompt'], 'test')
        self.assertTrue(self.rpc('star', job=job, star=True)['items'][0]['star'])
        self.assertTrue(self.rpc()['items'][0]['star'])
        self.assertFalse(self.rpc('star', job=job, star=False)['items'][0]['star'])
        self.assertEqual(self.rpc(sid='two')['items'], [])
        with self.assertRaises(ValueError):
            self.rpc('star', 'two', job=job, star=True)

    def test_budget(self):
        self.rpc('options', remember=False, cap=0)
        self.assertEqual(self.engine.video('test', .2)['error_type'], 'local_budget_exhausted_or_invalid')
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.rpc()['month'], 0)
        with self.assertRaises(ValueError):
            self.rpc('options', remember=False, cap=float('nan'))

    def test_video_unit(self):
        client = core.Client('fixture')
        row = dict(unit='videos', currency='USD', unit_price=.15)
        with patch.object(client, 'validate_request'), patch.object(core, 'preflight', return_value=dict(ok=True,prices=[row])):
            self.assertEqual(client.quote({}, core.VIDEO, .2)['estimated_usd'], .15)
            with self.assertRaises(core.SafeError):
                client.quote({}, core.VIDEO, .1)
            row['unit'] = 'seconds'
            with self.assertRaises(core.SafeError):
                client.quote({}, core.VIDEO, .2)
