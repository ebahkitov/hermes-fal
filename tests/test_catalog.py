"""Geometry and capability contracts; no service or Hermes install required."""
import importlib
import json
from pathlib import Path
import sys
import types
import unittest

package = types.ModuleType('fal_catalog_test')
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
catalog = importlib.import_module('fal_catalog_test.catalog')


def legacy_settings(settings):
    return catalog.normalize_settings({'model':'fal-ai/flux-2/klein/9b',**settings})


def legacy_resolve(settings, requested=None):
    return catalog.resolve_settings({'model':'fal-ai/flux-2/klein/9b',**settings}, requested)


class CatalogTests(unittest.TestCase):
    def test_existing_ratio_values_and_dimensions_are_preserved(self):
        cases = [('square', 1024, (1024, 1024)), ('landscape', 1024, (1024, 688)),
                 ('portrait', 1024, (688, 1024)), ('landscape', 1152, (1152, 768)),
                 ('portrait', 1152, (768, 1152))]
        for ratio, resolution, expected in cases:
            settings = legacy_settings({'aspect_ratio': ratio, 'resolution': resolution})
            self.assertEqual(settings['aspect_ratio'], ratio)
            self.assertEqual(catalog.dimensions(settings), expected)
        labels = {row['value']: row['label'] for row in catalog.ASPECT_RATIOS}
        self.assertEqual({key: labels[key] for key in ('square', 'landscape', 'portrait')},
                         {'square': '1:1', 'landscape': '3:2', 'portrait': '2:3'})

    def test_new_ratio_pixel_results(self):
        expected = {'4:3': (1024, 768), '3:4': (768, 1024),
                    '16:9': (1024, 576), '9:16': (576, 1024),
                    '21:9': (1024, 432), '9:21': (432, 1024)}
        for ratio, pixels in expected.items():
            settings = legacy_settings({'resolution': 1024, 'aspect_ratio': ratio})
            self.assertEqual(catalog.dimensions(settings), pixels)
            self.assertTrue(all(size % 16 == 0 for size in pixels))

    def test_flux2_minimum_applies_to_both_computed_sides(self):
        for ratio in ('16:9', '9:16'):
            with self.assertRaisesRegex(ValueError, 'both_sides'):
                legacy_settings({'model': 'fal-ai/flux-2', 'resolution': 768, 'aspect_ratio': ratio})
            valid = legacy_settings({'model': 'fal-ai/flux-2', 'resolution': 1024, 'aspect_ratio': ratio})
            self.assertEqual(min(catalog.dimensions(valid)), 576)
        with self.assertRaisesRegex(ValueError, 'both_sides'):
            legacy_settings({'model': 'fal-ai/flux-2', 'resolution': 1152, 'aspect_ratio': '21:9'})

    def test_default_is_512_but_existing_integer_settings_are_retained(self):
        self.assertEqual(catalog.DEFAULT_SETTINGS['resolution'], 'auto')
        self.assertEqual(catalog.DEFAULT_SETTINGS['model'], 'google/nano-banana-3')
        for resolution in catalog.RESOLUTIONS:
            self.assertEqual(legacy_settings({'resolution': resolution})['resolution'], resolution)

    def test_native_string_presets_canonicalize_but_unknown_values_do_not(self):
        for resolution in catalog.RESOLUTIONS:
            settings = legacy_settings({'resolution': str(resolution)})
            self.assertEqual(settings['resolution'], resolution)
            self.assertIs(type(settings['resolution']), int)
        for invalid in ('0512', '512.0', '800', '4096', 'AUTO'):
            with self.assertRaises(ValueError):
                legacy_settings({'resolution': invalid})

    def test_auto_fallback_uses_minimum_valid_supported_size(self):
        effective, mode = legacy_resolve({'resolution': 'auto'})
        self.assertEqual((mode, effective['resolution']), ('auto', 512))
        effective, mode = legacy_resolve({'model': 'fal-ai/flux-2', 'resolution': 'auto', 'aspect_ratio': '21:9'})
        self.assertEqual((mode, effective['resolution'], catalog.dimensions(effective)), ('auto', 1536, (1536, 656)))

    def test_auto_accepts_supported_explicit_size_without_rounding_or_clamping(self):
        effective, mode = legacy_resolve({'resolution': 'auto', 'aspect_ratio': '16:9'}, 800)
        self.assertEqual((mode, effective['resolution']), ('auto', 800))
        self.assertEqual(catalog.dimensions(effective), (800, 448))
        for invalid in (True, 511, 700, 2049, 4096, 8192):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                legacy_resolve({'resolution': 'auto'}, invalid)

    def test_fixed_and_max_allow_only_matching_explicit_request(self):
        fixed, mode = legacy_resolve({'resolution': 768}, 768)
        self.assertEqual((fixed['resolution'], mode), (768, 768))
        maximum, mode = legacy_resolve({'resolution': 'max'}, 2048)
        self.assertEqual((maximum['resolution'], mode), (2048, 'max'))
        for saved, requested in ((768, 1024), ('max', 1536)):
            with self.assertRaisesRegex(ValueError, 'conflicts_with_saved_settings'):
                legacy_resolve({'resolution': saved}, requested)

    def test_auto_explicit_request_still_obeys_model_minimum(self):
        with self.assertRaisesRegex(ValueError, 'both_sides'):
            legacy_resolve({'model': 'fal-ai/flux-2', 'resolution': 'auto', 'aspect_ratio': '16:9'}, 800)

    def test_model_capabilities_have_only_valid_pairs_and_real_dimensions(self):
        rows = catalog.model_catalog()
        self.assertEqual(len(rows), 17)
        self.assertEqual(len({row['id'] for row in rows}), 17)
        rows = [row for row in rows if row['family']=='diffusion']
        for row in rows:
            self.assertEqual(row['max_images'], 4)
            self.assertEqual(row['supported_long_side_max'], 2048)
            ratios = {ratio['value'] for ratio in row['aspect_ratios']}
            self.assertEqual(ratios, set(row['image_sizes']))
            for ratio, sizes in row['image_sizes'].items():
                self.assertIn('auto', sizes)
                self.assertIn('max', sizes)
                for resolution, size in sizes.items():
                    value = resolution if resolution in ('auto', 'max') else int(resolution)
                    settings = legacy_settings({'model': row['id'], 'resolution': value, 'aspect_ratio': ratio})
                    self.assertEqual(size, dict(zip(('width', 'height'), catalog.dimensions(settings))))
        flux = next(row for row in rows if row['id'] == 'fal-ai/flux-2')
        self.assertEqual(set(flux['image_sizes']['21:9']), {'1536', '2048', 'auto', 'max'})
        self.assertNotIn('768', flux['image_sizes']['16:9'])
        self.assertEqual(json.loads(json.dumps(rows)), rows)

    def test_model_formats_are_enforced_without_substitution(self):
        restricted = {'fal-ai/flux/schnell', 'fal-ai/flux/dev', 'fal-ai/flux/krea', 'fal-ai/qwen-image','bytedance/seedream/v5/pro/text-to-image'}
        for row in catalog.model_catalog():
            self.assertIn('png', row['output_formats'])
            self.assertIn('jpeg', row['output_formats'])
            if row['id'] in restricted:
                self.assertNotIn('webp', row['output_formats'])
                with self.assertRaisesRegex(ValueError, 'unsupported_output_format'):
                    legacy_settings({'model': row['id'], 'output_format': 'webp'})
            else:
                self.assertEqual(legacy_settings({'model': row['id'], 'output_format': 'webp'})['output_format'], 'webp')

    def test_rpc_catalog_is_not_mutable_authoritative_state(self):
        first = catalog.model_catalog()
        first[0]['quality_steps']['fast'] = 999
        first[0]['output_formats'].clear()
        first[0]['aspect_ratios'][0]['label'] = 'changed'
        first[0]['image_sizes']['square']['512']['width'] = 1
        fresh = catalog.model_catalog()[0]
        self.assertEqual(fresh['quality_steps']['fast'], 4)
        self.assertIn('png', fresh['output_formats'])
        self.assertEqual(fresh['aspect_ratios'][0]['label'], '1:1')
        self.assertEqual(fresh['image_sizes']['square']['512']['width'], 512)


if __name__ == '__main__':
    unittest.main()
