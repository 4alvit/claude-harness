"""Real command checks, immutable candidate binding and at-most-once receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import workflow_checks as checks


class WorkflowChecksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        (self.repo / "tracked.txt").write_text("original\n")
        (self.repo / ".gitignore").write_text(".test-cache/\n")
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.candidate = {"candidate_id": "candidate-" + "1" * 64,
                          "commit": self.git("rev-parse", "HEAD"),
                          "tree": self.git("rev-parse", "HEAD^{tree}"),
                          "repository_subdirectory": "."}
        self.receipts = self.root / "checks"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.DEVNULL,
                                       text=True).strip()

    def command(self, code="print('verified')", name="fixture", **kwargs):
        return {"id": name, "kind": "cli", "argv": [sys.executable, "-c", code],
                "timeout_seconds": 5, "required": True, **kwargs}

    def run_checks(self, manifest=None, **kwargs):
        return checks.run_checks(self.repo, self.candidate, manifest or [self.command()],
                                 receipts_dir=self.receipts, **kwargs)

    def test_passed_receipt_is_hash_bound_and_reused_without_execution(self):
        counter = self.root / "counter"
        code = f"from pathlib import Path; p=Path({str(counter)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x'); print('verified')"
        manifest = [self.command(code)]
        first = self.run_checks(manifest)
        second = self.run_checks(manifest)
        self.assertEqual(first, second)
        self.assertEqual(counter.read_text(), "x")
        self.assertEqual(first["status"], "passed")
        self.assertTrue(first["all_required_passed"])
        self.assertFalse(first["independently_accepted"])
        self.assertEqual(first["candidate"]["tree"], self.candidate["tree"])
        self.assertEqual(first["checks"][0]["returncode"], 0)
        self.assertEqual((self.receipts / "fixture.log").read_text(), "verified\n")

    def test_exit_failure_cannot_be_accepted(self):
        value = self.run_checks([self.command("import sys; print('failed'); sys.exit(7)")])
        self.assertEqual(value["status"], "failed")
        self.assertEqual(value["checks"][0]["returncode"], 7)
        self.assertEqual(value["failed_check_ids"], ["fixture"])
        self.assertFalse(value["all_required_passed"])

    def test_manual_skipped_and_optional_checks_remain_distinct(self):
        manifest = [self.command(), {"id": "visual", "kind": "browser", "mode": "manual", "required": True},
                    {"id": "optional", "mode": "skip", "required": False}]
        value = self.run_checks(manifest)
        self.assertEqual(value["status"], "manual")
        self.assertEqual([row["status"] for row in value["checks"]], ["passed", "manual", "skipped"])
        self.assertFalse(value["all_required_passed"])
        self.receipts = self.root / "optional-checks"
        value = self.run_checks([self.command(), self.command("raise SystemExit(2)", "optional", required=False)])
        self.assertEqual(value["status"], "passed")
        self.assertEqual(value["checks"][1]["status"], "failed")

    def test_timeout_and_cancel_terminate_commands(self):
        value = self.run_checks([self.command("import time; time.sleep(30)", timeout_seconds=.1)])
        self.assertEqual(value["status"], "timeout")
        self.assertLess(value["elapsed_seconds"], 5)
        self.receipts = self.root / "cancel-checks"
        started = time.monotonic()
        value = self.run_checks([self.command("import time; time.sleep(30)")],
                                cancel_requested=lambda: time.monotonic() - started > .1)
        self.assertEqual(value["status"], "cancelled")

    def test_workflow_deadline_limits_cumulative_execution(self):
        value = self.run_checks([self.command("import time; time.sleep(.08)", "first"),
                                 self.command("import time; time.sleep(20)", "second")],
                                timeout_budget_seconds=.25)
        self.assertEqual(value["status"], "timeout")
        self.assertLess(value["elapsed_seconds"], 5)

    def test_integrity_verification_exhausting_deadline_never_launches(self):
        marker = self.root / "must-not-run"
        manifest = [self.command(f"from pathlib import Path; Path({str(marker)!r}).touch()")]
        original, calls = checks._verify, 0
        def delayed_verify(*args, **kwargs):
            nonlocal calls
            calls += 1
            original(*args, **kwargs)
            if calls == 2:
                time.sleep(1.05)
        with mock.patch.object(checks, "_verify", side_effect=delayed_verify), \
                mock.patch.object(checks, "_execute", wraps=checks._execute) as execute:
            value = self.run_checks(manifest, timeout_budget_seconds=1)
        self.assertEqual(value["status"], "timeout")
        self.assertEqual(value["checks"][0]["reason"], "workflow_time_budget_exhausted")
        self.assertIsNone(value["checks"][0]["returncode"])
        self.assertNotIn("output", value["checks"][0])
        self.assertFalse(marker.exists())
        execute.assert_not_called()
        self.assertEqual(value, self.run_checks(manifest))
        self.assertFalse(marker.exists())

    def test_execute_rechecks_deadline_before_process_creation(self):
        self.receipts.mkdir()
        for timeout in (0, 30):
            with self.subTest(timeout=timeout):
                log = self.receipts / f"never-{timeout}.log"
                with mock.patch.object(checks.subprocess, "Popen") as launch:
                    value = checks._execute(self.command(), self.repo, log, timeout, 1024, None, -1,
                                            deadline=time.monotonic() - 1)
                launch.assert_not_called()
                self.assertEqual(value["status"], "timeout")
                self.assertIsNone(value["returncode"])
                self.assertEqual(value["output"]["bytes"], 0)

    def test_cancellation_during_integrity_verification_never_launches(self):
        original, calls = checks._verify, 0
        def verify(*args, **kwargs):
            nonlocal calls
            calls += 1
            return original(*args, **kwargs)
        with mock.patch.object(checks, "_verify", side_effect=verify), \
                mock.patch.object(checks, "_execute", wraps=checks._execute) as execute:
            value = self.run_checks(cancel_requested=lambda: calls >= 2)
        execute.assert_not_called()
        self.assertEqual(value["status"], "cancelled")
        self.assertIsNone(value["checks"][0]["returncode"])

    def test_output_limit_is_shared_and_never_unbounded(self):
        value = self.run_checks([self.command("import os; os.write(1, b'a'*150000)", "first"),
                                 self.command("import os; os.write(2, b'b'*150000)", "second")])
        self.assertEqual(value["status"], "failed")
        self.assertEqual(sum(row["output"]["bytes"] for row in value["checks"]), checks.MAX_OUTPUT_BYTES)
        self.assertTrue(value["checks"][1]["output"]["truncated"])
        self.assertEqual(value["checks"][1]["reason"], "output_limit_exceeded")
        self.assertEqual(sum(p.stat().st_size for p in self.receipts.glob("*.log")), checks.MAX_OUTPUT_BYTES)

    def test_check_modifying_candidate_is_uncertain_even_if_optional(self):
        value = self.run_checks([self.command(), self.command(
            "from pathlib import Path; Path('tracked.txt').write_text('tampered')", "mutator", required=False)])
        self.assertEqual(value["status"], "uncertain")
        self.assertFalse(value["all_required_passed"])
        self.assertEqual(value["checks"][1]["returncode"], 0)

    def test_checkout_drift_before_start_runs_nothing(self):
        (self.repo / "tracked.txt").write_text("tampered")
        with self.assertRaises(ValueError):
            self.run_checks()
        self.assertFalse((self.receipts / "intent.json").exists())

    def test_ignored_build_output_is_allowed(self):
        value = self.run_checks([self.command("from pathlib import Path; p=Path('.test-cache'); p.mkdir(); (p/'result').write_text('cache')")])
        self.assertEqual(value["status"], "passed")

    def test_crash_after_execution_leaves_intent_and_never_replays(self):
        marker = self.root / "marker"
        manifest = [self.command(f"from pathlib import Path; p=Path({str(marker)!r}); p.write_text('executed')")]
        original = checks._execute
        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt()
        with mock.patch.object(checks, "_execute", interrupted), self.assertRaises(KeyboardInterrupt):
            self.run_checks(manifest)
        self.assertTrue(marker.exists())
        marker.unlink()
        value = self.run_checks(manifest)
        self.assertEqual(value["status"], "uncertain")
        self.assertEqual(value["reason"], "verification_intent_without_terminal_receipt")
        self.assertFalse(marker.exists())

    def test_changed_manifest_and_tampered_evidence_are_uncertain(self):
        first = self.run_checks()
        changed = self.run_checks([self.command("print('different')")])
        self.assertEqual(changed["status"], "uncertain")
        (self.receipts / "fixture.log").write_text("altered\n")
        value = self.run_checks()
        self.assertEqual(value["status"], "uncertain")
        (self.receipts / "fixture.log").write_text("verified\n")
        first["all_required_passed"] = False
        (self.receipts / "receipt.json").write_text(json.dumps(first))
        self.assertEqual(self.run_checks()["status"], "uncertain")

    def test_successful_receipt_is_invalidated_by_later_checkout_drift(self):
        self.run_checks()
        (self.repo / "tracked.txt").write_text("changed after checks")
        self.assertEqual(self.run_checks()["status"], "uncertain")

    def test_normal_parent_exit_cleans_background_descendant(self):
        child_pid = self.root / "child.pid"
        code = ("import subprocess,sys; from pathlib import Path; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
                f"Path({str(child_pid)!r}).write_text(str(p.pid))")
        value = self.run_checks([self.command(code)])
        self.assertEqual(value["status"], "passed")
        pid = int(child_pid.read_text())
        state = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
        self.assertTrue(not state or state.startswith("Z"), state)

    def test_command_uses_captured_subdirectory(self):
        (self.repo / "nested").mkdir()
        (self.repo / "nested" / "file").write_text("fixture")
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "nested")
        self.candidate.update(commit=self.git("rev-parse", "HEAD"), tree=self.git("rev-parse", "HEAD^{tree}"),
                              repository_subdirectory="nested")
        value = self.run_checks([self.command("from pathlib import Path; assert Path('file').read_text()=='fixture'")])
        self.assertEqual(value["status"], "passed")

    def test_concurrent_check_caller_cannot_launch_a_duplicate(self):
        marker = self.root / "concurrent-marker"
        code = ("import time; from pathlib import Path; "
                f"Path({str(marker)!r}).write_text('started'); time.sleep(.5)")
        manifest = [self.command(code)]
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.run_checks, manifest)
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(marker.exists())
            value = self.run_checks(manifest)
            self.assertEqual(value["status"], "uncertain")
            self.assertEqual(value["reason"], "verification_process_still_holds_lease")
            self.assertEqual(pending.result(timeout=5)["status"], "passed")

    def test_dead_controller_keeps_child_lease_and_cannot_replay(self):
        marker = self.root / "orphan.pid"
        command = ("import os,time; from pathlib import Path; "
                   f"Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(30)")
        manifest = [self.command(command, timeout_seconds=35)]
        lib = str(Path(checks.__file__).parent)
        code = (f"import sys; sys.path.insert(0, {lib!r}); import workflow_checks; "
                f"workflow_checks.run_checks({str(self.repo)!r}, {self.candidate!r}, {manifest!r}, "
                f"receipts_dir={str(self.receipts)!r})")
        controller = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
        child = None
        try:
            deadline = time.monotonic() + 8
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(marker.exists())
            child = int(marker.read_text())
            controller.kill()
            controller.wait(timeout=3)
            value = self.run_checks(manifest)
            self.assertEqual(value["status"], "uncertain")
            self.assertEqual(value["reason"], "verification_process_still_holds_lease")
            self.assertFalse((self.receipts / "receipt.json").exists())
        finally:
            if controller.poll() is None:
                controller.kill()
                controller.wait(timeout=3)
            if child is not None:
                try:
                    os.killpg(child, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            value = self.run_checks(manifest)
            if value["reason"] == "verification_intent_without_terminal_receipt":
                break
            time.sleep(.02)
        self.assertEqual(value["reason"], "verification_intent_without_terminal_receipt")
        self.assertEqual(marker.read_text(), str(child))

    def test_manifest_rejects_ambiguous_or_unbounded_commands(self):
        for manifest in [[], [self.command(), self.command()], [{"id": "a", "argv": "echo hi"}],
                         [self.command(timeout_seconds=float("inf"))], [self.command(mode="manual")],
                         [self.command(required="yes")], [self.command(env={})],
                         [self.command("x" * checks.MAX_MANIFEST_BYTES)]]:
            with self.subTest(manifest=str(manifest)[:100]), self.assertRaises(ValueError):
                checks.validate_checks(manifest)

    def test_missing_executable_reports_failure_and_does_not_replay(self):
        manifest = [self.command()]
        manifest[0]["argv"] = ["/missing-fixture-executable"]
        value = self.run_checks(manifest)
        self.assertEqual(value["status"], "failed")
        self.assertIsNone(value["checks"][0]["returncode"])
        self.assertEqual(value, self.run_checks(manifest))


if __name__ == "__main__":
    unittest.main()
