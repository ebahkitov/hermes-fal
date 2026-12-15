"""Read billed costs for explicitly selected request IDs. Never submits inference.

This client accepts a separate user-configured billing credential. It neither
changes key permissions nor falls back to another credential or account.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
import json
import re
import urllib.error
import urllib.parse
import urllib.request

BILLING_URL = 'https://api.fal.ai/v1/models/billing-events'
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_PAGES = 10
PAGE_SIZE = 100
NANO_USD = Decimal(1_000_000_000)


class _BillingFailure(Exception):
    def __init__(self, status, http_status=None):
        super().__init__(status)
        self.status, self.http_status = status, http_status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def balance(key):
    if not key or not key.strip():
        return dict(status='not_configured')
    try:
        info=_read_json({'expand':'credits'},key.strip(),account=True)
        credits=info.get('credits')
        if isinstance(credits,dict) and credits.get('currency')=='USD':
            value=credits.get('current_balance')
            if type(value) in (int,Decimal) and Decimal(value).is_finite() and abs(value)<10**15:
                return dict(status='ok',balance_usd=str(value))
    except _BillingFailure as exc:
        return dict(status=exc.status)
    except (ValueError,TypeError,ArithmeticError):
        pass
    return dict(status='invalid_response')


def _read_json(params, key, *, timeout=20, account=False):
    url='https://api.fal.ai/v1/account/billing' if account else BILLING_URL
    request = urllib.request.Request(url + '?' + urllib.parse.urlencode(params, doseq=True),
        headers={'Authorization': 'Key ' + key, 'Accept': 'application/json'}, method='GET')
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        status = {401:'authentication_failed', 403:'permission_denied', 429:'rate_limited'}.get(code, 'unavailable')
        raise _BillingFailure(status, code) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise _BillingFailure('unavailable') from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise _BillingFailure('invalid_response')
    try:
        value = json.loads(raw, parse_float=Decimal)
    except (ValueError, UnicodeError):
        raise _BillingFailure('invalid_response') from None
    if not isinstance(value, dict):
        raise _BillingFailure('invalid_response')
    return value


def _timestamp(value):
    if not isinstance(value, str) or not value or len(value) > 40:
        raise ValueError('invalid_date_range')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('invalid_date_range') from None
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        result = result.replace(tzinfo=timezone.utc)
    if result.tzinfo is None:
        raise ValueError('invalid_date_range')
    return result.astimezone(timezone.utc)


def _money(value):
    if type(value) not in (str, int, float, Decimal) or isinstance(value, str) and len(value) > 100:
        raise ValueError('invalid_billed_cost')
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError('invalid_billed_cost') from None
    if not amount.is_finite() or amount < 0 or abs(amount.as_tuple().exponent) > 100 or amount.adjusted() > 40:
        raise ValueError('invalid_billed_cost')
    return amount


def _text(amount):
    if amount == 0:
        return '0'
    result = format(amount, 'f')
    return result.rstrip('0').rstrip('.') if '.' in result else result


def _sum(values):
    with localcontext() as context:
        context.prec = 256
        return sum(values, Decimal(0))


def _cost(event):
    amount = _money(event.get('cost_total'))
    nanos = event.get('cost_estimate_nano_usd')
    if nanos is not None:
        nanos = _money(nanos)
        if nanos != nanos.to_integral_value():
            raise ValueError('invalid_billed_cost')
        with localcontext() as context:
            context.prec = 256
            exact = nanos / NANO_USD
        # The official feed defines this integer as the precision-preserving
        # representation of the billed cost_total, despite its legacy field name.
        if abs(_sum((exact,-amount))) > Decimal('0.000000001'):
            raise ValueError('inconsistent_billed_cost')
        amount = exact
    return amount


def _endpoint(value):
    return (isinstance(value, str) and len(value) <= 240 and '/' in value
            and re.fullmatch(r'[a-z0-9][a-z0-9._/-]*', value) is not None
            and all(part not in ('', '.', '..') for part in value.split('/')))


class BillingClient:
    def __init__(self, key, *, fetch=_read_json, max_pages=MAX_PAGES):
        self._key = key.strip() if isinstance(key, str) else ''
        self._fetch = fetch
        if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES:
            raise ValueError('invalid_page_limit')
        self._max_pages = max_pages

    def read(self, request_ids, start, end):
        """Return only matching billed records, with decimal-string USD totals.

        `cost_total` is available only when all requested IDs are represented and
        pagination finished. `known_cost_total` can describe a partial result;
        missing/unrated data is never represented by an invented zero.
        """
        ids, groups, seen = [], {}, set()
        more = False
        def result(status, *, error=None, http_status=None):
            events = [{'request_id':request_id, 'endpoint_id':endpoint,
                       'cost_total':_text(amount), 'currency':'USD'}
                      for (request_id,endpoint),amount in groups.items()]
            matched = {event['request_id'] for event in events}
            known = _sum(groups.values()) if groups else None
            payload = {'status':status, 'events':events, 'currency':'USD',
                       'cost_total':_text(known) if status == 'ok' and known is not None else None,
                       'known_cost_total':_text(known) if known is not None else None,
                       'requested_count':len(ids), 'matched_count':len(matched),
                       'missing_request_ids':[value for value in ids if value not in matched],
                       'has_more':more}
            if error is not None:
                payload['error'] = error
            if http_status is not None:
                payload['http_status'] = http_status
            return payload
        if not self._key:
            return result('not_configured')
        if '\r' in self._key or '\n' in self._key:
            return result('invalid_configuration')
        try:
            if (not isinstance(request_ids, list) or not 1 <= len(request_ids) <= 50
                    or any(not isinstance(value,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',value)
                           or self._key in value for value in request_ids)):
                raise ValueError('invalid_request_ids')
            ids = list(dict.fromkeys(request_ids))
            beginning, ending = _timestamp(start), _timestamp(end)
            if not beginning < ending or ending - beginning > timedelta(days=90):
                raise ValueError('invalid_date_range')
        except ValueError as error:
            return result('invalid_request', error=str(error))
        params = {'request_id':ids, 'start':beginning.isoformat().replace('+00:00','Z'),
                  'end':ending.isoformat().replace('+00:00','Z'), 'source':'billed','limit':PAGE_SIZE}
        requested, cursors = set(ids), set()
        for page_number in range(self._max_pages):
            try:
                page = self._fetch(dict(params), self._key)
            except _BillingFailure as error:
                return result(error.status, error=error.status, http_status=error.http_status)
            except Exception:
                return result('unavailable', error='billing_unavailable')
            if (not isinstance(page,dict) or not isinstance(page.get('billing_events'),list)
                    or type(page.get('has_more')) is not bool):
                return result('invalid_response', error='invalid_billing_shape')
            more = page['has_more']
            filter_mismatch = False
            for event in page['billing_events']:
                if not isinstance(event,dict):
                    return result('invalid_response',error='invalid_billing_event')
                request_id = event.get('request_id')
                if not isinstance(request_id,str):
                    return result('invalid_response',error='invalid_billing_event')
                if request_id not in requested:
                    # Never expose unrelated account records or broaden pagination
                    # when the service fails to honor the exact request filter.
                    filter_mismatch = True
                    continue
                endpoint = event.get('endpoint_id')
                if not _endpoint(endpoint) or self._key in endpoint:
                    return result('invalid_response',error='invalid_billing_event')
                try:
                    amount = _cost(event)
                    stamp = event.get('timestamp')
                    instant = _timestamp(stamp) if stamp is not None else None
                    if instant is not None and not beginning <= instant < ending:
                        filter_mismatch = True
                        continue
                except ValueError:
                    return result('invalid_response',error='invalid_billed_cost')
                fingerprint = (request_id,endpoint,instant.isoformat() if instant else None,_text(amount),
                               str(event.get('quantity')),str(event.get('unit')),str(event.get('unit_price')))
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                group = request_id, endpoint
                groups[group] = _sum((groups.get(group,Decimal(0)),amount))
            if filter_mismatch:
                return result('partial',error='response_filter_mismatch')
            if not more:
                break
            cursor = page.get('next_cursor')
            if (not isinstance(cursor,str) or not cursor or len(cursor)>4096 or cursor in cursors
                    or self._key in cursor):
                return result('invalid_response',error='invalid_billing_cursor')
            cursors.add(cursor)
            params['cursor'] = cursor
        else:
            return result('partial',error='billing_page_limit')
        matched = {request_id for request_id,_ in groups}
        if not matched:
            return result('not_yet_rated')
        return result('ok' if matched == requested else 'partial')
