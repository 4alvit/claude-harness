"""The headless wrapper bounds capture and retains useful failure diagnostics."""
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_headless as target


class HeadlessTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def run_child(self, source, **options):
        return target.run_headless_checks([sys.executable, "-c", source],
                                          log_parent=self.root, **options)

    def saved_log(self):
        paths = list(self.root.glob("harness-headless-*/output.log"))
        self.assertEqual(len(paths), 1)
        self.assertEqual(stat.S_IMODE(paths[0].stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(paths[0].parent.stat().st_mode), 0o700)
        return paths[0]

    def test_timeout_reports_partial_child_output_without_retry_or_extension(self):
        with self.assertRaisesRegex(AssertionError, "last completed case") as raised:
            self.run_child("import time; print('last completed case', flush=True); time.sleep(30)",
                           timeout=2)
        self.assertIn("exceeded 2 seconds", str(raised.exception))
        self.assertIn(str(self.saved_log()), str(raised.exception))
        self.assertEqual(self.saved_log().read_bytes(), b"last completed case\n")

    def test_missing_partial_output_still_fails_with_explicit_diagnostic(self):
        with self.assertRaisesRegex(AssertionError, "no child output captured"):
            self.run_child("import time; time.sleep(30)", timeout=0.2)
        self.assertEqual(self.saved_log().stat().st_size, 0)

    def test_partial_binary_output_is_decoded_and_rendered_tail_is_bounded(self):
        output = b"old discarded prefix" + b"\xff" * 20000 + " final case \u2603".encode()
        tail = target.output_tail(output)
        self.assertLessEqual(len(tail.encode("utf-8")), 16 * 1024)
        self.assertNotIn("old discarded prefix", tail)
        self.assertIn("\ufffd", tail)
        self.assertTrue(tail.endswith(" final case \u2603"))

    def test_text_output_uses_the_same_byte_bound(self):
        tail = target.output_tail("\U0001f30d" * 20000 + "final case")
        self.assertLessEqual(len(tail.encode()), 16 * 1024)
        self.assertTrue(tail.endswith("final case"))

    def test_success_at_exact_output_limit_removes_its_owned_log(self):
        self.run_child("import os; os.write(1, b'x' * 8192)", max_output_bytes=8192)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_nonzero_exit_keeps_merged_raw_bytes_and_bounded_tail(self):
        with self.assertRaisesRegex(AssertionError, "exited with code 7") as raised:
            self.run_child("import os; os.write(1, b'x'*20000); os.write(2, b'fixture failed\\xff'); raise SystemExit(7)")
        self.assertEqual(self.saved_log().read_bytes(), b"x" * 20000 + b"fixture failed\xff")
        tail = str(raised.exception).split("Child output tail:\n", 1)[1]
        self.assertLessEqual(len(tail.encode()), target.OUTPUT_TAIL_BYTES)
        self.assertTrue(tail.endswith("fixture failed\ufffd"))

    def test_output_overflow_fails_without_growing_the_retained_log(self):
        with self.assertRaisesRegex(AssertionError, "output exceeded 8192 bytes") as raised:
            self.run_child("import os, time; os.write(1, b'z'*65536); time.sleep(30)",
                           max_output_bytes=8192)
        self.assertIn("bounded prefix", str(raised.exception))
        self.assertEqual(self.saved_log().read_bytes(), b"z" * 8192)

    def test_eof_does_not_extend_the_process_deadline(self):
        with self.assertRaisesRegex(AssertionError, "exceeded 0.5 seconds"):
            self.run_child("import os, time; os.close(1); os.close(2); time.sleep(30)", timeout=0.5)
        self.assertEqual(self.saved_log().stat().st_size, 0)

    def test_inherited_pipe_timeout_stops_owned_group_after_leader_exits(self):
        with self.assertRaisesRegex(AssertionError, "exceeded 2 seconds"):
            self.run_child("import os, subprocess, sys; "
                           "p=subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                           "print(os.getpid(), p.pid, flush=True); os._exit(0)", timeout=2)
        parent, child = map(int, self.saved_log().read_text().split())
        self.assert_owned_processes_stopped(parent, child)

    def test_nonzero_exit_stops_silent_descendant_before_reaping_leader(self):
        original_killpg = os.killpg
        observed = []

        def stop_owned_group(pid, sig):
            # Observe the OS, not Popen's cached returncode: the failed leader
            # must still belong to us when its group receives the signal.
            status = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            observed.append((status.si_pid, status.si_code, status.si_status, sig))
            original_killpg(pid, sig)

        with patch.object(target.os, "killpg", side_effect=stop_owned_group):
            with self.assertRaisesRegex(AssertionError, "exited with code 7"):
                # A bounded natural lifetime avoids a lasting orphan even if
                # this regression returns. DEVNULL makes EOF arrive promptly.
                self.run_child("import os, subprocess, sys; "
                               "p=subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'], "
                               "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                               "print(os.getpid(), p.pid, flush=True); os._exit(7)", timeout=2)
        parent, child = map(int, self.saved_log().read_text().split())
        self.assertEqual(observed, [(parent, os.CLD_EXITED, 7, signal.SIGKILL)])
        self.assert_owned_processes_stopped(parent, child)

    def test_signal_exit_retains_the_original_status(self):
        with self.assertRaisesRegex(AssertionError, f"exited with code {-signal.SIGTERM}"):
            self.run_child("import os, signal; os.kill(os.getpid(), signal.SIGTERM)", timeout=2)
        self.assertEqual(self.saved_log().stat().st_size, 0)

    def check_wrapper_cancellation(self, signum, diagnostic):
        # The stop file and natural deadline also bound both child lifetimes
        # when exercising a broken wrapper. Cleanup never signals a reaped PID.
        stop = self.root / "stop-children"
        sleeper = ("import pathlib,sys,time; stop=pathlib.Path(sys.argv[1]); "
                   "deadline=time.monotonic()+10\n"
                   "while not stop.exists() and time.monotonic()<deadline: time.sleep(.01)")
        child = ("import os,subprocess,sys\n"
                 f"sleeper={sleeper!r}\n"
                 "p=subprocess.Popen([sys.executable,'-c',sleeper,sys.argv[1]], "
                 "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
                 "print(os.getpid(),p.pid,flush=True)\n"
                 "exec(sleeper)\n"
                 "p.wait(timeout=2)\n")
        wrapper = ("import pathlib,sys\n"
                   "sys.path.insert(0,sys.argv[1])\n"
                   "import test_headless\n"
                   "test_headless.run_headless_checks([sys.executable,'-c',sys.argv[3],sys.argv[4]],"
                   "timeout=15,log_parent=pathlib.Path(sys.argv[2]))\n")
        process = subprocess.Popen(
            [sys.executable, "-c", wrapper, str(target.ROOT / "tests"), str(self.root), child, str(stop)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True,
        )
        pids = None
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                logs = list(self.root.glob("harness-headless-*/output.log"))
                if logs:
                    output = logs[0].read_text()
                    if output.endswith("\n"):
                        pids = tuple(map(int, output.split()))
                        break
                if process.poll() is not None:
                    break
                time.sleep(0.01)
            self.assertIsNotNone(pids, "Wrapper did not start its synthetic children")
            os.killpg(process.pid, signum)
            _, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, -signum)
            self.assertIn(diagnostic, stderr)
            self.assertIn(f"Raw log: {self.saved_log()}", stderr)
            self.assertIn("Child output tail:", stderr)
            self.assertEqual(self.saved_log().read_text().strip(), " ".join(map(str, pids)))
            self.assert_owned_processes_stopped(*pids)
        finally:
            stop.touch()
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
            # Even a failing regression must leave no delayed child process.
            if pids is not None:
                deadline = time.monotonic() + 3
                for pid in pids:
                    while True:
                        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                                               capture_output=True, text=True, timeout=1).stdout.strip()
                        if not state or state.startswith("Z"):
                            break
                        if time.monotonic() >= deadline:
                            self.fail(f"Synthetic cancellation child remains active: {state}")
                        time.sleep(0.01)

    def test_sigterm_cleans_owned_group_and_preserves_signal_exit_and_log(self):
        self.check_wrapper_cancellation(signal.SIGTERM, "cancelled by SIGTERM")

    def test_ctrl_c_cleans_owned_group_and_retains_cancellation_diagnostics(self):
        self.check_wrapper_cancellation(signal.SIGINT, "cancelled by KeyboardInterrupt")

    def test_previous_signal_handlers_are_restored_after_success_and_failure(self):
        def previous(_signum, _frame):
            raise AssertionError("No signal expected in restoration fixture")

        originals = {signum: signal.signal(signum, previous)
                     for signum in (signal.SIGTERM, signal.SIGINT)}
        try:
            self.run_child("pass")
            for signum in originals:
                self.assertIs(signal.getsignal(signum), previous)
            with self.assertRaisesRegex(AssertionError, "exited with code 7"):
                self.run_child("raise SystemExit(7)")
            for signum in originals:
                self.assertIs(signal.getsignal(signum), previous)
        finally:
            for signum, handler in originals.items():
                signal.signal(signum, handler)

    def test_sigterm_during_spawn_waits_for_owned_handle_before_cleanup(self):
        self.check_deferred_signals("spawn", signal.SIGTERM)

    def test_sigint_during_spawn_waits_for_owned_handle_before_cleanup(self):
        self.check_deferred_signals("spawn", signal.SIGINT)

    def test_sigterm_during_cleanup_preserves_owned_group_stop(self):
        self.check_deferred_signals("cleanup", signal.SIGTERM)

    def test_sigint_during_cleanup_preserves_owned_group_stop(self):
        self.check_deferred_signals("cleanup", signal.SIGINT)

    def test_first_signal_is_preserved_during_cleanup(self):
        self.check_deferred_signals("cleanup", signal.SIGINT, signal.SIGTERM)

    def check_deferred_signals(self, phase, *signals):
        spawned = []
        original_spawn = subprocess.Popen
        original_waitid = os.waitid
        original_killpg = os.killpg
        injected = False
        delivered = []

        def cancel():
            nonlocal injected
            if not injected:
                injected = True
                for signum in signals:
                    os.kill(os.getpid(), signum)

        def spawn(*args, **kwargs):
            process = original_spawn(*args, **kwargs)
            spawned.append(process)
            if phase == "spawn":
                cancel()
            return process

        def cancel_during_cleanup(*args, **kwargs):
            # This child keeps stdout open until the deadline. The first
            # waitid therefore occurs inside cleanup, before the group stop.
            if phase == "cleanup":
                cancel()
            return original_waitid(*args, **kwargs)

        def previous(signum, _frame):
            delivered.append(signum)
            raise SystemExit(70 + signum)

        originals = {signum: signal.signal(signum, previous)
                     for signum in (signal.SIGTERM, signal.SIGINT)}
        stderr = io.StringIO()
        try:
            with patch.object(target.subprocess, "Popen", side_effect=spawn), \
                    patch.object(target.os, "waitid", side_effect=cancel_during_cleanup), \
                    patch.object(target.os, "killpg", side_effect=original_killpg) as stop, \
                    redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as raised:
                    self.run_child("import time; time.sleep(10)", timeout=.05)
            self.assertTrue(injected)
            self.assertEqual(raised.exception.code, 70 + signals[0])
            self.assertEqual(delivered, [signals[0]])
            for signum in originals:
                self.assertIs(signal.getsignal(signum), previous)
            self.assertEqual(len(spawned), 1)
            stop.assert_called_once_with(spawned[0].pid, signal.SIGKILL)
            self.assertEqual(spawned[0].returncode, -signal.SIGKILL)
            self.assertTrue(spawned[0].stdout.closed)
            reason = "SIGTERM" if signals[0] == signal.SIGTERM else "KeyboardInterrupt"
            self.assertIn("cancelled by " + reason, stderr.getvalue())
            if phase == "cleanup":
                self.assertIn("exceeded 0.05 seconds", stderr.getvalue())
            self.assertIn(str(self.saved_log()), stderr.getvalue())
        finally:
            for signum, handler in originals.items():
                signal.signal(signum, handler)
            for process in spawned:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                process.stdout.close()

    def test_lost_child_ownership_fails_without_signaling_a_group(self):
        original_waitid = os.waitid
        reaped = []

        def competing_reaper(idtype, pid, options):
            status = original_waitid(idtype, pid, options)
            if status is not None:
                reaped.append(os.waitpid(pid, os.WNOHANG)[0])
                raise ChildProcessError("Fixture already reaped this child")
            return None

        with patch.object(target.os, "waitid", side_effect=competing_reaper), \
                patch.object(target.os, "killpg") as stop:
            with self.assertRaisesRegex(AssertionError, "ChildProcessError"):
                self.run_child("raise SystemExit(7)", timeout=2)
        self.assertEqual(len(reaped), 1)
        stop.assert_not_called()
        self.assertEqual(self.saved_log().stat().st_size, 0)

    def test_cleanup_failure_reaps_leader_and_keeps_original_exit(self):
        with patch.object(target.os, "killpg", side_effect=PermissionError("Fixture signal denial")):
            with self.assertRaisesRegex(AssertionError, "exited with code 7") as raised:
                self.run_child("import os; print(os.getpid(), flush=True); os._exit(7)", timeout=2)
        self.assertIn("cleanup failed (PermissionError)", str(raised.exception))
        with self.assertRaises(ProcessLookupError):
            os.kill(int(self.saved_log().read_text()), 0)

    def test_missing_process_controls_fail_before_creating_a_log_or_process(self):
        with patch.object(target, "os", SimpleNamespace()), \
                patch.object(target.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError, "require POSIX waitid/WNOWAIT"):
                self.run_child("raise RuntimeError('must not run')")
        spawn.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def assert_owned_processes_stopped(self, parent, child):
        with self.assertRaises(ProcessLookupError):
            os.kill(parent, 0)  # Direct child must have been reaped.
        # An orphan may briefly remain a zombie until the OS reaps it. It must
        # no longer be running or holding the inherited output pipe open.
        deadline = time.monotonic() + 2
        while True:
            state = subprocess.run(["ps", "-o", "stat=", "-p", str(child)],
                                   capture_output=True, text=True, timeout=1).stdout.strip()
            if not state or state.startswith("Z"):
                break
            if time.monotonic() >= deadline:
                self.fail(f"Owned child remains active: {state}")
            time.sleep(0.02)

    def test_spawn_failure_has_a_retained_log_and_diagnostic(self):
        with self.assertRaisesRegex(AssertionError, "FileNotFoundError") as raised:
            target.run_headless_checks([str(self.root / "missing")], log_parent=self.root)
        self.assertIn(str(self.saved_log()), str(raised.exception))

    def test_invalid_limits_fail_before_creating_a_log_or_process(self):
        for options in ({"timeout": 0}, {"timeout": float("nan")}, {"timeout": 121},
                        {"max_output_bytes": -1}, {"max_output_bytes": True},
                        {"max_output_bytes": target.OUTPUT_LOG_BYTES + 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.run_child("raise RuntimeError('must not run')", **options)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrapper_keeps_the_same_suites_and_120_second_bound(self):
        with patch.object(target, "run_headless_checks") as run:
            target.HeadlessAdapterTests().test_adapter_scope_and_optional_live_fixture()
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout"], 120)
        self.assertEqual([Path(item).name for item in run.call_args.args[0][2:]],
                         ["test_headless.mjs", "test_fixture_lifecycle.mjs"])


if __name__ == "__main__":
    unittest.main()
