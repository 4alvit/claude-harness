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
    from .context_budget import ContextBudgetError, FCC_DEFAULT_OUTPUT_TOKENS, catalog_limits
    from . import gateway_policy
    from . import temporary_model_policy as temporary
    from .routing_observation import HEALTH_KEYS as RESPONSE_HEALTH_KEYS
else:
    from context_budget import ContextBudgetError, FCC_DEFAULT_OUTPUT_TOKENS, catalog_limits
    import gateway_policy
    import temporary_model_policy as temporary
    from routing_observation import HEALTH_KEYS as RESPONSE_HEALTH_KEYS

ROOT = Path(__file__).resolve().parents[1]
CATALOG_URL = "https://openrouter.ai/api/v1/models"
NVIDIA_NIM_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
# Free NVIDIA NIM models reviewed for tool-calling repair runs. These are used
# only as a same-run failover target when every configured OpenRouter key is
# cooling down or exhausted; capacity values are conservative.
NVIDIA_NIM_MODEL_ORDER = (
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "z-ai/glm-5.3-flash",
    "moonshotai/kimi-k3.1-pro",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
)
NVIDIA_NIM_CONTEXT_LIMITS = {
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"context_length": 131072, "max_completion_tokens": 32768},
    "nvidia/nemotron-3.5-lightning-30b-a3b": {"context_length": 131072, "max_completion_tokens": 32768},
    "z-ai/glm-5.3-flash": {"context_length": 131072, "max_completion_tokens": 32768},
    "moonshotai/kimi-k3.1-pro": {"context_length": 131072, "max_completion_tokens": 32768},
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": {"context_length": 131072, "max_completion_tokens": 32768},
}
# OpenRouter free model ID -> the same vendor model served directly by NVIDIA NIM.
NVIDIA_NIM_FREE_ROUTE_MAP = {
    "nvidia/nemotron-3.5-super-vl:free": "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-lightning:free": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    "z-ai/glm-5.3:free": "z-ai/glm-5.3-flash",
}
DEFAULT_CACHE = ROOT / ".state" / "models" / "catalog.json"
DEFAULT_HEALTH = ROOT / ".state" / "models" / "health.jsonl"
DEFAULT_AUTO_FREE_ROTATION = ROOT / ".state" / "models" / "automatic-free-rotation.json"
MAX_AUTO_FREE_ROTATION_BYTES = 4 * 1024 * 1024
MAX_AUTO_FREE_POOLS = 8
MAX_AUTO_FREE_ASSIGNMENTS = 1024
MAX_CATALOG_AGE = 6 * 3600
MAX_CATALOG_BYTES = 12 * 1024 * 1024
ROUTING_PROTOCOL = 1
MODEL_HEADER = "X-Harness-Model"
RUN_HEADER = "X-Harness-Run-ID"
RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
FREE_MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}/[A-Za-z0-9][A-Za-z0-9._-]{0,119}:free\Z")
AUTOMATIC_FREE_MAX_ATTEMPTS = 4  # Original route plus at most three exact free alternatives.
AUTOMATIC_FREE_MAX_ALTERNATES = AUTOMATIC_FREE_MAX_ATTEMPTS - 1
REGISTRY = {
    "qwen": {"id": "qwen/qwen3.8-27b:free", "image": True, "role": "Visual tasks and desktop observations"},
    "north": {"id": "cohere/north-mini-code:free", "image": False, "role": "Code, text, and browser DOM tasks"},
    "nemotron": {"id": "nvidia/nemotron-3-super-120b-a12b:free", "image": False, "role": "Reasoning, research, and service diagnostics"},
    "dots": {"id": "dots-studio/dots-3-note-preview:free", "image": True, "role": "Alternative image and document reader"},
    "omni": {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "image": True, "role": "Alternative visual model; audio/video transport unverified"},
    "apodex": {"id": "apodex/apodex-1.1-mini:free", "image": False, "role": "Experimental research candidate"},
    "free": {"id": "openrouter/free", "image": True, "role": "Explicit nondeterministic free router"},
}
IMAGE_PROFILES = {"observe", "desktop", "artifacts", "full", "mobile", "mobile-observe", "device", "device-observe"}
PROFILES = IMAGE_PROFILES | {"kronos", "kronos-forecast", "workspace", "workspace-graphify", "browser", "browsentic", "research", "research-public", "services", "services-write", "graphify", "semantic", "headless", "evidence", "reverse", "reverse-extended", "acestream-study"}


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
    if is_exact_free_model_id(catalog_id):
        return "catalog", {"id": catalog_id, "image": False,
                            "role": "Exact model discovered in the free catalog"}
    raise ModelPolicyError("Unknown model; choose a reviewed alias, an exact :free catalog ID, or local")


def known_model_ref(value: str) -> bool:
    """Validate historical references without making a current availability claim."""
    if temporary.known_reference(value):
        return True
    return isinstance(value, str) and (any(value == "open_router/" + entry["id"] for entry in REGISTRY.values())
                                      or (value.startswith("open_router/") and is_exact_free_model_id(value.removeprefix("open_router/")))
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
            elif lease["provider"] == "open_router":
                row, snapshot = temporary.openrouter_row(lease["model_id"], require_image=needs_image)
                inputs, parameters, pricing = row["architecture"]["input_modalities"], row["supported_parameters"], row["pricing"]
                catalog = {"source": temporary.OPENROUTER_SOURCE, "fetched_at": snapshot["fetched_at"],
                           "age_seconds": _snapshot_age(snapshot, time.time()), "fresh": True, "pricing_verified": True,
                           "sha256": snapshot.get("sha256")}
            elif lease["provider"] == "zenmux":
                # The slug and API contract are pinned to the reviewed ZenMux
                # model page. We deliberately do not claim a live account or
                # provider-availability check here.
                catalog = {"source": temporary.ZENMUX_SOURCE, "fetched_at": None,
                           "age_seconds": None, "fresh": False, "pricing_verified": False,
                           "capability_evidence": "official_model_page"}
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


def _free_catalog_row_limits(row: dict, *, require_image: bool,
                             input_token_estimate: int, output_tokens: int,
                             continued: bool) -> dict | None:
    """Validate one exact, zero-priced catalog entry against request needs."""
    if not is_exact_free_model_id(row.get("id")):
        return None
    _zero_prices(row.get("pricing"))
    architecture = row.get("architecture")
    parameters = row.get("supported_parameters")
    if not isinstance(architecture, dict) or not isinstance(parameters, list):
        return None
    inputs, outputs = architecture.get("input_modalities"), architecture.get("output_modalities")
    if (not isinstance(inputs, list) or not isinstance(outputs, list)
            or "text" not in inputs or "text" not in outputs
            or "tools" not in parameters or "tool_choice" not in parameters
            or (require_image and "image" not in inputs)):
        return None
    limits = catalog_limits(row)
    capacity, completion = limits["context_length"], limits["max_completion_tokens"]
    if type(capacity) is not int or type(completion) is not int or completion < output_tokens:
        return None
    margin = max(4096, math.ceil(capacity * 0.15))
    allowance = max(0, capacity - output_tokens - margin)
    if not continued:
        allowance = min(allowance, capacity // 2)
    return limits if input_token_estimate <= allowance else None


def _auto_free_candidates(snapshot: dict, *, require_image: bool,
                          input_token_estimate: int, output_tokens: int,
                          continued: bool) -> list[dict]:
    """Return unique exact-free rows that meet one run's advertised budget."""
    rows_by_id: dict[str, list[dict]] = {}
    for row in snapshot["data"]:
        if isinstance(row, dict) and is_exact_free_model_id(row.get("id")):
            rows_by_id.setdefault(row["id"], []).append(row)
    candidates = []
    for model_id, rows in rows_by_id.items():
        if len(rows) != 1:
            continue
        try:
            limits = _free_catalog_row_limits(rows[0], require_image=require_image,
                                              input_token_estimate=input_token_estimate,
                                              output_tokens=output_tokens,
                                              continued=continued)
        except (ModelPolicyError, ContextBudgetError, TypeError, ValueError):
            continue
        if limits is not None:
            candidates.append(rows[0])
    return sorted(candidates, key=lambda row: row["id"])


def _rotation_state(path: Path) -> tuple[dict, object]:
    """Load private route assignments while holding an adjacent process lock."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.parent.stat().st_uid != os.getuid():
        raise ModelPolicyError("Automatic model-rotation state directory must be owned and real")
    path.parent.chmod(0o700)
    lock_file = None
    try:
        lock_fd = os.open(path.with_name(path.name + ".lock"),
                          os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        lock_info = os.fstat(lock_fd)
        if not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.getuid():
            os.close(lock_fd)
            raise ModelPolicyError("Automatic model-rotation lock is not an owned regular file")
        os.fchmod(lock_fd, 0o600)
        lock_file = os.fdopen(lock_fd, "a+")
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ModelPolicyError("Automatic model-rotation state must not be a symlink")
        if not path.exists():
            state = {"schema_version": 1, "pools": {}}
        else:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077 or info.st_size > MAX_AUTO_FREE_ROTATION_BYTES):
                    raise ModelPolicyError("Automatic model-rotation state is not a bounded owned regular file")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    raw = stream.read(MAX_AUTO_FREE_ROTATION_BYTES + 1)
            finally:
                os.close(fd)
            if len(raw) > MAX_AUTO_FREE_ROTATION_BYTES:
                raise ModelPolicyError("Automatic model-rotation state exceeds its byte limit")
            state = _strict_json(raw)
            if (not isinstance(state, dict) or set(state) != {"schema_version", "pools"}
                    or type(state["schema_version"]) is not int or state["schema_version"] != 1
                    or not isinstance(state["pools"], dict)
                    or len(state["pools"]) > MAX_AUTO_FREE_POOLS):
                raise ModelPolicyError("Automatic model-rotation state has an unknown schema")
            for pool_id, pool in state["pools"].items():
                if (not isinstance(pool_id, str) or not re.fullmatch(r"[0-9a-f]{64}", pool_id)
                        or not isinstance(pool, dict) or set(pool) != {"next_index", "assignments"}
                        or type(pool["next_index"]) is not int
                        or not 0 <= pool["next_index"] <= 2**63 - 1
                        or not isinstance(pool["assignments"], dict)
                        or len(pool["assignments"]) > MAX_AUTO_FREE_ASSIGNMENTS):
                    raise ModelPolicyError("Automatic model-rotation pool state is malformed")
                for key_hash, assignment in pool["assignments"].items():
                    if (not isinstance(key_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", key_hash)
                            or not isinstance(assignment, dict)
                            or set(assignment) != {"model_id", "ordinal"}
                            or not is_exact_free_model_id(assignment["model_id"])
                            or type(assignment["ordinal"]) is not int
                            or not 1 <= assignment["ordinal"] <= 2**63 - 1):
                        raise ModelPolicyError("Automatic model-rotation assignment is malformed")
        return state, lock_file
    except (OSError, ValueError) as error:
        if lock_file is not None:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
            finally:
                lock_file.close()
        if isinstance(error, ModelPolicyError):
            raise
        raise ModelPolicyError("Automatic model-rotation state is unavailable; inspect it before retrying") from None


def _persist_rotation_state(path: Path, state: dict) -> None:
    fd, temporary_path = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, separators=(",", ":"), allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(temporary_path).unlink(missing_ok=True)


def _assign_auto_free_route(candidates: list[dict], *, snapshot_sha256: str,
                            rotation_key: str, path: Path | None = None) -> dict:
    """Round-robin exact free routes across independent, idempotent runs."""
    if (not isinstance(rotation_key, str) or not rotation_key or len(rotation_key) > 256
            or not isinstance(snapshot_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", snapshot_sha256)
            or not candidates):
        raise ModelPolicyError("Automatic free-model assignment requires an eligible pool and stable run key")
    identifiers = [row["id"] for row in candidates]
    if len(set(identifiers)) != len(identifiers) or any(not is_exact_free_model_id(value) for value in identifiers):
        raise ModelPolicyError("Automatic free-model pool contains ambiguous routes")
    pool_id = hashlib.sha256(json.dumps({"catalog": snapshot_sha256, "models": identifiers},
                                        separators=(",", ":")).encode()).hexdigest()
    assignment_key = hashlib.sha256(rotation_key.encode()).hexdigest()
    target = Path(path) if path is not None else DEFAULT_AUTO_FREE_ROTATION
    state, lock_file = _rotation_state(target)
    try:
        pools = state["pools"]
        pool = pools.setdefault(pool_id, {"next_index": 0, "assignments": {}})
        assignments = pool["assignments"]
        previous = assignments.get(assignment_key)
        if previous is not None and previous["model_id"] in identifiers:
            selected, ordinal = previous["model_id"], previous["ordinal"]
        else:
            index = pool["next_index"] % len(identifiers)
            selected = identifiers[index]
            pool["next_index"] += 1
            ordinal = pool["next_index"]
            assignments[assignment_key] = {"model_id": selected, "ordinal": ordinal}
            while len(assignments) > MAX_AUTO_FREE_ASSIGNMENTS:
                assignments.pop(next(iter(assignments)))
        pools.pop(pool_id, None)
        pools[pool_id] = pool
        while len(pools) > MAX_AUTO_FREE_POOLS:
            pools.pop(next(iter(pools)))
        _persist_rotation_state(target, state)
        return {"model_id": selected, "ordinal": ordinal, "pool_size": len(identifiers),
                "pool_sha256": pool_id, "assignment_policy": "round_robin_exact_free_pool_v1"}
    finally:
        fcntl.flock(lock_file, fcntl.LOCK_UN)
        lock_file.close()


def free_catalog_inventory(*, snapshot: dict | None = None) -> dict:
    """List exact free catalog routes eligible for at least a small tool call.

    The result is discovery metadata only. It deliberately excludes the
    nondeterministic ``openrouter/free`` router and does not probe providers.
    """
    snapshot = snapshot if snapshot is not None else load_catalog()
    age = _snapshot_age(snapshot, time.time())
    if age > MAX_CATALOG_AGE:
        raise ModelPolicyError("Model catalog is stale; refresh required before listing eligible routes")
    rows_by_id: dict[str, list[dict]] = {}
    for row in snapshot["data"]:
        if isinstance(row, dict) and is_exact_free_model_id(row.get("id")):
            rows_by_id.setdefault(row["id"], []).append(row)
    models = []
    for model_id, rows in rows_by_id.items():
        if len(rows) != 1:
            continue
        row = rows[0]
        try:
            limits = _free_catalog_row_limits(row, require_image=False,
                                              input_token_estimate=0,
                                              output_tokens=8192, continued=False)
        except (ModelPolicyError, ContextBudgetError, TypeError, ValueError):
            continue
        if limits is None:
            continue
        inputs = row["architecture"]["input_modalities"]
        default_limits = None
        image_default_limits = None
        try:
            default_limits = _free_catalog_row_limits(
                row, require_image=False, input_token_estimate=0,
                output_tokens=FCC_DEFAULT_OUTPUT_TOKENS, continued=False)
            if "image" in inputs:
                image_default_limits = _free_catalog_row_limits(
                    row, require_image=True, input_token_estimate=0,
                    output_tokens=FCC_DEFAULT_OUTPUT_TOKENS, continued=False)
        except (ModelPolicyError, ContextBudgetError, TypeError, ValueError):
            pass
        models.append({"id": model_id, "model_namespace": model_id.split("/", 1)[0],
                       "supports_image": "image" in inputs,
                       "context_length": limits["context_length"],
                       "max_completion_tokens": limits["max_completion_tokens"],
                       "default_text_run_eligible": default_limits is not None,
                       "default_image_run_eligible": image_default_limits is not None,
                       "catalog_price_zero": True})
    models.sort(key=lambda item: item["id"])
    default_text_count = sum(item["default_text_run_eligible"] for item in models)
    default_image_count = sum(item["default_image_run_eligible"] for item in models)
    return {"source": snapshot["source"], "fetched_at": snapshot["fetched_at"],
            "sha256": snapshot.get("sha256"), "age_seconds": round(age, 3),
            "catalog_eligible_count": len(models), "live_probed": False,
            "default_output_tokens": FCC_DEFAULT_OUTPUT_TOKENS,
            "default_text_run_eligible_count": default_text_count,
            "default_image_run_eligible_count": default_image_count,
            "nondeterministic_router_excluded": "openrouter/free", "models": models}


def is_exact_free_model_id(value: object) -> bool:
    """Accept one exact provider/model free route, never OpenRouter's free router."""
    return isinstance(value, str) and bool(FREE_MODEL_ID_RE.fullmatch(value))


def automatic_free_fallback_plan(selection: dict, *, require_image: bool,
                                 input_token_estimate: int, output_tokens: int,
                                 continued: bool, rotation_key: str,
                                 max_alternates: int = AUTOMATIC_FREE_MAX_ALTERNATES) -> dict:
    """Build a small, request-compatible set of exact free routes from a fresh catalog.

    Catalog metadata is only eligibility evidence. This function performs no
    inference or availability probe. The transport still enforces the price
    ceiling and may try an alternative only before returning any response.
    """
    primary = selection.get("catalog_id") if isinstance(selection, dict) else None
    catalog = selection.get("catalog", {}) if isinstance(selection, dict) else {}
    if (not is_exact_free_model_id(primary) or selection.get("nondeterministic") is True
            or not isinstance(catalog, dict) or catalog.get("fresh") is not True):
        return {"enabled": False, "reason": "route_not_exact_free_or_catalog_unverified",
                "primary_model": primary if is_exact_free_model_id(primary) else None,
                "eligible_count": 0, "fallback_models": [], "attempt_limit": 1,
                "catalog_sha256": None}
    if (type(require_image) is not bool or type(input_token_estimate) is not int
            or input_token_estimate < 0 or type(output_tokens) is not int or output_tokens <= 0
            or type(continued) is not bool or not isinstance(rotation_key, str)
            or len(rotation_key) > 256 or type(max_alternates) is not int
            or not 0 <= max_alternates <= AUTOMATIC_FREE_MAX_ALTERNATES):
        raise ModelPolicyError("Invalid automatic free-model fallback request")
    try:
        snapshot = load_catalog()
        age = _snapshot_age(snapshot, time.time())
    except (ModelPolicyError, OSError):
        return {"enabled": False, "reason": "fresh_catalog_unavailable",
                "primary_model": primary, "eligible_count": 0,
                "fallback_models": [], "attempt_limit": 1,
                "catalog_sha256": catalog.get("sha256")}
    if age > MAX_CATALOG_AGE or snapshot.get("sha256") != catalog.get("sha256"):
        return {"enabled": False, "reason": "catalog_snapshot_changed_or_stale",
                "primary_model": primary, "eligible_count": 0,
                "fallback_models": [], "attempt_limit": 1,
                "catalog_sha256": catalog.get("sha256")}

    rows_by_id: dict[str, list[dict]] = {}
    for row in snapshot["data"]:
        if isinstance(row, dict) and is_exact_free_model_id(row.get("id")):
            rows_by_id.setdefault(row["id"], []).append(row)
    eligible: list[tuple[str, str]] = []
    for model_id, rows in rows_by_id.items():
        if model_id == primary or len(rows) != 1:
            continue
        row = rows[0]
        try:
            if _free_catalog_row_limits(row, require_image=require_image,
                                        input_token_estimate=input_token_estimate,
                                        output_tokens=output_tokens,
                                        continued=continued) is None:
                continue
            eligible.append((model_id.split("/", 1)[0], model_id))
        except (ModelPolicyError, ContextBudgetError, TypeError, ValueError):
            continue

    # Rotate across catalog model namespaces per request so repeated outages do not
    # keep trying the same first few model namespaces. Keep every attempt exact and
    # prefer different model namespaces before a second model from one namespace.
    # A model namespace is not evidence of the runtime hosting provider.
    primary_namespace = primary.split("/", 1)[0]
    namespaces: dict[str, list[str]] = {}
    for namespace, model_id in eligible:
        namespaces.setdefault(namespace, []).append(model_id)
    namespace_keys = [key for key in namespaces if key != primary_namespace]
    same_namespace = [key for key in namespaces if key == primary_namespace]
    digest = hashlib.sha256((rotation_key + "\0" + snapshot["sha256"]).encode()).digest()
    namespace_keys.sort(key=lambda key: hashlib.sha256(digest + key.encode()).digest())
    if namespace_keys:
        offset = int.from_bytes(digest[:4], "big") % len(namespace_keys)
        namespace_keys = namespace_keys[offset:] + namespace_keys[:offset]
    namespace_keys.extend(same_namespace)
    for key in namespace_keys:
        namespaces[key].sort(key=lambda model_id: hashlib.sha256(digest + model_id.encode()).digest())
    ordered: list[str] = []
    depth = 0
    while True:
        added = False
        for key in namespace_keys:
            if depth < len(namespaces[key]):
                ordered.append(namespaces[key][depth])
                added = True
        if not added:
            break
        depth += 1
    chosen = ordered[:max_alternates]
    if max_alternates > 0 and namespaces.get(primary_namespace):
        # Reserve the last attempt for the best same-namespace alternative so a
        # namespace-wide failure elsewhere cannot crowd it out of the plan.
        reserved = namespaces[primary_namespace][0]
        chosen = [model_id for model_id in chosen if model_id != reserved][:max_alternates - 1]
        chosen.append(reserved)
    return {"enabled": bool(chosen), "reason": "eligible_exact_free_models" if chosen else "no_eligible_alternates",
            "primary_model": primary, "eligible_count": len(eligible),
            "fallback_models": chosen,
            "attempt_limit": 1 + len(chosen), "catalog_sha256": snapshot.get("sha256"),
            "catalog_fetched_at": snapshot.get("fetched_at"),
            "rotation": "request-scoped model-namespace diversity with same-namespace backup"}


def select_model(model_name: str | None = None, profile: str = "observe", *, refresh: bool = False,
                 cache_path: Path | None = None, offline: bool = False,
                 require_image: bool | None = None, snapshot: dict | None = None,
                 rotation_key: str | None = None, input_token_estimate: int = 0,
                 output_tokens: int = FCC_DEFAULT_OUTPUT_TOKENS,
                 continued: bool = False) -> dict:
    """Select one fixed route. Offline results are plans and cannot authorize inference."""
    if profile not in PROFILES:
        raise ModelPolicyError("Unknown capability profile")
    implicit_default = model_name is None
    default = default_model(profile) if model_name is None else model_name
    needs_image = profile in IMAGE_PROFILES if require_image is None else require_image
    automatic_assignment = None
    if model_name == "auto-free":
        if offline:
            return {"alias": "auto-free", "catalog_id": None, "fcc_model": "auto-free",
                    "requested_model": model_name, "profile": profile,
                    "required_capabilities": ["text", "tools"] + (["image"] if needs_image else []),
                    "nondeterministic": False, "experimental": True, "verified": False,
                    "inference_allowed": False, "configured_fallbacks": [],
                    "catalog": {"source": "OpenRouter public model catalog", "fetched_at": None,
                                "age_seconds": None, "fresh": False},
                    "automatic_selection": {"policy": "round_robin_exact_free_pool_v1",
                                            "eligible_count": None, "selected_model": None}}
        if (type(input_token_estimate) is not int or input_token_estimate < 0
                or type(output_tokens) is not int or output_tokens <= 0
                or type(continued) is not bool):
            raise ModelPolicyError("Automatic free-model context requirements are invalid")
        rotation_key = rotation_key or secrets.token_hex(16)
        snapshot = snapshot if snapshot is not None else load_catalog(refresh=refresh, cache_path=cache_path)
        age = _snapshot_age(snapshot, time.time())
        if age > MAX_CATALOG_AGE:
            raise ModelPolicyError("Model catalog is stale; refresh required before automatic model assignment")
        candidates = _auto_free_candidates(snapshot, require_image=needs_image,
                                          input_token_estimate=input_token_estimate,
                                          output_tokens=output_tokens, continued=continued)
        if not candidates:
            kind = "image-capable " if needs_image else ""
            raise ModelPolicyError(
                f"No exact zero-priced {kind}tool model in the fresh catalog fits this run's advertised context and output budget")
        automatic_assignment = _assign_auto_free_route(
            candidates, snapshot_sha256=snapshot.get("sha256"), rotation_key=rotation_key)
        row = next(candidate for candidate in candidates
                   if candidate["id"] == automatic_assignment["model_id"])
        alias = "auto-free"
        entry = {"id": row["id"], "image": "image" in row["architecture"]["input_modalities"],
                 "role": "Round-robin exact free model assignment for this independent run"}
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
    if require_image is not None and model_name != "auto-free":
        default = "qwen" if require_image else "nemotron" if profile in {"research", "services", "services-write"} else "north"
    if automatic_assignment is None:
        alias, entry = resolve_alias(model_name or default)
    selected = {"alias": alias, "catalog_id": entry["id"], "fcc_model": "open_router/" + entry["id"], "requested_model": model_name or default, "profile": profile, "required_capabilities": ["text", "tools"] + (["image"] if needs_image else []), "nondeterministic": alias == "free", "experimental": alias in {"apodex", "auto-free"}, "resolved_upstream_model": None, "resolved_upstream_provider": None, "resolution_provenance": "unknown; requested route is not upstream evidence", "configured_fallbacks": []}
    if automatic_assignment is not None:
        selected["automatic_selection"] = {**automatic_assignment,
                                            "eligible_count": len(candidates),
                                            "catalog_sha256": snapshot.get("sha256"),
                                            "catalog_price_zero": True,
                                            "live_probed": False}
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
        if implicit_default:
            raise ModelPolicyError(
                "Profile default is unavailable or ambiguous in the current catalog; "
                "select a reviewed model explicitly with --model. Harness will not "
                "switch an implicit default to another provider")
        else:
            raise ModelPolicyError("Selected model is unavailable or ambiguous in the current catalog; inspect bin/models list and select a current exact free route")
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
    if __package__:
        from .provider_error_metadata import safe_metadata, safe_zenmux_request_id
    else:
        from provider_error_metadata import safe_metadata, safe_zenmux_request_id
    allowed = {"run_id", "kind", "request_kind", "alias", "catalog_id", "fcc_model", "status", "http_status", "elapsed_seconds", "tool_roundtrip", "image_check", "resolved_upstream_model", "resolved_upstream_provider", "resolution_provenance", "error_type", "catalog_fetched_at", "rate_limit_origin", "provider_dispatch_observed", "context_policy_version", "context_estimator", "context_stage", "context_pressure_mode", "context_length", "input_token_estimate", "output_token_reserve", "uncertainty_token_reserve", "input_token_allowance", "estimated_remaining_tokens", "image_count", "image_token_reserve", "text_json_bytes", "converted_text_json_bytes"}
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
                    "temporary_primary_stream_bytes_yielded", "temporary_primary_stream_end",
                    "temporary_fallback_stream_bytes_yielded", "temporary_fallback_stream_end",
                    "temporary_requested_reasoning_effort", "temporary_wire_reasoning_effort",
                    "temporary_fallback_attempt_count", "temporary_fallback_attempted_models",
                    "temporary_fallback_selected_model", "temporary_fallback_last_http_status",
                    "temporary_fallback_candidate_count", "temporary_fallback_policy",
                    "temporary_fallback_outcome", "temporary_provider_request_id"})
    allowed.update({"free_failover_policy", "free_failover_primary_model", "free_failover_eligible_count",
                    "free_failover_candidate_count", "free_failover_attempt_count",
                    "free_failover_cooldown_skipped_count",
                    "free_failover_attempted_models", "free_failover_selected_model",
                    "free_failover_last_http_status", "free_failover_outcome",
                    "free_failover_catalog_sha256", "free_failover_selected_provider"})
    safe = {key: value for key, value in event.items() if key in allowed and (value is None or isinstance(value, (str, int, float, bool)))}
    safe = {key: value[:512 if key == "temporary_fallback_attempted_models" else 256]
            if isinstance(value, str) else value for key, value in safe.items()}
    stream_ends = {"not_started", "reading", "eof", "cancelled", "error", "consumer_closed_early",
                   "buffered_unobserved"}
    for key in ("temporary_primary_stream_end", "temporary_fallback_stream_end"):
        if safe.get(key) not in stream_ends:
            safe.pop(key, None)
    for key in ("temporary_primary_stream_bytes_yielded", "temporary_fallback_stream_bytes_yielded"):
        value = safe.get(key)
        if type(value) is not int or not 0 <= value <= (1 << 63) - 1:
            safe.pop(key, None)
    safe.update(safe_metadata(event))
    provider_request_id = safe_zenmux_request_id(event.get("temporary_provider_request_id"))
    safe.pop("temporary_provider_request_id", None)
    if provider_request_id is not None:
        safe["temporary_provider_request_id"] = provider_request_id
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
        # Match ordinary agent requests: several compatible providers reject
        # forced tool choice even though they correctly emit tools in auto
        # mode. The probe still requires exactly one validated synthetic call.
        first = call({"model": "haiku", "max_tokens": 2048, "stream": False, "messages": messages, "tools": tools, "tool_choice": {"type": "auto"}})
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
    parser.add_argument("--model", default=None, help="Reviewed alias, exact model ID, or auto-free")
    parser.add_argument("--rotation-key", help="stable caller key for an idempotent auto-free assignment")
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
        value = select_model(args.model, args.profile, offline=args.offline,
                             rotation_key=args.rotation_key)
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
        for profile_name in PROFILES:
            try:
                automatic_default = select_model(profile=profile_name, offline=args.offline,
                                                 snapshot=snapshot)
                if automatic_default.get("alias") == "auto-free":
                    rows.append({"role": "Automatic profile-default replacement",
                                 **automatic_default})
            except ModelPolicyError as error:
                if profile_name in IMAGE_PROFILES:
                    rows.append({"alias": "auto-free", "profile": profile_name,
                                 "available": False, "reason": str(error)})
        try:
            inventory = ({"catalog_eligible_count": None, "live_probed": False,
                          "available": False, "reason": "offline listing does not inspect remote catalog metadata"}
                         if args.offline else free_catalog_inventory(snapshot=snapshot))
        except ModelPolicyError as error:
            inventory = {"catalog_eligible_count": None, "live_probed": False,
                         "available": False, "reason": str(error)}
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
        value = {"models": rows, "automatic_free_catalog": inventory,
                 "automatic_free_max_attempts": AUTOMATIC_FREE_MAX_ATTEMPTS,
                 "max_catalog_age_seconds": MAX_CATALOG_AGE}
    print(json.dumps(value, indent=2))
    return 0 if args.action != "probe" or value["status"] == "passed" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ModelPolicyError, OSError) as error:
        print(json.dumps({"error": str(error), "inference_allowed": False}))
        raise SystemExit(2)
