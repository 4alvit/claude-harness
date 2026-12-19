"""Execution policy shared by native Claude setup, coordinator and runner.

This module deliberately has no FCC dependency and never reads credentials from
disk. Native Claude owns its login and context management; choosing this backend
does not claim the FCC proxy's per-request context admission guarantees.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

BACKENDS = ("fcc", "claude-native")
AUTH_MODES = ("subscription", "api")
NATIVE_MODELS = ("sonnet", "opus", "haiku")
NATIVE_PROFILES = ("kronos", "kronos-forecast", "workspace", "workspace-graphify", "observe", "desktop", "browser", "browsentic", "graphify", "semantic", "reverse", "reverse-extended", "acestream-study", "evidence",
                   "headless", "artifacts", "services", "services-write", "mobile", "mobile-observe", "device", "device-observe", "research-public")
NATIVE_INPUT_LIMIT = 64 * 1024

# Keep these explicit guards independent of the optional FCC Python package.
ISOLATION_ENVIRONMENT = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "DISABLE_TELEMETRY": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
    "CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS": "1",
    "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
    "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "0",
    "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS": "4096",
}
_CUSTOMIZATION_VARIABLES = {
    "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS_EXCEPT",
    "CLAUDE_CODE_ENABLE_BACKGROUND_PLUGIN_REFRESH", "CLAUDE_CODE_SYNC_PLUGINS",
    "CLAUDE_CODE_SYNC_PLUGIN_INSTALL", "CLAUDE_CODE_SYNC_SKILLS",
    "CLAUDE_CODE_SYNC_SESSION_REFS", "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_EXTRA_BODY", "CLAUDE_CODE_API_KEY_HELPER_TTL_MS",
    "HOST", "PORT",
}


def native_runtime_check() -> dict:
    """Require the interpreter primitives used to preserve process-group ownership."""
    minimum = (3, 13) if sys.platform == "darwin" else (3, 11)
    supported_platform = sys.platform in {"darwin", "linux"}
    python_supported = sys.version_info[:2] >= minimum
    required = ("waitid", "WNOWAIT", "P_PID", "WEXITED", "WNOHANG")
    missing = [name for name in required if not hasattr(os, name)]
    return {"compatible": supported_platform and python_supported and not missing,
            "platform": sys.platform, "python_version": list(sys.version_info[:3]),
            "minimum_python": list(minimum), "python_supported": python_supported,
            "platform_supported": supported_platform, "missing_process_controls": missing,
            "requirement": "claude-native requires Python 3.13+ on macOS or 3.11+ on Linux "
                           "with os.waitid, WNOWAIT, P_PID, WEXITED and WNOHANG"}


def resolve_settings(root: Path, backend: str | None = None, auth: str | None = None) -> dict:
    """Resolve explicit flags over a small installation record; legacy is FCC."""
    path = Path(root) / ".state" / "installation.json"
    saved = {}
    if path.is_symlink():
        raise ValueError("Installation policy must not be a symlink")
    if path.exists():
        if not path.is_file() or path.stat().st_size > 16384:
            raise ValueError("Installation policy must be a bounded regular file")
        saved = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved["schema_version"] != 1 or saved.get("backend") not in BACKENDS
                or saved.get("auth") not in AUTH_MODES):
            raise ValueError("Installation policy must contain schema_version 1, backend and auth")
    selected_backend = backend if backend is not None else saved.get("backend", "fcc")
    selected_auth = auth if auth is not None else saved.get("auth", "subscription")
    if selected_backend not in BACKENDS:
        raise ValueError("Execution backend must be fcc or claude-native")
    if selected_auth not in AUTH_MODES:
        raise ValueError("Native authentication must be subscription or api")
    if selected_backend == "fcc" and auth is not None:
        raise ValueError("--auth applies only to the claude-native backend")
    return {"backend": selected_backend, "auth": selected_auth}


def native_model(value: str | None = None) -> str:
    """Accept direct Anthropic CLI aliases or IDs, never a provider route."""
    value = "sonnet" if value is None else value
    if (not isinstance(value, str) or len(value) > 128
            or (value not in NATIVE_MODELS and re.fullmatch(r"claude-[a-z0-9]+(?:-[a-z0-9]+)*", value) is None)):
        raise ValueError("Native model must be sonnet, opus, haiku or an exact claude-* model ID")
    return value


def validate_native_profile(profile: str) -> None:
    if profile in {"research", "full"}:
        raise ValueError("Native Claude does not support research/full profiles: their web adapter requires FCC; use research-public for native public research")
    if profile not in NATIVE_PROFILES:
        raise ValueError("Unknown native Claude capability profile")


def select_native_model(value: str | None = None, profile: str = "workspace", *,
                        auth: str = "subscription", require_image: bool = False,
                        offline: bool = False) -> dict:
    if auth not in AUTH_MODES:
        raise ValueError("Native authentication must be subscription or api")
    validate_native_profile(profile)
    model = native_model(value)
    return {"backend": "claude-native", "model": model, "requested_model": model,
            "profile": profile, "auth": auth, "alias": model if model in NATIVE_MODELS else None,
            "required_capabilities": ["text", "tools"] + (["image"] if require_image else []),
            "verified": False, "inference_allowed": not offline,
            "configured_fallbacks": [], "resolved_upstream_model": None,
            "resolved_upstream_provider": None,
            "resolution_provenance": "Direct Claude CLI selection; account access and resolved model are not preflight-verified",
            "context_admission": {"enforcement": "claude-cli", "harness_request_interception": False,
                                  "initial_instruction_task_limit_bytes": NATIVE_INPUT_LIMIT}}


def native_environment(base_env: dict, auth: str = "subscription", *, require_credentials: bool = True) -> dict:
    """Keep Claude login, discard inherited provider routing and ambient keys.

    Subscription mode supports normal Claude login and an explicitly provisioned
    CLAUDE_CODE_OAUTH_TOKEN. API mode requires ANTHROPIC_API_KEY and removes OAuth
    token overrides. Neither mode accepts an inherited alternate API endpoint.
    Generic network proxy settings remain the operator's transport choice.
    """
    if auth not in AUTH_MODES:
        raise ValueError("Native authentication must be subscription or api")
    api_key = base_env.get("ANTHROPIC_API_KEY") if auth == "api" else None
    if auth == "api" and require_credentials and (not isinstance(api_key, str) or not api_key.strip()):
        raise ValueError("Native API authentication requires ANTHROPIC_API_KEY; no subscription fallback is allowed")
    oauth = base_env.get("CLAUDE_CODE_OAUTH_TOKEN") if auth == "subscription" else None
    if __package__:
        from .gateway_policy import worker_environment
    else:
        from gateway_policy import worker_environment
    environment = {name: value for name, value in worker_environment(base_env).items()
                   if not name.startswith(("ANTHROPIC_", "FCC_", "OPENROUTER_", "CLAUDE_CODE_"))
                   and name not in _CUSTOMIZATION_VARIABLES}
    if oauth:
        environment["CLAUDE_CODE_OAUTH_TOKEN"] = oauth
    if auth == "api":
        environment.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        environment.pop("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR", None)
        if api_key:
            environment["ANTHROPIC_API_KEY"] = api_key
    environment.update(ISOLATION_ENVIRONMENT)
    return environment


def native_auth_status(executable: str, environment: dict) -> dict:
    """Check local auth selection only; never return account or credential data.

    Passing the same settings isolation as task launch prevents an API helper in
    personal/project settings from changing the interpretation of subscription.
    No message or inference request is made by this local CLI status command.
    """
    try:
        process = subprocess.run([executable, "--setting-sources", "", "--settings",
                                  '{"disableAllHooks":true}', "auth", "status", "--json"],
                                 env=environment, capture_output=True, timeout=10)
        if len(process.stdout) > 16384:
            raise ValueError("Native Claude authentication status exceeded its size limit")
        value = json.loads(process.stdout)
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Cannot read native Claude authentication status; run claude auth status locally") from error
    if not isinstance(value, dict):
        raise ValueError("Native Claude authentication status must be a JSON object")
    method = value.get("authMethod")
    if not isinstance(method, str):
        method = None
    provider = value.get("apiProvider")
    authenticated = (process.returncode == 0 and value.get("loggedIn") is True
                     and method in {"claude.ai", "oauth_token"} and provider == "firstParty")
    return {"authenticated": authenticated,
            "auth_method": method if method in {"claude.ai", "oauth_token", "api_key", "apiKeyHelper", "none"} else "unknown",
            "provider": "firstParty" if provider == "firstParty" else "other",
            "verification": "local CLI selection only; account entitlement and live service not checked"}


def validate_native_input(instructions: str, task: str) -> dict:
    """Bound explicit initial context; this is not whole-request token counting."""
    size = len(instructions.encode("utf-8")) + len(task.encode("utf-8"))
    if size > NATIVE_INPUT_LIMIT:
        raise ValueError("Native initial instructions and task exceed 64 KiB; narrow skills, history or task text")
    return {"instruction_task_utf8_bytes": size, "limit_bytes": NATIVE_INPUT_LIMIT,
            "includes_cli_system_prompt_or_tool_schemas": False,
            "continuations_managed_by": "claude-cli"}
