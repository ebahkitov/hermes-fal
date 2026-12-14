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
            spec=dict(title='Остров',activity='Рисунок',spine_mm=10,wrap_mm=20)
            a=books.publish(j,'a',dict(jobs=['A','B'],pages=[dict(text='Первая'),dict(text='Вторая')],book=spec),d,d,read)
            self.assertEqual(a['pages']%4,0)
            b=books.publish(j,'a',dict(revision=a['revision'],changes=[dict(scene=2,text='Правка')]),d,d,read)
            self.assertEqual(read.call_count,2)
            self.assertTrue(Path(b['cover']).is_file())
            self.assertNotEqual(a['revision'],b['revision'])
            with self.assertRaises(FileNotFoundError):
                books.publish(j,'b',dict(revision=a['revision']),d,d,read)
            for op in ('coloring','stickers'):
                self.assertTrue(books.sheets(j,'a',dict(operation=op,jobs=['A']),d,read)['success'])
