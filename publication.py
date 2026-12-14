"""Automatic page composition for artwork with captions or narrative copy."""
from functools import lru_cache
import os
from pathlib import Path
import math
import unicodedata


@lru_cache(maxsize=1)
def typography():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    roots=[Path(os.getenv('WINDIR','C:/Windows'))/'Fonts',Path('/usr/share/fonts/truetype/dejavu'),
           Path('/System/Library/Fonts/Supplemental'),Path('/usr/share/fonts/truetype/liberation2')]
    for name,options in [('FalTitle',['georgiab.ttf','Georgia Bold.ttf','DejaVuSerif-Bold.ttf','LiberationSerif-Bold.ttf']),
                         ('FalBody',['georgia.ttf','Georgia.ttf','DejaVuSerif.ttf','LiberationSerif-Regular.ttf']),
                         ('FalLabel',['segoeuib.ttf','Arial Bold.ttf','DejaVuSans-Bold.ttf','LiberationSans-Bold.ttf'])]:
        path=next((folder/f for folder in roots for f in options if (folder/f).is_file()),None)
        if path is None:
            raise ValueError('missing_unicode_font')
        pdfmetrics.registerFont(TTFont(name,str(path)))
    return pdfmetrics


def copy_for(pages, count):
    if pages is None:
        return None
    if not isinstance(pages,list) or len(pages)!=count:
        raise ValueError('one_text_per_image_required')
    result=[]
    for page in pages:
        if not isinstance(page,dict) or set(page)-{'title','text'}:
            raise ValueError('invalid_page')
        title,body=page.get('title',''),page.get('text','')
        if not isinstance(title,str) or not isinstance(body,str) or len(title)>110 or len(body)>1400:
            raise ValueError('invalid_page_copy')
        if not title.strip() and not body.strip():
            raise ValueError('empty_page')
        result.append((title.strip(),body.strip()))
    return result


def wrap(text,font,pt,width):
    metrics=typography()
    lines=[]
    for para in text.splitlines():
        current=''
        for word in para.split():
            trial=(current+' '+word).strip()
            if metrics.stringWidth(trial,font,pt)>width and current:
                lines.append(current)
                current=''
            while metrics.stringWidth(word,font,pt)>width:
                pos=1
                while pos<len(word) and metrics.stringWidth(word[:pos+1],font,pt)<=width:
                    pos+=1
                lines.append(word[:pos])
                word=word[pos:]
            current=(current+' '+word).strip()
        if current:
            lines.append(current)
    return lines


def ink(pdf,rgb):
    pdf.setFillColorRGB(*(v/255 for v in rgb))


def star(pdf,x,y,r):
    path=pdf.beginPath()
    for i in range(8):
        scale=r*(.27 if i%2 else 1)
        a=i*math.pi/4
        (path.lineTo if i else path.moveTo)(x+scale*math.cos(a),y+scale*math.sin(a))
    path.close()
    pdf.drawPath(path,stroke=0,fill=1)


def page_layout(pdf,image,copy,number,total):
    from PIL import Image, ImageStat
    from reportlab.lib.utils import ImageReader
    metrics=typography()
    title,body=copy
    for name,value in [('FalTitle',title),('FalBody',body)]:
        chars=metrics.getFont(name).face.charWidths
        if any(ord(c) not in chars for c in value if not c.isspace()):
            raise ValueError('unsupported_glyph')
    width,height=540,792
    pdf.setPageSize((width,height))
    w,h=image.size
    thumb=image.resize((48,48))
    edge=[thumb.getpixel((x,y)) for x in range(48) for y in range(48) if x in (0,47) or y in (0,47)]
    bg=tuple(sorted(c)[len(edge)//2] for c in zip(*edge))
    dark=sum(v*k for v,k in zip(bg,(.2126,.7152,.0722)))<142
    if dark:
        bg=tuple(min(80,v) for v in bg)
        fg=(255,247,218)
        accent=(255,190,78)
    else:
        bg=tuple(max(207,v) for v in bg)
        fg=(40,36,45)
        accent=(153,67,26)
    ink(pdf,bg)
    pdf.rect(0,0,width,height,fill=1,stroke=0)
    cover=number==1 and bool(title)
    for size in range(41 if cover else 30,16,-1):
        heading=wrap(title,'FalTitle',size,456)
        if len(heading)<=2:
            break
    heading_space=len(heading)*size*1.14
    top=height-50-heading_space
    for pt in range(18,10,-1):
        lines=wrap(body,'FalBody',pt,454)
        leading=pt*1.36
        base=44+len(lines)*leading
        if top-base>=min(505,top*.65):
            break
    if top-base<185:
        raise ValueError('too_much_copy')
    ink(pdf,accent)
    star(pdf,270,760,9)
    for x in [249,291]:
        pdf.circle(x,760,1.6,fill=1,stroke=0)
    pdf.setFont('FalTitle',size)
    ink(pdf,fg)
    for i,t in enumerate(heading):
        pdf.drawCentredString(270,height-44-size*(i*1.14+1),t)
    scale=min(width/w,(top-base)/h)
    iw,ih=w*scale,h*scale
    x,y=(width-iw)/2,base+(top-base-ih)/2
    # Feather only a narrow, uniform outer margin. Detailed edges are left intact.
    spread=sum(sum(abs(a-b) for a,b in zip(p,bg)) for p in edge)/len(edge)
    if spread<49 and min(w,h)>50:
        pad=max(1,int(min(w,h)*.034))
        alpha=Image.new('L',(w,h),255)
        gradient=Image.new('L',(1,pad))
        gradient.putdata([round(255*i/pad) for i in range(pad)])
        for k,box in enumerate([(0,0,w,pad),(0,0,pad,h),(0,h-pad,w,h),(w-pad,0,w,h)]):
            band=gradient.rotate(90*k,expand=True).resize((box[2]-box[0],box[3]-box[1]))
            alpha.paste(band,box)
        image=Image.composite(image,Image.new('RGB',(w,h),bg),alpha)
    pdf.drawImage(ImageReader(image),x,y,iw,ih)
    ink(pdf,fg)
    pdf.setFont('FalBody',pt)
    start=base-pt
    for i,line in enumerate(lines):
        if len(lines)<=4:
            pdf.drawCentredString(270,start-i*leading,line)
        else:
            pdf.drawString(43,start-i*leading,line)
    ink(pdf,accent)
    pdf.setFont('FalLabel',10)
    pdf.drawCentredString(270,20,str(number))
    star(pdf,250,24,3.8)
    star(pdf,290,24,3.8)
