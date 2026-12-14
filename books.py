"""Local publication revisions. No provider calls other than retrieving owned images."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import uuid
import zipfile

from .illustrations import review,fetch
from .publication import typography,wrap,star,copy_for


def validate(spec):
    if not isinstance(spec,dict) or set(spec)-{'title','style','characters','back','spine_mm','wrap_mm','activity','budget_usd','trim_mm','full_art'}:
        raise ValueError('invalid_book')
    for k in ('title','style','characters','back','activity'):
        v=spec.get(k,'')
        if not isinstance(v,str) or len(v)>{'title':90,'back':500,'activity':250}.get(k,2000):
            raise ValueError('invalid_book_text')
    if not spec.get('title','').strip():
        raise ValueError('book_title_required')
    trim=spec.get('trim_mm',[148,210])
    if not isinstance(trim,list) or len(trim)!=2 or not all(type(n) is int for n in trim) or not (120<=trim[0]<=250 and 180<=trim[1]<=320):
        raise ValueError('invalid_trim')
    if type(spec.get('full_art',False)) is not bool:
        raise ValueError('invalid_layout')
    if 'budget_usd' in spec:
        n=spec['budget_usd']
        if type(n) not in (float,int) or not 0<n<=10000:
            raise ValueError('invalid_book_budget')
    for field,limit in [('spine_mm',60),('wrap_mm',30)]:
        n=spec.get(field,0)
        if type(n) not in (int,float) or not 0<=n<=limit:
            raise ValueError('invalid_binding')


def render(folder,spec,pages,images):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.lib.colors import HexColor
    typography()
    title=spec['title']
    paper='#FFF9ED'
    dark='#123D3D'
    rust='#A94330'
    gold='#DAA450'
    from PIL import ImageOps
    trim=spec.get('trim_mm',[148,210])
    w,h=[v*mm for v in trim]
    full=spec.get('full_art',False)
    def plate(c,image):
        spread=image.width>image.height
        panels=2 if spread else 1
        if spread and c.getPageNumber()%2:
            bg(c)
            c.setFillColor(HexColor(gold))
            star(c,w/2,h/2,11)
            c.showPage()
        ratio=panels*w/h
        iw=min(image.width,round(image.height*ratio))
        ih=min(image.height,round(image.width/ratio))
        cropped=ImageOps.fit(image,(iw,ih))
        dpi.append(round(iw*72/(w*panels)))
        for index in range(panels):
            slab=cropped.crop((index*iw//panels,0,(index+1)*iw//panels,ih))
            c.drawImage(ImageReader(slab),0,0,w,h,mask='auto')
            c.showPage()

    dpi=[]
    def canvas(name):
        c=Canvas(str(folder/name),pagesize=(w,h),pageCompression=1)
        c.setTitle(title)
        return c
    def bg(c,color=paper,width=w,height=h):
        c.setFillColor(HexColor(color))
        c.rect(0,0,width,height,fill=1,stroke=0)
    def center(c,text,y,pt=12,color=dark,font='FalTitle'):
        c.setFont(font,pt)
        c.setFillColor(HexColor(color))
        c.drawCentredString(w/2,y,text)
    def head(c,text,y,pt,color):
        while pt>11 and len(wrap(text,'FalTitle',pt,w-96))>3:
            pt-=1
        lines=wrap(text,'FalTitle',pt,w-96)
        if y-(len(lines)-1)*pt*1.22<38:
            raise ValueError('cover_text_too_long')
        for line in lines:
            center(c,line,y,pt,color)
            y-=pt*1.22
        return y
    def art(c,im,cy,maxw,maxh):
        scale=min(maxw/im.width,maxh/im.height,72/300)
        rw,rh=im.width*scale,im.height*scale
        dpi.append(round(72/scale))
        x,y=(w-rw)/2,cy-rh/2
        c.setStrokeColor(HexColor(gold))
        c.setLineWidth(.8)
        c.roundRect(x-5,y-5,rw+10,rh+10,7,stroke=1,fill=0)
        c.drawImage(ImageReader(im),x,y,rw,rh,mask='auto')
    def cover(c,back=False):
        for x,y,r in [(38,45,5),(w-38,h-44,5),(52,h-72,3),(w-54,75,3)]:
            c.setFillColor(HexColor(gold))
            star(c,x,y,r)
        if back:
            art(c,images[-1],h*.68,145,145)
            head(c,spec.get('back') or title,h*.48,13,paper)
        else:
            head(c,title,h-83,24,paper)
            art(c,images[0],h*.42,w-81,282)
    c=canvas('cover.pdf')
    margin=spec.get('wrap_mm',0)*mm
    for back in (False,True):
        c.setPageSize((w+margin*2,h+margin*2))
        bg(c,dark,w+margin*2,h+margin*2)
        c.translate(margin,margin)
        cover(c,back)
        c.showPage()
    spine=spec.get('spine_mm',0)*mm
    if spine:
        c.setPageSize((spine+2*margin,h+2*margin))
        bg(c,dark,spine+2*margin,h+2*margin)
        if spine>=6*mm:
            c.translate(margin+spine/2,margin+h/2)
            c.rotate(90)
            c.setFillColor(HexColor(paper))
            c.setFont('FalTitle',min(10,(h-70)/max(1,typography().stringWidth(title,'FalTitle',1))))
            c.drawCentredString(0,-3,title)
        c.showPage()
    c.save()
    c=canvas('block.pdf')
    def end():
        center(c,str(c.getPageNumber()),30,10,rust,'FalLabel')
        c.showPage()
    bg(c)
    head(c,title,h*.72,25,dark)
    art(c,images[0],h*.32,130,130)
    c.showPage()
    for i,((heading,body),image) in enumerate(zip(pages,images),1):
        bg(c)
        center(c,f'{i:02}',h-52,11,rust,'FalLabel')
        y=head(c,heading,h-91,20,dark)-12 if heading else h-100
        for line in wrap(body,'FalBody',14,w-104):
            if y<66:
                end()
                bg(c)
                y=h-75
            c.setFont('FalBody',14)
            c.setFillColor(HexColor(dark))
            c.drawString(52,y,line)
            y-=21
        end()
        bg(c)
        if full:
            plate(c,image)
        else:
            art(c,image,h/2,w-78,h-126)
            end()
    if spec.get('activity'):
        bg(c)
        head(c,spec['activity'],h-76,15,dark)
        c.setStrokeColor(HexColor(gold))
        c.roundRect(45,65,w-90,315,14,stroke=1,fill=0)
        end()
    while c.getPageNumber()%4!=0:
        bg(c)
        center(c,'Для заметок' if c.getPageNumber()%2 else 'Для рисунка',h-75,15,dark)
        if c.getPageNumber()%2:
            c.setStrokeColor(HexColor('#E6D6B8'))
            for n in range(12):
                c.line(50,h-124-34*n,w-50,h-124-34*n)
        end()
    bg(c)
    head(c,title,h*.54,16,dark)
    c.showPage()
    count=c.getPageNumber()-1
    c.save()
    return dict(pages=count,min_ppi=min(dpi),trim_mm=trim,spine_mm=spine/mm,wrap_mm=margin/mm)


def publish(journal,sid,args,base,folder=None,reader=fetch):
    from PIL import Image,ImageOps
    from .privacy import stored_reader
    reader=stored_reader(journal,reader)
    if not isinstance(sid,str) or not sid.strip():
        raise ValueError('missing_chat')
    root=Path(base)/'books'/hashlib.sha256(sid.encode()).hexdigest()
    prior=args.get('revision')
    if 'revision' in args:
        if not isinstance(prior,str) or len(prior)!=32 or any(ch not in 'abcdef0123456789' for ch in prior):
            raise ValueError('invalid_revision')
        src=root/prior
        data=json.loads((src/'book.json').read_text('utf8'))
        if args.get('operation')=='inspect_book':
            return dict(success=True,revision=prior,project=data)
        jobs=data['jobs'][:]
        pages=data['pages'][:]
        spec={**data['book'],**args.get('book',{})}
        if 'jobs' in args or 'pages' in args:
            raise ValueError('use_scene_patch')
        patches=args.get('changes',[])
    else:
        if args.get('operation')=='inspect_book' or 'changes' in args:
            raise ValueError('revision_required')
        jobs=args.get('jobs')
        pages=args.get('pages')
        spec=args.get('book')
        patches=[]
    validate(spec)
    if not isinstance(jobs,list) or not 1<=len(jobs)<=48 or not isinstance(pages,list):
        raise ValueError('invalid_scenes')
    changed=set()
    seen=set()
    for patch in patches:
        n=patch['scene']
        if type(n)!=int or not 1<=n<=len(jobs) or n in seen:
            raise ValueError('invalid_scene_number')
        seen.add(n)
        if 'job' in patch:
            jobs[n-1]=patch['job']
            changed.add(n)
        pages[n-1]={**pages[n-1],**{k:patch[k] for k in ('title','text') if k in patch}}
    copy=copy_for(pages,len(jobs))
    rev=uuid.uuid4().hex
    root.mkdir(exist_ok=True,parents=True)
    target=Path(folder or Path.home()/'Downloads'/'FAL Studio')/('book-'+rev)
    target.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage=Path(temp)/rev
        stage.mkdir()
        images=[]
        pixels=0
        for n,job in enumerate(jobs,1):
            name=f'scene-{n:02}.png'
            if prior and n not in changed:
                raw=(src/name).read_bytes()
            else:
                result=review(journal,sid,[job])
                if not result.get('success') or len(result['scenes'])!=1:
                    raise ValueError('one_completed_image_per_scene_required')
                raw=reader(result['scenes'][0]['url'])
            with Image.open(io.BytesIO(raw),formats=['JPEG','PNG','WEBP']) as im:
                pixels+=im.width*im.height
                if pixels>144000000 or im.width*im.height>72000000 or getattr(im,'is_animated',False):
                    raise ValueError('book_image_limit')
                photo=ImageOps.exif_transpose(im).convert('RGBA')
                photo.save(stage/name)
                images.append(photo)
        stats=render(stage,spec,copy,images)
        record=dict(book=spec,pages=pages,jobs=jobs,parent=prior,print_info=stats)
        (stage/'book.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf8')
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            out=Path(tmp)/rev
            out.mkdir()
            with zipfile.ZipFile(out/'sources.zip','w',zipfile.ZIP_DEFLATED) as z:
                for path in stage.iterdir():
                    z.write(path,path.name)
                    if path.suffix=='.pdf':
                        (out/path.name).write_bytes(path.read_bytes())
            stage.rename(root/rev)
            out.rename(target)
    return dict(success=True,revision=rev,pdf=str(target/'block.pdf'),cover=str(target/'cover.pdf'),
                archive=str(target/'sources.zip'),inference_submitted=False,**stats)


def sheets(journal,sid,args,folder=None,reader=fetch):
    """Package actual FAL line art or transparent cutouts, never invent a silhouette."""
    import base64
    from PIL import Image,ImageOps
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from .privacy import stored_reader
    reader=stored_reader(journal,reader)
    selected=review(journal,sid,args.get('jobs'))
    if not selected.get('success'):
        return selected
    stickers=args['operation']=='stickers'
    if stickers and len(selected['scenes'])>8:
        raise ValueError('eight_stickers_max')
    parent=Path(folder or Path.home()/'Downloads'/'FAL Studio')
    parent.mkdir(parents=True,exist_ok=True)
    name=uuid.uuid4().hex+('.svg' if stickers else '.pdf')
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        path=Path(tmp)/name
        if stickers:
            svg=['<svg xmlns="http://www.w3.org/2000/svg" width="148mm" height="210mm" viewBox="0 0 148 210">']
        else:
            c=Canvas(str(path),pagesize=(148*mm,210*mm))
        for i,row in enumerate(selected['scenes']):
            with Image.open(io.BytesIO(reader(row['url'])),formats=['PNG','JPEG','WEBP']) as raw:
                if raw.width*raw.height>72000000:
                    raise ValueError('image_limit')
                image=ImageOps.exif_transpose(raw).convert('RGBA')
                if stickers:
                    mask=image.getchannel('A')
                    if mask.getextrema()[0]>0 or not mask.getbbox():
                        raise ValueError('transparent_cutout_required')
                    image=image.crop(mask.getbbox())
                    buf=io.BytesIO()
                    image.save(buf,'PNG')
                    data=base64.b64encode(buf.getvalue()).decode()
                    height=100 if len(selected['scenes'])<=4 else 50
                    x,y=4+70*(i%2),5+height*(i//2)
                    svg.append(sticker(image,data,x,y,height))
                else:
                    page=Image.new('RGB',image.size,'white')
                    page.paste(image,mask=image.getchannel('A'))
                    c.drawImage(ImageReader(page.convert('L')),9*mm,9*mm,130*mm,192*mm,preserveAspectRatio=True)
                    c.showPage()
        if stickers:
            path.write_text(''.join(svg)+'</svg>','utf8')
        else:
            c.save()
        path.rename(parent/name)
    return dict(success=True,file=str(parent/name),inference_submitted=False)


def sticker(image,data,x,y,height):
    # A single closed contour around the opaque silhouette with a white cutting margin.
    from PIL import Image,ImageFilter
    w,h=image.size
    scale=min(60/w,(height-10)/h)
    left=x+35-w*scale/2
    top=y+height/2-h*scale/2
    m=image.getchannel('A').resize((max(1,round(w*scale*4)),max(1,round(h*scale*4))),Image.Resampling.BOX)
    frame=Image.new('L',(m.width+18,m.height+18))
    frame.paste(m,(9,9))
    m=frame.filter(ImageFilter.MaxFilter(15))
    edge=[]
    for j in range(m.height):
        bounds=m.crop((0,j,m.width,j+1)).getbbox()
        if bounds:
            edge.append((left+(bounds[0]-9)/4,left+(bounds[2]-9)/4,top+(j-9)/4))
    if not edge:
        raise ValueError('empty_silhouette')
    points=[(a,b) for a,_,b in edge]+[(a,b) for _,a,b in reversed(edge)]
    contour='M'+' L'.join(f'{a:.3f} {b:.3f}' for a,b in points)+'Z'
    return (f'<path d="{contour}" fill="white" stroke="#eeeeee" stroke-width="0.05"/>'
            f'<image x="{left:.3f}" y="{top:.3f}" width="{w*scale:.3f}" height="{h*scale:.3f}" href="data:image/png;base64,{data}"/>')
