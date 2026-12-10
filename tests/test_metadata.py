import unittest
from test_core import core
metadata=__import__(core.__package__+'.metadata',fromlist=['live_controls'])


class LiveControlsTests(unittest.TestCase):
    def test_api_narrows_options_without_mutating_reviewed_catalog(self):
        original=[{'id':'model/a','family':'gpt','output_formats':['png','webp'],'max_images':4,
                   'quality_options':[{'value':'low'},{'value':'high'}], 'aspect_ratios':[]}]
        remote={'models':[{'id':'model/a','provider_options':{'generate':{'properties':{
            'quality':{'enum':['low','future_unknown']},'output_format':{'enum':['png']},'num_images':{'maximum':2}}}}}]}
        live=metadata.live_controls(original,remote)[0]
        self.assertEqual(live['quality_options'],[{'value':'low'}])
        self.assertEqual(live['output_formats'],['png'])
        self.assertEqual(live['max_images'],2)
        self.assertEqual(original[0]['max_images'],4)
        self.assertEqual(original[0]['output_formats'],['png','webp'])


if __name__=='__main__': unittest.main()
