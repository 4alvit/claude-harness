"""An early inventory selection must release its SQLite scan before execution."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from recurring_tasks import RecurringStore


class CompletionCursorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.now = 10000.0
        self.store = RecurringStore(self.base / "state", clock=lambda: self.now)
        self.source = self.store.create({
            "kind": "github-maintenance", "interval_seconds": 3600,
            "task": {"owners": ["fixture-owner"]},
        }, "inventory-first")["job_id"]
        self.reviews = []
        for index in range(2):
            self.now += 1
            self.reviews.append(self.store.create({
                "kind": "model-analysis", "interval_seconds": 3600,
                "task": {"prompt": "Review a local fixture only.",
                         "workdir": str(self.base), "input_files": []},
                "models": [{"backend": "fcc", "model": "north"}],
            }, "review-" + str(index))["job_id"])
        self.executed = []

    def succeed(self, spec, model, context):
        self.executed.append(context["job_id"])
        return {"status": "succeeded", "replay_safe": True,
                "summary": "Local fixture completed."}

    def assert_source_completed_once(self, occurrence_id):
        source = self.store.status(self.source)
        self.assertEqual(source["runs_started"], 1)
        self.assertEqual(source["run"]["run_id"], occurrence_id)
        self.assertEqual(source["run"]["state"], "succeeded")
        self.assertIsNotNone(source["run"]["sequence"])
        self.assertEqual(len(source["run"]["attempt_records"]), 1)
        self.assertEqual(source["run"]["attempt_records"][0]["state"], "succeeded")

    def test_source_before_due_reviews_persists_completion_without_replay(self):
        first = self.store.tick(executor=self.succeed)
        self.assertEqual(first["job_id"], self.source)
        occurrence_id = first["run"]["run_id"]
        self.assert_source_completed_once(occurrence_id)

        second = self.store.tick(executor=self.succeed)
        self.assertEqual(second["job_id"], self.reviews[0])
        self.assertEqual(second["run"]["state"], "succeeded")
        self.assert_source_completed_once(occurrence_id)
        self.assertEqual(self.executed, [self.source, self.reviews[0]])
        self.assertEqual(self.store.status(self.reviews[1])["runs_started"], 0)

    def test_source_before_excluded_reviews_persists_completion(self):
        first = self.store.tick(executor=self.succeed, excluded_job_ids=self.reviews)
        self.assertEqual(first["job_id"], self.source)
        occurrence_id = first["run"]["run_id"]
        self.assert_source_completed_once(occurrence_id)

        second = self.store.tick(executor=self.succeed, excluded_job_ids=self.reviews)
        self.assertEqual(second["state"], "idle")
        self.assertEqual(second["recovered_uncertain"], 0)
        self.assert_source_completed_once(occurrence_id)
        self.assertEqual(self.executed, [self.source])

    def test_operator_pause_can_commit_during_prioritized_source_execution(self):
        def pause_then_fail(spec, model, context):
            self.executed.append(context["job_id"])
            # Uses another real SQLite connection while the executor is active.
            self.store.pause(self.source)
            return {"status": "retryable_failure", "replay_safe": True,
                    "reason": "fixture_transient"}

        first = self.store.tick(executor=pause_then_fail)
        self.assertEqual(first["job_id"], self.source)
        self.assertEqual(first["state"], "retry_wait")
        self.assertFalse(first["enabled"])
        self.assertEqual(first["run"]["attempt_records"][0]["state"], "retryable_failure")

        self.now += 20
        second = self.store.tick(executor=self.succeed)
        self.assertEqual(second["job_id"], self.reviews[0])
        source = self.store.status(self.source)
        self.assertEqual(source["state"], "retry_wait")
        self.assertFalse(source["enabled"])
        self.assertEqual(source["run"]["attempts"], 1)
        self.assertEqual(self.executed, [self.source, self.reviews[0]])


if __name__ == "__main__":
    unittest.main()
