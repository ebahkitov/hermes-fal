"""Pure model-bound payload tests; no account, HTTP or inference."""
import importlib
from pathlib import Path
import sys
import types
import unittest

package = types.ModuleType('fal_multimodal_test')
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
catalog = importlib.import_module(package.__name__+'.catalog')
prepare = importlib.import_module(package.__name__+'.multimodal').prepare_generation
IMAGE = 'data:image/png;base64,dGVzdA=='
PRIMARY = ['google/nano-banana-3','openai/gpt-image-2.6/sunburst/text-to-image',
           'openai/gpt-image-2.6/flare/text-to-image','bytedance/seedream/v5/pro/text-to-image','fal-ai/flux-2/klein/9b']


class MultimodalTests(unittest.TestCase):
    def test_primary_models_have_paired_edit_endpoints_and_pure_generation(self):
        self.assertEqual({row['id'] for row in catalog.MODEL_CATALOG if row.get('primary')},set(PRIMARY))
        for model in PRIMARY:
            with self.subTest(model=model):
                request = prepare({'model':model},'blue teapot')
                self.assertEqual(request['model'],model)
                self.assertNotIn('image_urls',request['payload'])
                edited = prepare({'model':model},'make it blue',[IMAGE])
                self.assertEqual(edited['model'],catalog.MODEL_BY_ID[model]['edit_endpoint'])
                self.assertEqual(edited['payload']['image_urls'],[IMAGE])

    def test_safety_is_fixed_per_family_and_steps_only_for_diffusion(self):
        for model in PRIMARY:
            for quality in ('fast','balanced','high'):
                request = prepare({'model':model,'quality':quality},'blue teapot',[IMAGE])
                payload = request['payload']
                if model=='google/nano-banana-3':
                    self.assertEqual(payload['safety_tolerance'],'1')
                    self.assertIs(payload['limit_generations'],True)
                    self.assertEqual(payload['thinking_level'],dict(fast='minimal',balanced='medium',high='high')[quality])
                    self.assertNotIn('enable_safety_checker',payload)
                else:
                    self.assertIs(payload['enable_safety_checker'],True)
                self.assertEqual(request['requires_nsfw_flags'],model.startswith('fal-ai/flux-2'))
                self.assertEqual('num_inference_steps' in payload,model.startswith('fal-ai/flux-2'))

    def test_reference_limits_reject_without_truncating(self):
        for model in PRIMARY:
            limit = catalog.MODEL_BY_ID[model]['max_reference_images']
            images = [IMAGE]*limit
            self.assertEqual(len(prepare({'model':model},'blue teapot',images)['payload']['image_urls']),limit)
            with self.assertRaisesRegex(ValueError,'too_many_reference_images'):
                prepare({'model':model},'blue teapot',images+[IMAGE])

    def test_only_nano3_and_gpt_accept_png_mask_and_base_required(self):
        for model in PRIMARY:
            if catalog.MODEL_BY_ID[model]['supports_mask']:
                self.assertEqual(prepare({'model':model},'blue teapot',[IMAGE],IMAGE)['payload']['mask_url'],IMAGE)
            else:
                with self.assertRaisesRegex(ValueError,'does_not_support_mask'):
                    prepare({'model':model},'blue teapot',[IMAGE],IMAGE)
            with self.assertRaisesRegex(ValueError,'mask_requires_reference_image'):
                prepare({'model':model},'blue teapot',mask=IMAGE)
        with self.assertRaisesRegex(ValueError,'mask_must_be_png'):
            prepare({'model':PRIMARY[0]},'blue teapot',[IMAGE],'data:image/jpeg;base64,dGVzdA==')

    def test_boundary_does_not_read_paths_or_fetch_remote_sources(self):
        for source in ('file.png','https://example.test/a.png','data:text/plain;base64,dGVzdA==','data:image/png;base64,'):
            with self.assertRaisesRegex(ValueError,'resolved_image_data_uri_required'):
                prepare({'model':PRIMARY[0]},'blue teapot',[source])

    def test_native_tiers_preserve_area_semantics_without_fake_dimensions(self):
        for resolution in (1024,2048,4096,8192):
            request = prepare({'model':PRIMARY[0],'resolution':resolution,'aspect_ratio':'16:9'},'blue teapot')
            self.assertEqual(request['payload']['resolution'],str(resolution//1024)+'K')
            self.assertEqual(request['payload']['aspect_ratio'],'16:9')
            self.assertEqual((request['width'],request['height']),(None,None))
            self.assertNotIn('image_size',request['payload'])
        for invalid in (512,768):
            with self.assertRaises(ValueError):
                prepare({'model':PRIMARY[0],'resolution':invalid},'blue teapot')
        nano = next(row for row in catalog.model_catalog() if row['id']==PRIMARY[0])
        self.assertEqual(nano['image_sizes']['16:9']['8192']['width'],None)
        self.assertIn('по площади',nano['image_sizes']['16:9']['8192']['label'])
        self.assertNotIn('9:21',nano['image_sizes'])
        self.assertIn('8:1',nano['image_sizes'])

    def test_auto_and_max_resolve_native_tier_and_reject_conflicts(self):
        self.assertEqual(prepare({},'blue teapot')['payload']['resolution'],'1K')
        self.assertEqual(prepare({'resolution':'max'},'blue teapot')['payload']['resolution'],'8K')
        self.assertEqual(prepare({'resolution':'auto'},'blue teapot',requested_resolution=8192)['payload']['resolution'],'8K')
        with self.assertRaisesRegex(ValueError,'conflicts'):
            prepare({'resolution':1024},'blue teapot',requested_resolution=2048)

    def test_actual_service_geometry_minima_filter_catalog_and_prepare(self):
        gpt = PRIMARY[1]
        seed = PRIMARY[3]
        self.assertEqual(prepare({'model':gpt},'blue teapot')['width'],1024)
        self.assertEqual(prepare({'model':gpt,'aspect_ratio':'16:9'},'blue teapot')['width'],1152)
        self.assertEqual(prepare({'model':seed,'aspect_ratio':'16:9'},'blue teapot')['width'],1536)
        with self.assertRaisesRegex(ValueError,'pixel_area'):
            prepare({'model':gpt,'resolution':1024,'aspect_ratio':'16:9'},'blue teapot')
        for row in catalog.model_catalog():
            for ratio,sizes in row['image_sizes'].items():
                for resolution,size in sizes.items():
                    request=prepare({'model':row['id'],'aspect_ratio':ratio,'resolution':resolution},'blue teapot')
                    self.assertEqual((request['width'],request['height']),(size['width'],size['height']))

    def test_legacy_saved_profiles_keep_exact_values_and_limit(self):
        settings=dict(model='fal-ai/flux-2/klein/9b',quality='balanced',resolution=1152,aspect_ratio='landscape',num_images=2,output_format='webp',max_estimate_usd=.02)
        request=prepare(settings,'blue teapot')
        self.assertEqual(request['settings'],settings)
        self.assertEqual(request['payload']['image_size'],dict(width=1152,height=768))
        self.assertEqual(request['steps'],6)
        self.assertEqual(request['payload']['num_images'],2)

    def test_all_gpt_versions_expose_only_verified_quality_and_reasoning(self):
        rows=[row for row in catalog.MODEL_CATALOG if row['family']=='gpt']
        self.assertEqual(len(rows),5)
        for row in rows:
            qualities=[option['value'] for option in row['quality_options']]
            self.assertIn('auto',qualities)
            self.assertEqual('max' in qualities,row['version']!='2.0')
            for quality in qualities:
                request=prepare({'model':row['id'],'quality':quality},'blue teapot',[IMAGE],IMAGE)
                self.assertEqual(request['payload']['quality'],quality)
                self.assertEqual('reasoning_effort' in request['payload'],row['version']=='2.6')
            self.assertEqual(prepare({'model':row['id'],'quality':'fast'},'blue teapot')['payload']['quality'],'low')
            self.assertEqual(prepare({'model':row['id'],'quality':'balanced'},'blue teapot')['payload']['quality'],'medium')
        with self.assertRaisesRegex(ValueError,'unsupported_quality'):
            prepare({'model':'openai/gpt-image-2','quality':'max'},'blue teapot')

    def test_nano_pro_has_one_real_quality_and_verified_edit_contract(self):
        model='fal-ai/nano-banana-pro'
        row=next(row for row in catalog.model_catalog() if row['id']==model)
        self.assertEqual((row['family_label'],row['version']),('Nano Banana','Pro'))
        self.assertEqual(row['quality_options'],[{'value':'high','label':'Стандартное'}])
        self.assertEqual(set(row['image_sizes']['square']),{'1024','2048','4096','auto','max'})
        self.assertFalse(row['supports_mask'])
        self.assertFalse(row['primary'])
        for quality in ('fast','high'):
            request=prepare({'model':model,'quality':quality},'blue teapot',[IMAGE]*4)
            self.assertEqual(request['model'],model+'/edit')
            self.assertEqual(request['settings']['quality'],'high')
            self.assertEqual(request['payload']['thinking_level'],'high')
            self.assertEqual(request['payload']['safety_tolerance'],'1')
            self.assertIs(request['payload']['limit_generations'],True)
            self.assertEqual(len(request['payload']['image_urls']),4)
            self.assertEqual((request['width'],request['height']),(None,None))
        self.assertEqual(prepare({'model':model},'blue teapot')['model'],model)
        with self.assertRaisesRegex(ValueError,'unsupported_quality'):
            prepare({'model':model,'quality':'balanced'},'blue teapot')
        for resolution in (512,8192):
            with self.assertRaises(ValueError):
                prepare({'model':model,'resolution':resolution},'blue teapot')
        with self.assertRaisesRegex(ValueError,'too_many_reference_images'):
            prepare({'model':model},'blue teapot',[IMAGE]*5)
        with self.assertRaisesRegex(ValueError,'does_not_support_mask'):
            prepare({'model':model},'blue teapot',[IMAGE],IMAGE)

    def test_nano2_is_secondary_and_uses_only_supported_thinking(self):
        request=prepare({'model':'fal-ai/nano-banana-2','resolution':512,'quality':'balanced'},'blue teapot',[IMAGE])
        self.assertEqual(request['payload']['resolution'],'0.5K')
        self.assertEqual(request['payload']['thinking_level'],'minimal')
        self.assertFalse(catalog.MODEL_BY_ID['fal-ai/nano-banana-2']['primary'])


if __name__=='__main__':
    unittest.main()
