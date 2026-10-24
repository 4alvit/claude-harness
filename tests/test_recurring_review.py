"""Independent adversarial checks for scheduler receipt and notification wiring."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import recurring_tasks as scheduler
import recurring_service as service


class IndependentRecurringReview(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.runtime = self.root / "runtime"
        (self.runtime / "bin").mkdir(parents=True)
        self.store = scheduler.RecurringStore(self.root / "state", root=self.runtime)
        self.spec = {"kind": "model-analysis", "interval_seconds": 60,
                     "task": {"prompt": "Report only synthetic input.", "workdir": str(self.root), "input_files": []},
                     "models": [{"backend": "claude-native", "model": "sonnet"}], "max_attempts": 2}

    def fixture(self, status_extra="", result_extra=""):
        (self.runtime / "bin/harness").write_text('''import json,os,sys
from pathlib import Path
args=sys.argv[1:]
def arg(name): return args[args.index(name)+1]
root=Path(__file__).resolve().parents[1]
(root/'observed.json').write_text(json.dumps({'secret_keys':[key for key in os.environ if key in ('TG_BOT_TOKEN','TG_CHAT_ID','TELEGRAM_BOT_TOKEN','TELEGRAM_CHAT_ID')]}))
run_id=arg('--run-id')
directory=root/'.runs'/run_id
directory.mkdir(parents=True)
result={'status':'completed','task_outcome':'succeeded','run_id':run_id,'worker_report':{'outcome':'succeeded'},'report_error':None,'cleanup':{'cleanup_complete':True,'owned_group_stopped':True}}
status={'status':'completed','run_id':run_id,'model':'sonnet','model_selection':{'model':'sonnet'},'backend':'claude-native','exit_code':0}
''' + status_extra + "\n" + result_extra + '''
(directory/'result.json').write_text(json.dumps(result))
(directory/'status.json').write_text(json.dumps(status))
''')

    def test_wrong_run_identity_cannot_produce_success_or_fallback(self):
        self.fixture("status['run_id']='19990101T000000Z-deadbeef'")
        job = self.store.create(self.spec, "wrong-identity")["job_id"]
        result = self.store.tick(job)
        self.assertEqual(result["run"]["state"], "uncertain")
        self.assertEqual(result["run"]["result"]["reason"], "runner_receipt_mismatch")
        self.assertFalse(result["enabled"])

    def test_conflicting_terminal_receipts_cannot_produce_success(self):
        self.fixture("status['status']='interrupted'")
        job = self.store.create(self.spec, "wrong-state")["job_id"]
        result = self.store.tick(job)
        self.assertEqual(result["run"]["state"], "uncertain")
        self.assertEqual(result["run"]["result"]["reason"], "runner_receipt_mismatch")

    def test_matching_native_receipts_can_complete_without_cloud_liveness(self):
        self.fixture()
        job = self.store.create(self.spec, "matching-receipt")["job_id"]
        self.assertEqual(self.store.tick(job)["run"]["state"], "succeeded")

    def test_telegram_environment_aliases_are_not_inherited_by_worker(self):
        self.fixture()
        job = self.store.create(self.spec, "secret-aliases")["job_id"]
        with mock.patch.dict(os.environ, {"TG_BOT_TOKEN": "synthetic", "TG_CHAT_ID": "123456789",
                                          "TELEGRAM_BOT_TOKEN": "synthetic", "TELEGRAM_CHAT_ID": "123456789"}):
            self.store.tick(job)
        self.assertEqual(json.loads((self.runtime / "observed.json").read_text())["secret_keys"], [])

    def test_human_summary_uses_persisted_run_state(self):
        summary = service.summarize_run({"job_id": "schedule-fixture", "state": "failed",
                                         "result": {"summary": "Provider unavailable"}})
        self.assertIn("failed", summary)
        self.assertNotIn("unknown", summary)

    def test_fcc_open_proxy_stream_is_not_replayed_after_process_exit(self):
        self.fixture("status.update(backend='fcc', model='omni', liveness={'sealed':True,'all_closed':False})",
                     "result['liveness']={'sealed':True,'all_closed':False}")
        self.spec["models"] = [{"backend": "fcc", "model": "omni"}]
        job = self.store.create(self.spec, "open-stream")["job_id"]
        result = self.store.tick(job)
        self.assertEqual(result["run"]["state"], "uncertain")
        self.assertEqual(result["run"]["result"]["reason"], "proxy_stream_closure_unverified")
        self.assertFalse(result["enabled"])

    def test_fcc_closed_proxy_stream_can_complete(self):
        self.fixture("status.update(backend='fcc', model='omni', liveness={'sealed':True,'all_closed':True})",
                     "result['liveness']={'sealed':True,'all_closed':True}")
        self.spec["models"] = [{"backend": "fcc", "model": "omni"}]
        job = self.store.create(self.spec, "closed-stream")["job_id"]
        self.assertEqual(self.store.tick(job)["run"]["state"], "succeeded")


if __name__ == "__main__":
    unittest.main()
