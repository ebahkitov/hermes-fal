"""Validate fetched OpenAPI metadata; never execute provider schemas or arbitrary fields."""
import copy
import json
import urllib.request
import urllib.parse

VIDEO = 'fal-ai/wan/v2.2-5b/text-to-video'
_FIELDS = {'num_frames','frames_per_second','enable_output_safety_checker','quality','reasoning_effort','thinking_level','resolution','aspect_ratio','output_format','num_images',
           'image_urls','mask_url','image_size','enable_safety_checker','safety_tolerance','limit_generations',
           'enhance_prompt_mode','prompt','sync_mode','num_inference_steps'}
_STRING_KEYS = {'type'}
_NUMERIC_KEYS = {'minimum','maximum','maxItems','minItems','maxLength','minLength'}


def validate_contract(endpoint, schema):
    """Return compact metadata for a reviewed endpoint, or reject malformed metadata.

    Callers may display these options after refresh. Expanding supported payloads,
    dimensions or safety policy still requires a reviewed adapter/catalog change.
    No schema-provided code, URLs, defaults or arbitrary keyword is executed.
    """
    from .catalog import MODEL_CATALOG, MODEL_CONTRACTS
    allowed = {e for row in MODEL_CATALOG for e in (row['id'],row.get('edit_endpoint')) if e}
    if (endpoint != VIDEO and endpoint not in allowed) or not isinstance(schema,dict):
        raise ValueError('unsupported_contract_endpoint')
    expected_title = 'Queue OpenAPI for '+endpoint
    if schema.get('info',{}).get('title') != expected_title:
        raise ValueError('contract_endpoint_mismatch')
    components = schema.get('components',{}).get('schemas',{})
    inputs = [v for k,v in components.items() if isinstance(k,str) and k.endswith('Input') and isinstance(v,dict)]
    if len(inputs)!=1 or not isinstance(inputs[0].get('properties'),dict):
        raise ValueError('invalid_contract_input')
    properties = {}
    for key,raw in inputs[0]['properties'].items():
        if key not in _FIELDS:
            continue
        if not isinstance(raw,dict):
            raise ValueError('invalid_contract_property')
        prop = {}
        if 'type' in raw:
            if raw['type'] not in ('string','integer','number','boolean','array','object'):
                raise ValueError('invalid_contract_type')
            prop['type'] = raw['type']
        choices = raw.get('enum')
        if choices is None and 'const' in raw:
            choices = [raw['const']]
        if choices is None:
            for branch in raw.get('anyOf',[]):
                if isinstance(branch,dict) and ('enum' in branch or 'const' in branch):
                    choices = branch['enum'] if 'enum' in branch else [branch['const']]
                    break
        if choices is not None:
            if not isinstance(choices,list) or not choices or len(choices)>100 or any(not isinstance(v,str) or len(v)>100 for v in choices):
                raise ValueError('invalid_contract_enum')
            prop['enum'] = list(dict.fromkeys(choices))
        for bound in _NUMERIC_KEYS:
            if bound in raw:
                value=raw[bound]
                if type(value) is not int or not 0<=value<=1000000:
                    raise ValueError('invalid_contract_bound')
                prop[bound]=value
        # Defaults are informational only, never automatic settings changes.
        default=raw.get('default')
        if type(default) in (str,int,float,bool) and (not isinstance(default,str) or len(default)<=100):
            prop['default']=default
        geometry=raw.get('x-fal')
        if isinstance(geometry,dict):
            prop['x-fal']={k:v for k,v in geometry.items() if k in ('min_area','max_area','min_aspect_ratio','max_aspect_ratio') and type(v) in (int,float) and 0<v<=1000000000}
        properties[key]=prop
    required=inputs[0].get('required',[])
    if not isinstance(required,list) or any(not isinstance(v,str) for v in required):
        raise ValueError('invalid_contract_required')
    if endpoint == VIDEO:
        for field in ('enable_safety_checker', 'enable_output_safety_checker'):
            if properties.get(field, {}).get('type') != 'boolean':
                raise ValueError('contract_safety_changed')
        if set(required) - {'prompt'}:
            raise ValueError('contract_requires_unsupported_input')
        return dict(required=required, properties=properties)
    baseline=MODEL_CONTRACTS.get(endpoint,{})
    # An unexpected new required argument cannot be supplied by this adapter.
    if set(required)-set(baseline.get('required',[])):
        raise ValueError('contract_requires_unsupported_input')
    if 'enable_safety_checker' in baseline.get('properties',{}) and properties.get('enable_safety_checker',{}).get('type')!='boolean':
        raise ValueError('contract_safety_changed')
    if 'safety_tolerance' in baseline.get('properties',{}) and '1' not in properties.get('safety_tolerance',{}).get('enum',[]):
        raise ValueError('contract_safety_changed')
    return dict(required=list(required),properties=properties)


def supported_contract_options(endpoint, validated):
    """Displayable intersection with reviewed options; unknown enum values stay hidden.

    Returned metadata is informational. It cannot grant permissions, add endpoints,
    relax request validation, overwrite preferences or change a safety policy.
    """
    from .catalog import MODEL_CONTRACTS
    baseline=MODEL_CONTRACTS.get(endpoint)
    if baseline is None or not isinstance(validated,dict):
        raise ValueError('unsupported_contract_endpoint')
    result=copy.deepcopy(validated)
    result['properties']={key:value for key,value in result.get('properties',{}).items() if key in baseline['properties']}
    for key,prop in result['properties'].items():
        known=baseline['properties'][key]
        if 'enum' in prop:
            prop['enum']=[value for value in prop['enum'] if value in known.get('enum',[])]
    return result


def load_live_contract(endpoint):
    from .pricing import NoRedirect
    # Endpoint allowlisting happens before network; no credential is sent here.
    from .catalog import MODEL_CATALOG
    allowed={value for row in MODEL_CATALOG for value in (row['id'],row.get('edit_endpoint')) if value}
    from .specialists import SPECIAL, contract as special_contract
    if endpoint != VIDEO and endpoint not in allowed and endpoint not in SPECIAL.values():
        raise ValueError('unsupported_contract_endpoint')
    url='https://fal.ai/api/openapi/queue/openapi.json?'+urllib.parse.urlencode({'endpoint_id':endpoint})
    with urllib.request.build_opener(NoRedirect()).open(url,timeout=30) as reply:
        data=reply.read(2*1024*1024+1)
    if len(data)>2*1024*1024:
        raise ValueError('contract_too_large')
    schema=json.loads(data)
    if endpoint in SPECIAL.values():
        return special_contract(endpoint,schema)
    contract=validate_contract(endpoint,schema)
    from .native_photo import FIELDS, normalize_property
    inputs=next(v['properties'] for k,v in schema['components']['schemas'].items() if k.endswith('Input'))
    for k in FIELDS.get(endpoint,{}):
        if k in inputs:
            contract['properties'][k]=normalize_property(inputs[k])
    if endpoint in ('fal-ai/nano-banana-2/edit','fal-ai/nano-banana-pro/edit') and 'history' in inputs:
        contract['properties']['history']=normalize_property(inputs['history'])
    if 'markup_image_url' in inputs and endpoint in ('openai/gpt-image-2.6/sunburst/edit','openai/gpt-image-2.6/flare/edit'):
        contract['properties']['markup_image_url']=normalize_property(inputs['markup_image_url'])
    return contract


def validate_request_values(payload, contract):
    properties=contract['properties']
    if set(contract['required'])-set(payload):
        raise ValueError('missing_required_provider_input')
    for key,value in payload.items():
        prop=properties.get(key)
        if prop is None:
            raise ValueError('provider_no_longer_accepts_input')
        kind=prop.get('type')
        if kind=='size_or_preset' and not isinstance(value,str):
            if (not isinstance(value,dict) or set(value)!={'width','height'} or any(
                    type(v) is not int or v<max(1,prop['dimensions'][k].get('minimum',1))
                    or v>prop['dimensions'][k].get('maximum',2048) for k,v in value.items())):
                raise ValueError('invalid_provider_input_type')
        if kind=='boolean' and type(value) is not bool:
            raise ValueError('invalid_provider_input_type')
        if kind=='integer' and type(value) is not int:
            raise ValueError('invalid_provider_input_type')
        if kind=='string' and not isinstance(value,str):
            raise ValueError('invalid_provider_input_type')
        if 'enum' in prop and isinstance(value,str) and value not in prop['enum']:
            raise ValueError('provider_option_no_longer_available')
        if type(value) in (int,float) and (value<prop.get('minimum',value) or value>prop.get('maximum',value)):
            raise ValueError('provider_input_out_of_range')
        if isinstance(value,(list,str)):
            minimum=prop.get('minItems' if isinstance(value,list) else 'minLength',0)
            maximum=prop.get('maxItems' if isinstance(value,list) else 'maxLength',len(value))
            if not minimum<=len(value)<=maximum:
                raise ValueError('provider_input_length_out_of_range')
