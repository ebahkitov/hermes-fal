import io
import json
import unittest
from unittest.mock import patch
from test_core import core

pricing=__import__(core.__package__+'.pricing',fromlist=['input_estimate'])


def response(cost='0.04', quantity='10', status='complete', rate='0.004'):
    return {'currency':'USD','status':status,'items':[{'endpoint_id':'google/nano-banana-3',
        'status':status,'cost_subtotal':cost,'warnings':[],'error':None,
        'per_request':{'confidence':'approximate','components':[{'metric':'image',
          'quantity':quantity,'rate':rate,'billing_unit':{'kind':'unit','name':'token'},'dimensions':[]}]}}]}


class EstimateTests(unittest.TestCase):
    def quote(self, value):
        class Opener:
            def open(inner, request, timeout):
                self.assertEqual(request.full_url,'https://api.fal.ai/v1/models/pricing/estimate')
                self.assertEqual(request.method,'POST')
                self.assertEqual(json.loads(request.data)['items'][0]['endpoint_id'],'google/nano-banana-3')
                return io.BytesIO(json.dumps(value).encode())
        with patch.object(pricing.urllib.request,'build_opener',return_value=Opener()):
            return pricing.input_estimate('google/nano-banana-3','fixture-secret',{'prompt':'teapot'})

    def test_complete_estimate_has_explicit_planning_reserve(self):
        quote=self.quote(response())
        self.assertEqual(quote['estimated_usd'],.04)
        self.assertEqual(quote['planning_usd'],.08)
        self.assertNotIn('fixture-secret',json.dumps(quote))

    def test_partial_unknown_negative_and_nonfinite_quotes_fail_closed(self):
        for value in (response(status='partial'),response(cost='NaN'),response(cost='-0.01'),response(rate='Infinity')):
            with self.subTest(value=value), self.assertRaises(pricing.PreflightError):
                self.quote(value)

    def test_specific_errors_never_echo_provider_messages(self):
        for kind in ('invalid_input','not_supported','quantity_unavailable'):
            data=response(status='unavailable')
            data['items'][0]['error']={'type':kind,'message':'private'}
            with self.assertRaisesRegex(pricing.PreflightError,'^estimate_'+kind+'$'):
                self.quote(data)
        with self.assertRaisesRegex(pricing.PreflightError,'estimate_partial'):
            self.quote(response(status='partial'))

    def test_tariff_fingerprint_ignores_prompt_quantity_but_detects_rate_change(self):
        first=self.quote(response())
        other_prompt=self.quote(response(cost='.08',quantity='20'))
        new_tariff=self.quote(response(rate='.005'))
        self.assertEqual(first['tariff_signature'],other_prompt['tariff_signature'])
        self.assertNotEqual(first['tariff_signature'],new_tariff['tariff_signature'])


if __name__=='__main__': unittest.main()
