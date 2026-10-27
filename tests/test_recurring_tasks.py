"""Durable scheduler tests. Provider dispatch uses explicit local fixtures only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import recurring_tasks as scheduler


class Clock:
    def __init__(self):
        self.value = 10000.0
    def __call__(self):
        return self.value
    def advance(self, amount):
        self.value += amount


def success(*_):
    return {"status": "succeeded", "replay_safe": True, "summary": "Observed successfully"}


def failure(*_):
    return {"status": "retryable_failure", "replay_safe": True, "reason": "fixture_transient"}


class RecurringTasksTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.clock = Clock()
        self.store = scheduler.RecurringStore(self.base / "state", clock=self.clock)
        self.spec = {"kind": "model-analysis", "interval_seconds": 60,
                     "task": {"prompt": "Analyze the fixture.", "workdir": str(self.base), "input_files": []},
                     "models": [{"backend": "fcc", "model": "omni"}, {"backend": "fcc", "model": "dots"}],
                     "max_attempts": 3, "backoff_seconds": 2, "total_timeout_seconds": 120}

    def create(self, **changes):
        return self.store.create({**self.spec, **changes}, "test")["job_id"]

    def test_create_idempotent_but_changed_policy_rejected(self):
        identifier = self.create()
        self.assertEqual(self.create(), identifier)
        with self.assertRaisesRegex(ValueError, "another specification"):
            self.create(interval_seconds=120)
        self.assertEqual(len(self.store.list()), 1)

    def test_specification_is_a_copy_and_mutating_it_does_not_change_policy(self):
        identifier = self.create()
        before = self.store.status(identifier)["spec_sha256"]
        spec = self.store.specification(identifier)
        self.assertEqual(spec["models"][0]["model"], "omni")
        spec["models"][0]["model"] = "changed"
        self.assertEqual(self.store.specification(identifier)["models"][0]["model"], "omni")
        self.assertEqual(self.store.status(identifier)["spec_sha256"], before)

    def test_due_inventory_precedes_older_analysis_but_does_not_block_afterward(self):
        model_job = self.create()
        self.clock.advance(1)
        inventory = self.store.create({"kind": "github-maintenance", "interval_seconds": 3600,
                                       "task": {"owners": ["4alvit"]}}, "inventory")["job_id"]
        first = self.store.tick(executor=success)
        self.assertEqual(first["job_id"], inventory)
        self.assertEqual(first["run"]["state"], "succeeded")
        second = self.store.tick(executor=success)
        self.assertEqual(second["job_id"], model_job)
        self.assertEqual(second["run"]["state"], "succeeded")

    def test_first_tick_and_no_catchup_burst(self):
        identifier = self.create()
        result = self.store.tick(identifier, executor=success)
        self.assertEqual(result["run"]["state"], "succeeded")
        self.assertEqual(result["next_due"], 10060)
        self.clock.advance(10000)
        self.store.tick(executor=success)
        self.assertEqual(self.store.status(identifier)["runs_started"], 2)
        self.assertEqual(self.store.tick(executor=success)["state"], "idle")
        self.assertEqual(self.store.status(identifier)["next_due"], 20060)

    def test_due_retry_precedes_fresh_analysis_backlog_after_restart(self):
        retry_job = self.create()
        fresh_job = self.store.create(self.spec, "fresh")["job_id"]
        first = self.store.tick(retry_job, executor=failure)
        self.assertEqual(first["state"], "retry_wait")
        self.assertLess(self.store.status(fresh_job)["next_due"], first["next_due"])
        self.clock.advance(2)
        reopened = scheduler.RecurringStore(self.base / "state", clock=self.clock)
        retried = reopened.tick(executor=success)
        self.assertEqual(retried["job_id"], retry_job)
        self.assertEqual(retried["run"]["attempts"], 2)
        self.assertEqual(retried["run"]["state"], "succeeded")
        self.assertEqual(reopened.tick(executor=success)["job_id"], fresh_job)

    def test_due_inventory_keeps_priority_over_due_retry(self):
        retry_job = self.create()
        self.store.tick(retry_job, executor=failure)
        self.clock.advance(2)
        inventory = self.store.create({"kind": "github-maintenance", "interval_seconds": 3600,
                                       "task": {"owners": ["4alvit"]}}, "inventory")["job_id"]
        self.assertEqual(self.store.tick(executor=success)["job_id"], inventory)
        self.assertEqual(self.store.tick(executor=success)["job_id"], retry_job)

    def test_fallback_preserves_spec_uses_next_approved_model(self):
        identifier = self.create()
        calls = []
        def execute(spec, model, context):
            calls.append((copy.deepcopy(spec), model, context["run_id"]))
            return failure() if len(calls) == 1 else success()
        first = self.store.tick(identifier, executor=execute)
        self.assertEqual(first["state"], "retry_wait")
        self.assertEqual(first["run"]["attempts"], 1)
        self.store.tick(identifier, executor=execute, force=True)
        self.assertEqual(len(calls), 1, "force must not bypass backoff")
        self.clock.advance(2)
        second = self.store.tick(identifier, executor=execute)
        self.assertEqual(second["run"]["state"], "succeeded")
        self.assertEqual([call[1]["model"] for call in calls], ["omni", "dots"])
        self.assertEqual(calls[0][0], calls[1][0])
        self.assertEqual(calls[0][2], calls[1][2])

    def test_exponential_backoff_and_attempt_limit(self):
        identifier = self.create()
        first = self.store.tick(identifier, executor=failure)
        self.assertEqual(first["next_due"], 10002)
        self.clock.advance(2)
        second = self.store.tick(identifier, executor=failure)
        self.assertEqual(second["next_due"], 10006)
        self.clock.advance(4)
        third = self.store.tick(identifier, executor=failure)
        self.assertEqual(third["run"]["state"], "failed")
        self.assertEqual(third["run"]["attempts"], 3)
        self.assertEqual(third["next_due"], 10066)

    def test_total_deadline_consumes_downtime(self):
        identifier = self.create()
        self.store.tick(identifier, executor=failure)
        self.clock.advance(121)
        reopened = scheduler.RecurringStore(self.base / "state", clock=self.clock)
        self.assertEqual(reopened.tick(identifier, executor=lambda *_: self.fail("must not launch"))["state"], "failed")
        self.assertEqual(reopened.status(identifier)["run"]["attempts"], 1)

    def test_pause_survives_restart_and_resume(self):
        identifier = self.create()
        self.store.pause(identifier)
        reopened = scheduler.RecurringStore(self.base / "state", clock=self.clock)
        self.assertFalse(reopened.tick(identifier, executor=success)["dispatched"])
        reopened.resume(identifier)
        self.assertEqual(reopened.tick(identifier, executor=success)["run"]["state"], "succeeded")

    def reconcile_fixture(self, **changes):
        identifier = self.create(**changes)
        result = self.store.tick(identifier, executor=lambda *_: {"status": "uncertain", "replay_safe": False})
        note = self.base / "stop-verification.txt"
        note.write_text("Operator verified owned worker exited and stopped the owned proxy; old local streams are closed.")
        note.chmod(0o600)
        return identifier, result["run"]["run_id"], note

    def test_model_reconciliation_preserves_old_run_and_requires_explicit_resume(self):
        identifier, occurrence, note = self.reconcile_fixture()
        before = self.store.status(identifier)["run"]
        after = self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        self.assertEqual(after["state"], "scheduled")
        self.assertFalse(after["enabled"])
        self.assertEqual(after["run"]["state"], "uncertain")
        self.assertEqual(after["run"]["attempt_records"], before["attempt_records"])
        self.assertFalse(after["independently_accepted"])
        self.assertEqual(after["run"]["reconciliation"]["evidence"], note.read_text())
        self.assertFalse(self.store.tick(identifier, executor=success)["dispatched"])
        self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        self.store.resume(identifier)
        next_run = self.store.tick(identifier, executor=success)["run"]
        self.assertNotEqual(next_run["run_id"], occurrence)
        self.assertEqual(next_run["attempts"], 1)
        old = next(r for r in self.store.list_runs() if r["run_id"] == occurrence)
        self.assertEqual(old["state"], "uncertain")

    def test_reconciliation_rejects_wrong_scope_or_unconfirmed_or_changed_evidence(self):
        identifier, occurrence, note = self.reconcile_fixture()
        with self.assertRaises(ValueError):
            self.store.reconcile_model(identifier, occurrence, note)
        with self.assertRaises(ValueError):
            self.store.reconcile_model(identifier, "occurrence-" + "0" * 32, note, workers_stopped=True)
        note.chmod(0o644)
        with self.assertRaises(ValueError):
            self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        note.chmod(0o600)
        self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        note.write_text("Different evidence")
        with self.assertRaises(ValueError):
            self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        other = self.store.create({"kind":"github-maintenance", "interval_seconds":60,
                                   "task":{"owners":["fixture"]}}, "github")["job_id"]
        run = self.store.tick(other, executor=lambda *_: {"status":"uncertain", "replay_safe":False})["run"]
        with self.assertRaises(ValueError):
            self.store.reconcile_model(other, run["run_id"], note, workers_stopped=True)

    def test_reconciliation_cannot_override_live_lease_or_finite_limit(self):
        identifier, occurrence, note = self.reconcile_fixture(max_runs=1)
        with (self.store.state_dir / "execution.lock").open("r+") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(ValueError):
                self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        result = self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        self.assertEqual(result["state"], "exhausted")
        with self.assertRaises(ValueError):
            self.store.resume(identifier)

    def test_reconciliation_checks_privacy_on_opened_evidence(self):
        identifier, occurrence, note = self.reconcile_fixture()
        original_open = os.open
        def changed_at_open(path, flags, *args, **kwargs):
            if Path(path) == note:
                note.chmod(0o644)
            return original_open(path, flags, *args, **kwargs)
        with mock.patch.object(scheduler.os, "open", side_effect=changed_at_open):
            with self.assertRaisesRegex(ValueError, "private owned"):
                self.store.reconcile_model(identifier, occurrence, note, workers_stopped=True)
        self.assertEqual(self.store.status(identifier)["state"], "uncertain")

    def test_pausing_during_execution_is_preserved(self):
        identifier = self.create()
        def execute(*_):
            scheduler.RecurringStore(self.base / "state", clock=self.clock).pause(identifier)
            return success()
        result = self.store.tick(identifier, executor=execute)
        self.assertFalse(result["enabled"])
        self.assertEqual(result["run"]["state"], "succeeded")

    def test_global_lease_prevents_two_executors(self):
        first = self.create()
        second = self.store.create(self.spec, "second")["job_id"]
        entered, release = threading.Event(), threading.Event()
        def execute(*_):
            entered.set()
            self.assertTrue(release.wait(5))
            return success()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.store.tick, first, executor=execute)
            self.assertTrue(entered.wait(5))
            reopened = scheduler.RecurringStore(self.base / "state", clock=self.clock)
            self.assertEqual(reopened.tick(second, executor=lambda *_: self.fail("overlap"))["state"], "busy")
            release.set()
            self.assertEqual(pending.result(5)["run"]["state"], "succeeded")
        self.assertEqual(self.store.tick(second, executor=success)["run"]["state"], "succeeded")

    def test_interrupted_reserved_launch_is_uncertain_never_replayed(self):
        identifier = self.create()
        def die(*_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.store.tick(identifier, executor=die)
        reopened = scheduler.RecurringStore(self.base / "state", clock=self.clock)
        result = reopened.tick(identifier, executor=lambda *_: self.fail("replay"))
        self.assertEqual(result["state"], "uncertain")
        self.assertFalse(result["enabled"])
        self.assertEqual(reopened.list_runs()[0]["attempt_records"][0]["state"], "uncertain")
        with self.assertRaises(ValueError):
            reopened.resume(identifier)

    def test_executor_exception_does_not_guess_no_side_effects(self):
        identifier = self.create()
        def fail(*_):
            raise OSError("could be after a mutation")
        result = self.store.tick(identifier, executor=fail)
        self.assertEqual(result["run"]["state"], "uncertain")
        self.assertFalse(result["enabled"])
        self.assertEqual(result["run"]["result"]["error_type"], "OSError")

    def test_non_replay_safe_failure_pauses_job(self):
        identifier = self.create()
        result = self.store.tick(identifier, executor=lambda *_: {"status": "retryable_failure", "replay_safe": False})
        self.assertEqual(result["run"]["state"], "uncertain")
        self.assertFalse(result["enabled"])

    def test_exhausted_finite_job_cannot_be_resumed(self):
        identifier = self.create(max_runs=1)
        result = self.store.tick(identifier, executor=success)
        self.assertEqual(result["state"], "exhausted")
        with self.assertRaises(ValueError):
            self.store.resume(identifier)

    def test_modified_spec_fingerprint_rejected(self):
        identifier = self.create()
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE jobs SET spec=? WHERE job_id=?", (json.dumps({**self.spec, "kind": "other"}), identifier))
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
        with self.assertRaisesRegex(ValueError, "specification changed"):
            self.store.status(identifier)

    def test_completion_pagination_does_not_skip_late_retry(self):
        first = self.create()
        second = self.store.create(self.spec, "second")["job_id"]
        self.store.tick(first, executor=failure)
        self.store.tick(second, executor=success)
        page = self.store.list_runs(limit=1, after_sequence=0, ascending=True, terminal_only=True)
        self.assertEqual(page[0]["job_id"], second)
        self.clock.advance(2)
        self.store.tick(first, executor=success)
        next_page = self.store.list_runs(after_sequence=page[0]["sequence"], ascending=True)
        self.assertEqual(len(next_page), 1)
        self.assertEqual(next_page[0]["job_id"], first)
        self.assertGreater(next_page[0]["sequence"], page[0]["sequence"])
        self.assertEqual(len(self.store.list_runs(terminal_only=True)), 2)

    def test_deadline_does_not_accept_late_success(self):
        identifier = self.create(attempt_timeout_seconds=5)
        def late(*_):
            self.clock.advance(6)
            return success()
        result = self.store.tick(identifier, executor=late)
        self.assertEqual(result["run"]["state"], "failed")
        self.assertEqual(result["run"]["result"]["reason"], "attempt_deadline_exceeded")

    def test_lease_rejects_fifo_without_blocking(self):
        path = self.store.state_dir / "execution.lock"
        os.mkfifo(path, 0o600)
        with self.assertRaises(ValueError):
            self.store.tick(executor=success)

    def test_input_manifest_cannot_drop_a_pinned_file(self):
        (self.base / "a.txt").write_text("source")
        task = {"prompt": "Inspect", "workdir": str(self.base), "input_files": ["a.txt"]}
        directory = self.base / "input-check"
        directory.mkdir()
        _, manifest = scheduler._capture_inputs(task, directory)
        manifest["files"] = {}
        (directory / "input-manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            scheduler._capture_inputs(task, directory)

    def test_outcome_cannot_claim_independent_acceptance(self):
        identifier = self.create()
        result = self.store.tick(identifier, executor=lambda *_: {**success(), "independently_accepted": True})
        self.assertFalse(result["run"]["result"]["independently_accepted"])

    def test_input_snapshot_reused_across_fallback(self):
        (self.base / "source.txt").write_text("first source")
        task = {"prompt": "Inspect", "workdir": str(self.base), "input_files": ["source.txt"]}
        directory = self.base / "occurrence"
        directory.mkdir()
        target, original = scheduler._capture_inputs(task, directory)
        (self.base / "source.txt").write_text("changed outside")
        target, second = scheduler._capture_inputs(task, directory)
        self.assertEqual(original, second)
        self.assertEqual((target / "source.txt").read_text(), "first source")
        (target / "source.txt").write_text("tamper")
        with self.assertRaisesRegex(ValueError, "Retained input changed"):
            scheduler._capture_inputs(task, directory)

    def test_input_symlink_and_fifo_rejected(self):
        real = self.base / "real.txt"
        real.write_text("private")
        (self.base / "link.txt").symlink_to(real)
        fifo = self.base / "pipe"
        os.mkfifo(fifo)
        for name in ("link.txt", "pipe"):
            with self.subTest(name=name):
                directory = self.base / ("capture-" + name)
                directory.mkdir()
                with self.assertRaises(ValueError):
                    scheduler._capture_inputs({"workdir": str(self.base), "input_files": [name]}, directory)

    def test_invalid_scope_and_limits_rejected(self):
        for changes in ({"interval_seconds": 0}, {"max_attempts": True}, {"total_timeout_seconds": float("nan")},
                        {"models": []}, {"unknown": True}, {"models": [{"backend": "fcc", "model": "omni", "auth": "api"}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scheduler.validate_spec({**self.spec, **changes})
        for files in (["../secret"], ["/secret"], ["x", "x"], [{}], ["./x"]):
            with self.subTest(files=files), self.assertRaises(ValueError):
                scheduler.validate_spec({**self.spec, "task": {**self.spec["task"], "input_files": files}})

    def test_duplicate_json_keys_are_rejected(self):
        path = self.base / "policy.json"
        path.write_text('{"enabled":true,"enabled":false}')
        with self.assertRaises(ValueError):
            scheduler.read_json(path)

    def test_state_symlink_and_shared_database_rejected(self):
        (self.base / "link-state").symlink_to(self.base / "state")
        with self.assertRaises(ValueError):
            scheduler.RecurringStore(self.base / "link-state")
        self.store.path.chmod(0o644)
        with self.assertRaises(ValueError):
            scheduler.RecurringStore(self.base / "state")
        self.store.path.chmod(0o600)

    def test_progress_records_have_frozen_route_and_attempt(self):
        identifier = self.create()
        events = []
        self.store.tick(identifier, executor=success, progress=events.append)
        self.assertEqual([event["event"] for event in events], ["attempt_started", "attempt_finished"])
        self.assertEqual(events[0]["model"]["model"], "omni")
        self.assertEqual(events[0]["attempt"], 1)


class ModelAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.fake = self.base / "fake-runtime"
        (self.fake / "bin").mkdir(parents=True)
        self.store = scheduler.RecurringStore(self.base / "state", root=self.fake)
        self.spec = {"kind": "model-analysis", "interval_seconds": 60,
                     "task": {"prompt": "A synthetic task.", "workdir": str(self.base), "input_files": []},
                     "models": [{"backend": "fcc", "model": "omni"}], "max_attempts": 1}

    def fixture(self, source):
        (self.fake / "bin/harness").write_text(source)

    def test_local_prelaunch_receipt_allows_next_route(self):
        self.fixture('''import json,os
v=json.loads(os.environ['CLAUDE_HARNESS_PRELAUNCH_RECEIPT'])
r={**v['contract'],'status':'prelaunch_failed','worker_launch_attempted':False,'error_type':'ValueError'}
os.write(v['descriptor']['fd'],json.dumps(r).encode())
raise SystemExit(2)
''')
        self.spec["max_attempts"] = 2
        self.spec["backoff_seconds"] = 1
        identifier = self.store.create(self.spec, "preflight")["job_id"]
        result = self.store.tick(identifier)
        self.assertEqual(result["state"], "retry_wait")
        receipt = result["run"]["attempt_records"][0]["result"]
        self.assertTrue(receipt["replay_safe"])
        self.assertEqual(receipt["reason"], "prelaunch_rejected")

    def test_missing_runner_receipt_never_replayed(self):
        self.fixture('raise SystemExit(2)\n')
        identifier = self.store.create(self.spec, "missing")["job_id"]
        result = self.store.tick(identifier)
        self.assertEqual(result["run"]["state"], "uncertain")
        self.assertFalse(result["enabled"])

    def test_actual_subprocess_contract_limits_tools_and_retains_identity(self):
        self.fixture('''import json,os,sys
from pathlib import Path
args=sys.argv[1:]
def arg(name): return args[args.index(name)+1]
root=Path(__file__).resolve().parents[1]
(root/'observed.json').write_text(json.dumps({'argv':args,'telegram_present':any('TELEGRAM' in k or k.startswith(('TG_', 'GH_', 'GITHUB_')) for k in os.environ)}))
r=root/'.runs'/arg('--run-id');r.mkdir(parents=True)
result={'status':'completed','task_outcome':'succeeded','worker_report':{'outcome':'succeeded'},'report_error':None,'cleanup':{'cleanup_complete':True,'owned_group_stopped':True},'liveness':{'sealed':True,'all_closed':True}}
(r/'result.json').write_text(json.dumps(result))
(r/'status.json').write_text(json.dumps({'run_id':arg('--run-id'),'status':'completed','exit_code':0,'backend':'fcc','liveness':{'sealed':True,'all_closed':True},'model_selection':{'model':arg('--model')}}))
''')
        (self.base / "source.txt").write_text("A fixture source.")
        self.spec["task"]["input_files"] = ["source.txt"]
        self.spec["task"]["max_turns"] = 12
        identifier = self.store.create(self.spec, "contract")["job_id"]
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "synthetic-secret", "TG_BOT_TOKEN": "another-synthetic-secret", "TG_CHAT_ID": "123", "GH_TOKEN": "synthetic-gh-token", "GITHUB_TOKEN": "synthetic-github-token", "GH_CONFIG_DIR": "/synthetic/private-gh"}):
            result = self.store.tick(identifier)
        self.assertEqual(result["run"]["state"], "succeeded")
        observed = json.loads((self.fake / "observed.json").read_text())
        self.assertFalse(observed["telegram_present"])
        args = observed["argv"]
        tools = args[args.index("--only-tools") + 1]
        self.assertEqual(tools, scheduler.EVIDENCE_TOOLS)
        self.assertNotIn("Bash", tools)
        self.assertEqual(args[args.index("--profile") + 1], "evidence")
        self.assertEqual(args[args.index("--max-turns") + 1], "12")
        prompt = Path(args[args.index("--task-file") + 1]).read_text()
        self.assertIn("Avoid repeating searches of evidence already read.", prompt)
        self.assertIn("Unknown or unobserved information is not evidence of absence.", prompt)
        self.assertIn("correct the reported fields using the validation feedback and retained evidence", prompt)
        self.assertIn("Use each observed source_id in evidence_claims with honest read_complete.", prompt)
        self.assertIn("Set citations: [] when not quoting.", prompt)
        self.assertIn("Never invent offsets or cite the entire input by default", prompt)
        self.assertIn("exact tool-returned UTF-8 byte ranges covering at most 2048 characters", prompt)
        self.assertIn("false or null metadata_current or code_scanning_current means freshness is not established, not zero findings.", prompt)
        self.assertIn("A false code_scanning_requested means scanning was outside the configured scope, not an outage or zero findings.", prompt)
        self.assertEqual(result["run"]["result"]["model_selection"], {"model": "omni"})
        self.assertIn("harness_run_id", result["run"]["result"])
        self.assertFalse(result["run"]["result"]["independently_accepted"])

    def test_worker_environment_cannot_control_scheduler_cli(self):
        result = subprocess.run([sys.executable, str(ROOT / "bin/harness-schedule"), "--state-dir", str(self.base / "blocked"), "list"],
                                env={**os.environ, "HARNESS_RUN_DIR": "synthetic"}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Delegated workers", result.stderr)
        self.assertFalse((self.base / "blocked").exists())


# The fixture supplies a synthetic Claude executable, but bin/harness itself and
# its ownership/cleanup/report processing execute unchanged in real subprocesses.
import test_native_runner as native_fixture


class RealNativeSchedulerTests(unittest.TestCase):
    setUp = native_fixture.NativeRunnerTests.setUp
    tearDown = native_fixture.NativeRunnerTests.tearDown

    def spec(self):
        return {"kind": "model-analysis", "interval_seconds": 60,
                "task": {"prompt": "A synthetic scheduled analysis.", "workdir": str(self.root), "input_files": []},
                "models": [{"backend": "claude-native", "model": "sonnet"},
                           {"backend": "claude-native", "model": "haiku"}],
                "backoff_seconds": 1, "attempt_timeout_seconds": 10}

    def test_real_native_runner_verifies_inherited_lease_cleanup(self):
        store = scheduler.RecurringStore(self.root / "schedule-state", root=self.root)
        job = store.create(self.spec(), "native-real")["job_id"]
        with mock.patch.dict(os.environ, {**self.env, "PATH": str(self.root) + os.pathsep + self.env["PATH"]}, clear=True):
            result = store.tick(job)
        self.assertEqual(result["run"]["state"], "succeeded", result)
        report = result["run"]["result"]
        run_dir = self.root / ".runs" / report["harness_run_id"]
        receipt = json.loads((run_dir / "result.json").read_text())
        self.assertTrue(receipt["cleanup"]["cleanup_complete"])
        self.assertTrue(receipt["cleanup"]["owned_group_stopped"])
        command = json.loads((run_dir / "command.json").read_text())
        self.assertTrue(command["report_only"])
        self.assertEqual(command["selected_tools"], [])
        self.assertFalse(report["independently_accepted"])

    def test_real_native_closed_failure_switches_to_next_model(self):
        source = self.fixture.read_text()
        source = source.replace("task = sys.stdin.read()", "task = sys.stdin.read()\nif '--model' in sys.argv and sys.argv[sys.argv.index('--model')+1] == 'sonnet':\n    sys.exit(7)")
        self.fixture.write_text(source)
        store = scheduler.RecurringStore(self.root / "schedule-state", root=self.root)
        job = store.create(self.spec(), "native-fallback")["job_id"]
        environment = {**self.env, "PATH": str(self.root) + os.pathsep + self.env["PATH"]}
        with mock.patch.dict(os.environ, environment, clear=True):
            first = store.tick(job)
            self.assertEqual(first["state"], "retry_wait", first)
            store.clock = lambda: time.time() + 2
            second = store.tick(job)
        self.assertEqual(second["run"]["state"], "succeeded", second)
        self.assertEqual([attempt["model"]["model"] for attempt in second["run"]["attempt_records"]], ["sonnet", "haiku"])


if __name__ == "__main__":
    unittest.main()
