"""Compact coordinator evidence retains actionable, bounded worker reports."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import coordinator_jobs as jobs
from run_reports import validate_report


class CoordinatorReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.store = jobs.Store(self.root / "state", harness_root=self.root,
                                allowed_roots=[self.workspace])
        # Prepare identity-matching evidence without launching any process.
        with mock.patch.object(self.store, "_launch"):
            self.job = self.store.submit(task="Read fixture.json only", workdir=self.workspace,
                                         idempotency_key="report-example", only_tools=["Read"])
        with self.store._db() as db:
            db.execute("UPDATE jobs SET launch_intent=1,execution_workdir=? WHERE job_id=?",
                       (str(self.workspace), self.job["job_id"]))
        self.row = self.store._job(self.job["job_id"])
        request = json.loads(self.row["request"])
        self.directory = self.root / ".runs" / self.row["run_id"]
        self.directory.mkdir(parents=True)
        (self.directory / "task.md").write_text(request["task"])
        status = {"run_id": self.row["run_id"], "workdir": str(self.workspace),
                  "profile": request["profile"], "permitted_tools": request["only_tools"],
                  "model": request["selected_model"], "timeout_seconds": request["timeout"],
                  "max_turns": request["max_turns"], "status": "completed", "exit_code": 0}
        (self.directory / "status.json").write_text(json.dumps(status))

    def evidence(self, report):
        report = validate_report(report)
        result = {"status": "completed", "task_outcome": report["outcome"],
                  "reason": "Reported fixture observations", "worker_report": report}
        path = self.directory / "result.json"
        original = json.dumps(result, ensure_ascii=False).encode()
        path.write_bytes(original)
        evidence = self.store._run_evidence(self.row)
        self.assertEqual(path.read_bytes(), original, "Compaction must not rewrite full evidence")
        self.assertFalse(evidence["independently_accepted"])
        self.assertEqual(evidence["references"]["result.json"], str(path))
        return evidence["worker_report"]

    def test_optional_next_action_and_its_truncation_reach_compact_evidence(self):
        for outcome in ("blocked", "needs_input"):
            for action in (None, "Provide billing_day.", "a" * 512, "a" * 513, "é" * 2000):
                with self.subTest(outcome=outcome, action_length=None if action is None else len(action)):
                    report = {"outcome": outcome, "summary": "Required input is unavailable",
                              "evidence": ["Read fixture.json"], "changes": [],
                              "blockers": ["billing_day is missing"]}
                    if action is not None:
                        report["next_action"] = action
                    compact = self.evidence(report)
                    self.assertEqual(compact["outcome"], outcome)
                    if action is None:
                        self.assertNotIn("next_action", compact)
                    else:
                        self.assertEqual(compact["next_action"], action[:512])
                    self.assertEqual(compact["truncated"], action is not None and len(action) > 512)

    def test_short_next_action_does_not_clear_existing_truncation(self):
        for field, value in (("summary", "s" * 2001), ("evidence", ["observed"] * 5),
                             ("blockers", ["b" * 513]), ("changes", ["c" * 513])):
            with self.subTest(field=field):
                report = {"outcome": "blocked", "summary": "Blocked fixture", "evidence": ["observed"],
                          "changes": [], "blockers": ["missing input"], "next_action": "Provide input."}
                report[field] = value
                compact = self.evidence(report)
                self.assertTrue(compact["truncated"])
                self.assertEqual(compact["next_action"], "Provide input.")


if __name__ == "__main__":
    unittest.main()
