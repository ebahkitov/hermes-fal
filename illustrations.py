"""One local, lossless PDF from ordered, completed Fal results of the current chat."""
import io
import os
from pathlib import Path
import tempfile
import urllib.request
import uuid

from .media import media_url, NoRedirect


def fetch(url):
    if not media_url(url):
        raise ValueError('invalid_media')
    with urllib.request.build_opener(NoRedirect).open(url, timeout=25) as response:
        data = response.read(32 * 1024**2 + 1)
    if len(data) > 32 * 1024**2:
        raise ValueError('image_too_large')
    return data


def write_pdf(urls, folder, reader=fetch, pages=None):
    from PIL import Image, ImageOps
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    if not 1 <= len(urls) <= 48:
        raise ValueError('invalid_page_count')
    from .publication import copy_for, page_layout
    copy=copy_for(pages,len(urls))
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    name = 'Fal-' + uuid.uuid4().hex + '.pdf'
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / name
        pdf = Canvas(str(path), pageCompression=1)
        pdf.setTitle((copy[0][0] if copy else '') or 'FAL Studio')
        pixels = 0
        for number,url in enumerate(urls,1):
            if not media_url(url):
                raise ValueError('invalid_media')
            with Image.open(io.BytesIO(reader(url)), formats=['JPEG','PNG','WEBP']) as source:
                w,h = source.size
                pixels += w*h
                if max(w,h)>16384 or w*h>72000000 or pixels>144000000 or getattr(source,'is_animated',False):
                    raise ValueError('unsupported_geometry')
                image = ImageOps.exif_transpose(source)
                if image.mode in ('RGBA','LA') or 'transparency' in image.info:
                    rgba = image.convert('RGBA')
                    image = Image.new('RGB',rgba.size,'white')
                    image.paste(rgba,mask=rgba.getchannel('A'))
                else:
                    image = image.convert('RGB')
                if copy:
                    page_layout(pdf,image,copy[number-1],number,len(urls))
                    pdf.showPage()
                    continue
                w,h = image.size
                scale = min(1.0, 842/max(w,h))
                width,height = w*scale,h*scale
                pdf.setPageSize((width,height))
                pdf.drawImage(ImageReader(image),0,0,width,height)
                pdf.showPage()
        pdf.save()
        os.replace(path,folder/name)
    return dict(success=True,pdf=str(folder/name),pages=len(urls))


def review(journal,sid,jobs):
    if not sid or not isinstance(jobs,list) or not 1<=len(jobs)<=48:
        return dict(success=False,error_type='invalid_pdf_selection')
    urls=[]
    scenes=[]
    for job in jobs:
        record=journal.get(job) if isinstance(job,str) and len(job)<=128 else None
        if not record or record.get('session')!=sid or record.get('state')!='COMPLETED':
            return dict(success=False,error_type='unknown_pdf_job')
        if record.get('settings',{}).get('output_format') in ('svg','gif'):
            return dict(success=False,error_type='pdf_static_images_only')
        images=record.get('result',{}).get('images')
        if not images:
            return dict(success=False,error_type='pdf_static_images_only')
        for image in images:
            url=image.get('url') if isinstance(image,dict) else None
            if len(urls)>=48 or not isinstance(url,str) or not media_url(url):
                return dict(success=False,error_type='invalid_review_image')
            urls.append(url)
            scenes.append(dict(page=len(urls),job_id=job,url=url))
    return dict(success=True,scenes=scenes,visually_checked=False,
                instruction='Use vision_analyze to compare character, style, text and scene to the brief. Identify unchecked pages. No automatic paid corrections.')


def export(journal,sid,jobs,folder=None,reader=fetch,pages=None):
    inspection=review(journal,sid,jobs)
    if not inspection['success']:
        return inspection
    urls=[scene['url'] for scene in inspection['scenes']]
    try:
        from .privacy import stored_reader
        reader=stored_reader(journal,reader)
        return write_pdf(urls,folder or Path.home()/'Downloads'/'FAL Studio',reader,pages)
    except Exception:
        return dict(success=False,error_type='pdf_export_failed',retry_generation=False)


def attach(result,journal,sid,pages=None):
    if result.get('success'):
        jobs=[row['job_id'] for row in result.get('results',[result])]
        result['document']=export(journal,sid,jobs,pages=pages)
        result['display_hint']='Keep image results. Return the PDF path if available. If PDF export fails, use fal_safe_photo operation pdf with existing job IDs only. Never regenerate.'
    return result
