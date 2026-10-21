"""Conserved completion admission and a representative 25 KiB source review."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import harness_retry as retry
import liveness_store as store
import run_reports

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("completion_fixture_evidence", ROOT / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


class CompletionBudgetTests(unittest.TestCase):
    def test_two_dispatches_and_final_run_slot_are_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            binding = store.prepare_lineage("lineage", "a" * 32, "custom_fixture/model",
                max_dispatches=4, input_tokens=1000, output_tokens=100, max_tool_calls=5,
                max_tool_output_bytes=65536, root=root, completion_reserve=True)
            def prepare(name):
                run = root / ".runs" / name
                run.mkdir(parents=True, mode=0o700)
                store.prepare_run(run, name, "a" * 32, binding, root=root)
            prepare("task")
            for i in range(2):
                store.open_request_activity("task", "a" * 32, "task-" + str(i), root=root)
            with self.assertRaisesRegex(ValueError, "reserved for report"):
                store.open_request_activity("task", "a" * 32, "not-permitted", root=root)
            prepare("task2")
            prepare("task3")
            with self.assertRaisesRegex(ValueError, "Final run slot"):
                prepare("task4")
            store.claim_completion(binding, "completion", root=root)
            with self.assertRaisesRegex(ValueError, "already claimed"):
                store.claim_completion(binding, "completion", root=root)
            prepare("completion")
            for i in range(2):
                store.open_request_activity("completion", "a" * 32, "report-" + str(i), root=root)
            with self.assertRaises(ValueError):
                store.open_request_activity("completion", "a" * 32, "report-3", root=root)
            budget = store.budget_snapshot(binding, root=root)
            self.assertEqual(budget["used"]["dispatches"], 4)
            self.assertEqual(budget["completion"]["used_dispatches"], 2)
            self.assertEqual(budget["used"]["reserved_tokens"], 4400)

    def test_completion_itself_cannot_exceed_two_requests_when_total_has_room(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            binding = store.prepare_lineage("lineage", "a" * 32, "custom_fixture/model",
                max_dispatches=20, input_tokens=1000, output_tokens=100, max_tool_calls=5,
                max_tool_output_bytes=65536, root=root, completion_reserve=True)
            store.claim_completion(binding, "completion", root=root)
            run = root / ".runs/completion"
            run.mkdir(parents=True)
            store.prepare_run(run, "completion", "a" * 32, binding, root=root)
            for i in range(2):
                store.open_request_activity("completion", "a" * 32, str(i), root=root)
            with self.assertRaisesRegex(ValueError, "Completion inference"):
                store.open_request_activity("completion", "a" * 32, "third", root=root)

    def test_controller_preserves_failed_source_and_synthesizes_without_reread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "source"
            source.mkdir()
            (source / "module.py").write_text("value = 1\n" * 2600)
            task = root / "task.md"
            task.write_text("Review module.py. Cite any observed flaw and explain limits.")
            selection = {"fcc_model": "custom_fixture/model", "temporary_runtime": {
                "lease_id": "a" * 32, "effective_cutoff": "2099-10-22T23:58:00Z"}}
            commands, original_bytes = [], {}
            def launch(command, **options):
                commands.append(command)
                run_id = command[command.index("--run-id") + 1]
                binding = json.loads(Path(command[command.index("--liveness-binding-file") + 1]).read_text())
                run = root / ".runs" / run_id
                run.mkdir(parents=True, mode=0o700)
                store.prepare_run(run, run_id, binding["nonce"], binding["controller_binding"], root=root)
                request = store.open_request_activity(run_id, binding["nonce"], "first", root=root)
                request.write({"stage": "closed", "terminal": True, "local_stream_closed": True})
                completion = "--report-only" in command
                report = None
                if not completion:
                    artifacts = run / "artifacts"
                    artifacts.mkdir()
                    session = evidence.Session(source, artifacts)
                    index = session.call("evidence_index", {"path": "module.py"})
                    offset = 0
                    while offset is not None:
                        page = session.call("evidence_read", {"source_id": index["source_id"], "offset": offset, "max_bytes": 8192})
                        offset = page["next_offset"]
                    launch.source_id = index["source_id"]
                    transcript = {"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "name": "mcp__evidence__evidence_read"},
                        {"type": "thinking", "thinking": "PRIVATE_REASONING"}]}}
                    (run / "stdout.jsonl").write_text(json.dumps(transcript) + "\n")
                else:
                    self.assertNotIn("--only-tools", command)
                    self.assertEqual(command[command.index("--max-turns") + 1], "3")
                    self.assertEqual(command[command.index("--profile") + 1], "evidence")
                    report = {"outcome": "succeeded", "summary": "Repeated assignments were observed; no runtime checks were made.",
                              "evidence": [json.dumps({"source_id": launch.source_id, "byte_start": 0, "byte_end": 10})],
                              "changes": [], "blockers": []}
                    run_reports.prepare_run(run, run_id)
                    run_reports.store_report(run, report)
                    self.assertNotIn("PRIVATE_REASONING", Path(command[command.index("--task-file") + 1]).read_text())
                    (run / "stdout.jsonl").write_text("")
                store.seal_run(run_id, binding["nonce"], root=root)
                status = {"run_id": run_id, "status": "completed" if completion else "timeout",
                    "mode": "run", "model": selection["fcc_model"], "profile": "evidence", "report_only": completion,
                    "permitted_tools": [] if completion else list(retry.EVIDENCE),
                    "finished_at": "2026-10-21T00:00:01Z", "process_exit_code": 0 if completion else -15,
                    "exit_code": 0 if completion else 124}
                result = {**status, "worker_report": report, "report_error": None,
                    "cleanup": {"owned_group_stopped": True}, "liveness": {"timeout_reason": "wall_clock"}}
                for name, value in (("status.json", status), ("result.json", result)):
                    retry.write(run / name, value)
                (run / "task.md").write_bytes(Path(command[command.index("--task-file") + 1]).read_bytes())
                if not completion:
                    original_bytes.update({run / name: (run / name).read_bytes() for name in
                                          ("status.json", "result.json", "task.md", "stdout.jsonl")})
                process = mock.Mock(pid=12345, returncode=0 if completion else 124)
                process.wait.return_value = process.returncode
                return process
            args = ["--task-file", str(task), "--workdir", str(source), "--model", "temporary:fixture",
                    "--first-output-timeout", "30", "--idle-output-timeout", "30", "--max-retries", "2",
                    "--timeout", "180", "--report-reserve-timeout", "60", "--retry-id", "fixture"]
            with mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
                 mock.patch.object(retry.model_policy, "select_model", return_value=selection), \
                 mock.patch.object(retry.model_policy.temporary, "verify_binding", return_value={"context_length":131072,"max_completion_tokens":8192}), \
                 mock.patch.object(retry.subprocess, "Popen", side_effect=launch), redirect_stdout(io.StringIO()):
                self.assertEqual(retry.main(args, root=root), 2)  # Original failure remains non-success.
                with self.assertRaises(FileExistsError):
                    retry.main(args, root=root)
            self.assertEqual(len(commands), 2)
            self.assertLess(float(commands[0][commands[0].index("--timeout") + 1]), 106)
            self.assertEqual(commands[0][commands[0].index("--liveness-binding-file") + 1],
                             commands[1][commands[1].index("--liveness-binding-file") + 1])
            state = retry.read(root / ".state/retries/fixture/controller.json")
            self.assertEqual(state["state"], "reported")
            self.assertTrue(state["completion"]["receipt"]["citation_verification"]["claims_verified"])
            self.assertFalse(state["completion"]["receipt"]["independently_accepted"])
            self.assertEqual(original_bytes, {path:path.read_bytes() for path in original_bytes})


if __name__ == "__main__":
    unittest.main()
