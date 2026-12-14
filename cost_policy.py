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
    text = ('Разрешить в этом чате текущий заказ и последующие явно запрошенные изображения '
            'без повторных вопросов при переключении наборов? Порог на одно изображение с резервом '
            f'Эконом ${bounds["economy"]:g}, Средний ${bounds["standard"]:g}, Топ ${bounds["pro"]:g}, Пользовательский ${bounds["custom"]:g}. '
            'Серия до 12 изображений оплачивается за каждое. '
            + (f'Лимит на месяц ${monthly:g}. ' if monthly is not None else 'Месячный лимит не установлен. ')
            + 'Модель и тариф могут меняться в этих пределах. Только текущий заказ может включать '
            'указанное ниже превышение. Отозвать разрешение можно в панели FAL.\n')
    return grant,text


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
