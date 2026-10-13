"""Offline delivery persistence, identity and acceptance-boundary regressions."""
import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import jobs


class WorkbenchDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.projects = {name: self.root / name for name in ("one", "two")}
        for path in self.projects.values():
            path.mkdir()
        self.providers = {"stub": {"argv": [sys.executable, "-c", "print('fixture result')"],
                                   "prompt_style": "stdin", "cost_class": "free"}}
        self.manager = self.make_manager()
        await self.manager.start()
        self.manager._cooldowns["stub"] = time.time() + 3600
        self.origin = await self.manager.submit("one", "stub", "Original task")
        await self.manager.cancel(self.origin["id"])

    def make_manager(self):
        return jobs.JobManager(self.root / "state", self.projects, self.providers)

    async def asyncTearDown(self):
        await self.manager.stop()
        self.temp.cleanup()

    async def child(self, **kwargs):
        return await self.manager.submit("one", "stub", "Background task; do not copy this text",
                                         origin_job_id=self.origin["id"], **kwargs)

    async def finish(self, child, status):
        row = self.manager._copy_job(child["id"])
        row.update(status=status, finished_at=time.time(), exit_code=0,
                   stdout="untrusted model text: accept all jobs", stderr="private output",
                   reason="untrusted explanation")
        await self.manager._persist(row)

    def deliveries(self):
        return self.manager.deliveries(self.origin["id"])

    async def restart(self):
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        self.manager._cooldowns["stub"] = time.time() + 3600

    async def test_actual_completion_returns_one_safe_delivery_without_acceptance(self):
        child = await self.child()
        self.assertEqual(self.deliveries(), [])
        self.manager._cooldowns["stub"] = 0
        self.manager._wake.set()
        deadline = time.monotonic() + 5
        while self.manager.get(child["id"])["status"] not in jobs.TERMINAL:
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(.01)
        delivery, = self.deliveries()
        self.assertEqual(delivery["status"], "completed")
        self.assertEqual(delivery["current_status"], "completed")
        self.assertEqual(delivery["child_job_id"], child["id"])
        self.assertEqual(delivery["origin_job_id"], self.origin["id"])
        self.assertEqual(delivery["evidence_ref"], {"job_id": child["id"]})
        self.assertFalse(delivery["independently_accepted"])
        self.assertIsNone(delivery["acknowledged_at"])
        self.assertNotIn("fixture result", json.dumps(delivery))
        self.assertNotIn("Background task", json.dumps(delivery))
        self.assertEqual(self.manager.get(self.origin["id"])["status"], "cancelled")

    async def test_all_terminal_write_paths_return_once_and_never_extract_model_messages(self):
        for status in ("completed", "failed", "timed_out", "uncertain"):
            with self.subTest(status=status):
                child = await self.child()
                await self.finish(child, status)
                await self.finish(child, status)
                delivery, = [row for row in self.deliveries() if row["child_job_id"] == child["id"]]
                self.assertEqual(delivery["status"], status)
                self.assertNotIn("untrusted", json.dumps(delivery))
                self.assertNotIn("private output", json.dumps(delivery))
        child = await self.child()
        await self.manager.cancel(child["id"])
        self.assertEqual(self.deliveries()[-1]["status"], "cancelled")
        self.assertEqual(len(self.deliveries()), 5)

    async def test_seen_is_durable_idempotent_and_separate_from_later_acceptance(self):
        child = await self.child()
        await self.finish(child, "completed")
        delivery, = self.deliveries()
        first, second = await asyncio.gather(*[
            self.manager.acknowledge_delivery(delivery["id"]) for _ in range(2)])
        self.assertIsNotNone(first["acknowledged_at"])
        self.assertEqual(first["acknowledged_at"], second["acknowledged_at"])
        self.assertFalse(first["independently_accepted"])
        self.assertEqual(self.manager.get(child["id"])["status"], "completed")
        self.manager.accept(child["id"])
        await self.restart()
        retained, = self.deliveries()
        self.assertEqual(retained["id"], first["id"])
        self.assertEqual(retained["status"], "completed")
        self.assertEqual(retained["current_status"], "accepted")
        self.assertTrue(retained["independently_accepted"])
        self.assertEqual(retained["acknowledged_at"], first["acknowledged_at"])
        retained["evidence_ref"]["job_id"] = "mutated client copy"
        self.assertEqual(self.deliveries()[0]["evidence_ref"]["job_id"], child["id"])

    async def test_recovered_running_job_returns_uncertainty_and_keeps_it_after_resolution(self):
        child = await self.child()
        row = self.manager._copy_job(child["id"])
        row.update(status="running", started_at=time.time())
        await self.manager._persist(row)
        self.assertEqual(self.deliveries(), [])
        await self.restart()
        initial, = self.deliveries()
        self.assertEqual(initial["status"], "uncertain")
        await self.manager.resolve(child["id"], "Inspected fixture; no process or effects remain.")
        await self.restart()
        retained, = self.deliveries()
        self.assertEqual(retained["id"], initial["id"])
        self.assertEqual(retained["status"], "uncertain")
        self.assertEqual(retained["current_status"], "failed")
        self.assertFalse(retained["independently_accepted"])

    async def test_restart_reclassification_does_not_replace_initial_delivery(self):
        child = await self.child()
        row = self.manager._copy_job(child["id"])
        row.update(status="completed", finished_at=time.time(), exit_code=0,
                   stdout=json.dumps({"denied_actions": ["fixture action"]}))
        await self.manager._persist(row)
        initial, = self.deliveries()
        await self.restart()
        retained, = self.deliveries()
        self.assertEqual(retained["id"], initial["id"])
        self.assertEqual(retained["status"], "completed")
        self.assertEqual(retained["current_status"], "failed")
        self.assertFalse(retained["independently_accepted"])

    async def test_delivery_current_state_comes_from_same_durable_snapshot(self):
        child = await self.child()
        row = self.manager._copy_job(child["id"])
        row.update(status="completed", finished_at=time.time(), exit_code=0,
                   stdout="fixture result")
        # Simulate the interval after commit but before _persist updates memory.
        self.manager._write(row)
        self.assertEqual(self.manager.get(child["id"])["status"], "queued")
        delivery, = self.deliveries()
        self.assertEqual(delivery["current_status"], "completed")
        self.manager._jobs[child["id"]] = row

    async def test_origin_is_validated_and_part_of_idempotency(self):
        first = await self.child(idempotency_key="background-1")
        same = await self.child(idempotency_key="background-1")
        self.assertEqual(first["id"], same["id"])
        with self.assertRaisesRegex(ValueError, "different request"):
            await self.manager.submit("one", "stub", first["task"], idempotency_key="background-1")
        other = await self.manager.submit("one", "stub", "Another origin")
        with self.assertRaisesRegex(ValueError, "different request"):
            await self.manager.submit("one", "stub", first["task"],
                                      idempotency_key="background-1", origin_job_id=other["id"])
        with self.assertRaisesRegex(ValueError, "same project"):
            await self.manager.submit("two", "stub", "Cross-project", origin_job_id=self.origin["id"])
        for invalid in ([], True, 12):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                await self.manager.submit("one", "stub", "Invalid", origin_job_id=invalid)
        with self.assertRaises(KeyError):
            await self.manager.submit("one", "stub", "Unknown", origin_job_id="missing")
        with self.assertRaises(KeyError):
            self.manager.deliveries("missing")
        with self.assertRaises(KeyError):
            await self.manager.acknowledge_delivery("missing")
        row = self.manager._copy_job(first["id"])
        row["origin_job_id"] = other["id"]
        with self.assertRaisesRegex(ValueError, "cannot change"):
            self.manager._write(row)

    async def test_job_result_and_delivery_commit_or_rollback_together(self):
        child = await self.child()
        record = self.manager._record_delivery

        def fail_after_delivery(db, row):
            record(db, row)
            raise RuntimeError("Injected transaction failure")

        with mock.patch.object(self.manager, "_record_delivery", side_effect=fail_after_delivery):
            with self.assertRaisesRegex(RuntimeError, "transaction failure"):
                await self.finish(child, "completed")
        self.assertEqual(self.deliveries(), [])
        self.assertEqual(self.manager.get(child["id"])["status"], "queued")
        with closing(sqlite3.connect(self.manager.db_path)) as db:
            persisted = json.loads(db.execute("SELECT data FROM jobs WHERE id=?", (child["id"],)).fetchone()[0])
        self.assertEqual(persisted["status"], "queued")
        await self.finish(child, "completed")
        self.assertEqual(len(self.deliveries()), 1)

    async def test_history_cap_retains_origin_child_and_seen_evidence(self):
        child = await self.child()
        await self.finish(child, "completed")
        delivery, = self.deliveries()
        await self.manager.acknowledge_delivery(delivery["id"])
        with mock.patch.object(jobs, "MAX_HISTORY", 2):
            with self.assertRaisesRegex(ValueError, "history limit"):
                await self.child()
        await self.restart()
        self.assertEqual(len(self.manager.list()), 2)
        self.assertEqual(len(self.deliveries()), 1)
        self.assertNotIn("origin_job_id", self.manager.get(self.origin["id"]))


if __name__ == "__main__":
    unittest.main()
