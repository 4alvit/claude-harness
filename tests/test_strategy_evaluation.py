"""Read-only evaluation, evidence scoring and holdout boundaries without models."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import strategy_evaluation as evaluation


def report(summary):
    return evaluation.run_reports.validate_report({"outcome": "succeeded", "summary": summary,
        "evidence": ["Observed fixture source"], "changes": [], "blockers": []})


class FakeStore:
    execution = {"backend": "claude-native", "auth": "subscription"}

    def __init__(self):
        self.requests = {}
        self.outputs = {}
        self.uncertain = False

    def submit(self, **request):
        key = request["idempotency_key"]
        if key in self.requests:
            assert request == self.requests[key]
        self.requests[key] = request
        return {"job_id": key}

    def tick(self):
        return {}

    def result(self, key):
        request = self.requests[key]
        if "Propose exactly ONE" in request["task"]:
            payload = {"instructions": "Read the latest release note before using an earlier limit.",
                       "rationale": "The development case exposed a stale value."}
        else:
            candidate = "latest release" in request["task"]
            text = (Path(request["workdir"]) / "notes.txt").read_text()
            value = int(text.split("Current limit: ")[1].split(".")[0]) if candidate else 1
            payload = {"answers": {"limit": value},
                       "evidence": {"limit": {"path": "notes.txt", "quote": f"Current limit: {value}."}}}
        return {"state": "uncertain" if self.uncertain else "completed", "job_id": key,
                "result": {"task_outcome": "succeeded", "worker_report": report(json.dumps(payload))}}


class StrategyEvaluationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.spec = {"schema_version": 1, "model": "sonnet", "repetitions": 1,
                     "timeout_seconds": 30, "total_timeout": 120, "max_turns": 4,
                     "baseline": "Read the source.", "cases": []}
        for split, value in (("development", 7), ("holdout", 19)):
            folder = self.root / split
            folder.mkdir()
            raw = f"Old limit: 1.\nCurrent limit: {value}.\n".encode()
            (folder / "notes.txt").write_bytes(raw)
            self.spec["cases"].append({"id": split, "split": split, "workdir": str(folder),
                                       "task": "Return the current limit as an integer.",
                                       "files": {"notes.txt": hashlib.sha256(raw).hexdigest()},
                                       "expected": {"limit": {"value": value, "source": "notes.txt",
                                                               "quote": f"Current limit: {value}."}}})
        self.store = FakeStore()

    def test_full_feedback_cycle_without_edits_or_holdout_in_proposer(self):
        initial = evaluation.run(self.store, self.spec, self.root / "development-run", "development")
        self.assertEqual(initial["summary"]["groups"][0]["accuracy"], 0)
        self.assertEqual(len(self.store.requests), 1)
        prompt = evaluation.proposal_task(self.spec, initial)
        self.assertIn("Current limit: 7.", prompt)
        self.assertNotIn("19", prompt)
        self.assertNotIn("holdout", prompt)
        proposal = evaluation.propose(self.store, self.spec, self.root / "development-run/report.json", self.root / "proposal")
        candidate = evaluation.apply_proposal(self.spec, proposal)
        result = evaluation.run(self.store, candidate, self.root / "comparison", "holdout")
        self.assertEqual(result["summary"]["recommendation"], "candidate_improved")
        self.assertFalse(result["summary"]["promoted"])
        self.assertEqual(len(result["trials"]), 2)
        for request in self.store.requests.values():
            self.assertEqual(request["mode"], "read")
            self.assertLessEqual(set(request["only_tools"]), {"Read", "Glob", "Grep"})
            self.assertNotIn("base_commit", request)
        evaluation.run(self.store, candidate, self.root / "comparison", "holdout")
        self.assertEqual(len(self.store.requests), 4)  # Completed invocation never dispatches twice.

    def test_contract_change_blocks_proposal_reuse(self):
        evaluation.run(self.store, self.spec, self.root / "dev", "development")
        proposal = evaluation.propose(self.store, self.spec, self.root / "dev/report.json", self.root / "proposal")
        for field, value in (("model", "opus"), ("baseline", "different"), ("max_turns", 8)):
            altered = {**self.spec, field: value}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "frozen"):
                evaluation.apply_proposal(altered, proposal)

    def test_reporting_failures_are_not_mistaken_for_wrong_answers(self):
        case = self.spec["cases"][0]
        missing_report = {"state": "completed", "result": {"task_outcome": "unverified"}}
        invalid_payload = {"state": "completed", "result": {"task_outcome": "succeeded",
                            "worker_report": report("not json")}}
        for result, error in ((missing_report, "worker_or_reporting_failure"),
                              (invalid_payload, "invalid_payload")):
            grade = evaluation.grade(case, result)
            self.assertEqual(grade["error"], error)
            self.assertEqual(grade["passed"], 0)
            self.assertEqual(grade["total"], 1)

    def test_success_uses_real_report_schema_and_complete_retained_payload(self):
        case = self.spec["cases"][0]
        payload = {"answers": {"limit": 7}, "evidence": {"limit": {
            "path": "notes.txt", "quote": "Current limit: 7."}}}
        summary = json.dumps(payload, indent=2) + " " * 2100
        full_report = report(summary)
        run_id = "20261104T000000Z-12345678"
        self.store.harness_root = self.root
        directory = self.root / ".runs" / run_id
        directory.mkdir(parents=True, mode=0o700)
        evaluation.run_reports.prepare_run(directory, run_id)
        evaluation.run_reports.store_report(directory, full_report)
        path = directory / "result.json"
        path.write_text(json.dumps({"status": "completed", "task_outcome": "succeeded",
                                    "worker_report": full_report}))
        compact = {**full_report, "summary": summary[:2000], "truncated": True}
        result = {"state": "completed", "run_id": run_id, "result": {
            "task_outcome": "succeeded", "worker_report": compact,
            "references": {"result.json": str(path)}}}
        self.assertEqual(evaluation.grade(case, result)["error"], "invalid_payload")
        retained = evaluation.retain_report(self.store, result)
        self.assertEqual(retained["evaluation_worker_report"]["summary"], summary)
        self.assertEqual(evaluation.grade(case, retained)["passed"], 1)
        path.write_text(json.dumps({"status": "completed", "task_outcome": "succeeded",
                                    "worker_report": report(summary[:-1])}))
        with self.assertRaisesRegex(ValueError, "integrity"):
            evaluation.retain_report(self.store, result)

    def test_oversize_expected_payload_is_rejected_before_dispatch(self):
        case = self.spec["cases"][0]
        source = "a" * 2048
        (self.root / "development/notes.txt").write_text(source)
        case["files"]["notes.txt"] = hashlib.sha256(source.encode()).hexdigest()
        case["expected"]["limit"] = {"value": source, "source": "notes.txt", "quote": source}
        with self.assertRaisesRegex(ValueError, "summary limit"):
            evaluation.run(self.store, self.spec, self.root / "run")
        self.assertFalse(self.store.requests)

    def test_changed_source_fails_before_dispatch(self):
        (self.root / "development/notes.txt").write_text("new content")
        with self.assertRaisesRegex(ValueError, "source changed"):
            evaluation.run(self.store, self.spec, self.root / "run")
        self.assertFalse(self.store.requests)

    def test_source_symlink_and_traversal_are_rejected(self):
        case = self.spec["cases"][0]
        (self.root / "development/link.txt").symlink_to(self.root / "holdout/notes.txt")
        for name in ("../holdout/notes.txt", "link.txt", "/etc/hosts", "./notes.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                evaluation.source_text(case, name)

    def test_invalid_types_unquoted_answers_and_duplicate_keys_do_not_pass(self):
        case = self.spec["cases"][0]
        for payload in (
            '{"answers":{"limit":"7"},"evidence":{"limit":{"path":"notes.txt","quote":"Current limit: 7."}}}',
            '{"answers":{"limit":7},"evidence":{"limit":{"path":"notes.txt","quote":"Old limit: 1."}}}',
            '{"answers":{"limit":1,"limit":7},"evidence":{}}',
        ):
            result = {"state": "completed", "result": {"task_outcome": "succeeded", "worker_report": report(payload)}}
            self.assertEqual(evaluation.grade(case, result)["passed"], 0)

    def test_uncertain_job_is_reobserved_never_replaced(self):
        self.store.uncertain = True
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "uncertain"):
                evaluation.run(self.store, self.spec, self.root / "run", "development")
        self.assertEqual(len(self.store.requests), 1)
        self.store.uncertain = False
        self.assertEqual(evaluation.run(self.store, self.spec, self.root / "run", "development")["state"], "completed")

    def test_all_failures_count_and_equal_scores_keep_baseline(self):
        spec = {**self.spec, "candidate": {"id": "same", "instructions": "Read source again."}}
        result = evaluation.run(self.store, spec, self.root / "run")
        self.assertEqual(result["summary"]["recommendation"], "keep_baseline")
        self.assertEqual(len(result["trials"]), 4)
        self.assertTrue(all(group["total"] == 1 for group in result["summary"]["groups"]))

    def test_holdout_report_cannot_generate_proposal(self):
        evaluation.run(self.store, self.spec, self.root / "run", "holdout")
        with self.assertRaisesRegex(ValueError, "development"):
            evaluation.propose(self.store, self.spec, self.root / "run/report.json", self.root / "proposal")

    def test_answers_cannot_be_saved_under_worker_source(self):
        root = self.root / "development"
        root.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "outside"):
            evaluation.run(self.store, self.spec, root / "results")
        self.assertFalse((root / "results").exists())
        with self.assertRaisesRegex(ValueError, "outside"):
            evaluation.run(self.store, self.spec, root)
        self.assertEqual(root.stat().st_mode & 0o777, 0o755)

    def test_modified_grade_is_not_feedback(self):
        evaluation.run(self.store, self.spec, self.root / "run", "development")
        path = self.root / "run/report.json"
        report = json.loads(path.read_text())
        report["trials"][0]["grade"]["passed"] = 100
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            evaluation.propose(self.store, self.spec, path, self.root / "proposal")

    def test_manifest_rejects_unknown_fields_and_missing_holdout(self):
        for spec in ({**self.spec, "command": "anything"}, {**self.spec, "cases": self.spec["cases"][:1]}):
            with self.assertRaises(ValueError):
                evaluation.validate(spec)

    def test_deadline_does_not_start_more_jobs_on_resume(self):
        evaluation.run(self.store, self.spec, self.root / "run", "development")
        path = self.root / "run/report.json"
        report = json.loads(path.read_text())
        report.update(state="running", trials=[], deadline=0)
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "deadline"):
            evaluation.run(self.store, self.spec, self.root / "run", "development")
        self.assertEqual(len(self.store.requests), 1)

    def test_completed_summary_is_recomputed_from_verified_trials(self):
        evaluation.run(self.store, self.spec, self.root / "run", "development")
        path = self.root / "run/report.json"
        report = json.loads(path.read_text())
        report["summary"]["recommendation"] = "candidate_improved"
        report["summary"]["promoted"] = True
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "summary"):
            evaluation.run(self.store, self.spec, self.root / "run", "development")

    def test_proposal_rejects_backend_or_model_change_before_dispatch(self):
        evaluation.run(self.store, self.spec, self.root / "run", "development")
        path = self.root / "run/report.json"
        original = json.loads(path.read_text())
        for key, value in (("execution", {"backend": "fcc", "auth": "subscription"}), ("model", "opus")):
            report = {**original, key: value}
            path.write_text(json.dumps(report))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "same backend and model"):
                evaluation.propose(self.store, self.spec, path, self.root / "proposal")
        self.assertEqual(len(self.store.requests), 1)


if __name__ == "__main__":
    unittest.main()
