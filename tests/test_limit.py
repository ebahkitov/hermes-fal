import tempfile,unittest,concurrent.futures
from pathlib import Path
from test_core import core,FakeClient

class Safety(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.journal=core.Journal(self.root)
        (self.root/'budget-1usd.enabled').touch()
    def test_race(self):
        def try_one(i):
            try:
                return self.journal.reserve(str(i),dict(payload_hash=str(i),quote=dict(planning_usd='0.21')))
            except core.BudgetExceeded:return False
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(try_one,range(16))),4)
        with self.journal.connect() as db:
            for t in ('jobs','unresolved','fal_budget'):
                self.assertEqual(db.execute('select count(*) from '+t).fetchone()[0],4)
        self.assertEqual(core.Journal(self.root).path,self.journal.path)
        self.assertFalse(try_one(20))
    def test_no_post(self):
        self.journal.reserve('used',dict(payload_hash='x',quote=dict(planning_usd=1)))
        c=FakeClient()
        result=core.Engine(c,self.journal,lambda _: 'accept','test-session').generate('teapot',settings={'model':core.MODEL,'resolution':1024})
        self.assertEqual(result['error_type'],'local_budget_exhausted_or_invalid')
        self.assertFalse(c.calls)
    def test_unknown(self):
        c=FakeClient()
        c.submit_error=True
        e=core.Engine(c,self.journal,lambda _: 'accept','test-session')
        for _ in range(2):
            r=e.generate('teapot',settings={'model':core.MODEL,'resolution':1024},request_token='one')
            self.assertEqual(r['error_type'],'submission_unknown_do_not_resubmit')
        self.assertEqual(len(c.calls),1)
        with self.journal.connect() as db:
            self.assertGreater(db.execute('select sum(micro) from fal_budget').fetchone()[0],0)
