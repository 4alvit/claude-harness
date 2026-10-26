"""Independent adversarial checks for frozen, report-only completion."""
import importlib.util
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import liveness_store
import harness_retry as retry
import report_completion as completion
import run_reports

SPEC = importlib.util.spec_from_file_location("completion_review_evidence", ROOT / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


class CompletionIndependentReviewTests(unittest.TestCase):
    def fixture(self, *, closed=True, read_bytes=None, text="Verified source only.\n"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        run_id, child_id, nonce = "20261021T100000Z-12345678", "20261021T100100Z-87654321", "a" * 32
        run = root / ".runs" / run_id
        run.mkdir(parents=True)
        work = root / "work"
        work.mkdir()
        (work / "source.txt").write_text(text)
        artifacts = run / "artifacts"
        artifacts.mkdir()
        session = evidence.Session(work, artifacts)
        source_id = session.call("evidence_index", {"path": "source.txt"})["source_id"]
        args = {"source_id": source_id}
        if read_bytes is not None:
            args["max_bytes"] = read_bytes
        session.call("evidence_read", args)
        model = "custom_fixture/model"
        status = {"run_id": run_id, "status": "timeout", "mode": "run", "profile": "evidence",
                  "finished_at": "2026-10-21T10:00:30Z", "process_exit_code": -15, "exit_code": 124,
                  "model": model, "permitted_tools": ["mcp__evidence__evidence_index", "mcp__evidence__evidence_read"]}
        result = {"run_id": run_id, "status": "timeout", "model": model, "worker_report": None,
                  "report_error": None, "task_outcome": "unverified",
                  "cleanup": {"owned_group_stopped": True, "leader_reaped": True}}
        for name, value in (("status.json", status), ("result.json", result)):
            (run / name).write_text(json.dumps(value))
        (run / "task.md").write_text("Read source.txt and report supported findings.")
        (run / "stdout.jsonl").write_text(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "PRIVATE_REASONING_MUST_NOT_BE_FORWARDED"},
            {"type": "text", "text": "UNVERIFIED_ASSISTANT_CLAIM_MUST_NOT_BE_EVIDENCE"}]}}) + "\n")
        liveness_store.prepare_run(run, run_id, nonce, model=model, root=root)
        activity = liveness_store.open_request_activity(run_id, nonce, "request-1", model=model, root=root)
        activity.write({"dispatch_observed": True, "terminal": True, "stage": "closed", "local_stream_closed": closed})
        liveness_store.seal_run(run_id, nonce, root=root)
        return root, run, run_id, child_id, nonce, source_id, status, result

    def child(self, fixture, directory, receipt, *, outcome="succeeded", closed=True):
        root, _, _, child_id, nonce, source_id, _, _ = fixture
        child = root / ".runs" / child_id
        child.mkdir(mode=0o700)
        report = {"outcome": outcome, "summary": "The frozen source contains a statement.",
                  "evidence": [json.dumps({"source_id": source_id, "byte_start": 0, "byte_end": 4})],
                  "changes": [], "blockers": [] if outcome == "succeeded" else ["Only partial source coverage."]}
        status = {"run_id": child_id, "status": "completed", "mode": "run", "report_only": True,
                  "profile": "evidence", "permitted_tools": [], "model": "custom_fixture/model",
                  "process_exit_code": 0, "exit_code": 0, "finished_at": "2026-10-21T10:01:30Z"}
        result = {"run_id": child_id, "status": "completed", "model": "custom_fixture/model",
                  "worker_report": report, "report_error": None, "task_outcome": outcome,
                  "cleanup": {"owned_group_stopped": True, "leader_reaped": True}}
        run_reports.prepare_run(child, child_id)
        run_reports.store_report(child, report)
        for name, value in (("status.json", status), ("result.json", result)):
            (child / name).write_text(json.dumps(value))
        (child / "task.md").write_bytes((directory / "task.md").read_bytes())
        (child / "stdout.jsonl").write_text(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__reporting__report_result", "id": "report", "input": report}]}}) + "\n")
        liveness_store.prepare_run(child, child_id, nonce, model="custom_fixture/model", root=root)
        activity = liveness_store.open_request_activity(child_id, nonce, "request-1", model="custom_fixture/model", root=root)
        activity.write({"dispatch_observed": True, "terminal": True, "stage": "closed", "local_stream_closed": closed})
        liveness_store.seal_run(child_id, nonce, root=root)
        return child, status, result

    def test_prompt_uses_admitted_source_and_never_assistant_text_or_reasoning(self):
        fixture = self.fixture()
        root, run, run_id, _, nonce, _, _, _ = fixture
        directory = root / "completion"
        receipt = completion.prepare(root, run_id, nonce, directory)
        task = (directory / "task.md").read_text()
        self.assertIn("Verified source only.", task)
        self.assertNotIn("PRIVATE_REASONING", task)
        self.assertNotIn("UNVERIFIED_ASSISTANT_CLAIM", task)
        # Mutable live bytes cannot replace the admitted frozen source.
        (root / "work/source.txt").write_text("MUTATED_LIVE_FILE_MUST_NOT_BE_EVIDENCE")
        snapshot = completion.recheck(root, nonce, directory, receipt)
        self.assertNotIn("MUTATED_LIVE_FILE", json.dumps(snapshot))
        self.assertEqual(snapshot["source_status"], "timeout")

    def test_terminal_unacknowledged_close_cannot_create_completion(self):
        root, _, run_id, _, nonce, *_ = self.fixture(closed=False)
        directory = root / "completion"
        with self.assertRaisesRegex(ValueError, "stream closure"):
            completion.prepare(root, run_id, nonce, directory)
        self.assertFalse(directory.exists())

    def test_explicit_unverified_source_cleanup_refuses_completion(self):
        for cleanup_complete in (False, None, "true"):
            with self.subTest(cleanup_complete=cleanup_complete):
                root, run, run_id, _, nonce, _, _, result = self.fixture()
                result["cleanup"]["cleanup_complete"] = cleanup_complete
                (run / "result.json").write_text(json.dumps(result))
                directory = root / "completion"
                with self.assertRaisesRegex(ValueError, "closed read-only evidence run"):
                    completion.prepare(root, run_id, nonce, directory)
                self.assertFalse(directory.exists())

    def test_explicit_unverified_child_cleanup_never_completes_report(self):
        for cleanup_complete in (False, None, "true"):
            with self.subTest(cleanup_complete=cleanup_complete):
                fixture = self.fixture()
                root, _, run_id, child_id, nonce, *_ = fixture
                directory = root / "completion"
                receipt = completion.prepare(root, run_id, nonce, directory)
                child, _, result = self.child(fixture, directory, receipt)
                result["cleanup"]["cleanup_complete"] = cleanup_complete
                (child / "result.json").write_text(json.dumps(result))
                recorded = completion.record(root, nonce, directory, receipt, child_id)
                self.assertTrue(recorded["report_received"])
                self.assertFalse(recorded["report_completed"])
                self.assertFalse(recorded["citation_verification"]["claims_verified"])
                self.assertFalse(recorded["independently_accepted"])

    def test_existing_report_and_mutated_retained_input_refuse_completion(self):
        root, run, run_id, _, nonce, *_ = self.fixture()
        directory = root / "completion"
        receipt = completion.prepare(root, run_id, nonce, directory)
        before = (run / "task.md").read_bytes()
        (run / "task.md").write_bytes(before + b" Changed scope.")
        with self.assertRaises(ValueError):
            completion.recheck(root, nonce, directory, receipt)
        (run / "task.md").write_bytes(before)
        (run / "worker-report.json").write_text("invalid but must not be replaced")
        with self.assertRaises(ValueError):
            completion.recheck(root, nonce, directory, receipt)

    def test_oversized_context_refuses_before_creating_intent(self):
        root, _, run_id, _, nonce, *_ = self.fixture(text="x" * 5000)
        directory = root / "completion"
        with self.assertRaisesRegex(ValueError, "no silent truncation"):
            completion.prepare(root, run_id, nonce, directory, context_bytes=4096)
        self.assertFalse(directory.exists())

    def test_partial_coverage_cannot_receive_verified_succeeded_citations(self):
        fixture = self.fixture(read_bytes=4)
        root, _, run_id, child_id, nonce, *_ = fixture
        directory = root / "completion"
        receipt = completion.prepare(root, run_id, nonce, directory)
        self.assertFalse(receipt["original_read_complete"])
        self.child(fixture, directory, receipt)
        recorded = completion.record(root, nonce, directory, receipt, child_id)
        self.assertFalse(recorded["citation_verification"]["claims_verified"])
        self.assertFalse(recorded["independently_accepted"])

    def test_exclusive_preparation_and_record_preserve_original_failure(self):
        fixture = self.fixture()
        root, run, run_id, child_id, nonce, *_ = fixture
        before = {name: (run / name).read_bytes() for name in ("status.json", "result.json", "task.md", "stdout.jsonl")}
        directory = root / "completion"
        receipt = completion.prepare(root, run_id, nonce, directory)
        with self.assertRaises(FileExistsError):
            completion.prepare(root, run_id, nonce, directory)
        self.child(fixture, directory, receipt)
        recorded = completion.record(root, nonce, directory, receipt, child_id)
        self.assertTrue(recorded["citation_verification"]["claims_verified"])
        self.assertFalse(recorded["independently_accepted"])
        self.assertEqual(recorded["original_status"], "timeout")
        with self.assertRaises(FileExistsError):
            completion.record(root, nonce, directory, receipt, child_id)
        self.assertEqual(before, {name: (run / name).read_bytes() for name in before})

    def test_inconsistent_or_failed_completion_cannot_be_promoted(self):
        for target, field, value in (
                ("status", "status", "failed"), ("status", "finished_at", None),
                ("status", "exit_code", 124), ("result", "model", "other/model"),
                ("result", "report_error", "INVALID_REPORT"),
                ("result", "cleanup", {"owned_group_stopped": False, "leader_reaped": False})):
            with self.subTest(target=target, field=field, value=value):
                fixture = self.fixture()
                root, _, run_id, child_id, nonce, *_ = fixture
                directory = root / "completion"
                receipt = completion.prepare(root, run_id, nonce, directory)
                child, status, result = self.child(fixture, directory, receipt)
                record = status if target == "status" else result
                record[field] = value
                (child / (target + ".json")).write_text(json.dumps(record))
                try:
                    recorded = completion.record(root, nonce, directory, receipt, child_id)
                except ValueError:
                    continue
                self.assertFalse(recorded["report_completed"])
                self.assertFalse(recorded["citation_verification"]["claims_verified"])

    def test_source_actual_unexpected_tool_and_report_error_refuse_preparation(self):
        for mode in ("unexpected_tool", "status_report_error", "result_model"):
            with self.subTest(mode=mode):
                root, run, run_id, _, nonce, _, status, result = self.fixture()
                if mode == "unexpected_tool":
                    event = {"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "name": "Write", "id": "unexpected", "input": {}}]}}
                    (run / "stdout.jsonl").write_text(json.dumps(event) + "\n")
                elif mode == "status_report_error":
                    status["report_error"] = "INVALID_REPORT"
                    (run / "status.json").write_text(json.dumps(status))
                else:
                    result["model"] = "other/model"
                    (run / "result.json").write_text(json.dumps(result))
                with self.assertRaises(ValueError):
                    completion.prepare(root, run_id, nonce, root / "completion")

    def test_completion_unacknowledged_close_never_counts_as_completed_report(self):
        fixture = self.fixture()
        root, _, run_id, child_id, nonce, *_ = fixture
        directory = root / "completion"
        receipt = completion.prepare(root, run_id, nonce, directory)
        self.child(fixture, directory, receipt, closed=False)
        recorded = completion.record(root, nonce, directory, receipt, child_id)
        self.assertFalse(recorded["report_completed"])
        self.assertFalse(recorded["citation_verification"]["claims_verified"])

    def test_ambiguous_nonfinite_or_boolean_citations_are_not_verified(self):
        for kind in ("duplicate", "nan", "boolean", "unknown_source", "extra_key"):
            with self.subTest(kind=kind):
                fixture = self.fixture()
                root, _, run_id, child_id, nonce, source_id, *_ = fixture
                directory = root / "completion"
                receipt = completion.prepare(root, run_id, nonce, directory)
                child, _, result = self.child(fixture, directory, receipt)
                citation = {"source_id": source_id, "byte_start": 0, "byte_end": 4}
                if kind == "duplicate":
                    value = '{"source_id":"' + source_id + '","byte_start":999999,"byte_start":0,"byte_end":4}'
                else:
                    if kind == "nan": citation["byte_start"] = float("nan")
                    elif kind == "boolean": citation["byte_start"] = False
                    elif kind == "unknown_source": citation["source_id"] = "0" * 64
                    else: citation["quote"] = "Veri"
                    value = json.dumps(citation)
                result["worker_report"]["evidence"] = [value]
                (child / "result.json").write_text(json.dumps(result))
                (child / "worker-report.json").unlink()
                run_reports.store_report(child, result["worker_report"])
                recorded = completion.record(root, nonce, directory, receipt, child_id)
                self.assertFalse(recorded["citation_verification"]["claims_verified"])

    def test_completion_reservation_is_one_shot_and_inside_shared_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            nonce, model = "c" * 32, "custom_fixture/model"
            binding = liveness_store.prepare_lineage("lineage", nonce, model,
                max_dispatches=5, input_tokens=1000, output_tokens=100,
                max_tool_calls=4, max_tool_output_bytes=10000, root=root, completion_reserve=True)
            for name in ("task", "report"):
                directory = root / ".runs" / name
                directory.mkdir(parents=True)
                liveness_store.prepare_run(directory, name, nonce, binding, model=model, root=root)
            for i in range(3):
                liveness_store.open_request_activity("task", nonce, f"request-{i}", model=model, root=root)
            with self.assertRaises(liveness_store.LivenessError):
                liveness_store.open_request_activity("task", nonce, "must-not-spend-report-reserve", model=model, root=root)
            # Claim must precede preparation of that run, so a prepared identity
            # cannot be smuggled into the one-shot role after dispatch.
            with self.assertRaises(liveness_store.LivenessError):
                liveness_store.claim_completion(binding, "report", root=root)
            liveness_store.claim_completion(binding, "completion", root=root)
            with self.assertRaises(liveness_store.LivenessError):
                liveness_store.claim_completion(binding, "replacement", root=root)
            directory = root / ".runs/completion"
            directory.mkdir()
            liveness_store.prepare_run(directory, "completion", nonce, binding, model=model, root=root)
            for i in range(2):
                liveness_store.open_request_activity("completion", nonce, f"request-{i}", model=model, root=root)
            with self.assertRaises(liveness_store.LivenessError):
                liveness_store.open_request_activity("completion", nonce, "third-report-request", model=model, root=root)
            budget = liveness_store.budget_snapshot(binding, root=root)
            self.assertEqual(budget["used"]["dispatches"], 5)
            self.assertEqual(budget["used"]["reserved_tokens"], 5500)

    def test_completion_must_match_stored_report_and_actual_zero_task_tool_scope(self):
        for mode in ("report_mismatch", "unexpected_child_tool"):
            with self.subTest(mode=mode):
                fixture = self.fixture()
                root, _, run_id, child_id, nonce, *_ = fixture
                directory = root / "completion"
                receipt = completion.prepare(root, run_id, nonce, directory)
                child, _, result = self.child(fixture, directory, receipt)
                if mode == "report_mismatch":
                    result["worker_report"]["summary"] = "A different unbound result."
                    (child / "result.json").write_text(json.dumps(result))
                else:
                    event = {"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "name": "mcp__evidence__evidence_read", "id": "unexpected", "input": {}}]}}
                    (child / "stdout.jsonl").write_text(json.dumps(event) + "\n")
                with self.assertRaises(ValueError):
                    completion.record(root, nonce, directory, receipt, child_id)

    def test_controller_never_relaunches_after_expiry_mutation_or_ambiguous_completion(self):
        for scenario in ("expired_after_recheck", "monotonic_expired_wall_rollback", "source_mutation", "ambiguous_launch"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                work = root / "work"
                work.mkdir()
                (work / "source.txt").write_text("A small frozen source.\n")
                task = root / "task.md"
                task.write_text("Review source.txt without executing it.")
                selection = {"fcc_model": "custom_fixture/model", "temporary_runtime": {
                    "lease_id": "a" * 32, "effective_cutoff": "2099-10-22T23:58:00Z"}}
                commands, shifts = [], {"wall": 0, "monotonic": 0}
                wall, monotonic = retry.time.time, retry.time.monotonic
                original_prepare, original_recheck = completion.prepare, completion.recheck

                def launch(command, **_options):
                    commands.append(command)
                    if len(commands) > 1:
                        raise OSError("Synthetic ambiguous completion launch")
                    run_id = command[command.index("--run-id") + 1]
                    binding = json.loads(Path(command[command.index("--liveness-binding-file") + 1]).read_text())
                    run = root / ".runs" / run_id
                    run.mkdir(parents=True, mode=0o700)
                    liveness_store.prepare_run(run, run_id, binding["nonce"], binding["controller_binding"], root=root)
                    request = liveness_store.open_request_activity(run_id, binding["nonce"], "request", root=root)
                    request.write({"terminal": True, "stage": "closed", "local_stream_closed": True})
                    artifacts = run / "artifacts"
                    artifacts.mkdir()
                    session = evidence.Session(work, artifacts)
                    source_id = session.call("evidence_index", {"path": "source.txt"})["source_id"]
                    session.call("evidence_read", {"source_id": source_id})
                    liveness_store.seal_run(run_id, binding["nonce"], root=root)
                    status = {"run_id": run_id, "status": "timeout", "mode": "run", "model": selection["fcc_model"],
                              "profile": "evidence", "permitted_tools": list(retry.EVIDENCE), "exit_code": 124,
                              "process_exit_code": -15, "finished_at": "2026-10-21T10:00:30Z"}
                    result = {**status, "worker_report": None, "report_error": None,
                              "cleanup": {"owned_group_stopped": True}, "liveness": {"timeout_reason": "output_idle_timeout"}}
                    for name, value in (("status.json", status), ("result.json", result)):
                        retry.write(run / name, value)
                    (run / "task.md").write_bytes(task.read_bytes())
                    (run / "stdout.jsonl").write_text("")
                    process = mock.Mock(pid=12345, returncode=124)
                    process.wait.return_value = 124
                    return process

                def prepare(*args, **kwargs):
                    receipt = original_prepare(*args, **kwargs)
                    if scenario == "source_mutation":
                        source_run = root / ".runs" / receipt["source_run_id"]
                        (source_run / "task.md").write_text("Changed original task after snapshot.")
                    return receipt

                def recheck(*args, **kwargs):
                    snapshot = original_recheck(*args, **kwargs)
                    if scenario in {"expired_after_recheck", "monotonic_expired_wall_rollback"}:
                        shifts["monotonic"] = 1000
                        shifts["wall"] = 1000 if scenario == "expired_after_recheck" else -1000
                    return snapshot

                argv = ["--task-file", str(task), "--workdir", str(work), "--model", "temporary:fixture",
                        "--first-output-timeout", "30", "--idle-output-timeout", "30", "--max-retries", "1",
                        "--timeout", "180", "--report-reserve-timeout", "60", "--retry-id", "review"]
                with mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
                     mock.patch.object(retry.model_policy, "select_model", return_value=selection), \
                     mock.patch.object(retry.model_policy.temporary, "verify_binding", return_value={"context_length": 131072, "max_completion_tokens": 8192}), \
                     mock.patch.object(retry.subprocess, "Popen", side_effect=launch), \
                     mock.patch.object(completion, "prepare", side_effect=prepare), \
                     mock.patch.object(completion, "recheck", side_effect=recheck), \
                     mock.patch.object(retry.time, "time", side_effect=lambda: wall() + shifts["wall"]), \
                     mock.patch.object(retry.time, "monotonic", side_effect=lambda: monotonic() + shifts["monotonic"]), \
                     redirect_stdout(io.StringIO()):
                    if scenario == "ambiguous_launch":
                        with self.assertRaisesRegex(OSError, "ambiguous"):
                            retry.main(argv, root=root)
                    elif scenario == "source_mutation":
                        with self.assertRaises(ValueError):
                            retry.main(argv, root=root)
                    else:
                        self.assertEqual(retry.main(argv, root=root), 2)
                    with self.assertRaises(FileExistsError):
                        retry.main(argv, root=root)
                self.assertEqual(len(commands), 2 if scenario == "ambiguous_launch" else 1)
                state = retry.read(root / ".state/retries/review/controller.json")
                self.assertNotIn(state["state"], {"completed", "reported"})
                if scenario == "ambiguous_launch":
                    self.assertTrue((root / ".state/retries/review/completion/intent.json").is_file())
                if scenario in {"expired_after_recheck", "monotonic_expired_wall_rollback"}:
                    self.assertEqual(state["stop_reason"], "completion_deadline")


if __name__ == "__main__":
    unittest.main()
