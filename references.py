"""Confined Hermes attachment loading. Never download images with a FAL credential."""
import asyncio
import base64

MAX_REFERENCE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
# Local envelope, not a claimed provider limit. Leave room for base64 and JSON.
WIRE_BYTES = 640 * 1024

def transport(items, masked=False):
    """Keep order and originals. Never resize masks or discard transparency."""
    total=sum(len(data) for _,data in items)
    if total<=WIRE_BYTES:
        return items
    if masked:
        raise ValueError('oversize_masked_references')
    from io import BytesIO
    from PIL import Image,ImageOps
    out=[]
    remaining=WIRE_BYTES
    for i,(mime,data) in enumerate(items):
        quota=remaining//(len(items)-i)
        if len(data)<=quota:
            out.append((mime,data))
            remaining-=len(data)
            continue
        with Image.open(BytesIO(data),formats=('PNG','JPEG','WEBP')) as im:
            if im.width*im.height>24000000 or getattr(im,'is_animated',False):
                raise ValueError('unsafe_reference_geometry')
            im=ImageOps.exif_transpose(im)
            alpha='A' in im.getbands() or 'transparency' in im.info
            im=im.convert('RGBA' if alpha else 'RGB')
            im.info.clear()
            for edge,quality in ((1920,91),(1536,87),(1280,84),(1024,82),(896,79),(768,76),(640,74)):
                fit=im.copy()
                fit.thumbnail((edge,edge),Image.Resampling.LANCZOS)
                buf=BytesIO()
                fit.save(buf,'WEBP' if alpha else 'JPEG',quality=quality)
                if buf.tell()<=quota:
                    out.append(('image/webp' if alpha else 'image/jpeg',buf.getvalue()))
                    remaining-=buf.tell()
                    break
            else:
                raise ValueError('reference_transport_limit')
    return out


def prepare_references(sources=None, mask=None, *, task_id=None, resolver=None, guard=None):
    if sources is None:
        sources=[]
    if not isinstance(sources,list) or len(sources)>16 or any(not isinstance(s,str) or not s.strip() or len(s)>4096 for s in sources):
        raise ValueError('invalid_reference_images')
    if mask is not None and (not isinstance(mask,str) or not mask.strip() or len(mask)>4096 or not sources):
        raise ValueError('invalid_mask_source')
    if not sources and mask is None:
        return [], None
    # This internal resolver is the same confinement/SSRF/website-policy path as
    # Hermes' image tool. Fail closed if a future Hermes update removes it.
    if resolver is None:
        from tools.image_source import resolve_image_source, ResolveContext
        async def resolver(source):
            return await resolve_image_source(source, ResolveContext(task_id=task_id), permitted=('image',))
    if guard is None:
        from agent.file_safety import raise_if_read_blocked
        guard=raise_if_read_blocked
    async def resolve_all():
        total=0
        items=[]
        for index,source in enumerate([*sources,*([mask] if mask else [])]):
            # Mandatory guard before any local path read, including file:// paths.
            if not source.startswith(('https://','http://')):
                guard(source.removeprefix('file://'))
            item=await resolver(source)
            if item.mime not in ('image/png','image/jpeg','image/webp') or not isinstance(item.data,bytes):
                raise ValueError('unsupported_reference_image_format')
            size=len(item.data);total+=size
            if not size or size>MAX_REFERENCE_BYTES or total>MAX_TOTAL_BYTES:
                raise ValueError('reference_image_size_limit')
            if mask and index==len(sources) and item.mime!='image/png':
                raise ValueError('mask_must_be_lossless_png')
            items.append((item.mime,item.data))
        encoded=['data:'+mime+';base64,'+base64.b64encode(data).decode('ascii')
                 for mime,data in transport(items,bool(mask))]
        return encoded[:len(sources)], encoded[-1] if mask else None
    return asyncio.run(resolve_all())
