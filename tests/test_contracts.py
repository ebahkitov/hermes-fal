"""Remote schema metadata is data, never permission to execute unknown inputs."""
import copy
import importlib
from pathlib import Path
import sys
import types
import unittest
package=types.ModuleType('fal_contracts_test')
package.__path__=[str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__]=package
catalog=importlib.import_module(package.__name__+'.catalog')
contracts=importlib.import_module(package.__name__+'.contracts')
ENDPOINT='google/nano-banana-3'


def schema():
    contract=copy.deepcopy(catalog.MODEL_CONTRACTS[ENDPOINT])
    return dict(info=dict(title='Queue OpenAPI for '+ENDPOINT),components=dict(schemas={'NanoInput':contract}))


class ContractTests(unittest.TestCase):
    def test_every_enabled_and_legacy_endpoint_has_reviewed_baseline(self):
        for row in catalog.MODEL_CATALOG:
            for endpoint in (row['id'],row.get('edit_endpoint')):
                if endpoint:
                    self.assertIn(endpoint,catalog.MODEL_CONTRACTS)
                    self.assertIn('prompt',catalog.MODEL_CONTRACTS[endpoint]['required'])

    def test_verified_properties_roundtrip_and_ignore_unknown_fields(self):
        raw=schema()
        raw['components']['schemas']['NanoInput']['properties']['new_unsafe_field']={'type':'string','enum':['unsafe']}
        validated=contracts.validate_contract(ENDPOINT,raw)
        self.assertNotIn('new_unsafe_field',validated['properties'])
        self.assertIn('8K',validated['properties']['resolution']['enum'])
        self.assertEqual(validated['properties']['safety_tolerance']['enum'][0],'1')

    def test_no_arbitrary_endpoint_or_schema_identity(self):
        with self.assertRaisesRegex(ValueError,'unsupported_contract_endpoint'):
            contracts.validate_contract('other/model',schema())
        raw=schema();raw['info']['title']='Queue OpenAPI for other/model'
        with self.assertRaisesRegex(ValueError,'endpoint_mismatch'):
            contracts.validate_contract(ENDPOINT,raw)

    def test_new_required_input_and_safety_changes_fail_closed(self):
        raw=schema();raw['components']['schemas']['NanoInput']['required'].append('unknown_field')
        with self.assertRaisesRegex(ValueError,'requires_unsupported'):
            contracts.validate_contract(ENDPOINT,raw)
        raw=schema();raw['components']['schemas']['NanoInput']['properties']['safety_tolerance']['enum']=['4','6']
        with self.assertRaisesRegex(ValueError,'safety_changed'):
            contracts.validate_contract(ENDPOINT,raw)

    def test_new_enum_can_be_seen_as_metadata_but_is_not_supported(self):
        raw=schema();raw['components']['schemas']['NanoInput']['properties']['resolution']['enum'].append('32K')
        validated=contracts.validate_contract(ENDPOINT,raw)
        self.assertIn('32K',validated['properties']['resolution']['enum'])
        self.assertNotIn('32K',contracts.supported_contract_options(ENDPOINT,validated)['properties']['resolution']['enum'])
        self.assertNotIn('32K',catalog.MODEL_CONTRACTS[ENDPOINT]['properties']['resolution']['enum'])

    def test_nano_pro_const_thinking_is_an_exact_single_option(self):
        endpoint='fal-ai/nano-banana-pro'
        baseline=catalog.MODEL_CONTRACTS[endpoint]
        self.assertEqual(baseline['properties']['thinking_level']['enum'],['high'])
        input_schema=copy.deepcopy(baseline)
        input_schema['properties']['thinking_level']={'anyOf':[{'type':'string','const':'high'},{'type':'null'}]}
        raw=dict(info=dict(title='Queue OpenAPI for '+endpoint),components=dict(schemas={'NanoProInput':input_schema}))
        result=contracts.validate_contract(endpoint,raw)
        self.assertEqual(result['properties']['thinking_level']['enum'],['high'])
        self.assertEqual(contracts.supported_contract_options(endpoint,result)['properties']['thinking_level']['enum'],['high'])

    def test_malformed_enums_and_bounds_rejected(self):
        for prop,value in [('resolution',{'enum':['8K',{}]}),('num_images',{'maximum':True}),('num_images',{'maximum':-1})]:
            raw=schema();raw['components']['schemas']['NanoInput']['properties'][prop]=value
            with self.assertRaisesRegex(ValueError,'invalid_contract'):
                contracts.validate_contract(ENDPOINT,raw)


if __name__=='__main__':unittest.main()
