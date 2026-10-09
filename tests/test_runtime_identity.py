"""Offline loaded-code identity and shared-pool fencing without model calls."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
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


if __name__ == "__main__":
    unittest.main()
