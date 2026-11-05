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
        self.directory.mkdir(parents=True, mode=0o700)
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

    def test_unrequested_skill_context_is_rejected_even_when_tools_match(self):
        path = self.directory / "status.json"
        status = json.loads(path.read_text())
        status["loaded_skills"] = [{"name": "unexpected-context", "sha256": "a" * 64}]
        path.write_text(json.dumps(status))
        with self.assertRaisesRegex(ValueError, "skill provenance"):
            self.store._run_evidence(self.row)
        # A legacy no-skill runner can still omit the field entirely.
        status.pop("loaded_skills")
        path.write_text(json.dumps(status))
        self.assertFalse(self.store._run_evidence(self.row)["finished"])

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

    def test_historical_failure_diagnostic_reaches_coordinator_without_rewriting_evidence(self):
        for status, event, expected in (
            ("failed", {"is_error": True, "api_error_status": 400,
                        "result": "API Error: 400 Complete request exceeds the harness context budget; narrow the task"},
             "context_budget_exceeded"),
            ("completed", {"is_error": False, "result": "Unstructured findings"}, "missing_worker_report"),
        ):
            with self.subTest(status=status):
                status_path = self.directory / "status.json"
                record = json.loads(status_path.read_text())
                record.update(status=status, exit_code=1 if status == "failed" else 0)
                status_path.write_text(json.dumps(record))
                result = {"status": status, "task_outcome": "unverified", "worker_report": None,
                          "claude_result": event, "diagnostic": {"code": "untrusted_stored_override"}}
                result_path = self.directory / "result.json"
                raw = json.dumps(result).encode()
                result_path.write_bytes(raw)
                evidence = self.store._run_evidence(self.row)
                self.assertEqual(evidence["diagnostic"]["code"], expected)
                self.assertFalse(evidence["independently_accepted"])
                self.assertFalse(evidence["diagnostic"]["retryable_unchanged"])
                self.assertEqual(result_path.read_bytes(), raw)

    def test_missing_report_returns_bounded_unverified_output_and_sidecar_reference(self):
        final_text = "Observed a candidate issue, but this prose is not a report."
        artifact = jobs.run_reports.store_unverified_output(self.directory, self.row["run_id"], final_text)
        runner_metadata = {
            "path": str(self.directory / "unverified-output.json"),
            "source_sha256": artifact["source_sha256"],
            "source_bytes": artifact["source_bytes"],
            "retained_bytes": artifact["retained_bytes"],
            "truncated": artifact["truncated"],
            "untrusted": True,
            "independently_accepted": False,
        }
        status_path = self.directory / "status.json"
        status = json.loads(status_path.read_text())
        status["unverified_output_artifact"] = runner_metadata
        status_path.write_text(json.dumps(status))
        result_path = self.directory / "result.json"
        raw = json.dumps({"status": "completed", "task_outcome": "unverified",
                          "reason": "missing report", "worker_report": None,
                          "claude_result": {"is_error": False, "result": final_text},
                          "report_error": None,
                          "unverified_output_artifact": runner_metadata}, ensure_ascii=False).encode()
        result_path.write_bytes(raw)

        evidence = self.store._run_evidence(self.row)
        output = evidence["unverified_output"]
        self.assertEqual(output["kind"], "unverified_worker_output")
        self.assertEqual(output["text"], artifact["text"])
        self.assertTrue(output["untrusted"])
        self.assertFalse(output["independently_accepted"])
        self.assertEqual(output["artifact_path"], str(self.directory / "unverified-output.json"))
        self.assertEqual(evidence["references"]["unverified-output.json"], output["artifact_path"])
        self.assertEqual(evidence["task_outcome"], "unverified")
        self.assertEqual(evidence["diagnostic"]["code"], "missing_worker_report")
        self.assertEqual(result_path.read_bytes(), raw, "Coordinator reads must not rewrite run evidence")

        (self.directory / "unverified-output.json").unlink()
        with self.assertRaisesRegex(ValueError, "sidecar that is missing"):
            self.store._run_evidence(self.row)

    def test_unverifiable_sidecar_is_not_exposed_as_a_reference(self):
        (self.directory / "unverified-output.json").write_text('{"untrusted":true}')
        (self.directory / "result.json").write_text(json.dumps({
            "status": "completed", "task_outcome": "unverified", "worker_report": None,
            "report_error": None, "claude_result": {"is_error": True, "result": "provider error"},
        }))
        evidence = self.store._run_evidence(self.row)
        self.assertIsNone(evidence["unverified_output"])
        self.assertNotIn("unverified-output.json", evidence["references"])


if __name__ == "__main__":
    unittest.main()
