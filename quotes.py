"""Short-lived read-only price previews. Prompts/references/credentials are never cached."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time


def preview_quote(directory, settings, key, *, ttl=300):
    from .multimodal import prepare_generation
    from .core import Client
    if not key:
        return None
    signature=hashlib.sha256(json.dumps(settings,sort_keys=True).encode()).hexdigest()
    path=Path(directory)/'price-previews.sqlite3'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS quotes (id TEXT PRIMARY KEY, created REAL, result TEXT)')
        prior=db.execute('SELECT created,result FROM quotes WHERE id=?',(signature,)).fetchone()
        if prior and time.time()-prior[0]<ttl:
            cached=json.loads(prior[1])
            if 'planning_usd' in cached:
                return cached
    prepared=prepare_generation(settings,'A simple blue teapot on a white table.')
    quote=Client(key).quote(prepared['payload'],model=prepared['model'],max_estimate_usd=10)
    result={**quote,'num_images':prepared['settings']['num_images'],
            'settings_label':'Минимальные настройки' if settings.get('resolution')=='auto' else 'Выбранные параметры',
            'note':'Предварительная оценка генерации; редактирование и явно запрошенный размер могут стоить иначе.'}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('INSERT INTO quotes VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET created=excluded.created,result=excluded.result',
                   (signature,time.time(),json.dumps(result)))
    return result
