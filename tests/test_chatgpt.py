import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_core import FakeClient


class Portable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root=Path(tmp.name)
        repo=Path(__file__).resolve().parents[1]
        z=cls.root/'plugin.zip'
        subprocess.run([sys.executable,'-B',str(repo/'chatgpt/build.py'),str(z)],check=True,capture_output=True)
        with zipfile.ZipFile(z) as ar:
            assert ar.testzip() is None
            ar.extractall(cls.root)
        spec=importlib.util.spec_from_file_location('fal_desktop',cls.root/'server.py')
        cls.server=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.server)
        sys.path.remove(str(cls.root.resolve()))
        cls.server.HOME=cls.root/'runtime'

    def test_stdio(self):
        manifest=json.loads((self.root/'mcp.json').read_text())
        config=manifest['mcpServers']['fal-studio']
        commands=[('initialize',{}),('tools/list',{}),('tools/call',{'name':'fal_inventory'}),
                  ('tools/call',{'name':'fal_generate','arguments':{'ticket':'a'*64}})]
        payload=''.join(json.dumps(dict(id=i,jsonrpc='2.0',method=m,params=p))+'\n' for i,(m,p) in enumerate(commands))
        out=subprocess.run([sys.executable]+[v.replace('$'+'{PLUGIN_ROOT}',str(self.root)) for v in config['args']],
                          cwd=self.root,check=True,input=payload,text=True,capture_output=True,timeout=15)
        self.assertEqual(out.stderr,'')
        replies=[json.loads(line)['result'] for line in out.stdout.splitlines()]
        self.assertEqual(len(replies[1]['tools']),6)
        self.assertFalse(json.loads(replies[2]['content'][0]['text'])['enabled'])
        self.assertTrue(replies[3]['isError'])

    def test_quote_confirm_replay_and_refusal(self):
        s=self.server
        client=FakeClient()
        client.key='fixture'
        class LocalClient:
            vault=None
            def __init__(self,key):
                self.key=key
            def quote(self,*args,**kwargs):
                return client.quote(*args,**kwargs)
            def request(self,*args,**kwargs):
                return client.request(*args,**kwargs)
        args=dict(model_id='fal-ai/flux/schnell',prompt='A pear')
        with patch.object(s,'tier','economy'),patch.object(s,'key','fixture'),patch.object(s,'confirm',return_value=True) as accept,patch.object(s.core,'Client',LocalClient),patch.object(s.Vault,'save',return_value=('local.png',(512,512))):
            self.assertFalse(s.execute('fal_quote',dict(args,model_id='google/nano-banana-3'))['success'])
            ticket=s.execute('fal_quote',args)['ticket']
            self.assertEqual(client.calls,[])
            accept.return_value=False
            self.assertEqual(s.execute('fal_generate',dict(ticket=ticket))['error_type'],'cancelled')
            self.assertEqual(client.calls,[])
            accept.return_value=True
            a=dict(ticket=s.execute('fal_quote',args)['ticket'])
            first=s.execute('fal_generate',a)
            self.assertTrue(first['success'],first)
            self.assertNotIn('image',first)
            self.assertEqual(s.execute('fal_generate',a)['job_id'],first['job_id'])
            self.assertEqual(s.execute('fal_status',a)['job_id'],first['job_id'])
            self.assertEqual(len([v for v in client.calls if v[0]=='POST']),1)
