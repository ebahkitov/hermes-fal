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
pricing.input_estimate = unexpected_preflight
pricing.PreflightError = type('PreflightError', (Exception,), {})
sys.modules[pricing.__name__] = pricing
core = importlib.import_module('fal_preferences_test.core')


class MemoryContext:
    def __init__(self):
        self.config = {'generation_quality': 'balanced', 'generation_model':'fal-ai/flux-2/klein/9b'}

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

    def failing_native_writes(self, failures):
        """Simulate failures before/after writes; no actual Hermes profile."""
        native=self.context.set_config
        calls=[]
        def write(key,value):
            calls.append((key,value))
            if len(calls) in failures:
                raise OSError('fixture native config unavailable')
            native(key,value)
        self.context.set_config=write
        return calls,native

    def test_second_default_write_failure_restores_valid_model_resolution_pair(self):
        prefs=self.preferences
        self.context.config['generation_resolution']=512
        baseline=prefs.defaults()
        prefs.set(self.chat,{'quality':'high'})
        override=prefs.effective(self.chat)
        calls,_=self.failing_native_writes({2})
        with self.assertRaises(ValueError):
            prefs.set(self.other_chat,{'model':'google/nano-banana-3','resolution':1024},scope='defaults')
        self.assertEqual(prefs.defaults(),baseline)
        self.assertEqual(settings.normalize_settings({key:self.context.get_config('generation_'+key,value)
            for key,value in settings.DEFAULT_SETTINGS.items()}),baseline)
        self.assertEqual(prefs.effective(self.chat),override)
        self.assertFalse(prefs.snapshot(self.other_chat).get('recovery_warning'))
        self.assertGreaterEqual(len(calls),3)

    def test_failed_rollback_uses_durable_baseline_until_successful_retry(self):
        prefs=self.preferences
        self.context.config['generation_resolution']=512
        baseline=prefs.defaults()
        prefs.set(self.chat,{'quality':'high'})
        override=prefs.effective(self.chat)
        _,native=self.failing_native_writes({2,3,4})
        with self.assertRaises(ValueError):
            prefs.set(self.other_chat,{'model':'google/nano-banana-3','resolution':1024},scope='defaults')
        reopened=self.open_preferences()
        self.assertEqual(reopened.defaults(),baseline)
        self.assertEqual(reopened.effective('local-new'),baseline)
        self.assertTrue(reopened.snapshot(self.other_chat)['recovery_warning'])
        self.assertEqual(reopened.effective(self.chat),override)
        self.context.set_config=native
        expected={**baseline,'model':'google/nano-banana-3','resolution':1024}
        result=reopened.set(self.other_chat,{'model':'google/nano-banana-3','resolution':1024},scope='defaults')
        self.assertEqual(result['defaults'],expected)
        self.assertFalse(result.get('recovery_warning'))
        self.assertEqual(self.open_preferences().effective('local-new'),expected)
        self.assertEqual(reopened.effective(self.chat),override)

    def test_reset_during_recovery_uses_baseline_and_same_baseline_retry_repairs_native(self):
        prefs=self.preferences
        self.context.config['generation_resolution']=512
        baseline=prefs.defaults()
        prefs.set(self.chat,{'quality':'high'})
        _,native=self.failing_native_writes({2,3,4})
        with self.assertRaises(ValueError):
            prefs.set(self.other_chat,{'model':'google/nano-banana-3','resolution':1024},scope='defaults')
        result=self.open_preferences().reset(self.chat)
        self.assertEqual(result['settings'],baseline)
        self.assertTrue(result['recovery_warning'])
        self.context.set_config=native
        result=prefs.set(self.other_chat,{},scope='defaults')
        self.assertEqual(result['defaults'],baseline)
        self.assertFalse(result.get('recovery_warning'))
        self.assertEqual(self.context.config['generation_model'],baseline['model'])
        self.assertEqual(self.open_preferences().defaults(),baseline)

    def test_write_then_raise_rolls_back_failing_field_and_preserves_foreign_config(self):
        prefs=self.preferences
        self.context.config.update(generation_resolution=512,foreign_manual_setting={'keep':'exact'})
        baseline=prefs.defaults()
        original=self.context.set_config
        calls=[]
        def write_then_raise(key,value):
            calls.append((key,value))
            original(key,value)
            if len(calls)==2:
                raise OSError('fixture write completed before failure')
        self.context.set_config=write_then_raise
        with self.assertRaises(ValueError):
            prefs.set(self.chat,{'model':'google/nano-banana-3','resolution':1024},scope='defaults')
        self.assertEqual(prefs.defaults(),baseline)
        self.assertEqual(self.context.config['generation_model'],baseline['model'])
        self.assertEqual(self.context.config['generation_resolution'],512)
        self.assertEqual(self.context.config['foreign_manual_setting'],{'keep':'exact'})
        self.assertEqual({key for key,value in calls},{'generation_model','generation_resolution'})
        self.assertFalse(prefs.snapshot(self.chat).get('recovery_warning'))

    def test_canonical_session_normalizes_local_dm(self):
        wrapped = 'agent:main:local:dm:local-first'
        self.assertEqual(settings.canonical_session(wrapped), self.chat)
        self.assertEqual(settings.canonical_session(self.chat), self.chat)
        self.preferences.set(wrapped, {'quality': 'high'})
        self.assertEqual(self.preferences.effective(self.chat)['quality'], 'high')

    def test_ratio_and_resolution_mode_persist_and_revoke_only_changed_chat(self):
        prefs = self.preferences
        for sid in (self.chat, self.other_chat):
            _, revision = self.journal.consent_state(sid)
            self.journal.grant_consent(sid, 'saved-profile', revision)
        prefs.set(self.chat, {'aspect_ratio': '21:9', 'resolution': 'auto'})
        reopened = self.open_preferences()
        self.assertEqual(reopened.effective(self.chat)['aspect_ratio'], '21:9')
        self.assertEqual(reopened.effective(self.chat)['resolution'], 'auto')
        self.assertFalse(self.journal.consent_status(self.chat))
        self.assertTrue(self.journal.consent_status(self.other_chat))

    def test_invalid_ratio_size_preserves_existing_settings_and_grant(self):
        prefs = self.preferences
        prefs.set(self.chat, {'model': 'fal-ai/flux-2', 'resolution': 1024, 'aspect_ratio': '16:9'})
        saved = prefs.effective(self.chat)
        _, revision = self.journal.consent_state(self.chat)
        self.journal.grant_consent(self.chat, 'saved-profile', revision)
        with self.assertRaises(ValueError):
            prefs.set(self.chat, {'resolution': 768})
        self.assertEqual(self.open_preferences().effective(self.chat), saved)
        self.assertTrue(self.journal.consent_status(self.chat))

    def test_snapshot_catalog_and_legacy_settings_are_consistent(self):
        prefs = self.preferences
        prefs.set(self.chat, {'resolution': 1152, 'aspect_ratio': 'landscape'})
        snapshot = self.open_preferences().snapshot(self.chat)
        self.assertEqual(snapshot['settings']['resolution'], 1152)
        self.assertEqual(snapshot['settings']['aspect_ratio'], 'landscape')
        model = next(row for row in snapshot['catalog'] if row['id'] == snapshot['settings']['model'])
        self.assertEqual(model['image_sizes']['landscape']['1152'], {'width': 1152, 'height': 768})
        self.assertEqual(model['max_images'], 4)


if __name__ == '__main__':
    unittest.main()
