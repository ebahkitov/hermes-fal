"""Read image geometry from bounded public CDN headers; never submit inference."""
import struct
import urllib.parse
import urllib.request

MAX_HEADER_BYTES = 65536
TIMEOUT_SECONDS = 20
MAX_DIMENSION = 65536


class MediaError(ValueError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def media_url(url):
    if not isinstance(url,str) or not url or any(ord(char)<=32 or ord(char)==127 for char in url) or '\\' in url:
        return False
    try:
        parsed=urllib.parse.urlsplit(url)
        host=parsed.hostname or ''
        return (parsed.scheme=='https' and parsed.port in (None,443) and not parsed.username
                and not parsed.password and not parsed.fragment and host==host.lower()
                and (host=='fal.media' or host.endswith('.fal.media'))
                and all(part and part[0]!='-' and part[-1]!='-' and all(c.isascii() and (c.isalnum() or c=='-') for c in part) for part in host.split('.')))
    except (ValueError,TypeError):
        return False


def _sane(width,height):
    if type(width) is not int or type(height) is not int or not 0<width<=MAX_DIMENSION or not 0<height<=MAX_DIMENSION:
        raise MediaError('invalid_image_dimensions')
    return width,height


def _jpeg(data):
    offset=2
    sof={0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF}
    while offset<len(data):
        if data[offset]!=0xFF:
            break
        while offset<len(data) and data[offset]==0xFF:
            offset+=1
        if offset>=len(data):
            break
        marker=data[offset];offset+=1
        if marker in (0xD9,0xDA,0x00):
            break
        if marker==0x01 or 0xD0<=marker<=0xD8:
            continue
        if offset+2>len(data):
            break
        length=int.from_bytes(data[offset:offset+2],'big')
        if length<2 or offset+length>len(data):
            break
        if marker in sof:
            if length<8:
                break
            height,width=struct.unpack('>HH',data[offset+3:offset+7])
            return _sane(width,height)
        offset+=length
    raise MediaError('unknown_or_truncated_image_header')


def _webp(data):
    offset=12
    while offset+8<=len(data):
        kind=data[offset:offset+4]
        length=int.from_bytes(data[offset+4:offset+8],'little')
        start=offset+8
        # Encoded image chunks may extend beyond our bounded prefix. Only the
        # format's fixed geometry header is needed, never the pixel payload.
        if kind==b'VP8X' and length>=10 and start+10<=len(data):
            return _sane(1+int.from_bytes(data[start+4:start+7],'little'),1+int.from_bytes(data[start+7:start+10],'little'))
        if kind==b'VP8L' and length>=5 and start+5<=len(data) and data[start]==0x2F:
            packed=int.from_bytes(data[start+1:start+5],'little')
            if packed>>29:
                break
            return _sane(1+(packed&0x3FFF),1+((packed>>14)&0x3FFF))
        if kind==b'VP8 ' and length>=10 and start+10<=len(data) and not data[start]&1 and data[start+3:start+6]==b'\x9d\x01\x2a':
            width,height=struct.unpack('<HH',data[start+6:start+10])
            return _sane(width&0x3FFF,height&0x3FFF)
        offset=start+length+(length&1)
    raise MediaError('unknown_or_truncated_image_header')


def dimensions_from_header(data):
    """Parse PNG/JPEG/WebP headers without decoding pixels or unbounded allocation."""
    if not isinstance(data,bytes) or len(data)>MAX_HEADER_BYTES:
        raise MediaError('image_header_limit_exceeded')
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        if len(data)<33 or data[8:16]!=b'\x00\x00\x00\x0dIHDR':
            raise MediaError('unknown_or_truncated_image_header')
        return _sane(*struct.unpack('>II',data[16:24]))
    if data.startswith(b'\xff\xd8'):
        return _jpeg(data)
    if len(data)>=12 and data[:4]==b'RIFF' and data[8:12]==b'WEBP' and int.from_bytes(data[4:8],'little')>=4:
        return _webp(data)
    raise MediaError('unknown_or_truncated_image_header')


def image_dimensions(url):
    """Fetch at most 64 KiB from a fixed public CDN, without authentication."""
    if not media_url(url):
        raise MediaError('untrusted_media_url')
    request=urllib.request.Request(url,method='GET',headers={
        'Range':f'bytes=0-{MAX_HEADER_BYTES-1}','Accept-Encoding':'identity','Accept':'image/*'})
    # No redirect, cookies, authorization handler or environment proxy credentials.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    try:
        with opener.open(request,timeout=TIMEOUT_SECONDS) as response:
            if response.status not in (200,206) or response.geturl()!=url:
                raise MediaError('untrusted_media_response')
            if response.headers.get('Content-Encoding','identity').lower() not in ('identity',''):
                raise MediaError('unsupported_media_encoding')
            header=response.read(MAX_HEADER_BYTES)
        return dimensions_from_header(header)
    except MediaError:
        raise
    except Exception:
        # Do not echo signed URLs, request headers, credentials or upstream errors.
        raise MediaError('media_header_unavailable') from None
