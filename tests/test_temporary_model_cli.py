"""Exercise the operator CLI with real private leases and a synthetic catalog."""
from contextlib import redirect_stderr, redirect_stdout
import datetime as dt
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import temporary_model_policy as policy


class TemporaryModelCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config = Path(temporary.name) / "private" / "leases.json"
        self.now = dt.datetime(2026, 10, 20, tzinfo=dt.timezone.utc).timestamp()
        clock = mock.patch.object(policy.time, "time", return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        catalog = mock.patch.object(policy, "ollama_catalog", return_value={
            "source": policy.OLLAMA_CATALOG, "fresh": True, "pricing_verified": False,
        })
        self.catalog = catalog.start()
        self.addCleanup(catalog.stop)
        environment = mock.patch.dict(os.environ, {}, clear=False)
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"):
            os.environ.pop(name, None)

    def cli(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        previous_umask = os.umask(0o077)
        try:
            with mock.patch.object(sys, "argv", [
                str(ROOT / "bin/temporary-model"), "--config", str(self.config), *arguments
            ]), redirect_stdout(output), redirect_stderr(errors):
                with self.assertRaises(SystemExit) as raised:
                    runpy.run_path(str(ROOT / "bin/temporary-model"), run_name="__main__")
        finally:
            os.umask(previous_umask)
        return raised.exception.code, output.getvalue(), errors.getvalue()

    def test_enable_inspect_disable_preserves_retained_identity(self):
        code, output, _ = self.cli("enable-ollama", "--profile", "workspace",
                                   "--profile", "research", "--priority", "123")
        self.assertEqual(code, 0, output)
        created = json.loads(output)
        self.assertTrue(created["active"])
        self.assertFalse(created["persistent_defaults_changed"])
        self.assertEqual(created["priority"], 123)
        self.assertEqual(created["profiles"], ["research", "workspace"])
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.parent.stat().st_mode & 0o777, 0o700)
        code, output, _ = self.cli("status")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["leases"][0]["lease_id"], created["lease_id"])
        code, output, _ = self.cli("disable", created["lease_id"])
        self.assertEqual(code, 0)
        disabled = json.loads(output)
        self.assertFalse(disabled["enabled"])
        self.assertFalse(disabled["active"])
        self.assertEqual(disabled["selector"], created["selector"])
        self.assertEqual(len(policy.load(self.config)["leases"]), 1)

    def test_enable_zenmux_requires_explicit_cutoff_and_keeps_key_out_of_lease(self):
        code, output, _ = self.cli("enable-zenmux", "--profile", "workspace",
                                   "--profile", "research", "--until", "2026-10-26T00:00:00Z",
                                   "--provider-credit-limit-usd", "0.00",
                                   "--confirm-provider-credit-limit")
        self.assertEqual(code, 0, output)
        created = json.loads(output)
        self.assertTrue(created["active"])
        self.assertEqual(created["provider"], "zenmux")
        self.assertEqual(created["model_id"], policy.ZENMUX_MODEL)
        self.assertEqual(created["expires_at"], "2026-10-26T00:00:00Z")
        self.assertEqual(created["provider_credit_limit_usd"], "0.00")
        self.assertTrue(created["provider_credit_limit_confirmed"])
        self.assertNotIn("api_key", created)
        self.assertNotIn("ZENMUX_API_KEY", output)
        self.assertEqual(created["profiles"], ["research", "workspace"])

    def test_zenmux_cutoff_cannot_exceed_the_six_day_offer_window(self):
        for cutoff in ("2026-10-26T00:00:01Z", "2026-10-27T00:00:00Z"):
            with self.subTest(cutoff=cutoff):
                code, _, _ = self.cli("enable-zenmux", "--profile", "workspace", "--until", cutoff,
                                      "--provider-credit-limit-usd", "0.00",
                                      "--confirm-provider-credit-limit")
                self.assertEqual(code, 2)
                self.assertFalse(self.config.exists())
        self.catalog.assert_not_called()

    def test_expiry_is_effective_without_a_restore_process_or_file_rewrite(self):
        code, output, _ = self.cli("enable-ollama", "--profile", "workspace")
        self.assertEqual(code, 0, output)
        original = self.config.read_bytes()
        end = dt.datetime.fromisoformat(policy.OLLAMA_EXPIRES.replace("Z", "+00:00")).timestamp()
        self.clock.return_value = end - policy.CUTOFF_MARGIN_SECONDS
        code, output, _ = self.cli("status")
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(output)["leases"][0]["active"])
        self.assertEqual(self.config.read_bytes(), original)

    def test_invalid_requests_do_not_write_or_fetch(self):
        requests = [
            ("enable-ollama", "--profile", "not-a-profile"),
            ("enable-ollama", "--profile", "workspace", "--priority", "0"),
            ("enable-ollama", "--profile", "workspace", "--priority", "1001"),
            ("enable-openrouter", "--profile", "workspace", "--model", "openrouter/free",
             "--until", "2026-10-21T00:00:00Z"),
            ("enable-openrouter", "--profile", "workspace", "--model", "test/model",
             "--until", "2026-10-21T00:00:00"),
            ("enable-zenmux", "--profile", "workspace", "--until", "2026-10-26T00:00:00",
             "--provider-credit-limit-usd", "0.00", "--confirm-provider-credit-limit"),
        ]
        for arguments in requests:
            with self.subTest(arguments=arguments):
                code, output, _ = self.cli(*arguments)
                self.assertEqual(code, 2, output)
                self.assertFalse(self.config.exists())
        self.catalog.assert_not_called()

    def test_enable_zenmux_requires_explicit_provider_spend_cap_attestation(self):
        for arguments in (
            ("enable-zenmux", "--profile", "workspace", "--until", "2026-10-26T00:00:00Z"),
            ("enable-zenmux", "--profile", "workspace", "--until", "2026-10-26T00:00:00Z",
             "--provider-credit-limit-usd", "0.00"),
            ("enable-zenmux", "--profile", "workspace", "--until", "2026-10-26T00:00:00Z",
             "--provider-credit-limit-usd", "-1", "--confirm-provider-credit-limit"),
        ):
            with self.subTest(arguments=arguments):
                code, _, _ = self.cli(*arguments)
                self.assertEqual(code, 2)
                self.assertFalse(self.config.exists())

    def test_worker_environment_rejects_read_and_write_before_state_access(self):
        for name in ("HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"):
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: "owned-worker"}):
                for arguments in (("status",), ("enable-ollama", "--profile", "workspace")):
                    code, output, error = self.cli(*arguments)
                    self.assertEqual(code, 2)
                    self.assertEqual(output, "")
                    self.assertIn("Delegated workers", error)
                    self.assertFalse(self.config.parent.exists())
        self.catalog.assert_not_called()

    def test_missing_enable_arguments_cannot_activate_default_profiles(self):
        code, _, error = self.cli("enable-ollama")
        self.assertEqual(code, 2)
        self.assertIn("--profile", error)
        self.assertFalse(self.config.parent.exists())
        self.catalog.assert_not_called()

    def test_reasoning_capacity_requires_explicit_ollama_flag(self):
        code, output, _ = self.cli("enable-ollama", "--profile", "workspace", "--capacity-preset", "reasoning")
        self.assertEqual(code, 0, output)
        created = json.loads(output)
        self.assertEqual((created["context_length"], created["max_completion_tokens"]), (131072, 8192))
        self.assertEqual(created["header_timeout_seconds"], 90)
        code, output, _ = self.cli("enable-ollama", "--profile", "workspace")
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["capacity_preset"], "conservative")
        for arguments in (
            ("enable-ollama", "--profile", "workspace", "--capacity-preset", "unlimited"),
            ("enable-openrouter", "--profile", "workspace", "--model", "test/model",
             "--until", "2026-10-21T00:00:00Z", "--capacity-preset", "reasoning"),
        ):
            code, _, error = self.cli(*arguments)
            self.assertEqual(code, 2)
            self.assertTrue(error)
        self.assertEqual(len(policy.load(self.config)["leases"]), 2)


if __name__ == "__main__":
    unittest.main()
