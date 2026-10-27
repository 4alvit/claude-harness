"""Bounded cleanup retries require the same positive lifecycle evidence."""
import fcntl
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_runner import RunnerTests

RUNNER = Path(__file__).resolve().parents[1] / "bin" / "harness"


class CleanupRetryTests(unittest.TestCase):
    def test_inspector_failures_keep_safe_specific_details(self):
        inspect = runpy.run_path(str(RUNNER))["inspect_processes"]
        for mode, detail in (("start", "inspector_start_failed"),
                             ("exit", "inspector_nonzero_exit"),
                             ("size", "inspector_output_limit"),
                             ("timeout", "inspector_timeout")):
            with self.subTest(mode=mode):
                child = Mock(returncode=1 if mode == "exit" else 0)
                child.communicate.return_value = (
                    "private process detail" if mode != "size" else "x" * (4 * 1024 * 1024 + 1), "")
                if mode == "timeout":
                    child.returncode = None
                    child.communicate.side_effect = subprocess.TimeoutExpired("synthetic", .2)
                with patch("subprocess.Popen", side_effect=OSError("private path") if mode == "start" else None,
                           return_value=child):
                    with self.assertRaisesRegex(ValueError, "^process_inspection_unavailable$") as caught:
                        inspect(["synthetic"], timeout=.2)
                self.assertEqual(caught.exception.detail, detail)
                self.assertNotIn("private", str(caught.exception))
                if mode == "timeout":
                    child.kill.assert_called_once_with()
                    self.assertLessEqual(child.wait.call_args.kwargs["timeout"], .2)

    def test_retry_requires_complete_snapshot_and_keeps_group_owned_until_reap(self):
        for responses, success, detail in (
                (["truncated\n", "12345 12345 Z\n"], True, "malformed_process_row"),
                (["12346 12345 Z\n"] * 3, False, "owned_leader_missing")):
            with self.subTest(success=success):
                ns = runpy.run_path(str(RUNNER)); terminate = ns["terminate_group"]
                child = SimpleNamespace(pid=12345, returncode=None)
                events = []
                def inspect(*args, **kwargs):
                    self.assertIsNone(child.returncode)
                    self.assertGreater(kwargs["timeout"], 0)
                    self.assertLessEqual(kwargs["timeout"], 2)
                    events.append("inspect")
                    return responses.pop(0)
                def reap(*, timeout):
                    events.append("reap"); child.returncode = 0
                child.wait = reap
                with patch("os.waitid", return_value=object()), patch("os.killpg") as signals, \
                     patch.dict(terminate.__globals__, inspect_processes=inspect):
                    result = terminate(child, verify=True)
                    self.assertIs(terminate(child, verify=True), result)
                self.assertEqual(result["cleanup_complete"], success)
                self.assertEqual(result["owned_group_stopped"], success)
                self.assertTrue(result["leader_reaped"])
                self.assertEqual(result["inspection_error"], detail)
                self.assertEqual(events[-1], "reap")
                self.assertEqual(signals.call_count, 2)

    def test_inspection_retries_do_not_extend_cleanup_deadline(self):
        ns = runpy.run_path(str(RUNNER)); terminate = ns["terminate_group"]
        child = SimpleNamespace(pid=12345, returncode=None)
        clock = [100.0]; timeouts = []
        def inspect(*args, **kwargs):
            timeouts.append(kwargs["timeout"])
            clock[0] += 4
            raise ns["ProcessInspectionError"]("inspector_timeout")
        def reap(*, timeout):
            self.assertEqual(timeout, 0)
            child.returncode = 0
        child.wait = reap
        with patch("os.waitid", return_value=object()), patch("os.killpg"), \
             patch("time.monotonic", side_effect=lambda: clock[0]), \
             patch.dict(terminate.__globals__, inspect_processes=inspect):
            result = terminate(child, verify=True)
        self.assertEqual(len(timeouts), 2)
        self.assertFalse(result["cleanup_complete"])
        self.assertEqual(result["reason"], "worker_cleanup_deadline")

    def test_seal_retries_only_contention_and_keeps_identity(self):
        ns = runpy.run_path(str(RUNNER)); seal = ns["seal_liveness"]
        import liveness_store as store
        with patch.object(store, "seal_run", side_effect=[store.LivenessBusy("busy"), {"sealed": True}]) as call:
            self.assertEqual(seal("owned-run", "same-nonce"), {"sealed": True})
            self.assertEqual(call.call_count, 2)
            self.assertEqual(call.call_args_list[0], call.call_args_list[1])
        for error in (store.LivenessError("corrupt receipt"), OSError("private path")):
            with patch.object(store, "seal_run", side_effect=error) as call:
                with self.assertRaises(type(error)):
                    seal("owned-run", "same-nonce")
                self.assertEqual(call.call_count, 1)
        with patch.object(store, "seal_run", side_effect=store.LivenessBusy("busy")) as call:
            with self.assertRaises(store.LivenessBusy):
                seal("owned-run", "same-nonce")
            self.assertEqual(call.call_count, 2)

    def test_real_lock_timeout_retry_seals_admission_without_inventing_stream_closure(self):
        ns = runpy.run_path(str(RUNNER)); seal = ns["seal_liveness"]
        import liveness_store as store
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            directory = root / ".runs" / "owned-run"
            directory.mkdir(parents=True)
            nonce = "a" * 32
            store.prepare_run(directory, "owned-run", nonce, model="synthetic/model", root=root)
            store.open_request_activity("owned-run", nonce, "open-request", model="synthetic/model", root=root)
            real_seal = store.seal_run
            failures = []
            with (directory / "liveness.lock").open("rb") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                def release_after_timeout(*args, **kwargs):
                    try:
                        return real_seal(*args, **kwargs)
                    except store.LivenessBusy:
                        failures.append("busy")
                        fcntl.flock(held, fcntl.LOCK_UN)
                        raise
                with patch.object(store, "seal_run", side_effect=release_after_timeout), \
                     patch.dict(seal.__globals__, ROOT=root):
                    result = seal("owned-run", nonce)
            self.assertEqual(failures, ["busy"])
            self.assertTrue(result["sealed"])
            self.assertFalse(result["all_closed"])
            self.assertFalse(result["requests"][0]["local_stream_closed"])


class RunnerCleanupProvenanceTests(unittest.TestCase):
    setUp = RunnerTests.setUp
    tearDown = RunnerTests.tearDown
    runner_command = RunnerTests.runner_command
    command = RunnerTests.command
    run_task = RunnerTests.run_task

    def test_failed_seal_preserves_timeout_and_exact_liveness_reason(self):
        self.proxy_status["liveness_protocol"] = 1
        self.proxy_status_file.write_text(json.dumps(self.proxy_status))
        source = self.runner.read_text()
        injection = '''
import liveness_store
def fail_cleanup_seal(*args, **kwargs):
    raise liveness_store.LivenessError("Invalid liveness receipt")
liveness_store.seal_run = fail_cleanup_seal
'''
        self.runner.write_text(source.replace('\nif __name__ == "__main__":',
                                              injection + '\nif __name__ == "__main__":'))
        process, result = self.run_task("timeout", "--profile", "workspace",
                                        "--first-output-timeout", "5", "--timeout", ".3")
        self.assertEqual(process.returncode, 1)
        self.assertFalse(result["cleanup"]["cleanup_complete"])
        self.assertTrue(result["cleanup"]["owned_group_stopped"])
        self.assertEqual(result["cleanup"]["seal_error"], {
            "error_type": "LivenessError", "reason": "Invalid liveness receipt"})
        original = result["result_before_cleanup_override"]
        self.assertEqual(original["status"], "timeout")
        self.assertEqual(original["exit_code"], 124)
        retained = json.loads((Path(result["artifacts"]) / "result.json").read_text())
        self.assertEqual(retained["result_before_cleanup_override"], original)
        self.assertFalse(retained["liveness"]["sealed"])


del RunnerTests
