import types
import unittest
from test_core import core

refs=__import__(core.__package__+'.references',fromlist=['prepare_references'])


class ReferenceTests(unittest.TestCase):
    def test_local_guard_runs_before_resolver_and_bytes_are_inlined(self):
        calls=[]
        def guard(source): calls.append(('guard',source))
        async def resolve(source):
            calls.append(('resolve',source))
            return types.SimpleNamespace(data=b'fixture-image',mime='image/png')
        images,mask=refs.prepare_references(['picture.png'],'mask.png',resolver=resolve,guard=guard)
        self.assertEqual(calls,[('guard','picture.png'),('resolve','picture.png'),('guard','mask.png'),('resolve','mask.png')])
        self.assertTrue(images[0].startswith('data:image/png;base64,'))
        self.assertTrue(mask.startswith('data:image/png;base64,'))

    def test_denied_secret_never_reaches_resolver(self):
        async def resolve(source): raise AssertionError('must not read source')
        def guard(source): raise ValueError('denied')
        with self.assertRaises(ValueError):
            refs.prepare_references(['.env'],resolver=resolve,guard=guard)

    def test_oversize_or_non_image_is_rejected_without_downscaling(self):
        for data,mime in ((b'x'*(refs.MAX_REFERENCE_BYTES+1),'image/png'),(b'not-image','text/plain')):
            async def resolve(source): return types.SimpleNamespace(data=data,mime=mime)
            with self.subTest(mime=mime), self.assertRaises(ValueError):
                refs.prepare_references(['fixture'],resolver=resolve,guard=lambda source:None)

    def test_mask_requires_png_and_reference(self):
        async def resolve(source): return types.SimpleNamespace(data=b'fixture',mime='image/jpeg')
        for sources in ([],['image']):
            with self.subTest(sources=sources),self.assertRaises(ValueError):
                refs.prepare_references(sources,'mask',resolver=resolve,guard=lambda source:None)


if __name__=='__main__': unittest.main()
