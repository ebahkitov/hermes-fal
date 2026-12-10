"""Read-only FAL model/pricing lookup. Never submits inference or prints credentials."""
import argparse
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request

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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Exact FAL model/edit endpoint ID")
    args = parser.parse_args(argv)
    result = preflight(args.endpoint, os.environ.get("FAL_KEY", ""))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
