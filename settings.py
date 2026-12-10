"""Profile defaults and conversation overrides. No credentials in this store."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3

from .catalog import DEFAULT_SETTINGS, MODEL_CATALOG, normalize_settings


def canonical_session(value):
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError('Откройте чат Hermes перед настройкой изображений.')
    if ':local:dm:' in value and value.startswith('agent:'):
        return value.split(':local:dm:', 1)[1]
    return value


class Preferences:
    def __init__(self, directory, context, journal, key_available):
        self.context, self.journal, self.key_available = context, journal, key_available
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'preferences.sqlite3'
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS chats (session TEXT PRIMARY KEY, settings TEXT NOT NULL)')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def defaults(self):
        return normalize_settings({key: self.context.get_config('generation_' + key, value)
                                   for key, value in DEFAULT_SETTINGS.items()})

    def effective(self, session_id):
        sid = canonical_session(session_id)
        with self.connect() as db:
            row = db.execute('SELECT settings FROM chats WHERE session=?', (sid,)).fetchone()
        return normalize_settings(json.loads(row[0])) if row else self.defaults()

    def snapshot(self, session_id):
        sid = canonical_session(session_id)
        return {'settings': self.effective(sid), 'defaults': self.defaults(),
                'catalog': MODEL_CATALOG, 'key_configured': bool(self.key_available()),
                'session_id': session_id, 'version': '0.2.0',
                'consent': 'granted' if self.journal.consent_status(sid) else 'required'}

    def set(self, session_id, values, scope='chat'):
        sid = canonical_session(session_id)
        if not isinstance(values, dict) or set(values) - set(DEFAULT_SETTINGS):
            raise ValueError('Неизвестные параметры изображения.')
        if scope not in ('chat', 'defaults'):
            raise ValueError('Настройки можно сохранить для чата или как общие.')
        base = self.effective(sid) if scope == 'chat' else self.defaults()
        settings = normalize_settings({**base, **values})
        if settings != base:
            if scope == 'chat':
                self.journal.revoke_consent(sid)
                with self.connect() as db:
                    db.execute('INSERT INTO chats VALUES (?, ?) ON CONFLICT(session) DO UPDATE SET settings=excluded.settings',
                               (sid, json.dumps(settings)))
            else:
                self.journal.revoke_all_consents()
                for key, value in settings.items():
                    if value != base[key]:
                        self.context.set_config('generation_' + key, value)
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
