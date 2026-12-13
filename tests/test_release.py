"""Release regressions. Local fake receipts only."""
import http.client
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_core import core, FakeClient
from test_result_recovery import MissingDimensionsClient
from test_preferences import settings, MemoryContext


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = core.Journal(self.root)
        self.settings = {'model': core.MODEL, 'resolution': 1024}

    def test_version_matches_manifest(self):
        prefs = settings.Preferences(self.root, MemoryContext(), self.journal, lambda: False)
        manifest = (Path(__file__).resolve().parents[1] / 'plugin.yaml').read_text(encoding='utf8')
        self.assertIn('version: ' + prefs.snapshot('chat')['version'] + '\n', manifest)

    def test_empty_session_alias(self):
        for sid in ('agent:test:local:dm:', 'agent:test:local:dm:  ', '   '):
            with self.assertRaises(ValueError):
                settings.canonical_session(sid)

    def test_partial_submit_receipt_is_unknown_without_reposting(self):
        client = FakeClient()
        client.request = core.Client('unit-test').request
        engine = core.Engine(client, self.journal, lambda notice: 'accept', 'chat')
        with patch.object(core.urllib.request, 'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b'{')
            for token in ('one', 'two'):
                result = engine.generate('teapot', settings=self.settings, request_token=token)
                self.assertEqual(result['error_type'], 'submission_unknown_do_not_resubmit')
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.assertEqual(self.journal.get(result['job_id'])['state'], 'SUBMISSION_UNKNOWN')

    def test_metadata_retry_after_restart_never_reposts(self):
        client = MissingDimensionsClient()
        engine = core.Engine(client, self.journal, lambda notice: 'accept', 'chat')
        with patch.object(core, 'image_dimensions', side_effect=ValueError()):
            first = engine.generate('teapot', settings=self.settings, request_token='one')
        self.assertEqual(first['error_type'], 'missing_image_dimensions')
        restarted = core.Engine(client, core.Journal(self.root), lambda notice: 'decline', 'chat')
        with patch.object(core, 'image_dimensions', return_value=(1024, 1024)):
            result = restarted.generate('teapot', settings=self.settings, request_token='two')
        self.assertTrue(result['success'])
        self.assertEqual([x[0] for x in client.calls].count('POST'), 1)
        self.assertIsNone(self.journal.unresolved(self.journal.get(first['job_id'])['payload_hash']))

    def test_stale_poll_cannot_replace_delivered_result(self):
        receipt = {'state': 'PENDING', 'payload_hash': 'hash'}
        self.assertTrue(self.journal.reserve('job', receipt))
        delivered = dict(receipt, state='COMPLETED', result={'success': True})
        self.journal.put('job', delivered)
        self.journal.put('job', dict(receipt, state='FAILED', error='missing_image_dimensions'))
        self.assertEqual(self.journal.get('job'), delivered)
