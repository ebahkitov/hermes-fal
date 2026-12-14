"""Only reviewed Fal controls, scoped to operation and chat. No generic passthrough."""
import json
import math
from pathlib import Path

FIELDS = json.loads((Path(__file__).parent/'data'/'photo-controls.json').read_text('utf8'))
NAMES = {k for fields in FIELDS.values() for k in fields}


def normalize_property(raw):
    choices=raw.get('anyOf',[raw])
    parts=[p for p in choices if isinstance(p,dict) and p.get('type')!='null']
    if len(parts)!=1:
        raise ValueError('native_schema_changed')
    return {k:v for k,v in parts[0].items() if k in ('type','minimum','maximum','maxLength','enum')}


def validate(endpoint, values):
    fields=FIELDS.get(endpoint,{})
    if not isinstance(values,dict) or not values.keys()<=fields.keys():
        raise ValueError('unsupported_model_control')
    for k,v in values.items():
        field=fields[k]
        kind=field['type']
        if kind=='boolean':
            if type(v) is not bool:
                raise ValueError('invalid_control')
        elif kind in ('integer','number'):
            if (type(v) not in (int,float) or (kind=='integer' and type(v) is not int)
                    or not -2147483648<=v<=2147483647 or not math.isfinite(v)
                    or v<field.get('minimum',0) or v>field.get('maximum',2147483647)):
                raise ValueError('invalid_control_range')
        elif kind=='string':
            if not isinstance(v,str) or not v.strip() or len(v)>min(4000,field.get('maxLength',4000)):
                raise ValueError('invalid_control_text')
        else:
            raise ValueError('unsupported_control_type')
        if 'enum' in field and v not in field['enum']:
            raise ValueError('invalid_control_choice')
    return dict(values)


def apply(prepared, values):
    if not values:
        return
    model=prepared['model']
    controls=validate(model,values)
    payload=prepared['payload']
    fmt=controls.get('output_format',payload['output_format'])
    if controls.get('background')=='transparent':
        if fmt!='png':
            raise ValueError('transparency_requires_png')
        if model.startswith('bytedance/') and len(payload.get('image_urls',[]))!=1:
            raise ValueError('transparent_edit_requires_one_alpha_reference')
    if 'output_compression' in controls and fmt not in ('webp','jpeg'):
        raise ValueError('compression_requires_webp_or_jpeg')
    if ('frame_count' in controls or 'frame_duration_ms' in controls) and fmt!='gif':
        raise ValueError('frames_require_gif')
    if 'svg_model' in controls and fmt!='svg':
        raise ValueError('svg_model_requires_svg')
    if controls.get('use_turbo'):
        if 'num_inference_steps' in controls or 'guidance_scale' in controls:
            raise ValueError('turbo_controls_conflict')
        payload.pop('num_inference_steps',None)
        prepared['steps']=None
    if 'num_inference_steps' in controls:
        prepared['steps']=controls['num_inference_steps']
    if 'markup_image_url' in controls:
        raise ValueError('markup_requires_attachment')
    payload.update(controls)
    prepared['settings']=dict(prepared['settings'],output_format=fmt)
    prepared['native']=controls


def preferences(journal, session, endpoint, values=None):
    if endpoint not in FIELDS:
        raise ValueError('unknown_endpoint')
    with journal.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS native_photo (session TEXT, endpoint TEXT, options TEXT, PRIMARY KEY(session,endpoint))')
        if values is not None:
            checked=validate(endpoint,values)
            if set(checked).intersection({'system_prompt','negative_prompt'}):
                raise ValueError('text_controls_are_per_request')
            db.execute('INSERT OR REPLACE INTO native_photo VALUES(?,?,?)',(session,endpoint,json.dumps(checked)))
            db.execute('UPDATE grants SET profile=NULL,revision=revision+1 WHERE session=?',(session,))
            return checked
        row=db.execute('SELECT options FROM native_photo WHERE session=? AND endpoint=?',(session,endpoint)).fetchone()
        return validate(endpoint,json.loads(row[0])) if row else {}


def check_markup(base,markup):
    import base64
    import io
    from PIL import Image
    def open_image(src):
        return Image.open(io.BytesIO(base64.b64decode(src.split(',',1)[1],validate=True)))
    with open_image(base) as original, open_image(markup) as notes:
        if notes.format!='PNG' or notes.size!=original.size or 'A' not in notes.getbands():
            raise ValueError('invalid_markup')
        if notes.getchannel('A').getextrema()[0]==255:
            raise ValueError('markup_requires_transparency')
