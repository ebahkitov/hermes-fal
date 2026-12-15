"""One foreground batch, one explicit quote, no implicit retries or saved batch grants."""
from decimal import Decimal
import hashlib
import json

from .core import Client, SafeError, failure
from .studio import options, totals


def split_common(prompts):
    """Factor only an identical complete suffix after a scene line."""
    if len(prompts) >= 2:
        parts = [line.partition('\n') for line in prompts]
        shared = parts[0][2]
        if shared and all(tail == shared for _, _, tail in parts):
            return shared, [scene for scene, _, _ in parts]
    return '', prompts


def run_batch(engine, items, settings, token, active, requested_resolution=None, native=None, order_usd=None, ratios=None):
    if (not isinstance(token, str) or not token.strip() or len(token) > 512
            or not isinstance(items, list) or not 2 <= len(items) <= 12
            or settings.get('num_images') != 1):
        return failure('batch_requires_token_and_2_to_12_single_outputs', inference_submitted=False)
    if not active():
        return failure('interactive_chat_required', inference_submitted=False)
    if not engine.session or engine.session == 'default':
        return failure('session_identity_required', inference_submitted=False)
    revision = engine.journal.consent_state(engine.session)
    plans = []
    total = Decimal(0)
    cached={}
    try:
        for i, (prompt, image) in enumerate(items):
            refs = image if isinstance(image,list) else ([image] if image else [])
            scene=dict(settings,aspect_ratio=ratios[i]) if ratios else settings
            p = engine.prepare(prompt, settings=scene, images=refs, requested_resolution=requested_resolution, native=native)
            if 'error_type' in p:
                return dict(p, index=i+1, inference_submitted=False)
            payload = dict(p['payload'], sync_mode=False)
            opts={'planning_cache':cached} if type(engine.client) is Client else {}
            quote = engine.client.quote(payload, model=p['model'], max_estimate_usd=10 if engine.budget else settings['max_estimate_usd'],**opts)
            cost = Decimal(str(quote.get('planning_usd', quote['estimated_usd'])))
            if not cost.is_finite() or cost <= 0 or quote['currency'] != 'USD':
                return failure('batch_price_unavailable', inference_submitted=False)
            total += cost
            plans.append((p, refs, quote))
    except SafeError as exc:
        return failure(str(exc), inference_submitted=False)
    warning=''
    details={}
    limit=settings['max_estimate_usd']
    if engine.budget:
        from .cost_policy import cheaper, cost, breakdown, explanation
        peak=max((q for _,_,q in plans),key=cost)
        if cost(peak)>Decimal(str(limit)):
            details=breakdown(peak,limit)
            warning='Максимум за один запрос. '+explanation(peak,limit)
            try:
                replacement=cheaper(engine,plans)
            except SafeError as exc:
                return failure(str(exc),inference_submitted=False)
            if replacement:
                plans=replacement
                total=sum(cost(q) for _,_,q in plans)
                warning+='Предлагается более дешёвая модель для всей серии. '
            elif cost(peak)>Decimal(str(engine.budget.ceiling)):
                return failure('estimate_exceeds_local_limit',inference_submitted=False,
                               ceiling_usd=engine.budget.ceiling,**breakdown(peak,limit))
    if order_usd is not None:
        if type(order_usd) not in (int,float) or not 0<order_usd<=10000 or total>Decimal(str(order_usd)):
            return failure('batch_order_limit',inference_submitted=False,batch_total_usd=float(total))
    cap = options(engine.journal, engine.session)['cap']
    if cap is not None:
        with engine.journal.connect() as db:
            if totals(db, engine.session)[1] + total > Decimal(str(cap)):
                return failure('batch_over_monthly_limit', inference_submitted=False)
    shared, scenes = split_common([p['payload']['prompt'] for p, _, _ in plans])
    summary = []
    if shared:
        summary.append('Общий текст после каждой сцены: ' + json.dumps(shared, ensure_ascii=False))
    for i, (p, refs, quote) in enumerate(plans, 1):
        size = f"{p['width']}×{p['height']}" if p['width'] else str(p['settings']['resolution'])
        summary.append(f"{i}. {p['model']} · {size} · {len(refs)} фото · {quote['estimated_usd']} USD · "
                       + json.dumps(scenes[i-1], ensure_ascii=False))
    notice = (f"Разрешить одну серию из {len(plans)} операций? Резерв {total} USD. "
              f"{settings['quality']} · {settings['output_format']} · по 1 результату · фильтр включён. "
              "Это оценка. Остановка при первой ошибке. Автоповтора нет.\n" + '\n'.join(summary))
    from .routing import geometry_notice
    if any(geometry_notice(p['model']) for p,_,_ in plans):
        notice+='\nРазмер результата может отличаться от запроса. Сверьте размеры после получения.'
    if warning:
        notice=warning+'Только для этой серии, лимиты не изменятся.\n'+notice
    if native:
        notice += '\n' + json.dumps(native,ensure_ascii=False)
    scope=engine.budget.scope if engine.budget and order_usd is None else None
    if order_usd is not None:
        notice=f'Только эта серия. Лимит оценки ${order_usd:g}. Новое согласие на следующие запросы не сохраняется. Фактическое списание может отличаться.\n'+notice
    if scope:
        notice=scope[1]+notice.replace('Разрешить одну серию из','Текущая серия из').replace('Только для этой серии, лимиты не изменятся.', 'Лимиты не изменятся.')
        if revision[0]==scope[0] and any(cost(q)>Decimal(str(limit)) for _,_,q in plans):
            return failure('estimate_exceeds_local_limit',inference_submitted=False,**details)
    if len(notice) > 12000:
        return failure('batch_confirmation_too_long', inference_submitted=False)
    if not active():
        return failure('batch_interrupted',inference_submitted=False)
    if not scope or revision[0]!=scope[0]:
        if engine.consent(notice)!='accept':
            return failure('cost_consent_declined', inference_submitted=False,batch_total_usd=float(total),**details)
        if scope:
            if not active() or not engine.budget.active() or not engine.journal.grant_consent(engine.session,scope[0],revision[1]):
                return failure('settings_changed_request_new_confirmation',inference_submitted=False)
            revision=(scope[0],revision[1])
    results = []
    for index, (p, refs, quote) in enumerate(plans):
        if not active() or engine.journal.consent_state(engine.session) != revision:
            return dict(success=False, error_type='batch_interrupted', results=results, stopped_at=index+1)
        ident = 'batch-' + hashlib.sha256(token.encode()).hexdigest() + '-' + str(index)
        if order_usd is not None:
            p['order_only']=True
        result = engine._submit(p, ident, refs, None, batch=(quote, revision))
        results.append(result)
        if not result.get('success'):
            return dict(success=False, results=results, stopped_at=index+1, error_type=result.get('error_type'),
                completed_jobs=[x.get('job_id') for x in results if x.get('success')],
                not_dispatched=list(range(index+1 if result.get('inference_submitted') is False and not result.get('job_id') else index+2,len(plans)+1)),
                instruction='Retain completed job IDs. Poll uncertain receipts. Never regenerate completed images. Continue only unsubmitted scenes on explicit request.')
    return dict(success=True, results=results, planning_usd=float(total))
