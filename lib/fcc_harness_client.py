"""Process-local FCC launcher overlay preserving only validated harness routing.

FCC intentionally removes inherited ANTHROPIC_* variables. Reconstruct our two
headers after that sanitization rather than patching the installed launcher or
allowing arbitrary inherited headers through it.
"""
from __future__ import annotations

import json
import os
import sys

from free_claude_code.harnesses.claude import build_claude_proxy_env as fcc_build_env
from free_claude_code.config.env_files import dotenv_values_from_file
from free_claude_code.config.paths import managed_env_path
from free_claude_code.config.loader import compose_settings_snapshot
from model_policy import (FCC_DEFAULT_OUTPUT_TOKENS, ModelPolicyError,
                          custom_headers, known_model_ref, is_local_model)
from gateway_policy import is_gateway_model, worker_environment
import launch_lifetime
import temporary_model_policy as temporary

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
    # The reviewed model is explicit; FCC's interactive model discovery is not
    # needed by a bounded worker and must not add background provider requests.
    "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "0",
    # Native Read bounds large excerpts or returns a recoverable size error.
    # This CLI token limit is not a provider-token count or a whole-run budget.
    "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS": "4096",
}
OUTPUT_BUDGET_ENV = "CLAUDE_HARNESS_OUTPUT_TOKEN_BUDGET"
READ_BUDGET_ENV = "CLAUDE_HARNESS_READ_TOKEN_BUDGET"
INHERITED_CUSTOMIZATION_VARIABLES = (
    "CLAUDE_CODE_SIMPLE",
    "CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS_EXCEPT",
    "CLAUDE_CODE_ENABLE_BACKGROUND_PLUGIN_REFRESH",
    "CLAUDE_CODE_SYNC_PLUGINS",
    "CLAUDE_CODE_SYNC_PLUGIN_INSTALL",
    "CLAUDE_CODE_SYNC_SKILLS",
    "CLAUDE_CODE_SYNC_SESSION_REFS",
)


def output_token_budget(base_env):
    value = base_env.get(OUTPUT_BUDGET_ENV)
    if value is None:
        return None
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        raise ModelPolicyError("Harness output-token budget must be an ASCII integer")
    number = int(value)
    if not 1024 <= number <= FCC_DEFAULT_OUTPUT_TOKENS:
        raise ModelPolicyError("Harness output-token budget is outside the supported bounds")
    return number


def read_token_budget(base_env):
    """Allow a host to lower the isolated Read ceiling, never raise it."""
    value = base_env.get(READ_BUDGET_ENV)
    if value is None:
        return 4096
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        raise ModelPolicyError("Harness Read-token budget must be an ASCII integer")
    digits = value.lstrip("0")
    if len(digits) != 4 or not 1024 <= int(digits) <= 4096:
        raise ModelPolicyError("Harness Read-token budget is outside the supported bounds")
    return int(digits)


def build_harness_env(*, proxy_root_url, auth_token, base_env):
    model = base_env.get("CLAUDE_HARNESS_MODEL")
    run_id = base_env.get("CLAUDE_HARNESS_CURRENT_RUN_ID")
    mode = base_env.get("CLAUDE_HARNESS_CLI_MODE", "bare")
    if mode not in {"bare", "standard"}:
        raise ModelPolicyError("CLAUDE_HARNESS_CLI_MODE must be bare or standard")
    if not known_model_ref(model):
        raise ModelPolicyError("The harness launcher requires a reviewed CLAUDE_HARNESS_MODEL")
    output_budget = output_token_budget(base_env)
    read_budget = read_token_budget(base_env)
    if output_budget is not None and (is_local_model(model) or is_gateway_model(model)
                                     or temporary.is_temporary(model)):
        raise ModelPolicyError("The explicit output-token budget is limited to automatic free FCC routes")
    headers = custom_headers({"fcc_model": model}, run_id)
    nonce = base_env.get("CLAUDE_HARNESS_LIVENESS_NONCE")
    if nonce is not None:
        import liveness_store
        activity = liveness_store.snapshot(run_id, nonce)
        if activity["model"] != model or activity["sealed"]:
            raise ModelPolicyError("Liveness routing is sealed or differs from the selected model")
        headers += "\n" + liveness_store.HEADER + ": " + nonce
    environment = fcc_build_env(proxy_root_url=proxy_root_url, auth_token=auth_token,
                                base_env=worker_environment(base_env, require_config=is_gateway_model(model)))
    environment.pop(OUTPUT_BUDGET_ENV, None)
    environment.pop(READ_BUDGET_ENV, None)
    if output_budget is not None:
        environment["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(output_budget)
    # These switches select a different Claude transport even when an
    # ANTHROPIC_BASE_URL is supplied, bypassing the isolated proxy policy.
    for variable in PROVIDER_SELECTOR_VARIABLES:
        environment.pop(variable, None)
    # --bare remains the runner's choice. An inherited SIMPLE=1 would suppress
    # native Write even in a standard-mode run with an explicit Write allowlist.
    for variable in INHERITED_CUSTOMIZATION_VARIABLES:
        environment.pop(variable, None)
    environment.update(ISOLATION_ENVIRONMENT)
    environment["CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS"] = str(read_budget)
    is_temporary = temporary.is_temporary(model)
    if is_local_model(model) or is_gateway_model(model) or is_temporary:
        for variable in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            environment.pop(variable, None)
        environment.update(NO_PROXY="127.0.0.1,localhost,::1", no_proxy="127.0.0.1,localhost,::1")
    if is_local_model(model) or is_temporary:
        if is_temporary:
            lease = temporary.find(model, path=base_env.get(temporary.CONFIG_ENV))
            context_length, completion_tokens = lease["context_length"], lease["max_completion_tokens"]
        else:
            from local_model_runtime import CONTEXT_LENGTH, MAX_COMPLETION_TOKENS
            context_length, completion_tokens = CONTEXT_LENGTH, MAX_COMPLETION_TOKENS
        # These routes have a smaller, explicitly provisioned context window.
        # Never inherit proxy routing or an output/thinking budget from another run.
        environment.update(CLAUDE_CODE_MAX_OUTPUT_TOKENS=str(completion_tokens), MAX_THINKING_TOKENS="0",
                           CLAUDE_CODE_DISABLE_THINKING="1", CLAUDE_CODE_MAX_CONTEXT_TOKENS=str(context_length),
                           CLAUDE_CODE_AUTO_COMPACT_WINDOW=str(context_length),
                           NO_PROXY="127.0.0.1,localhost,::1", no_proxy="127.0.0.1,localhost,::1")
    environment["CLAUDE_HARNESS_CLI_MODE"] = mode
    environment["ANTHROPIC_CUSTOM_HEADERS"] = headers
    return environment


def read_settings():
    """Resolve existing credentials read-only; do not migrate managed FCC config."""
    model = os.environ.get("CLAUDE_HARNESS_MODEL")
    if is_local_model(model) or is_gateway_model(model):
        # Match the isolated local/gateway proxy authentication. Saved cloud
        # credentials and global fallback settings must not enter this launcher.
        return compose_settings_snapshot({}, {"HOST": "127.0.0.1",
            "PORT": os.environ.get("PORT", "18084" if is_gateway_model(model) else "18083")}).settings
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
    from free_claude_code.cli.launchers import claude, runner
    from free_claude_code.cli.launchers.common import run_client_process
    base = {"CLAUDE_CONFIG_DIR": "/synthetic/claude-config", "CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "compatibility-check", "ANTHROPIC_CUSTOM_HEADERS": "X-Unrelated: forbidden", "ANTHROPIC_API_KEY": "forbidden", **{name: "1" for name in PROVIDER_SELECTOR_VARIABLES}, **{name: "1" for name in INHERITED_CUSTOMIZATION_VARIABLES}}
    expected = custom_headers({"fcc_model": base["CLAUDE_HARNESS_MODEL"]}, base["CLAUDE_HARNESS_CURRENT_RUN_ID"])
    env = build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="synthetic-check-token", base_env=base)
    selectors_removed = all(name not in env for name in PROVIDER_SELECTOR_VARIABLES)
    isolation_applied = all(env.get(name) == value for name, value in ISOLATION_ENVIRONMENT.items()) and all(name not in env for name in INHERITED_CUSTOMIZATION_VARIABLES)
    # Only the reviewed Claude spec is safe to exec: it allocates no temporary
    # resources requiring the upstream runner to survive the child process.
    spec = claude.SPEC
    launcher_contract = (
        callable(claude.launch)
        and claude.launch_harness is runner.launch_harness
        and callable(runner.get_settings)
        and runner.run_client_process is run_client_process
        and claude.build_claude_proxy_env is fcc_build_env
        and spec.binary_name == "claude"
        and spec.configure is claude._configure
        and spec.catalog_view is None
        and spec.compatibility_check is None
    )
    # Exercise the actual prepared-command boundary with inert arguments. None
    # deliberately disallows file allocation; no settings, binary or proxy I/O.
    if launcher_contract:
        arguments = ["--print", "--model", base["CLAUDE_HARNESS_MODEL"]]
        context = runner.LaunchContext(
            "/synthetic/claude", None, "http://127.0.0.1:18082",
            "synthetic-check-token", base, None,
        )
        expected_command = [context.binary_path, *arguments]
        try:
            prepared = spec.configure(context, arguments, None)
            launcher_contract = (
                prepared.command == expected_command
                and prepared.activation_check is None
                and prepared.env == fcc_build_env(
                    proxy_root_url=context.proxy_root_url,
                    auth_token=context.auth_token, base_env=base,
                )
            )
        except (AttributeError, TypeError, ValueError, runner.LaunchError):
            launcher_contract = False
    compatible = launcher_contract and env.get("ANTHROPIC_CUSTOM_HEADERS") == expected and "ANTHROPIC_API_KEY" not in env and env.get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:18082" and selectors_removed and isolation_applied
    return {"compatible": compatible, "launcher_contract": "native-harness-runner", "process_local_overlay": True, "routing_headers_preserved": env.get("ANTHROPIC_CUSTOM_HEADERS") == expected, "provider_selectors_removed": selectors_removed, "isolation_environment_applied": isolation_applied, "installed_fcc_modified": False}


def main():
    if sys.argv[1:] == ["--harness-check"]:
        result = compatibility()
        print(json.dumps(result))
        return 0 if result["compatible"] else 2
    if not compatibility()["compatible"]:
        raise ModelPolicyError("Installed FCC launcher contract changed; review before launching")
    # Validate before the launcher reads credentials or begins a child process.
    custom_headers({"fcc_model": os.environ.get("CLAUDE_HARNESS_MODEL")}, os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"))
    from free_claude_code.cli.launchers import claude, runner
    original_settings = runner.get_settings
    original_process = runner.run_client_process
    try:
        claude.build_claude_proxy_env = build_harness_env
        runner.get_settings = read_settings
        if launch_lifetime.inherited_leases(os.environ, os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID")):
            runner.run_client_process = exec_harness_client
        claude.launch(sys.argv[1:])
    finally:
        # Normal exec never returns; errors and non-owned interactive launches
        # still restore the imported modules for embedders and diagnostics.
        claude.build_claude_proxy_env = fcc_build_env
        runner.get_settings = original_settings
        runner.run_client_process = original_process
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ModelPolicyError, OSError) as error:
        print(f"fcc-harness-client: {error}", file=sys.stderr)
        raise SystemExit(2)
