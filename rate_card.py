"""Free square estimates only. No user content, receipt or inference."""
import math
from .catalog import MODEL_CATALOG, DEFAULT_SETTINGS
from .multimodal import prepare_generation
from .pricing import estimate_items, mp_units, PreflightError


# FAL public API schema example for nano-banana-pro/edit. No local files.
EXAMPLE='https://v3b.fal.media/files/b/0a9c2f0f/p3rXI18zMYTBz1M0qP2h4_b9a2087ce0b64cd788cb5ec067edc26e.jpg'


def card(rates,key,estimate=None):
    if not key or not rates:
        return {}
    estimate=estimate or estimate_items
    rows={}
    queue=[]
    for size in sorted({v for row in MODEL_CATALOG for v in row['resolutions']}):
        for row in MODEL_CATALOG:
            model=row['id']
            if size not in row['resolutions']:
                continue
            cell=rows.setdefault(model,{}).setdefault(f'{size/1024:g}',{})
            for op,endpoint in [('create',model),('edit',row.get('edit_endpoint'))]:
                if not endpoint:
                    continue
                cell[op]=None
                cell[op+'_reason']='Параметры образца не поддерживаются'
                try:
                    plan=prepare_generation(dict(DEFAULT_SETTINGS,model=model,resolution=size),
                        'A tree',images=['data:image/png;base64,placeholder'] if op=='edit' else None)
                except ValueError:
                    continue
                if plan['model']!=endpoint or plan['settings']['resolution']!=size:
                    continue
                payload=plan['payload']
                cell[op+'_reason']='Нет тарифа в USD'
                entries=rates.get(endpoint) or []
                if len(entries)!=1 or entries[0]['currency']!='USD':
                    continue
                price=entries[0]
                if price['unit']=='megapixels' and 'image_size' in payload:
                    cell[op]=round(mp_units(endpoint,payload)*price['unit_price'],8)
                    cell['rounded']=True
                    cell.pop(op+'_reason')
                else:
                    if op=='edit':
                        payload['image_urls']=[EXAMPLE]
                    cell[op+'_reason']='FAL не вернул оценку'
                    queue.append((dict(endpoint_id=endpoint,input=payload),cell,op))
    for start in range(0,len(queue),20):
        group=queue[start:start+20]
        try:
            response=estimate([r[0] for r in group],key)
        except PreflightError:
            continue
        if not isinstance(response,dict) or response.get('currency')!='USD':
            continue
        items=response.get('items')
        if not isinstance(items,list) or len(items)!=len(group):
            continue
        for index,(request,cell,op) in enumerate(group):
            item=items[index]
            if not isinstance(item,dict) or item.get('index')!=index or item.get('endpoint_id')!=request['endpoint_id']:
                continue
            if item.get('status')!='complete' or item.get('warnings') or item.get('error'):
                continue
            try:
                if type(item.get('cost_subtotal')) not in (str,int,float):
                    continue
                value=float(item['cost_subtotal'])
            except (TypeError,ValueError,KeyError,OverflowError):
                continue
            if math.isfinite(value) and value>=0:
                cell[op]=value
                cell.pop(op+'_reason')
    return rows
