"""Local export of verified Qwen layers from one completed job in this chat."""
from pathlib import Path
from struct import pack
import tempfile
from .privacy import local_path
from .specialists import SPECIAL


def write_layers(directory, paths):
    from PIL import Image
    if not 1<=len(paths)<=11:
        raise ValueError('invalid_layer_count')
    records,planes=[],[]
    canvas=None
    for i,path in enumerate(paths,1):
        with Image.open(path) as raw:
            w,h=raw.size
            if (raw.format!='PNG' or w*h*len(paths)>32000000 or max(w,h)>8192
                    or canvas is not None and canvas.size!=raw.size):
                raise ValueError('incompatible_layer_geometry')
            if canvas is None:
                canvas=Image.new('RGBA',raw.size)
            layer=raw.convert('RGBA')
        canvas.alpha_composite(layer)
        name=('Layer '+str(i)).encode('ascii')
        title=bytes([len(name)])+name
        extra=bytes(8)+title+bytes(-len(title)%4)
        channels=b''.join(pack('>hI',c,2+w*h) for c in (0,1,2,-1))
        records.append(pack('>4iH',0,0,h,w,4)+channels+b'8BIMnorm'+bytes([255,0,0,0])+pack('>I',len(extra))+extra)
        planes.append(b''.join(bytes(2)+band.tobytes() for band in layer.split()))
    length=2+sum(map(len,records))+sum(map(len,planes))
    folder=Path(tempfile.mkdtemp(prefix='layers-',dir=directory))
    target=folder/'layers.psd'
    with target.open('xb') as f:
        f.write(b'8BPS'+pack('>H6xHIIHH',1,4,h,w,8,3)+bytes(8))
        f.write(pack('>IIh',length+8,length,-len(paths)))
        for block in records+planes:
            f.write(block)
        f.write(bytes(6))
        for band in canvas.split():
            f.write(band.tobytes())
    preview=folder/'preview.png'
    canvas.save(preview)
    return dict(success=True,psd=str(target),preview=str(preview),layers=len(paths),
                width=w,height=h,order='first PNG at bottom',inference_submitted=False)


def export(journal,sid,jobs):
    try:
        if not sid or sid=='default' or not isinstance(jobs,list) or len(jobs)!=1 or not isinstance(jobs[0],str):
            raise ValueError('one_job_required')
        record=journal.get(jobs[0])
        if not record or record['session']!=sid or record['state']!='COMPLETED' or record['model']!=SPECIAL['layers']:
            raise ValueError('invalid_layer_job')
        base=journal.path.parent
        paths=[local_path(base,x['url']).with_suffix('.png') for x in record['result']['images']]
        if any(p.is_symlink() or not p.is_file() for p in paths):
            raise ValueError('missing_png')
        return write_layers(base,paths)
    except Exception:
        return dict(success=False,error_type='psd_requires_local_aligned_qwen_pngs_and_pillow',
                    inference_submitted=False,retry_generation=False)
