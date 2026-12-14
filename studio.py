"""Local chat gallery and budget. No inference from Desktop RPC."""
import json
import math
from datetime import datetime, timezone
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor

from .catalog import DEFAULT_SETTINGS, MODEL_CATALOG
from .media import media_url
from .quotes import preview_quote


def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS studio(session TEXT PRIMARY KEY, remember INTEGER, cap REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS stars(session TEXT, job TEXT, PRIMARY KEY(session,job))')


def read_options(db, sid):
    schema(db)
    row = db.execute('SELECT remember, cap FROM studio WHERE session=?', (sid,)).fetchone()
    return dict(remember=bool(row and row[0]), cap=row[1] if row else None)


def options(journal, sid):
    with journal.connect() as db:
        return read_options(db, sid)


def entries(db, sid):
    for job, raw in db.execute('SELECT id,record FROM jobs ORDER BY rowid DESC'):
        item = json.loads(raw)
        if item.get('session') == sid:
            yield job, item


def totals(db, sid):
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = start.replace(day=1).timestamp()
    daily = monthly = Decimal(0)
    for _, item in entries(db, sid):
        if item.get('created_at', 0) >= month:
            q = item.get('quote', {})
            cost = Decimal(str(q.get('planning_usd', q.get('estimated_usd', 0))))
            monthly += cost
            if item['created_at'] >= start.timestamp():
                daily += cost
    return daily, monthly


def check_limit(db, record):
    # Called after insertion in the same IMMEDIATE transaction, including this job.
    if not record.get('session'):
        return True
    cap = read_options(db, record['session'])['cap']
    return cap is None or totals(db, record['session'])[1] <= Decimal(str(cap))


def compare(directory, key, ids):
    if not key:
        return []
    def lookup(model):
        values = dict(DEFAULT_SETTINGS, model=model['id'], quality='fast', num_images=1,
                      resolution='auto', aspect_ratio='square', output_format='png')
        try:
            quote = preview_quote(directory, values, key)
            price = quote['planning_usd']
        except Exception:
            price = None
        return dict(id=model['id'], name=model['display'], price=price)
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lookup, [m for m in MODEL_CATALOG if m['id'] in ids]))
    return sorted(rows, key=lambda row: (row['price'] is None, row['price'] or 0))


def run(journal, sid, params, key):
    action = params.get('action', 'list')
    if action=='pdf':
        from .illustrations import export
        return dict(session_id=sid,**export(journal,sid,params.get('jobs'),pages=params.get('pages')))
    if action in ('controls','save_controls'):
        from .native_photo import FIELDS, preferences
        endpoint=params.get('endpoint')
        values=params['values'] if action=='save_controls' else None
        return dict(session_id=sid,fields=FIELDS[endpoint],values=preferences(journal,sid,endpoint,values))
    if action == 'compare':
        ids = params.get('ids')
        if not isinstance(ids, list) or len(ids) > 64:
            raise ValueError('invalid_models')
        return dict(session_id=sid, configured=bool(key), offers=compare(journal.path.parent, key, ids))
    with journal.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        pref = read_options(db, sid)
        if action == 'options':
            cap, remember = params.get('cap'), params.get('remember')
            if type(remember) is not bool or (cap is not None and
                    (type(cap) not in (int, float) or not math.isfinite(cap) or not 0 <= cap <= 10000)):
                raise ValueError('invalid_options')
            db.execute('INSERT OR REPLACE INTO studio VALUES(?,?,?)', (sid, remember, cap))
            pref = read_options(db, sid)
        elif action == 'star':
            job = params.get('job')
            if not any(j == job and rec.get('state') == 'COMPLETED' for j, rec in entries(db, sid)):
                raise ValueError('unknown_job')
            if params.get('star') is True:
                db.execute('INSERT OR IGNORE INTO stars VALUES(?,?)', (sid, job))
            else:
                db.execute('DELETE FROM stars WHERE session=? AND job=?', (sid, job))
        elif action != 'list':
            raise ValueError('unknown_action')
        stars = {r[0] for r in db.execute('SELECT job FROM stars WHERE session=?', (sid,))}
        day, month = totals(db, sid)
        items = []
        for job, rec in entries(db, sid):
            if rec.get('state') != 'COMPLETED':
                continue
            result = rec['result']
            urls = [result['video']] if result.get('video') else [img.get('url') for img in result.get('images', [])]
            items.append(dict(job=job, star=job in stars, model=rec['model'], prompt=rec.get('prompt'),
                              seed=result.get('seed'), format=rec.get('settings',{}).get('output_format'), video=bool(result.get('video')), urls=[u for u in urls if media_url(u)],
                              settings=None if result.get('video') else rec.get('settings')))
        items.sort(key=lambda i: not i['star'])
        offset = params.get('offset', 0)
        if type(offset) != int or offset < 0:
            raise ValueError('invalid_offset')
        return dict(session_id=sid, items=items[offset:offset+12], total=len(items), offset=offset,
                    today=float(day), month=float(month), **pref)
