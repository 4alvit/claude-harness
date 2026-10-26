"""Offline scope checks plus opt-in real Chromium fixture acceptance."""
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_TAIL_BYTES = 16 * 1024
OUTPUT_LOG_BYTES = 8 * 1024 * 1024


class _HeadlessTermination(KeyboardInterrupt):
    """Unwind through owned-process cleanup before restoring a stop signal."""

    def __init__(self, signum):
        super().__init__()
        self.signum = signum


def output_tail(output):
    """Render only a bounded suffix, including for malformed UTF-8."""
    if not output:
        return "(no child output captured)"
    if isinstance(output, str):
        output = output.encode("utf-8", errors="replace")
    decoded = output[-OUTPUT_TAIL_BYTES:].decode("utf-8", errors="replace")
    # Replacement characters can expand malformed bytes. Bound the rendered tail
    # too, discarding only a partial UTF-8 code point at its leading boundary.
    return decoded.encode("utf-8")[-OUTPUT_TAIL_BYTES:].decode("utf-8", errors="ignore")


def run_headless_checks(command, *, timeout=120, max_output_bytes=OUTPUT_LOG_BYTES,
                        log_parent=None):
    """Stream a bounded raw log; retain failures and remove successful logs."""
    if type(timeout) not in (int, float) or not 0 < timeout <= 120:
        raise ValueError("The headless timeout must be positive and at most 120 seconds")
    if type(max_output_bytes) is not int or not 0 < max_output_bytes <= OUTPUT_LOG_BYTES:
        raise ValueError("The headless log limit must be positive and at most 8 MiB")
    if not all(hasattr(os, name) for name in
               ("waitid", "WNOWAIT", "P_PID", "WEXITED", "WNOHANG", "CLD_EXITED", "killpg")):
        raise RuntimeError("Headless checks require POSIX waitid/WNOWAIT and process-group controls")
    directory = Path(tempfile.mkdtemp(prefix="harness-headless-", dir=log_parent))
    log_path = directory / "output.log"
    process = None
    failure = None
    cause = None
    cancelled = None
    spawning = False
    cleaning = False

    def terminate(signum, _frame):
        nonlocal cancelled
        if cancelled is None:
            cancelled = _HeadlessTermination(signum)
            # Popen must return its owned handle, and cleanup must finish using
            # that handle, before cancellation can unwind either operation.
            if not spawning and not cleaning:
                raise cancelled

    previous_handlers = {signum: signal.signal(signum, terminate)
                         for signum in (signal.SIGTERM, signal.SIGINT)}
    try:
        with log_path.open("xb", buffering=0) as log:
            os.chmod(log_path, 0o600)
            deadline = time.monotonic() + timeout
            try:
                spawning = True
                try:
                    process = subprocess.Popen(command, cwd=ROOT, env=os.environ.copy(),
                                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                               stderr=subprocess.STDOUT, start_new_session=True)
                finally:
                    spawning = False
                if cancelled is not None:
                    raise cancelled
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    retained = 0
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            failure = f"Headless test process exceeded {timeout:g} seconds."
                            break
                        chunk = os.read(process.stdout.fileno(), OUTPUT_TAIL_BYTES)
                        if not chunk:
                            while True:
                                # Observe exit without reaping: an abnormal
                                # leader must still pin its group during cleanup.
                                exited = os.waitid(os.P_PID, process.pid,
                                                   os.WEXITED | os.WNOHANG | os.WNOWAIT)
                                if exited is not None:
                                    if exited.si_code == os.CLD_EXITED and exited.si_status == 0:
                                        process.wait(timeout=max(0, deadline - time.monotonic()))
                                    else:
                                        code = (exited.si_status if exited.si_code == os.CLD_EXITED
                                                else -exited.si_status)
                                        failure = f"Headless test process exited with code {code}."
                                    break
                                remaining = deadline - time.monotonic()
                                if remaining <= 0:
                                    failure = f"Headless test process exceeded {timeout:g} seconds."
                                    break
                                time.sleep(min(0.01, remaining))
                            break
                        available = max_output_bytes - retained
                        part = chunk[:available]
                        if log.write(part) != len(part):
                            raise OSError("Incomplete raw log write")
                        retained += min(len(chunk), available)
                        if len(chunk) > available:
                            failure = (f"Headless test output exceeded {max_output_bytes} bytes; "
                                       "the retained raw log is a bounded prefix.")
                            break
            except KeyboardInterrupt as error:
                # Remember cancellation before cleanup, so a cleanup error
                # cannot turn it into an ordinary failed test.
                if cancelled is None:
                    cancelled = error
                raise
            finally:
                cleaning = True
                try:
                    if process is not None and process.returncode is None:
                        # Do not poll/reap before killing an abnormal run: the
                        # unreaped leader pins the identity of this owned group.
                        # If another reaper took it, fail without signaling a
                        # numeric group ID whose ownership is now uncertain.
                        try:
                            os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        finally:
                            process.wait(timeout=5)
                finally:
                    if process is not None:
                        process.stdout.close()
        if failure is None and process.returncode != 0:
            failure = f"Headless test process exited with code {process.returncode}."
    except KeyboardInterrupt as error:
        if cancelled is None:
            cancelled = error
    except Exception as error:
        failure = ((failure + " ") if failure else "") + (
            f"Headless test execution or cleanup failed ({type(error).__name__}).")
        cause = error
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
    if cancelled is not None:
        reason = ("SIGTERM" if isinstance(cancelled, _HeadlessTermination)
                  and cancelled.signum == signal.SIGTERM else "KeyboardInterrupt")
        failure = f"Headless test process cancelled by {reason}." + (" " + failure if failure else "")
    if failure is not None:
        try:
            with log_path.open("rb") as log:
                log.seek(max(0, log.seek(0, os.SEEK_END) - OUTPUT_TAIL_BYTES))
                tail = output_tail(log.read(OUTPUT_TAIL_BYTES))
        except OSError:
            tail = "(child log unavailable)"
        diagnostic = f"{failure}\nRaw log: {log_path}\nChild output tail:\n{tail}"
        if cancelled is not None:
            print(diagnostic, file=sys.stderr, flush=True)
            if isinstance(cancelled, _HeadlessTermination):
                # Preserve the caller's original signal behavior, including
                # the default signal exit status, after cleanup and evidence.
                signal.raise_signal(cancelled.signum)
                raise SystemExit(128 + cancelled.signum)
            raise cancelled
        raise AssertionError(diagnostic) from cause
    shutil.rmtree(directory)


@unittest.skipUnless(shutil.which("node"), "Node.js is required for headless adapter checks")
class HeadlessAdapterTests(unittest.TestCase):
    def test_adapter_scope_and_optional_live_fixture(self):
        run_headless_checks(
            [shutil.which("node"), "--test",
             str(ROOT / "headless/test_headless.mjs"),
             str(ROOT / "headless/test_fixture_lifecycle.mjs")],
            timeout=120,
        )


if __name__ == "__main__":
    unittest.main()
