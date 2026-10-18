"""Offline idle-load, election and late-evidence regression tests."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_jobs as jobs
from coordinator_maintenance import MaintenanceLease


class IdleStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = jobs.Store(self.root / "state", harness_root=self.root,
                                allowed_roots=[self.root], max_running=1,
                                runner_command=[sys.executable, str(self.root / "unused.py")])

    def tearDown(self):
        self.temporary.cleanup()

    def submit(self, key):
        with mock.patch.object(self.store, "_launch"):
            return self.store.submit(task="Inspect a fixture", workdir=self.root, idempotency_key=key)

    def uncertain(self):
        job = self.submit("uncertain")
        self.store._uncertain(job["job_id"], "Synthetic interrupted launch; never replay")
        # Prime the first required audit; it must not dispatch or resolve this job.
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")
        return job

    @contextmanager
    def forbid_writes_and_hashes(self):
        original = self.store._db
        statements = []
        @contextmanager
        def readonly(*args, **kwargs):
            self.assertTrue(kwargs.get("readonly"), "Idle path requested a writable connection")
            with original(*args, **kwargs) as db:
                db.set_trace_callback(statements.append)
                yield db
        with mock.patch.object(self.store, "_db", readonly), \
             mock.patch.object(self.store.runtime, "assert_current", side_effect=AssertionError("Idle runtime hash")):
            yield
        self.assertFalse(any(statement.startswith(("BEGIN", "COMMIT", "UPDATE", "INSERT", "DELETE"))
                             for statement in statements), statements)

    def test_empty_pool_repeated_ticks_are_readonly_without_runtime_hashes(self):
        with self.forbid_writes_and_hashes():
            for _ in range(20):
                self.assertEqual(self.store.tick(), {"dispatched": []})

    def test_unchanged_uncertainty_and_blocked_queue_remain_readonly_and_reserved(self):
        uncertain = self.uncertain()
        queued = self.submit("queued")
        self.assertEqual(queued["state"], "queued")
        with self.forbid_writes_and_hashes(), mock.patch.object(self.store, "_launch") as launch:
            for _ in range(20):
                self.assertEqual(self.store.tick(), {"dispatched": []})
            launch.assert_not_called()
        self.assertEqual(self.store.result(uncertain["job_id"])["state"], "uncertain")
        self.assertEqual(self.store.result(queued["job_id"])["state"], "queued")

    def test_late_evidence_and_owner_release_trigger_new_audits(self):
        job = self.uncertain()
        directory = self.store.state_dir / "jobs" / job["job_id"]
        with mock.patch.object(self.store, "_reconcile") as reconcile:
            self.store.tick()
            reconcile.assert_not_called()
            (directory / "runner-exit.json").write_text('{"invalid":"wake-only"}')
            self.store.tick()
            self.assertEqual(reconcile.call_count, 1)
            self.store.tick()
            self.assertEqual(reconcile.call_count, 1)
            owner = jobs._lease(directory / "execution.lock")
            self.assertIsNotNone(owner)
            try:
                self.store.tick()
                self.assertEqual(reconcile.call_count, 2)
                self.store.tick()
                self.assertEqual(reconcile.call_count, 2)
            finally:
                owner.close()
            self.store.tick()
            self.assertEqual(reconcile.call_count, 3)
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")

    def test_periodic_audit_covers_unchanged_external_provenance(self):
        job = self.uncertain()
        _, due = self.store._uncertain_observations[job["job_id"]]
        with mock.patch.object(self.store, "_reconcile") as reconcile, \
             mock.patch.object(jobs.time, "monotonic", return_value=due + .1):
            self.store.tick()
            reconcile.assert_called_once()

    def test_nonregular_uncertain_ownership_hint_is_deferred_without_blocking(self):
        job = self.uncertain()
        path = self.store.state_dir / "jobs" / job["job_id"] / "execution.lock"
        path.unlink()
        os.mkfifo(path)
        # A separate process bounds this regression: O_RDONLY on a FIFO would
        # otherwise hang the whole suite while waiting for an absent writer.
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from coordinator_jobs import Store
store = Store.reopen(Path(sys.argv[2]))
assert store.tick() == {'dispatched': [], 'deferred_jobs': [sys.argv[3]]}
assert store.result(sys.argv[3])['state'] == 'uncertain'
"""
        result = subprocess.run([sys.executable, "-c", script, str(ROOT / "lib"), str(self.store.state_dir), job["job_id"]],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_blocked_queue_deadline_expires_without_replaying_uncertainty(self):
        uncertain = self.uncertain()
        queued = self.submit("queued")
        row = self.store._job(queued["job_id"])
        request = json.loads(row["request"])
        request["dispatch_deadline"] = time.time() - 1
        with self.store._db() as db:
            db.execute("UPDATE jobs SET request=? WHERE job_id=?", (json.dumps(request), queued["job_id"]))
        with mock.patch.object(self.store, "_launch") as launch:
            self.store.tick()
            launch.assert_not_called()
        self.assertEqual(self.store.result(uncertain["job_id"])["state"], "uncertain")
        self.assertEqual(self.store.result(queued["job_id"])["state"], "failed")

    def test_newly_queued_work_is_not_hidden_by_idle_observations(self):
        self.store.tick()
        with mock.patch.object(self.store, "_dispatch_queued"):
            job = self.submit("after-idle")
        with mock.patch.object(self.store, "_launch") as launch:
            result = self.store.tick()
            self.assertEqual(result["dispatched"], [job["job_id"]])
            launch.assert_called_once_with(job["job_id"])


class MaintenanceElectionTests(unittest.TestCase):
    def test_single_owner_follows_kernel_lifetime_without_unlinking(self):
        with tempfile.TemporaryDirectory() as temporary:
            with MaintenanceLease(temporary) as first, MaintenanceLease(temporary) as second:
                self.assertTrue(first.acquire())
                self.assertFalse(second.acquire())
                identity = first.path.stat().st_ino
                first.close()
                self.assertTrue(second.acquire())
                self.assertEqual(second.path.stat().st_ino, identity)
            self.assertTrue((Path(temporary) / "maintenance.lock").exists())

    def test_invalid_lock_inodes_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "maintenance.lock"
            target = Path(temporary) / "target"
            target.touch()
            path.symlink_to(target)
            with self.assertRaises(OSError):
                MaintenanceLease(temporary)
            path.unlink()
            os.link(target, path)
            with self.assertRaisesRegex(ValueError, "one link"):
                MaintenanceLease(temporary)
            path.unlink()
            with MaintenanceLease(temporary) as lease:
                path.rename(Path(temporary) / "old-lock")
                path.touch()
                with self.assertRaisesRegex(ValueError, "identity changed"):
                    lease.acquire()

    def test_replacement_during_flock_does_not_admit_two_owners(self):
        with tempfile.TemporaryDirectory() as temporary:
            with MaintenanceLease(temporary) as original:
                flock = fcntl.flock
                replacement = None

                def replace_before_lock(fd, operation):
                    nonlocal replacement
                    if fd == original.fd and replacement is None:
                        original.path.rename(Path(temporary) / "old-lock")
                        replacement = MaintenanceLease(temporary)
                        self.addCleanup(replacement.close)
                        self.assertTrue(replacement.acquire())
                    return flock(fd, operation)

                with mock.patch.object(fcntl, "flock", side_effect=replace_before_lock):
                    with self.assertRaisesRegex(ValueError, "identity changed"):
                        original.acquire()
                self.assertIsNone(original.fd)
                self.assertFalse(original.owned)
                self.assertTrue(replacement.acquire())
                # Rejecting the acquisition also releases the stale inode.
                with (Path(temporary) / "old-lock").open("rb") as old:
                    flock(old.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_existing_owner_rejects_added_hardlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            with MaintenanceLease(temporary) as lease:
                self.assertTrue(lease.acquire())
                os.link(lease.path, Path(temporary) / "alias-lock")
                with self.assertRaisesRegex(ValueError, "identity changed"):
                    lease.acquire()
                self.assertIsNone(lease.fd)
                self.assertFalse(lease.owned)

    def test_real_mcp_clients_share_one_owner_and_fail_over_on_eof_and_signal(self):
        # Real stdio loops/election threads, a synthetic store. Only the elected
        # process may append its PID; no provider, model or live pool is used.
        script = """
import os, sys, types
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
class Store:
    def __init__(self, state_dir, **kwargs):
        self.state_dir = state_dir
        self.state_dir.mkdir(exist_ok=True)
    def tick(self):
        with (self.state_dir / 'ticks').open('a') as stream:
            stream.write(str(os.getpid()) + '\\n')
sys.modules['coordinator_jobs'] = types.SimpleNamespace(Store=Store)
import coordinator_mcp
coordinator_mcp.main()
"""
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary)
            processes = []
            try:
                for _ in range(4):
                    process = subprocess.Popen([sys.executable, "-c", script, str(ROOT / "lib"),
                        "--allow-root", temporary, "--state-dir", temporary],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    processes.append(process)
                    process.stdin.write('{"jsonrpc":"2.0","id":1,"method":"initialize"}\n')
                    process.stdin.flush()
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        self.assertTrue(selector.select(5), "MCP initialization did not respond")
                        self.assertIn('"serverInfo"', process.stdout.readline())
                def wait_for_new_owner(excluded=()):
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline:
                        path = state / "ticks"
                        values = [int(value) for value in path.read_text().splitlines()] if path.exists() else []
                        fresh = [value for value in values if value not in excluded]
                        if fresh:
                            return fresh[0]
                        time.sleep(.05)
                    self.fail("No elected maintenance owner")
                leader = wait_for_new_owner()
                # Two complete polling intervals expose a rotate-per-tick lock
                # implementation that would perform maintenance once per client.
                time.sleep(2.2)
                self.assertEqual(set((state / "ticks").read_text().splitlines()), {str(leader)})
                first = next(process for process in processes if process.pid == leader)
                first.stdin.close()
                self.assertEqual(first.wait(timeout=3), 0)
                successor = wait_for_new_owner((leader,))
                second = next(process for process in processes if process.pid == successor)
                second.send_signal(signal.SIGTERM)
                second.wait(timeout=3)
                third = wait_for_new_owner((leader, successor))
                self.assertNotIn(third, (leader, successor))
                killed = next(process for process in processes if process.pid == third)
                # SIGKILL bypasses every Python finally block. The kernel must
                # still release the same permanent lock inode for a follower.
                killed.kill()
                self.assertEqual(killed.wait(timeout=3), -signal.SIGKILL)
                fourth = wait_for_new_owner((leader, successor, third))
                self.assertNotIn(fourth, (leader, successor, third))
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=5)
                    for stream in (process.stdin, process.stdout, process.stderr):
                        if stream and not stream.closed:
                            stream.close()


if __name__ == "__main__":
    unittest.main()
