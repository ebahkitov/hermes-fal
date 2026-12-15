"""Profile defaults and conversation overrides. No credentials in this store."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3

from .catalog import DEFAULT_SETTINGS, model_catalog, normalize_settings


def canonical_session(value):
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError('Откройте чат Hermes перед настройкой изображений.')
    if ':local:dm:' in value and value.startswith('agent:'):
        value = value.split(':local:dm:', 1)[1]
    if not value.strip():
        raise ValueError('Откройте чат Hermes перед настройкой изображений.')
    return value


class Preferences:
    def __init__(self, directory, context, journal, key_available):
        self.context, self.journal, self.key_available = context, journal, key_available
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'preferences.sqlite3'
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS stacks (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS chat_stack (session TEXT PRIMARY KEY, tier TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS chats (session TEXT PRIMARY KEY, settings TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS defaults_recovery (singleton INTEGER PRIMARY KEY CHECK(singleton=1), settings TEXT NOT NULL)')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def _native_defaults(self):
        return {key: self.context.get_config('generation_' + key, value)
                for key, value in dict(DEFAULT_SETTINGS, model='fal-ai/flux/schnell').items()}

    def _recovery_defaults(self):
        with self.connect() as db:
            row = db.execute('SELECT settings FROM defaults_recovery WHERE singleton=1').fetchone()
        return normalize_settings(json.loads(row[0])) if row else None

    def defaults(self):
        recovery = self._recovery_defaults()
        return recovery if recovery is not None else normalize_settings(self._native_defaults())

    def _clear_recovery(self):
        with self.connect() as db:
            db.execute('DELETE FROM defaults_recovery WHERE singleton=1')

    def _save_defaults(self, base, settings):
        # The host has no bulk config transaction. Keep a valid local baseline
        # before touching only this plugin's own generation_* keys.
        native = self._native_defaults()
        changed = [key for key, value in settings.items() if native[key] != value]
        if not changed and self._recovery_defaults() is None:
            return
        self.journal.revoke_all_consents()
        with self.connect() as db:
            db.execute('INSERT INTO defaults_recovery VALUES (1, ?) ON CONFLICT(singleton) DO UPDATE SET settings=excluded.settings',
                       (json.dumps(base),))
        attempted = []
        try:
            for key in changed:
                # Include this key before calling: hosts may write then raise.
                attempted.append(key)
                self.context.set_config('generation_' + key, settings[key])
            if normalize_settings(self._native_defaults()) != settings:
                raise ValueError('native_settings_not_saved')
        except Exception:
            for key in reversed(attempted):
                try:
                    self.context.set_config('generation_' + key, base[key])
                except Exception:
                    pass
            try:
                restored = normalize_settings(self._native_defaults()) == base
            except Exception:
                restored = False
            if restored:
                self._clear_recovery()
            raise ValueError('Не удалось сохранить общие настройки. Используются предыдущие безопасные настройки; повторите сохранение.') from None
        self._clear_recovery()


    def sets(self):
        from .catalog import PHOTO_SETS
        from .specialists import SPECIAL
        from .routing import factory_sets
        with self.connect() as db:
            row = db.execute('SELECT value FROM stacks WHERE id=1').fetchone()
            modern = db.execute('SELECT 1 FROM stacks WHERE id=3').fetchone()
        groups = {k:list(v) for k,v in PHOTO_SETS.items()}
        if row:
            stored=json.loads(row[0])
            # Only pre-custom profiles that exactly match the old factory order.
            legacy={**groups,'pro':groups['pro']+[SPECIAL[k] for k in (
                'layers','upscale','flux_pro','flux_pro_edit','flux_max','flux_max_edit','ideogram','recraft')]}
            if stored!=legacy:
                current=factory_sets()
                if not modern:
                    for tier,addition in [('economy',SPECIAL['layers']),('standard','fal-ai/nano-banana-2')]:
                        if stored.get(tier)==[v for v in current[tier] if v!=addition]:
                            stored[tier]=current[tier]
                return {"custom":[],**stored}
        return factory_sets()

    def limits(self):
        from .catalog import PHOTO_CAPS
        with self.connect() as db:
            row=db.execute('SELECT value FROM stacks WHERE id=2').fetchone()
        return {**PHOTO_CAPS,'custom':.03,**(json.loads(row[0]) if row else {})}

    def save_sets(self, groups, previous, limits=None, prior_limits=None):
        from .catalog import PHOTO_SETS, MODEL_BY_ID
        from .specialists import SPECIAL
        if not isinstance(groups,dict) or set(groups)!=set(PHOTO_SETS)|{'custom'}:
            raise ValueError('invalid_sets')
        for tier,ids in groups.items():
            if tier=='custom' and ids==[]:
                continue
            if (not isinstance(ids,list) or not all(isinstance(i,str) and
                    (i in MODEL_BY_ID or i in SPECIAL.values()) for i in ids)
                    or len(ids)!=len(set(ids)) or not any(i in MODEL_BY_ID for i in ids)):
                raise ValueError('invalid_set_models')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if limits is not None:
                if (not isinstance(limits,dict) or set(limits)!=set(groups)
                        or any(type(v) not in (int,float) or not .001<=v<=10 for v in limits.values())):
                    raise ValueError('invalid_stack_limits')
                if self.limits()!=prior_limits:
                    raise ValueError('sets_changed_reload')
                db.execute('INSERT OR REPLACE INTO stacks VALUES (2,?)',(json.dumps(limits),))
            if self.sets()!=previous:
                raise ValueError('sets_changed_reload')
            if not groups['custom'] and db.execute("SELECT 1 FROM chat_stack WHERE tier='custom' LIMIT 1").fetchone():
                raise ValueError('custom_set_in_use')
            db.execute('INSERT OR REPLACE INTO stacks VALUES (1,?)',(json.dumps(groups),))
            db.execute("INSERT OR REPLACE INTO stacks VALUES (3,'2.4')")

    def menu(self):
        from .catalog import MODEL_BY_ID
        from .specialists import SPECIAL
        from .routing import factory_sets
        with self.connect() as db:
            row=db.execute('SELECT value FROM stacks WHERE id=4').fetchone()
        if row:
            data=json.loads(row[0])
        else:
            old,limits,original=self.sets(),self.limits(),factory_sets()
            data=dict(groups={},names={},limits={})
            for i,key in enumerate(('custom','economy','standard','pro',None),1):
                slot='custom'+str(i)
                copied=key and old[key] and old[key]!=original[key]
                data['groups'][slot]=old[key] if copied else []
                data['names'][slot]='Набор '+str(i)
                data['limits'][slot]=limits[key] if copied else .10
        data['groups']={'auto':list(MODEL_BY_ID)+list(SPECIAL.values()),**data['groups']}
        data['names']={'auto':'Авто',**data['names']}
        data['limits'].setdefault('auto',.10)
        return data

    def save_menu(self,data,prior):
        from .catalog import MODEL_BY_ID
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=self.menu()
            if prior!=current:
                raise ValueError('sets_changed_reload')
            keys=set(current['groups'])
            if (not isinstance(data,dict) or set(data)!=set(current)
                    or any(not isinstance(d,dict) or set(d)!=keys for d in data.values())
                    or data['groups']['auto']!=current['groups']['auto'] or data['names']['auto']!='Авто'):
                raise ValueError('invalid_sets')
            names=set()
            for k,ids in data['groups'].items():
                name=data['names'][k]
                if (not isinstance(name,str) or not name.strip() or len(name)>32 or not name.isprintable()
                        or name.strip().casefold() in names):
                    raise ValueError('invalid_set_name')
                names.add(name.strip().casefold())
                limit=data['limits'][k]
                if type(limit) not in (int,float) or not .001<=limit<=10:
                    raise ValueError('invalid_stack_limits')
                if (not isinstance(ids,list) or any(x not in current['groups']['auto'] for x in ids)
                        or len(ids)!=len(set(ids)) or ids and not any(x in MODEL_BY_ID for x in ids)):
                    raise ValueError('invalid_set_models')
                if not ids and db.execute('SELECT 1 FROM chat_stack WHERE tier=? LIMIT 1',(k,)).fetchone():
                    raise ValueError('custom_set_in_use')
            clean=dict(groups={k:v for k,v in data['groups'].items() if k!='auto'},
                       names={k:v.strip() for k,v in data['names'].items() if k!='auto'},limits=data['limits'])
            db.execute('INSERT OR REPLACE INTO stacks VALUES (4,?)',(json.dumps(clean),))

    def selection(self,tier):
        if tier in ('auto','custom1','custom2','custom3','custom4','custom5'):
            m=self.menu()
            return m['groups'],m['limits']
        return self.sets(),self.limits()

    def choose_set(self, sid, tier):
        from .catalog import PHOTO_SETS
        if not isinstance(tier,str) or not self.selection(tier)[0].get(tier):
            raise ValueError('invalid_tier')
        sid=canonical_session(sid)
        with self.journal.connect() as db:
            db.execute("UPDATE grants SET revision=revision+1, profile=CASE WHEN profile LIKE 'chat-v1:%' THEN profile END WHERE session=?",(sid,))
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO chat_stack VALUES (?,?)',(sid,tier))

    def stack(self,sid):
        from .catalog import MODEL_BY_ID
        saved=self.effective(sid)
        with self.connect() as db:
            row=db.execute('SELECT tier FROM chat_stack WHERE session=?',(canonical_session(sid),)).fetchone()
        if not row:
            return saved,None,None
        tier=row[0]
        groups,limits=self.selection(tier)
        ids=groups[tier]
        if not ids:
            return saved,tier,[]
        primary=next(i for i in ids if i in MODEL_BY_ID)
        return normalize_settings(dict(model=primary,max_estimate_usd=min(
            saved['max_estimate_usd'],limits[tier]))),tier,ids

    def effective(self, session_id):
        sid = canonical_session(session_id)
        with self.connect() as db:
            row = db.execute('SELECT settings FROM chats WHERE session=?', (sid,)).fetchone()
        return normalize_settings(json.loads(row[0])) if row else self.defaults()

    def snapshot(self, session_id):
        sid = canonical_session(session_id)
        return {'settings': self.effective(sid), 'defaults': self.defaults(),
                'catalog': model_catalog(), 'key_configured': bool(self.key_available()),
                'session_id': session_id, 'version': '2.5.1',
                'recovery_warning': ('Общие настройки восстановлены из безопасного снимка. Повторите сохранение общих настроек.'
                                     if self._recovery_defaults() is not None else None),
                'consent': 'granted' if self.journal.consent_status(sid) else 'required'}

    def set(self, session_id, values, scope='chat'):
        sid = canonical_session(session_id)
        if not isinstance(values, dict) or set(values) - set(DEFAULT_SETTINGS):
            raise ValueError('Неизвестные параметры изображения.')
        if scope not in ('chat', 'defaults'):
            raise ValueError('Настройки можно сохранить для чата или как общие.')
        base = self.effective(sid) if scope == 'chat' else self.defaults()
        settings = normalize_settings({**base, **values})
        if scope == 'defaults':
            # A retry with unchanged values must also repair an interrupted save.
            self._save_defaults(base, settings)
        elif settings != base:
            self.journal.revoke_consent(sid)
            with self.connect() as db:
                db.execute('INSERT INTO chats VALUES (?, ?) ON CONFLICT(session) DO UPDATE SET settings=excluded.settings',
                           (sid, json.dumps(settings)))
        return self.snapshot(session_id)

    def reset(self, session_id):
        sid = canonical_session(session_id)
        with self.connect() as db:
            db.execute('DELETE FROM chats WHERE session=?', (sid,))
        self.journal.revoke_consent(sid)
        return self.snapshot(session_id)

    def revoke(self, session_id):
        self.journal.revoke_consent(canonical_session(session_id))
        return self.snapshot(session_id)
