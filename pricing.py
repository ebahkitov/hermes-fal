"""Read-only FAL model/pricing lookup. Never submits inference or prints credentials."""
import argparse
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
import hashlib

API_ROOT = "https://api.fal.ai/v1/"
MAX_RESPONSE_BYTES = 1024 * 1024


class PreflightError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def valid_endpoint(value):
    return (
        isinstance(value, str)
        and len(value) <= 240
        and re.fullmatch(r"[a-z0-9][a-z0-9._/-]*", value) is not None
        and "/" in value
        and all(part not in ("", ".", "..") for part in value.split("/"))
    )


def read_json(resource, endpoint, key):
    if resource not in ("models", "models/pricing"):
        raise PreflightError("unsupported_read_resource")
    url = API_ROOT + resource + "?" + urllib.parse.urlencode({"endpoint_id": endpoint})
    request = urllib.request.Request(
        url, headers={"Authorization": "Key " + key, "Accept": "application/json"}, method="GET"
    )
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=20) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise PreflightError("http_" + str(code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise PreflightError("network_error") from None
    if len(data) > MAX_RESPONSE_BYTES:
        raise PreflightError("response_too_large")
    try:
        result = json.loads(data)
    except (ValueError, UnicodeError):
        raise PreflightError("invalid_json") from None
    if not isinstance(result, dict):
        raise PreflightError("unexpected_response")
    return result


def preflight(endpoint, key, fetch=read_json):
    if not valid_endpoint(endpoint):
        return {"ok": False, "error": "invalid_endpoint"}
    if not key or not key.strip():
        return {"ok": False, "error": "missing_FAL_KEY"}
    try:
        catalog = fetch("models", endpoint, key)
        model = next((item for item in catalog.get("models", [])
                      if isinstance(item, dict) and item.get("endpoint_id") == endpoint), None)
        if model is None:
            return {"ok": False, "error": "model_not_found"}
        metadata = model.get("metadata") or {}
        if not isinstance(metadata, dict) or metadata.get("status") != "active":
            return {"ok": False, "error": "model_not_confirmed_active"}
        pricing = fetch("models/pricing", endpoint, key)
        prices = []
        for item in pricing.get("prices", []):
            if not isinstance(item, dict) or item.get("endpoint_id") != endpoint:
                continue
            price, unit, currency = item.get("unit_price"), item.get("unit"), item.get("currency")
            if (type(price) not in (int, float) or not math.isfinite(price) or price < 0
                    or not isinstance(unit, str) or not unit.strip()
                    or not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None):
                raise PreflightError("invalid_price_record")
            prices.append({"unit_price": price, "unit": unit, "currency": currency})
        if not prices:
            return {"ok": False, "error": "price_unavailable", "endpoint_id": endpoint}
        return {"ok": True, "endpoint_id": endpoint, "status": "active", "prices": prices,
                "inference_submitted": False,
                "note": "Unit pricing only; total cost and generation permission are not established."}
    except PreflightError as error:
        return {"ok": False, "error": str(error), "inference_submitted": False}
    except (TypeError, AttributeError, KeyError):
        return {"ok": False, "error": "unexpected_response", "inference_submitted": False}


def input_estimate(endpoint, key, payload):
    """The documented, non-billed pricing estimator; NEVER an inference endpoint.

    Require a complete quote for this item. Token quantities can vary by prompt;
    the separate tariff fingerprint contains rates, never quantities or prompts.
    """
    if not valid_endpoint(endpoint) or not key or not isinstance(payload, dict):
        raise PreflightError('invalid_estimate_request')
    result=estimate_items([{'endpoint_id':endpoint,'input':payload}],key)
    try:
        items=result.get('items')
        if result.get('currency')!='USD' or not isinstance(items,list) or len(items)!=1:
            raise PreflightError('estimate_invalid_envelope')
        item=items[0]
        if item.get('endpoint_id')!=endpoint:
            raise PreflightError('estimate_endpoint_mismatch')
        if item.get('error'):
            code=item['error'].get('type') if isinstance(item['error'],dict) else None
            if code in ('invalid_input','not_supported','endpoint_not_found','quantity_unavailable','estimate_unavailable'):
                raise PreflightError('estimate_'+code if code!='estimate_unavailable' else code)
            raise PreflightError('estimate_item_error')
        for entry in (result,item):
            warnings=entry.get('warnings') or []
            if warnings:
                if isinstance(warnings,list) and any(isinstance(w,dict) and w.get('type')=='quantity_unavailable' for w in warnings):
                    raise PreflightError('estimate_quantity_unavailable')
                raise PreflightError('estimate_warning')
        for entry in (result,item):
            if entry.get('status')!='complete':
                raise PreflightError('estimate_partial' if entry.get('status')=='partial' else 'estimate_unavailable')
        cost=Decimal(item['cost_subtotal'])
        if not cost.is_finite() or cost<0:
            raise ValueError('invalid_cost')
        components=item.get('per_request',{}).get('components')
        if not isinstance(components,list) or not components:
            raise PreflightError('estimate_missing_tariff')
        rates=[]
        for component in components:
            rate=Decimal(component['rate'])
            if not rate.is_finite() or rate<0:
                raise ValueError('invalid_rate')
            rates.append({k:component.get(k) for k in ('metric','billing_unit','rate','dimensions')})
        signature=hashlib.sha256(json.dumps([item.get('priced_as',endpoint),rates],sort_keys=True).encode()).hexdigest()
        # A planning reserve is explicit. It is not a service-side billing cap.
        return {'estimated_usd':float(cost), 'planning_usd':float(cost*2),
                'currency':'USD','unit':'request','unit_price':None,
                'confidence':item.get('per_request',{}).get('confidence',result.get('confidence')),
                'tariff_signature':signature, 'pricing_source':'input_estimate'}
    except (ValueError,TypeError,KeyError,AttributeError,InvalidOperation):
        raise PreflightError('estimate_invalid_cost_or_rate') from None


def estimate_items(items,key):
    request = urllib.request.Request(API_ROOT + 'models/pricing/estimate',
        data=json.dumps({'items':items}).encode(),
        headers={'Authorization':'Key '+key,'Accept':'application/json','Content-Type':'application/json','X-Fal-Store-IO':'0'},
        method='POST')
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as reply:
            raw=reply.read(MAX_RESPONSE_BYTES+1)
    except urllib.error.HTTPError as error:
        code=error.code; error.close()
        raise PreflightError('estimate_http_'+str(code)) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise PreflightError('estimate_network_error') from None
    try:
        if len(raw)>MAX_RESPONSE_BYTES:
            raise ValueError('too_large')
        return json.loads(raw)
    except (ValueError,TypeError):
        raise PreflightError('invalid_response') from None


def mp_units(model,payload):
    size = payload['image_size']
    # Round UP to whole MP; conservative planning value, not a FAL billing cap.
    units = math.ceil(size['width'] * size['height'] / 1_000_000) * payload.get('num_images', 1)
    if model == 'fal-ai/flux-2/klein/9b/edit':
        # This endpoint charges one additional MP per resized source image.
        units += len(payload.get('image_urls', []))
    return units


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Exact FAL model/edit endpoint ID")
    args = parser.parse_args(argv)
    result = preflight(args.endpoint, os.environ.get("FAL_KEY", ""))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
