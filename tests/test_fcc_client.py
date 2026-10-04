"""The installed FCC launcher strips Anthropic variables; preserve only our route."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from fcc_harness_client import INHERITED_CUSTOMIZATION_VARIABLES, ISOLATION_ENVIRONMENT, PROVIDER_SELECTOR_VARIABLES, build_harness_env, compatibility, fcc_build_env
from model_policy import ModelPolicyError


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


if __name__ == "__main__":
    unittest.main()
