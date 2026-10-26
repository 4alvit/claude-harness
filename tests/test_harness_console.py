"""Content-free console projection, containment, budgets and cancellation."""
import io
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest import mock

import harness_console as console
import evidence_receipts

_evidence_spec = importlib.util.spec_from_file_location(
    "console_evidence_test", Path(__file__).resolve().parents[1] / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(_evidence_spec)
_evidence_spec.loader.exec_module(evidence)


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.retry_id = "test-retry"
        self.run_id = "20261021T123000Z-1234abcd"

    def save(self, parts, value):
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        return path

    def controller(self, **extra):
        return self.save((".state", "retries", self.retry_id, "controller.json"), {
            "retry_id": self.retry_id, "state": "running", "model": "custom_fixture/minimax-m3.1-flash",
            "started_at": 1000, "deadline": 2200, "max_retries": 2,
            "attempts": [{"run_id": self.run_id, "deadline": 1300}], **extra})

    def status(self, **extra):
        return self.save((".runs", self.run_id, "status.json"), {
            "run_id": self.run_id, "status": "running", "model": "custom_fixture/minimax-m3.1-flash",
            "started_at": "2026-10-21T12:30:00Z", "timeout_seconds": 300, **extra})

    def activity(self, **extra):
        return self.save((".runs", self.run_id, "liveness.json"), {
            "run_id": self.run_id, "nonce": "NEVER_PRINT_NONCE", "requests": [{
                "terminal": False, "first_output_monotonic": None,
                "text_events": 0, "thinking_events": 0, "tool_events": 0, **extra}]})

    def view(self, **options):
        return console.snapshot(self.root, "retry", self.retry_id, now=1060, **options)

    def test_project_waiting_thinking_text_and_tool_activity(self):
        self.controller()
        self.status()
        self.activity()
        waiting = self.view()
        self.assertEqual(waiting["phase"], "waiting for provider")
        self.assertEqual((waiting["elapsed"], waiting["remaining"], waiting["attempt_remaining"]), (60, 1140, 240))
        self.activity(first_output_monotonic=5, thinking_events=3)
        thinking = self.view(previous=waiting)
        self.assertIn("thinking", thinking["phase"])
        self.activity(first_output_monotonic=5, thinking_events=3, text_events=1)
        text = self.view(previous=thinking)
        self.assertEqual(text["phase"], "text activity (not task completion)")
        self.activity(first_output_monotonic=5, thinking_events=3, text_events=1, tool_events=1)
        tools = self.view(previous=text)
        self.assertEqual(tools["phase"], "tool activity")
        self.assertIn("no final report yet", console.render(tools))

    def test_missing_telemetry_never_claims_preflight_or_zero_activity(self):
        for backend, model in (("fcc", "ollama/harness-qwen3.8:27b-q4km-64k"),
                               ("claude-native", "sonnet")):
            with self.subTest(backend=backend):
                self.status(backend=backend, model=model)
                value = console.snapshot(self.root, "run", self.run_id)
                self.assertEqual(value["phase"], "running; activity telemetry unavailable")
                self.assertFalse(value["telemetry_available"])
                for key in ("counts", "requests", "active_requests"):
                    self.assertIsNone(value[key])
                rendered = console.render(value)
                self.assertIn("Activity: unavailable", rendered)
                self.assertNotIn("preflight", rendered)
                self.assertNotIn("0 requests", rendered)
                self.assertNotIn("0 events", rendered)

    def test_telemetry_appears_and_disappears_without_stale_counts(self):
        self.status()
        absent = console.snapshot(self.root, "run", self.run_id)
        self.activity(first_output_monotonic=5, tool_events=3)
        present = console.snapshot(self.root, "run", self.run_id, previous=absent)
        self.assertTrue(present["telemetry_available"])
        self.assertEqual(present["phase"], "tool activity")
        self.assertIn("tools 3 events", console.render(present))
        (self.root / ".runs" / self.run_id / "liveness.json").unlink()
        missing = console.snapshot(self.root, "run", self.run_id, previous=present)
        self.assertEqual(missing["phase"], "running; activity telemetry unavailable")
        self.assertIsNone(missing["counts"])
        self.assertNotIn("tools 3 events", console.render(missing))
        self.status(status="completed")
        finished = console.snapshot(self.root, "run", self.run_id, previous=missing)
        self.assertEqual(finished["phase"], "finished")
        self.assertIn("Activity: unavailable", console.render(finished))

    def test_present_empty_telemetry_retains_observed_zero_counts(self):
        self.status()
        self.save((".runs", self.run_id, "liveness.json"), {
            "run_id": self.run_id, "requests": []})
        value = console.snapshot(self.root, "run", self.run_id)
        self.assertTrue(value["telemetry_available"])
        self.assertEqual(value["phase"], "waiting for request")
        self.assertEqual(value["requests"], 0)
        self.assertIn("Activity: 0 requests", console.render(value))

    def test_cancelling_controller_stays_watchable_with_cleanup_pending(self):
        self.controller(state="cancelling")
        self.status()
        value = self.view()
        self.assertEqual(value["state"], "cancelling")
        self.assertFalse(value["terminal"])
        self.assertIn("cleanup pending", value["phase"])
        output = io.StringIO()
        self.assertEqual(console.main(["watch", "--retry", self.retry_id, "--once"],
                                      root=self.root, stream=output), 0)
        self.assertIn("cleanup pending", output.getvalue())

    def test_closing_controller_is_pending_and_changed_receipts_reason_is_visible(self):
        self.controller(state="closing")
        value = self.view()
        self.assertEqual(value["state"], "closing")
        self.assertFalse(value["terminal"])
        self.assertIn("local stream closure pending", value["phase"])
        self.controller(state="stopped", stop_reason="attempt_receipts_changed")
        value = self.view()
        self.assertEqual(value["reason"], "attempt_receipts_changed")
        self.assertIn("attempt_receipts_changed", console.render(value))

    def test_terminal_stream_requires_positive_local_closure_receipt(self):
        self.controller()
        self.status()
        for fields, closed in (({}, False), ({"local_stream_closed": False}, False),
                               ({"local_stream_closed": True, "close_error": True}, False),
                               ({"local_stream_closed": "true", "close_error": False}, False),
                               ({"local_stream_closed": True, "close_error": False}, True)):
            with self.subTest(fields=fields):
                self.activity(terminal=True, **fields)
                phase = self.view()["phase"]
                self.assertEqual("local streams closed" in phase, closed)
                self.assertEqual("closure unverified" in phase, not closed)
        # One unresolved stream keeps aggregate closure unverified.
        self.save((".runs", self.run_id, "liveness.json"), {
            "run_id": self.run_id, "requests": [
                {"terminal": True, "local_stream_closed": True, "close_error": False},
                {"terminal": True, "local_stream_closed": False, "close_error": False}]})
        self.assertIn("closure unverified", self.view()["phase"])

    def test_backoff_and_completed_report_are_not_acceptance(self):
        self.controller(state="backoff", next_retry_at=1064)
        self.status()
        view = self.view()
        self.assertEqual(view["backoff_remaining"], 4)
        self.assertIn("backoff", view["phase"])
        self.controller(state="completed", finished_at=1055)
        self.status(status="completed", task_outcome="succeeded", report_source="reporting-tool",
                    independently_accepted=True, reason="SECRET_RESULT")
        view = self.view()
        self.assertTrue(view["terminal"])
        self.assertFalse(view["independently_accepted"])
        self.assertEqual(view["elapsed"], 55)
        self.assertIn("worker-report.json", console.render(view))
        self.assertIn("independent acceptance: not established", console.render(view))
        self.assertNotIn("SECRET_RESULT", console.render(view))

    def test_completion_unavailable_has_safe_actionable_reason(self):
        self.controller(completion={"state": "unavailable", "reason": "context_budget_exceeded"})
        self.assertIn("exceeds the report context budget", console.render(self.view()))
        self.controller(completion={"state": "unavailable", "reason": "SECRET_PROVIDER_MESSAGE"})
        rendered = console.render(self.view())
        self.assertIn("see retained receipt", rendered)
        self.assertNotIn("SECRET_PROVIDER_MESSAGE", rendered)

    def test_missing_completion_result_reports_finalization_and_existing_diagnostics(self):
        self.controller(state="uncertain", stop_reason="TimeoutExpired", attempts=[{
            "run_id": self.run_id, "kind": "report_completion", "state": "started"}])
        self.status()
        log = self.root / ".state/retries" / self.retry_id / "completion/launcher.log"
        log.parent.mkdir()
        log.write_text("SECRET_PROVIDER_OUTPUT")
        controller_log = self.root / ".state/console" / self.retry_id / "controller.log"
        controller_log.parent.mkdir(parents=True)
        controller_log.write_text("SECRET_CONTROLLER_OUTPUT")
        value = self.view()
        rendered = console.render(value)
        self.assertIsNone(value["result_path"])
        self.assertNotIn("Result:", rendered)
        self.assertIn("Final result is missing", rendered)
        self.assertIn("finalization is unverified", rendered)
        self.assertIn("A controller subprocess exceeded its deadline; inspect retained logs.", rendered)
        self.assertNotIn("wait for runner finalization exceeded", rendered)
        self.assertIn(str(self.root / ".runs" / self.run_id / "status.json"), rendered)
        self.assertIn(str(log), rendered)
        self.assertIn(str(controller_log), rendered)
        self.assertNotIn("SECRET_", rendered)

    def test_result_link_requires_matching_terminal_record(self):
        self.controller(state="stopped")
        self.status(status="timeout")
        path = self.save((".runs", self.run_id, "result.json"), {
            "run_id": self.run_id, "status": "timeout", "response": "SECRET_RESPONSE"})
        self.assertEqual(self.view()["result_path"], str(path))
        self.assertNotIn("SECRET_RESPONSE", console.render(self.view()))
        for raw in ('{"incomplete":', '[]', json.dumps({"run_id": "another", "status": "timeout"}),
                    json.dumps({"run_id": self.run_id, "status": "running"}),
                    json.dumps({"run_id": self.run_id, "status": "completed"})):
            with self.subTest(raw=raw):
                path.write_text(raw)
                value = self.view()
                self.assertIsNone(value["result_path"])
                self.assertIn("Final result is invalid or unavailable", console.render(value))

    def test_unsafe_result_and_diagnostic_paths_are_not_advertised(self):
        self.controller(state="uncertain")
        self.status()
        outside = self.root / "private-secret"
        outside.write_text("SECRET_CONTENT")
        (self.root / ".runs" / self.run_id / "result.json").symlink_to(outside)
        (self.root / ".state/retries" / self.retry_id / "attempt-1.log").symlink_to(outside)
        value = self.view()
        rendered = console.render(value)
        self.assertIsNone(value["result_path"])
        self.assertNotIn("attempt-1.log", rendered)
        self.assertNotIn("private-secret", rendered)
        self.assertNotIn("SECRET_CONTENT", rendered)

    def test_legacy_native_result_uses_same_directory_terminal_status_identity(self):
        self.status(status="completed", backend="claude-native")
        path = self.save((".runs", self.run_id, "result.json"), {
            "status": "completed", "worker_report": {"summary": "SECRET_LEGACY_REPORT"}})
        value = console.snapshot(self.root, "run", self.run_id)
        self.assertEqual(value["result_path"], str(path))
        self.assertNotIn("SECRET_LEGACY_REPORT", console.render(value))
        for extra in ({"run_id": "other"}, {"run_id": None}, {"model": "other-model"}):
            self.save((".runs", self.run_id, "result.json"), {"status": "completed", **extra})
            self.assertIsNone(console.snapshot(self.root, "run", self.run_id)["result_path"])
        self.save((".runs", self.run_id, "result.json"), {"status": "completed"})
        self.status(status="running")
        self.assertIsNone(console.snapshot(self.root, "run", self.run_id)["result_path"])

    def test_completion_finalization_reasons_remain_precise_and_unverified(self):
        for reason, explanation in (
            ("completion_runner_closure_deadline", "reserved shutdown time"),
            ("completion_finalization_unverified", "final receipts could not be verified")):
            with self.subTest(reason=reason):
                self.controller(state="uncertain", stop_reason=reason)
                value = self.view()
                rendered = console.render(value)
                self.assertIn("Stop reason: " + reason, rendered)
                self.assertIn(explanation, rendered)
                self.assertIn("finalization or closure unverified", value["phase"])
                self.assertFalse(value["independently_accepted"])

    def test_retry_and_report_transition_reasons_are_visible_without_private_prose(self):
        self.status()
        self.controller(state="backoff", next_retry_at=1064, attempts=[{
            "run_id": self.run_id, "deadline": 1050, "retry_reason": "output_idle_timeout"}])
        rendered = console.render(self.view())
        self.assertIn("Next attempt in: 0m 04s", rendered)
        self.assertIn("Retry reason: output_idle_timeout", rendered)
        child = "20261021T123100Z-abcdef12"
        self.controller(state="reporting", last_timeout_reason="output_idle_timeout", attempts=[
            {"run_id": self.run_id, "timeout_reason": "wall_clock", "retry_reason": "wall_clock",
             "private_reason": "CANARY_ORIGINAL_REASON"},
            {"run_id": child, "parent_run_id": self.run_id, "kind": "report_completion", "deadline": 1150}])
        rendered = console.render(self.view())
        self.assertIn("Original attempt reason: wall_clock", rendered)
        self.assertNotIn("output_idle_timeout", rendered)
        self.assertNotIn("CANARY", rendered)
        # Neither an unrecognized reason nor a missing parent permits raw
        # provider prose or a stale timeout to be displayed as the cause.
        for parent_id in (self.run_id, "missing-parent"):
            self.controller(state="reporting", last_timeout_reason="output_idle_timeout", attempts=[
                {"run_id": self.run_id, "timeout_reason": "CANARY_PROVIDER_REASON"},
                {"run_id": child, "parent_run_id": parent_id, "kind": "report_completion"}])
            rendered = console.render(self.view())
            self.assertIn("Original attempt reason: see retained receipt", rendered)
            self.assertNotIn("CANARY", rendered)
            self.assertNotIn("output_idle_timeout", rendered)
        self.controller(state="backoff", attempts=[{
            "run_id": self.run_id, "retry_reason": "CANARY_PROVIDER_REASON"}])
        rendered = console.render(self.view())
        self.assertIn("Retry reason: see retained receipt", rendered)
        self.assertNotIn("CANARY", rendered)

    def test_no_private_bodies_or_metadata_leak(self):
        self.controller(source={"PRIVATE_FILENAME": "SECRET_HASH"}, task="SECRET_TASK",
                        stop_reason="SECRET_REASON", model="https://user:password@bad.example/key")
        self.status(task_outcome="SECRET_OUTCOME", report_error="SECRET_ERROR")
        self.activity(thinking="SECRET_THINKING", arguments="SECRET_ARGS")
        # Transcript/task/result bodies are never read; an unsafe report receipt
        # is rejected without reading its target or displaying any of its text.
        for name in ("stdout.jsonl", "worker-report.json", "task.md", "result.json"):
            (self.root / ".runs" / self.run_id / name).symlink_to("/unreadable-private")
        rendered = console.render(self.view())
        for secret in ("SECRET", "NEVER_PRINT", "password", "PRIVATE", "bad.example"):
            self.assertNotIn(secret, rendered)
        self.assertIn("Model: unavailable", rendered)
        self.assertIn("Report: invalid", rendered)

    def test_live_report_receipt_is_distinct_from_runner_validation(self):
        self.controller()
        self.status()
        self.save((".runs", self.run_id, "worker-report.json"), {
            "schema_version": 1, "run_id": self.run_id, "nonce": "SECRET_NONCE",
            "report": {"outcome": "succeeded", "summary": "SECRET_SUMMARY"}})
        value = self.view()
        self.assertEqual(value["report"], "present; validation pending")
        self.assertEqual(value["outcome"], "succeeded")
        self.assertFalse(value["terminal"])
        self.assertFalse(value["independently_accepted"])
        self.assertNotIn("SECRET", console.render(value))
        path = self.root / ".runs" / self.run_id / "worker-report.json"
        path.write_text('{"incomplete":')
        self.assertEqual(self.view()["report"], "invalid or incomplete receipt")

    def test_all_runner_terminal_states_are_observable_without_liveness(self):
        for state in ("completed", "failed", "blocked", "invalid_output", "timeout", "interrupted", "cancelled", "interactive_closed"):
            with self.subTest(state=state):
                self.status(status=state, liveness={"timeout_reason": "output_idle_timeout"})
                value = console.snapshot(self.root, "run", self.run_id)
                self.assertTrue(value["terminal"])
                self.assertEqual(value["state"], state)
                self.assertEqual(value["reason"], "output_idle_timeout")
                self.assertEqual(console.main(["watch", "--run", self.run_id], root=self.root, stream=io.StringIO()), 0)

    def test_terminal_control_and_model_injection_are_not_rendered(self):
        self.controller(model="ok\x1b[2J\rOVERWRITE\u202e", stop_reason="\x1b]52;c;clipboard\x07")
        value = self.view()
        rendered = console.render(value)
        self.assertNotIn("\x1b", rendered)
        self.assertNotIn("\r", rendered)
        self.assertNotIn("\u202e", rendered)
        self.assertEqual(console.terminal_text("a\nb\t\x7f"), "a?b??")

    def test_ids_and_symlink_components_cannot_escape(self):
        for identity in ("../private", "/tmp/private", ".", "..", "a/b", "a\n"):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                console.snapshot(self.root, "retry", identity)
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / ".runs").symlink_to(outside)
        with self.assertRaises(OSError):
            console.snapshot(self.root, "run", self.run_id)

    def test_bounded_records_reject_fifo_nonobject_oversize_and_bad_identity(self):
        self.status(run_id="different")
        with self.assertRaises(ValueError):
            console.snapshot(self.root, "run", self.run_id)
        path = self.root / "fixture.json"
        for raw in ("[]", "{\"x\":NaN}", "x" * 33):
            path.write_text(raw)
            with self.assertRaises(ValueError):
                console.read_record(self.root, ("fixture.json",), limit=32)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(ValueError):
            console.read_record(self.root, ("fixture.json",))

    def test_missing_watch_id_exits_without_spawning(self):
        with mock.patch.object(console.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(ValueError, "No retained"):
                console.main(["watch", "--run", self.run_id, "--once"], root=self.root, stream=io.StringIO())
            launch.assert_not_called()

    def retained_evidence(self):
        status = self.status(status="timeout")
        work = self.root / "PRIVATE_SOURCE_PATH"
        work.mkdir()
        (work / "private.txt").write_text("PRIVATE_EVIDENCE_CONTENT\n")
        artifacts = status.parent / "artifacts"
        artifacts.mkdir(mode=0o700)
        session = evidence.Session(work, artifacts)
        indexed = session.call("evidence_index", {"path": "private.txt"})
        for _ in range(3):
            session.call("evidence_read", {"source_id": indexed["source_id"]})
        return status, artifacts, session

    def test_evidence_command_recomputes_counters_without_content_or_mutation(self):
        status, artifacts, session = self.retained_evidence()
        self.save((".runs", self.run_id, "result.json"), {
            "run_id": self.run_id, "status": "timeout", "evidence_verification": {
                "usage": {"admitted_responses": 999999, "repetition": {"longest_identical_run": 999999}}}})
        before = {path: path.read_bytes() for path in status.parent.rglob("*") if path.is_file()}
        output = io.StringIO()
        with mock.patch.object(console.subprocess, "Popen") as launch:
            self.assertEqual(console.main(["evidence", "--run", self.run_id],
                                         root=self.root, stream=output), 0)
            launch.assert_not_called()
        rendered = output.getvalue()
        self.assertIn("Evidence receipts: verified", rendered)
        self.assertIn("Admitted responses: 4", rendered)
        self.assertIn("Repeated identical responses: 2 | longest consecutive admitted run: 3", rendered)
        self.assertIn("Inspect earlier evidence", rendered)
        self.assertIn("Repetition does not prove stalled work", rendered)
        self.assertIn("independent acceptance are not established", rendered)
        for hidden in ("PRIVATE", "private.txt", str(artifacts), session.receipt_session, "999999"):
            self.assertNotIn(hidden, rendered)
        self.assertEqual(before, {path: path.read_bytes() for path in status.parent.rglob("*") if path.is_file()})

    def test_evidence_command_distinguishes_invalid_unavailable_and_unsafe_records(self):
        status, artifacts, session = self.retained_evidence()
        record = artifacts / evidence_receipts.RECEIPT_DIRECTORY / session.receipt_session / "0001.json"
        record.chmod(0o600)
        record.write_text('{"corrupted":"PRIVATE_CORRUPT_RECORD"}')
        output = io.StringIO()
        self.assertEqual(console.main(["evidence", "--run", self.run_id],
                                     root=self.root, stream=output), 2)
        self.assertIn("Evidence receipts: invalid", output.getvalue())
        self.assertNotIn("PRIVATE", output.getvalue())
        self.assertNotIn("Admitted responses:", output.getvalue())
        retained = artifacts.with_name("PRIVATE_RETAINED_ARTIFACTS")
        artifacts.rename(retained)
        artifacts.mkdir(mode=0o700)
        output = io.StringIO()
        self.assertEqual(console.main(["evidence", "--run", self.run_id],
                                     root=self.root, stream=output), 2)
        self.assertIn("Evidence receipts: unavailable", output.getvalue())
        artifacts.rmdir()
        artifacts.symlink_to(retained, target_is_directory=True)
        output = io.StringIO()
        self.assertEqual(console.main(["evidence", "--run", self.run_id],
                                     root=self.root, stream=output), 2)
        self.assertIn("Evidence receipts: invalid", output.getvalue())
        self.assertNotIn("PRIVATE", output.getvalue())

    def test_evidence_command_requires_matching_run_and_watch_does_not_replay(self):
        with mock.patch.object(evidence_receipts, "inspect_evidence") as replay:
            for args in ({}, {"run_id": "different"}):
                if args:
                    self.status(**args)
                with self.assertRaisesRegex(ValueError, "retained status"):
                    console.main(["evidence", "--run", self.run_id], root=self.root, stream=io.StringIO())
            self.status(status="completed")
            self.assertEqual(console.main(["watch", "--run", self.run_id, "--once"],
                                         root=self.root, stream=io.StringIO()), 0)
            replay.assert_not_called()

    def test_nontty_heartbeat_and_tty_restoration(self):
        self.controller()
        value = self.view()
        output = io.StringIO()
        display = console.Display(output, tty=False)
        display.show(value, now=0)
        first = output.getvalue()
        display.show(value, now=9)
        self.assertEqual(first, output.getvalue())
        display.show(value, now=10)
        self.assertEqual(output.getvalue().count("Harness retry"), 2)
        tty = io.StringIO()
        display = console.Display(tty, tty=True)
        display.show(value, now=0)
        display.close()
        self.assertTrue(tty.getvalue().startswith("\x1b[?1049h"))
        self.assertTrue(tty.getvalue().endswith("\x1b[?1049l"))

    def run_args(self, *extra):
        source = self.root / "source"
        source.mkdir(exist_ok=True)
        task = self.root / "task.md"
        task.write_text("Synthetic task")
        return ["run", "--workdir", str(source), "--task-file", str(task), "--model", "temporary:fixture", *extra]

    def test_defaults_and_report_only_preserve_finite_explicit_tools(self):
        args = console.parser().parse_args(self.run_args())
        command = console.retry_command(args, self.root, self.retry_id)
        for flag, value in (("--max-retries", "2"), ("--timeout", "1200"), ("--attempt-timeout", "300"),
                            ("--first-output-timeout", "90"), ("--idle-output-timeout", "120"),
                            ("--max-turns", "24"), ("--profile", "evidence"), ("--only-tools", console.TOOLS)):
            self.assertEqual(command[command.index(flag) + 1], value)
        args = console.parser().parse_args(self.run_args("--report-only"))
        command = console.retry_command(args, self.root, self.retry_id)
        self.assertIn("--report-only", command)
        self.assertNotIn("--only-tools", command)
        self.assertEqual(command[command.index("--max-turns") + 1], "9")
        args.max_turns = 1
        with self.assertRaises(ValueError):
            console.retry_command(args, self.root, self.retry_id)

    def test_completion_reserve_is_visible_and_short_tasks_do_not_enable_it(self):
        args = console.parser().parse_args(self.run_args())
        command = console.retry_command(args, self.root, self.retry_id)
        self.assertEqual(command[command.index("--report-reserve-timeout") + 1], "90")
        for extra in (("--timeout", "45"), ("--no-report-completion",), ("--report-only",)):
            args = console.parser().parse_args(self.run_args(*extra))
            self.assertNotIn("--report-reserve-timeout", console.retry_command(args, self.root, self.retry_id))
        args = console.parser().parse_args(self.run_args("--max-retries", "3"))
        with self.assertRaises(ValueError):
            console.retry_command(args, self.root, self.retry_id)
        self.controller(state="reporting", report_reserve_seconds=60)
        value = self.view()
        self.assertEqual(value["max_attempts"], 4)
        self.assertIn("report-only synthesis", value["phase"])
        self.assertIn("Report-only reserve:", console.render(value))
        self.controller(state="reported", report_reserve_seconds=60,
                        stop_reason="report_synthesis_completed_original_failed")
        value = self.view()
        self.assertTrue(value["terminal"])
        self.assertIn("original task failure retained", value["phase"])
        self.assertFalse(value["independently_accepted"])
        args.model = "paid-provider/model"
        with self.assertRaises(ValueError):
            console.retry_command(args, self.root, self.retry_id)

    def test_ctrl_c_cancels_owned_controller_and_waits(self):
        self.controller()
        value = self.view()
        process = mock.Mock()
        process.returncode = None
        process.poll.side_effect = lambda: process.returncode
        def terminate():
            process.returncode = 130
        process.terminate.side_effect = terminate
        original = signal.getsignal(signal.SIGINT)
        def interrupt(_):
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        with mock.patch.object(console.subprocess, "Popen", return_value=process) as launch, \
             mock.patch.object(console, "snapshot", return_value=value), \
             mock.patch.object(console.time, "sleep", side_effect=interrupt):
            self.assertEqual(console.main(self.run_args(), root=self.root, stream=io.StringIO()), 130)
        process.terminate.assert_called_once()
        self.assertEqual(signal.getsignal(signal.SIGINT), original)
        self.assertTrue(launch.call_args.kwargs["start_new_session"])
        self.assertEqual(launch.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_failed_preflight_shows_incomplete_terminal_result_not_preparing(self):
        process = mock.Mock()
        process.returncode = 2
        process.poll.return_value = 2
        output = io.StringIO()
        with mock.patch.object(console.subprocess, "Popen", return_value=process):
            self.assertEqual(console.main(self.run_args(), root=self.root, stream=output), 2)
        self.assertIn("controller exited without a terminal receipt", output.getvalue())
        self.assertIn("Private controller log:", output.getvalue())
        self.assertEqual(output.getvalue().count("Harness retry"), 1)
        process.terminate.assert_not_called()

    def test_receipt_failure_does_not_orphan_controller(self):
        process = mock.Mock()
        process.returncode = None
        process.poll.side_effect = lambda: process.returncode
        process.terminate.side_effect = lambda: setattr(process, "returncode", 143)
        with mock.patch.object(console.subprocess, "Popen", return_value=process), \
             mock.patch.object(console, "snapshot", side_effect=ValueError("bad receipt")):
            with self.assertRaisesRegex(ValueError, "bad receipt"):
                console.main(self.run_args(), root=self.root, stream=io.StringIO())
        process.terminate.assert_called_once()

    def test_unresponsive_controller_has_bounded_cleanup_and_no_forced_kill(self):
        self.controller()
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired("controller", 20)
        output = io.StringIO()
        with mock.patch.object(console.subprocess, "run") as stop, mock.patch.object(console.os, "kill") as kill:
            self.assertFalse(console.drain_controller(process, self.root, self.retry_id, output))
        process.terminate.assert_called_once()
        self.assertEqual(process.wait.call_args_list, [mock.call(timeout=20), mock.call(timeout=5)])
        self.assertEqual(stop.call_count, 1)
        self.assertEqual(stop.call_args.args[0][-4:], ["stop", self.run_id, "--wait", "10"])
        self.assertEqual(stop.call_args.kwargs["timeout"], 12)
        kill.assert_not_called()
        self.assertIn("Cleanup uncertain", output.getvalue())
        self.assertIn("may still be active", output.getvalue())

    def test_watch_interrupt_does_not_cancel_owned_or_foreign_jobs(self):
        self.status()
        with mock.patch.object(console.time, "sleep", side_effect=KeyboardInterrupt), \
             mock.patch.object(console.subprocess, "Popen") as launch, mock.patch.object(console.os, "kill") as kill:
            self.assertEqual(console.main(["watch", "--run", self.run_id], root=self.root, stream=io.StringIO()), 130)
        launch.assert_not_called()
        kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
