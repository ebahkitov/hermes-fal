import importlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from test_core import core

books=importlib.import_module(core.__package__+'.books')
rates=importlib.import_module(core.__package__+'.rate_card')


class Tests(unittest.TestCase):
    def test_submit_with_private_media(self):
        from unittest.mock import patch
        import json
        client=core.Client("fixture")
        client.vault=Mock()
        client.vault.payload.return_value={"image_urls":["https://private.invalid/image"]}
        data={"image_urls":["data:image/png;base64,AAAA"], "prompt":"fixture"}
        self.assertNotEqual(data,client.protected(data))
        with patch.object(core.urllib.request,'build_opener') as op:
            op.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
            client.request('POST',core.QUEUE+'bytedance/seedream/v5/pro/edit',data)
            req=op.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(req.data),data)
            self.assertIn('forbid',req.get_header('X-fal-object-lifecycle-preference'))
            self.assertEqual(req.get_header('X-fal-store-io'),'0')
            client.vault.payload.assert_called_once()

    def test_common_prompt_once(self):
        batch=importlib.import_module(core.__package__+'.batch')
        common="shared "*160
        series=[str(i)+'\n'+common for i in range(10)]
        head,unique=batch.split_common(series)
        self.assertEqual(head,common)
        self.assertEqual([u+'\n'+head for u in unique],series)
        self.assertEqual(batch.split_common(['foo','bar']),('', ['foo','bar']))

    def test_privacy(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        m=importlib.import_module(core.__package__+'.privacy')
        vault=m.Vault('fixture','.')
        with patch.object(m,'exchange',return_value=b'') as x:
            with self.assertRaises(ValueError):
                vault.read('https://v3b.fal.media/file.png')
            x.assert_called_once()
            self.assertIsNone(x.call_args.args[0].get_header('Authorization'))
            x.reset_mock()
            with self.assertRaises(ValueError):
                vault.read('https://outside.invalid/x')
            x.assert_not_called()
        with patch.object(m,'exchange',side_effect=[HTTPError('url',404,'',{},None),b'{"token":"temporary"}',b'content']) as x:
            self.assertEqual(vault.read('https://v3b.fal.media/file.png'),b'content')
            self.assertEqual(x.call_args.args[0].get_header('Authorization'),'Bearer temporary')
            self.assertIn('forbid',m.HEADERS['X-Fal-Object-Lifecycle-Preference'])

    def test_examples(self):
        model='google/nano-banana-3'
        price=[dict(unit='units',currency='USD',unit_price=1)]
        def estimate(items,key):
            self.assertLessEqual(len(items),20)
            return dict(currency='USD',items=[dict(index=i,status='complete',endpoint_id=r['endpoint_id'],
                        cost_subtotal='0.04',warnings=['partial'] if i==1 else []) for i,r in enumerate(items)])
        table=rates.card({model:price,model+'/edit':price},'fake',estimate)
        self.assertEqual(table[model]['1']['create'],.04)
        self.assertIsNone(table[model]['1']['edit'])
        self.assertEqual(table[model]['8']['edit'],.04)

    @unittest.skipUnless(importlib.util.find_spec('reportlab') and importlib.util.find_spec('PIL'),'PDF dependencies')
    def test_local_revision(self):
        from PIL import Image
        f=io.BytesIO()
        img=Image.new('RGBA',(400,400),'red')
        img.putpixel((0,0),(0,0,0,0))
        img.save(f,'PNG')
        j=Mock()
        j.get.return_value=dict(session='a',state='COMPLETED',result=dict(images=[dict(url='https://v3.fal.media/x.png')]))
        read=Mock(return_value=f.getvalue())
        with tempfile.TemporaryDirectory() as d:
            spec=dict(title='Остров',trim_mm=[135,200],full_art=True,activity='Рисунок',spine_mm=10,wrap_mm=20)
            a=books.publish(j,'a',dict(jobs=['A','B'],pages=[dict(text='Первая'),dict(text='Вторая')],book=spec),d,d,read)
            self.assertEqual(a['pages']%4,0)
            self.assertEqual(a['trim_mm'],[135,200])
            b=books.publish(j,'a',dict(revision=a['revision'],changes=[dict(scene=2,text='Правка')]),d,d,read)
            self.assertEqual(read.call_count,2)
            self.assertTrue(Path(b['cover']).is_file())
            self.assertNotEqual(a['revision'],b['revision'])
            with self.assertRaises(FileNotFoundError):
                books.publish(j,'b',dict(revision=a['revision']),d,d,read)
            for op in ('coloring','stickers'):
                self.assertTrue(books.sheets(j,'a',dict(operation=op,jobs=['A']),d,read)['success'])
