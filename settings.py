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


    def effective(self, session_id):
        sid = canonical_session(session_id)
        with self.connect() as db:
            row = db.execute('SELECT settings FROM chats WHERE session=?', (sid,)).fetchone()
        return normalize_settings(json.loads(row[0])) if row else self.defaults()

    def snapshot(self, session_id):
        sid = canonical_session(session_id)
        return {'settings': self.effective(sid), 'defaults': self.defaults(),
                'catalog': model_catalog(), 'key_configured': bool(self.key_available()),
                'session_id': session_id, 'version': '1.2.0',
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
