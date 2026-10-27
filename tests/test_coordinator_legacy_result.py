"""Historical result reads preserve evidence without enrolling or replaying jobs."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import coordinator_jobs as jobs
import model_policy


class HistoricalResultTests(unittest.TestCase):
    def setUp(self):
        for name in ("__init__", "_db", "_begin_write", "_commit_write", "_event",
                     "_launch", "submit", "tick"):
            self.enterContext(mock.patch.object(
                jobs.Store, name, side_effect=AssertionError(f"Result read called {name}")))
        self.enterContext(mock.patch.object(
            model_policy, "select_model", side_effect=AssertionError("Historical model was inferred")))
        self.enterContext(mock.patch.object(
            jobs.execution_backend, "select_native_model",
            side_effect=AssertionError("Historical native model was inferred")))

    def assert_retained_result(self, *, selected_model=None):
        request = {"task": "Synthetic historical task", "profile": "workspace", "mode": "read",
                   "workdir": "/synthetic/workspace", "model": "requested-alias",
                   "only_tools": [], "acceptance_criteria": "Inspect retained evidence"}
        if selected_model is not None:
            request["selected_model"] = selected_model
        retained = {"status": "completed", "task_outcome": "succeeded", "reason": "Retained report"}
        row = {"job_id": "job-" + "1" * 32, "run_id": "historical-run", "state": "completed",
               "created_at": "2026-10-05T00:00:00+00:00", "updated_at": "2026-10-05T00:01:00+00:00",
               "cancel_requested": 0, "reason": None, "execution_workdir": "/synthetic/workspace",
               "fingerprint": "original-submission-fingerprint",
               "request": json.dumps(request, indent=2), "result": json.dumps(retained, indent=2)}
        original = copy.deepcopy(row)
        store = jobs.Store.__new__(jobs.Store)
        store.state_dir = Path("/synthetic/coordinator")
        store._job = mock.Mock(return_value=row)

        value = store.result(row["job_id"])

        store._job.assert_called_once_with(row["job_id"])
        self.assertEqual(value["result"], retained)
        self.assertEqual(value["state"], "completed")
        self.assertFalse(value["independently_accepted"])
        self.assertEqual(value["provenance"]["model"], "requested-alias")
        self.assertEqual(value["provenance"]["selected_model"], selected_model)
        self.assertEqual(value["provenance"]["request_sha256"], original["fingerprint"])
        self.assertEqual(value["provenance"]["resolved_request_sha256"],
                         hashlib.sha256(original["request"].encode()).hexdigest())
        self.assertEqual(row, original)

    def test_legacy_selected_model_is_unknown_without_rewriting_or_replaying(self):
        self.assert_retained_result()

    def test_modern_selected_model_remains_exact(self):
        self.assert_retained_result(selected_model="retained-provider/model-v1")


if __name__ == "__main__":
    unittest.main()
