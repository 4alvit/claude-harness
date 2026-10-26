"""Process ownership regressions for the optional Java fixture preparation."""
import importlib.util
from contextlib import nullcontext
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location(
    "artemis_helper_runner", Path(__file__).resolve().parents[1] / "scripts/test-artemis-helper.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class OwnedProcess:
    """An entered Popen context would hide an unbounded wait in these paths."""
    def __init__(self, error=None):
        self.pid = 12345
        self.returncode = None if error is not None else 0
        self.stdin, self.stdout, self.stderr = (io.StringIO() for _ in range(3))
        self.communicate = Mock(return_value=("fixture output", None), side_effect=error)
        self.wait = Mock(return_value=0)
        self.kill = Mock()

    def __enter__(self):
        raise AssertionError("Popen context entry would permit an unbounded exit wait")

    def __exit__(self, *_):
        raise AssertionError("Popen context exit must never run")


class HelperRunnerTests(unittest.TestCase):
    def invoke(self, process, group_error=None, **kwargs):
        with patch.object(runner.subprocess, "Popen", return_value=process) as launch, \
                patch.object(runner.os, "killpg", side_effect=group_error) as group:
            self.launch, self.group = launch, group
            return runner.run_command(["fixture"], env={}, deadline=time.monotonic() + 30, **kwargs)

    def assert_closed(self, process):
        self.assertTrue(all(stream.closed for stream in (process.stdin, process.stdout, process.stderr)))

    def test_success_captures_output_and_closes_owned_streams(self):
        process = OwnedProcess()
        self.assertEqual(self.invoke(process, capture=True, limit=2), "fixture output")
        self.assertTrue(self.launch.call_args.kwargs["start_new_session"])
        self.assertEqual(self.launch.call_args.kwargs["stdout"], subprocess.PIPE)
        process.communicate.assert_called_once_with(timeout=2)
        process.wait.assert_not_called()
        self.group.assert_not_called()
        self.assert_closed(process)

    def test_nonzero_exit_preserves_status_and_closes_streams(self):
        process = OwnedProcess()
        process.returncode = 7
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            self.invoke(process)
        self.assertEqual(caught.exception.returncode, 7)
        self.group.assert_not_called()
        self.assert_closed(process)

    def test_expired_budget_does_not_start_process(self):
        with patch.object(runner.subprocess, "Popen") as launch:
            with self.assertRaises(TimeoutError):
                runner.run_command(["fixture"], env={}, deadline=time.monotonic() - 1)
            launch.assert_not_called()

    def test_timeout_terminates_group_and_reaps_without_draining_pipes(self):
        error = subprocess.TimeoutExpired("fixture", 1)
        process = OwnedProcess(error)
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            self.invoke(process)
        self.assertIs(caught.exception, error)
        self.group.assert_called_once_with(process.pid, signal.SIGKILL)
        process.communicate.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        process.kill.assert_not_called()
        self.assert_closed(process)

    def test_denied_group_kill_falls_back_to_child_and_reports_uncertain_descendants(self):
        process = OwnedProcess(subprocess.TimeoutExpired("fixture", 1))
        with self.assertRaisesRegex(RuntimeError, "process-group termination is unconfirmed"):
            self.invoke(process, PermissionError("test-only denied signal"))
        process.kill.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)
        process.communicate.assert_called_once()
        self.assert_closed(process)

    def test_missing_group_still_reaps_direct_child(self):
        process = OwnedProcess(subprocess.TimeoutExpired("fixture", 1))
        with self.assertRaises(subprocess.TimeoutExpired):
            self.invoke(process, ProcessLookupError())
        process.kill.assert_not_called()
        process.wait.assert_called_once_with(timeout=5)
        self.assert_closed(process)

    def test_cleanup_timeout_remains_bounded_and_closes_pipes(self):
        process = OwnedProcess(subprocess.TimeoutExpired("fixture", 1))
        process.wait.side_effect = subprocess.TimeoutExpired("fixture cleanup", 5)
        with self.assertRaisesRegex(RuntimeError, "cleanup exceeded five seconds"):
            self.invoke(process)
        process.wait.assert_called_once_with(timeout=5)
        process.communicate.assert_called_once()
        self.assert_closed(process)

    def test_denied_direct_kill_still_attempts_bounded_reap(self):
        process = OwnedProcess(subprocess.TimeoutExpired("fixture", 1))
        process.kill.side_effect = PermissionError("test-only denied child signal")
        process.wait.side_effect = subprocess.TimeoutExpired("fixture cleanup", 5)
        with self.assertRaisesRegex(RuntimeError, "termination is unconfirmed"):
            self.invoke(process, PermissionError("test-only denied group signal"))
        process.kill.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)
        self.assert_closed(process)

    def test_handled_termination_cleans_up_and_preserves_exit(self):
        error = SystemExit(143)
        process = OwnedProcess(error)
        with self.assertRaises(SystemExit) as caught:
            self.invoke(process)
        self.assertIs(caught.exception, error)
        process.wait.assert_called_once_with(timeout=5)
        self.assert_closed(process)

    def test_interruption_after_reaping_never_signals_reusable_pid(self):
        error = SystemExit(143)
        process = OwnedProcess(error)
        process.returncode = 0
        with self.assertRaises(SystemExit) as caught:
            self.invoke(process)
        self.assertIs(caught.exception, error)
        self.group.assert_not_called()
        process.kill.assert_not_called()
        process.wait.assert_not_called()
        self.assert_closed(process)

    def assert_main_cleanup_failure(self, group_error, wait_error, message):
        class ContextExitTrap(OwnedProcess):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                raise AssertionError("Old Popen context exit would wait without a timeout")

        process = ContextExitTrap(subprocess.TimeoutExpired("first git command", 30))
        process.wait.side_effect = wait_error
        with patch.object(runner.sys, "argv", ["test-artemis-helper.py"]), \
                patch.object(runner.tempfile, "TemporaryDirectory", return_value=nullcontext("/fixture-not-created")), \
                patch.object(runner.subprocess, "Popen", return_value=process), \
                patch.object(runner.os, "killpg", side_effect=group_error):
            with self.assertRaisesRegex(RuntimeError, message):
                # Exercise the real CLI path, including its first Git command.
                # Against the old nested run(), the context-exit trap fires.
                runner.main()
        process.wait.assert_called_once_with(timeout=5)
        process.communicate.assert_called_once()
        self.assert_closed(process)

    def test_main_denied_group_signal_does_not_enter_unbounded_context_exit(self):
        self.assert_main_cleanup_failure(PermissionError("denied group signal"), None,
                                         "process-group termination is unconfirmed")

    def test_main_cleanup_timeout_does_not_enter_unbounded_context_exit(self):
        self.assert_main_cleanup_failure(None, subprocess.TimeoutExpired("child reap", 5),
                                         "cleanup exceeded five seconds")

    @unittest.skipUnless(os.name == "posix", "The optional fixture launcher owns POSIX process groups")
    def test_real_timed_out_child_is_reaped_and_capture_pipe_closed(self):
        real_popen = subprocess.Popen
        children = []

        def launch(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            children.append(process)
            return process

        try:
            with patch.object(runner.subprocess, "Popen", side_effect=launch):
                started = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired):
                    runner.run_command([sys.executable, "-c", "import time; time.sleep(60)"],
                                       env=os.environ.copy(), deadline=started + 10,
                                       limit=0.1, capture=True)
            self.assertLess(time.monotonic() - started, 7)
            self.assertEqual(len(children), 1)
            self.assertEqual(children[0].returncode, -signal.SIGKILL)
            self.assertTrue(children[0].stdout.closed)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
