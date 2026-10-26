"""Offline loaded-code identity and shared-pool fencing without model calls."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import coordinator_jobs as jobs
import runtime_identity as runtime


class RuntimeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.source = self.root / "source"
        (self.source / "lib").mkdir(parents=True)
        (self.source / "bin").mkdir()
        self.code = self.source / "lib/example.py"
        self.code.write_text("VALUE = 1\n")
        for name in ("harness", "harness-mcp"):
            (self.source / "bin" / name).write_text("# fixture\n")
        self.harness = self.root / "harness"
        self.harness.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.state = self.root / "state"

    def identity(self, version=1):
        return runtime.RuntimeIdentity(self.source, compatibility_version=version)

    def store(self, identity=None):
        with mock.patch.object(jobs, "_RUNTIME", identity or self.identity()):
            return jobs.Store(self.state, harness_root=self.harness, allowed_roots=[self.workspace],
                              runner_command=[sys.executable, str(self.harness / "unused.py")])

    def dump(self):
        with closing(sqlite3.connect((self.state / "jobs.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            return list(db.iterdump())

    def submit_without_launch(self, store):
        with mock.patch.object(store, "_launch"):
            return store.submit(task="Read the fixture", workdir=self.workspace, idempotency_key="one")

    def test_source_identity_is_frozen_latched_and_content_based(self):
        identity = self.identity()
        initial = identity.status()
        stat = self.code.stat()
        self.code.write_text("VALUE = 2\n")
        os.utime(self.code, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        changed = identity.status()
        self.assertFalse(changed["source_matches_loaded"])
        self.assertEqual(changed["loaded_source_sha256"], initial["loaded_source_sha256"])
        self.assertNotEqual(changed["current_source_sha256"], initial["current_source_sha256"])
        self.code.write_text("VALUE = 1\n")
        with self.assertRaises(runtime.RuntimeMismatchError):
            identity.assert_current()
        fresh = self.identity().status()
        self.assertTrue(fresh["mutation_allowed"])
        self.assertNotEqual(fresh["instance_id"], initial["instance_id"])
        self.assertIsNone(fresh["source_revision"])

    def test_unchanged_diagnostics_do_not_read_source_but_mutations_do(self):
        identity = self.identity()
        with mock.patch.object(runtime, "_read_source", wraps=runtime._read_source) as read:
            for _ in range(8):
                state = identity.status()
                self.assertTrue(state["mutation_allowed"])
                self.assertEqual(state["source_check"], "metadata-cached")
            read.assert_not_called()
            identity.assert_current()
            self.assertEqual(read.call_count, 3)
            state = identity.status(strict=True)
            self.assertEqual(state["source_check"], "content")
            self.assertEqual(read.call_count, 6)

    def test_unchanged_bytes_after_touch_are_still_current(self):
        identity = self.identity()
        before = identity.status()["current_source_sha256"]
        info = self.code.stat()
        os.utime(self.code, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
        with mock.patch.object(runtime, "_read_source", wraps=runtime._read_source) as read:
            state = identity.status()
            self.assertTrue(state["mutation_allowed"])
            self.assertEqual(state["current_source_sha256"], before)
            self.assertEqual([call.args[0] for call in read.call_args_list], [self.code])
        identity.assert_current()

    def test_strict_mutation_check_never_trusts_diagnostic_metadata_cache(self):
        # Model indistinguishable filesystem metadata. Even if diagnostics are
        # fooled, bytes are independently checked before permission to mutate.
        with mock.patch.object(runtime, "_file_signature", return_value=("same metadata",)):
            identity = self.identity()
            self.code.write_text("VALUE = 2\n")
            self.assertTrue(identity.status()["mutation_allowed"])
            with self.assertRaises(runtime.RuntimeMismatchError):
                identity.assert_current()
            self.assertFalse(identity.status()["mutation_allowed"])

    def test_new_and_deleted_sources_invalidate_the_manifest(self):
        identity = self.identity()
        added = self.source / "lib/added.py"
        added.write_text("VALUE = 2\n")
        self.assertFalse(identity.status()["mutation_allowed"])
        fresh = self.identity()
        added.unlink()
        self.assertFalse(fresh.status()["mutation_allowed"])
        added.write_text("VALUE = 2\n")
        with self.assertRaises(runtime.RuntimeMismatchError):
            fresh.assert_current()

    def test_replaced_source_symlink_and_missing_launcher_are_rejected(self):
        identity = self.identity()
        target = self.root / "external.py"
        target.write_bytes(self.code.read_bytes())
        self.code.unlink()
        self.code.symlink_to(target)
        self.assertFalse(identity.status()["mutation_allowed"])
        self.code.unlink()
        self.code.write_bytes(target.read_bytes())
        fresh = self.identity()
        (self.source / "bin/harness").unlink()
        with self.assertRaises(runtime.RuntimeMismatchError):
            fresh.assert_current()

    def test_linked_source_directory_is_rejected(self):
        identity = self.identity()
        library = self.source / "lib"
        target = self.root / "external-library"
        library.rename(target)
        library.symlink_to(target, target_is_directory=True)
        self.assertFalse(identity.status()["mutation_allowed"])
        with self.assertRaises(runtime.RuntimeMismatchError):
            self.identity()

    def test_change_during_content_scan_fails_closed(self):
        identity = self.identity()
        original_read = runtime._read_source
        changed = False

        def concurrent_change(path, signature):
            nonlocal changed
            result = original_read(path, signature)
            if not changed:
                changed = True
                self.code.write_text("VALUE = 2\n")
            return result

        with mock.patch.object(runtime, "_read_source", side_effect=concurrent_change):
            with self.assertRaises(runtime.RuntimeMismatchError):
                identity.assert_current()
        self.code.write_text("VALUE = 1\n")
        self.assertFalse(identity.status()["mutation_allowed"])

    def test_concurrent_diagnostics_do_not_clear_stale_latch(self):
        identity = self.identity()
        self.code.write_text("VALUE = 2\n")
        entered, release = threading.Event(), threading.Event()
        original_read = runtime._read_source

        def delayed_read(path, signature):
            raw = original_read(path, signature)
            if path == self.code and not entered.is_set():
                # Capture the changed bytes before restoring the source, even
                # when successive writes share filesystem timestamps.
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Test did not release source reader")
            return raw

        with mock.patch.object(runtime, "_read_source", side_effect=delayed_read):
            with ThreadPoolExecutor(max_workers=2) as executor:
                first = executor.submit(identity.status, strict=True)
                try:
                    self.assertTrue(entered.wait(5))
                    self.code.write_text("VALUE = 1\n")
                    second = executor.submit(identity.status)
                finally:
                    release.set()
                self.assertFalse(first.result(5)["mutation_allowed"])
                self.assertFalse(second.result(5)["mutation_allowed"])
        with mock.patch.object(runtime, "_read_source") as read:
            with self.assertRaises(runtime.RuntimeMismatchError):
                identity.assert_current()
            read.assert_not_called()

    def test_cached_executed_code_cannot_claim_current_disk_source(self):
        old_code = compile(self.code.read_bytes(), str(self.code), "exec")
        self.code.write_text("VALUE = 2\n")
        identity = runtime.RuntimeIdentity(self.source, {"lib/example.py": old_code})
        self.assertIsNotNone(identity.status()["loaded_code_sha256"])
        self.assertFalse(identity.status()["source_matches_loaded"])
        with self.assertRaises(runtime.RuntimeMismatchError):
            self.store(identity)
        self.assertFalse(self.state.exists())

    def test_two_participants_preserve_idempotency_and_original_policy(self):
        first, second = self.store(), self.store()
        self.assertNotEqual(first.runtime_status()["instance_id"], second.runtime_status()["instance_id"])
        job = self.submit_without_launch(first)
        before = self.dump()
        duplicate = second.submit(task="Read the fixture", workdir=self.workspace, idempotency_key="one")
        self.assertEqual(duplicate["job_id"], job["job_id"])
        self.assertTrue(duplicate["deduplicated"])
        self.assertEqual(before, self.dump())
        with closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db:
            original = json.loads(db.execute("SELECT value FROM configuration").fetchone()[0])
        self.assertEqual(original, first.config)
        self.assertEqual(set(original), {"version", "harness_root", "allowed_roots", "max_running", "runner_command"})

    def test_changed_source_cannot_reconcile_cancel_submit_or_relabel(self):
        identity = self.identity()
        first = self.store(identity)
        job = self.submit_without_launch(first)
        before = self.dump()
        self.code.write_text("VALUE = 3\n")
        row = first._job(job["job_id"])
        with mock.patch.object(first, "_run_evidence") as evidence, mock.patch.object(first, "_launch") as launch:
            for action in (first.tick, lambda: first._reconcile(row),
                           lambda: first.cancel(job["job_id"]),
                           lambda: self.submit_without_launch(first)):
                with self.assertRaises(runtime.RuntimeMismatchError):
                    action()
            evidence.assert_not_called()
            launch.assert_not_called()
        # A new Store around the same cached runtime is also refused.
        with self.assertRaises(runtime.RuntimeMismatchError):
            self.store(identity)
        self.assertFalse(first.runtime_status()["mutation_allowed"])
        self.assertEqual(first.list()[0]["job_id"], job["job_id"])
        self.assertEqual(first.result(job["job_id"])["state"], "dispatching")
        self.assertTrue(first.wait(job["job_id"], timeout=0)["events"])
        self.assertEqual(before, self.dump())
        # A genuinely fresh compatible runtime may inspect/reuse existing jobs.
        fresh = self.store()
        self.assertTrue(fresh.runtime_status()["mutation_allowed"])
        duplicate = fresh.submit(task="Read the fixture", workdir=self.workspace, idempotency_key="one")
        self.assertEqual(duplicate["job_id"], job["job_id"])
        self.assertEqual(before, self.dump())

    def test_incompatible_enrollment_and_existing_participant_are_fenced(self):
        store = self.store()
        job = self.submit_without_launch(store)
        before = self.dump()
        with self.assertRaises(runtime.RuntimeMismatchError):
            self.store(self.identity(version=2))
        self.assertEqual(before, self.dump())
        with closing(sqlite3.connect(self.state / "jobs.sqlite3", isolation_level=None)) as db:
            db.execute("UPDATE runtime_compatibility SET compatibility_version=2")
        before = self.dump()
        self.assertFalse(store.runtime_status()["pool_compatible"])
        with self.assertRaises(runtime.RuntimeMismatchError):
            store.cancel(job["job_id"])
        self.assertEqual(before, self.dump())

    def test_stale_source_during_transaction_rolls_back(self):
        store = self.store()
        before = self.dump()
        with self.assertRaises(runtime.RuntimeMismatchError):
            with store._db() as db:
                store._begin_write(db)
                db.execute("UPDATE configuration SET value='would corrupt policy'")
                self.code.write_text("VALUE = 4\n")
                store._commit_write(db)
        self.assertEqual(before, self.dump())

    def test_legacy_enrollment_preserves_jobs_and_admits_no_legacy_guarantee(self):
        first = self.store()
        job = self.submit_without_launch(first)
        with closing(sqlite3.connect(self.state / "jobs.sqlite3", isolation_level=None)) as db:
            db.execute("DROP TABLE runtime_compatibility")
            before = list(db.execute("SELECT * FROM jobs"))
            config = db.execute("SELECT value FROM configuration").fetchone()[0]
        second = self.store()
        self.assertFalse(second.runtime_status()["legacy_participants_fenced"])
        with closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db:
            self.assertEqual(before, list(db.execute("SELECT * FROM jobs")))
            self.assertEqual(config, db.execute("SELECT value FROM configuration").fetchone()[0])
        self.assertEqual(second.result(job["job_id"])["state"], "dispatching")

    def test_standalone_diagnostics_do_not_enroll_missing_or_legacy_pools(self):
        with mock.patch.object(jobs, "_RUNTIME", self.identity()):
            absent = jobs.Store.inspect_runtime(self.state)
        self.assertFalse(absent["pool_compatible"])
        self.assertFalse(self.state.exists())
        self.store()
        with closing(sqlite3.connect(self.state / "jobs.sqlite3", isolation_level=None)) as db:
            db.execute("DROP TABLE runtime_compatibility")
        before = self.dump()
        with mock.patch.object(jobs, "_RUNTIME", self.identity()):
            legacy = jobs.Store.inspect_runtime(self.state)
        self.assertIsNone(legacy["pool_compatibility_version"])
        self.assertFalse(legacy["mutation_allowed"])
        self.assertEqual(before, self.dump())

    def test_readonly_absent_pool_diagnostic_creates_nothing(self):
        missing = self.root / "absent" / "jobs.sqlite3"
        self.assertIsNone(runtime.pool_version(missing))
        self.assertFalse(missing.parent.exists())

    def test_pool_diagnostic_rejects_nonregular_files_before_sqlite(self):
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        directory = self.root / "directory"
        directory.mkdir()
        link = self.root / "link"
        link.symlink_to(self.code)
        dangling = self.root / "dangling"
        dangling.symlink_to(self.root / "missing")
        for path in (fifo, directory, link, dangling):
            with self.subTest(path=path.name), mock.patch.object(runtime.sqlite3, "connect") as connect:
                with self.assertRaises(runtime.RuntimeMismatchError):
                    runtime.pool_version(path)
                connect.assert_not_called()

    def test_fifo_pool_diagnostic_returns_without_waiting_for_a_writer(self):
        fifo = self.root / "jobs.sqlite3"
        os.mkfifo(fifo)
        # A subprocess bounds the regression: SQLite's timeout only covers
        # database contention, not a blocking open of a special file.
        script = """
import sys
sys.path.insert(0, sys.argv[1])
import runtime_identity
try:
    runtime_identity.pool_version(sys.argv[2])
except runtime_identity.RuntimeMismatchError:
    pass
else:
    raise AssertionError('FIFO accepted')
"""
        result = subprocess.run([sys.executable, "-B", "-c", script, str(Path(runtime.__file__).parent), str(fifo)],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
