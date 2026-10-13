"""Blind result presentation, immutable votes and bounded durable evidence."""
import asyncio
import copy
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import comparisons, jobs


class FakeJobs:
    def __init__(self, root):
        self.projects = {"project": root}
        self.providers = {"provider-one": {"argv": ["one"], "cost_class": "free"},
                          "provider-two": {"argv": ["two"], "cost_class": "subscription"}}
        self.rows = {}
        for number, provider in enumerate(self.providers, 1):
            key = f"job-{number}"
            self.rows[key] = {"id": key, "project_id": "project", "workdir": str(root),
                              "provider_id": provider, "task": "Explain the supplied function.",
                              "timeout_seconds": 60, "status": "completed", "exit_code": 0,
                              "finished_at": time.time(), "stdout": f"Candidate response {number}.",
                              "stderr": "", "provider_policy_sha256": jobs.policy_hash(self.providers[provider]),
                              "independently_accepted": False}

    def get(self, key):
        return copy.deepcopy(self.rows[key])

    async def submit(self, **_request):
        raise AssertionError("Comparisons must never launch jobs")


class ComparisonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.jobs = FakeJobs(self.root)
        self.manager = comparisons.ComparisonManager(self.root / "comparisons", self.jobs)
        await self.manager.start()

    async def asyncTearDown(self):
        await self.manager.stop()
        self.temp.cleanup()

    async def create(self, **kwargs):
        return await self.manager.create(["job-1", "job-2"], criterion="Correctness and useful evidence", **kwargs)

    def assert_blind(self, result):
        serialized = json.dumps(result)
        for private in ("job-1", "job-2", "provider-one", "provider-two", "sha256", "reveal", "idempotency_key"):
            self.assertNotIn(private, serialized)

    async def test_blind_mapping_is_randomized_and_revealed_only_after_vote(self):
        with mock.patch.object(comparisons.secrets, "randbelow", return_value=1):
            row = await self.create()
        self.assert_blind(row)
        self.assert_blind(self.manager.get(row["id"]))
        self.assert_blind(self.manager.list())
        self.assert_blind(self.manager.summaries())
        self.assertEqual([item["label"] for item in row["candidates"]], ["A", "B"])
        self.assertEqual(row["candidates"][0]["text"], "Candidate response 2.")
        self.assertEqual(row["candidates"][0]["checks"][1]["status"], "not_assessed")
        voted = await self.manager.vote(row["id"], "A", "A explains the boundary and cites the input.")
        self.assertEqual(voted["status"], "voted")
        self.assertEqual(voted["reveal"]["A"]["job_id"], "job-2")
        self.assertEqual(voted["reveal"]["B"]["provider_id"], "provider-one")
        self.assertEqual(voted["reveal"]["A"]["result_sha256"], hashlib.sha256(b"Candidate response 2.").hexdigest())
        self.assertFalse(voted["independently_accepted"])
        self.assertTrue(all(not item["independently_accepted"] for item in self.jobs.rows.values()))
        self.assertNotIn("reveal", self.manager.summaries()[0])

    async def test_returned_values_are_detached_from_saved_evidence(self):
        row = await self.create()
        row["candidates"][0]["text"] = "changed"
        row["candidates"][1]["checks"][0]["status"] = "failed"
        saved = self.manager.get(row["id"])
        self.assertNotEqual(saved["candidates"][0]["text"], "changed")
        self.assertEqual(saved["candidates"][1]["checks"][0]["status"], "passed")

    async def test_votes_are_immutable_and_identical_retry_is_idempotent(self):
        row = await self.create()
        voted = await self.manager.vote(row["id"], "tie", "Equivalent evidence and limits.")
        self.assertEqual(await self.manager.vote(row["id"], "tie", "Equivalent evidence and limits."), voted)
        for choice, note in (("A", "Equivalent evidence and limits."), ("tie", "A different rationale.")):
            with self.subTest(choice=choice, note=note), self.assertRaises(ValueError):
                await self.manager.vote(row["id"], choice, note)

    async def test_saved_results_survive_changes_missing_sources_and_reopen(self):
        row = await self.create(idempotency_key="comparison-example")
        self.jobs.rows.clear()
        self.jobs.providers.clear()
        await self.manager.stop()
        self.manager = comparisons.ComparisonManager(self.root / "comparisons", self.jobs,
            result_reader=lambda _job: (_ for _ in ()).throw(AssertionError("Must not reread frozen results")))
        await self.manager.start()
        self.assertEqual(self.manager.get(row["id"]), row)
        duplicate = await self.manager.create(["job-2", "job-1"], criterion="Correctness and useful evidence",
                                               idempotency_key="comparison-example")
        self.assertEqual(duplicate, row)
        voted = await self.manager.vote(row["id"], "B", "Prefer the explicit limitations.")
        await self.manager.stop()
        await self.manager.start()
        self.assertEqual(self.manager.get(row["id"]), voted)

    async def test_create_key_cannot_be_reused_for_another_criterion(self):
        row = await self.create(idempotency_key="same-request")
        with self.assertRaises(ValueError):
            await self.manager.create(["job-1", "job-2"], criterion="Different criterion", idempotency_key="same-request")
        self.assertEqual(len(self.manager.list()), 1)
        self.assertEqual(self.manager.get(row["id"]), row)

    async def test_reader_failure_is_atomic_and_retry_keeps_both_outputs(self):
        def reader(job):
            if job["id"] == "job-2":
                raise OSError("Sensitive path must not appear in public error")
            return job["stdout"]
        with mock.patch.object(self.manager, "result_reader", side_effect=reader):
            with self.assertRaisesRegex(ValueError, "could not be read") as raised:
                await self.create(idempotency_key="retry-after-read")
            self.assertNotIn("Sensitive", str(raised.exception))
        self.assertEqual(self.manager.list(), [])
        row = await self.create(idempotency_key="retry-after-read")
        self.assertEqual(len(row["candidates"]), 2)

    async def test_result_text_is_exact_bounded_and_not_anonymized(self):
        original = "  provider-one says: <script>not executed here</script>\n"
        self.jobs.rows["job-1"]["stdout"] = original
        row = await self.create()
        self.assertIn(original, [item["text"] for item in row["candidates"]])
        self.jobs.rows["job-1"]["stdout"] = "é" * (comparisons.MAX_RESULT_BYTES // 2 + 1)
        with self.assertRaises(ValueError):
            await self.create()
        self.assertEqual(len(self.manager.list()), 1)

    async def test_jobs_must_be_successful_finished_and_match_the_recorded_request(self):
        original = copy.deepcopy(self.jobs.rows["job-2"])
        for changes in ({"status": "running"}, {"status": "failed"}, {"exit_code": 1}, {"exit_code": False},
                        {"finished_at": None}, {"task": "A different task"}, {"project_id": "other"},
                        {"workdir": "/another/workdir"}, {"timeout_seconds": 61}, {"timeout_seconds": True},
                        {"stdout": '{"status":"failed","error":"failure"}'}, {"stdout": ""}):
            self.jobs.rows["job-2"] = dict(original, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                await self.create()
        self.jobs.rows["job-2"] = original
        self.assertEqual(self.manager.list(), [])

    async def test_current_policy_must_match_but_later_changes_do_not_rewrite_a_snapshot(self):
        row = await self.create()
        self.jobs.providers["provider-one"]["argv"] = ["new-executable"]
        self.jobs.rows["job-1"]["stdout"] = "Different output"
        with self.assertRaises(ValueError):
            await self.create()
        self.assertEqual(self.manager.get(row["id"]), row)
        voted = await self.manager.vote(row["id"], "A", "Evidence captured before the configuration changed.")
        self.assertNotIn("Different output", json.dumps(voted))

    async def test_strict_request_and_vote_bounds(self):
        for ids in ([], ["job-1"], ["job-1", "job-1"], ["job-1", "job-2", "job-3"], "job-1,job-2", [True, "job-2"]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                await self.manager.create(ids, criterion="Correctness")
        for kwargs in ({"criterion": ""}, {"criterion": "é" * 257}, {"criterion": "ok", "idempotency_key": "bad key"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                await self.manager.create(["job-1", "job-2"], **kwargs)
        row = await self.create()
        for choice, note in (("C", "reason"), (True, "reason"), ("A", ""), ("A", "x" * 2049)):
            with self.subTest(choice=choice), self.assertRaises(ValueError):
                await self.manager.vote(row["id"], choice, note)

    async def test_history_bound_does_not_break_idempotent_retries(self):
        with mock.patch.object(comparisons, "MAX_COMPARISONS", 1):
            row = await self.create(idempotency_key="one")
            self.assertEqual(await self.create(idempotency_key="one"), row)
            with self.assertRaises(ValueError):
                await self.create(idempotency_key="two")

    async def test_startup_history_limit_failure_keeps_saved_evidence_and_releases_lease(self):
        first = await self.create(idempotency_key="first")
        second = await self.create(idempotency_key="second")
        await self.manager.stop()
        with mock.patch.object(comparisons, "MAX_COMPARISONS", 1):
            with self.assertRaisesRegex(ValueError, "history limit"):
                await self.manager.start()
        await self.manager.start()
        self.assertEqual(self.manager.get(first["id"]), first)
        self.assertEqual(self.manager.get(second["id"]), second)

    async def test_unknown_identifiers_cannot_read_or_vote_on_an_existing_comparison(self):
        original = await self.create()
        with self.assertRaises(KeyError):
            self.manager.get("comparison-unknown")
        with self.assertRaises(KeyError):
            await self.manager.vote("comparison-unknown", "A", "Evidence belongs to a different comparison.")
        self.assertEqual(self.manager.get(original["id"]), original)

    async def test_exclusive_lease_failure_releases_resources_and_allows_later_start(self):
        other = comparisons.ComparisonManager(self.root / "comparisons", self.jobs)
        with self.assertRaises(BlockingIOError):
            await other.start()
        self.assertFalse(other._started)
        await self.manager.stop()
        await other.start()
        await other.stop()
        await self.manager.start()
        self.assertEqual(os.stat(self.manager.db_path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.manager.state_dir).st_mode & 0o777, 0o700)

    async def test_modified_persisted_output_is_rejected_on_start(self):
        row = await self.create()
        await self.manager.stop()
        with closing(sqlite3.connect(self.manager.db_path)) as db, db:
            data = json.loads(db.execute("SELECT data FROM comparisons WHERE id=?", (row["id"],)).fetchone()[0])
            data["candidates"]["A"]["text"] = "Replaced output"
            db.execute("UPDATE comparisons SET data=? WHERE id=?", (json.dumps(data), row["id"]))
        with self.assertRaises(ValueError):
            await self.manager.start()
        # A failed startup did not retain the lock.
        other = comparisons.ComparisonManager(self.root / "comparisons", self.jobs)
        with self.assertRaises(ValueError):
            await other.start()

    async def test_symlink_database_and_directory_are_rejected(self):
        target = self.root / "target"
        target.mkdir()
        state_link = self.root / "state-link"
        state_link.symlink_to(target)
        with self.assertRaises(ValueError):
            await comparisons.ComparisonManager(state_link, self.jobs).start()
        state = self.root / "bad-database"
        state.mkdir()
        destination = self.root / "outside.sqlite3"
        destination.write_bytes(b"")
        (state / "comparisons.sqlite3").symlink_to(destination)
        with self.assertRaises(OSError):
            await comparisons.ComparisonManager(state, self.jobs).start()
        self.assertEqual(destination.read_bytes(), b"")

    async def test_real_job_manager_completed_processes_can_be_compared(self):
        providers = {name: {"argv": [sys.executable, "-c", f"print({text!r})"], "cost_class": "free"}
                     for name, text in (("first", "First fixture result"), ("second", "Second fixture result"))}
        workers = jobs.JobManager(self.root / "real-jobs", {"project": self.root}, providers)
        manager = comparisons.ComparisonManager(self.root / "real-comparisons", workers)
        await workers.start()
        try:
            await manager.start()
            ids = [(await workers.submit("project", provider, "Synthetic comparison", timeout_seconds=5))["id"]
                   for provider in providers]
            for _ in range(200):
                if all(workers.get(key)["status"] == "completed" for key in ids):
                    break
                await asyncio.sleep(.01)
            self.assertTrue(all(workers.get(key)["status"] == "completed" for key in ids))
            row = await manager.create(ids, criterion="Clarity")
            self.assertEqual({item["text"] for item in row["candidates"]}, {"First fixture result\n", "Second fixture result\n"})
            self.assertFalse((await manager.vote(row["id"], "tie", "Both fixture results are equally clear."))["independently_accepted"])
        finally:
            await manager.stop()
            await workers.stop()


if __name__ == "__main__":
    unittest.main()
