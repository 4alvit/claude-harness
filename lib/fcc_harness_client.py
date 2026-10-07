"""Process-local FCC launcher overlay preserving only validated harness routing.

FCC intentionally removes inherited ANTHROPIC_* variables. Reconstruct our two
headers after that sanitization rather than patching the installed launcher or
allowing arbitrary inherited headers through it.
"""
from __future__ import annotations

import json
import os
import sys

from free_claude_code.cli.claude_env import build_claude_proxy_env as fcc_build_env
from free_claude_code.config.env_files import dotenv_values_from_file
from free_claude_code.config.paths import managed_env_path
from free_claude_code.config.loader import compose_settings_snapshot
from model_policy import ModelPolicyError, custom_headers, known_model_ref
import launch_lifetime

PROVIDER_SELECTOR_VARIABLES = (
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "CLAUDE_CODE_USE_MANTLE",
    "CLAUDE_CODE_USE_GATEWAY",
)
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
    # Native Read bounds large excerpts or returns a recoverable size error.
    # This CLI token limit is not a provider-token count or a whole-run budget.
    "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS": "4096",
}
INHERITED_CUSTOMIZATION_VARIABLES = (
    "CLAUDE_CODE_SIMPLE",
    "CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS_EXCEPT",
    "CLAUDE_CODE_ENABLE_BACKGROUND_PLUGIN_REFRESH",
    "CLAUDE_CODE_SYNC_PLUGINS",
    "CLAUDE_CODE_SYNC_PLUGIN_INSTALL",
    "CLAUDE_CODE_SYNC_SKILLS",
    "CLAUDE_CODE_SYNC_SESSION_REFS",
)


def build_harness_env(*, proxy_root_url, auth_token, base_env):
    model = base_env.get("CLAUDE_HARNESS_MODEL")
    run_id = base_env.get("CLAUDE_HARNESS_CURRENT_RUN_ID")
    mode = base_env.get("CLAUDE_HARNESS_CLI_MODE", "bare")
    if mode not in {"bare", "standard"}:
        raise ModelPolicyError("CLAUDE_HARNESS_CLI_MODE must be bare or standard")
    if not known_model_ref(model):
        raise ModelPolicyError("The harness launcher requires a reviewed CLAUDE_HARNESS_MODEL")
    headers = custom_headers({"fcc_model": model}, run_id)
    environment = fcc_build_env(proxy_root_url=proxy_root_url, auth_token=auth_token, base_env=base_env)
    # These switches select a different Claude transport even when an
    # ANTHROPIC_BASE_URL is supplied, bypassing the isolated proxy policy.
    for variable in PROVIDER_SELECTOR_VARIABLES:
        environment.pop(variable, None)
    # --bare remains the runner's choice. An inherited SIMPLE=1 would suppress
    # native Write even in a standard-mode run with an explicit Write allowlist.
    for variable in INHERITED_CUSTOMIZATION_VARIABLES:
        environment.pop(variable, None)
    environment.update(ISOLATION_ENVIRONMENT)
    environment["CLAUDE_HARNESS_CLI_MODE"] = mode
    environment["ANTHROPIC_CUSTOM_HEADERS"] = headers
    return environment


def read_settings():
    """Resolve existing credentials read-only; do not migrate managed FCC config."""
    managed = managed_env_path()
    values = dotenv_values_from_file(managed) if managed.is_file() else {}
    return compose_settings_snapshot(values, dict(os.environ)).settings


def exec_harness_client(*, command, env, **_display_options):
    """Keep the runner-owned PID/group and leases through the final CLI exec.

    FCC already resolved the binary, checked its proxy and built this environment.
    Replacing its extra waiting subprocess layer leaves cleanup with our runner;
    no process registry PID is signalled or trusted after its lifetime ends.
    """
    descriptors = launch_lifetime.inherited_leases(env, env.get("CLAUDE_HARNESS_CURRENT_RUN_ID"))
    if not descriptors:
        raise ModelPolicyError("The lifecycle exec requires inherited ownership")
    if launch_lifetime.RECEIPT_ENV in env:
        raise ModelPolicyError("Prelaunch receipt must not reach a task process")
    for descriptor in descriptors:
        os.set_inheritable(descriptor, True)
    os.execvpe(command[0], command, dict(env))


def compatibility():
    """Check the installed launcher's environment contract without loading secrets."""
    from free_claude_code.cli.launchers import claude
    from free_claude_code.cli.launchers.common import run_client_process
    base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "compatibility-check", "ANTHROPIC_CUSTOM_HEADERS": "X-Unrelated: forbidden", "ANTHROPIC_API_KEY": "forbidden", **{name: "1" for name in PROVIDER_SELECTOR_VARIABLES}, **{name: "1" for name in INHERITED_CUSTOMIZATION_VARIABLES}}
    expected = custom_headers({"fcc_model": base["CLAUDE_HARNESS_MODEL"]}, base["CLAUDE_HARNESS_CURRENT_RUN_ID"])
    env = build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="synthetic-check-token", base_env=base)
    selectors_removed = all(name not in env for name in PROVIDER_SELECTOR_VARIABLES)
    isolation_applied = all(env.get(name) == value for name, value in ISOLATION_ENVIRONMENT.items()) and all(name not in env for name in INHERITED_CUSTOMIZATION_VARIABLES)
    compatible = callable(claude.launch) and callable(claude.get_settings) and claude.run_client_process is run_client_process and claude.build_claude_proxy_env is fcc_build_env and env.get("ANTHROPIC_CUSTOM_HEADERS") == expected and "ANTHROPIC_API_KEY" not in env and env.get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:18082" and selectors_removed and isolation_applied
    return {"compatible": compatible, "process_local_overlay": True, "routing_headers_preserved": env.get("ANTHROPIC_CUSTOM_HEADERS") == expected, "provider_selectors_removed": selectors_removed, "isolation_environment_applied": isolation_applied, "installed_fcc_modified": False}


def main():
    if sys.argv[1:] == ["--harness-check"]:
        result = compatibility()
        print(json.dumps(result))
        return 0 if result["compatible"] else 2
    if not compatibility()["compatible"]:
        raise ModelPolicyError("Installed FCC launcher contract changed; review before launching")
    # Validate before the launcher reads credentials or begins a child process.
    custom_headers({"fcc_model": os.environ.get("CLAUDE_HARNESS_MODEL")}, os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"))
    from free_claude_code.cli.launchers import claude
    claude.build_claude_proxy_env = build_harness_env
    claude.get_settings = read_settings
    if launch_lifetime.inherited_leases(os.environ, os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID")):
        claude.run_client_process = exec_harness_client
    claude.launch(sys.argv[1:])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ModelPolicyError, OSError) as error:
        print(f"fcc-harness-client: {error}", file=sys.stderr)
        raise SystemExit(2)
