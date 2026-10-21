"""Exercise the actual runner watchdog with disposable local workers."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_runner import RunnerTests


class RunnerLivenessTests(unittest.TestCase):
    setUp = RunnerTests.setUp
    tearDown = RunnerTests.tearDown
    runner_command = RunnerTests.runner_command
    command = RunnerTests.command
    run_task = RunnerTests.run_task

    def enable_protocol(self):
        self.proxy_status["liveness_protocol"] = 1
        self.proxy_status_file.write_text(json.dumps(self.proxy_status))

    def test_first_output_timeout_stops_owned_worker_and_seals_empty_run(self):
        self.enable_protocol()
        process, result = self.run_task("timeout", "--profile", "workspace",
            "--first-output-timeout", "0.2", "--timeout", "10")
        self.assertEqual(process.returncode, 124)
        self.assertEqual(result["liveness"]["timeout_reason"], "first_output_timeout")
        self.assertTrue(result["liveness"]["sealed"])
        self.assertTrue(result["liveness"]["all_closed"])
        self.assertTrue(result["cleanup"]["owned_group_stopped"])
        state = json.loads(subprocess.run(
            [sys.executable, str(self.root / "bin/harness"), "status", result["run_id"]], capture_output=True, text=True,
            check=True, timeout=5).stdout)
        self.assertTrue(state["liveness_observation"]["sealed"])
        self.assertNotIn("nonce", state["liveness_observation"])

    def test_idle_timeout_does_not_invent_stream_close_ack(self):
        self.enable_protocol()
        self.fixture.write_text('''#!/usr/bin/env python3
import os,sys,time,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).parent/'lib'))
import liveness_store
run=os.environ['CLAUDE_HARNESS_CURRENT_RUN_ID']; nonce=os.environ['CLAUDE_HARNESS_LIVENESS_NONCE']
record=liveness_store.open_request_activity(run,nonce,'fixture-request',model=os.environ['CLAUDE_HARNESS_MODEL'])
stamp=time.monotonic()
record.write({'stage':'streaming','first_output_monotonic':stamp,'last_output_monotonic':stamp,'thinking_events':1})
time.sleep(60)
''')
        process, result = self.run_task("unused", "--profile", "workspace",
            "--first-output-timeout", "3", "--idle-output-timeout", "0.2", "--timeout", "10")
        self.assertEqual(process.returncode, 124)
        self.assertEqual(result["liveness"]["timeout_reason"], "output_idle_timeout")
        self.assertFalse(result["liveness"]["all_closed"])
        self.assertTrue(result["cleanup"]["owned_group_stopped"])

    def test_old_proxy_cannot_silently_ignore_watchdog(self):
        process = subprocess.run(self.command("timeout", "--profile", "workspace",
            "--first-output-timeout", "0.2"), capture_output=True, text=True, timeout=5)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("matching owned proxy", process.stdout)
        self.assertFalse((self.root / "received.json").exists())

    def test_total_deadline_is_distinct_from_output_watchdog(self):
        self.enable_protocol()
        process, result = self.run_task("timeout", "--profile", "workspace",
            "--first-output-timeout", "10", "--timeout", "0.3")
        self.assertEqual(process.returncode, 124)
        self.assertEqual(result["liveness"]["timeout_reason"], "wall_clock")
        self.assertTrue(result["cleanup"]["owned_group_stopped"])
        self.assertTrue(result["liveness"]["sealed"])
        self.assertTrue(result["liveness"]["all_closed"])

    def test_native_watchdog_is_explicitly_unsupported(self):
        process = subprocess.run(self.command("unused", "--backend", "claude-native",
            "--profile", "workspace", "--first-output-timeout", "1"),
            capture_output=True, text=True, timeout=5)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("requires an FCC run", process.stdout)

    def test_actual_fcc_launcher_preserves_only_validated_liveness_header(self):
        try:
            import fcc_harness_client as client
        except ModuleNotFoundError:
            self.skipTest("Installed FCC Python is required")
        model = "open_router/cohere/north-mini-code:free"
        source = {"CLAUDE_HARNESS_MODEL": model,
                  "CLAUDE_HARNESS_CURRENT_RUN_ID": "20261020T000000Z-12345678",
                  "CLAUDE_HARNESS_LIVENESS_NONCE": "a" * 32,
                  "ANTHROPIC_CUSTOM_HEADERS": "X-Untrusted: bad"}
        with patch("liveness_store.snapshot", return_value={"model": model, "sealed": False}):
            actual = client.build_harness_env(proxy_root_url="http://127.0.0.1:18482",
                auth_token="synthetic", base_env=source)
        self.assertIn("X-Harness-Liveness: " + "a" * 32, actual["ANTHROPIC_CUSTOM_HEADERS"])
        self.assertNotIn("X-Untrusted", actual["ANTHROPIC_CUSTOM_HEADERS"])
        with patch("liveness_store.snapshot", return_value={"model": model, "sealed": True}):
            with self.assertRaises(ValueError):
                client.build_harness_env(proxy_root_url="http://127.0.0.1:18482",
                    auth_token="synthetic", base_env=source)


del RunnerTests  # reuse its fixture without collecting its entire test class twice

if __name__ == "__main__":
    unittest.main()
