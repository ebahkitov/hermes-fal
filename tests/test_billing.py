"""Separate-credential, exact-request billed costs. Mocked HTTP only."""
from decimal import Decimal
import importlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse

package = types.ModuleType('fal_billing_test')
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
billing = importlib.import_module('fal_billing_test.billing')
KEY = 'billing-fixture-secret-not-real'
START, END = '2026-12-10T00:00:00Z', '2026-12-11T00:00:00Z'


def event(request_id, cost, *, nanos=None, stamp='2026-12-10T12:00:00Z'):
    row = {'request_id':request_id,'endpoint_id':'google/nano-banana-3','timestamp':stamp,
           'cost_total':cost,'quantity':1,'unit':'units','unit_price':cost,
           'cost_subtotal':cost,'cost_discount':0,'auth_method':'must-not-output',
           'auth_method_structured':{'api_key_id':'must-not-output'},'private_header':KEY}
    if nanos is not None:
        row['cost_estimate_nano_usd'] = nanos
    return row


def page(events, *, more=False, cursor=None):
    return {'billing_events':events,'has_more':more,'next_cursor':cursor}


class BalanceTests(unittest.TestCase):
    def test_credit_balance_is_not_cost(self):
        for value,want in [(0,'0'),(Decimal('0.075'),'0.075'),(None,None),(True,None)]:
            with patch.object(billing,'_read_json',return_value={'credits':{'current_balance':value,'currency':'USD'}}) as read:
                result=billing.balance(KEY)
                self.assertEqual(result.get('balance_usd'),want)
                read.assert_called_once_with({'expand':'credits'},KEY,account=True)
        self.assertEqual(billing.balance('')['status'],'not_configured')
        with patch.object(billing,'_read_json',side_effect=billing._BillingFailure('permission_denied')):
            self.assertEqual(billing.balance(KEY),{'status':'permission_denied'})


class FetchFixture:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def __call__(self, params, key):
        self.calls.append((dict(params),key))
        result = self.pages.pop(0)
        if isinstance(result,Exception):
            raise result
        return result


class BillingTests(unittest.TestCase):
    def test_missing_key_is_not_configured_and_never_uses_another_key(self):
        fetch = FetchFixture([])
        result = billing.BillingClient('',fetch=fetch).read(['request-a'],START,END)
        self.assertEqual(result['status'],'not_configured')
        self.assertIsNone(result['cost_total'])
        self.assertEqual(fetch.calls,[])

    def test_exact_request_filter_and_safe_decimal_sum(self):
        fetch = FetchFixture([page([event('request-a',0.1,nanos=100000000),
                                    event('request-b',0.2,nanos=200000000)])])
        result = billing.BillingClient(KEY,fetch=fetch).read(['request-a','request-b'],START,END)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['cost_total'],'0.3')
        self.assertEqual(result['known_cost_total'],'0.3')
        self.assertEqual(result['matched_count'],2)
        self.assertEqual(result['missing_request_ids'],[])
        self.assertEqual(fetch.calls[0][0],{'request_id':['request-a','request-b'],
            'start':START,'end':END,'source':'billed','limit':100})
        self.assertEqual(fetch.calls[0][1],KEY)
        self.assertNotIn(KEY,json.dumps(result))
        self.assertNotIn('auth_method',json.dumps(result))
        self.assertNotIn('must-not-output',json.dumps(result))

    def test_empty_feed_means_not_yet_rated_not_zero(self):
        result = billing.BillingClient(KEY,fetch=FetchFixture([page([])])).read(['request-a'],START,END)
        self.assertEqual(result['status'],'not_yet_rated')
        self.assertIsNone(result['cost_total'])
        self.assertIsNone(result['known_cost_total'])
        self.assertEqual(result['missing_request_ids'],['request-a'])

    def test_explicit_billed_zero_is_distinct_from_missing_data(self):
        result = billing.BillingClient(KEY,fetch=FetchFixture([page([event('request-a',0,nanos=0)])])).read(['request-a'],START,END)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['cost_total'],'0')

    def test_only_some_ids_rated_is_partial_not_a_complete_total(self):
        result = billing.BillingClient(KEY,fetch=FetchFixture([page([event('request-a','0.01')])])).read(['request-a','request-b'],START,END)
        self.assertEqual(result['status'],'partial')
        self.assertIsNone(result['cost_total'])
        self.assertEqual(result['known_cost_total'],'0.01')
        self.assertEqual(result['missing_request_ids'],['request-b'])

    def test_unrelated_records_never_leak_or_enter_cost_and_stop_pagination(self):
        fetch = FetchFixture([page([event('request-a','0.01'),event('other-account-job',999)],more=True,cursor='page-2')])
        result = billing.BillingClient(KEY,fetch=fetch).read(['request-a'],START,END)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['error'],'response_filter_mismatch')
        self.assertEqual(result['known_cost_total'],'0.01')
        self.assertNotIn('other-account-job',json.dumps(result))
        self.assertEqual(len(fetch.calls),1)

    def test_pagination_keeps_filters_and_deduplicates_an_overlapping_event(self):
        first = event('request-a','0.01')
        fetch = FetchFixture([page([first],more=True,cursor='page-2'),page([first,event('request-b','0.02')])])
        result = billing.BillingClient(KEY,fetch=fetch).read(['request-a','request-b'],START,END)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['cost_total'],'0.03')
        self.assertFalse(result['has_more'])
        self.assertEqual(len(result['events']),2)
        self.assertEqual(fetch.calls[1][0],{**fetch.calls[0][0],'cursor':'page-2'})

    def test_distinct_billing_records_for_one_request_are_aggregated(self):
        rows = [event('request-a','0.01'),event('request-a','0.02',stamp='2026-12-10T12:00:01Z')]
        result = billing.BillingClient(KEY,fetch=FetchFixture([page(rows)])).read(['request-a'],START,END)
        self.assertEqual(result['cost_total'],'0.03')
        self.assertEqual(len(result['events']),1)
        self.assertEqual(result['events'][0]['cost_total'],'0.03')

    def test_page_limit_preserves_known_cost_without_claiming_completeness(self):
        fetch = FetchFixture([page([event('request-a','0.01')],more=True,cursor='p2'),
                              page([event('request-b','0.02')],more=True,cursor='p3')])
        result = billing.BillingClient(KEY,fetch=fetch,max_pages=2).read(['request-a','request-b'],START,END)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['error'],'billing_page_limit')
        self.assertIsNone(result['cost_total'])
        self.assertEqual(result['known_cost_total'],'0.03')
        self.assertTrue(result['has_more'])
        self.assertEqual(len(fetch.calls),2)

    def test_repeated_or_malicious_cursor_is_rejected(self):
        for cursors in (('same','same'),('ok',KEY)):
            with self.subTest(cursors=cursors):
                fetch = FetchFixture([page([],more=True,cursor=cursors[0]),page([],more=True,cursor=cursors[1])])
                result = billing.BillingClient(KEY,fetch=fetch).read(['request-a'],START,END)
                self.assertEqual(result['status'],'invalid_response')
                self.assertNotIn(KEY,json.dumps(result))

    def test_invalid_ids_dates_and_newline_key_do_not_reach_network(self):
        fetch = FetchFixture([])
        client = billing.BillingClient(KEY,fetch=fetch)
        for ids,start,end in (([],START,END),(['request-a']*51,START,END),
                              (['request-a\nheader'],START,END),([True],START,END),
                              (['request-a'],END,START),(['request-a'],START,START),
                              (['request-a'],'2026-01-01',END),
                              (['request-a'],'2026-12-10T00:00:00',END)):
            with self.subTest(ids=ids,start=start,end=end):
                self.assertEqual(client.read(ids,start,end)['status'],'invalid_request')
        result = billing.BillingClient('first\nsecond',fetch=fetch).read(['request-a'],START,END)
        self.assertEqual(result['status'],'invalid_configuration')
        self.assertEqual(fetch.calls,[])

    def test_duplicate_requested_ids_are_counted_once_and_dates_normalize_to_utc(self):
        fetch = FetchFixture([page([event('request-a','0.01')])])
        result = billing.BillingClient(KEY,fetch=fetch).read(['request-a','request-a'],
            '2026-12-10T03:00:00+03:00','2026-12-11')
        self.assertEqual(result['requested_count'],1)
        self.assertEqual(result['cost_total'],'0.01')
        self.assertEqual(fetch.calls[0][0]['start'],START)
        self.assertEqual(fetch.calls[0][0]['end'],END)

    def test_cost_validation_rejects_missing_negative_nonfinite_or_inconsistent_values(self):
        rows = [event('request-a',value) for value in (None,True,-1,'NaN','Infinity','not-money')]
        rows.append(event('request-a','0.1',nanos=900000000))
        rows.append(event('request-a','0.1',nanos=Decimal('100000000.5')))
        for row in rows:
            with self.subTest(cost=row['cost_total']):
                result = billing.BillingClient(KEY,fetch=FetchFixture([page([row])])).read(['request-a'],START,END)
                self.assertEqual(result['status'],'invalid_response')
                self.assertIsNone(result['cost_total'])

    def test_integer_nano_usd_is_the_precision_preserving_billed_amount(self):
        row = event('request-a',0.03301699999999999,nanos=33017000)
        result = billing.BillingClient(KEY,fetch=FetchFixture([page([row])])).read(['request-a'],START,END)
        self.assertEqual(result['cost_total'],'0.033017')

    def test_decimal_aggregation_does_not_drop_small_valid_line_items(self):
        rows = [event('request-a','0.1'),event('request-b',Decimal('1e-40'))]
        result = billing.BillingClient(KEY,fetch=FetchFixture([page(rows)])).read(['request-a','request-b'],START,END)
        self.assertEqual(Decimal(result['cost_total']),Decimal('0.1000000000000000000000000000000000000001'))

    def test_records_outside_requested_interval_are_not_counted(self):
        row = event('request-a','0.1',stamp='2026-12-09T12:00:00Z')
        result = billing.BillingClient(KEY,fetch=FetchFixture([page([row])])).read(['request-a'],START,END)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['error'],'response_filter_mismatch')
        self.assertIsNone(result['known_cost_total'])

    def test_malformed_provider_data_and_transport_failures_are_safe(self):
        data = ({}, {'billing_events':[],'has_more':'yes'},page([{'request_id':[]}]),page([None]))
        for response in data:
            with self.subTest(response=response):
                result = billing.BillingClient(KEY,fetch=FetchFixture([response])).read(['request-a'],START,END)
                self.assertEqual(result['status'],'invalid_response')
                self.assertNotIn(KEY,json.dumps(result))
        result = billing.BillingClient(KEY,fetch=FetchFixture([RuntimeError(KEY)])).read(['request-a'],START,END)
        self.assertEqual(result['status'],'unavailable')
        self.assertNotIn(KEY,json.dumps(result))

    def test_fixed_get_transport_uses_repeated_ids_without_sensitive_response_fields(self):
        calls = []
        class Opener:
            def open(self, request, timeout):
                calls.append(request)
                return io.BytesIO(json.dumps(page([event('request-a',0.1),event('request-b',0.2)])).encode())
        with patch.object(billing.urllib.request,'build_opener',return_value=Opener()):
            result = billing.BillingClient(KEY).read(['request-a','request-b'],START,END)
        self.assertEqual(result['cost_total'],'0.3')
        request = calls[0]
        parsed = urllib.parse.urlsplit(request.full_url)
        self.assertEqual((parsed.scheme,parsed.netloc,parsed.path),('https','api.fal.ai','/v1/models/billing-events'))
        self.assertEqual(urllib.parse.parse_qs(parsed.query)['request_id'],['request-a','request-b'])
        self.assertEqual(urllib.parse.parse_qs(parsed.query)['source'],['billed'])
        self.assertNotIn('expand',urllib.parse.parse_qs(parsed.query))
        self.assertEqual(request.get_method(),'GET')
        self.assertIsNone(request.data)
        self.assertNotIn(KEY,request.full_url)
        self.assertEqual(request.get_header('Authorization'),'Key '+KEY)
        self.assertIsNone(billing.NoRedirect().redirect_request(None,None,302,'found',{},'https://evil.invalid'))

    def test_permission_and_auth_http_errors_never_expose_body_or_expand_privileges(self):
        for code,status in ((403,'permission_denied'),(401,'authentication_failed'),(429,'rate_limited'),(500,'unavailable'),(302,'unavailable')):
            class Opener:
                def open(self,request,timeout):
                    raise urllib.error.HTTPError(request.full_url,code,'hidden',{},io.BytesIO(KEY.encode()))
            with self.subTest(code=code),patch.object(billing.urllib.request,'build_opener',return_value=Opener()):
                result = billing.BillingClient(KEY).read(['request-a'],START,END)
                self.assertEqual(result['status'],status)
                self.assertEqual(result['http_status'],code)
                self.assertIsNone(result['cost_total'])
                self.assertNotIn(KEY,json.dumps(result))

    def test_invalid_or_oversized_http_response_is_not_a_zero_cost(self):
        for raw in (b'not-json',b'[]',b'x'*(billing.MAX_RESPONSE_BYTES+1)):
            class Opener:
                def open(self,request,timeout):
                    return io.BytesIO(raw)
            with self.subTest(length=len(raw)),patch.object(billing.urllib.request,'build_opener',return_value=Opener()):
                result = billing.BillingClient(KEY).read(['request-a'],START,END)
                self.assertEqual(result['status'],'invalid_response')
                self.assertIsNone(result['cost_total'])


if __name__ == '__main__':
    unittest.main()
