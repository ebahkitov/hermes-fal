"""Reviewed specialist endpoints. Require an explicit selection and one-time consent."""
from .native_photo import FIELDS, validate, normalize_property

SPECIAL = {
    'layers':'fal-ai/qwen-image-layered',
    'upscale':'fal-ai/topaz/upscale/image',
    'flux_pro':'fal-ai/flux-2-pro',
    'flux_pro_edit':'fal-ai/flux-2-pro/edit',
    'flux_max':'fal-ai/flux-2-max',
    'flux_max_edit':'fal-ai/flux-2-max/edit',
    'ideogram':'fal-ai/ideogram/v3',
    'recraft':'fal-ai/recraft/v3/text-to-image',
}


def contract(endpoint,schema):
    if endpoint not in SPECIAL.values() or schema.get('info',{}).get('title')!='Queue OpenAPI for '+endpoint:
        raise ValueError('special_endpoint_mismatch')
    rows=[v for k,v in schema['components']['schemas'].items() if k.endswith('Input')]
    if len(rows)!=1 or rows[0]['properties']['enable_safety_checker'].get('type')!='boolean':
        raise ValueError('contract_safety_changed')
    fields=rows[0]['properties']
    safe={}
    for key in set(FIELDS[endpoint])|{'sync_mode','enable_safety_checker','prompt','image_url','image_urls','safety_tolerance'}:
        if key not in fields:
            continue
        if key=='image_size':
            safe[key]=next(p for p in fields[key]['anyOf'] if p.get('type')=='string' and p.get('enum'))
        else:
            safe[key]=normalize_property(fields[key])
    return dict(required=rows[0].get('required',[]),properties=safe)


def prepare(name,prompt,images,options,limit):
    endpoint=SPECIAL[name]
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>4000:
        raise ValueError('invalid_prompt')
    if type(limit) not in (int,float) or not .001<=limit<=10:
        raise ValueError('invalid_cost_limit')
    fields=FIELDS[endpoint]
    values=validate(endpoint, options)
    payload=dict(prompt=prompt.strip(),enable_safety_checker=True,**values)
    if name.startswith('flux_'):
        payload['safety_tolerance']='1'
    if 'output_format' in fields:
        payload.setdefault('output_format','png')
    if name in ('layers','upscale'):
        if len(images)!=1:
            raise ValueError('one_photo_required')
        payload['image_url']=images[0]
        if name=='layers':
            payload.setdefault('num_layers',4)
        else:
            payload.setdefault('upscale_factor',2)
    elif name.endswith('_edit') or (name=='ideogram' and images):
        if not 1<=len(images)<=4:
            raise ValueError('one_to_four_references_required')
        payload['image_urls']=images
    elif images:
        raise ValueError('unexpected_reference')
    if 'image_size' in fields:
        payload.setdefault('image_size','auto' if name.endswith('_edit') else 'square_hd')
    summary={k:v for k,v in payload.items() if k in fields}
    settings=dict(quality='native',aspect_ratio=payload.get('image_size','source'),
                  resolution='native',num_images=payload.get('num_images',1),
                  output_format=payload.get('output_format','provider'),max_estimate_usd=limit)
    return dict(model=endpoint,settings=settings,width=None,height=None,steps=payload.get('num_inference_steps'),
                payload=payload,requires_nsfw_flags=name=='layers',safety_policy='enable_safety_checker_true',
                native={'operation':name,**summary})
