"""Exercise the actual runner watchdog with disposable local workers."""
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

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

    def test_hung_process_inspector_is_killed_and_reaped_within_its_budget(self):
        inspect = runpy.run_path(str(self.runner))["inspect_processes"]
        children = []
        popen = subprocess.Popen
        def capture(*args, **kwargs):
            child = popen(*args, **kwargs)
            children.append(child)
            return child
        started = time.monotonic()
        with patch("subprocess.Popen", side_effect=capture):
            with self.assertRaisesRegex(ValueError, "process_inspection_unavailable"):
                inspect([sys.executable, "-c", "import time; time.sleep(60)"], timeout=.5)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].returncode)

    def test_background_thread_cleanup_preserves_main_signal_handlers(self):
        terminate = runpy.run_path(str(self.runner))["terminate_group"]
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        receipts, errors = [], []
        def cleanup_child():
            try:
                receipts.append(terminate(child, verify=True))
            except Exception as error:
                errors.append(error)
        thread = threading.Thread(target=cleanup_child, daemon=True)
        try:
            thread.start()
            thread.join(timeout=12)
            self.assertFalse(thread.is_alive(), "background cleanup exceeded its bounded deadline")
            self.assertEqual(errors, [])
            self.assertEqual(len(receipts), 1)
            self.assertTrue(receipts[0]["cleanup_complete"])
            self.assertTrue(receipts[0]["owned_group_stopped"])
            self.assertTrue(receipts[0]["leader_reaped"])
            self.assertIsNotNone(child.returncode)
            self.assertEqual(handlers, {sig: signal.getsignal(sig) for sig in handlers})
        finally:
            if child.returncode is None:
                child.kill()
                child.wait(timeout=3)

    def test_unkillable_inspector_never_uses_an_unbounded_reap(self):
        inspect = runpy.run_path(str(self.runner))["inspect_processes"]
        child = Mock(returncode=None)
        child.communicate.side_effect = subprocess.TimeoutExpired("synthetic", .2)
        child.wait.side_effect = subprocess.TimeoutExpired("synthetic", .2)
        with patch("subprocess.Popen", return_value=child):
            with self.assertRaisesRegex(ValueError, "process_inspection_unavailable"):
                inspect(["synthetic"], timeout=.2)
        child.kill.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 1)
        self.assertGreaterEqual(child.wait.call_args.kwargs["timeout"], 0)
        self.assertLessEqual(child.wait.call_args.kwargs["timeout"], .2)

    def test_eperm_requires_complete_all_zombie_inspection_and_cleanup_is_not_repeated(self):
        for listing, expected in (("12345 12345 Z\n12346 12345 Z\n", True),
                                  ("12345 12345 Z\n12346 12345 S\n", False),
                                  ("12346 12345 Z\n", False), ("truncated\n", False)):
            with self.subTest(listing=listing):
                terminate = runpy.run_path(str(self.runner))["terminate_group"]
                child = SimpleNamespace(pid=12345, returncode=None)
                def reap(*, timeout):
                    self.assertGreaterEqual(timeout, 0)
                    self.assertLessEqual(timeout, 8)
                    child.returncode = 0
                child.wait = reap
                with patch("os.waitid", return_value=object()), patch("os.killpg", side_effect=PermissionError) as send, \
                     patch.dict(terminate.__globals__, {"inspect_processes": lambda *a, **kw: listing}):
                    receipt = terminate(child, verify=True)
                    sent = send.call_count
                    self.assertIs(terminate(child, verify=True), receipt)
                    self.assertEqual(send.call_count, sent)
                self.assertEqual(receipt["cleanup_complete"], expected)
                self.assertEqual(receipt["owned_group_stopped"], expected)
                self.assertTrue(receipt["leader_reaped"])

    def test_hung_group_inspection_and_repeated_signals_still_write_failed_result(self):
        self.enable_protocol()
        # Only the disposable runner copy is instrumented. The actual Popen
        # inspection helper must time out a real sleeping child, not a mock.
        source = self.runner.read_text()
        injection = '''
_real_popen = subprocess.Popen
def cleanup_fixture_popen(command, *args, **kwargs):
    if command[0] == "/bin/ps" and "-axo" in command:
        marker = ROOT / "cleanup-inspections"
        with marker.open("a") as output:
            output.write("inspection\\n")
        command = [sys.executable, "-c", "import time; time.sleep(60)"]
    return _real_popen(command, *args, **kwargs)
subprocess.Popen = cleanup_fixture_popen
'''
        self.assertIn('\nif __name__ == "__main__":', source)
        self.runner.write_text(source.replace('\nif __name__ == "__main__":', injection + '\nif __name__ == "__main__":'))
        started = time.monotonic()
        child = subprocess.Popen(self.command("timeout", "--profile", "workspace",
            "--first-output-timeout", ".2", "--timeout", "10"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 8
            while not (self.root / "cleanup-inspections").exists() and child.poll() is None:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
            self.assertTrue((self.root / "cleanup-inspections").exists())
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGTERM):
                os.kill(child.pid, sig)
            output, error = child.communicate(timeout=9)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(error, "")
        self.assertEqual(child.returncode, 1)
        result = json.loads(output)
        retained = json.loads((Path(result["artifacts"]) / "result.json").read_text())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(retained["status"], "failed")
        self.assertIsNotNone(result["finished_at"])
        self.assertEqual(result["liveness"]["timeout_reason"], "first_output_timeout")
        self.assertFalse(result["cleanup"]["owned_group_stopped"])
        self.assertFalse(result["cleanup"]["cleanup_complete"])
        self.assertTrue(result["cleanup"]["leader_reaped"])
        self.assertEqual(result["cleanup"]["reason"], "process_inspection_unavailable")
        self.assertEqual(retained["cleanup"], result["cleanup"])
        self.assertEqual((self.root / "cleanup-inspections").read_text().count("inspection"), 3)
        # The original wall-clock trigger must survive the same cleanup error.
        wall_process, wall_result = self.run_task("timeout", "--profile", "workspace",
            "--first-output-timeout", "5", "--timeout", ".2")
        self.assertEqual(wall_process.returncode, 1)
        self.assertEqual(wall_result["status"], "failed")
        self.assertEqual(wall_result["liveness"]["timeout_reason"], "wall_clock")
        self.assertFalse(wall_result["cleanup"]["owned_group_stopped"])
        self.assertEqual((self.root / "cleanup-inspections").read_text().count("inspection"), 6)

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
