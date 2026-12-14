"""Verified model/input subset exposed by the FAL plugin; no cached prices."""
import copy
import math
import json
from pathlib import Path

RESOLUTIONS = (512, 768, 1024, 1152, 1536, 2048)
RESOLUTION_MODES = ('auto', 'max')
MAX_IMAGES = 4
ASPECT_RATIOS = [dict(value=v,label=l) for v,l in [
    ('square','1:1'),('landscape','3:2'),('portrait','2:3'),('4:3','4:3'),
    ('3:4','3:4'),('16:9','16:9'),('9:16','9:16'),('21:9','21:9'),('9:21','9:21')]]
_RATIO_PARTS = {r['value']:tuple(map(int,r['label'].split(':'))) for r in ASPECT_RATIOS}
MODEL_CATALOG = []
for model,display,steps,formats in [
    ('fal-ai/flux-2/klein/9b','FLUX.2 klein 9B',(4,6,8),True),
    ('fal-ai/flux-2/klein/9b/base','FLUX.2 klein 9B Base',(12,28,40),True),
    ('fal-ai/flux-2','FLUX.2',(12,28,40),True),
    ('fal-ai/flux/schnell','FLUX.1 Schnell',(2,4,8),False),
    ('fal-ai/flux/dev','FLUX.1 Dev',(12,28,40),False),
    ('fal-ai/flux/krea','FLUX.1 Krea',(12,28,40),False),
    ('fal-ai/z-image/turbo','Z-Image Turbo',(4,6,8),True),
    ('fal-ai/qwen-image','Qwen Image',(12,30,50),False)]:
    MODEL_CATALOG.append(dict(id=model,display=display,quality_steps=dict(zip(('fast','balanced','high'),steps)),
        output_formats=['png','jpeg','webp'] if formats else ['png','jpeg'], max_images=4,
        supported_long_side_max=2048, resolutions=list(RESOLUTIONS), resolution_kind='long_side',
        family='diffusion',editing=False,primary=False))
MODEL_CATALOG[0].update(editing=True,edit_endpoint='fal-ai/flux-2/klein/9b/edit',max_reference_images=4,supports_mask=False,primary=True)
_NEW_MODELS = [
    dict(id='google/nano-banana-3',display='Nano Banana 3',family='nano3',edit_endpoint='google/nano-banana-3/edit',
         resolutions=[1024,2048,4096,8192],resolution_kind='pixel_area_tier',max_reference_images=4,supports_mask=True),
    dict(id='openai/gpt-image-2.6/sunburst/text-to-image',display='GPT Image 2.6 Sunburst',family='gpt',
         edit_endpoint='openai/gpt-image-2.6/sunburst/edit',resolutions=[1024,1152,1536,2048],resolution_kind='long_side',
         max_reference_images=16,supports_mask=True,min_area=655360,max_area=8294400,max_aspect_ratio=3),
    dict(id='openai/gpt-image-2.6/flare/text-to-image',display='GPT Image 2.6 Flare',family='gpt',
         edit_endpoint='openai/gpt-image-2.6/flare/edit',resolutions=[1024,1152,1536,2048],resolution_kind='long_side',
         max_reference_images=16,supports_mask=True,min_area=655360,max_area=8294400,max_aspect_ratio=3),
    dict(id='bytedance/seedream/v5/pro/text-to-image',display='Seedream 5 Pro',family='seedream',
         edit_endpoint='bytedance/seedream/v5/pro/edit',resolutions=[1024,1152,1536,2048],resolution_kind='long_side',
         max_reference_images=10,supports_mask=False,min_area=921600,max_area=4624220,max_aspect_ratio=16),
    dict(id='fal-ai/nano-banana-pro',display='Nano Banana Pro',family='nanopro',edit_endpoint='fal-ai/nano-banana-pro/edit',
         resolutions=[1024,2048,4096],resolution_kind='pixel_area_tier',max_reference_images=4,supports_mask=False,primary=False),
    dict(id='fal-ai/nano-banana-2',display='Nano Banana 2',family='nano2',edit_endpoint='fal-ai/nano-banana-2/edit',
         resolutions=[512,1024,2048,4096],resolution_kind='pixel_area_tier',max_reference_images=4,supports_mask=False,primary=False),
]
_NATIVE_NANO_RATIOS = ['21:9','16:9','3:2','4:3','5:4','1:1','4:5','3:4','2:3','9:16','4:1','1:4','8:1','1:8']
for row in _NEW_MODELS:
    row.setdefault('primary',True)
    row.update(editing=True,max_images=4,quality_steps={},supported_long_side_max=max(row['resolutions']),
               output_formats=['png','jpeg'] if row['family']=='seedream' else ['png','jpeg','webp'])
    if row['family'].startswith('nano'):
        row['native_aspect_ratios'] = list(_NATIVE_NANO_RATIOS)
for _version,_variant in [('2.0','default'),('2.5','sunburst'),('2.5','flare')]:
    _endpoint = 'openai/gpt-image-2' if _version=='2.0' else 'openai/gpt-image-2.5/'+_variant+'/text-to-image'
    _edit = 'openai/gpt-image-2/edit' if _version=='2.0' else 'openai/gpt-image-2.5/'+_variant+'/edit'
    _NEW_MODELS.append(dict(id=_endpoint,display='GPT Image '+_version+(' '+_variant.title() if _variant!='default' else ''),
        family='gpt',edit_endpoint=_edit,resolutions=[1024,1152,1536,2048],resolution_kind='long_side',
        max_reference_images=16,supports_mask=True,min_area=655360,max_area=8294400,max_aspect_ratio=3,primary=False,
        editing=True,max_images=4,quality_steps={},supported_long_side_max=2048,output_formats=['png','jpeg','webp']))
MODEL_CATALOG.extend(_NEW_MODELS)
# Compact allowlisted properties are generated from saved verified OpenAPI, not an unrestricted UI schema.
MODEL_CONTRACTS = json.loads((Path(__file__).parent/'data'/'model-contracts.json').read_text(encoding='utf-8'))['models']

for row in MODEL_CATALOG:
    row['quality_options'] = [dict(value=v,label=l) for v,l in [('fast','Быстро'),('balanced','Сбалансированно'),('high','Высокое')]]
    row['provider_options'] = copy.deepcopy(MODEL_CONTRACTS.get(row['id'],{}).get('properties',{}))
    if row['family']=='gpt':
        row['version'] = '2.0' if row['id']=='openai/gpt-image-2' else '2.5' if '/gpt-image-2.5/' in row['id'] else '2.6'
        row['variant'] = 'flare' if '/flare/' in row['id'] else 'sunburst' if '/sunburst/' in row['id'] else 'default'
        row['family_label'] = 'GPT Image'
        row['quality_aliases'] = {'fast':'low','balanced':'medium'}
        row['quality_options'] = [dict(value=v,label=v) for v in row['provider_options']['quality']['enum']]
    elif row['family'].startswith('nano'):
        row['version'] = '3' if row['family']=='nano3' else 'Pro' if row['family']=='nanopro' else '2'
        if row['family']=='nanopro':
            row['quality_options'] = [dict(value='high',label='Стандартное')]
            row['quality_aliases'] = {'fast':'high'}
        row['variant'] = 'default'
        row['family_label'] = 'Nano Banana'
    else:
        row['version'] = '5 Pro' if row['family']=='seedream' else ''
        row['variant'] = 'default'
        row['family_label'] = 'Seedream' if row['family']=='seedream' else row['display']
    if row['family']=='nano3':
        row['size_note'] = 'Тиры по площади, а не по длинной стороне. Например, 8K при 16:9 — 10880 × 6120; точный размер проверяется по результату.'
MODEL_BY_ID = {row['id']:row for row in MODEL_CATALOG}
# Curated workflow presets, not claims about provider quality or permanent prices.
PHOTO_SETS = {
    'economy': ('fal-ai/flux/schnell', 'fal-ai/z-image/turbo', 'fal-ai/flux-2/klein/9b'),
    'standard': ('fal-ai/flux-2', 'fal-ai/flux/dev', 'fal-ai/flux/krea', 'fal-ai/qwen-image',
                 'openai/gpt-image-2.6/flare/text-to-image', 'fal-ai/flux-2/klein/9b/base'),
    'pro': ('google/nano-banana-3', 'openai/gpt-image-2.6/sunburst/text-to-image',
            'bytedance/seedream/v5/pro/text-to-image', 'fal-ai/nano-banana-pro')
}
PHOTO_CAPS = {'economy': .03, 'standard': .10, 'pro': .50}
for tier, ids in PHOTO_SETS.items():
    for model_id in ids:
        MODEL_BY_ID[model_id].update(photo_set=tier, suggested_cap=PHOTO_CAPS[tier])

DEFAULT_SETTINGS = dict(model='google/nano-banana-3',quality='fast',resolution='auto',aspect_ratio='square',
                        num_images=1,output_format='png',max_estimate_usd=0.20)


def _model_ratios(row):
    if row['resolution_kind']!='pixel_area_tier':
        return ASPECT_RATIOS
    aliases = {'1:1':'square','3:2':'landscape','2:3':'portrait'}
    return [dict(value=aliases.get(value,value),label=value) for value in row['native_aspect_ratios']]


def normalize_settings(partial=None):
    if partial is None:
        partial = {}
    if not isinstance(partial,dict) or set(partial)-set(DEFAULT_SETTINGS):
        raise ValueError('invalid_settings')
    settings = {**DEFAULT_SETTINGS,**partial}
    if not isinstance(settings['model'],str) or settings['model'] not in MODEL_BY_ID:
        raise ValueError('unsupported_model')
    row = MODEL_BY_ID[settings['model']]
    if row['family']=='nanopro' and settings['quality']=='fast':
        settings['quality']='high'
    qualities = (set() if row['family']=='nanopro' else {'fast','balanced','high'}) | {o['value'] for o in row['quality_options']}
    if not isinstance(settings['quality'],str) or settings['quality'] not in qualities:
        raise ValueError('unsupported_quality')
    resolution = settings['resolution']
    if isinstance(resolution,str) and resolution in tuple(map(str,row['resolutions'])):
        settings['resolution'] = resolution = int(resolution)
    if not ((type(resolution) is int and resolution in row['resolutions']) or (isinstance(resolution,str) and resolution in RESOLUTION_MODES)):
        raise ValueError('unsupported_resolution')
    if not isinstance(settings['aspect_ratio'],str) or settings['aspect_ratio'] not in {r['value'] for r in _model_ratios(row)}:
        raise ValueError('unsupported_aspect_ratio')
    _validate_dimensions(settings,_mode_resolution(settings) if isinstance(resolution,str) else resolution)
    if type(settings['num_images']) is not int or not 1<=settings['num_images']<=row['max_images']:
        raise ValueError('invalid_image_count')
    if settings['output_format'] not in row['output_formats']:
        raise ValueError('unsupported_output_format')
    limit = settings['max_estimate_usd']
    if type(limit) not in (int,float) or not math.isfinite(limit) or not .001<=limit<=10:
        raise ValueError('invalid_cost_limit')
    return settings


def _pixel_dimensions(ratio,long_side):
    horizontal,vertical = _RATIO_PARTS[ratio]
    short = max(16,round(long_side*min(horizontal,vertical)/max(horizontal,vertical)/16)*16)
    return (long_side,short) if horizontal>=vertical else (short,long_side)


def _validate_dimensions(settings,resolution):
    row = MODEL_BY_ID[settings['model']]
    if row['resolution_kind']=='pixel_area_tier':
        if type(resolution) is not int or resolution not in row['resolutions']:
            raise ValueError('unsupported_requested_resolution')
        return
    if type(resolution) is not int or resolution<512 or resolution>row['supported_long_side_max'] or resolution%16:
        raise ValueError('unsupported_requested_resolution')
    width,height = _pixel_dimensions(settings['aspect_ratio'],resolution)
    if settings['model']=='fal-ai/flux-2' and min(width,height)<512:
        raise ValueError('flux2_requires_both_sides_at_least_512')
    if width*height<row.get('min_area',0) or width*height>row.get('max_area',math.inf):
        raise ValueError('unsupported_pixel_area')
    if max(width,height)/min(width,height)>row.get('max_aspect_ratio',math.inf):
        raise ValueError('unsupported_model_aspect_ratio')


def _mode_resolution(settings):
    row = MODEL_BY_ID[settings['model']]
    candidates = [row['supported_long_side_max']] if settings['resolution']=='max' else row['resolutions']
    for resolution in candidates:
        try:
            _validate_dimensions(settings,resolution)
        except ValueError:
            continue
        return resolution
    raise ValueError('unsupported_model_dimensions')


def resolve_settings(settings=None,requested_resolution=None):
    """Resolve saved auto/max without silently clamping an explicit request."""
    settings = normalize_settings(settings)
    mode = settings['resolution']
    resolved = _mode_resolution(settings) if isinstance(mode,str) else mode
    if requested_resolution is not None:
        _validate_dimensions(settings,requested_resolution)
        if mode!='auto' and requested_resolution!=resolved:
            raise ValueError('requested_resolution_conflicts_with_saved_settings')
        resolved = requested_resolution
    return {**settings,'resolution':resolved},mode


def dimensions(settings):
    """Concrete geometry, or (None,None) for native area tiers with variable geometry."""
    concrete = {**DEFAULT_SETTINGS,**(settings or {})}
    if not isinstance(concrete['model'],str) or concrete['model'] not in MODEL_BY_ID:
        raise ValueError('unsupported_model_or_aspect')
    row = MODEL_BY_ID[concrete['model']]
    if row['resolution_kind']=='pixel_area_tier':
        resolve_settings(settings)
        return None,None
    if not isinstance(concrete['aspect_ratio'],str) or concrete['aspect_ratio'] not in _RATIO_PARTS:
        raise ValueError('unsupported_model_or_aspect')
    if type(concrete['resolution']) is not int:
        concrete,_ = resolve_settings(settings)
    _validate_dimensions(concrete,concrete['resolution'])
    return _pixel_dimensions(concrete['aspect_ratio'],concrete['resolution'])


def model_catalog():
    """Fresh JSON-safe capabilities using exactly the paid-submission validator."""
    result = []
    for row in MODEL_CATALOG:
        sizes_by_ratio = {}
        for ratio in _model_ratios(row):
            sizes = {}
            for resolution in (*row['resolutions'],*RESOLUTION_MODES):
                try:
                    settings = normalize_settings(dict(model=row['id'],aspect_ratio=ratio['value'],resolution=resolution))
                    width,height = dimensions(settings)
                except ValueError:
                    continue
                size = dict(width=width,height=height)
                if row['resolution_kind']=='pixel_area_tier':
                    effective,_ = resolve_settings(settings)
                    tier = effective['resolution']
                    size.update(label=('0.5K' if tier==512 else str(tier//1024)+'K')+' (по площади)',resolution_kind='pixel_area_tier')
                sizes[str(resolution)] = size
            if sizes:
                sizes_by_ratio[ratio['value']] = sizes
        result.append({**copy.deepcopy(row),'aspect_ratios':[dict(r) for r in _model_ratios(row) if r['value'] in sizes_by_ratio],
                       'image_sizes':sizes_by_ratio})
    return result
