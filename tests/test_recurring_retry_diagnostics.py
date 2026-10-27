"""Bounded retry receipts and stable inspection, without provider calls."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import recurring_analysis
import recurring_tasks as scheduler


class RetainedRetryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.now = 10000.0
        self.store = scheduler.RecurringStore(self.base / "state", clock=lambda: self.now)
        source = self.store.create({"kind": "github-maintenance", "interval_seconds": 3600,
            "task": {"owners": ["fixture"]}}, "inventory")["job_id"]
        directory = self.store.state_dir / "project-reviews" / source / "fixture" / "repository"
        directory.mkdir(parents=True)
        self.job = self.store.create({"kind": "model-analysis", "interval_seconds": 60,
            "task": {"prompt": recurring_analysis.PROMPT, "workdir": str(directory),
                     "input_files": ["github-evidence.json"]},
            "models": [{"backend": "fcc", "model": "omni"}], "max_attempts": 2,
            "backoff_seconds": 1}, "github-review-" + "1" * 64)["job_id"]

    def test_retry_exhaustion_preserves_actual_reason_and_trusted_counts(self):
        def rejected(*_):
            return {"status": "retryable_failure", "replay_safe": True, "reason": "prelaunch_rejected",
                    "final_attempt_reason": "forged", "host_notification": {"attempts": 99}}
        first = self.store.tick(self.job, executor=rejected)
        self.assertEqual(first["state"], "retry_wait")
        self.assertEqual(self.store.list_runs(terminal_only=True), [])
        self.now += 1
        run = self.store.tick(self.job, executor=rejected)["run"]
        self.assertEqual(run["state"], "failed")
        self.assertEqual(run["result"]["reason"], "attempts_or_time_exhausted")
        self.assertEqual(run["result"]["final_attempt_reason"], "prelaunch_rejected")
        decision = run["result"]["host_notification"]
        self.assertEqual(decision["version"], 3)
        self.assertEqual((decision["attempts"], decision["max_attempts"]), (2, 2))
        self.assertEqual(decision["last_attempt_reason"], "prelaunch_rejected")
        self.assertEqual(decision["retry_state"], "exhausted")
        self.assertFalse(self.store.tick(self.job, executor=lambda *_: self.fail("replayed"))["dispatched"])

    def test_closure_failure_retains_allowlisted_detail_and_pauses(self):
        run = self.store.tick(self.job, executor=lambda *_: {"status": "uncertain", "replay_safe": False,
            "reason": "worker_closure_unverified", "cleanup_reason": "process_inspection_unavailable"})["run"]
        decision = run["result"]["host_notification"]
        self.assertEqual(decision["cleanup_reason"], "process_inspection_unavailable")
        self.assertEqual(decision["retry_state"], "paused")
        self.assertEqual((decision["attempts"], decision["max_attempts"]), (1, 2))
        self.assertFalse(self.store.status(self.job)["enabled"])

    def resume_after_verified_stop(self, run):
        evidence = self.base / (run["run_id"] + ".txt")
        evidence.write_text("Synthetic host verification: owned workers and proxy stopped.")
        evidence.chmod(0o600)
        self.store.reconcile_model(self.job, run["run_id"], evidence, workers_stopped=True)
        self.store.resume(self.job)
        self.now += 60

    def closure_failure(self, cleanup_reason):
        return self.store.tick(self.job, executor=lambda *_: {"status": "uncertain", "replay_safe": False,
            "reason": "worker_closure_unverified", "cleanup_reason": cleanup_reason})["run"]

    def test_v3_same_closure_subtype_stays_quiet_but_changed_subtype_notifies(self):
        first = self.closure_failure("process_inspection_unavailable")
        self.assertTrue(first["result"]["host_notification"]["notify"])
        self.resume_after_verified_stop(first)
        same = self.closure_failure("process_inspection_unavailable")
        self.assertFalse(same["result"]["host_notification"]["notify"])
        self.resume_after_verified_stop(same)
        changed = self.closure_failure("liveness_seal_failed")
        decision = changed["result"]["host_notification"]
        self.assertTrue(decision["notify"])
        self.assertEqual(decision["incident"]["cleanup_reason"], "liveness_seal_failed")
        self.assertEqual(self.store.inspect(first["run_id"])["result"], first["result"])

    def test_historical_v2_dedup_keeps_original_identity(self):
        first = self.closure_failure("process_inspection_unavailable")
        historical = dict(first["result"])
        historical["host_notification"] = {"version": 2, "policy": "inventory_owned_review",
            "notify": True, "reason": "review_incident",
            "incident": {"state": "uncertain", "reason": "worker_closure_unverified"}}
        with self.store._db() as db:
            db.execute("UPDATE runs SET result=? WHERE run_id=?", (json.dumps(historical), first["run_id"]))
        self.resume_after_verified_stop(first)
        changed = self.closure_failure("liveness_seal_failed")
        self.assertFalse(changed["result"]["host_notification"]["notify"])
        self.assertEqual(self.store.inspect(first["run_id"])["result"], historical)

    def test_inspect_keeps_old_occurrence_after_schedule_advances(self):
        execute = lambda *_: {"status": "succeeded", "replay_safe": True}
        old = self.store.tick(self.job, executor=execute)["run"]
        self.now += 60
        new = self.store.tick(self.job, executor=execute)["run"]
        self.assertNotEqual(old["run_id"], new["run_id"])
        self.assertEqual(self.store.inspect(old["run_id"]), old)
        command = [sys.executable, str(ROOT / "bin/harness-schedule"), "--state-dir",
                   str(self.store.state_dir), "inspect", old["run_id"]]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), old)
        self.assertEqual(self.store.status(self.job)["run"], new)

    def test_inspect_rejects_invalid_and_unknown_occurrence(self):
        for identifier in ("../result.json", self.job, "occurrence-" + "0" * 32, None):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.store.inspect(identifier)


class ModelReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.runtime = self.base / "runtime"
        (self.runtime / "bin").mkdir(parents=True)
        self.shift = 0
        self.store = scheduler.RecurringStore(self.base / "state", root=self.runtime,
                                              clock=lambda: time.time() + self.shift)
        self.spec = {"kind": "model-analysis", "interval_seconds": 60,
            "task": {"prompt": "Inspect the synthetic fixture.", "workdir": str(self.base), "input_files": []},
            "models": [{"backend": "fcc", "model": "omni"}, {"backend": "fcc", "model": "north"}],
            "max_attempts": 2, "backoff_seconds": 1}

    def fixture(self, extra=""):
        (self.runtime / "bin/harness").write_text('''import json,sys
from pathlib import Path
args=sys.argv[1:]
def arg(name): return args[args.index(name)+1]
run_id=arg('--run-id')
directory=Path(__file__).resolve().parents[1]/'.runs'/run_id
directory.mkdir(parents=True)
result={'status':'completed','task_outcome':'succeeded','worker_report':{'outcome':'succeeded'},'report_error':None,
        'cleanup':{'cleanup_complete':True,'owned_group_stopped':True},'liveness':{'sealed':True,'all_closed':True}}
status={'run_id':run_id,'status':'completed','exit_code':0,'backend':'fcc','model':arg('--model'),
        'liveness':{'sealed':True,'all_closed':True}}
''' + extra + '''
(directory/'result.json').write_text(json.dumps(result))
(directory/'status.json').write_text(json.dumps(status))
raise SystemExit(status['exit_code'])
''')

    def test_closed_report_failure_retries_and_retains_diagnostic(self):
        self.fixture("""if arg('--model') == 'omni':
    result.update(status='invalid_output', task_outcome='unverified', worker_report=None,
                  report_error='Synthetic report validation failure', diagnostic={'code':'invalid_report'})
    status.update(status='invalid_output', exit_code=1)
""")
        job = self.store.create(self.spec, "report-retry")["job_id"]
        first = self.store.tick(job)
        self.assertEqual(first["state"], "retry_wait")
        failed = first["run"]["attempt_records"][0]["result"]
        self.assertTrue(failed["replay_safe"])
        self.assertEqual(failed["diagnostic_code"], "invalid_report")
        self.assertEqual(failed["runner_status"], "invalid_output")
        self.shift = 2
        second = self.store.tick(job)
        self.assertEqual(second["run"]["state"], "succeeded")
        self.assertEqual(second["run"]["run_id"], first["run"]["run_id"])
        self.assertEqual(second["run"]["attempt_records"][0]["result"], failed)
        self.assertEqual([a["model"]["model"] for a in second["run"]["attempt_records"]], ["omni", "north"])
        self.assertFalse(second["run"]["result"]["independently_accepted"])

    def test_malformed_closure_records_keep_identity_and_do_not_retry(self):
        for index, extra in enumerate(("result['cleanup']=None", "result['cleanup']=[]",
                "result['liveness']=None", "status['liveness']=[]")):
            with self.subTest(extra=extra):
                self.fixture(extra)
                job = self.store.create(self.spec, f"malformed-{index}")["job_id"]
                value = self.store.tick(job)
                result = value["run"]["result"]
                self.assertEqual(value["run"]["state"], "uncertain")
                self.assertIn(result["reason"], {"worker_closure_unverified", "proxy_stream_closure_unverified"})
                self.assertIn("harness_run_id", result)
                self.assertEqual(result["runner_status"], "completed")
                self.assertFalse(value["enabled"])

    def test_cleanup_reason_is_preserved_without_overriding_failure(self):
        self.fixture("result['cleanup'].update(cleanup_complete=False, reason='liveness_seal_failed')")
        job = self.store.create(self.spec, "seal-failure")["job_id"]
        result = self.store.tick(job)["run"]["result"]
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(result["cleanup_reason"], "liveness_seal_failed")
        self.assertFalse(result["replay_safe"])

    def test_malformed_prelaunch_receipt_is_uncertain_with_run_identity(self):
        (self.runtime / "bin/harness").write_text('''import json,os
value=json.loads(os.environ['CLAUDE_HARNESS_PRELAUNCH_RECEIPT'])
os.write(value['descriptor']['fd'], b'[]')
raise SystemExit(2)
''')
        job = self.store.create(self.spec, "bad-prelaunch")["job_id"]
        result = self.store.tick(job)["run"]["result"]
        self.assertEqual(result["reason"], "invalid_prelaunch_receipt")
        self.assertEqual(result["status"], "uncertain")
        self.assertIn("harness_run_id", result)
        self.assertFalse(result["replay_safe"])


if __name__ == "__main__":
    unittest.main()
