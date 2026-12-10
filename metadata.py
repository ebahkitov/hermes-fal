"""Narrow visible controls to reviewed options still advertised by the live API."""
import copy


def live_controls(catalog, discovered):
    remote={row['id']:row for row in discovered.get('models',[])}
    result=copy.deepcopy(catalog)
    for row in result:
        model=remote.get(row['id'])
        row['catalog_available']=bool(model and model.get('supported'))
        row['catalog_reason']=model.get('reason') if model else 'adapter_not_verified'
        options=(model or {}).get('provider_options') or {}
        properties=options.get('generate',{}).get('properties',{})
        if not properties:
            continue
        row['provider_options']=copy.deepcopy(properties)
        row['contract_checked_at']=model.get('contract_checked_at')
        formats=properties.get('output_format',{}).get('enum')
        if formats is not None:
            row['output_formats']=[v for v in row['output_formats'] if v in formats]
        maximum=properties.get('num_images',{}).get('maximum')
        if type(maximum) is int:
            row['max_images']=min(row['max_images'],maximum)
        quality=properties.get('quality',{}).get('enum')
        if quality is not None:
            aliases=row.get('quality_aliases',{})
            row['quality_options']=[v for v in row['quality_options'] if aliases.get(v['value'],v['value']) in quality]
        thinking=properties.get('thinking_level',{}).get('enum')
        if thinking is not None and row.get('family','').startswith('nano'):
            aliases={'fast':'minimal','balanced':'medium','high':'high'}
            row['quality_options']=[v for v in row['quality_options'] if aliases.get(v['value'],v['value']) in thinking]
        ratios=properties.get('aspect_ratio',{}).get('enum')
        if ratios is not None:
            aliases={'square':'1:1','landscape':'3:2','portrait':'2:3'}
            row['aspect_ratios']=[v for v in row['aspect_ratios'] if aliases.get(v['value'],v['value']) in ratios]
    return result
