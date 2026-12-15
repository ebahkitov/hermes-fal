"""Read-only planning. Never call the network or change chat preferences."""
from .catalog import MODEL_BY_ID, PHOTO_SETS, normalize_settings, resolve_settings


def select(saved, model, references=0, mask=False, markup=False, requested_resolution=None, members=None):
    if (type(references) is not int or not 0 <= references <= 16 or
            type(mask) is not bool or type(markup) is not bool or
            ((mask or markup) and not references) or (mask and markup)):
        raise ValueError('invalid_edit_requirements')
    current = saved['model']
    tier = MODEL_BY_ID[current].get('photo_set')
    if not isinstance(model, str) or model not in MODEL_BY_ID or model not in (PHOTO_SETS.get(tier, (current,)) if members is None else members):
        raise ValueError('outside_chat_model_set')
    row = MODEL_BY_ID[model]
    if references and (not row.get('edit_endpoint') or references > row.get('max_reference_images', 0)):
        raise ValueError('incompatible_reference_count')
    if mask and not row.get('supports_mask'):
        raise ValueError('incompatible_mask')
    if markup and not model.startswith('openai/gpt-image-2.6/'):
        raise ValueError('incompatible_markup')
    settings = normalize_settings(dict(saved, model=model))
    resolve_settings(settings, requested_resolution)
    return settings


def plan(saved, args, members=None, group=None):
    current = saved['model']
    tier = MODEL_BY_ID[current].get('photo_set')
    options = []
    rejected = {}
    refs = args.get('references', 0)
    for model in dict.fromkeys((current, *(PHOTO_SETS.get(tier, ()) if members is None else members))):
        if model not in MODEL_BY_ID:
            continue
        try:
            settings = select(saved, model, refs, args.get('mask', False),
                              args.get('markup', False), args.get('requested_resolution'), members)
        except ValueError as exc:
            rejected[model] = str(exc)
            continue
        row = MODEL_BY_ID[model]
        options.append(dict(model_id=model, name=row['display'], quality=settings['quality'],
                            endpoint=row['edit_endpoint'] if refs else model))
    return dict(success=bool(options), saved_model=current, tier=group or tier,
                recommended=options[0]['model_id'] if options else None,
                options=options, rejected=rejected, limit_usd=saved['max_estimate_usd'],
                price_checked=False, inference_submitted=False)


def inventory(saved, group, members, sets, limits):
    """Describe configured tiers locally. Membership never changes the active tier."""
    from .native_photo import FIELDS
    from .specialists import SPECIAL, LABELS, one_time_available
    current = saved['model']
    active = set(members if members is not None else
                 (*PHOTO_SETS.get(MODEL_BY_ID[current].get('photo_set'), (current,)), *SPECIAL.values()))
    models = {}
    for mid, row in MODEL_BY_ID.items():
        edit = row.get('edit_endpoint')
        models[mid] = dict(name=row['display'], active=mid in active,
                           generate=list(FIELDS.get(mid, {})), edit_endpoint=edit,
                           edit=list(FIELDS.get(edit, {})), mask=bool(row.get('supports_mask')),
                           markup=mid.startswith('openai/gpt-image-2.6/'),
                           max_references=row.get('max_reference_images', 0))
    specialists = {}
    for op, endpoint in SPECIAL.items():
        refs = [1,1] if op in ('layers','upscale','clarity','inpaint') else (
            [1,4] if op.endswith('_edit') else [0,4] if op=='ideogram' else [0,0])
        specialists[op] = dict(endpoint=endpoint, active=endpoint in active, label=LABELS[op],
                               one_time_available=one_time_available(group,members,sets,endpoint),
                               mask_required=op=='inpaint',
                               reference_range=refs, controls=list(FIELDS[endpoint]))
    return dict(success=True, tier=group, saved_model=current, active_limit_usd=saved['max_estimate_usd'],
                sets=sets, thresholds_usd=limits, models=models, specialists=specialists,
                price_checked=False, inference_submitted=False,
                note='Thresholds are not prices. Prefer active tools. Only flagged specialists may be requested once with fresh confirmation. Use rates for unit prices.')
