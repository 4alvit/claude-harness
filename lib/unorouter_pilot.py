"""Opt-in synthetic UnoRouter probes, isolated from every harness worker route.

Only public catalog reads and one explicitly requested inference are supported.
Responses are data: no returned text, code, or tool call is ever executed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import ssl
import time
from urllib.parse import urlencode

from gateway_policy import GatewayPolicyError, _absolute_path, _private_bytes

HOST = "api.unorouter.com"
KEY_ENV = "CLAUDE_HARNESS_UNOROUTER_API_KEY"
CATALOG_PATH = "/api/pricing/catalog"
DETAIL_PATH = CATALOG_PATH + "/model"
CHAT_PATH = "/v1/chat/completions"
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_TOKENS = 512
CASES = ("structured", "tool-call")
EXPECTED = {"case": "sum-v1", "total": 42, "count": 3}
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}:free\Z")
_GROUP = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}\Z")
ERROR_CODES = {"free_consent_required", "model_not_found", "get_channel_failed",
               "rate_limit_exceeded", "insufficient_quota", "invalid_api_key"}


class PilotError(ValueError):
    """A bounded, public diagnostic; never stores provider messages or secrets."""
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def _model(value):
    if not isinstance(value, str) or not _MODEL.fullmatch(value):
        raise PilotError("invalid_model", "Select an exact model identifier ending in :free")
    return value


def _group(value):
    if (not isinstance(value, str) or not _GROUP.fullmatch(value)
            or value.lower() in {"auto", "default", "all"}):
        raise PilotError("invalid_group", "Select one exact provider group, not automatic routing")
    return value


def _case(value):
    if value not in CASES:
        raise PilotError("invalid_case", "Select structured or tool-call")
    return value


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise PilotError("invalid_pricing", "Catalog pricing must be finite nonnegative numbers")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise PilotError("invalid_pricing", "Catalog pricing must be finite nonnegative numbers") from None
    if not number.is_finite() or number < 0 or number > Decimal("1e12") or (number != 0 and number < Decimal("1e-12")):
        raise PilotError("invalid_pricing", "Catalog pricing must be finite nonnegative numbers")
    return Decimal(0) if number == 0 else number


def _free_row(row):
    if not isinstance(row, dict):
        raise PilotError("invalid_catalog", "Catalog model must be an object")
    if row.get("success") is False or "error" in row:
        raise PilotError("invalid_catalog", "Public catalog reports an error")
    _model(row.get("model_name"))
    if not (row.get("is_free") is True and row.get("online") is True
            and row.get("chat") is True and row.get("type") == "text"
            and row.get("is_fixed_price") is False):
        raise PilotError("ineligible_model", "Model must be online, declared free, text chat, and not fixed-price")
    endpoints, tags = row.get("supported_endpoint_types"), row.get("tags")
    if (not isinstance(endpoints, list) or "openai" not in endpoints
            or not isinstance(tags, list) or "Text" not in tags or "Tools" not in tags):
        raise PilotError("missing_capabilities", "Catalog must advertise OpenAI text chat and tools")
    for field in ("input_price", "output_price", "fixed_price"):
        if field not in row:
            raise PilotError("unknown_pricing", "Catalog is missing required prices")
    for field, value in row.items():
        if (any(word in field.lower() for word in ("price", "cost"))
                and not field.endswith("_price") and field != "is_fixed_price"):
            raise PilotError("unknown_pricing", "Catalog contains unsupported pricing fields")
        if field.endswith("_price") and field != "is_fixed_price" and _number(value) != 0:
            raise PilotError("paid_route", "Every advertised price must be exactly zero")


def catalog_candidates(catalog):
    """Return discovery hints only; a fresh detail preflight is still required."""
    if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), list):
        raise PilotError("invalid_catalog", "Public catalog has an unsupported schema")
    result, seen = [], set()
    for row in catalog["models"]:
        try:
            _free_row(row)
        except PilotError:
            continue
        model = row["model_name"]
        if model in seen:
            raise PilotError("invalid_catalog", "Public catalog contains duplicate model identifiers")
        seen.add(model)
        result.append({"model": model, "selection_status": "candidate_only",
                       "provider_identity_verified": False})
    return sorted(result, key=lambda value: value["model"])


def validate_route(detail, model, group, case):
    """Fail closed on missing current price, group, capability or context data."""
    _model(model)
    _group(group)
    _case(case)
    _free_row(detail)
    if detail.get("model_name") != model:
        raise PilotError("model_mismatch", "Catalog does not describe the exact requested model")
    if detail.get("is_tiered") is not False:
        raise PilotError("unknown_pricing", "Tiered or unspecified pricing is unsupported")
    groups, ratios = detail.get("enable_groups"), detail.get("group_ratio")
    if not isinstance(groups, list) or not isinstance(ratios, dict) or group not in groups or group not in ratios:
        raise PilotError("group_unavailable", "Exact selected group is absent from the current model catalog")
    for field in ("model_ratio", "completion_ratio", "cache_ratio"):
        if field not in detail:
            raise PilotError("unknown_pricing", "Catalog is missing required group price multipliers")
    base_price = _number(detail["model_ratio"]) * 2 * _number(ratios[group])
    if base_price != 0:
        raise PilotError("paid_route", "Selected provider group has nonzero input pricing")
    for field, value in detail.items():
        if "ratio" in field and field not in {
                "model_ratio", "completion_ratio", "cache_ratio", "create_cache_ratio",
                "group_ratio", "grid_min_ratio"}:
            raise PilotError("unknown_pricing", "Catalog contains unsupported price multipliers")
        if field.endswith("_ratio") and field != "group_ratio":
            if base_price * _number(value) != 0:
                raise PilotError("paid_route", "Selected provider group has nonzero derived pricing")
    metadata = detail.get("metadata")
    if not isinstance(metadata, dict):
        raise PilotError("missing_capabilities", "Model metadata is required for preflight")
    for field, minimum in (("contextWindow", 4096), ("maxInputTokens", 2048), ("maxOutputTokens", MAX_OUTPUT_TOKENS)):
        value = metadata.get(field)
        if type(value) is not int or value < minimum:
            raise PilotError("insufficient_context", "Catalog context or output limits are missing or too small")
    for field in ("inputModalities", "outputModalities"):
        if not isinstance(metadata.get(field), list) or "text" not in metadata[field]:
            raise PilotError("missing_capabilities", "Text input and output must be explicitly advertised")
    parameters = metadata.get("supportedParameters")
    required = {"max_tokens", "response_format"} if case == "structured" else {"max_tokens", "tools", "tool_choice"}
    if (metadata.get("supportsTools") is not True or not isinstance(parameters, list)
            or not required.issubset(item for item in parameters if isinstance(item, str))
            or (case == "structured" and metadata.get("supportsResponseFormat") is not True)):
        raise PilotError("missing_capabilities", "Selected probe parameters are not explicitly supported")
    return {"model": model, "group": group, "input_price": "0", "output_price": "0",
            "context_window": metadata["contextWindow"], "max_output_tokens": MAX_OUTPUT_TOKENS,
            "pricing_source": "fresh_public_model_detail", "provider_identity_verified": False,
            "account_eligibility_verified": False}


def build_request(model, case):
    _model(model)
    _case(case)
    prompt = ('For the synthetic numbers [7, 11, 24], calculate the sum and count. '
              'Use case "sum-v1". ')
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": MAX_OUTPUT_TOKENS, "n": 1, "stream": False}
    if case == "structured":
        body["messages"][0]["content"] += 'Return only a JSON object with exactly the keys case, total, count.'
        body["response_format"] = {"type": "json_object"}
    else:
        body["messages"][0]["content"] += 'Call record_probe once with the result. Do not write prose.'
        body["tools"] = [{"type": "function", "function": {
            "name": "record_probe", "description": "Record the result of a synthetic arithmetic probe.",
            "parameters": {"type": "object", "properties": {
                "case": {"type": "string"}, "total": {"type": "integer"}, "count": {"type": "integer"}},
                "required": ["case", "total", "count"], "additionalProperties": False}}}]
        body["tool_choice"] = {"type": "function", "function": {"name": "record_probe"}}
    return body


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON field")
        value[key] = item
    return value


def _reject_constant(value):
    raise ValueError("non-finite JSON number")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    if number == 0 and Decimal(value) != 0:
        raise ValueError("nonzero JSON number underflows float")
    return number


def _json(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant, parse_float=_finite_float)
    except (ValueError, UnicodeError, RecursionError, OverflowError, InvalidOperation):
        raise PilotError("invalid_json", "Response is not bounded unambiguous JSON") from None


def _expected(value):
    return (isinstance(value, dict) and value == EXPECTED
            and type(value.get("total")) is int and type(value.get("count")) is int)


def validate_response(response, case, *, model=None):
    """Check one arithmetic result or tool envelope, never broader task success."""
    _case(case)
    checks = {"single_choice": False, "assistant_message": False, "finish_reason": False,
              "exact_result": False, "requested_model": False}
    if not isinstance(response, dict):
        return {"passed": False, "checks": checks}
    checks["requested_model"] = model is None or response.get("model") == model
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return {"passed": False, "checks": checks}
    checks["single_choice"] = True
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return {"passed": False, "checks": checks}
    checks["assistant_message"] = not message.get("refusal")
    checks["finish_reason"] = choice.get("finish_reason") == ("stop" if case == "structured" else "tool_calls")
    candidate = None
    if case == "structured":
        if not message.get("tool_calls") and not message.get("function_call"):
            candidate = message.get("content")
    else:
        calls = message.get("tool_calls")
        if (isinstance(calls, list) and len(calls) == 1 and isinstance(calls[0], dict)
                and calls[0].get("type") == "function" and isinstance(calls[0].get("id"), str)
                and 0 < len(calls[0]["id"]) <= 200 and message.get("content") in (None, "")
                and not message.get("function_call")):
            function = calls[0].get("function")
            if isinstance(function, dict) and function.get("name") == "record_probe":
                candidate = function.get("arguments")
    if isinstance(candidate, str) and len(candidate) <= 4096:
        try:
            checks["exact_result"] = _expected(_json(candidate))
        except PilotError:
            pass
    return {"passed": all(checks.values()), "checks": checks}


def load_api_key(key_file=None, environ=None):
    environ = os.environ if environ is None else environ
    if key_file is not None:
        try:
            value = _private_bytes(_absolute_path(key_file), 4096).decode("utf-8").strip()
        except (GatewayPolicyError, UnicodeError):
            raise PilotError("invalid_credentials", "Key file must be an owned private regular file in a private directory") from None
    else:
        value = environ.get(KEY_ENV)
    return _validate_key(value)


def _validate_key(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 4096
            or any(ord(char) < 33 or ord(char) > 126 for char in value)):
        raise PilotError("missing_credentials", "Set the reserved UnoRouter key environment variable or provide a private key file")
    return value


def _timeout(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 120:
        raise PilotError("invalid_timeout", "Timeout must be between 1 and 120 seconds")
    return float(value)


def _error_response(status, raw, headers):
    details = {"http_status": status}
    code = "http_error"
    try:
        value = _json(raw)
        error = value.get("error") if isinstance(value, dict) else None
        supplied = error.get("code") if isinstance(error, dict) else None
        if isinstance(supplied, str) and supplied in ERROR_CODES:
            code = supplied
    except PilotError:
        pass
    retry = headers.get("retry-after")
    if status == 429 and isinstance(retry, str) and re.fullmatch(r"[0-9]{1,7}", retry):
        details["retry_after_seconds"] = min(int(retry), 86400)
    raise PilotError(code, "Provider rejected the request; no automatic retry or route change was attempted", **details)


def request_json(path, *, method="GET", payload=None, api_key=None, group=None, timeout=30):
    """Direct TLS to one fixed host; no proxy inheritance, redirects, or retries."""
    duration = _timeout(timeout)
    if not isinstance(path, str):
        raise PilotError("invalid_request", "Request path must be an exact supported catalog or chat path")
    if method == "GET":
        allowed = path == CATALOG_PATH or (path.startswith(DETAIL_PATH + "?model=")
                   and path == DETAIL_PATH + "?" + urlencode({"model": _model_from_path(path)}))
        if not allowed or payload is not None or api_key is not None or group is not None:
            raise PilotError("invalid_request", "Public reads must use a fixed catalog path without credentials")
    elif method == "POST":
        if path != CHAT_PATH or not isinstance(payload, dict) or not api_key:
            raise PilotError("invalid_request", "Inference must use the fixed chat endpoint")
        _group(group)
        _validate_key(api_key)
        model = _model(payload.get("model"))
        if not any(payload == build_request(model, case) for case in CASES):
            raise PilotError("invalid_request", "Only the exact built-in synthetic probes may be sent")
    else:
        raise PilotError("invalid_request", "Unsupported HTTP method")
    headers = {"Accept": "application/json", "Accept-Encoding": "identity",
               "User-Agent": "claude-harness-unorouter-pilot/1"}
    body = None
    if method == "POST":
        headers.update({"Authorization": "Bearer " + api_key, "X-Group": group,
                        "Content-Type": "application/json"})
        body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(body) > 8192:
            raise PilotError("invalid_request", "Synthetic request exceeds its size limit")
    deadline = time.monotonic() + duration
    context = ssl.create_default_context()
    connection = http.client.HTTPSConnection(HOST, 443, timeout=duration, context=context)
    try:
        connection.request(method, path, body=body, headers=headers)
        active_socket = connection.sock
        if active_socket is not None:
            active_socket.settimeout(max(0.001, deadline - time.monotonic()))
        response = connection.getresponse()
        public_headers = {name.lower(): value for name, value in response.getheaders()
                          if name.lower() in {"retry-after", "content-length", "content-encoding"}}
        if 300 <= response.status < 400:
            raise PilotError("redirect_refused", "Redirects are not followed", http_status=response.status)
        if public_headers.get("content-encoding", "identity").lower() != "identity":
            raise PilotError("invalid_response", "Compressed responses are unsupported")
        length = public_headers.get("content-length")
        if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > MAX_BODY_BYTES):
            raise PilotError("response_too_large", "Response exceeds its size limit")
        chunks, size = [], 0
        while not response.isclosed():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            if active_socket is not None:
                active_socket.settimeout(remaining)
            chunk = response.read1(min(65536, MAX_BODY_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                raise PilotError("response_too_large", "Response exceeds its size limit")
        if length is not None and size != int(length):
            raise PilotError("invalid_response", "Response ended before its declared length")
        raw = b"".join(chunks)
        if response.status != 200:
            _error_response(response.status, raw, public_headers)
        value = _json(raw)
        if not isinstance(value, dict):
            raise PilotError("invalid_response", "Response must be a JSON object")
        if value.get("success") is False or "error" in value:
            _error_response(response.status, raw, public_headers)
        return value, {}
    except (OSError, http.client.HTTPException):
        raise PilotError("transport_error", "Network operation failed or timed out; no retry was attempted") from None
    finally:
        connection.close()


def _model_from_path(path):
    from urllib.parse import parse_qs, urlsplit
    try:
        query = parse_qs(urlsplit(path).query, strict_parsing=True)
    except ValueError:
        raise PilotError("invalid_request", "Catalog detail needs one exact model") from None
    if set(query) != {"model"} or len(query["model"]) != 1:
        raise PilotError("invalid_request", "Catalog detail needs one exact model")
    return _model(query["model"][0])


def fetch_catalog(model=None, timeout=30):
    path = CATALOG_PATH if model is None else DETAIL_PATH + "?" + urlencode({"model": _model(model)})
    value, _ = request_json(path, timeout=timeout)
    return value


def plan():
    return {"experimental": True, "cases": list(CASES), "data_scope": "built_in_synthetic_only",
            "max_inference_requests": 1, "automatic_retry": False, "automatic_fallback": False,
            "required_key_environment": KEY_ENV, "optional_key_file": "absolute private regular file",
            "consent_required": True, "provider_identity_verified": False,
            "full_task_acceptance": False, "changes_worker_routes": False,
            "requests": {case: build_request("example-model:free", case) for case in CASES}}


def _usage(response):
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return None
    return {key: value for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if type(value := usage.get(key)) is int and 0 <= value <= 1000000000}


def evaluate(model, group, case, *, consent=False, key_file=None, timeout=30, environ=None):
    started = time.monotonic()
    report = {"schema_version": 1, "started_at": datetime.now(timezone.utc).isoformat(),
              "experimental": True, "case": None, "requested_route": {"model": None, "group": None},
              "observed_route": {"model": None, "group": None, "provider_identity_verified": False},
              "inference_attempts": 0, "full_task_acceptance": False, "automatic_retry": False,
              "automatic_fallback": False, "data_scope": "built_in_synthetic_only"}
    try:
        _model(model)
        _group(group)
        _case(case)
        _timeout(timeout)
        report["case"] = case
        report["requested_route"] = {"model": model, "group": group}
        if consent is not True:
            raise PilotError("consent_required", "Explicit free-provider synthetic-data consent is required")
        detail = fetch_catalog(model, timeout)
        report["preflight"] = validate_route(detail, model, group, case)
        report["preflight"]["catalog_sha256"] = hashlib.sha256(
            json.dumps(detail, sort_keys=True, allow_nan=False).encode()).hexdigest()
        key = load_api_key(key_file, environ)
        request = build_request(model, case)
        report["request_sha256"] = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        report["inference_attempts"] = 1
        response, _ = request_json(CHAT_PATH, method="POST", payload=request, api_key=key, group=group, timeout=timeout)
        report["probe"] = validate_response(response, case, model=model)
        # A matching returned name is reported, never promoted to verified identity.
        report["observed_route"]["model"] = model if response.get("model") == model else None
        report["observed_route"]["model_matches_requested"] = response.get("model") == model
        report["usage"] = _usage(response)
        report["status"] = "probe_passed" if report["probe"]["passed"] else "probe_failed"
    except PilotError as error:
        unknown = report["inference_attempts"] == 1 and (error.code in {
            "transport_error", "response_too_large", "invalid_response", "invalid_json", "redirect_refused"}
            or error.details.get("http_status", 0) >= 500)
        report.update({"status": "outcome_unknown" if unknown else "blocked",
                       "error": {"code": error.code, "message": str(error), **error.details}})
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("plan", help="Show fixed probes and policy without network or credentials")
    catalog = subcommands.add_parser("catalog", help="Read the public catalog without credentials")
    catalog.add_argument("--model")
    catalog.add_argument("--timeout", type=float, default=30)
    evaluate_parser = subcommands.add_parser("evaluate", help="Run exactly one explicit synthetic inference probe")
    evaluate_parser.add_argument("--model", required=True)
    evaluate_parser.add_argument("--group", required=True)
    evaluate_parser.add_argument("--case", choices=CASES, required=True)
    evaluate_parser.add_argument("--consent-free-data-use", action="store_true")
    evaluate_parser.add_argument("--key-file")
    evaluate_parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            result = plan()
        elif args.command == "catalog":
            value = fetch_catalog(args.model, args.timeout)
            if args.model:
                _free_row(value)
                if value.get("model_name") != args.model:
                    raise PilotError("model_mismatch", "Catalog does not describe the exact requested model")
                groups = value.get("enable_groups", [])
                result = {"model": args.model, "groups": [group for group in groups
                          if isinstance(group, str) and _GROUP.fullmatch(group)] if isinstance(groups, list) else [],
                          "selection_status": "candidate_only", "provider_identity_verified": False}
            else:
                result = {"models": catalog_candidates(value), "selection_status": "candidate_only"}
        else:
            result = evaluate(args.model, args.group, args.case, consent=args.consent_free_data_use,
                              key_file=args.key_file, timeout=args.timeout)
    except PilotError as error:
        result = {"status": "blocked", "error": {"code": error.code, "message": str(error), **error.details}}
    except KeyboardInterrupt:
        result = {"status": "outcome_unknown", "error": {"code": "interrupted",
                  "message": "Interrupted; no retry was attempted. A started inference may have completed remotely."}}
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return {"probe_failed": 1, "blocked": 2, "outcome_unknown": 3}.get(result.get("status"), 0)
