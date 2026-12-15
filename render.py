"""One-request controls for Hermes. Never write these to profile defaults."""
import re

SCHEMA = {'type':'object','additionalProperties':False,'properties':{
    'width':{'type':'integer','minimum':16,'maximum':3840},
    'height':{'type':'integer','minimum':16,'maximum':3840},
    'quality':{'type':'string','enum':['fast','balanced','low','medium','high','xhigh','max']},
    'num_images':{'type':'integer','minimum':1,'maximum':4},
    'history':{'type':'array','maxItems':8,'items':{'type':'string','maxLength':1000},
               'description':'Nano Banana 2/Pro edits only. Explicit pairs of user and model text in this series. Omit to reset.'},
    'palette':{'type':'string','enum':['EMBER','FRESH','JUNGLE','MAGIC','MELON','MOSAIC','PASTEL','ULTRAMARINE']},
    'style_codes':{'type':'array','maxItems':5,'items':{'type':'string'}},
    'colors':{'type':'array','maxItems':6,'items':{'type':'string'},'description':'Recraft RGB hex #RRGGBB'},
}}


def check(opts, row, op, native, editing, requested):
    if not isinstance(opts,dict) or not opts.keys()<=SCHEMA['properties'].keys():
        raise ValueError('unsupported_render_options')
    allowed={'quality','num_images'} if not op else set()
    if not op and row['family'] in ('nano2','nanopro') and editing:
        allowed.add('history')
    if op=='ideogram':
        allowed.update(('style_codes','palette'))
    if op=='recraft':
        allowed.add('colors')
    if op in ('recraft','ideogram') or (not op and row['resolution_kind']=='long_side'):
        allowed.update(('width','height'))
    if not opts.keys()<=allowed:
        raise ValueError('unsupported_render_options')
    if 'quality' in opts and opts['quality'] not in SCHEMA['properties']['quality']['enum']:
        raise ValueError('unsupported_quality')
    if 'quality' in opts and row['family']=='nanopro' and opts['quality']!='high':
        raise ValueError('unsupported_quality')
    if 'width' in opts or 'height' in opts:
        w,h=opts.get('width'),opts.get('height')
        edge=2048 if op else (3840 if row['family']=='gpt' else row['supported_long_side_max'])
        if any(type(x) is not int or x<16 or x%16 or x>edge for x in (w,h)):
            raise ValueError('invalid_exact_dimensions')
        if 'image_size' in native or (requested is not None and requested!=max(w,h)):
            raise ValueError('conflicting_exact_dimensions')
        if op:
            if min(w,h)<512 or max(w,h)>3*min(w,h):
                raise ValueError('invalid_special_dimensions')
        else:
            if max(w,h)<512 or (row['id']=='fal-ai/flux-2' and min(w,h)<512):
                raise ValueError('invalid_exact_dimensions')
            if not row.get('min_area',0)<=w*h<=row.get('max_area',edge**2):
                raise ValueError('unsupported_pixel_area')
            if max(w,h)>row.get('max_aspect_ratio',float('inf'))*min(w,h):
                raise ValueError('unsupported_model_aspect_ratio')
    if 'palette' in opts and opts['palette'] not in SCHEMA['properties']['palette']['enum']:
        raise ValueError('invalid_palette')
    if 'style_codes' in opts and ('style' in native or 'style_preset' in native):
        raise ValueError('conflicting_style')
    for key,pattern in [('style_codes','[a-fA-F0-9]{8}'),('colors','#[a-fA-F0-9]{6}')]:
        if key in opts:
            values=opts[key]
            if (not isinstance(values,list) or not 1<=len(values)<=SCHEMA['properties'][key]['maxItems']
                    or any(not isinstance(v,str) or not re.fullmatch(pattern,v) for v in values)):
                raise ValueError('invalid_style_values')
    if 'history' in opts:
        history=opts['history']
        if (not isinstance(history,list) or len(history)%2 or len(history)>8 or
                any(not isinstance(v,str) or not v.strip() or len(v)>1000 for v in history)):
            raise ValueError('invalid_edit_history')


def apply(prepared,opts):
    p=prepared['payload']
    if 'width' in opts:
        w,h=opts['width'],opts['height']
        p['image_size']=dict(width=w,height=h)
        prepared.update(width=w,height=h)
        prepared['settings'].update(resolution=max(w,h),aspect_ratio=f'{w}:{h}')
    if 'palette' in opts:
        p['color_palette']=dict(name=opts['palette'])
    if 'style_codes' in opts:
        p['style_codes']=opts['style_codes']
    if 'colors' in opts:
        p['colors']=[dict(zip('rgb',[int(c[i:i+2],16) for i in (1,3,5)])) for c in opts['colors']]
    if opts.get('history'):
        p['history']=[dict(role=('user','model')[i%2],parts=[dict(type='text',text=t)])
                      for i,t in enumerate(opts['history'])]
    prepared['native']={**prepared.get('native',{}),'render':opts}
