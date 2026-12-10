"""The installed FCC launcher strips Anthropic variables; preserve only our route."""
from contextlib import ExitStack
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from fcc_harness_client import INHERITED_CUSTOMIZATION_VARIABLES, ISOLATION_ENVIRONMENT, PROVIDER_SELECTOR_VARIABLES, build_harness_env, compatibility, fcc_build_env
import fcc_harness_client as client
import launch_lifetime
from model_policy import ModelPolicyError
from free_claude_code.cli.launchers import claude, common, runner
from free_claude_code.config.loader import ManagedConfigStore


class ClientEnvironmentTests(unittest.TestCase):
    def test_original_strips_headers_but_overlay_reconstructs_exact_values(self):
        base = {"PATH": "/usr/bin", "CLAUDE_HARNESS_MODEL": "open_router/qwen/qwen3.8-27b:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-test", "ANTHROPIC_CUSTOM_HEADERS": "Authorization: forbidden\nX-Harness-Model: paid", "ANTHROPIC_API_KEY": "old-key", "ANTHROPIC_BASE_URL": "https://invalid.example"}
        kwargs = {"proxy_root_url": "http://127.0.0.1:18082", "auth_token": "local-synthetic-token", "base_env": base}
        self.assertNotIn("ANTHROPIC_CUSTOM_HEADERS", fcc_build_env(**kwargs))
        built = build_harness_env(**kwargs)
        self.assertEqual(built["ANTHROPIC_CUSTOM_HEADERS"], "X-Harness-Model: open_router/qwen/qwen3.8-27b:free\nX-Harness-Run-ID: run-test")
        self.assertNotIn("ANTHROPIC_API_KEY", built)
        self.assertEqual(built["ANTHROPIC_AUTH_TOKEN"], "local-synthetic-token")
        self.assertEqual(built["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18082")
        self.assertEqual(base["ANTHROPIC_API_KEY"], "old-key")

    def test_invalid_missing_or_injected_routing_metadata_is_rejected(self):
        for base in ({}, {"CLAUDE_HARNESS_MODEL": "open_router/openai/gpt-4o", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run"}, {"CLAUDE_HARNESS_MODEL": "open_router/openrouter/free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run\nX-Evil: 1"}):
            with self.assertRaises(ModelPolicyError):
                build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="synthetic", base_env=base)

    def test_installed_launcher_contract(self):
        self.assertTrue(compatibility()["compatible"])
        self.assertTrue(compatibility()["provider_selectors_removed"])
        self.assertTrue(compatibility()["isolation_environment_applied"])

    def test_inherited_provider_selectors_cannot_bypass_local_proxy(self):
        for selected in PROVIDER_SELECTOR_VARIABLES:
            with self.subTest(provider=selected):
                base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-test", selected: "1"}
                kwargs = {"proxy_root_url": "http://127.0.0.1:18082", "auth_token": "synthetic", "base_env": base}
                self.assertEqual(fcc_build_env(**kwargs)[selected], "1")
                result = build_harness_env(**kwargs)
                self.assertTrue(all(name not in result for name in PROVIDER_SELECTOR_VARIABLES))
                self.assertEqual(result["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18082")
                self.assertEqual(base[selected], "1")

    def test_bare_and_standard_modes_apply_isolation_without_inherited_simple(self):
        for mode in ("bare", "standard"):
            with self.subTest(mode=mode):
                base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-test", "CLAUDE_HARNESS_CLI_MODE": mode, **{name: "1" for name in INHERITED_CUSTOMIZATION_VARIABLES}, **{name: "0" for name in ISOLATION_ENVIRONMENT}}
                result = build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="synthetic", base_env=base)
                self.assertEqual(result["CLAUDE_HARNESS_CLI_MODE"], mode)
                self.assertTrue(all(name not in result for name in INHERITED_CUSTOMIZATION_VARIABLES))
                self.assertTrue(all(result[name] == value for name, value in ISOLATION_ENVIRONMENT.items()))
                self.assertEqual(base["CLAUDE_CODE_SIMPLE"], "1")

    def test_unknown_cli_mode_is_rejected(self):
        base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-test", "CLAUDE_HARNESS_CLI_MODE": "unsafe"}
        with self.assertRaises(ModelPolicyError):
            build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="synthetic", base_env=base)

    def test_explicit_output_token_budget_overrides_inherited_cli_value(self):
        base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free",
                "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-test",
                "CLAUDE_HARNESS_OUTPUT_TOKEN_BUDGET": "32768",
                "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "65536"}
        built = build_harness_env(proxy_root_url="http://127.0.0.1:18082",
                                  auth_token="synthetic", base_env=base)
        self.assertEqual(built["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "32768")
        self.assertNotIn("CLAUDE_HARNESS_OUTPUT_TOKEN_BUDGET", built)
        for value in ("1023", "81921", "32k", "32768\nX-Harness-Model: paid"):
            with self.subTest(value=value), self.assertRaises(ModelPolicyError):
                build_harness_env(proxy_root_url="http://127.0.0.1:18082",
                                  auth_token="synthetic", base_env={**base,
                                      "CLAUDE_HARNESS_OUTPUT_TOKEN_BUDGET": value})

    def test_local_proxy_bypass_is_preserved_without_enabling_model_discovery(self):
        base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free", "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-test",
                "HTTPS_PROXY": "http://proxy.invalid:8080", "NO_PROXY": "example.invalid",
                "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1"}
        built = build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="synthetic", base_env=base)
        self.assertEqual(built["NO_PROXY"], built["no_proxy"])
        self.assertTrue({"127.0.0.1", "localhost", "::1", "example.invalid"}.issubset(built["NO_PROXY"].split(",")))
        self.assertEqual(built["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"], "0")
        self.assertEqual(base["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"], "1")

    def test_new_settings_resolver_is_read_only_and_keeps_managed_auth_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            managed = Path(directory) / ".env"
            original = b"# Keep this file byte-for-byte.\nANTHROPIC_AUTH_TOKEN=managed-token\nHOST=127.0.0.1\nPORT=18082\n"
            managed.write_bytes(original)
            managed.chmod(0o600)
            with mock.patch.object(client, "managed_env_path", return_value=managed), \
                    mock.patch.dict(os.environ, {"PORT": "18111", "ANTHROPIC_AUTH_TOKEN": "inherited-forbidden"}, clear=True), \
                    mock.patch.object(ManagedConfigStore, "initialize", side_effect=AssertionError("No config migration")):
                settings = client.read_settings()
            self.assertEqual(settings.proxy_auth_token, "managed-token")
            self.assertEqual(settings.host, "127.0.0.1")
            self.assertEqual(settings.port, 18111)
            self.assertEqual(managed.read_bytes(), original)
            self.assertEqual(sorted(path.name for path in Path(directory).iterdir()), [".env"])
            self.assertEqual(managed.stat().st_mode & 0o777, 0o600)

    def test_missing_managed_settings_do_not_create_config_or_import_process_auth(self):
        with tempfile.TemporaryDirectory() as directory:
            managed = Path(directory) / "absent" / ".env"
            with mock.patch.object(client, "managed_env_path", return_value=managed), \
                    mock.patch.dict(os.environ, {"ANTHROPIC_AUTH_TOKEN": "inherited-forbidden"}, clear=True), \
                    mock.patch.object(ManagedConfigStore, "initialize", side_effect=AssertionError("No config migration")):
                settings = client.read_settings()
            self.assertEqual(settings.proxy_auth_token, "freecc")
            self.assertFalse(managed.parent.exists())

    def test_compatibility_rejects_specs_needing_catalog_or_native_activation(self):
        for changed in (replace(claude.SPEC, catalog_view="messages"),
                        replace(claude.SPEC, compatibility_check=object()),
                        replace(claude.SPEC, configure=lambda *_: None)):
            with self.subTest(spec=changed), mock.patch.object(claude, "SPEC", changed), \
                    mock.patch.object(client, "read_settings", side_effect=AssertionError("No settings read")):
                self.assertFalse(compatibility()["compatible"])
                with self.assertRaisesRegex(ModelPolicyError, "contract changed"):
                    client.main()


class NativeRunnerLaunchTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.dict(os.environ, {
            "CLAUDE_CONFIG_DIR": "/synthetic/claude-config",
            "PATH": os.environ.get("PATH", ""),
            "CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free",
            "CLAUDE_HARNESS_CURRENT_RUN_ID": "run-launch",
            "ANTHROPIC_API_KEY": "forbidden-key",
            "ANTHROPIC_AUTH_TOKEN": "forbidden-token",
            "ANTHROPIC_CUSTOM_HEADERS": "X-Unrelated: forbidden",
        }, clear=True))
        self.arguments = ["--print", "--model", os.environ["CLAUDE_HARNESS_MODEL"], "--tools", "Read", "--permission-mode", "dontAsk"]
        self.stack.enter_context(mock.patch.object(sys, "argv", ["fcc-harness-client", *self.arguments]))
        self.settings = self.stack.enter_context(mock.patch.object(client, "read_settings", return_value=SimpleNamespace(
            host="127.0.0.1", port=18082, proxy_auth_token="  synthetic-token  ")))
        self.resolve = self.stack.enter_context(mock.patch.object(runner, "resolve_client_binary", return_value="/synthetic/claude"))
        self.preflight = self.stack.enter_context(mock.patch.object(runner, "ensure_proxy_available", return_value=None))
        self.catalog = self.stack.enter_context(mock.patch.object(runner, "fetch_proxy_model_catalog", side_effect=AssertionError("No catalog fetch")))
        self.native_check = self.stack.enter_context(mock.patch.object(runner, "_check_native", side_effect=AssertionError("No native probe")))

    def assert_launch(self, command, environment):
        self.assertEqual(command, ["/synthetic/claude", *self.arguments])
        self.assertEqual(environment["ANTHROPIC_CUSTOM_HEADERS"], "X-Harness-Model: open_router/cohere/north-mini-code:free\nX-Harness-Run-ID: run-launch")
        self.assertEqual(environment["ANTHROPIC_AUTH_TOKEN"], "synthetic-token")
        self.assertEqual(environment["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18082")
        self.assertNotIn("ANTHROPIC_API_KEY", environment)
        self.assertEqual(environment["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"], "0")
        self.assertNotIn(launch_lifetime.RECEIPT_ENV, environment)
        self.settings.assert_called_once_with()
        self.preflight.assert_called_once_with("http://127.0.0.1:18082", env=mock.ANY)
        self.catalog.assert_not_called()
        self.native_check.assert_not_called()

    def test_actual_native_runner_receives_exact_command_environment_and_restores_hooks(self):
        sink = mock.Mock()
        with mock.patch.object(common, "run_client_process", sink), mock.patch.object(runner, "run_client_process", sink):
            self.assertEqual(client.main(), 0)
            self.assertIs(runner.run_client_process, sink)
        self.assert_launch(sink.call_args.kwargs["command"], sink.call_args.kwargs["env"])
        self.assertIs(claude.build_claude_proxy_env, fcc_build_env)
        self.assertIsNot(runner.get_settings, self.settings)
        self.assertTrue(compatibility()["compatible"])

    def test_owned_launch_execs_in_place_and_preserves_private_lease(self):
        class ExecReached(BaseException):
            pass

        with tempfile.TemporaryFile() as lease:
            os.fchmod(lease.fileno(), 0o600)
            os.environ[launch_lifetime.LEASE_ENV] = launch_lifetime.lease_manifest("run-launch", [lease.fileno()])
            os.set_inheritable(lease.fileno(), False)
            with mock.patch.object(client.os, "execvpe", side_effect=ExecReached) as execute:
                with self.assertRaises(ExecReached):
                    client.main()
            binary, command, environment = execute.call_args.args
            self.assertEqual(binary, "/synthetic/claude")
            self.assert_launch(command, environment)
            self.assertEqual(launch_lifetime.inherited_leases(environment, "run-launch"), (lease.fileno(),))
            self.assertTrue(os.get_inheritable(lease.fileno()))
        self.assertTrue(compatibility()["compatible"])

    def test_bad_route_fails_before_settings_binary_resolution_or_launch(self):
        os.environ["CLAUDE_HARNESS_CURRENT_RUN_ID"] = "bad\nX-Injected: 1"
        with self.assertRaises(ModelPolicyError):
            client.main()
        self.settings.assert_not_called()
        self.resolve.assert_not_called()
        self.preflight.assert_not_called()

    def test_failed_preflight_restores_hooks_without_launch(self):
        self.preflight.return_value = "synthetic unavailable"
        with mock.patch.object(client.os, "execvpe", side_effect=AssertionError("No exec")), \
                self.assertRaises(SystemExit) as stopped:
            client.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertTrue(compatibility()["compatible"])


if __name__ == "__main__":
    unittest.main()
