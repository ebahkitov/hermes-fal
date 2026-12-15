import importlib.util
import json
import os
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

    def test_secret_paste_controls(self):
        import tkinter as tk
        from unittest.mock import Mock
        from types import SimpleNamespace
        entry=Mock()
        from tkinter import ttk
        with patch.object(tk,'Menu') as menu, patch.object(ttk,'Button') as button:
            self.server.secret_controls(entry,Mock())
            entry.clipboard_get.assert_not_called()
            bindings={args[0]:args[1] for args,_ in entry.bind.call_args_list}
            entry.clipboard_get.return_value='  example-only\r\n'
            for action in (button.call_args.kwargs['command'], menu.return_value.add_command.call_args_list[0].kwargs['command'],
                           bindings['<<Paste>>'],bindings['<Shift-Insert>'],
                           lambda:bindings['<Control-KeyPress>'](SimpleNamespace(keycode=86,keysym='Cyrillic_em'))):
                entry.reset_mock()
                self.assertEqual(action(),'break')
                entry.delete.assert_called_once_with(0,'end')
                entry.insert.assert_called_once_with(0,'example-only')
            entry.reset_mock()
            entry.clipboard_get.side_effect=tk.TclError('unavailable')
            bindings['<<Paste>>']()
            entry.delete.assert_not_called()
            entry.insert.assert_not_called()

    def test_prices_and_offline_selection(self):
        s=self.server
        mid='google/nano-banana-3'
        self.assertEqual(s.rate_text({},mid),'Нет тарифа')
        self.assertIn('$0 · 1K',s.rate_text({'examples':{mid:{'1':{'create':0}}}},mid))
        self.assertEqual(s.rate_text({'rates':{mid:[dict(unit_price=.002,currency='USD',unit='units')]}},mid),'$0,002 / units')
        with tempfile.TemporaryDirectory() as d,patch.object(s,'HOME',Path(d)):
            before=s.read_sets()
            after={k:('Set '+str(i),[list(s.CHOICES)[i]]) for i,k in enumerate(s.SLOTS)}
            self.assertEqual(len(after),5)
            s.write_sets(before,after)
            self.assertEqual(s.read_sets(),after)
            with self.assertRaises(ValueError):
                s.write_sets(before,dict(after,custom1=('Other',[mid])))
            with self.assertRaises(ValueError):
                s.write_sets(after,dict(after,custom6=('Six',[mid])))
            s.write_sets(after,dict(after,custom1=('Empty',[])))
            self.assertEqual(s.read_sets(),dict(after,custom1=('Empty',[])))
            self.assertEqual(set(s.GROUPS['auto']),set(s.CHOICES))

    def test_agent_planning_and_37_payloads(self):
        s=self.server
        ref='data:image/png;base64,AA=='
        with patch.object(s,'tier','auto'):
            bases=s.catalog.MODEL_BY_ID
            cases=[(mid,n) for mid,row in bases.items() for n in range(1+bool(row.get('edit_endpoint')))]
            cases.extend((mid,s.capabilities(mid)['reference_range'][0]) for mid in s.specialists.SPECIAL.values())
            seen=set()
            for mid,n in cases:
                with self.subTest(model=mid,references=n):
                    c=s.execute('fal_capabilities',dict(model_id=mid))
                    self.assertTrue(c['active'])
                    settings=dict(model_id=mid,prompt='Blue ball')
                    if c['sizes']:
                        settings.update(resolution=min(c['sizes']),quality='fast')
                    plan=s.prepare(s.engine('test'),settings,[ref]*n,ref if c['mask_required'] else None)
                    self.assertNotIn('error_type',plan,mid)
                    seen.add(plan['model'])
                    payload=plan['payload']
                    self.assertTrue(payload.get('enable_safety_checker') is True or
                                    (payload.get('safety_tolerance')=='1' and payload.get('limit_generations') is True))
            self.assertEqual(len(seen),37)
            for op,count in [('create',0),('edit',2),('mask',1),('layers',1),('upscale',1)]:
                self.assertTrue(s.execute('fal_plan',dict(purpose=op,references=count))['success'])
            args=dict(model_id='fal-ai/flux/schnell',prompt='A pear',native={'enable_safety_checker':False})
            self.assertFalse(s.prepare(s.engine('test'),args,[],None)['success'])

    @unittest.skipUnless(sys.platform=='win32','Windows DPAPI')
    def test_windows_access(self):
        s=self.server
        with tempfile.TemporaryDirectory() as d,patch.object(s,'HOME',Path(d)):
            s.save_access(('test-access','test-billing'),'auto',.10)
            self.assertNotIn(b'test-access',(s.HOME/'access.bin').read_bytes())
            self.assertEqual(s.restore_access(),('test-access','test-billing','auto',.10))
            s.save_access(('',''),'off',.1)
            self.assertEqual(s.restore_access()[:2],('',''))

    def test_selected_reference_scope(self):
        s=self.server
        with patch.object(s,'pick',return_value=['data:image/png;base64,AA==']),patch.dict(s.inputs,clear=True):
            token=s.image_library({'count':1})['handles'][0]
            self.assertTrue(s.selected_input(token).startswith('data:image/png'))
            with self.assertRaises(ValueError):
                s.selected_input('C:/private.png')
            s.image_library({'count':1})
            with self.assertRaises(ValueError):
                s.selected_input(token)

    def test_stdio(self):
        manifest=json.loads((self.root/'mcp.json').read_text())
        config=manifest['mcpServers']['fal-studio']
        commands=[('initialize',{}),('tools/list',{}),('tools/call',{'name':'fal_inventory'}),
                  ('tools/call',{'name':'fal_generate','arguments':{'ticket':'a'*64}})]
        payload=''.join(json.dumps(dict(id=i,jsonrpc='2.0',method=m,params=p))+'\n' for i,(m,p) in enumerate(commands))
        out=subprocess.run([sys.executable]+[v.replace('$'+'{PLUGIN_ROOT}',str(self.root)) for v in config['args']],
                          cwd=self.root,env={**os.environ,"LOCALAPPDATA":str(self.root)},check=True,input=payload,text=True,capture_output=True,timeout=15)
        self.assertEqual(out.stderr,'')
        replies=[json.loads(line)['result'] for line in out.stdout.splitlines()]
        self.assertEqual(len(replies[1]['tools']),9)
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
        with patch.dict(s.GROUPS,custom1=[args['model_id']]),patch.object(s,'tier','custom1'),patch.object(s,'key','fixture'),patch.object(s,'confirm',return_value=True) as accept,patch.object(s.core,'Client',LocalClient),patch.object(s.Vault,'save',return_value=('local.png',(512,512))):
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
