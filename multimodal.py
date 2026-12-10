"""Pure request preparation; attachment resolution and billing live elsewhere."""
from .catalog import MODEL_BY_ID, resolve_settings, dimensions


def _reference(value):
    # The adapter owns byte, MIME, size, session and credential checks. This final
    # boundary never opens a path or fetches a URL, even when called directly.
    if not isinstance(value, str) or not value.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,', 'data:image/webp;base64,', 'data:image/gif;base64,')) or not value.split(',', 1)[1]:
        raise ValueError('resolved_image_data_uri_required')
    return value


def prepare_generation(settings, prompt, images=None, mask=None, requested_resolution=None):
    effective, requested_mode = resolve_settings(settings, requested_resolution)
    row = MODEL_BY_ID[effective['model']]
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError('invalid_prompt')
    family = row['family']
    maximum_prompt = 50000 if family.startswith('nano') else 32000 if family=='gpt' else None
    if maximum_prompt is not None and (len(prompt) > maximum_prompt or (family.startswith('nano') and len(prompt)<3)):
        raise ValueError('invalid_prompt_length')
    if images is None:
        images = []
    if not isinstance(images, (list, tuple)):
        raise ValueError('invalid_reference_images')
    if images and not row.get('editing'):
        raise ValueError('model_does_not_support_editing')
    if len(images) > row.get('max_reference_images', 0):
        raise ValueError('too_many_reference_images')
    references = [_reference(image) for image in images]
    if mask is not None:
        if not references:
            raise ValueError('mask_requires_reference_image')
        if not row.get('supports_mask'):
            raise ValueError('model_does_not_support_mask')
        mask = _reference(mask)
        if not mask.startswith('data:image/png;base64,'):
            raise ValueError('mask_must_be_png')
    model = row['edit_endpoint'] if references else row['id']
    width, height = dimensions(effective)
    payload = dict(prompt=prompt, num_images=effective['num_images'], output_format=effective['output_format'])
    steps = None
    if family.startswith('nano'):
        tier = effective['resolution']
        payload.update(resolution='0.5K' if tier==512 else str(tier//1024)+'K',
                       aspect_ratio={'square':'1:1','landscape':'3:2','portrait':'2:3'}.get(effective['aspect_ratio'],effective['aspect_ratio']),
                       safety_tolerance='1', limit_generations=True,
                       thinking_level=({'fast':'minimal','balanced':'medium','high':'high'} if family=='nano3' else {'high':'high'} if family=='nanopro' else {'fast':'minimal','balanced':'minimal','high':'high'})[effective['quality']])
        safety_policy = 'safety_tolerance_1'
        requires_flags = False
    else:
        payload.update(image_size=dict(width=width,height=height), enable_safety_checker=True)
        safety_policy = 'enable_safety_checker_true'
        requires_flags = family=='diffusion'
        if family=='gpt':
            payload['quality'] = {'fast':'low','balanced':'medium'}.get(effective['quality'],effective['quality'])
            if 'reasoning_effort' in row['provider_options']:
                payload['reasoning_effort'] = {'fast':'low','balanced':'medium','high':'high'}.get(effective['quality'],'high')
        elif family=='seedream':
            payload['enhance_prompt_mode'] = 'fast' if effective['quality']=='fast' else 'standard'
        else:
            steps = row['quality_steps'][effective['quality']]
            payload['num_inference_steps'] = steps
    if references:
        payload['image_urls'] = references
    if mask is not None:
        payload['mask_url'] = mask
    return dict(model=model, payload=payload, width=width, height=height,
                settings=effective, steps=steps, safety_policy=safety_policy,
                requires_nsfw_flags=requires_flags, requested_mode=requested_mode)
