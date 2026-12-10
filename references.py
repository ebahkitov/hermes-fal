"""Confined Hermes attachment loading. Never download images with a FAL credential."""
import asyncio
import base64

MAX_REFERENCE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024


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
        encoded=[]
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
            encoded.append('data:'+item.mime+';base64,'+base64.b64encode(item.data).decode('ascii'))
        return encoded[:len(sources)], encoded[-1] if mask else None
    return asyncio.run(resolve_all())
