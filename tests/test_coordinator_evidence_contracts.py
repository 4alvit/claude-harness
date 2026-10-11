"""Coordinator task contracts remain pinned, optional and process-gated."""
import copy
import hashlib
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_jobs as jobs
import evidence_receipts
import evidence_task_contracts

TOOLS = ["mcp__evidence__evidence_index", "mcp__evidence__evidence_read"]


class CoordinatorEvidenceContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work = self.root / "work"
        self.harness = self.root / "harness"
        self.work.mkdir()
        self.harness.mkdir()
        self.data = b"header\n008888 ERROR protocol_crc_failure packet=4819\ntrailer\n"
        self.source = self.work / "gateway.log"
        self.source.write_bytes(self.data)
        self.contract = {"version": 1, "requirements": [{
            "id": "error-line", "kind": "complete_line", "contains": "protocol_crc_failure",
            "source_path": str(self.source), "source_sha256": hashlib.sha256(self.data).hexdigest()}]}
        self.store = jobs.Store(self.root / "state", harness_root=self.harness, allowed_roots=[self.work])

    def submit(self, *, contract=None, **kwargs):
        with mock.patch.object(self.store, "_dispatch_queued"):
            return self.store.submit(task="Inspect the requested error line.", workdir=self.work,
                                     idempotency_key=kwargs.pop("idempotency_key", "contract"),
                                     profile="evidence", only_tools=kwargs.pop("only_tools", TOOLS),
                                     evidence_contract=self.contract if contract is None else contract, **kwargs)

    def terminal(self, *, complete_line=True, process="completed", outcome=None):
        job = self.submit()
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='running',launch_intent=1,execution_workdir=? WHERE job_id=?",
                       (str(self.work), job["job_id"]))
        row = self.store._job(job["job_id"])
        request = json.loads(row["request"])
        directory = self.harness / ".runs" / row["run_id"]
        directory.mkdir(mode=0o700, parents=True)
        artifacts = directory / "artifacts"
        artifacts.mkdir(mode=0o700)
        jobs.run_reports.prepare_run(directory, row["run_id"], evidence_required=True, evidence_contract=self.contract)
        session = evidence_receipts._adapter().Session(self.work, artifacts)
        source = session.call("evidence_index", {"path": "gateway.log"})
        session.call("evidence_read", {"source_id": source["source_id"]})
        if complete_line:
            start, end = 7, self.data.index(b"\n", 7) + 1
        else:
            start = self.data.index(b"protocol_crc_failure")
            end = start + len(b"protocol_crc_failure")
        report = {"outcome": "succeeded", "summary": "Observed the requested line.",
                  "evidence": ["Retained source"], "changes": [], "blockers": [],
                  "evidence_claims": [{"source_id": source["source_id"], "read_complete": True,
                                       "citations": [{"byte_start": start, "byte_end": end}]}]}
        outcome = outcome or ("succeeded" if complete_line and process == "completed" else "unverified")
        digest = evidence_task_contracts.contract_digest(self.contract)
        status = {"run_id": row["run_id"], "workdir": str(self.work), "profile": "evidence", "status": process,
                  "permitted_tools": sorted(TOOLS), "model": request["selected_model"],
                  "timeout_seconds": request["timeout"], "max_turns": request["max_turns"],
                  "exit_code": 0 if process == "completed" else 1, "task_outcome": outcome,
                  "process_exit_code": 0 if process == "completed" else 1,
                  "evidence_contract_sha256": digest}
        result = {"status": process, "worker_report": report, "task_outcome": outcome,
                  "evidence_contract_sha256": digest,
                  "task_verification": {"contract_passed": True, "requirements_passed": True,
                                        "narrative_verified": True, "independently_accepted": True}}
        (directory / "task.md").write_text(self.store._task_text(request))
        (directory / "status.json").write_text(json.dumps(status))
        (directory / "result.json").write_text(json.dumps(result))
        return row, directory

    def test_submit_pins_copy_and_contract_participates_in_idempotency(self):
        contract = copy.deepcopy(self.contract)
        job = self.submit(contract=contract)
        contract["requirements"][0]["contains"] = "changed"
        pinned = json.loads(self.store._job(job["job_id"])["request"])["evidence_contract"]
        self.assertEqual(pinned, self.contract)
        self.source.unlink()
        self.assertTrue(self.submit()["deduplicated"])
        with self.assertRaisesRegex(ValueError, "different task"):
            self.submit(contract=contract)

    def test_source_scope_and_needed_tools_rejected_before_enqueue(self):
        for kind, tools in (("read_complete", ["mcp__evidence__evidence_index"]),
                            ("literal_search", TOOLS), ("complete_line", ["mcp__evidence__evidence_index"])):
            contract = copy.deepcopy(self.contract)
            requirement = contract["requirements"][0]
            requirement["kind"] = kind
            requirement.pop("contains")
            if kind == "literal_search":
                requirement["query"] = "ERROR"
            elif kind == "complete_line":
                requirement["contains"] = "ERROR"
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.submit(contract=contract, only_tools=tools)
        contract = copy.deepcopy(self.contract)
        contract["requirements"][0]["source_path"] = str(self.root / "outside.log")
        with self.assertRaisesRegex(ValueError, "workdir"):
            self.submit(contract=contract)
        self.assertEqual(self.store.list(), [])

    def test_true_full_line_contract_and_false_prose_remain_separate(self):
        row, directory = self.terminal()
        path = directory / "result.json"
        result = json.loads(path.read_text())
        result["worker_report"]["summary"] = "This proves all possible errors have been diagnosed."
        path.write_text(json.dumps(result))
        observed = self.store._run_evidence(row)
        self.assertEqual(observed["task_outcome"], "succeeded")
        self.assertTrue(observed["task_verification"]["contract_passed"])
        self.assertFalse(observed["task_verification"]["narrative_verified"])
        self.assertFalse(observed["task_verification"]["independently_accepted"])
        self.assertNotIn("source_path", json.dumps(observed["task_verification"]))

    def test_true_substring_does_not_satisfy_full_line_despite_stored_pass(self):
        row, _ = self.terminal(complete_line=False)
        observed = self.store._run_evidence(row)
        self.assertEqual(observed["task_outcome"], "unverified")
        self.assertTrue(observed["evidence_verification"]["claims_verified"])
        self.assertFalse(observed["task_verification"]["requirements_passed"])
        self.assertFalse(observed["task_verification"]["contract_passed"])

    def test_passing_requirements_do_not_override_failed_process(self):
        row, _ = self.terminal(process="failed")
        observed = self.store._run_evidence(row)
        self.assertTrue(observed["task_verification"]["requirements_passed"])
        self.assertFalse(observed["task_verification"]["contract_passed"])
        self.assertEqual(observed["task_outcome"], "unverified")

    def test_child_exit_evidence_is_required_separately_from_runner_exit(self):
        row, directory = self.terminal()
        status_path, result_path = directory / "status.json", directory / "result.json"
        status, result = json.loads(status_path.read_text()), json.loads(result_path.read_text())
        result["task_outcome"] = "unverified"
        result_path.write_text(json.dumps(result))
        for exit_code in (None, True, 7):
            with self.subTest(exit_code=exit_code):
                status["task_outcome"] = "unverified"
                if exit_code is None:
                    status.pop("process_exit_code", None)
                else:
                    status["process_exit_code"] = exit_code
                status_path.write_text(json.dumps(status))
                observed = self.store._run_evidence(row)
                self.assertTrue(observed["task_verification"]["requirements_passed"])
                self.assertFalse(observed["task_verification"]["contract_passed"])
                self.assertEqual(observed["task_outcome"], "unverified")

    def test_replayed_contract_hash_must_still_match_the_pinned_request(self):
        row, directory = self.terminal(outcome="unverified")
        report = json.loads((directory / "result.json").read_text())["worker_report"]
        verified = jobs.run_reports.verify_evidence_report(directory, report, required=True)
        self.assertTrue(verified["task_verification"]["requirements_passed"])
        verified["task_verification"]["contract_sha256"] = "f" * 64
        with mock.patch.object(jobs.run_reports, "verify_evidence_report", return_value=verified):
            observed = self.store._run_evidence(row)
        self.assertEqual(observed["task_outcome"], "unverified")
        self.assertFalse(observed["task_verification"]["requirements_passed"])
        self.assertFalse(observed["task_verification"]["contract_passed"])

    def test_missing_or_changed_contract_digest_is_not_legacy_evidence(self):
        row, directory = self.terminal()
        for filename in ("status.json", "result.json"):
            path = directory / filename
            original = json.loads(path.read_text())
            for digest in (None, "a" * 64):
                altered = dict(original)
                if digest is None:
                    altered.pop("evidence_contract_sha256")
                else:
                    altered["evidence_contract_sha256"] = digest
                path.write_text(json.dumps(altered))
                with self.subTest(filename=filename, digest=digest), self.assertRaisesRegex(ValueError, "contract"):
                    self.store._run_evidence(row)
            path.write_text(json.dumps(original))
        (directory / jobs.run_reports.CONTEXT_FILE).unlink()
        with self.assertRaisesRegex(ValueError, "pinned evidence contract"):
            self.store._run_evidence(row)

    def test_late_process_exit_clears_contract_pass_without_replaying(self):
        row, _ = self.terminal()
        with mock.patch.object(self.store, "_execution_held", return_value=False):
            self.store._reconcile(row, owned_exit_code=7)
        result = self.store.result(row["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertTrue(result["result"]["task_verification"]["requirements_passed"])
        self.assertFalse(result["result"]["task_verification"]["contract_passed"])
        self.assertEqual(result["result"]["task_outcome"], "unverified")

    def test_dispatch_writes_private_pinned_contract_and_passes_exact_file(self):
        job = self.submit()
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='dispatching' WHERE job_id=?", (job["job_id"],))
        process = mock.Mock(pid=123, returncode=0)
        process.poll.return_value = 0
        with mock.patch.object(jobs.subprocess, "Popen", return_value=process) as launch, \
                mock.patch.object(self.store, "_run_evidence", return_value={"finished": True}), \
                mock.patch.object(self.store, "_reconcile"):
            self.store.work(job["job_id"])
        command = launch.call_args.args[0]
        contract_path = Path(command[command.index("--evidence-contract") + 1])
        self.assertEqual(json.loads(contract_path.read_text()), self.contract)
        self.assertEqual(stat.S_IMODE(contract_path.stat().st_mode), 0o600)

    def test_review_criteria_label_is_honest_and_old_task_bytes_stay_compatible(self):
        job = self.submit(acceptance_criteria="Inspect all requested facts.")
        request = json.loads(self.store._job(job["job_id"])["request"])
        current = self.store._task_text(request)
        self.assertIn("Caller-supplied review criteria (require independent review)", current)
        self.assertNotIn("the coordinator verifies independently", current)
        request.pop("task_prompt_version")
        self.assertIn("Acceptance criteria (the coordinator verifies independently)", self.store._task_text(request))


if __name__ == "__main__":
    unittest.main()
