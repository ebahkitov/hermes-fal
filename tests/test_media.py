"""Bounded unauthenticated CDN header probes; no real HTTP or inference."""
import importlib
from pathlib import Path
import struct
import sys
import types
import unittest
from unittest.mock import patch

package=types.ModuleType('fal_media_test')
package.__path__=[str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__]=package
media=importlib.import_module(package.__name__+'.media')
URL='https://v3b.fal.media/files/fixture.png'


def png(width=1024,height=768):
    return b'\x89PNG\r\n\x1a\n'+struct.pack('>I',13)+b'IHDR'+struct.pack('>II',width,height)+b'\x08\x02\x00\x00\x00'+b'crc!'


def jpeg(width=1152,height=768):
    return b'\xff\xd8\xff\xe0\x00\x06abcd\xff\xc2'+struct.pack('>H',11)+b'\x08'+struct.pack('>HH',height,width)+b'\x01\x01\x11\x00'


def webp(kind,payload):
    chunk=kind+struct.pack('<I',len(payload))+payload+b'\x00'*(len(payload)%2)
    return b'RIFF'+struct.pack('<I',4+len(chunk))+b'WEBP'+chunk


class Response:
    def __init__(self,data=None,status=206,url=URL,headers=None):
        self.data=png() if data is None else data
        self.status=status
        self.url=url
        self.headers={} if headers is None else headers
        self.reads=[]
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def geturl(self):return self.url
    def read(self,count):
        self.reads.append(count)
        return self.data[:count]


class MediaTests(unittest.TestCase):
    def test_png_and_progressive_jpeg_dimensions(self):
        self.assertEqual(media.dimensions_from_header(png()),(1024,768))
        self.assertEqual(media.dimensions_from_header(jpeg()),(1152,768))
        self.assertEqual(media.dimensions_from_header(png(65536,1)),(65536,1))

    def test_all_webp_header_variants(self):
        width,height=1536,1024
        vp8x=b'\x00'*4+(width-1).to_bytes(3,'little')+(height-1).to_bytes(3,'little')
        vp8l=b'\x2f'+((width-1)|((height-1)<<14)).to_bytes(4,'little')
        vp8=b'\x00'*3+b'\x9d\x01\x2a'+struct.pack('<HH',width,height)
        for kind,payload in [(b'VP8X',vp8x),(b'VP8L',vp8l),(b'VP8 ',vp8)]:
            with self.subTest(kind=kind):
                self.assertEqual(media.dimensions_from_header(webp(kind,payload)),(width,height))

    def test_dimensions_and_header_budgets_are_enforced(self):
        for data in (png(0,768),png(65537,768),png(1024,0),b'x'*(65536+1)):
            with self.subTest(length=len(data)),self.assertRaises(media.MediaError):
                media.dimensions_from_header(data)
        # A JPEG whose SOF lies beyond the header budget must not trigger more reads.
        prefix=b'\xff\xd8\xff\xe0'+struct.pack('>H',65533)+b'x'*65530
        with self.assertRaises(media.MediaError):media.dimensions_from_header(prefix[:65536])

    def test_truncated_and_unknown_formats_fail_closed(self):
        for data in (b'',b'GIF89a',png()[:24],jpeg()[:-3],webp(b'VP8X',b'\x00'*9),
                     b'RIFF\x04\x00\x00\x00WEBP',b'\xff\xd8\xff\xda'):
            with self.subTest(data=data[:12]),self.assertRaises(media.MediaError):
                media.dimensions_from_header(data)

    def test_untrusted_urls_never_construct_an_opener(self):
        unsafe=['http://fal.media/a','https://fal.media.attacker.test/a','https://attacker.test/fal.media',
                'https://fal.media:444/a','https://user:secret@fal.media/a','https://fal.media/a#x',
                'https://fal.media/a\nAuthorization:secret','https://evil\\@fal.media/a',
                'https://fal.media./a','https://a..fal.media/a','https://-a.fal.media/a',None]
        with patch.object(media.urllib.request,'build_opener',side_effect=AssertionError('network')):
            for url in unsafe:
                with self.subTest(url=url),self.assertRaises(media.MediaError):media.image_dimensions(url)
        for url in (URL,'https://fal.media:443/a'):
            self.assertTrue(media.media_url(url))

    def test_request_is_bounded_unauthenticated_and_redirects_disabled(self):
        response=Response()
        opener=types.SimpleNamespace(open=lambda request,timeout:response)
        with patch.object(media.urllib.request,'build_opener',return_value=opener) as factory:
            self.assertEqual(media.image_dimensions(URL),(1024,768))
        self.assertEqual(response.reads,[65536])
        self.assertTrue(any(isinstance(handler,media.NoRedirect) for handler in factory.call_args.args))
        self.assertIsNone(media.NoRedirect().redirect_request(None,None,302,'found',{},'https://attacker.test/'))
        captured={}
        def opened(request,timeout):
            captured.update(headers=dict(request.header_items()),timeout=timeout,method=request.get_method())
            return Response()
        with patch.object(media.urllib.request,'build_opener',return_value=types.SimpleNamespace(open=opened)):
            media.image_dimensions(URL)
        self.assertEqual(captured['timeout'],20)
        self.assertEqual(captured['method'],'GET')
        self.assertEqual(captured['headers']['Range'],'bytes=0-65535')
        self.assertNotIn('Authorization',captured['headers'])
        self.assertNotIn('Cookie',captured['headers'])

    def test_redirect_encoding_and_network_errors_do_not_leak_urls_or_secrets(self):
        for response in (Response(status=302),Response(url='https://attacker.test/a'),Response(headers={'Content-Encoding':'gzip'})):
            with patch.object(media.urllib.request,'build_opener',return_value=types.SimpleNamespace(open=lambda *a,**k:response)):
                with self.assertRaises(media.MediaError):media.image_dimensions(URL)
        def broken(*args,**kwargs):raise OSError('secret-token '+URL)
        with patch.object(media.urllib.request,'build_opener',return_value=types.SimpleNamespace(open=broken)):
            with self.assertRaises(media.MediaError) as caught:media.image_dimensions(URL)
        self.assertEqual(str(caught.exception),'media_header_unavailable')
        self.assertNotIn('secret',str(caught.exception))


if __name__=='__main__':unittest.main()
