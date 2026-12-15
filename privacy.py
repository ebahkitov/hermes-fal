"""FAL owner-only image transport. Never give the CDN an API key."""
import base64
import hashlib
import json
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
import tempfile
import os

from .media import media_url, NoRedirect

HEADERS={'X-Fal-Store-IO':'0','X-Fal-Object-Lifecycle-Preference':json.dumps(
    dict(initial_acl=dict(default='forbid',rules=[]),expiration_duration_seconds=3600))}


def exchange(request,limit=1048576):
    with urllib.request.build_opener(NoRedirect()).open(request,timeout=25) as r:
        raw=r.read(limit+1)
        if len(raw)>limit or r.status not in (200,201,204):
            raise ValueError('bad_storage_response')
        return raw


def check_url(url):
    if not media_url(url) or urllib.parse.urlsplit(url).query:
        raise ValueError('untrusted_storage_link')


def check_private(url):
    check_url(url)
    try:
        exchange(urllib.request.Request(url),0)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code in (403,404):
            return
    raise ValueError('private_access_not_verified')


def safe_svg(raw):
    """Serialize a static subset. Disallow active content, external resources and CSS."""
    import re
    from xml.etree import ElementTree as ET
    if len(raw)>4*1024*1024 or b'<!' in raw or b'\x00' in raw:
        raise ValueError('unsafe_svg')
    ns='{http://www.w3.org/2000/svg}'
    root=ET.fromstring(raw.decode('utf-8-sig'))
    if root.tag!=ns+'svg':
        raise ValueError('invalid_svg')
    tags={'svg','defs','g','circle','ellipse','line','path','rect','polygon','polyline',
          'linearGradient','radialGradient','stop','clipPath','title','desc','text','tspan'}
    attrs=set(('id viewBox version preserveAspectRatio width height x y x1 y1 x2 y2 r rx ry cx cy fx fy '
               'fill fill-rule fill-opacity stroke stroke-width stroke-linecap stroke-linejoin stroke-opacity '
               'stroke-miterlimit stroke-dasharray stroke-dashoffset opacity d points transform clip-path clip-rule '
               'gradientUnits gradientTransform spreadMethod offset stop-color stop-opacity font-size text-anchor').split())
    for i,element in enumerate(root.iter()):
        if i>50000 or element.tag not in {ns+t for t in tags} or not element.attrib.keys()<=attrs:
            raise ValueError('unsafe_svg')
        element.tag=element.tag[len(ns):]
        for k,v in element.attrib.items():
            if k in ('fill','stroke','clip-path','stop-color') and not re.fullmatch(
                    r'#[a-fA-F0-9]{3,8}|[a-zA-Z]+|rgba?\([0-9.,% ]+\)|url\(#[A-Za-z0-9_.:-]+\)',v):
                raise ValueError('unsafe_svg_paint')
    root.set('xmlns',ns[1:-1])
    wh=[]
    for field in ('width','height'):
        value=root.get(field,'').removesuffix('px')
        if not value.isdecimal() or not 1<=int(value)<=8192:
            raise ValueError('invalid_svg_size')
        wh.append(int(value))
    return ET.tostring(root,encoding='utf-8'),tuple(wh)


class Vault:
    def __init__(self,key,directory):
        self.key=key
        self.directory=Path(directory)
        self.token=None
        self.refs={}

    def control(self,action,data):
        if action not in ('auth/token','upload/initiate'):
            raise ValueError('bad_storage_operation')
        return json.loads(exchange(urllib.request.Request(
            'https://rest.fal.ai/storage/'+action+'?storage_type=fal-cdn-v3',
            data=json.dumps(data).encode(),headers={**HEADERS,'Authorization':'Key '+self.key,
            'Content-Type':'application/json'})))

    def read(self,url):
        check_private(url)
        if not self.token:
            self.token=self.control('auth/token',{})['token']
        return exchange(urllib.request.Request(url,headers={'Authorization':'Bearer '+self.token}),32*1024*1024)

    def upload(self,uri):
        digest=hashlib.sha256(uri.encode()).digest()
        if digest in self.refs:
            return self.refs[digest]
        prefix,encoded=uri.split(',',1)
        mime=prefix[5:].split(';')[0]
        ext={'image/png':'png','image/webp':'webp','image/jpeg':'jpg'}[mime]
        raw=base64.b64decode(encoded,validate=True)
        if not 0<len(raw)<=10*1024*1024:
            raise ValueError('invalid_upload_size')
        init=self.control('upload/initiate',dict(file_name='reference.'+ext,content_type=mime))
        put,url=init['upload_url'],init['file_url']
        check_url(url)
        if not media_url(put):
            raise ValueError('invalid_upload_destination')
        exchange(urllib.request.Request(put,data=raw,method='PUT',headers={'Content-Type':mime}))
        if self.read(url)!=raw:
            raise ValueError('private_upload_unverified')
        self.refs[digest]=url
        return url

    def payload(self,obj):
        if isinstance(obj,dict):
            return {k:self.payload(v) if k!='prompt' else v for k,v in obj.items()}
        if isinstance(obj,list):
            return [self.payload(x) for x in obj]
        if isinstance(obj,str) and obj.startswith('data:image/'):
            return self.upload(obj)
        return obj

    def save(self,url,*,svg=False):
        from .media import dimensions_from_header,MAX_HEADER_BYTES
        raw=self.read(url)
        if svg:
            raw,wh=safe_svg(raw)
        elif raw.startswith((b'GIF87a',b'GIF89a')):
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(raw)) as animation:
                wh=animation.size
                if wh[0]*wh[1]>8294400 or not 2<=animation.n_frames<=16 or wh[0]*wh[1]*animation.n_frames>8294400:
                    raise ValueError('invalid_animation')
                for i in range(animation.n_frames):
                    animation.seek(i)
                    animation.load()
        else:
            wh=dimensions_from_header(raw[:MAX_HEADER_BYTES])
        path=local_path(self.directory,url).with_suffix('.svg' if svg else '.png' if raw.startswith(b'\x89PNG') else '.jpg' if raw.startswith(b'\xff\xd8') else '.gif' if raw.startswith(b'GIF') else '.webp')
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            f.write(raw)
        os.replace(f.name,path)
        return path,wh


def local_path(base,url):
    check_url(url)
    return Path(base)/'private-media'/(hashlib.sha256(url.encode()).hexdigest()+'.image')


def stored_reader(journal,reader):
    def read(url):
        if isinstance(getattr(journal,'path',None),Path) and media_url(url) and not urllib.parse.urlsplit(url).query:
            path=local_path(journal.path.parent,url)
            for ext in ('.png','.jpg','.webp'):
                if path.with_suffix(ext).is_file():
                    return path.with_suffix(ext).read_bytes()
        return reader(url)
    return read
