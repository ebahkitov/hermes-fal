import importlib
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from test_core import core, FakeClient

batch = importlib.import_module(core.__package__+'.batch')
studio = importlib.import_module(core.__package__+'.studio')
catalog = importlib.import_module(core.__package__+'.catalog')


class Photo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.j = core.Journal(Path(tmp.name))
        self.c = FakeClient()
        self.notices = []
        self.e = core.Engine(self.c, self.j, lambda n: self.notices.append(n) or 'accept', 'photo')
        self.s = dict(catalog.DEFAULT_SETTINGS, model='fal-ai/flux/schnell')
        self.items = [('fox',None),('owl',None)]

    def go(self, active=lambda: True):
        return batch.run_batch(self.e, self.items, self.s, 'a', active)

    def posts(self):
        return [p for method, _, p in self.c.calls if method == 'POST']

    def test_batch_is_explicit_and_deduplicated(self):
        result = self.go()
        self.assertTrue(result['success'], result)
        self.assertEqual(len(self.notices),1)
        self.assertIn('owl',self.notices[0])
        self.assertIsNone(self.j.consent_state('photo')[0])
        self.assertEqual(self.go()['results'],result['results'])
        self.assertEqual(len(self.posts()),2)
        self.assertTrue(all(p['enable_safety_checker'] for p in self.posts()))

    def test_batch_edit_separates_sources(self):
        self.s['model'] = 'fal-ai/flux-2/klein/9b'
        self.items = [('change light','data:image/png;base64,'+s) for s in ['AA==','AQ==']]
        self.assertTrue(self.go()['success'])
        self.assertEqual([p['image_urls'] for p in self.posts()], [[x[1]] for x in self.items])

    def test_decline(self):
        self.e.consent = lambda n: 'decline'
        self.assertFalse(self.go()['success'])
        self.assertFalse(self.posts())

    def test_stop_after_first(self):
        self.assertEqual(self.go(lambda: not self.posts())['stopped_at'],2)
        self.assertEqual(len(self.posts()),1)

    def test_revoke(self):
        self.e.consent = lambda n: self.j.revoke_consent('photo') or 'accept'
        self.assertFalse(self.go()['success'])
        self.assertFalse(self.posts())

    def test_no_partial_on_bad_last_item(self):
        self.items[1]=('photo 8K',None)
        self.assertFalse(self.go()['success'])
        self.assertFalse(self.posts())

    def test_aggregate_limit(self):
        studio.run(self.j,'photo',dict(action='options',remember=False,cap=.001),'')
        self.assertEqual(self.go()['error_type'],'batch_over_monthly_limit')
        self.assertFalse(self.posts())

    def test_input_mp_count(self):
        client = core.Client('fixture')
        row = dict(unit='megapixels',currency='USD',unit_price=.011)
        with patch.object(client,'validate_request'),patch.object(core,'preflight',return_value=dict(ok=True,prices=[row])):
            p = dict(image_size=dict(width=512,height=512),image_urls=['one'])
            self.assertEqual(client.quote(p,'fal-ai/flux-2/klein/9b/edit',.022)['planning_usd'],.022)

    def test_price_change_after_consent(self):
        def changed(n):
            self.c.unit_price = .012
            return 'accept'
        self.e.consent = changed
        self.assertEqual(self.go()['error_type'],'batch_quote_or_settings_changed')
        self.assertFalse(self.posts())

    def test_missing_receipt_never_continues_or_reposts(self):
        self.c.submit_error=True
        for _ in range(2):
            r=self.go()
            self.assertEqual(r['stopped_at'],1)
            self.assertEqual(r['error_type'],'submission_unknown_do_not_resubmit')
        self.assertEqual(len(self.posts()),1)

    def test_layer_consent(self):
        special=importlib.import_module(core.__package__+'.specialists')
        refs=['data:image/png;base64,AA==']
        prepared=special.prepare('layers','separate',refs,{'num_layers':4},.2)
        self.e._submit(prepared,'id',refs,None)
        self.assertIn('qwen-image-layered',self.notices[0])

    def test_tiers(self):
        rows=catalog.model_catalog()
        ids=[i for group in catalog.PHOTO_SETS.values() for i in group]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(set(ids),{r['id'] for r in rows if r.get('photo_set')})
        for name in ('economy','standard','pro'):
            self.assertTrue(any(r.get('photo_set')==name and r.get('editing') for r in rows))
