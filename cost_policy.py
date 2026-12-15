"""Foreground stack price decisions, before approval or queue submission."""
from decimal import Decimal
from dataclasses import dataclass
from typing import Callable

from .core import SafeError


@dataclass(frozen=True)
class Budget:
    ceiling: float
    active: Callable
    alternatives: tuple = ()
    resolution: int | None = None
    scope: tuple | None = None


def cost(quote):
    value = Decimal(str(quote.get('planning_usd', quote['estimated_usd'])))
    if not value.is_finite() or value <= 0 or quote['currency'] != 'USD':
        raise SafeError('pricing_or_model_unavailable')
    return value


def breakdown(quote, limit):
    amount = cost(quote)
    return dict(estimated_usd=quote['estimated_usd'], planning_usd=float(amount),
                limit_usd=limit, excess_usd=float(max(Decimal(0), amount - Decimal(str(limit)))))


def explanation(quote, limit):
    values = breakdown(quote, limit)
    return (f"Расчёт с резервом ${values['planning_usd']:.8f}".rstrip('0').rstrip('.') +
            f", порог ${limit:g}, превышение ${values['excess_usd']:g}. ")


def cheaper(engine, plans, mask=None):
    """Compare the complete set of inputs. Keep one model for the entire series."""
    policy = engine.budget
    best = None
    best_total = sum(cost(q) for _, _, q in plans)
    for settings in policy.alternatives:
        if not policy.active():
            raise SafeError('settings_changed_request_new_confirmation')
        candidate = []
        total = Decimal(0)
        for original, refs, _ in plans:
            prepared = engine.prepare(original['payload']['prompt'], settings=settings, images=refs,
                                      mask=mask, requested_resolution=policy.resolution)
            if 'error_type' in prepared or prepared['model'] == original['model']:
                break
            if any(prepared[k] != original[k] for k in ('width', 'height')):
                break
            if not original['width'] and prepared['settings']['resolution'] != original['settings']['resolution']:
                break
            if any(prepared['settings'][k] != original['settings'][k]
                   for k in ('aspect_ratio','output_format','num_images','quality')):
                break
            if (engine.journal.path.parent/'budget-1usd.enabled').is_file() and prepared['payload'].get('enable_safety_checker') is not True:
                break
            try:
                quote = engine.client.quote(dict(prepared['payload'], sync_mode=False),
                                            model=prepared['model'], max_estimate_usd=settings['max_estimate_usd'])
                amount = cost(quote)
            except SafeError:
                break
            if amount > Decimal(str(settings['max_estimate_usd'])):
                break
            total += amount
            if total >= best_total:
                break
            candidate.append((prepared, refs, quote))
        if len(candidate) == len(plans):
            best, best_total = candidate, total
    return best


def chat_scope(groups, limits, ceiling, monthly):
    import hashlib
    import json
    bounds = {key:min(value, ceiling) for key,value in limits.items()}
    encoded = json.dumps([groups,bounds,monthly],sort_keys=True).encode()
    grant = 'chat-v1:' + hashlib.sha256(encoded).hexdigest()
    labels={'auto':'Авто','economy':'Эконом','standard':'Средний','pro':'Топ','custom':'Пользовательский',
            **{'custom'+str(i):'Набор '+str(i) for i in range(1,6)}}
    summary=', '.join(f'{labels[k]} ${bounds[k]:g}' for k in groups if groups[k])
    text = ('Разрешить в этом чате текущий заказ и последующие явно запрошенные изображения '
            'без повторных вопросов при переключении наборов? Порог на одно изображение с резервом '
            f'{summary}. '
            'Серия до 12 изображений оплачивается за каждое. '
            + (f'Лимит на месяц ${monthly:g}. ' if monthly is not None else 'Месячный лимит не установлен. ')
            + 'Модель и тариф могут меняться в этих пределах. Только текущий заказ может включать '
            'указанное ниже превышение. Отозвать разрешение можно в панели FAL.\n')
    return grant,text


def describe_results(result):
    rows = result.get('results', [result])
    if 'results' in result:
        completed = sum(bool(r.get('success')) for r in rows)
        pending = [r.get('job_id') for r in rows if r.get('error_type')=='generation_pending']
        result['batch_status'] = ('completed' if result.get('success') and completed==len(rows)
                                  else 'partial' if completed else 'pending' if pending else 'failed')
        result['pending_jobs'] = [v for v in pending if v]
        result['completed_count'] = completed
    mismatches = [dict(job_id=r.get('job_id'), requested=r.get('requested_size'),
                       width=r.get('width'), height=r.get('height'))
                  for r in rows if r.get('size_matches_request') is False]
    if mismatches:
        result['size_mismatches'] = mismatches
        result['display_hint'] = result.get('display_hint','') + ' Report requested and actual dimensions for each mismatch. Do not retry.'


def receipts(journal, session, ids, read):
    """Only invoked after session-scoped recovery. Never apportion a batch total."""
    with journal.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS billed_receipts (session TEXT, request TEXT, usd TEXT NOT NULL, PRIMARY KEY(session,request))')
        amounts = dict(db.execute('SELECT request,usd FROM billed_receipts WHERE session=? AND request IN ('+
                                  ','.join('?' for _ in ids)+')', (session,*ids)))
    missing = [rid for rid in ids if rid not in amounts]
    if missing:
        bill = read(missing)
        if bill.get('status')=='ok' and bill.get('cost_total') is not None:
            fresh = {}
            for event in bill.get('events', []):
                rid = event['request_id']
                amount = Decimal(event['cost_total'])
                if rid not in missing or not amount.is_finite() or amount < 0:
                    return {}
                fresh[rid] = fresh.get(rid, Decimal(0)) + amount
            if set(fresh)==set(missing) and sum(fresh.values())==Decimal(bill['cost_total']):
                with journal.connect() as db:
                    db.executemany('INSERT OR IGNORE INTO billed_receipts VALUES (?,?,?)',
                                   [(session,k,str(v)) for k,v in fresh.items()])
                amounts.update({k:str(v) for k,v in fresh.items()})
    if len(amounts)!=len(ids):
        return dict(status='partial', by_request=amounts)
    return dict(status='ok', cost_total=format(sum(Decimal(v) for v in amounts.values()),'f'), by_request=amounts)


def price_summary(result, read):
    """Report only fully matched billing totals. Estimates never count as actual spend."""
    rows = result.get('results',[result])
    done = [r for r in rows if r.get('success') and r.get('request_id')]
    if not done:
        return
    ids = list(dict.fromkeys(r['request_id'] for r in done))
    if len(ids)!=len(done):
        return
    try:
        bill = read(ids)
    except Exception:
        bill = {}
    for row in done:
        value = bill.get('by_request',{}).get(row['request_id'])
        if value is not None:
            row['billed_usd'] = value
    if bill.get('status')=='ok' and bill.get('cost_total') is not None:
        text = f"Списано за {len(ids)} шт. — ${bill['cost_total']}."
        result['billed_usd']=bill['cost_total']
    elif all((r.get('estimated_cost') or {}).get('estimated_usd') is not None for r in done):
        total=sum(Decimal(str(r['estimated_cost']['estimated_usd'])) for r in done)
        text=f"Оценка за {len(ids)} шт. — ${total:f}. Списание пока не подтверждено."
    else:
        text='Стоимость пока не подтверждена.'
    if len(done)!=len(rows) or not result.get('success'):
        text='Только завершённые результаты. '+text
    result['price_summary']=text
    result['display_hint']=result.get('display_hint','')+' Show every completed image and this cost line exactly once: '+text
