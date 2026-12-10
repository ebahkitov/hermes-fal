import importlib
from pathlib import Path
import sys
import tempfile
import types
import unittest


# Load the modules without running the plugin's package initializer.
package = types.ModuleType('fal_preferences_test')
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
settings = importlib.import_module('fal_preferences_test.settings')


def unexpected_preflight(*args, **kwargs):
    raise AssertionError('Preference tests must not request pricing')


# The isolated test tree can omit pricing.py; only the real SQLite Journal is needed.
pricing = types.ModuleType('fal_preferences_test.pricing')
pricing.preflight = unexpected_preflight
sys.modules[pricing.__name__] = pricing
core = importlib.import_module('fal_preferences_test.core')


class MemoryContext:
    def __init__(self):
        self.config = {'generation_quality': 'balanced'}

    def get_config(self, key, default):
        return self.config.get(key, default)

    def set_config(self, key, value):
        self.config[key] = value


class PreferencesTests(unittest.TestCase):
    chat = 'local-first'
    other_chat = 'local-second'

    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.directory = storage.name
        self.context = MemoryContext()
        self.journal = core.Journal(self.directory)
        self.preferences = self.open_preferences()

    def open_preferences(self):
        return settings.Preferences(self.directory, self.context, self.journal, lambda: False)

    def test_chat_overrides_are_isolated(self):
        prefs = self.preferences
        self.assertEqual(prefs.effective(self.other_chat)['quality'], 'balanced')
        prefs.set(self.chat, {'quality': 'high'})
        self.assertEqual(prefs.effective(self.other_chat)['quality'], 'balanced')
        prefs.set(self.other_chat, {'quality': 'fast'})
        self.assertEqual(prefs.effective(self.chat)['quality'], 'high')
        self.assertEqual(prefs.effective(self.other_chat)['quality'], 'fast')

    def test_override_persists_when_reopened(self):
        expected = {**self.preferences.defaults(), 'resolution': 768, 'aspect_ratio': 'portrait'}
        self.preferences.set(self.chat, {'resolution': 768, 'aspect_ratio': 'portrait'})
        self.assertEqual(self.open_preferences().effective(self.chat), expected)

    def test_shared_defaults_preserve_chat_override(self):
        prefs = self.preferences
        prefs.set(self.chat, {'quality': 'high'})
        override = prefs.effective(self.chat)
        prefs.set(self.chat, {'quality': 'fast'}, scope='defaults')
        self.assertEqual(self.context.config['generation_quality'], 'fast')
        self.assertEqual(prefs.effective(self.other_chat)['quality'], 'fast')
        self.assertEqual(prefs.effective(self.chat), override)

    def test_reset_restores_current_defaults(self):
        prefs = self.preferences
        expected = {**prefs.defaults(), 'quality': 'fast', 'resolution': 768}
        prefs.set(self.chat, {'quality': 'high'})
        prefs.set(self.other_chat, {'quality': 'fast', 'resolution': 768}, scope='defaults')
        self.assertEqual(prefs.effective(self.chat)['quality'], 'high')
        self.assertEqual(prefs.reset(self.chat)['settings'], expected)
        self.assertEqual(self.open_preferences().effective(self.chat), expected)

    def test_invalid_settings_leave_saved_override_unchanged(self):
        prefs = self.preferences
        prefs.set(self.chat, {'quality': 'high', 'resolution': 768})
        saved = self.open_preferences().effective(self.chat)
        self.assertEqual(saved['quality'], 'high')
        self.assertEqual(saved['resolution'], 768)
        for invalid in ({'quality': 'fast', 'resolution': 700}, {'unknown_setting': True}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    prefs.set(self.chat, invalid)
                self.assertEqual(self.open_preferences().effective(self.chat), saved)

    def test_changing_chat_settings_revokes_saved_grant(self):
        prefs = self.preferences
        _, revision = self.journal.consent_state(self.chat)
        self.assertTrue(self.journal.grant_consent(self.chat, 'test-profile', revision))
        self.assertEqual(prefs.snapshot(self.chat)['consent'], 'granted')

        prefs.set(self.chat, {'quality': 'high'})

        self.assertEqual(prefs.effective(self.chat)['quality'], 'high')
        self.assertFalse(core.Journal(self.directory).consent_status(self.chat))
        self.assertEqual(prefs.snapshot(self.chat)['consent'], 'required')

    def test_canonical_session_normalizes_local_dm(self):
        wrapped = 'agent:main:local:dm:local-first'
        self.assertEqual(settings.canonical_session(wrapped), self.chat)
        self.assertEqual(settings.canonical_session(self.chat), self.chat)
        self.preferences.set(wrapped, {'quality': 'high'})
        self.assertEqual(self.preferences.effective(self.chat)['quality'], 'high')


if __name__ == '__main__':
    unittest.main()
