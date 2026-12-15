"""Deterministic durable workflow tests; command/candidate modules have real fixtures."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import coordinator_jobs as jobs
import coordinator_workflows as workflows
import temporary_model_policy


class FixtureStore:
    """Persist jobs through the production SQLite boundary without a model API."""
    def __init__(self, root):
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.real = jobs.Store(root / "state", allowed_roots=[self.workspace])
        self.execution = self.real.execution
        self.state_dir = self.real.state_dir
        self._db = self.real._db
        self._inside_roots = self.real._inside_roots
        self.candidates = {}
        self.review_rounds = []
        self.same_tree = False
        self.repeat_findings = False
        self.change_finding_evidence = False
        self.uncertain = False

    def submit(self, **request):
        with self._db() as db:
            existing = db.execute("SELECT job_id FROM jobs WHERE idempotency_key=?", (request["idempotency_key"],)).fetchone()
            if existing:
                row = db.execute("SELECT request FROM jobs WHERE job_id=?", (existing[0],)).fetchone()
                if json.loads(row[0]) != request:
                    raise ValueError("Idempotent request changed")
                return {"job_id": existing[0]}
            count = db.execute("SELECT count(*) FROM jobs").fetchone()[0] + 1
            job_id = "job-" + f"{count:032x}"
            if request["mode"] == "read":
                index = len(self.review_rounds)
                evidence = ("app.py:2 still accepts invalid input" if self.change_finding_evidence and index > 0
                            else "app.py:1 accepts invalid input")
                findings = ([{"id": "missing-check", "priority": 1, "title": "Missing input check", "evidence": evidence, "location": {"path": "app.py", "side": "new", "line": 1}}]
                            if self.repeat_findings or index == 0 else [])
                review = {"candidate_id": request["candidate_id"], "verdict": "request_changes" if findings else "approve",
                          "findings": findings, "resolved_findings": [] if findings else [{"id": "missing-check", "evidence": "app.py:1 now rejects invalid input"}]}
                if "Bundle reference: " in request["task"]:
                    bundle = json.loads(request["task"].split("Bundle reference: ")[-1])
                    review["coverage"] = {"manifest_sha256": bundle["sha256"], "reviewed_file_ids": [0]}
                else:
                    for finding in findings:
                        finding.pop("location", None)
                self.review_rounds.append(review)
                summary = jobs._json(review)
            else:
                summary = "Implemented fixture"
            result = {"task_outcome": "succeeded", "worker_report": {"outcome": "succeeded", "summary": summary,
                      "evidence": ["fixture"], "changes": [], "blockers": [], "truncated": False}}
            db.execute("INSERT INTO jobs(job_id,idempotency_key,fingerprint,request,run_id,state,created_at,updated_at,result) VALUES(?,?,?,?,?,?,?,?,?)",
                       (job_id, request["idempotency_key"], "fixture", jobs._json(request), "run-" + str(count),
                        "uncertain" if self.uncertain else "completed", jobs._now(), jobs._now(), jobs._json(result)))
        return {"job_id": job_id}

    def result(self, job_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return {"job_id": job_id, "state": row["state"], "result": json.loads(row["result"])}

    def cancel(self, job_id):
        with self._db() as db:
            db.execute("UPDATE jobs SET cancel_requested=1 WHERE job_id=?", (job_id,))
        return self.result(job_id)

    def tick(self):
        pass

    def _completed_source(self, job_id):
        return {"job_id": job_id}

    def capture_candidate(self, job_id):
        count = int(job_id[-32:], 16)
        identifier = "candidate-" + f"{count:064x}"
        self.candidates[identifier] = {"candidate_id": identifier, "source_job_id": job_id,
                                      "commit": f"{count:040x}", "base_commit": "0" * 40,
                                      "tree": ("1" * 40 if self.same_tree else f"{count:040x}"),
                                      "changed_files": ["app.py"], "repository": str(self.workspace),
                                      "repository_subdirectory": "."}
        return self.candidates[identifier]

    def candidate(self, identifier):
        return self.candidates[identifier]


class CoordinatorWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = FixtureStore(self.root)
        self.engine = workflows.WorkflowStore(self.store)
        self.spec = {"task": "Implement validated integer input", "workdir": str(self.store.workspace),
                     "acceptance_criteria": "Valid inputs succeed and invalid inputs are rejected",
                     "checks": [{"id": "tests", "kind": "unit", "argv": [sys.executable, "-c", "pass"],
                                 "timeout_seconds": 1, "required": True, "mode": "execute"}]}
        self.check_calls = 0
        def checks(directory, candidate, manifest, **kwargs):
            self.check_calls += 1
            kwargs["receipts_dir"].mkdir(parents=True, exist_ok=True)
            (kwargs["receipts_dir"] / "intent.json").touch()
            (kwargs["receipts_dir"] / "receipt.json").touch()
            return {"receipt_id": "receipt-" + candidate["candidate_id"], "status": "passed", "all_required_passed": True,
                    "checks": [{"id": "tests", "kind": "unit", "required": True, "status": "passed", "reason": "exit 0"}]}
        self.check_patch = mock.patch.object(workflows.workflow_checks, "run_checks", side_effect=checks)
        self.check_patch.start()
        self.addCleanup(self.check_patch.stop)
        self.materialize_patch = mock.patch("code_candidates.materialize", side_effect=lambda c, d: d.mkdir())
        self.materialize_patch.start()
        self.addCleanup(self.materialize_patch.stop)
        self.git_patch = mock.patch("code_candidates.git", side_effect=lambda *args, **kwargs:
                                    b"app.py\0" if "--name-only" in args else b"diff --git a/app.py b/app.py\n@@ -1 +1 @@\n-old\n+new\n")
        self.git_patch.start()
        self.addCleanup(self.git_patch.stop)

    def create(self, **changes):
        return self.engine.create({**self.spec, **changes}, "fixture")["workflow_id"]

    def advance_to(self, identifier, phase=None, *, engine=None):
        engine = engine or self.engine
        for _ in range(50):
            value = engine.status(identifier)
            if value["state"] in workflows.TERMINAL or (phase and value["phase"] == phase):
                return value
            engine.advance(identifier)
        self.fail("Workflow did not reach requested phase")

    def job_requests(self):
        with self.store._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT request FROM jobs ORDER BY job_id")]

    def test_two_round_fix_preserves_candidate_and_explicit_resolution(self):
        identifier = self.create()
        result = self.advance_to(identifier)
        self.assertEqual(result["state"], "ready", result)
        self.assertFalse(result["independently_accepted"])
        self.assertEqual(result["round"], 2)
        self.assertEqual(result["jobs_used"], 4)
        requests = self.job_requests()
        self.assertNotIn("candidate_id", requests[0])
        self.assertEqual(requests[1]["candidate_id"], requests[2]["candidate_id"])
        self.assertNotEqual(requests[2]["candidate_id"], requests[3]["candidate_id"])
        self.assertIn("missing-check", requests[2]["task"])
        self.assertNotIn("pending_request", result)
        self.assertNotIn(self.spec["task"], jobs._json(result))

    def test_same_open_findings_after_changed_candidate_halt_for_replanning(self):
        self.store.repeat_findings = True
        identifier = self.create()
        result = self.advance_to(identifier)
        self.assertEqual(result["state"], "halted", result)
        self.assertEqual(result["round"], 2)
        self.assertEqual(result["jobs_used"], 4)
        self.assertEqual([finding["id"] for finding in result["findings"]], ["missing-check"])
        self.assertIn("No review progress after a repair", result["reason"])
        self.assertIn("choose a different approach", result["reason"])

    def test_changed_finding_evidence_allows_another_bounded_round(self):
        self.store.repeat_findings = True
        self.store.change_finding_evidence = True
        identifier = self.create()
        for _ in range(50):
            result = self.engine.status(identifier)
            if result["phase"] == "next_round" and result["round"] == 2:
                break
            self.engine.advance(identifier)
        else:
            self.fail("Workflow did not complete the second review round")
        self.assertEqual(result["state"], "running", result)
        self.assertEqual(result["round"], 2)
        self.assertEqual(result["jobs_used"], 4)
        self.assertNotIn("No review progress after a repair", result.get("reason") or "")
        result = self.engine.advance(identifier)
        self.assertEqual(result["round"], 3)
        self.assertEqual(result["phase"], "start")

    def test_changed_failed_check_output_allows_another_bounded_round(self):
        self.store.repeat_findings = True
        def failed_checks(directory, candidate, manifest, **kwargs):
            receipts = kwargs["receipts_dir"]
            receipts.mkdir(parents=True, exist_ok=True)
            (receipts / "intent.json").touch()
            (receipts / "receipt.json").touch()
            round_text = "first failed output" if candidate["candidate_id"].endswith("1") else "changed failed output"
            raw = round_text.encode()
            (receipts / "stdout.log").write_bytes(raw)
            return {"receipt_id": "receipt-" + candidate["candidate_id"], "status": "failed",
                    "all_required_passed": False,
                    "checks": [{"id": "tests", "kind": "unit", "required": True, "status": "failed",
                                "reason": "command_completed", "returncode": 1,
                                "output": {"path": "stdout.log", "sha256": hashlib.sha256(raw).hexdigest(),
                                           "bytes": len(raw), "truncated": False}}]}
        with mock.patch.object(workflows.workflow_checks, "run_checks", side_effect=failed_checks):
            identifier = self.create()
            for _ in range(50):
                result = self.engine.status(identifier)
                if result["phase"] == "next_round" and result["round"] == 2:
                    break
                self.engine.advance(identifier)
            else:
                self.fail("Workflow did not complete the second review round")
        self.assertEqual(result["state"], "running", result)
        self.assertEqual(result["jobs_used"], 4)
        first_hash = result["history"][0]["check_signature"][0]["output"]["sha256"]
        second_hash = result["history"][1]["check_signature"][0]["output"]["sha256"]
        self.assertNotEqual(first_hash, second_hash)

    def test_resume_brief_is_read_only_and_explains_limits_and_next_action(self):
        identifier = self.create()
        now = time.time()
        with mock.patch.object(workflows.time, "time", return_value=now), mock.patch.object(
                self.engine, "status", side_effect=AssertionError("brief must use one checkpoint snapshot")):
            brief = self.engine.brief(identifier)
        self.assertIn(f"# Workflow resume brief: {identifier}", brief)
        self.assertIn(json.dumps(self.spec["task"], ensure_ascii=False), brief)
        self.assertIn(json.dumps(self.spec["acceptance_criteria"], ensure_ascii=False), brief)
        self.assertIn(json.dumps(str(self.store.workspace), ensure_ascii=False), brief)
        self.assertIn("jobs: 0/6", brief)
        self.assertIn("Provider subscription or weekly quota usage: not measured", brief)
        self.assertIn("Independent acceptance: **not recorded**", brief)
        self.assertEqual(brief.count("saved host task remains"), 1)
        self.assertIn("Run this same workflow ID to prepare its first implementation job.", brief)
        self.assertEqual(self.job_requests(), [])
        with mock.patch.object(workflows.time, "time", return_value=now):
            full = self.engine.brief(identifier, full_task=True)
        self.assertEqual(brief, full)

    def test_resume_brief_refreshes_remaining_time_without_mutating_checkpoint(self):
        with mock.patch.object(workflows.time, "time", return_value=2_000_000_000.0) as clock:
            identifier = self.create()
            before = dict(self.engine._row(identifier))
            brief = self.engine.brief(identifier)
            clock.return_value += .1
            later = self.engine.brief(identifier, full_task=True)
        self.assertIn("Harness time remaining: 3600.0s of 3600.0s", brief)
        self.assertIn("Harness time remaining: 3599.9s of 3600.0s", later)
        self.assertEqual(before, dict(self.engine._row(identifier)))
        self.assertEqual(self.job_requests(), [])

    def test_resume_brief_clips_long_task_and_keeps_full_task_opt_in(self):
        self.spec["task"] = "x" * 5000
        identifier = self.create()
        brief = self.engine.brief(identifier)
        self.assertIn("Preview clipped at 3,072 UTF-8 bytes", brief)
        self.assertNotIn("x" * 4000, brief)
        full = self.engine.brief(identifier, full_task=True)
        self.assertIn("x" * 5000, full)

    def test_resume_brief_warns_against_restarting_a_live_check(self):
        action = workflows._next_action(
            {"state": "running", "phase": "verifying"}, {"host_checks_may_be_live": True})
        self.assertIn("Wait for it to drain", action)
        self.assertIn("do not rerun", action)

    def test_saved_legacy_workflow_resumes_without_requiring_new_coverage_fields(self):
        identifier = self.create()
        with self.store._db() as db:
            row = self.engine._row(identifier, db)
            spec = json.loads(row["spec"])
            spec.pop("review_contract_version")
            db.execute("UPDATE workflows SET spec=?,fingerprint=? WHERE workflow_id=?",
                       (jobs._json(spec), workflows._digest(spec), identifier))
        result = self.advance_to(identifier)
        self.assertEqual(result["state"], "ready", result)
        self.assertNotIn("coverage", result["history"][0]["review"])

    def test_incomplete_review_coverage_stops_before_any_repair_dispatch(self):
        identifier = self.create()
        state = self.advance_to(identifier, "reviewing")
        with self.store._db() as db:
            row = db.execute("SELECT result FROM jobs WHERE job_id=?", (state["active_job_id"],)).fetchone()
            result = json.loads(row[0])
            summary = json.loads(result["worker_report"]["summary"])
            summary["coverage"]["reviewed_file_ids"] = []
            result["worker_report"]["summary"] = json.dumps(summary)
            db.execute("UPDATE jobs SET result=? WHERE job_id=?", (jobs._json(result), state["active_job_id"]))
        final = self.advance_to(identifier)
        self.assertEqual(final["state"], "uncertain", final)
        self.assertEqual(final["jobs_used"], 2)
        self.assertFalse(final["independently_accepted"])

    def test_creation_idempotency_and_spec_validation(self):
        identifier = self.create()
        duplicate = self.engine.create(self.spec, "fixture")
        self.assertEqual(duplicate["workflow_id"], identifier)
        self.assertTrue(duplicate["deduplicated"])
        with self.assertRaisesRegex(ValueError, "different workflow"):
            self.engine.create({**self.spec, "task": "Other task"}, "fixture")
        for changes in ({"max_rounds": True}, {"max_jobs": 1}, {"total_timeout": float("nan")},
                        {"implement_model": "unreviewed"}, {"extra": True}, {"acceptance_criteria": ""}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.engine.create({**self.spec, **changes}, "invalid")
        with self.assertRaises(ValueError):
            self.engine.create({**self.spec, "checks": []}, "invalid")

    def test_active_temporary_route_becomes_workflow_default_but_explicit_models_win(self):
        route_file = self.root / "routes.json"
        lease = temporary_model_policy.enable_zenmux(
            expires_at=temporary_model_policy._stamp(time.time() + 3600),
            profiles=["workspace"], priority=200, path=route_file,
            provider_credit_limit_usd="0.01", confirm_provider_credit_limit=True)
        with mock.patch.dict("os.environ", {temporary_model_policy.CONFIG_ENV: str(route_file)}):
            resolved = self.engine._spec(self.spec)
            self.assertEqual(resolved["implement_model"], lease["selector"])
            self.assertEqual(resolved["review_model"], lease["selector"])

            with mock.patch.object(workflows, "default_model", side_effect=AssertionError("explicit models are pinned")):
                pinned = self.engine._spec({**self.spec, "implement_model": "north", "review_model": "nemotron"})
            self.assertEqual(pinned["implement_model"], "north")
            self.assertEqual(pinned["review_model"], "nemotron")

    def test_restart_recovers_saved_phase_without_duplicate_jobs(self):
        identifier = self.create()
        for _ in range(30):
            self.engine = workflows.WorkflowStore(self.store)
            result = self.engine.advance(identifier)
            if result["state"] in workflows.TERMINAL:
                break
        self.assertEqual(result["state"], "ready")
        self.assertEqual(len(self.job_requests()), 4)

    def test_lost_submit_reply_reuses_original_limits_and_id(self):
        identifier = self.create()
        self.engine.advance(identifier)
        original = self.store.submit
        def lost_reply(**request):
            original(**request)
            raise RuntimeError("simulated crash after durable job creation")
        with mock.patch.object(self.store, "submit", side_effect=lost_reply), self.assertRaises(RuntimeError):
            self.engine.advance(identifier)
        self.assertEqual(len(self.job_requests()), 1)
        reopened = workflows.WorkflowStore(self.store)
        result = self.advance_to(identifier, engine=reopened)
        self.assertEqual(result["state"], "ready", result)
        self.assertEqual(len(self.job_requests()), 4)

    def test_uncertain_job_is_never_replayed(self):
        self.store.uncertain = True
        identifier = self.create()
        result = self.advance_to(identifier)
        self.assertEqual(result["state"], "uncertain")
        for _ in range(3):
            self.engine.advance(identifier)
        self.assertEqual(len(self.job_requests()), 1)

    def test_uncertain_check_is_terminal_without_review(self):
        identifier = self.create()
        self.advance_to(identifier, "verifying")
        with mock.patch.object(workflows.workflow_checks, "run_checks", return_value={
                "receipt_id": "receipt", "status": "uncertain", "all_required_passed": False, "checks": []}):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(len(self.job_requests()), 1)

    def test_round_and_job_budgets_stop_unresolved_work(self):
        for field, value in (("max_rounds", 1), ("max_jobs", 2)):
            with self.subTest(field=field):
                identifier = self.engine.create({**self.spec, field: value}, field)["workflow_id"]
                self.store.review_rounds.clear()
                result = self.advance_to(identifier)
                self.assertEqual(result["state"], "halted", result)
                self.assertIn("budget", result["reason"])
                self.assertEqual(result["jobs_used"], 2)

    def test_deadline_recovery_cancels_lost_submit_without_replay(self):
        identifier = self.create()
        self.engine.advance(identifier)
        original = self.store.submit
        def lost_reply(**request):
            original(**request)
            raise RuntimeError("crash")
        with mock.patch.object(self.store, "submit", side_effect=lost_reply), self.assertRaises(RuntimeError):
            self.engine.advance(identifier)
        with mock.patch.object(workflows.time, "time", return_value=time.time() + 10000):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "halted")
        self.assertEqual(result["jobs_used"], 1)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT cancel_requested FROM jobs").fetchone()[0], 1)

    def test_same_tree_halts_no_progress(self):
        self.store.same_tree = True
        result = self.advance_to(self.create())
        self.assertEqual(result["state"], "halted")
        self.assertIn("No code progress", result["reason"])
        self.assertEqual(result["jobs_used"], 3)

    def test_cancellation_before_dispatch_never_starts_job(self):
        identifier = self.create()
        self.engine.advance(identifier)
        result = self.engine.cancel(identifier)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(self.job_requests(), [])

    def test_concurrent_advances_do_not_duplicate_submission(self):
        identifier = self.create()
        for _ in range(20):
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(lambda _: workflows.WorkflowStore(self.store).advance(identifier), range(4)))
            if self.engine.status(identifier)["state"] in workflows.TERMINAL:
                break
        self.assertEqual(self.engine.status(identifier)["state"], "ready")
        self.assertEqual(len(self.job_requests()), 4)

    def test_candidate_drift_stops_review(self):
        identifier = self.create()
        self.advance_to(identifier, "prepare_review")
        with mock.patch.object(self.store, "candidate", side_effect=ValueError("changed source")):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(len(self.job_requests()), 1)

    def test_missing_terminal_receipt_never_reruns_checks(self):
        identifier = self.create()
        self.advance_to(identifier, "reviewing")
        directory = self.engine.directory / identifier / "round-1" / "checks"
        (directory / "receipt.json").unlink()
        calls = self.check_calls
        result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(calls, self.check_calls)

    def test_terminal_receipt_tampering_stops_before_ready(self):
        identifier = self.create()
        self.advance_to(identifier, "reviewing")
        with mock.patch.object(workflows.workflow_checks, "run_checks", return_value={
                "receipt_id": "tampered", "status": "uncertain", "all_required_passed": False, "checks": []}):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "uncertain")

    def test_completed_job_live_lease_waits_for_next_advance(self):
        identifier = self.create()
        self.advance_to(identifier, "implementing")
        with mock.patch.object(self.store, "_completed_source", side_effect=ValueError(
                "Stage source still has live execution or worker ownership")):
            result = self.engine.advance(identifier)
        self.assertEqual(result["phase"], "implementing")
        self.assertEqual(result["state"], "running")
        self.assertEqual(self.engine.advance(identifier)["phase"], "verifying")

    def test_deadline_waits_for_active_job_cancellation_to_drain(self):
        identifier = self.create()
        self.advance_to(identifier, "implementing")
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='running'")
        with mock.patch.object(workflows.time, "time", return_value=time.time() + 10000):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "cancelling")
        self.assertTrue(result["execution_may_be_live"])
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='cancelled'")
        self.assertEqual(self.engine.advance(identifier)["state"], "halted")

    def test_review_diff_tampering_stops_acceptance(self):
        identifier = self.create()
        self.advance_to(identifier, "reviewing")
        (self.engine.directory / identifier / "round-1" / "review.diff").write_text("changed")
        self.assertEqual(self.engine.advance(identifier)["state"], "uncertain")

    def test_cancel_during_final_validation_cannot_publish_ready(self):
        identifier = self.create()
        while True:
            status = self.engine.status(identifier)
            if status["phase"] == "reviewing" and status["round"] == 2:
                break
            self.engine.advance(identifier)
        runner = workflows.workflow_checks.run_checks
        def racing_cancel(*args, **kwargs):
            result = runner(*args, **kwargs)
            with self.store._db() as db:
                db.execute("UPDATE workflows SET cancel_requested=1 WHERE workflow_id=?", (identifier,))
            return result
        with mock.patch.object(workflows.workflow_checks, "run_checks", side_effect=racing_cancel):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "cancelled")

    def test_cancel_during_repeated_finding_halt_is_not_lost(self):
        self.store.repeat_findings = True
        identifier = self.create()
        while True:
            status = self.engine.status(identifier)
            if status["phase"] == "reviewing" and status["round"] == 2:
                break
            self.engine.advance(identifier)
        runner = workflows.workflow_checks.run_checks
        def racing_cancel(*args, **kwargs):
            result = runner(*args, **kwargs)
            if kwargs.get("require_existing"):
                with self.store._db() as db:
                    db.execute("UPDATE workflows SET cancel_requested=1 WHERE workflow_id=?", (identifier,))
            return result
        with mock.patch.object(workflows.workflow_checks, "run_checks", side_effect=racing_cancel):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "cancelled", result)
        self.assertEqual(result["jobs_used"], 4)
        self.assertEqual([finding["id"] for finding in result["findings"]], ["missing-check"])

    def test_list_omits_task_history_and_check_logs(self):
        identifier = self.create()
        self.advance_to(identifier)
        result = self.engine.list()[0]
        self.assertEqual(result["workflow_id"], identifier)
        self.assertNotIn("history", result)
        self.assertNotIn("check_summary", result)

    def test_explicit_implement_tool_subset_and_completion_contract(self):
        identifier = self.create(implement_tools=["Read", "Edit", "Bash"])
        self.advance_to(identifier, "implementing")
        request = self.job_requests()[0]
        self.assertEqual(request["only_tools"], ["Bash", "Edit", "Read"])
        self.assertIn("mcp__reporting__report_result exactly once", request["task"])
        with self.assertRaises(ValueError):
            self.engine.create({**self.spec, "implement_tools": ["made-up"]}, "bad-tools")

    def test_uncertain_check_with_live_lease_exposes_outstanding_ownership(self):
        identifier = self.create()
        self.advance_to(identifier, "verifying")
        directory = self.engine.directory / identifier / "round-1" / "checks"
        directory.mkdir(parents=True)
        lease = jobs._lease(directory / "lease.lock")
        try:
            with mock.patch.object(workflows.workflow_checks, "run_checks", return_value={
                    "receipt_id": "receipt", "status": "uncertain", "all_required_passed": False, "checks": []}):
                result = self.engine.advance(identifier)
            self.assertEqual(result["state"], "uncertain")
            self.assertTrue(result["host_checks_may_be_live"])
            self.assertTrue(result["execution_may_be_live"])
        finally:
            lease.close()

    def test_delayed_first_submission_recaps_remaining_job_timeout(self):
        identifier = self.create(total_timeout=100, per_job_timeout=100)
        self.engine.advance(identifier)
        deadline = self.engine.status(identifier)["deadline"]
        with mock.patch.object(workflows.time, "time", return_value=deadline - .2):
            self.engine.advance(identifier)
        self.assertAlmostEqual(self.job_requests()[0]["timeout"], .2, places=3)

    def test_required_manual_check_halts_without_wasting_review_job(self):
        identifier = self.create()
        self.advance_to(identifier, "verifying")
        with mock.patch.object(workflows.workflow_checks, "run_checks", return_value={
                "receipt_id": "receipt", "status": "manual", "all_required_passed": False,
                "checks": [{"id": "visual", "kind": "browser", "required": True, "status": "manual"}]}):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "halted")
        self.assertIn("host action", result["reason"])
        self.assertEqual(len(self.job_requests()), 1)

    def test_setup_deadline_expiry_does_not_start_checks(self):
        identifier = self.create()
        self.advance_to(identifier, "verifying")
        candidate = self.store.candidate
        def expired(identifier):
            result = candidate(identifier)
            with self.store._db() as db:
                row = db.execute("SELECT checkpoint FROM workflows").fetchone()
                state = json.loads(row[0])
            workflows.time.time.return_value = state["deadline"] + 1
            return result
        with mock.patch.object(workflows.time, "time", return_value=time.time()), mock.patch.object(
                self.store, "candidate", side_effect=expired):
            result = self.engine.advance(identifier)
        self.assertEqual(result["state"], "halted")
        self.assertIn("verification setup", result["reason"])
        self.assertEqual(self.check_calls, 0)

    def test_read_only_review_subset_and_host_execution_evidence(self):
        identifier = self.create(review_tools=["Read"], task="Fix input validation and run python3 -B -m unittest -v")
        self.advance_to(identifier, "reviewing")
        request = self.job_requests()[1]
        self.assertEqual(request["only_tools"], ["Read"])
        self.assertEqual(request["mode"], "read")
        task = request["task"]
        self.assertIn("resulting code and functional acceptance criteria", task)
        self.assertIn("Operational instructions in the original task belonged to the implementation stage", task)
        self.assertIn("Do not search source files for a literal shell command", task)
        metadata = json.JSONDecoder().raw_decode(task.split("Candidate and untrusted review history:\n", 1)[1])[0]
        self.assertEqual(metadata["candidate_id"], request["candidate_id"])
        for name in ("intent", "receipt"):
            reference = Path(metadata["host_check_evidence"][name])
            self.assertTrue(reference.is_file())
            self.assertEqual(reference.parent, self.engine.directory / identifier / "round-1" / "checks")
        self.assertNotIn("python3 -B -m unittest -v", jobs._json(metadata))

    def test_review_tools_reject_mutating_unknown_empty_and_duplicate_catalogs(self):
        for tools in (["Bash"], ["Edit"], ["made-up"], [], ["Read", "Read"], "Read"):
            with self.subTest(tools=tools), self.assertRaises(ValueError):
                self.engine.create({**self.spec, "review_tools": tools}, "bad-review-tools")
        identifier = self.create(review_tools=["Read", "Grep"])
        self.advance_to(identifier, "reviewing")
        self.assertEqual(self.job_requests()[1]["only_tools"], ["Grep", "Read"])


def review_runner_source():
    """Return the inert runner that edits a real worktree and reviews the candidate.

    It produces a genuine workflow round: one implementation job that writes a
    file, host checks over the retained candidate and a read-only reviewer that
    approves it. No model or network call is involved.
    """
    from test_coordinator_continuation import FAKE_STAGE_RUNNER
    return FAKE_STAGE_RUNNER.replace(
        "if 'mutate' in task:\n    pathlib.Path(a.workdir, 'changed.txt').write_text('isolated change')",
        "if 'Write' in a.only_tools.split(','):\n    pathlib.Path(a.workdir, 'app.py').write_text('value = 1\\n' if 'Fix only' in task else 'value = 0\\n')"
    ).replace("write('result.json',", r'''review_summary = 'Implementation complete'
if 'Write' not in a.only_tools.split(','):
    import re
    candidate_id = re.search(r'"candidate_id":"(candidate-[a-f0-9]+)"', task).group(1)
    fixed = pathlib.Path(a.workdir, 'app.py').read_text() == 'value = 1\n'
    bundle = json.JSONDecoder().raw_decode(task.split('Bundle reference: ')[-1])[0]
    review_summary = json.dumps({'coverage': {'manifest_sha256': bundle['sha256'], 'reviewed_file_ids': list(range(bundle['file_count']))}, 'candidate_id': candidate_id, 'verdict': 'approve' if fixed else 'request_changes',
        'findings': [] if fixed else [{'id': 'value', 'priority': 1, 'title': 'Wrong value', 'evidence': 'app.py:1 value must be one', 'location': {'path':'app.py','side':'new','line':1}}],
        'resolved_findings': [{'id': 'value', 'evidence': 'app.py:1 now sets value = 1'}] if fixed else []})
write('result.json',''').replace("'summary': 'fixture'", "'summary': review_summary")


class WorkflowIntegrationTests(unittest.TestCase):
    # Four real Git jobs, candidate verification and host checks can exceed 30s
    # on a busy host. Only result collection gets this allowance; workflow and
    # per-job execution budgets keep their existing values.
    COMPLETION_WAIT_SECONDS = 180

    def test_real_git_checks_runner_and_reopen_complete_two_rounds(self):
        import test_coordinator_jobs
        fixture = test_coordinator_jobs.CoordinatorJobsTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.git_repo()
        fixture.runner.write_text(review_runner_source())
        engine = workflows.WorkflowStore(fixture.store)
        spec = {"task": "Implement app.py with value equal to one", "workdir": str(fixture.workspace),
                "acceptance_criteria": "app.py contains value = 1", "checks": [{"id": "value-check", "kind": "cli",
                "argv": [sys.executable, "-c", "from pathlib import Path; assert Path('app.py').read_text() == 'value = 1\\n'"],
                "timeout_seconds": 5, "required": True}]}
        identifier = engine.create(spec, "real-workflow")["workflow_id"]
        deadline = time.monotonic() + self.COMPLETION_WAIT_SECONDS
        while time.monotonic() < deadline:
            # Reopen the workflow layer each transition to exercise durable data.
            engine = workflows.WorkflowStore(fixture.store)
            result = engine.advance(identifier)
            if result["state"] in workflows.TERMINAL:
                break
            time.sleep(.03)
        self.assertEqual(result["state"], "ready", result)
        self.assertEqual(result["jobs_used"], 4)
        self.assertEqual([item["checks_passed"] for item in result["history"]], [False, True])
        self.assertFalse(result["independently_accepted"])
        self.assertFalse((fixture.workspace / "app.py").exists())
        first = fixture.store.candidate(result["history"][0]["candidate_id"])
        last = fixture.store.candidate(result["history"][1]["candidate_id"])
        self.assertEqual(last["base_commit"], first["commit"])
        self.assertEqual(len((fixture.harness / "launches").read_text().splitlines()), 4)


class ReviewContractTests(unittest.TestCase):
    def report(self, **changes):
        return json.dumps({"candidate_id": "candidate-a", "verdict": "approve", "findings": [], "resolved_findings": [], **changes})

    def test_candidate_binding_and_missing_resolutions_fail(self):
        previous = [{"id": "bug", "title": "Bug"}]
        with self.assertRaises(ValueError):
            workflows.parse_review(self.report(candidate_id="wrong"), "candidate-a", [])
        with self.assertRaises(ValueError):
            workflows.parse_review(self.report(), "candidate-a", previous)
        value = workflows.parse_review(self.report(resolved_findings=[{"id": "bug", "evidence": "app.py:1 regression corrected"}]), "candidate-a", previous)
        self.assertEqual(value["verdict"], "approve")

    def test_malformed_duplicate_unbounded_and_unjustified_verdicts_fail(self):
        for summary in (self.report(verdict="request_changes"), self.report(extra=True), "x" * 1801,
                        '{"candidate_id":"candidate-a","candidate_id":"candidate-a"}',
                        self.report(findings=[{"id": "bug", "priority": True, "title": "Bug", "evidence": "file:1"}])):
            with self.subTest(summary=summary[:100]), self.assertRaises(ValueError):
                workflows.parse_review(summary, "candidate-a", [])


if __name__ == "__main__":
    unittest.main()
