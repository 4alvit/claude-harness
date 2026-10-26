"""Reviewed free-model selection, catalog validation, and explicit protocol probes.

This module uses only the standard library so the runner can preflight a route
without importing FCC or exposing its credentials. Catalog metadata is evidence
of eligibility, never evidence that a model completed a real application task.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import tempfile
import time
import urllib.error
import urllib.request
import zlib

if __package__:
    from .context_budget import ContextBudgetError, catalog_limits
    from . import gateway_policy
    from . import temporary_model_policy as temporary
    from .routing_observation import HEALTH_KEYS as RESPONSE_HEALTH_KEYS
else:
    from context_budget import ContextBudgetError, catalog_limits
    import gateway_policy
    import temporary_model_policy as temporary
    from routing_observation import HEALTH_KEYS as RESPONSE_HEALTH_KEYS

ROOT = Path(__file__).resolve().parents[1]
CATALOG_URL = "https://openrouter.ai/api/v1/models"
DEFAULT_CACHE = ROOT / ".state" / "models" / "catalog.json"
DEFAULT_HEALTH = ROOT / ".state" / "models" / "health.jsonl"
MAX_CATALOG_AGE = 6 * 3600
MAX_CATALOG_BYTES = 12 * 1024 * 1024
ROUTING_PROTOCOL = 1
MODEL_HEADER = "X-Harness-Model"
RUN_HEADER = "X-Harness-Run-ID"
RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
REGISTRY = {
    "qwen": {"id": "qwen/qwen3.8-27b:free", "image": True, "role": "Visual tasks and desktop observations"},
    "north": {"id": "cohere/north-mini-code:free", "image": False, "role": "Code, text, and browser DOM tasks"},
    "nemotron": {"id": "nvidia/nemotron-3-super-120b-a12b:free", "image": False, "role": "Reasoning, research, and service diagnostics"},
    "dots": {"id": "dots-studio/dots-3-note-preview:free", "image": True, "role": "Alternative image and document reader"},
    "omni": {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "image": True, "role": "Alternative visual model; audio/video transport unverified"},
    "apodex": {"id": "apodex/apodex-1.1-mini:free", "image": False, "role": "Experimental research candidate"},
    "free": {"id": "openrouter/free", "image": True, "role": "Explicit nondeterministic free router"},
}
IMAGE_PROFILES = {"observe", "desktop", "artifacts", "full", "mobile", "mobile-observe"}
PROFILES = IMAGE_PROFILES | {"workspace", "browser", "browsentic", "research", "services", "services-write", "semantic", "headless", "evidence", "reverse", "reverse-extended"}


class ModelPolicyError(ValueError):
    """A requested route cannot be proved eligible under the current policy."""


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def resolve_alias(value: str) -> tuple[str, dict]:
    if not isinstance(value, str):
        raise ModelPolicyError("Model must be a reviewed alias or exact OpenRouter reference")
    if temporary.is_temporary(value):
        lease = temporary.find(value, require_active=False)
        return temporary.selector(lease), {"id": lease["model_id"], "image": True,
                                           "role": "Explicit expiring model offer"}
    if gateway_policy.is_gateway_model(value):
        alias = gateway_policy.gateway_alias(value)
        return "gateway:" + alias, REGISTRY[alias]
    if is_local_model(value):
        if __package__:
            from . import local_model_runtime as runtime
        else:
            import local_model_runtime as runtime
        model = runtime.configured_model_name(ROOT) if value == "local" else value.removeprefix("ollama/")
        return "local", {"id": model, "image": False, "role": "Explicit offline Ollama text and tool tasks"}
    catalog_id = value.removeprefix("open_router/")
    for alias, entry in REGISTRY.items():
        if value == alias or catalog_id == entry["id"]:
            return alias, entry
    raise ModelPolicyError("Unknown model; choose a reviewed alias from: " + ", ".join([*REGISTRY, "local"]))


def known_model_ref(value: str) -> bool:
    """Validate historical references without making a current availability claim."""
    if temporary.known_reference(value):
        return True
    return isinstance(value, str) and (any(value == "open_router/" + entry["id"] for entry in REGISTRY.values())
                                      or (value.startswith("ollama/") and is_local_model(value))
                                      or gateway_policy.is_gateway_model(value))


def is_local_model(value: str | None) -> bool:
    """Recognize only the explicit local alias and our managed Ollama model."""
    if value == "local":
        return True
    if not isinstance(value, str) or not value.startswith("ollama/"):
        return False
    if __package__:
        from .local_model_runtime import MODEL, IMPORTED_MODEL
    else:
        from local_model_runtime import MODEL, IMPORTED_MODEL
    return value in {"ollama/" + MODEL, "ollama/" + IMPORTED_MODEL}


def local_config_fingerprint(config: dict) -> str:
    """Bind an inference process to one endpoint, weight digest, and capacity."""
    bound = {key: config[key] for key in ("provider", "base_url", "model", "model_digest", "context_length", "max_completion_tokens")}
    return hashlib.sha256(json.dumps(bound, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _select_local(model_name: str, profile: str, *, offline: bool, needs_image: bool) -> dict:
    if needs_image:
        raise ModelPolicyError("The local route supports text and tools only; select a text-only capability profile")
    if __package__:
        from . import local_model_runtime as runtime
    else:
        import local_model_runtime as runtime
    try:
        config = runtime.load_config(root=ROOT) if offline else runtime.verify_config(root=ROOT)
    except runtime.LocalModelError as error:
        raise ModelPolicyError(str(error)) from None
    ref = "ollama/" + config["model"]
    if model_name not in {"local", ref}:
        raise ModelPolicyError("Requested local model does not match the managed installation")
    fingerprint = local_config_fingerprint(config)
    binding = {key: config[key] for key in ("base_url", "model", "model_digest", "context_length", "max_completion_tokens")}
    return {
        "alias": "local", "catalog_id": config["model"], "fcc_model": ref,
        "requested_model": model_name, "profile": profile, "required_capabilities": ["text", "tools"],
        "nondeterministic": False, "experimental": True, "runtime_scope": "local_only",
        "resolved_upstream_model": None, "resolved_upstream_provider": None,
        "resolution_provenance": "local installed model metadata; not proof of a completed inference",
        "configured_fallbacks": [], "verified": not offline, "inference_allowed": not offline,
        "input_modalities": ["text"], "supported_parameters": ["tools", "tool_choice"],
        "local_config_sha256": fingerprint, "local_runtime": {**binding, "config_sha256": fingerprint},
        "context_limits": {"context_length": config["context_length"], "max_completion_tokens": config["max_completion_tokens"],
                           "capacity_provenance": "managed Ollama model num_ctx; checked against local metadata"},
        "catalog": {"source": "local Ollama inventory", "fetched_at": None if offline else config["verified_at"],
                    "age_seconds": None if offline else 0, "fresh": not offline, "sha256": config["model_digest"]},
    }


def default_model(profile: str) -> str:
    if profile not in PROFILES:
        raise ModelPolicyError("Unknown capability profile")
    preferred = temporary.preferred(profile)
    return preferred or ("qwen" if profile in IMAGE_PROFILES else "nemotron" if profile in {"research", "services", "services-write"} else "north")


def _select_temporary(model_name, profile, *, offline, needs_image):
    try:
        lease = temporary.find(model_name)
        if profile not in lease["profiles"]:
            raise temporary.TemporaryModelError("Temporary model is not enabled for this capability profile")
        catalog = {"source": lease["source_url"], "fetched_at": None, "age_seconds": None,
                   "fresh": False, "pricing_verified": False}
        inputs, parameters, pricing = ["text", "image"], ["tools", "tool_choice"], None
        if not offline:
            if lease["provider"] == "ollama_cloud":
                catalog = temporary.ollama_catalog()
                temporary.validate_ollama_capacity(catalog, lease)
            else:
                row, snapshot = temporary.openrouter_row(lease["model_id"], require_image=needs_image)
                inputs, parameters, pricing = row["architecture"]["input_modalities"], row["supported_parameters"], row["pricing"]
                catalog = {"source": temporary.OPENROUTER_SOURCE, "fetched_at": snapshot["fetched_at"],
                           "age_seconds": _snapshot_age(snapshot, time.time()), "fresh": True, "pricing_verified": True,
                           "sha256": snapshot.get("sha256")}
            # A slow catalog request must not extend the offer window.
            lease = temporary.find(model_name)
        return {"alias": temporary.selector(lease), "catalog_id": lease["model_id"],
                "fcc_model": temporary.fcc_model(lease), "requested_model": model_name, "profile": profile,
                "required_capabilities": ["text", "tools"] + (["image"] if needs_image else []),
                "nondeterministic": False, "experimental": True, "configured_fallbacks": [],
                "resolved_upstream_model": None, "resolved_upstream_provider": None,
                "resolution_provenance": "Explicit temporary provider route; actual upstream identity is unverified",
                "verified": not offline, "inference_allowed": not offline, "input_modalities": inputs,
                "supported_parameters": parameters, "pricing": pricing, "catalog": catalog,
                "temporary_runtime": temporary.binding(lease), "runtime_scope": "temporary_cloud_offer",
                "capacity_preset": temporary.capacity_preset(lease),
                "header_timeout_seconds": temporary.header_timeout_seconds(lease),
                **({"reasoning_policy": {"version": 1, "requested_effort": "low",
                                         "thinking_disabled": False, "provider_compliance_verified": False,
                                         "source": temporary.OLLAMA_REASONING_SOURCE}}
                   if temporary.requested_reasoning_effort(lease) is not None else {}),
                "context_limits": {"context_length": lease["context_length"],
                                   "max_completion_tokens": lease["max_completion_tokens"],
                                   "capacity_provenance": "Conservative host ceilings; not a measured model maximum"}}
    except (temporary.TemporaryModelError, OSError) as error:
        raise ModelPolicyError(str(error) if isinstance(error, temporary.TemporaryModelError)
                               else "Temporary-model catalog unavailable; inference is blocked") from None


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _snapshot_age(snapshot: dict, timestamp: float) -> float:
    try:
        fetched = dt.datetime.fromisoformat(snapshot["fetched_at"])
        if fetched.tzinfo is None:
            raise ValueError("Missing timezone")
        age = timestamp - fetched.timestamp()
        if age < -60 or snapshot.get("source") != CATALOG_URL or snapshot.get("schema_version") != 1:
            raise ValueError("Invalid catalog provenance")
        if not isinstance(snapshot.get("data"), list) or not snapshot["data"]:
            raise ValueError("Empty catalog")
        return max(0.0, age)
    except (KeyError, TypeError, ValueError) as error:
        raise ModelPolicyError("Invalid cached model catalog; refresh it") from error


def _strict_json(raw: bytes | str) -> object:
    """Reject ambiguous fields and numeric loss before evaluating free prices."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON field")
            result[key] = value
        return result

    def number(value):
        parsed = float(value)
        if not math.isfinite(parsed) or (parsed == 0 and Decimal(value) != 0):
            raise ValueError("Nonfinite or underflowed JSON number")
        return parsed

    def constant(_value):
        raise ValueError("Nonfinite JSON constant")

    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_float=number, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError, OverflowError, InvalidOperation):
        raise ModelPolicyError("Provider metadata or response contains invalid or ambiguous JSON") from None


def _cached_catalog(path: Path) -> object:
    # O_NONBLOCK lets us reject a FIFO without waiting for a writer. Check the
    # opened descriptor rather than a racy pre-open path stat.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ModelPolicyError("Cached model catalog must be a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(MAX_CATALOG_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_CATALOG_BYTES:
        raise ModelPolicyError("Cached model catalog exceeded its size limit")
    return _strict_json(raw)


def _response_body(response, maximum: int) -> bytes:
    """Keep sized reads bounded without accepting truncated HTTP framing."""
    expected = getattr(response, "length", None)
    if expected is not None and expected > maximum:
        raise ModelPolicyError("Provider response exceeded its size limit")
    raw = response.read(maximum + 1)
    if len(raw) > maximum:
        raise ModelPolicyError("Provider response exceeded its size limit")
    if expected is not None and len(raw) != expected:
        raise ModelPolicyError("Provider response ended before its declared length")
    return raw


def load_catalog(*, refresh: bool = False, cache_path: Path | None = None, now: float | None = None) -> dict:
    """Return a fresh catalog, fetching once when absent/stale; never use stale data."""
    path = Path(cache_path) if cache_path is not None else DEFAULT_CACHE
    timestamp = time.time() if now is None else now
    if not refresh:
        try:
            snapshot = _cached_catalog(path)
            if _snapshot_age(snapshot, timestamp) <= MAX_CATALOG_AGE:
                return snapshot
        except (OSError, ValueError, TypeError):
            pass
    request = urllib.request.Request(CATALOG_URL, headers={"Accept": "application/json", "User-Agent": "claude-harness-model-policy/1"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.geturl() != CATALOG_URL:
                raise ModelPolicyError("Unexpected catalog redirect")
            raw = _response_body(response, MAX_CATALOG_BYTES)
        value = _strict_json(raw)
        if not isinstance(value, dict) or not isinstance(value.get("data"), list) or not value["data"]:
            raise ModelPolicyError("Model catalog has no model rows")
        snapshot = {"schema_version": 1, "source": CATALOG_URL, "fetched_at": dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).isoformat(), "sha256": hashlib.sha256(raw).hexdigest(), "data": value["data"]}
        _atomic_json(path, snapshot)
        return snapshot
    except (OSError, ValueError, HTTPException, urllib.error.URLError) as error:
        raise ModelPolicyError("Fresh OpenRouter catalog unavailable; inference is blocked (no stale or paid fallback)") from error


def _zero_prices(pricing: object) -> None:
    if not isinstance(pricing, dict) or not {"prompt", "completion"}.issubset(pricing):
        raise ModelPolicyError("Missing prompt/completion pricing")
    for key, value in pricing.items():
        # Future pricing structures require explicit review. Even zero nested
        # overrides are rejected until their interpretation is implemented.
        if isinstance(value, (dict, list, bool)) or value is None:
            raise ModelPolicyError("Unrecognized pricing structure")
        try:
            amount = Decimal(str(value))
            if not amount.is_finite() or amount != 0:
                raise ModelPolicyError("Every advertised price must be exactly zero")
        except InvalidOperation as error:
            raise ModelPolicyError("Unknown pricing value") from error


def select_model(model_name: str | None = None, profile: str = "observe", *, refresh: bool = False, cache_path: Path | None = None, offline: bool = False, require_image: bool | None = None, snapshot: dict | None = None) -> dict:
    """Select one fixed route. Offline results are plans and cannot authorize inference."""
    if profile not in PROFILES:
        raise ModelPolicyError("Unknown capability profile")
    default = default_model(profile) if model_name is None else model_name
    needs_image = profile in IMAGE_PROFILES if require_image is None else require_image
    if temporary.is_temporary(model_name or default):
        return _select_temporary(model_name or default, profile, offline=offline, needs_image=needs_image)
    if gateway_policy.is_gateway_model(model_name):
        try:
            core = select_model(gateway_policy.gateway_alias(model_name), profile, refresh=refresh,
                                cache_path=cache_path, offline=offline, require_image=require_image, snapshot=snapshot)
            return gateway_policy.bind_selection(core, model_name)
        except gateway_policy.GatewayPolicyError as error:
            raise ModelPolicyError(str(error)) from None
    if is_local_model(model_name):
        if refresh or cache_path is not None or snapshot is not None:
            raise ModelPolicyError("OpenRouter catalog options do not apply to the local route")
        return _select_local(model_name, profile, offline=offline, needs_image=needs_image)
    if require_image is not None:
        default = "qwen" if require_image else "nemotron" if profile in {"research", "services", "services-write"} else "north"
    alias, entry = resolve_alias(model_name or default)
    selected = {"alias": alias, "catalog_id": entry["id"], "fcc_model": "open_router/" + entry["id"], "requested_model": model_name or default, "profile": profile, "required_capabilities": ["text", "tools"] + (["image"] if needs_image else []), "nondeterministic": alias == "free", "experimental": alias == "apodex", "resolved_upstream_model": None, "resolved_upstream_provider": None, "resolution_provenance": "unknown; requested route is not upstream evidence", "configured_fallbacks": []}
    if offline:
        if needs_image and not entry["image"]:
            raise ModelPolicyError("Selected model does not support the required image capability")
        return {**selected, "verified": False, "catalog": {"source": "reviewed registry", "fetched_at": None, "age_seconds": None, "fresh": False}, "input_modalities": ["text"] + (["image"] if entry["image"] else []), "inference_allowed": False}
    snapshot = snapshot if snapshot is not None else load_catalog(refresh=refresh, cache_path=cache_path)
    age = _snapshot_age(snapshot, time.time())
    if age > MAX_CATALOG_AGE:
        raise ModelPolicyError("Model catalog is stale; refresh required before inference")
    rows = [row for row in snapshot["data"] if isinstance(row, dict) and row.get("id") == entry["id"]]
    if len(rows) != 1:
        raise ModelPolicyError("Selected model is unavailable or ambiguous in the current catalog; inspect bin/models list and explicitly select an eligible reviewed alias (visual candidates: omni, dots)")
    row = rows[0]
    _zero_prices(row.get("pricing"))
    architecture = row.get("architecture", {})
    inputs = architecture.get("input_modalities", []) if isinstance(architecture, dict) else []
    outputs = architecture.get("output_modalities", []) if isinstance(architecture, dict) else []
    parameters = row.get("supported_parameters", [])
    if not isinstance(inputs, list) or not isinstance(outputs, list) or not isinstance(parameters, list) or "text" not in inputs or "text" not in outputs or "tools" not in parameters or "tool_choice" not in parameters:
        raise ModelPolicyError("Selected model lacks verified text, tools, or tool_choice support")
    if needs_image and "image" not in inputs:
        raise ModelPolicyError("Selected model lacks verified image input support")
    try:
        limits = catalog_limits(row)
    except ContextBudgetError as error:
        raise ModelPolicyError(str(error)) from error
    return {**selected, "context_limits": limits, "tokenizer": architecture.get("tokenizer"), "hugging_face_id": row.get("hugging_face_id"), "verified": True, "inference_allowed": True, "input_modalities": inputs, "supported_parameters": parameters, "pricing": row["pricing"], "catalog": {"source": snapshot["source"], "fetched_at": snapshot["fetched_at"], "age_seconds": round(age, 3), "fresh": True, "sha256": snapshot.get("sha256")}}


def custom_headers(selection: dict, run_id: str) -> str:
    if not known_model_ref(selection.get("fcc_model")) or not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ModelPolicyError("Invalid per-run routing metadata")
    return f"{MODEL_HEADER}: {selection['fcc_model']}\n{RUN_HEADER}: {run_id}"


def record_health(event: dict, *, path: Path | None = None) -> None:
    """Append only reviewed scalar metadata under an interprocess lock."""
    allowed = {"run_id", "kind", "request_kind", "alias", "catalog_id", "fcc_model", "status", "http_status", "elapsed_seconds", "tool_roundtrip", "image_check", "resolved_upstream_model", "resolved_upstream_provider", "resolution_provenance", "error_type", "catalog_fetched_at", "rate_limit_origin", "provider_dispatch_observed", "context_policy_version", "context_estimator", "context_stage", "context_length", "input_token_estimate", "output_token_reserve", "uncertainty_token_reserve", "input_token_allowance", "estimated_remaining_tokens", "image_count", "image_token_reserve", "text_json_bytes", "converted_text_json_bytes"}
    allowed.update({"tokenizer_status", "tokenizer_method", "tokenizer_backend", "tokenizer_fingerprint",
                    "tokenizer_source", "tokenizer_exact_request", "tokenizer_anthropic_json_tokens",
                    "tokenizer_converted_json_tokens", "local_config_sha256", "local_model_digest", "local_only"})
    allowed.update(RESPONSE_HEALTH_KEYS)
    allowed.update({"gateway_config_sha256", "gateway_only", "gateway_attempt_count", "gateway_dispatch_observed",
                    "gateway_http_status", "gateway_retry_after_seconds", "gateway_reported_provider", "gateway_reported_model",
                    "gateway_metadata_status", "gateway_metadata_provenance", "request_observation_id",
                    "gateway_retry_after_observed_at", "gateway_route_metadata", "gateway_retry_blocked", "gateway_transport_status"})
    allowed.update({"temporary_attempt_count", "temporary_dispatch_observed", "temporary_http_status",
                    "temporary_transport_status", "temporary_lease_id", "temporary_reasoning_policy_version",
                    "temporary_requested_reasoning_effort", "temporary_wire_reasoning_effort"})
    safe = {key: value for key, value in event.items() if key in allowed and (value is None or isinstance(value, (str, int, float, bool)))}
    safe = {key: value[:256] if isinstance(value, str) else value for key, value in safe.items()}
    safe["recorded_at"] = utc_now()
    target = Path(path) if path is not None else DEFAULT_HEALTH
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(json.dumps(safe, ensure_ascii=False) + "\n")
        stream.flush()


def _probe_image(rgb: tuple[int, int, int]) -> str:
    def chunk(kind, data):
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data))
    pixels = b"".join(b"\0" + bytes(rgb) * 64 for _ in range(64))
    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!2I5B", 64, 64, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    return base64.b64encode(raw).decode("ascii")


def proxy_auth_headers() -> dict:
    """Read existing FCC proxy authentication in memory, without migrating settings."""
    try:
        from free_claude_code.config.env_files import dotenv_values_from_file
        from free_claude_code.config.paths import managed_env_path
        from free_claude_code.config.loader import compose_settings_snapshot
    except ImportError as error:
        raise ModelPolicyError("Probe needs the installed FCC Python; invoke bin/models probe") from error
    managed = managed_env_path()
    values = dotenv_values_from_file(managed) if managed.is_file() else {}
    settings = compose_settings_snapshot(values, dict(os.environ)).settings
    return {"Authorization": "Bearer " + settings.proxy_auth_token} if settings.proxy_auth_enabled else {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ModelPolicyError("Local proxy redirects are not allowed")


def _probe_content(envelope: object) -> list[dict]:
    """Validate untrusted provider response shapes before inspecting their values."""
    if not isinstance(envelope, dict) or not isinstance(envelope.get("content"), list):
        raise ModelPolicyError("Probe response must contain a list of content blocks")
    blocks = envelope["content"]
    if any(not isinstance(block, dict) or not isinstance(block.get("type"), str) for block in blocks):
        raise ModelPolicyError("Probe content blocks must be typed objects")
    if any(block["type"] == "text" and not isinstance(block.get("text"), str) for block in blocks):
        raise ModelPolicyError("Probe text blocks must contain strings")
    return blocks


def probe_model(model_name: str, *, port: int | None = None, image: bool = False, timeout: float = 60, cache_path: Path | None = None, health_path: Path | None = None) -> dict:
    """Send at most two synthetic requests; never execute a tool or replay an action."""
    if port is None:
        port = 18083 if is_local_model(model_name) else 18084 if gateway_policy.is_gateway_model(model_name) else 18082
    if not 1024 <= port <= 65535 or not 1 <= timeout <= 120:
        raise ModelPolicyError("Probe requires port 1024..65535 and timeout 1..120 seconds")
    selection = select_model(model_name, "observe" if image else "workspace", cache_path=cache_path)
    run_id = "probe-" + secrets.token_hex(8)
    gateway = gateway_policy.is_gateway_model(model_name)
    auth = {"Authorization": "Bearer freecc"} if is_local_model(model_name) or gateway else proxy_auth_headers()
    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01", MODEL_HEADER: selection["fcc_model"], RUN_HEADER: run_id, **auth}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    started = time.monotonic()
    result = {"kind": "protocol_probe", "request_kind": "inference", "run_id": run_id, "alias": selection["alias"], "catalog_id": selection["catalog_id"], "fcc_model": selection["fcc_model"], "status": "failed", "tool_roundtrip": False, "image_check": None, "resolved_upstream_model": None, "resolved_upstream_provider": None, "resolution_provenance": "FCC response model may echo request; upstream identity is unknown", "catalog_fetched_at": selection["catalog"]["fetched_at"], "provider_dispatch_observed": None}

    def call(body):
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise TimeoutError("Probe deadline exceeded")
        request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", data=json.dumps(body).encode(), headers=headers)
        with opener.open(request, timeout=remaining) as response:
            raw = _response_body(response, 1024 * 1024)
            result["http_status"] = response.status
            return _strict_json(raw)

    try:
        if is_local_model(model_name) or gateway:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/_harness/status")
            with opener.open(request, timeout=timeout) as response:
                raw_status = _response_body(response, 65536)
            status = _strict_json(raw_status)
            if gateway:
                if (not isinstance(status, dict) or status.get("gateway_only") is not True
                        or status.get("gateway_model_protocol") != 1
                        or status.get("gateway_config_sha256") != selection["gateway_config_sha256"]
                        or status.get("configured_fallbacks") != []):
                    raise ModelPolicyError("Probe requires the matching gateway-only proxy")
            elif (not isinstance(status, dict) or status.get("local_only") is not True or status.get("local_model_protocol") != 1
                    or status.get("local_config_sha256") != selection["local_config_sha256"]
                    or status.get("local_model") != selection["fcc_model"]
                    or status.get("configured_fallbacks") != []):
                raise ModelPolicyError("Probe requires the matching local-only proxy")
        task = 'Call read_probe once, then return only JSON with exact key "nonce" containing the nonce received from its result.' + (' Add exact key "color" containing the dominant color of its image: red, green, or blue.' if image else "")
        messages = [{"role": "user", "content": task}]
        tools = [{"name": "read_probe", "description": "Read synthetic test evidence", "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}]
        first = call({"model": "haiku", "max_tokens": 2048, "stream": False, "messages": messages, "tools": tools, "tool_choice": {"type": "tool", "name": "read_probe"}})
        blocks = _probe_content(first)
        calls = [block for block in blocks if block.get("type") == "tool_use"]
        if len(calls) != 1 or calls[0].get("name") != "read_probe" or calls[0].get("input") != {} or not isinstance(calls[0].get("id"), str) or not calls[0]["id"]:
            raise ModelPolicyError("Model did not emit the expected synthetic tool call")
        nonce = secrets.token_hex(6)
        content = [{"type": "text", "text": json.dumps({"nonce": nonce})}]
        color = None
        if image:
            color, rgb = secrets.choice([("red", (240, 0, 0)), ("green", (0, 210, 0)), ("blue", (0, 0, 240))])
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _probe_image(rgb)}})
        messages += [{"role": "assistant", "content": blocks}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": calls[0]["id"], "content": content}]}]
        second = call({"model": "sonnet", "max_tokens": 2048, "stream": False, "messages": messages, "tools": tools, "tool_choice": {"type": "none"}})
        answer = _strict_json("".join(block["text"] for block in _probe_content(second) if block["type"] == "text"))
        if not isinstance(answer, dict):
            raise ModelPolicyError("Probe final JSON must be an object")
        result["tool_roundtrip"] = answer.get("nonce") == nonce
        result["image_check"] = answer.get("color") == color if image else None
        result["status"] = "passed" if result["tool_roundtrip"] and result["image_check"] is not False else "failed"
    except urllib.error.HTTPError as error:
        result.update(http_status=error.code, error_type="HTTPError", status="rate_limited" if error.code == 429 else "failed")
        if error.code == 429:
            result["rate_limit_origin"] = "unknown_upstream_or_fcc_recovery"
        error.close()
    except (OSError, ValueError, HTTPException, KeyError, TypeError) as error:
        result["error_type"] = type(error).__name__
        if isinstance(error, TimeoutError):
            result["status"] = "timeout"
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    record_health(result, path=health_path)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "refresh", "select", "probe", "health"])
    parser.add_argument("--model", default=None, help="Reviewed alias or exact model ID")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="observe")
    parser.add_argument("--offline", action="store_true", help="Structural planning only; cannot prove availability or authorize inference")
    parser.add_argument("--image", action="store_true", help="Include an image inside the synthetic tool result")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--run-id", help="filter recorded health by exact run ID")
    parser.add_argument("--limit", type=int, default=20, help="maximum health observations (1..100)")
    parser.add_argument("--health-path", type=Path, default=DEFAULT_HEALTH, help="local health log to inspect")
    args = parser.parse_args()
    if args.action == "health":
        if __package__:
            from . import model_health
        else:
            import model_health
        try:
            value = model_health.summarize_health(args.health_path, run_id=args.run_id,
                                                 model=args.model, limit=args.limit)
        except model_health.ModelHealthError as error:
            raise ModelPolicyError(str(error)) from None
    elif args.action == "probe":
        if args.offline:
            parser.error("A protocol probe cannot be offline")
        value = probe_model(args.model or default_model(args.profile), port=args.port, image=args.image, timeout=args.timeout)
    elif args.action == "select":
        value = select_model(args.model, args.profile, offline=args.offline)
    else:
        snapshot = None if args.offline else load_catalog(refresh=args.action == "refresh")
        rows = []
        for alias, entry in REGISTRY.items():
            try:
                selection = select_model(alias, "workspace", offline=args.offline, snapshot=snapshot)
                rows.append({"alias": alias, "role": entry["role"], **selection})
            except ModelPolicyError as error:
                rows.append({"alias": alias, "catalog_id": entry["id"], "available": False, "reason": str(error)})
        try:
            local = select_model("local", "workspace", offline=args.offline)
            rows.append({"role": "Optional local Ollama text and tool tasks", **local})
        except ModelPolicyError as error:
            rows.append({"alias": "local", "available": False, "reason": str(error)})
        if os.environ.get(gateway_policy.CONFIG_ENV):
            try:
                config = gateway_policy.load_config()
                for alias in config["routes"]:
                    name = "gateway:" + alias
                    try:
                        rows.append({"role": "Optional fixed OmniRoute route",
                                     **select_model(name, "workspace", offline=args.offline, snapshot=snapshot)})
                    except ModelPolicyError as error:
                        rows.append({"alias": name, "available": False, "reason": str(error)})
            except gateway_policy.GatewayPolicyError as error:
                rows.append({"alias": "gateway", "available": False, "reason": str(error)})
        value = {"models": rows, "max_catalog_age_seconds": MAX_CATALOG_AGE}
    print(json.dumps(value, indent=2))
    return 0 if args.action != "probe" or value["status"] == "passed" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ModelPolicyError, OSError) as error:
        print(json.dumps({"error": str(error), "inference_allowed": False}))
        raise SystemExit(2)
