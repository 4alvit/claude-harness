"""Explicit, secret-free bindings for the optional local OmniRoute transport.

This module validates configuration, not the running gateway. The caller still
owns current catalog eligibility and gateway acceptance checks. No inference,
installation, fallback, or network discovery happens here.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat


CONFIG_ENV = "CLAUDE_HARNESS_GATEWAY_CONFIG"
CUSTOM_PROVIDER_ID = "custom_6f6d6e69726f7574656861726e657373"
REVIEWED_MODELS = {
    "north": "cohere/north-mini-code:free",
    "nemotron": "nvidia/nemotron-3-super-120b-a12b:free",
    "omni": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
}
MAX_CONFIG_BYTES = 16 * 1024
MAX_CREDENTIAL_BYTES = 8 * 1024
_CONFIG_FIELDS = {"schema_version", "provider", "base_url", "connection_id", "routes", "auth"}
_ENV_NAME = re.compile(r"CLAUDE_HARNESS_GATEWAY_[A-Z0-9_]{1,105}\Z")
# This pattern *enforces* cleartext-to-loopback: it is the accept check for a gateway base URL, and a
# remote or TLS URL is rejected because the reviewed pilot binds 127.0.0.1 on this host.
_BASE_URL = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1\Z")  # NOSONAR
_CONNECTION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class GatewayPolicyError(ValueError):
    """The explicitly selected gateway cannot satisfy its local binding."""


def gateway_model(alias: str) -> str:
    """Return the exact OmniRoute route; aliases and combos are not accepted."""
    if not isinstance(alias, str) or alias not in REVIEWED_MODELS:
        raise GatewayPolicyError("Choose a reviewed gateway model: north, nemotron, or omni")
    return "openrouter/" + REVIEWED_MODELS[alias]


def gateway_ref(alias: str) -> str:
    return CUSTOM_PROVIDER_ID + "/" + gateway_model(alias)


def gateway_alias(value: str) -> str:
    for alias in REVIEWED_MODELS:
        if value in ("gateway:" + alias, gateway_ref(alias)):
            return alias
    raise GatewayPolicyError("Choose an exact reviewed gateway selector or reference")


def is_gateway_model(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return any(value in ("gateway:" + alias, gateway_ref(alias)) for alias in REVIEWED_MODELS)


def _absolute_path(value: object) -> Path:
    if (not isinstance(value, (str, Path)) or not str(value)
            or any(ord(char) < 32 or ord(char) == 127 for char in str(value))):
        raise GatewayPolicyError("Gateway paths must be explicit absolute paths")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise GatewayPolicyError("Gateway paths must be explicit absolute paths")
    return path


def _private_bytes(path: Path, limit: int) -> bytes:
    """Read an owned private regular file through its checked parent directory."""
    directory_fd = None
    try:
        # Both opens below take a path from the reviewed gateway directory: the parent is opened first and
        # must be an owned 0700 directory before the file is opened relative to that descriptor.
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # NOSONAR
        parent = os.fstat(directory_fd)
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise GatewayPolicyError("Gateway files require an owned private parent directory (0700)")
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)  # NOSONAR
        with os.fdopen(fd, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                    or stat.S_IMODE(metadata.st_mode) not in {0o400, 0o600}
                    or metadata.st_nlink != 1 or metadata.st_size > limit):
                raise GatewayPolicyError("Gateway files must be owned private regular files (0600 or 0400)")
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise GatewayPolicyError("Gateway file exceeds its size limit")
        return content
    except (OSError, ValueError):
        raise GatewayPolicyError("Cannot read private gateway file; check its path, ownership, and permissions") from None
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise GatewayPolicyError("Gateway configuration contains duplicate fields")
        result[key] = value
    return result


def _config_path(path: str | Path | None) -> Path:
    source = path if path is not None else os.environ.get(CONFIG_ENV)
    if source is None:
        raise GatewayPolicyError("Set CLAUDE_HARNESS_GATEWAY_CONFIG to an explicit private configuration file")
    return _absolute_path(source)


def _validate_config(value: object) -> dict:
    if not isinstance(value, dict) or set(value) != _CONFIG_FIELDS:
        raise GatewayPolicyError("Gateway configuration contains missing or unsupported fields")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1 or value["provider"] != "omniroute":
        raise GatewayPolicyError("Unsupported gateway configuration version or provider")
    url = value["base_url"]
    match = _BASE_URL.fullmatch(url) if isinstance(url, str) else None
    if not match or not 1 <= int(match[1]) <= 65535:
        raise GatewayPolicyError("Gateway base URL must be http://127.0.0.1:<port>/v1")
    connection_id = value["connection_id"]
    if not isinstance(connection_id, str) or not _CONNECTION_ID.fullmatch(connection_id):
        raise GatewayPolicyError("Gateway connection ID must be a canonical lowercase UUIDv4")
    routes = value["routes"]
    if not isinstance(routes, dict) or not routes or set(routes) - set(REVIEWED_MODELS):
        raise GatewayPolicyError("Gateway routes must contain only reviewed model aliases")
    for alias, route in routes.items():
        if route != gateway_model(alias):
            raise GatewayPolicyError("Gateway route must exactly match its reviewed OpenRouter model")
    auth = value["auth"]
    if not isinstance(auth, dict):
        raise GatewayPolicyError("Gateway authentication requires one credential reference")
    if set(auth) == {"env"}:
        if not isinstance(auth["env"], str) or not _ENV_NAME.fullmatch(auth["env"]):
            raise GatewayPolicyError("Gateway credentials require a reserved CLAUDE_HARNESS_GATEWAY_ environment reference")
    elif set(auth) == {"file"}:
        _absolute_path(auth["file"])
    else:
        raise GatewayPolicyError("Gateway authentication accepts only one env or file reference, never an inline key")
    return value


def config_fingerprint(config: dict) -> str:
    """Bind public configuration and credential references, never key values."""
    if (not isinstance(config, dict) or not _CONFIG_FIELDS.issubset(config)
            or set(config) - _CONFIG_FIELDS - {"config_path", "config_sha256"}):
        raise GatewayPolicyError("Gateway configuration contains missing or unsupported fields")
    public = {key: config[key] for key in _CONFIG_FIELDS}
    _validate_config(public)
    payload = json.dumps(public, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(payload).hexdigest()


def load_config(path: str | Path | None = None) -> dict:
    """Validate an explicit private configuration without reading credentials."""
    target = _config_path(path)
    raw = _private_bytes(target, MAX_CONFIG_BYTES)
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError):
        raise GatewayPolicyError("Gateway configuration is not valid unambiguous JSON") from None
    config = _validate_config(value)
    return {**config, "config_path": str(target), "config_sha256": config_fingerprint(config)}


def _runtime(config: dict, alias: str) -> dict:
    if alias not in config["routes"]:
        raise GatewayPolicyError("Selected gateway model is not enabled in this installation")
    return {
        "provider": "omniroute", "provider_id": CUSTOM_PROVIDER_ID, "protocol": "openai_chat",
        "base_url": config["base_url"], "model": config["routes"][alias],
        "connection_id": config["connection_id"],
        "catalog_id": REVIEWED_MODELS[alias], "underlying_alias": alias,
        "config_path": config["config_path"], "config_sha256": config["config_sha256"],
        "auth_ref": dict(config["auth"]),
    }


def bind_selection(core_selection: dict, model_name: str, *, config_path: str | Path | None = None) -> dict:
    """Add a route binding to catalog-validated core selection; preserve limits."""
    alias = gateway_alias(model_name)
    if (not isinstance(core_selection, dict) or core_selection.get("alias") != alias
            or core_selection.get("catalog_id") != REVIEWED_MODELS[alias]
            or core_selection.get("configured_fallbacks") != []
            or core_selection.get("nondeterministic") is not False):
        raise GatewayPolicyError("Gateway selection requires the exact fixed core model policy")
    config = load_config(config_path)
    runtime = _runtime(config, alias)
    return {
        **core_selection, "alias": "gateway:" + alias, "underlying_alias": alias,
        "requested_model": model_name, "fcc_model": gateway_ref(alias), "experimental": True,
        "runtime_scope": "loopback_gateway", "gateway_config_sha256": config["config_sha256"],
        "gateway_runtime": runtime,
        "resolved_upstream_model": None, "resolved_upstream_provider": None,
        "resolution_provenance": "configured loopback gateway route; upstream identity is unverified",
    }


def verify_binding(binding: dict, *, config_path: str | Path | None = None) -> dict:
    """Reject changed endpoint, model, reference, or configuration before dispatch."""
    if not isinstance(binding, dict):
        raise GatewayPolicyError("Gateway runtime binding is missing")
    alias = binding.get("underlying_alias")
    if not isinstance(alias, str) or alias not in REVIEWED_MODELS:
        raise GatewayPolicyError("Gateway runtime binding is invalid")
    config = load_config(config_path if config_path is not None else binding.get("config_path"))
    expected = _runtime(config, alias)
    if binding != expected:
        raise GatewayPolicyError("Gateway configuration changed; start a new run with the current binding")
    return config


def resolve_credential(*, config_path: str | Path | None = None, expected_fingerprint: str) -> str:
    """Resolve a key only at dispatch, after rechecking the public config binding.

    The return value is sensitive. Callers must pass it directly to transport
    authentication, never receipts, diagnostics, descriptors, or child arguments.
    """
    if not isinstance(expected_fingerprint, str) or not _DIGEST.fullmatch(expected_fingerprint):
        raise GatewayPolicyError("A valid gateway configuration fingerprint is required")
    config = load_config(config_path)
    if config["config_sha256"] != expected_fingerprint:
        raise GatewayPolicyError("Gateway configuration changed; credential resolution blocked")
    auth = config["auth"]
    if "env" in auth:
        credential = os.environ.get(auth["env"], "")
    else:
        try:
            credential = _private_bytes(_absolute_path(auth["file"]), MAX_CREDENTIAL_BYTES).decode("ascii")
        except UnicodeError:
            raise GatewayPolicyError("Gateway credential is invalid") from None
        credential = credential.removesuffix("\n").removesuffix("\r")
    if (not credential or len(credential) > MAX_CREDENTIAL_BYTES
            or any(ord(char) < 33 or ord(char) > 126 for char in credential)):
        raise GatewayPolicyError("Gateway credential is missing or invalid")
    return credential


def worker_environment(base_env: dict, *, require_config: bool = False) -> dict:
    """Remove gateway setup and its referenced credential from worker processes.

    Only the separate proxy needs the credential. Ordinary/native workers never
    read optional gateway configuration, while a gateway worker requires the
    same validated configuration as model selection.
    """
    if require_config:
        load_config(base_env.get(CONFIG_ENV))
    return {key: value for key, value in base_env.items()
            if not key.startswith("CLAUDE_HARNESS_GATEWAY_")}
