"""Bounded, read-only diagnostics from local routing observations.

An HTTP response, a completed protocol response, and successful task work are
different evidence. This module never probes, retries, selects a model, or turns
historical transport observations into a readiness or task-acceptance verdict.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import stat
import time

if __package__:
    from .temporary_model_policy import MAX_ZENMUX_FREE_FALLBACKS
    from .provider_error_metadata import (safe_metadata as _safe_provider_error_metadata,
                                          safe_zenmux_request_id as _safe_zenmux_request_id)
else:
    from temporary_model_policy import MAX_ZENMUX_FREE_FALLBACKS
    from provider_error_metadata import (safe_metadata as _safe_provider_error_metadata,
                                         safe_zenmux_request_id as _safe_zenmux_request_id)

MAX_TAIL_BYTES = 512 * 1024
MAX_SCAN_RECORDS = 2000
MAX_RECORD_BYTES = 16 * 1024
MAX_RESULT_LIMIT = 100
RECENT_SECONDS = 15 * 60
MAX_RETRY_AFTER_SECONDS = 86400
MAX_CONTEXT_OBSERVATION_UNITS = 1_000_000_000
MAX_CONTEXT_OBSERVATION_BYTES = 1 << 30
_CONTEXT_COUNTS = {
    "context_length": (1, MAX_CONTEXT_OBSERVATION_UNITS),
    **{key: (0, MAX_CONTEXT_OBSERVATION_UNITS) for key in (
        "input_token_estimate", "output_token_reserve", "uncertainty_token_reserve",
        "input_token_allowance", "image_token_reserve", "tokenizer_anthropic_json_tokens",
        "tokenizer_converted_json_tokens")},
    "estimated_remaining_tokens": (-MAX_CONTEXT_OBSERVATION_UNITS, MAX_CONTEXT_OBSERVATION_UNITS),
    "image_count": (0, 100_000),
    "text_json_bytes": (0, MAX_CONTEXT_OBSERVATION_BYTES),
    "converted_text_json_bytes": (0, MAX_CONTEXT_OBSERVATION_BYTES),
}
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
_OBSERVATION_ID = re.compile(r"[0-9a-f]{16}\Z")
_EXACT_FREE_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}/[A-Za-z0-9][A-Za-z0-9._-]{0,119}:free\Z")
_OPENROUTER_ATTEMPT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}/[A-Za-z0-9][A-Za-z0-9._-]{0,119}:free(?:@key[0-9]{1,2})?\Z")
_NVIDIA_NIM_MODEL_ID = re.compile(r"nvidia_nim/[A-Za-z0-9][A-Za-z0-9._-]{0,79}/[A-Za-z0-9][A-Za-z0-9._/-]{0,160}\Z")
MAX_FREE_FAILOVER_ATTEMPTS = 8
_KINDS = {"proxy_request", "context_admission", "protocol_probe", "gateway_attempt"}
_STATUSES = {"dispatching", "http_response", "http_error", "rate_limited", "interrupted",
             "passed", "failed", "timeout", "rejected"}
_RESPONSE_STATES = {"complete", "not_started", "headers_only", "truncated", "invalid", "http_error",
                    "response_error", "stream_error", "observation_limit", "unrecognized", "cancelled",
                    "disconnected", "interrupted"}
_GATEWAY_TRANSPORT_STATES = {"not_dispatched", "request_rejected", "dispatched", "network_error",
                             "http_error", "route_rejected", "response_headers", "retry_blocked"}
_TEMPORARY_FALLBACK_POLICY = "zenmux_to_exact_free_openrouter_pre_response_v1"
_TEMPORARY_FALLBACK_OUTCOMES = {
    "route_not_reviewed_zenmux", "fresh_free_catalog_unavailable", "candidate_plan_validation_failed",
    "eligible_exact_free_models", "no_eligible_exact_free_models", "not_configured",
    "not_applicable", "openrouter_credential_unavailable", "typed_fcc_request_unavailable",
    "candidate_request_incompatible", "catalog_or_lease_revalidation_failed",
    "stream_close_uncertain", "cancelled", "retrying_after_connect_error",
    "free_routes_connect_failed", "stopped_after_dispatch_error",
    "retrying_after_free_route_unavailable", "free_routes_exhausted",
    "non_retryable_free_route_error", "exact_free_route_selected", "primary_unavailable",
    "primary_response_headers", "non_retryable_primary_http_error",
}


class ModelHealthError(ValueError):
    """A diagnostic argument is invalid; raw log data never enters errors."""


def _routes(*, configuration_status=None) -> tuple[dict, dict]:
    # Resolve lazily: model_policy's CLI calls this module, and its reviewed
    # registry remains the source of truth for which identifiers may be shown.
    if __package__:
        from .model_policy import REGISTRY
        from .gateway_policy import REVIEWED_MODELS, gateway_ref
        from .local_model_runtime import MODEL, IMPORTED_MODEL
    else:
        from model_policy import REGISTRY
        from gateway_policy import REVIEWED_MODELS, gateway_ref
        from local_model_runtime import MODEL, IMPORTED_MODEL
    selectors = {}
    models = {}
    for alias, entry in REGISTRY.items():
        models[alias] = entry["id"]
        for selector in (alias, entry["id"], "open_router/" + entry["id"]):
            selectors[selector] = alias
    for alias, model in REVIEWED_MODELS.items():
        route = "gateway:" + alias
        models[route] = model
        selectors[route] = selectors[gateway_ref(alias)] = route
    if __package__:
        from . import temporary_model_policy as temporary
    else:
        import temporary_model_policy as temporary
    try:
        leases = temporary.load()["leases"]
        temporary_status = "available"
    except (ValueError, OSError):
        # Read-only diagnostics for ordinary routes remain usable even when an
        # optional lease file is invalid. Inference still fails closed.
        leases, temporary_status = [], "unavailable"
    if configuration_status is not None:
        configuration_status["temporary_models"] = temporary_status
    for lease in leases:
        route = temporary.selector(lease)
        models[route] = lease["model_id"]
        selectors[route] = selectors[temporary.fcc_model(lease)] = route
    # The active configuration cannot identify a historical local observation.
    models["local"] = None
    selectors["local"] = selectors["ollama/" + MODEL] = selectors["ollama/" + IMPORTED_MODEL] = "local"
    return selectors, models


def _timestamp(value: object) -> float | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _iso(timestamp: float) -> str:
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).isoformat()


def _number(value: object, maximum: float) -> int | float | None:
    return value if type(value) in (int, float) and 0 <= value <= maximum and math.isfinite(value) else None


def _boolean(value: object) -> bool | None:
    return value if type(value) is bool else None


def _context_aggregates(value: dict) -> dict:
    """Keep bounded, content-free admission evidence without changing its verdict."""
    result = {}
    for key, (minimum, maximum) in _CONTEXT_COUNTS.items():
        count = value.get(key)
        if type(count) is int and minimum <= count <= maximum:
            result[key] = count
    stage = value.get("context_stage")
    if isinstance(stage, str) and stage in {"initial", "continued"}:
        result["context_stage"] = stage
    if type(value.get("context_policy_version")) is int and value["context_policy_version"] == 1:
        result["context_policy_version"] = 1
    if value.get("context_estimator") == "utf8_bytes_plus_image_reserve_v1":
        result["context_estimator"] = "utf8_bytes_plus_image_reserve_v1"
    return result


def _safe_record(value: object, *, now: float, selectors: dict, models: dict) -> dict | None:
    if not isinstance(value, dict) or value.get("kind") not in _KINDS:
        return None
    recorded = _timestamp(value.get("recorded_at"))
    if recorded is None or recorded < 0 or recorded > now + 60:
        return None
    run_id = value.get("run_id")
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        return None
    catalog_id = value.get("catalog_id")
    alias = value.get("alias")
    identifiers = [value.get(key) for key in ("alias", "fcc_model", "catalog_id")]
    route = next((selectors[item] for item in identifiers if isinstance(item, str) and item in selectors), "unrecognized")
    if (_EXACT_FREE_MODEL_ID.fullmatch(catalog_id) if isinstance(catalog_id, str) else False):
        if (alias in {"catalog", "auto-free"}
                and value.get("fcc_model") == "open_router/" + catalog_id):
            route = "catalog:" + catalog_id
    for key in ("alias", "fcc_model"):
        identifier = value.get(key)
        if isinstance(identifier, str) and identifier in selectors and selectors[identifier] != route:
            shared_route = (key == "fcc_model" and isinstance(catalog_id, str)
                            and identifier == "open_router/" + catalog_id
                            and models.get(route) == catalog_id)
            if not shared_route:
                return None
    if isinstance(catalog_id, str) and catalog_id in selectors and models.get(route) != catalog_id:
        return None
    requested_model = catalog_id if route.startswith("catalog:") else models.get(route)
    if route == "local":
        reference = value.get("fcc_model")
        if isinstance(reference, str) and reference.startswith("ollama/") and selectors.get(reference) == "local":
            requested_model = reference.removeprefix("ollama/")
            if catalog_id is not None and catalog_id != requested_model:
                return None
    observation_id = value.get("request_observation_id")
    observation_id = observation_id if isinstance(observation_id, str) and _OBSERVATION_ID.fullmatch(observation_id) else None
    request_kind = value.get("request_kind")
    if request_kind not in {"inference", "token_count"}:
        request_kind = "inference" if value["kind"] == "protocol_probe" else "admission" if value["kind"] == "context_admission" else "unknown"
    status = value.get("status")
    status = status if isinstance(status, str) and status in _STATUSES else "unknown"
    response_state = value.get("response_state")
    response_state = response_state if isinstance(response_state, str) and response_state in _RESPONSE_STATES else "not_observed"
    http_status = value.get("http_status")
    http_status = http_status if type(http_status) is int and 100 <= http_status <= 599 else None
    retry = _number(value.get("gateway_retry_after_seconds"), MAX_RETRY_AFTER_SECONDS)
    retry_source = "gateway_response_header" if retry is not None else "proxy_response_header"
    retry_observed = _number(value.get("gateway_retry_after_observed_at"), now + 60)
    if retry is None:
        retry = _number(value.get("retry_after_seconds"), MAX_RETRY_AFTER_SECONDS)
        retry_observed = _number(value.get("retry_after_observed_at"), now + 60)
    # Legacy rows have only a delay. Completion time cannot substitute for the
    # header timestamp: a long stream may outlive the entire advised delay.
    retry_until = retry_observed + retry if retry is not None and retry_observed is not None else None
    retry_state = ("unknown" if retry is None else "timing_unknown" if retry_until is None
                   else "active" if retry_until > now else "elapsed_unverified")
    result = {
        "recorded_at": _iso(recorded), "age_seconds": round(max(0, now - recorded), 3),
        "run_id": run_id, "request_observation_id": observation_id,
        "observation_unit": "request" if observation_id else "legacy_record",
        "kind": value["kind"], "request_kind": request_kind, "route": route,
        "requested_model": requested_model, "status": status, "http_status": http_status,
        "response_state": response_state,
        "response_body_complete": _boolean(value.get("response_body_complete")),
        "response_terminal_observed": _boolean(value.get("response_terminal_observed")),
        "response_model_matches_requested": _boolean(value.get("response_model_matches_requested")),
        "response_observation_limited": _boolean(value.get("response_observation_limited")),
        "elapsed_seconds": _number(value.get("elapsed_seconds"), 86400),
        "retry_after_seconds": retry, "retry_after_state": retry_state,
        "retry_after_until": _iso(retry_until) if retry_until is not None else None,
        "retry_after_basis": "header_observed_at_plus_reported_delay" if retry_until is not None else None,
        "retry_after_source": retry_source if retry is not None else None,
        "context_pressure_mode": (value.get("context_pressure_mode")
            if value.get("context_pressure_mode") in {"report_only", "final_response_only"} else None),
        "quota_limit": None, "quota_remaining": None, "quota_scope": "unknown",
        "gateway_dispatch_observed": _boolean(value.get("gateway_dispatch_observed")),
        "gateway_attempt_count": _number(value.get("gateway_attempt_count"), 10000),
        "gateway_retry_blocked": _boolean(value.get("gateway_retry_blocked")),
        "gateway_transport_status": None, "gateway_route_metadata": None,
        "gateway_http_status": None,
        "gateway_reported_provider": None, "gateway_reported_model": None,
        "gateway_metadata_provenance": None,
        "resolved_upstream_provider": None, "resolved_upstream_model": None,
        "free_failover_policy": None, "free_failover_primary_model": None,
        "free_failover_eligible_count": None, "free_failover_candidate_count": None,
        "free_failover_attempt_count": None, "free_failover_cooldown_skipped_count": None,
        "free_failover_attempted_models": [], "free_failover_selected_model": None,
        "free_failover_selected_provider": None,
        "free_failover_last_http_status": None, "free_failover_outcome": None,
        "free_failover_catalog_sha256": None,
    }
    result.update(_context_aggregates(value))
    failover_policy = value.get("free_failover_policy")
    primary = value.get("free_failover_primary_model")
    if (failover_policy == "exact_free_pre_response_v1"
            and isinstance(primary, str) and _EXACT_FREE_MODEL_ID.fullmatch(primary)
            and primary == requested_model):
        count_fields = {
            "free_failover_eligible_count": (value.get("free_failover_eligible_count"), 100000),
            "free_failover_candidate_count": (value.get("free_failover_candidate_count"), 3),
            "free_failover_attempt_count": (value.get("free_failover_attempt_count"), MAX_FREE_FAILOVER_ATTEMPTS),
            "free_failover_cooldown_skipped_count": (value.get("free_failover_cooldown_skipped_count"), 4),
        }
        for key, (raw_count, maximum) in count_fields.items():
            if type(raw_count) is int and 0 <= raw_count <= maximum:
                result[key] = raw_count
        raw_attempted = value.get("free_failover_attempted_models")
        attempted = raw_attempted.split(",") if isinstance(raw_attempted, str) and len(raw_attempted) <= 2048 else []
        if (len(attempted) <= MAX_FREE_FAILOVER_ATTEMPTS
                and all(_OPENROUTER_ATTEMPT_ID.fullmatch(item) or _NVIDIA_NIM_MODEL_ID.fullmatch(item) for item in attempted)
                and len(set(attempted)) == len(attempted)):
            result["free_failover_attempted_models"] = attempted
        if (result["free_failover_attempt_count"] is not None
                and result["free_failover_attempt_count"] != len(result["free_failover_attempted_models"])):
            result["free_failover_attempt_count"] = None
        selected = value.get("free_failover_selected_model")
        if (isinstance(selected, str)
                and (_OPENROUTER_ATTEMPT_ID.fullmatch(selected) or _NVIDIA_NIM_MODEL_ID.fullmatch(selected))
                and selected in result["free_failover_attempted_models"]):
            result["free_failover_selected_model"] = selected
        status = value.get("free_failover_last_http_status")
        if type(status) is int and 100 <= status <= 599:
            result["free_failover_last_http_status"] = status
        selected_provider = value.get("free_failover_selected_provider")
        if isinstance(selected_provider, str) and selected_provider in {"open_router", "nvidia_nim"}:
            result["free_failover_selected_provider"] = selected_provider
        outcomes = {"pending", "no_eligible_alternates", "route_not_exact_free_or_catalog_unverified",
                    "fresh_catalog_unavailable", "catalog_snapshot_changed_or_stale",
                    "candidate_plan_validation_failed", "all_routes_in_cooldown", "run_cooldown",
                    "stream_close_uncertain", "final_stream_close_uncertain", "primary_unavailable",
                    "alternates_exhausted", "connect_failure_exhausted", "stopped_after_dispatch_error",
                    "retrying_after_connect_error", "primary_success", "alternate_key_success",
                    "alternate_success", "provider_limit_detected", "provider_failover_success",
                    "provider_limit_exhausted", "provider_failover_exhausted",
                    "non_retryable_http_error", "cancelled_during_dispatch"}
        outcome = value.get("free_failover_outcome")
        if isinstance(outcome, str) and outcome in outcomes:
            result["free_failover_outcome"] = outcome
        digest = value.get("free_failover_catalog_sha256")
        if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
            result["free_failover_catalog_sha256"] = digest
        result["free_failover_policy"] = failover_policy
        result["free_failover_primary_model"] = primary
    if route.startswith("temporary:"):
        result["temporary_dispatch_observed"] = _boolean(value.get("temporary_dispatch_observed"))
        attempts = value.get("temporary_attempt_count")
        max_attempts = (1 + MAX_ZENMUX_FREE_FALLBACKS
                        if value.get("temporary_fallback_policy") == _TEMPORARY_FALLBACK_POLICY else 1)
        result["temporary_attempt_count"] = attempts if type(attempts) is int and 0 <= attempts <= max_attempts else None
        temporary_status = value.get("temporary_http_status")
        result["temporary_http_status"] = temporary_status if type(temporary_status) is int and 100 <= temporary_status <= 599 else None
        # Provider diagnostics use a closed vocabulary. Expose only the same
        # sanitized fields retained in the journal; never surface raw messages.
        result.update(_safe_provider_error_metadata(value))
        result["temporary_provider_request_id"] = _safe_zenmux_request_id(
            value.get("temporary_provider_request_id"))
        transport_status = value.get("temporary_transport_status")
        result["temporary_transport_status"] = transport_status if isinstance(transport_status, str) and transport_status in _GATEWAY_TRANSPORT_STATES else None
        stream_ends = {"not_started", "reading", "eof", "cancelled", "error", "consumer_closed_early",
                       "buffered_unobserved"}
        for kind in ("primary", "fallback"):
            bytes_key = f"temporary_{kind}_stream_bytes_yielded"
            end_key = f"temporary_{kind}_stream_end"
            byte_count = value.get(bytes_key)
            result[bytes_key] = (byte_count if type(byte_count) is int and 0 <= byte_count <= (1 << 63) - 1
                                 else None)
            terminal = value.get(end_key)
            result[end_key] = terminal if isinstance(terminal, str) and terminal in stream_ends else None
        result["temporary_reasoning_policy_version"] = 1 if value.get("temporary_reasoning_policy_version") == 1 else None
        for key in ("temporary_requested_reasoning_effort", "temporary_wire_reasoning_effort"):
            result[key] = "low" if value.get(key) == "low" else None
        result.update({
            "temporary_fallback_policy": None,
            "temporary_fallback_candidate_count": None,
            "temporary_fallback_attempt_count": None,
            "temporary_fallback_attempted_models": [],
            "temporary_fallback_selected_model": None,
            "temporary_fallback_last_http_status": None,
            "temporary_fallback_outcome": None,
        })
        if value.get("temporary_fallback_policy") == _TEMPORARY_FALLBACK_POLICY:
            result["temporary_fallback_policy"] = _TEMPORARY_FALLBACK_POLICY
            candidate_count = value.get("temporary_fallback_candidate_count")
            if type(candidate_count) is int and 0 <= candidate_count <= MAX_ZENMUX_FREE_FALLBACKS:
                result["temporary_fallback_candidate_count"] = candidate_count
            raw_attempted = value.get("temporary_fallback_attempted_models")
            attempted = raw_attempted.split(",") if isinstance(raw_attempted, str) and len(raw_attempted) <= 512 else []
            if (len(attempted) <= MAX_ZENMUX_FREE_FALLBACKS
                    and all(_EXACT_FREE_MODEL_ID.fullmatch(item) for item in attempted)
                    and len(set(attempted)) == len(attempted)):
                if (result["temporary_fallback_candidate_count"] is not None
                        and len(attempted) <= result["temporary_fallback_candidate_count"]):
                    result["temporary_fallback_attempted_models"] = attempted
            fallback_attempts = value.get("temporary_fallback_attempt_count")
            if (type(fallback_attempts) is int
                    and fallback_attempts == len(result["temporary_fallback_attempted_models"])
                    and result["temporary_fallback_candidate_count"] is not None
                    and fallback_attempts <= result["temporary_fallback_candidate_count"]):
                result["temporary_fallback_attempt_count"] = fallback_attempts
            selected = value.get("temporary_fallback_selected_model")
            if (isinstance(selected, str) and _EXACT_FREE_MODEL_ID.fullmatch(selected)
                    and selected in result["temporary_fallback_attempted_models"]):
                result["temporary_fallback_selected_model"] = selected
            fallback_status = value.get("temporary_fallback_last_http_status")
            if type(fallback_status) is int and 100 <= fallback_status <= 599:
                result["temporary_fallback_last_http_status"] = fallback_status
            outcome = value.get("temporary_fallback_outcome")
            if isinstance(outcome, str) and outcome in _TEMPORARY_FALLBACK_OUTCOMES:
                result["temporary_fallback_outcome"] = outcome
    gateway_status = value.get("gateway_http_status")
    if type(gateway_status) is int and 100 <= gateway_status <= 599:
        result["gateway_http_status"] = gateway_status
    transport = value.get("gateway_transport_status")
    if isinstance(transport, str) and transport in _GATEWAY_TRANSPORT_STATES:
        result["gateway_transport_status"] = transport
    route_metadata = value.get("gateway_route_metadata")
    if isinstance(route_metadata, str) and route_metadata in {"unobserved", "matched", "missing_or_mismatch"}:
        result["gateway_route_metadata"] = route_metadata
    if type(result["gateway_attempt_count"]) is not int:
        result["gateway_attempt_count"] = None
    provenance = value.get("gateway_metadata_provenance")
    if (route.startswith("gateway:") and value.get("gateway_metadata_status") == "accepted"
            and provenance in {"configured_gateway_response_header", "trusted_gateway_report"}
            and value.get("gateway_reported_provider") == "openrouter"
            and value.get("gateway_reported_model") == models[route]):
        result.update(gateway_reported_provider="openrouter", gateway_reported_model=models[route],
                      gateway_metadata_provenance=provenance)
    return result


def _parse(raw: bytes) -> object:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    def constant(_value):
        raise ValueError()
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _read_tail(path: Path) -> tuple[list[bytes], dict]:
    source = {"status": "available", "bytes_read": 0, "byte_limit_reached": False,
              "record_limit_reached": False, "leading_partial_discarded": False,
              "trailing_partial_discarded": False}
    try:
        # --health-path is the operator's own flag for this diagnostic reader; O_NOFOLLOW plus the
        # regular-file check below are the guard.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NOSONAR
        with os.fdopen(fd, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode):
                source["status"] = "unavailable"
                return [], source
            offset = max(0, metadata.st_size - MAX_TAIL_BYTES)
            stream.seek(offset)
            data = stream.read(min(metadata.st_size, MAX_TAIL_BYTES))
        source["bytes_read"] = len(data)
        source["byte_limit_reached"] = offset > 0
        if offset:
            _, separator, data = data.partition(b"\n")
            source["leading_partial_discarded"] = True
            if not separator:
                data = b""
        if data and not data.endswith(b"\n"):
            data = data.rpartition(b"\n")[0]
            source["trailing_partial_discarded"] = True
        lines = data.splitlines()
        source["record_limit_reached"] = len(lines) > MAX_SCAN_RECORDS
        return lines[-MAX_SCAN_RECORDS:], source
    except FileNotFoundError:
        source["status"] = "missing"
    except (OSError, ValueError):
        source["status"] = "unavailable"
    return [], source


def _route_status(observation: dict | None) -> str:
    if observation is None:
        return "unknown_no_inference_observation"
    if observation["retry_after_state"] == "active":
        return "backoff_advised_by_observed_header"
    if observation["age_seconds"] > RECENT_SECONDS:
        return "unknown_stale_observation"
    if observation["retry_after_state"] == "elapsed_unverified":
        return "backoff_elapsed_availability_unverified"
    if observation["kind"] == "context_admission" and observation["status"] == "rejected":
        return "recent_admission_rejection"
    if observation["gateway_retry_blocked"] is True:
        return "recent_gateway_retry_blocked"
    if observation["gateway_transport_status"] in {"request_rejected", "route_rejected"}:
        return "recent_gateway_policy_rejection"
    if observation["http_status"] == 429 or observation["gateway_http_status"] == 429:
        return "recent_rate_limit_quota_unknown"
    if observation["kind"] == "protocol_probe":
        return "recent_protocol_probe_passed" if observation["status"] == "passed" else "recent_protocol_probe_failed"
    if (observation["response_state"] == "complete" and observation["response_terminal_observed"] is True
            and observation["response_body_complete"] is True and observation["response_observation_limited"] is not True
            and observation["http_status"] is not None and 200 <= observation["http_status"] < 300):
        return "recent_protocol_response_complete"
    if observation["response_state"] in {"http_error", "response_error", "stream_error", "cancelled", "interrupted",
                                          "disconnected", "invalid", "truncated", "observation_limit"}:
        return "recent_response_failed_or_incomplete"
    if observation["status"] == "dispatching":
        return "request_started_no_terminal_observed"
    if observation["http_status"] is not None:
        return "http_response_no_terminal_observed"
    return "unknown"


def summarize_health(path: str | Path, *, run_id: str | None = None, model: str | None = None,
                     limit: int = 20, now: float | None = None) -> dict:
    """Summarize a bounded tail without fetching or changing any provider state."""
    if not isinstance(path, (str, Path)) or not str(path) or "\x00" in str(path):
        raise ModelHealthError("A health log path is required")
    if run_id is not None and (not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id)):
        raise ModelHealthError("Invalid run filter")
    if type(limit) is not int or not 1 <= limit <= MAX_RESULT_LIMIT:
        raise ModelHealthError("Health result limit must be between 1 and 100")
    timestamp = time.time() if now is None else now
    if _number(timestamp, 253402214400) is None:
        raise ModelHealthError("Invalid observation time")
    configuration_status = {}
    selectors, models = _routes(configuration_status=configuration_status)
    if model is not None and (not isinstance(model, str)
                              or (model not in selectors and not _EXACT_FREE_MODEL_ID.fullmatch(model)
                                  and not (model.startswith("open_router/")
                                           and _EXACT_FREE_MODEL_ID.fullmatch(model.removeprefix("open_router/"))))):
        raise ModelHealthError("Health model filter must be a reviewed alias or exact reference")
    if model is None:
        route_filter = None
    elif model in selectors:
        route_filter = selectors[model]
    else:
        dynamic_model = model.removeprefix("open_router/")
        route_filter = "catalog:" + dynamic_model
    lines, source = _read_tail(Path(path))
    source.update(records_scanned=len(lines), invalid_records=0, matching_records=0, result_limit_reached=False)
    observations, seen = [], set()
    for line in reversed(lines):
        try:
            if not line or len(line) > MAX_RECORD_BYTES:
                raise ValueError()
            record = _safe_record(_parse(line), now=timestamp, selectors=selectors, models=models)
            if record is None:
                raise ValueError()
        except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
            source["invalid_records"] += 1
            continue
        if (run_id is not None and record["run_id"] != run_id) or (route_filter is not None and record["route"] != route_filter):
            continue
        source["matching_records"] += 1
        if record["request_observation_id"]:
            key = (record["run_id"], record["route"], record["request_observation_id"])
            if key in seen:
                continue
            seen.add(key)
        if len(observations) < limit:
            observations.append(record)
        else:
            source["result_limit_reached"] = True
    grouped = {}
    for observation in observations:
        grouped.setdefault(observation["route"], []).append(observation)
    routes = []
    for route, items in grouped.items():
        latest = next((item for item in items if item["request_kind"] in {"inference", "admission"}), None)
        requested = {item["requested_model"] for item in items}
        routes.append({"route": route, "requested_model": next(iter(requested)) if len(requested) == 1 else None,
                       "current_status_inference": _route_status(latest),
                       "latest_inference_observation": latest,
                       "inference_observations": sum(item["request_kind"] == "inference" for item in items),
                       "token_count_observations": sum(item["request_kind"] == "token_count" for item in items),
                       "inference_ready": None, "task_success_verified": False})
    return {"schema_version": 1, "observed_at": _iso(timestamp), "evidence_scope": "bounded_health_tail",
            "live_check_performed": False, "recent_window_seconds": RECENT_SECONDS,
            "configuration_status": configuration_status, "source": source, "filters": {"run_id": run_id, "route": route_filter},
            "observations": observations, "routes": routes,
            "linked_request_observations": sum(item["request_observation_id"] is not None for item in observations),
            "legacy_record_observations": sum(item["request_observation_id"] is None for item in observations)}


def context_failure_summary(metadata: object) -> dict | None:
    """Project a known CLI context failure without retaining its surrounding output."""
    if not isinstance(metadata, dict):
        return None
    diagnostic = metadata.get("diagnostic")
    run_id = metadata.get("run_id")
    if (not isinstance(diagnostic, dict) or diagnostic.get("code") != "context_budget_exceeded"
            or not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id)):
        return None
    result = {"schema_version": 1, "code": "context_budget_exceeded", "run_id": run_id,
              "matching_rejection_observed": False, "context_metrics_present": False,
              "context": {}}
    receipt = metadata.get("transport_observations")
    if receipt is None or (isinstance(receipt, dict) and receipt.get("available") is False):
        return result
    if not isinstance(receipt, dict) or receipt.get("run_id") != run_id:
        return None
    summary = receipt.get("transport_observations")
    if not isinstance(summary, dict):
        return None
    observed_at = _timestamp(summary.get("observed_at"))
    observations = summary.get("observations")
    if (observed_at is None or observed_at < 0 or not isinstance(observations, list)
            or len(observations) > 20):
        return None
    latest = None
    for item in observations:
        if not isinstance(item, dict):
            return None
        if (item.get("run_id") != run_id or item.get("kind") != "context_admission"
                or item.get("status") != "rejected"):
            continue
        # Revalidate only the closed projection, never provider bodies or route metadata.
        candidate = {"run_id": run_id, "kind": "context_admission", "status": "rejected",
                     "recorded_at": item.get("recorded_at"), **_context_aggregates(item)}
        clean = _safe_record(candidate, now=observed_at, selectors={}, models={})
        if clean is None:
            return None
        if latest is None or clean["recorded_at"] > latest["recorded_at"]:
            latest = clean
    if latest is not None:
        context = _context_aggregates(latest)
        result.update(matching_rejection_observed=True,
                      context_metrics_present=any(key in context for key in _CONTEXT_COUNTS),
                      context=context)
    return result


def run_health_receipt(path: str | Path, run_id: str, *, model: str | None = None,
                       now: float | None = None) -> dict:
    """Attach at most 20 transport observations without upgrading task acceptance."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ModelHealthError("A valid run identifier is required for a run receipt")
    summary = summarize_health(path, run_id=run_id, model=model, limit=20, now=now)
    gateway = []
    for item in summary["observations"]:
        if (item["request_kind"] != "inference" or not item["route"].startswith("gateway:")
                or (item["gateway_attempt_count"] is None and item["gateway_dispatch_observed"] is None)):
            continue
        gateway.append({key: item[key] for key in (
            "run_id", "request_observation_id", "observation_unit", "recorded_at", "route",
            "gateway_attempt_count", "gateway_dispatch_observed", "gateway_http_status",
            "gateway_retry_blocked", "gateway_transport_status", "gateway_route_metadata",
            "gateway_reported_provider", "gateway_reported_model", "gateway_metadata_provenance")})
    return {"schema_version": 1, "run_id": run_id, "transport_observations": summary,
            "gateway_attempt_metrics": {"scope": "owned_fcc_to_gateway_transport", "observations": gateway,
                "linked_request_attempt_total": sum(item["gateway_attempt_count"] for item in gateway
                    if item["request_observation_id"] is not None and item["gateway_attempt_count"] is not None),
                "gateway_inner_attempts": None, "upstream_execution_verified": False},
            "task_acceptance_changed": False}
