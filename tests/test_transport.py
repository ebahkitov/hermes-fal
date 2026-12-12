import io
import unittest
from test_core import core
from fal_safe_test.references import transport,WIRE_BYTES

class Transport(unittest.TestCase):
    def test_exact_small(self):
        source=[('image/png',b'original')]
        self.assertEqual(transport(source),source)

    def test_no_lossy_mask(self):
        with self.assertRaisesRegex(ValueError,'oversize_masked'):
            transport([('image/png',bytes(WIRE_BYTES+1))],True)

    def test_large_batch(self):
        try:
            from PIL import Image,features
        except ImportError:
            self.skipTest('Pillow unavailable')
        if not features.check('webp'):
            self.skipTest('WebP unavailable')
        batch=[]
        for i in range(5):
            buf=io.BytesIO()
            image=Image.new('RGBA' if i==4 else 'RGB',(600,800),(i*50,0,0))
            if i==4:image.putalpha(120)
            image.save(buf,'PNG',compress_level=0)
            batch.append(('image/png',buf.getvalue()))
        out=transport(batch)
        self.assertEqual(len(out),5)
        self.assertLessEqual(sum(len(x) for _,x in out),WIRE_BYTES)
        for i,(mime,data) in enumerate(out):
            with Image.open(io.BytesIO(data)) as decoded:
                self.assertEqual(decoded.size,(600,800))
                self.assertLess(abs(decoded.getpixel((0,0))[0]-i*50),5)
                if i==4:self.assertEqual(decoded.getpixel((0,0))[3],120)
