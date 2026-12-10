"""Explicit, expiring model preferences; no persistent FCC defaults or keys.

Ollama's catalog proves availability and advertised capabilities, not price.
Its reviewed promotion is bounded by the official dated announcement. Other
offers require current zero OpenRouter prices at registration and admission.
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
CONFIG_ENV = "CLAUDE_HARNESS_TEMPORARY_MODELS"
DEFAULT_PATH = ROOT / ".state/temporary-model-routes/leases.json"
OLLAMA_MODEL = "minimax-m3.1-flash"
OLLAMA_SOURCE = "https://ollama.com/library/minimax-m3.1-flash:cloud"
OLLAMA_EXPIRES = "2026-10-22T23:59:00Z"
OLLAMA_CATALOG = "https://ollama.com/api/tags"
OLLAMA_REASONING_SOURCE = "https://platform.minimax.io/docs/api-reference/text-openai-api"
OPENROUTER_SOURCE = "https://openrouter.ai/api/v1/models"
ZENMUX_MODEL = "deepseek/deepseek-v4.1-flash"
ZENMUX_SOURCE = "https://zenmux.ai/deepseek/deepseek-v4.1-flash"
ZENMUX_MAX_LEASE_SECONDS = 6 * 86400
CUTOFF_MARGIN_SECONDS = 60
MAX_CONFIG_BYTES = 128 * 1024
MAX_LEASES = 32
MAX_ZENMUX_FREE_FALLBACKS = 2
CAPACITY_PRESETS = {"conservative": (65536, 4096, 30), "reasoning": (131072, 8192, 90)}
LEASE_FIELDS = {"lease_id", "registration_nonce", "provider", "model_id", "created_at", "expires_at", "enabled",
                "profiles", "priority", "context_length", "max_completion_tokens", "source_url"}
ZENMUX_BILLING_FIELDS = {"provider_credit_limit_usd", "provider_credit_limit_confirmed"}


class TemporaryModelError(ValueError):
    pass


def requested_reasoning_effort(route):
    """The reviewed MiniMax offer requires thinking; request its lowest effort."""
    return "low" if route.get("provider") == "ollama_cloud" and route.get("model_id") == OLLAMA_MODEL else None


def capacity_preset(lease):
    pair = (lease.get("context_length"), lease.get("max_completion_tokens"))
    if not all(type(value) is int for value in pair):
        raise TemporaryModelError("Temporary capacity limits must be integers")
    for name, (context, output, _timeout) in CAPACITY_PRESETS.items():
        if pair == (context, output) and (name == "conservative" or requested_reasoning_effort(lease) is not None):
            return name
    raise TemporaryModelError("Temporary offers require a reviewed provider-specific capacity preset")


def header_timeout_seconds(lease):
    return CAPACITY_PRESETS[capacity_preset(lease)][2]


def validate_ollama_capacity(catalog, lease):
    """Check explicit advertised limits; absent metadata remains unverified."""
    limits = catalog.get("advertised_limits", {})
    if not isinstance(limits, dict):
        raise TemporaryModelError("Invalid Ollama model capacity metadata")
    for key in ("context_length", "max_completion_tokens"):
        value = limits.get(key)
        if value is not None and (type(value) is not int or value < lease[key]):
            raise TemporaryModelError("Ollama catalog does not meet the selected capacity preset")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stamp(timestamp=None):
    return dt.datetime.fromtimestamp(time.time() if timestamp is None else timestamp, dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
        raise TemporaryModelError("Offer timestamps must be explicit UTC ISO-8601 values ending in Z")
    try:
        return dt.datetime.fromisoformat(value[:-1] + "+00:00").timestamp()
    except (ValueError, OverflowError):
        raise TemporaryModelError("Invalid offer timestamp") from None


def config_path(path=None):
    value = Path(path if path is not None else os.environ.get(CONFIG_ENV, DEFAULT_PATH)).expanduser()
    if not value.is_absolute() or ".." in value.parts:
        raise TemporaryModelError("Temporary-model configuration requires an absolute path")
    return value


def lease_id(value):
    immutable = {key: item for key, item in value.items() if key not in {"lease_id", "enabled"}}
    return hashlib.sha256(_json(immutable).encode()).hexdigest()[:32]


def _validate_lease(value):
    if not isinstance(value, dict):
        raise TemporaryModelError("Invalid temporary-model lease fields")
    expected_fields = LEASE_FIELDS | (ZENMUX_BILLING_FIELDS if value.get("provider") == "zenmux" else set())
    if set(value) != expected_fields:
        raise TemporaryModelError("Invalid temporary-model lease fields")
    if not isinstance(value["lease_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", value["lease_id"]):
        raise TemporaryModelError("Invalid temporary-model lease ID")
    if not isinstance(value["registration_nonce"], str) or not re.fullmatch(r"[0-9a-f]{32}", value["registration_nonce"]):
        raise TemporaryModelError("Invalid temporary-model registration nonce")
    if value["lease_id"] != lease_id(value):
        raise TemporaryModelError("Temporary-model identity does not match its immutable contract")
    start, end = _timestamp(value["created_at"]), _timestamp(value["expires_at"])
    if not start < end or end - start > 31 * 86400:
        raise TemporaryModelError("Temporary-model lease must last at most 31 days")
    if value["provider"] == "ollama_cloud":
        if (value["model_id"] != OLLAMA_MODEL or end > _timestamp(OLLAMA_EXPIRES)
                or value["source_url"] != OLLAMA_SOURCE):
            raise TemporaryModelError("Ollama lease must match the reviewed model, source and promotion deadline")
    elif value["provider"] == "zenmux":
        credit_limit = value.get("provider_credit_limit_usd")
        try:
            parsed_credit_limit = Decimal(credit_limit) if isinstance(credit_limit, str) else None
        except InvalidOperation:
            parsed_credit_limit = None
        if (value["model_id"] != ZENMUX_MODEL or value["source_url"] != ZENMUX_SOURCE
                or end - start > ZENMUX_MAX_LEASE_SECONDS
                or parsed_credit_limit is None or not parsed_credit_limit.is_finite() or parsed_credit_limit < 0
                or type(value.get("provider_credit_limit_confirmed")) is not bool
                or value["provider_credit_limit_confirmed"] is not True):
            raise TemporaryModelError("ZenMux lease needs the reviewed model, six-day window, and confirmed per-key Credit Limit")
    elif value["provider"] == "open_router":
        if (not isinstance(value["model_id"], str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:/-]{1,160}", value["model_id"])
                or value["model_id"] == "openrouter/free" or value["source_url"] != OPENROUTER_SOURCE):
            raise TemporaryModelError("OpenRouter offers require one explicit model ID, not a model router")
    else:
        raise TemporaryModelError("Only reviewed Ollama Cloud, ZenMux and explicit free OpenRouter offers are supported")
    model_policy = importlib.import_module(".model_policy", __package__) if __package__ else importlib.import_module("model_policy")
    profiles = value["profiles"]
    if (not isinstance(profiles, list) or not profiles or any(not isinstance(item, str) for item in profiles)
            or len(profiles) != len(set(profiles)) or not set(profiles) <= model_policy.PROFILES):
        raise TemporaryModelError("Offer profiles must be unique supported capability profiles")
    if type(value["enabled"]) is not bool or type(value["priority"]) is not int or not 1 <= value["priority"] <= 1000:
        raise TemporaryModelError("Invalid offer enablement or priority")
    capacity_preset(value)
    return value


def _constant(_value):
    raise TemporaryModelError("Nonfinite temporary-model JSON value")


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise TemporaryModelError("Duplicate temporary-model configuration field")
        result[key] = value
    return result


def load(path=None):
    target = config_path(path)
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"schema_version": 1, "leases": []}
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        parent = target.parent.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) not in {0o400, 0o600}
                or target.parent.is_symlink() or parent.st_uid != os.getuid() or parent.st_mode & 0o077):
            raise TemporaryModelError("Temporary-model configuration must be an owned private regular file in a private directory")
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise TemporaryModelError("Temporary-model configuration exceeds its byte limit")
    try:
        value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise TemporaryModelError("Invalid temporary-model configuration JSON") from None
    if (not isinstance(value, dict) or set(value) != {"schema_version", "leases"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["leases"], list) or len(value["leases"]) > MAX_LEASES):
        raise TemporaryModelError("Invalid temporary-model configuration")
    seen = set()
    for lease in value["leases"]:
        _validate_lease(lease)
        if lease["lease_id"] in seen:
            raise TemporaryModelError("Duplicate temporary-model lease ID")
        seen.add(lease["lease_id"])
    return value


@contextmanager
def _locked(path):
    target = config_path(path)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.parent.is_symlink() or target.parent.stat().st_uid != os.getuid() or target.parent.stat().st_mode & 0o077:
        raise TemporaryModelError("Temporary-model directory must be private and owned")
    fd = os.open(target.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise TemporaryModelError("Temporary-model lock must be an owned private regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield target
    finally:
        os.close(fd)


def _write(path, value):
    raw = (_json(value) + "\n").encode()
    if len(raw) > MAX_CONFIG_BYTES:
        raise TemporaryModelError("Temporary-model configuration exceeds its byte limit")
    fd, name = tempfile.mkstemp(prefix=".leases-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def active(lease, *, now=None):
    now = time.time() if now is None else now
    # Lease timestamps are serialized to microseconds. Normalize the comparison
    # clock through the same representation so rounding a creation timestamp up
    # by a fraction of a microsecond cannot make a brand-new lease look future.
    now = _timestamp(_stamp(now))
    return lease["enabled"] and _timestamp(lease["created_at"]) <= now < _timestamp(lease["expires_at"]) - CUTOFF_MARGIN_SECONDS


def selector(lease):
    return "temporary:" + lease["lease_id"]


def fcc_model(lease):
    return "custom_" + lease["lease_id"] + "/" + lease["model_id"]


def public(lease):
    return {**lease, "selector": selector(lease), "fcc_model": fcc_model(lease), "active": active(lease),
            "effective_cutoff": _stamp(_timestamp(lease["expires_at"]) - CUTOFF_MARGIN_SECONDS),
            "capacity_preset": capacity_preset(lease), "header_timeout_seconds": header_timeout_seconds(lease),
            "persistent_defaults_changed": False}


def status(*, path=None):
    return {"config_path": str(config_path(path)), "leases": [public(item) for item in load(path)["leases"]],
            "persistent_defaults_changed": False, "cutoff_margin_seconds": CUTOFF_MARGIN_SECONDS}


def find(value, *, path=None, require_active=True):
    for lease in load(path)["leases"]:
        if value in {selector(lease), fcc_model(lease)}:
            if require_active and not active(lease):
                raise TemporaryModelError("Temporary-model lease is disabled, expired or too close to its deadline")
            return lease
    raise TemporaryModelError("Unknown temporary-model lease; no fallback is permitted for an explicit lease")


def is_temporary(value):
    gateway = importlib.import_module(".gateway_policy", __package__) if __package__ else importlib.import_module("gateway_policy")
    if isinstance(value, str) and value.startswith(gateway.CUSTOM_PROVIDER_ID + "/"):
        return False
    return isinstance(value, str) and (value.startswith("temporary:") or re.match(r"custom_[0-9a-f]{32}/", value) is not None)


def known_reference(value):
    if not is_temporary(value):
        return False
    try:
        find(value, require_active=False)
        return True
    except TemporaryModelError:
        return False


def preferred(profile):
    leases = [item for item in load()["leases"] if active(item) and profile in item["profiles"]]
    return selector(max(leases, key=lambda item: (item["priority"], item["created_at"], item["lease_id"]))) if leases else None


def binding(lease):
    return {"lease_id": lease["lease_id"], "config_path": str(config_path()),
            "lease_sha256": hashlib.sha256(_json(lease).encode()).hexdigest(),
            "provider": lease["provider"], "model_id": lease["model_id"],
            "expires_at": lease["expires_at"], "effective_cutoff": _stamp(_timestamp(lease["expires_at"]) - CUTOFF_MARGIN_SECONDS)}


def verify_binding(value):
    if not isinstance(value, dict) or "config_path" not in value or "lease_id" not in value:
        raise TemporaryModelError("Missing temporary-model binding")
    lease = find("temporary:" + value["lease_id"], path=value["config_path"])
    expected = {**binding(lease), "config_path": str(config_path(value["config_path"]))}
    if value != expected:
        raise TemporaryModelError("Temporary-model lease changed since admission")
    return lease


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise TemporaryModelError("Temporary-model catalog redirects are not allowed")


def ollama_catalog():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(OLLAMA_CATALOG, timeout=15) as response:
        raw = response.read(4 * 1024 * 1024 + 1)
        length = response.headers.get("Content-Length")
        if length is not None and (not length.isdecimal() or int(length) != len(raw)):
            raise TemporaryModelError("Ollama catalog has invalid or truncated content length")
    if len(raw) > 4 * 1024 * 1024:
        raise TemporaryModelError("Ollama catalog exceeds its byte limit")
    try:
        rows = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)["models"]
        matches = [item for item in rows if isinstance(item, dict) and item.get("name") == OLLAMA_MODEL]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise TemporaryModelError("Invalid Ollama cloud catalog") from None
    capabilities = matches[0].get("capabilities", []) if len(matches) == 1 else []
    if (not isinstance(capabilities, list) or not all(isinstance(item, str) for item in capabilities)
            or not {"completion", "tools", "vision"} <= set(capabilities)):
        raise TemporaryModelError("Reviewed Ollama offer is unavailable or its advertised capabilities changed")
    row = matches[0]
    model_info = row.get("model_info", {})
    if not isinstance(model_info, dict):
        raise TemporaryModelError("Invalid Ollama model capacity metadata")
    # max_tokens is ambiguous in catalogs and is not an output-capacity claim.
    context_values = [row.get("context_length")] + [
        value for key, value in model_info.items() if key.endswith(".context_length")]
    output_values = [row.get("max_output_tokens")]
    limits = {}
    for key, values in (("context_length", context_values), ("max_completion_tokens", output_values)):
        present = [value for value in values if value is not None]
        if any(type(value) is not int or value <= 0 for value in present):
            raise TemporaryModelError("Invalid Ollama model capacity metadata")
        limits[key] = min(present) if present else None
    return {"source": OLLAMA_CATALOG, "fetched_at": _stamp(), "age_seconds": 0, "fresh": True,
            "sha256": hashlib.sha256(raw).hexdigest(), "pricing_verified": False,
            "advertised_limits": limits, "capacity_verified": all(value is not None for value in limits.values())}


def openrouter_row(model_id, *, require_image=False):
    model_policy = importlib.import_module(".model_policy", __package__) if __package__ else importlib.import_module("model_policy")
    snapshot = model_policy.load_catalog(refresh=True)
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("data"), list):
        raise TemporaryModelError("Invalid fresh OpenRouter model catalog")
    rows = [item for item in snapshot["data"] if isinstance(item, dict) and item.get("id") == model_id]
    if len(rows) != 1:
        raise TemporaryModelError("Explicit OpenRouter offer is unavailable or ambiguous")
    row = rows[0]
    model_policy._zero_prices(row.get("pricing"))
    architecture = row.get("architecture", {})
    if not isinstance(architecture, dict):
        raise TemporaryModelError("Invalid OpenRouter modality metadata")
    inputs, outputs = architecture.get("input_modalities", []), architecture.get("output_modalities", [])
    parameters = row.get("supported_parameters", [])
    if (any(not isinstance(items, list) or not all(isinstance(item, str) for item in items)
            for items in (inputs, outputs, parameters))):
        raise TemporaryModelError("Invalid OpenRouter capability metadata")
    if ("text" not in inputs or "text" not in outputs or not {"tools", "tool_choice"} <= set(parameters)
            or (require_image and "image" not in inputs)):
        raise TemporaryModelError("OpenRouter offer lacks the required text, tool or image capabilities")
    limits = model_policy.catalog_limits(row)
    if limits["context_length"] < 65536 or limits["max_completion_tokens"] is None or limits["max_completion_tokens"] < 4096:
        raise TemporaryModelError("OpenRouter offer does not meet the reviewed temporary-route capacity ceilings")
    return row, snapshot


def _enable(provider, model_id, expires_at, profiles, priority, path, *, capacity="conservative",
            provider_credit_limit_usd=None, confirm_provider_credit_limit=False):
    if not isinstance(capacity, str) or capacity not in CAPACITY_PRESETS or (capacity != "conservative" and provider != "ollama_cloud"):
        raise TemporaryModelError("Unsupported temporary-model capacity preset")
    context_length, max_completion_tokens, _timeout = CAPACITY_PRESETS[capacity]
    now = time.time()
    value = {"registration_nonce": uuid.uuid4().hex, "provider": provider, "model_id": model_id,
             "created_at": _stamp(now), "expires_at": expires_at, "enabled": True,
             "profiles": sorted(profiles) if isinstance(profiles, list) else profiles, "priority": priority,
             "context_length": context_length, "max_completion_tokens": max_completion_tokens,
             "source_url": (OLLAMA_SOURCE if provider == "ollama_cloud" else
                            ZENMUX_SOURCE if provider == "zenmux" else OPENROUTER_SOURCE)}
    if provider == "zenmux":
        if not isinstance(provider_credit_limit_usd, str):
            raise TemporaryModelError("ZenMux requires an explicit provider per-key Credit Limit")
        try:
            credit_limit = Decimal(provider_credit_limit_usd)
        except InvalidOperation:
            raise TemporaryModelError("ZenMux Credit Limit must be a finite nonnegative USD amount") from None
        if not credit_limit.is_finite() or credit_limit < 0 or type(confirm_provider_credit_limit) is not bool or not confirm_provider_credit_limit:
            raise TemporaryModelError("Confirm the configured ZenMux per-key Credit Limit before enabling the route")
        value["provider_credit_limit_usd"] = format(credit_limit, "f")
        value["provider_credit_limit_confirmed"] = True
    elif provider_credit_limit_usd is not None or confirm_provider_credit_limit:
        raise TemporaryModelError("Provider credit-limit confirmation applies only to ZenMux")
    value["lease_id"] = lease_id(value)
    _validate_lease(value)
    if not active(value, now=now):
        raise TemporaryModelError("No usable promotion window remains")
    if provider == "ollama_cloud":
        validate_ollama_capacity(ollama_catalog(), value)
    elif provider == "open_router":
        model_policy = importlib.import_module(".model_policy", __package__) if __package__ else importlib.import_module("model_policy")
        openrouter_row(model_id, require_image=bool(set(profiles) & model_policy.IMAGE_PROFILES))
    if not active(value):
        raise TemporaryModelError("Promotion window expired while validating availability")
    with _locked(path) as target:
        config = load(target)
        if not active(value):
            raise TemporaryModelError("Promotion window expired while waiting to save its lease")
        if len(config["leases"]) >= MAX_LEASES:
            raise TemporaryModelError("Temporary-model lease history is full; archive it explicitly before adding offers")
        config["leases"].append(value)
        _write(target, config)
    return public(value)


def enable_ollama(profiles, *, priority=100, path=None, capacity_preset="conservative"):
    return _enable("ollama_cloud", OLLAMA_MODEL, OLLAMA_EXPIRES, profiles, priority, path, capacity=capacity_preset)


def enable_openrouter(model_id, expires_at, profiles, *, priority=100, path=None):
    return _enable("open_router", model_id, expires_at, profiles, priority, path)


def enable_zenmux(profiles, expires_at, *, provider_credit_limit_usd,
                  confirm_provider_credit_limit=False, priority=100, path=None):
    """Enable the reviewed DeepSeek offer after an operator confirms the key cap."""
    return _enable("zenmux", ZENMUX_MODEL, expires_at, profiles, priority, path,
                   provider_credit_limit_usd=provider_credit_limit_usd,
                   confirm_provider_credit_limit=confirm_provider_credit_limit)


def automatic_zenmux_free_fallback_plan(selection, *, require_image, input_token_estimate,
                                        output_tokens, continued, rotation_key,
                                        max_fallbacks=MAX_ZENMUX_FREE_FALLBACKS):
    """Plan at most two exact-zero-price OpenRouter routes for a ZenMux request.

    This reads only the existing model catalog cache. It performs no inference
    and returns no fallback routes when that cache is missing, stale or changed.
    The transport rechecks each candidate's price and capabilities immediately
    before dispatch.
    """
    runtime = selection.get("temporary_runtime", {}) if isinstance(selection, dict) else {}
    if runtime.get("provider") != "zenmux" or runtime.get("model_id") != ZENMUX_MODEL:
        return {"enabled": False, "reason": "route_not_reviewed_zenmux", "primary_model": None,
                "fallback_models": [], "attempt_limit": 1, "catalog_sha256": None,
                "require_image": require_image if type(require_image) is bool else False}
    if (type(require_image) is not bool or type(input_token_estimate) is not int
            or input_token_estimate < 0 or type(output_tokens) is not int or output_tokens <= 0
            or type(continued) is not bool or not isinstance(rotation_key, str)
            or len(rotation_key) > 256 or type(max_fallbacks) is not int
            or not 0 <= max_fallbacks <= MAX_ZENMUX_FREE_FALLBACKS):
        raise TemporaryModelError("Invalid ZenMux free-fallback request")
    model_policy = importlib.import_module(".model_policy", __package__) if __package__ else importlib.import_module("model_policy")
    try:
        # Fail closed for fallbacks rather than adding an unbounded metadata
        # network wait to each ZenMux inference request.
        snapshot = model_policy._cached_catalog(model_policy.DEFAULT_CACHE)
        age = model_policy._snapshot_age(snapshot, time.time())
    except (model_policy.ModelPolicyError, OSError, TypeError, ValueError):
        snapshot, age = None, None
    if (not isinstance(snapshot, dict) or age is None or age > model_policy.MAX_CATALOG_AGE
            or not isinstance(snapshot.get("sha256"), str)):
        return {"enabled": False, "reason": "fresh_free_catalog_unavailable",
                "primary_model": ZENMUX_MODEL, "fallback_models": [], "attempt_limit": 1,
                "catalog_sha256": None, "require_image": require_image}
    try:
        candidates = model_policy._auto_free_candidates(
            snapshot, require_image=require_image, input_token_estimate=input_token_estimate,
            output_tokens=output_tokens, continued=continued)
    except (model_policy.ModelPolicyError, TypeError, ValueError):
        candidates = []
    by_namespace = {}
    for row in candidates:
        model_id = row.get("id") if isinstance(row, dict) else None
        if model_policy.is_exact_free_model_id(model_id):
            by_namespace.setdefault(model_id.split("/", 1)[0], []).append(model_id)
    digest = hashlib.sha256((rotation_key + "\0" + snapshot["sha256"]).encode()).digest()
    namespaces = sorted(by_namespace, key=lambda namespace: hashlib.sha256(digest + namespace.encode()).digest())
    for namespace in namespaces:
        by_namespace[namespace].sort(key=lambda model_id: hashlib.sha256(digest + model_id.encode()).digest())
    ordered = []
    depth = 0
    while True:
        added = False
        for namespace in namespaces:
            if depth < len(by_namespace[namespace]):
                ordered.append(by_namespace[namespace][depth])
                added = True
        if not added:
            break
        depth += 1
    chosen = ordered[:max_fallbacks]
    return {"enabled": bool(chosen),
            "reason": "eligible_exact_free_models" if chosen else "no_eligible_exact_free_models",
            "primary_model": ZENMUX_MODEL, "fallback_models": chosen,
            "attempt_limit": 1 + len(chosen), "catalog_sha256": snapshot["sha256"],
            "require_image": require_image}


def disable(lease_id, *, path=None):
    with _locked(path) as target:
        config = load(target)
        matches = [item for item in config["leases"] if item["lease_id"] == lease_id]
        if len(matches) != 1:
            raise TemporaryModelError("Unknown temporary-model lease")
        matches[0]["enabled"] = False
        _write(target, config)
    return public(matches[0])
