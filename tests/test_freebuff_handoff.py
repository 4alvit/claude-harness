"""The Freebuff handoff retains reports but fails closed before unscoped review."""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lib import freebuff_handoff as handoff


class FreebuffHandoffFailClosedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workdir = self.root / "project"
        self.workdir.mkdir(mode=0o700)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(mode=0o700)
        self.handoff_id = "a" * 32
        self.marker = handoff.marker_for(self.handoff_id, "b" * 32)
        self.session_dir = self.state_dir / self.handoff_id
        self.session_dir.mkdir(mode=0o700)
        self.response_dir = self.workdir / ".harness-freebuff" / self.handoff_id
        self.response_dir.mkdir(parents=True, mode=0o700)
        self.response_root = self.workdir / ".harness-freebuff"
        self.response_root.chmod(0o700)
        self.response_path = self.response_dir / "analysis.md"
        self.response_bytes = ("A report that still needs independent review.\n"
                               + self.marker + "\n").encode("utf-8")
        self.response_path.write_bytes(self.response_bytes)
        self.response_path.chmod(0o600)
        self.prompt_path = self.session_dir / "prompt.md"
        self.prompt_path.write_text("A bounded manual Freebuff prompt.\n", encoding="utf-8")
        self.prompt_path.chmod(0o600)
        self.state = {
            "schema_version": 1,
            "handoff_id": self.handoff_id,
            "state": "waiting_for_freebuff",
            "created_at": "2026-10-31T12:00:00+00:00",
            "workdir": str(self.workdir),
            "response_path": str(self.response_path),
            "completion_marker": self.marker,
            "prompt_path": str(self.prompt_path),
            "prompt_sha256": hashlib.sha256(self.prompt_path.read_bytes()).hexdigest(),
            "analysis": {"run_id": None, "state": "not_started"},
        }
        handoff._write_state(self.state_dir, self.state)

    def stable_sample(self, _path, _marker):
        return {
            "stable": True,
            "complete": True,
            "signature": (1, 2, len(self.response_bytes), 3, 4),
            "sha256": hashlib.sha256(self.response_bytes).hexdigest(),
            "size": len(self.response_bytes),
        }

    def capture_verified_snapshot(self, _path, _marker, _expected, destination):
        destination.write_bytes(self.response_bytes)
        destination.chmod(0o400)
        return {
            "snapshot_path": str(destination),
            "snapshot_sha256": hashlib.sha256(self.response_bytes).hexdigest(),
            "size_bytes": len(self.response_bytes),
            "captured_at": "2026-10-31T12:00:05+00:00",
        }

    def test_start_still_creates_and_copies_prompt_without_running_a_model(self):
        state_dir = self.root / "new-state"
        with (mock.patch.object(handoff.platform, "system", return_value="Darwin"),
              mock.patch.object(handoff, "_copy_to_clipboard") as copy,
              mock.patch.object(handoff, "_notification",
                                return_value={"backend": "macos", "status": "sent"}),
              mock.patch.object(handoff, "_exclude_response_root", return_value=False),
              mock.patch.object(handoff.subprocess, "Popen") as popen):
            state = handoff.create_handoff(
                state_dir=state_dir,
                workdir=self.workdir,
                task="Summarize the named project files.",
                notify="macos",
            )
        copy.assert_called_once()
        popen.assert_not_called()
        self.assertEqual(state["state"], "waiting_for_freebuff")
        prompt = Path(state["prompt_path"]).read_text(encoding="utf-8")
        self.assertIn(str(self.workdir), prompt)
        self.assertIn(state["completion_marker"], prompt)

    def test_stable_report_is_retained_unreviewed_without_any_runner_dispatch(self):
        ticks = iter(range(100))

        def monotonic():
            return float(next(ticks))

        with (mock.patch.object(handoff, "_response_snapshot", side_effect=self.stable_sample),
              mock.patch.object(handoff, "_copy_verified_response",
                                side_effect=self.capture_verified_snapshot),
              mock.patch.object(handoff, "_prepare_analysis_locked",
                                side_effect=AssertionError("review must not be prepared")),
              mock.patch.object(handoff, "_complete_analysis",
                                side_effect=AssertionError("review must not be launched")),
              mock.patch.object(handoff.subprocess, "Popen") as popen,
              mock.patch.object(handoff.time, "monotonic", side_effect=monotonic),
              mock.patch.object(handoff.time, "sleep"),
              contextlib.redirect_stderr(io.StringIO())):
            state = handoff.watch_handoff(
                self.state_dir, self.handoff_id, wait_timeout=90, poll_interval=1,
            )

        self.assertEqual(state["state"], "report_ready_unreviewed")
        self.assertEqual(state["analysis"]["state"], "unavailable")
        self.assertIsNone(state["analysis"]["run_id"])
        self.assertEqual(state["analysis"]["reason"], handoff.AUTOMATIC_REVIEW_DISABLED_REASON)
        snapshot = Path(state["response"]["snapshot_path"])
        self.assertEqual(snapshot.read_bytes(), self.response_bytes)
        self.assertEqual(snapshot.stat().st_mode & 0o777, 0o400)
        self.assertEqual(handoff.load_state(self.state_dir, self.handoff_id)["state"],
                         "report_ready_unreviewed")
        self.assertIn("manually", handoff.public_status(state)["next_step"])
        popen.assert_not_called()

    def test_legacy_completed_run_keeps_unconfined_warning_in_persisted_status(self):
        run_id = "20261031T120000Z-12345678"
        snapshot_path = self.session_dir / "response-snapshot.md"
        snapshot_path.write_bytes(self.response_bytes)
        snapshot_path.chmod(0o400)
        digest = hashlib.sha256(self.response_bytes).hexdigest()
        legacy = dict(self.state)
        legacy["state"] = "analysis_unconfirmed"
        legacy["response"] = {
            "snapshot_path": str(snapshot_path),
            "snapshot_sha256": digest,
            "sha256": digest,
            "size_bytes": len(self.response_bytes),
            "source_path": str(self.response_path),
        }
        legacy["analysis"] = {
            "run_id": run_id,
            "state": "unconfirmed",
            "started_at": "2026-10-31T12:00:00+00:00",
            "review_task_path": str(self.session_dir / "review-task.md"),
            "result_path": str(ROOT / ".runs" / run_id / "result.json"),
        }
        handoff._write_state(self.state_dir, legacy)
        with (mock.patch.object(handoff, "_read_harness_run",
                                return_value={"run_id": run_id, "status": "completed"}),
              mock.patch.object(handoff, "_read_harness_result",
                                return_value={"status": "completed", "worker_report": {
                                    "outcome": "complete", "summary": "legacy result",
                                }}),
              mock.patch.object(handoff.subprocess, "Popen") as popen,
              contextlib.redirect_stderr(io.StringIO())):
            result = handoff._reconcile_analysis(self.state_dir, self.handoff_id)
        popen.assert_not_called()
        self.assertEqual(result["state"], "analysis_finished")
        self.assertEqual(result["analysis"]["run_id"], run_id)
        self.assertEqual(result["analysis"]["review_scope"], "legacy_unconfined")

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status_code = handoff.main(["--state-dir", str(self.state_dir),
                                        "status", self.handoff_id])
        status = json.loads(output.getvalue())
        self.assertEqual(status_code, 3)
        self.assertEqual(status["analysis"]["review_scope"], "legacy_unconfined")
        self.assertIn("not confined", status["review_scope_warning"])
        self.assertIn("outside it", status["next_step"])

    def test_active_legacy_watch_only_reconciles_the_existing_run(self):
        run_id = "20261031T120000Z-87654321"
        snapshot_path = self.session_dir / "response-snapshot.md"
        snapshot_path.write_bytes(self.response_bytes)
        snapshot_path.chmod(0o400)
        digest = hashlib.sha256(self.response_bytes).hexdigest()
        legacy = dict(self.state)
        legacy["state"] = "analysis_started"
        legacy["response"] = {
            "snapshot_path": str(snapshot_path),
            "snapshot_sha256": digest,
            "sha256": digest,
            "size_bytes": len(self.response_bytes),
            "source_path": str(self.response_path),
        }
        legacy["analysis"] = {
            "run_id": run_id,
            "state": "running",
            "started_at": "2026-10-31T12:00:00+00:00",
            "review_task_path": str(self.session_dir / "review-task.md"),
            "result_path": str(ROOT / ".runs" / run_id / "result.json"),
        }
        handoff._write_state(self.state_dir, legacy)
        with (mock.patch.object(handoff, "_read_harness_run",
                                return_value={"run_id": run_id, "status": "running"}),
              mock.patch.object(handoff.subprocess, "Popen") as popen,
              contextlib.redirect_stderr(io.StringIO())):
            result = handoff.watch_handoff(self.state_dir, self.handoff_id, wait_timeout=0)

        popen.assert_not_called()
        self.assertEqual(result["state"], "analysis_started")
        self.assertEqual(result["analysis"]["run_id"], run_id)
        self.assertEqual(result["analysis"]["review_scope"], "legacy_unconfined")
        self.assertEqual(handoff.load_state(self.state_dir, self.handoff_id)["analysis"]["review_scope"],
                         "legacy_unconfined")

    def test_direct_review_seams_fail_closed_before_subprocess_or_run_allocation(self):
        with (mock.patch.object(handoff.subprocess, "Popen") as popen,
              mock.patch.object(handoff.uuid, "uuid4") as new_run_id):
            with self.assertRaisesRegex(handoff.HandoffError, "path-confined read tools"):
                handoff._complete_analysis(self.state_dir, {}, timeout=30, max_turns=4)
            with self.assertRaisesRegex(handoff.HandoffError, "path-confined read tools"):
                handoff._prepare_analysis_locked(self.state_dir, self.state, {})
        popen.assert_not_called()
        new_run_id.assert_not_called()

    def test_report_ready_state_rejects_a_claimed_or_assigned_harness_run(self):
        session_dir = self.session_dir
        snapshot_path = session_dir / "response-snapshot.md"
        snapshot_path.write_bytes(self.response_bytes)
        snapshot_path.chmod(0o400)
        digest = hashlib.sha256(self.response_bytes).hexdigest()
        invalid = dict(self.state)
        invalid["state"] = "report_ready_unreviewed"
        invalid["response"] = {
            "snapshot_path": str(snapshot_path),
            "snapshot_sha256": digest,
            "sha256": digest,
            "size_bytes": len(self.response_bytes),
            "source_path": str(self.response_path),
        }
        invalid["analysis"] = {"run_id": "20261031T120000Z-12345678",
                               "state": "unavailable"}
        handoff._write_state(self.state_dir, invalid)
        with self.assertRaisesRegex(handoff.HandoffError, "must not claim a Harness run"):
            handoff.load_state(self.state_dir, self.handoff_id)

        invalid["analysis"] = {"run_id": None, "state": "unavailable",
                               "review_scope": "project_confined"}
        handoff._write_state(self.state_dir, invalid)
        with self.assertRaisesRegex(handoff.HandoffError, "review scope is invalid"):
            handoff.load_state(self.state_dir, self.handoff_id)

    def test_cli_exit_code_distinguishes_saved_report_from_manual_status(self):
        snapshot_path = self.session_dir / "response-snapshot.md"
        snapshot_path.write_bytes(self.response_bytes)
        snapshot_path.chmod(0o400)
        digest = hashlib.sha256(self.response_bytes).hexdigest()
        ready = dict(self.state)
        ready["state"] = "report_ready_unreviewed"
        ready["analysis"] = {"run_id": None, "state": "unavailable",
                              "reason": handoff.AUTOMATIC_REVIEW_DISABLED_REASON}
        ready["response"] = {
            "snapshot_path": str(snapshot_path),
            "snapshot_sha256": digest,
            "sha256": digest,
            "size_bytes": len(self.response_bytes),
            "source_path": str(self.response_path),
        }
        handoff._write_state(self.state_dir, ready)
        original_umask = os.umask(0o077)
        try:
            output = io.StringIO()
            with (mock.patch.object(handoff.platform, "system", return_value="Darwin"),
                  mock.patch.object(handoff, "watch_handoff", return_value=ready),
                  contextlib.redirect_stdout(output)):
                watch_code = handoff.main(["watch", self.handoff_id])
            self.assertEqual(watch_code, 3)
            self.assertIn('"state": "report_ready_unreviewed"', output.getvalue())

            waiting = dict(self.state)
            waiting["notification"] = {"backend": "macos", "status": "sent"}
            output = io.StringIO()
            with (mock.patch.object(handoff.platform, "system", return_value="Darwin"),
                  mock.patch.object(handoff, "_read_task", return_value="task"),
                  mock.patch.object(handoff, "create_handoff", return_value=waiting),
                  mock.patch.object(handoff, "watch_handoff", return_value=ready),
                  contextlib.redirect_stdout(output)):
                start_code = handoff.main([
                    "--state-dir", str(self.state_dir), "start", "--workdir",
                    str(self.workdir), "--task-stdin",
                ])
            self.assertEqual(start_code, 3)
            self.assertIn("retained unreviewed", output.getvalue())
            self.assertIn('"state": "report_ready_unreviewed"', output.getvalue())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status_code = handoff.main(["--state-dir", str(self.state_dir),
                                            "status", self.handoff_id])
            self.assertEqual(status_code, 0)
            self.assertIn("Review the retained report manually", output.getvalue())

            legacy_active = {
                "handoff_id": self.handoff_id,
                "state": "analysis_started",
                "analysis": {
                    "run_id": "20261031T120000Z-87654321",
                    "state": "running",
                    "review_scope": "legacy_unconfined",
                },
            }
            output = io.StringIO()
            with (mock.patch.object(handoff.platform, "system", return_value="Darwin"),
                  mock.patch.object(handoff, "watch_handoff", return_value=legacy_active),
                  contextlib.redirect_stdout(output)):
                legacy_watch_code = handoff.main(["watch", self.handoff_id])
            self.assertEqual(legacy_watch_code, 3)
            self.assertIn("legacy review was not confined", output.getvalue())
        finally:
            os.umask(original_umask)


if __name__ == "__main__":
    unittest.main()
