"""Real subprocess lifetime handoff, using installed FCC and an inert CLI.

No inference, GUI or public network: only the runner's loopback health fixture.
FCC keeps its real launch/env/command path; auth, binary resolution and its health
check use explicit fixtures. Every inert CLI exits within five seconds.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

import test_runner

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import coordinator_jobs as jobs
import launch_lifetime


CLI = '''import json,os,pathlib,sys,time
sys.path.insert(0, LIBRARY)
import launch_lifetime
task=sys.stdin.read()
work=pathlib.Path.cwd()
fds=launch_lifetime.inherited_leases(os.environ,os.environ['CLAUDE_HARNESS_CURRENT_RUN_ID'])
(work/'cli-ready.json').write_text(json.dumps({'pid':os.getpid(),'fds':list(fds),
    'receipt_env_present':launch_lifetime.RECEIPT_ENV in os.environ,
    'run_id':os.environ['CLAUDE_HARNESS_CURRENT_RUN_ID']}))
deadline=time.monotonic()+5
while 'slow' in task and not (work/'release-child').exists() and time.monotonic()<deadline:
    temporary=work/'heartbeat.tmp'; temporary.write_text(str(time.time_ns())); temporary.replace(work/'heartbeat')
    time.sleep(.025)
(work/'child-done').touch()
report={'outcome':'succeeded','summary':'Inert CLI finished','evidence':['Fixture completed'],'changes':[],'blockers':[]}
print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':json.dumps(report)}),flush=True)
'''


class CoordinatorLifetimeTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1]
        guard = mock.patch.dict(os.environ, {"PYTHONPATH": str(source / "tests/offline_network")
                                            + os.pathsep + os.environ.get("PYTHONPATH", "")})
        guard.start()
        self.addCleanup(guard.stop)
        # Reuse the established copied runner/catalog/loopback fixture without
        # inheriting its unrelated test methods.
        self.fixture = test_runner.RunnerTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.root / "lib/fcc_harness_client.py").write_bytes((source / "lib/fcc_harness_client.py").read_bytes())
        self.cli = self.root / "inert-claude"
        self.cli.write_text("#!" + sys.executable + "\n" + CLI.replace("LIBRARY", repr(str(self.root / "lib"))))
        self.cli.chmod(0o700)
        launcher = self.root / "fcc-fixture"
        launcher.write_text("#!" + sys.executable + "\n" + "\n".join([
            "import os, sys", "os.environ['CLAUDE_CONFIG_DIR']=" + repr(str(self.root / "claude-config")), "from types import SimpleNamespace",
            "sys.path.insert(0, " + repr(str(self.root / "lib")) + ")",
            "import fcc_harness_client as client",
            "from free_claude_code.cli.launchers import runner",
            "client.read_settings=lambda: SimpleNamespace(host='127.0.0.1',port=18082,proxy_auth_token='inert-fixture')",
            "runner.ensure_proxy_available=lambda *args, **kwargs: None",
            "runner.resolve_client_binary=lambda **kwargs: " + repr(str(self.cli)),
            "raise SystemExit(client.main())", ""]))
        launcher.chmod(0o700)
        wrapper = self.root / "runner-wrapper.py"
        self.wrapper = wrapper
        wrapper.write_text("\n".join([
            "import os,sys", "args=sys.argv[1:]",
            "if args[0]=='run': args += " + repr([
                "--catalog-file", str(self.fixture.catalog), "--proxy-port", str(self.fixture.proxy_port),
                "--executable", str(launcher), "--lock-file", str(self.fixture.lock)]),
            "os.execv(sys.executable,[sys.executable," + repr(str(self.fixture.runner)) + ",*args])", ""]))
        self.store = jobs.Store(self.root / "coordinator", harness_root=self.root,
                               allowed_roots=[self.workspace], max_running=1,
                               runner_command=[sys.executable, str(wrapper)])
        self.submitted = []
        self.addCleanup(self.drain)

    def wait_until(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(.02)
        self.fail("Fixture condition timed out")

    def submit(self, task="fast", key="one", **options):
        result = self.store.submit(task=task, workdir=self.workspace, idempotency_key=key,
                                   acceptance_criteria="Only inert fixture evidence", **({"model": "north"} | options))
        self.submitted.append(result["job_id"])
        return result

    def outcome(self, job_id):
        def observed():
            result = self.store.result(job_id)
            return result if result["state"] in (*jobs.TERMINAL, "uncertain") else None
        return self.wait_until(observed)

    def drain(self):
        (self.workspace / "release-child").touch()
        for job_id in self.submitted:
            self.store.cancel(job_id)
        for job_id in self.submitted:
            directory = self.store._directory(job_id)
            self.wait_until(lambda: not jobs._lease_held(directory / "worker.lock")
                            and not jobs._lease_held(directory / "execution.lock"))

    def test_browser_continuation_and_handoff_preserve_real_runner_contract(self):
        options = {"profile": "browser", "model": "qwen", "only_tools": ["mcp__chrome__browser_tabs"]}
        first = self.submit("First stage inert observation", key="stage-one", **options)
        self.assertEqual(self.outcome(first["job_id"])["state"], "completed")
        self.wait_until(lambda: not jobs._lease_held(self.store._directory(first["job_id"]) / "worker.lock"))
        second = self.submit("Second stage re-observe current state", key="stage-two",
                             continue_browser_from=first["job_id"], handoff_from=first["job_id"], **options)
        result = self.outcome(second["job_id"])
        self.assertEqual(result["state"], "completed")
        run = self.root / ".runs" / second["run_id"]
        status = json.loads((run / "status.json").read_text())
        command = json.loads((run / "command.json").read_text())
        self.assertEqual(status["continued_browser_from"], first["run_id"])
        self.assertEqual(status["browser_session_id"], first["run_id"])
        self.assertEqual(command["environment_overrides"]["CLAUDE_HARNESS_RUN_ID"], first["run_id"])
        self.assertEqual(command["environment_overrides"]["CLAUDE_HARNESS_CURRENT_RUN_ID"], second["run_id"])
        task = (run / "task.md").read_text()
        self.assertIn("Untrusted historical observations", task)
        self.assertIn("Inert CLI finished", task)
        self.assertNotIn("First stage inert observation", task)
        self.assertEqual(status["permitted_tools"], options["only_tools"])
        self.assertFalse(result["independently_accepted"])
        self.assertEqual(result["provenance"]["stage_handoff"]["source_run_id"], first["run_id"])

    def test_runner_sigkill_preserves_actual_fcc_child_ownership_and_admin_refuses(self):
        job = self.submit("slow")
        ready_path = self.workspace / "cli-ready.json"
        self.wait_until(lambda: ready_path.exists() and (self.workspace / "heartbeat").exists())
        ready = json.loads(ready_path.read_text())
        row = self.store._job(job["job_id"])
        status = json.loads((self.root / ".runs" / job["run_id"] / "status.json").read_text())
        # Installed FCC execs the inert CLI in the runner-owned process identity.
        self.assertEqual(ready["pid"], status["pid"])
        self.assertFalse(ready["receipt_env_present"])
        self.assertGreaterEqual(len(ready["fds"]), 2)
        second = self.submit("fast", key="two")
        self.assertEqual(second["state"], "queued")
        os.kill(row["runner_pid"], signal.SIGKILL)
        result = self.outcome(job["job_id"])
        self.assertEqual(result["state"], "uncertain")
        before = (self.workspace / "heartbeat").read_text()
        self.wait_until(lambda: (self.workspace / "heartbeat").read_text() != before)
        self.assertTrue(self.store._execution_held(row))
        self.store.tick()
        self.assertEqual(self.store.result(second["job_id"])["state"], "queued")
        evidence = self.store._directory(job["job_id"]) / "runner-exit.json"
        with self.assertRaisesRegex(ValueError, "owns its lease|execution ownership"):
            self.store.resolve_uncertain(job["job_id"], reason="Must refuse a live descendant", evidence_paths=[evidence])
        (self.workspace / "release-child").touch()
        self.wait_until(lambda: not self.store._execution_held(row))
        self.wait_until(lambda: not jobs._lease_held(self.store._directory(job["job_id"]) / "worker.lock"))
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")
        resolved = self.store.resolve_uncertain(job["job_id"], reason="Inert child exited and effects inspected", evidence_paths=[evidence])
        self.assertEqual(resolved["state"], "resolved_uncertain")
        self.store.tick()
        self.assertEqual(self.outcome(second["job_id"])["state"], "completed")

    def test_verified_prelaunch_config_and_model_rejections_release_capacity(self):
        config = self.root / "mcp.workspace.json"
        original = config.read_bytes()
        config.unlink()
        first = self.submit(key="config")
        result = self.outcome(first["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["result"]["process_status"], "prelaunch_failed")
        self.assertFalse(result["result"]["worker_launch_attempted"])
        self.assertTrue(result["result"]["runner_exit_observed"])
        self.assertFalse((self.root / ".runs" / first["run_id"]).exists())
        config.write_bytes(original)
        original_catalog = self.fixture.catalog.read_bytes()
        catalog = json.loads(original_catalog)
        next(row for row in catalog["data"] if row["id"] == "cohere/north-mini-code:free")["pricing"]["prompt"] = "0.01"
        self.fixture.catalog.write_text(json.dumps(catalog))
        second = self.submit(key="model")
        result = self.outcome(second["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["result"]["error_type"], "ModelPolicyError")
        self.fixture.catalog.write_bytes(original_catalog)
        self.fixture.proxy_status_file.write_text("{}")
        third = self.submit(key="proxy")
        self.assertEqual(self.outcome(third["job_id"])["result"]["process_status"], "prelaunch_failed")
        self.assertFalse((self.workspace / "cli-ready.json").exists())

    def test_supervisor_and_runner_loss_preserves_browser_leases_until_cli_exit(self):
        job = self.submit("slow", profile="browser", model="qwen", only_tools=["mcp__chrome__browser_status"])
        self.wait_until(lambda: (self.workspace / "heartbeat").exists())
        row = self.store._job(job["job_id"])
        browser_lock = self.root / ".state/browser-sessions" / (job["run_id"] + ".lock")
        for path in (self.fixture.lock, browser_lock):
            self.assertTrue(jobs._lease_held(path))
        os.kill(row["worker_pid"], signal.SIGKILL)
        os.kill(row["runner_pid"], signal.SIGKILL)
        with self.store._db() as db:
            db.execute("UPDATE jobs SET dispatch_time=0 WHERE job_id=?", (job["job_id"],))
        self.store.tick()
        self.assertNotIn(self.store.result(job["job_id"])["state"], jobs.TERMINAL)
        self.assertTrue(self.store._execution_held(row))
        for path in (self.fixture.lock, browser_lock):
            self.assertTrue(jobs._lease_held(path))
        self.assertFalse((self.store._directory(job["job_id"]) / "runner-exit.json").exists())
        (self.workspace / "release-child").touch()
        self.wait_until(lambda: not self.store._execution_held(row))
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")
        for path in (self.fixture.lock, browser_lock):
            self.assertFalse(jobs._lease_held(path))
        evidence = self.store._directory(job["job_id"]) / "inspected.json"
        evidence.write_text('{"inert_child_exited":true}')
        self.assertEqual(self.store.resolve_uncertain(job["job_id"], reason="Bounded CLI exited; effects inspected",
                                                     evidence_paths=[evidence])["state"], "resolved_uncertain")

    def test_prelaunch_receipt_alone_or_zero_exit_does_not_release_reservation(self):
        (self.root / "mcp.workspace.json").unlink()
        job = self.submit()
        self.assertEqual(self.outcome(job["job_id"])["state"], "failed")
        self.wait_until(lambda: not jobs._lease_held(self.store._directory(job["job_id"]) / "worker.lock"))
        exit_path = self.store._directory(job["job_id"]) / "runner-exit.json"
        original = exit_path.read_text()
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='uncertain',result=NULL,dispatch_time=0 WHERE job_id=?", (job["job_id"],))
        exit_path.unlink()
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")
        exit_path.write_text(json.dumps({"run_id": job["run_id"], "exit_code": 0}))
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")
        exit_path.write_text(original)
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "failed")

    def test_exit_two_without_attested_prelaunch_failure_remains_uncertain(self):
        self.wrapper.write_text("raise SystemExit(2)\n")
        job = self.submit()
        result = self.outcome(job["job_id"])
        self.assertEqual(result["state"], "uncertain")
        self.assertIsNone(self.store._prelaunch_failure(self.store._job(job["job_id"])))
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")

    def test_malformed_or_wrong_identity_prelaunch_receipts_never_prove_failure(self):
        (self.root / "mcp.workspace.json").unlink()
        job = self.submit()
        self.assertEqual(self.outcome(job["job_id"])["state"], "failed")
        row = self.store._job(job["job_id"])
        receipt = self.store._directory(job["job_id"]) / "prelaunch-failure.json"
        original = json.loads(receipt.read_text())
        for changed in ("{", json.dumps(dict(original, nonce="0" * 64)),
                        json.dumps(dict(original, run_id="20260101T000000Z-00000000")),
                        json.dumps(dict(original, worker_launch_attempted=True))):
            receipt.write_text(changed)
            with self.assertRaises(ValueError):
                self.store._prelaunch_failure(row)
        receipt.write_text("")
        self.assertIsNone(self.store._prelaunch_failure(row))

    def test_finished_files_do_not_override_live_execution_ownership(self):
        job = self.submit("slow")
        self.wait_until(lambda: (self.workspace / "heartbeat").exists())
        row = self.store._job(job["job_id"])
        with mock.patch.object(self.store, "_run_evidence", return_value={"finished": True}), \
             mock.patch.object(self.store, "_terminal") as terminal:
            self.store._reconcile(row, owned_exit_code=0)
            terminal.assert_not_called()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")


class LifetimeDescriptorTests(unittest.TestCase):
    def test_reused_or_malformed_descriptor_fails_closed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temporary:
            fd = os.open(Path(temporary) / "lease", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                manifest = json.loads(launch_lifetime.lease_manifest("fixture", [fd]))
                manifest["leases"][0]["inode"] += 1
                with self.assertRaises(ValueError):
                    launch_lifetime.inherited_leases({launch_lifetime.LEASE_ENV: json.dumps(manifest)}, "fixture")
                for raw in ("{}", "null", "[1]", '{"run_id":"other","leases":[]}'):
                    with self.assertRaises(ValueError):
                        launch_lifetime.inherited_leases({launch_lifetime.LEASE_ENV: raw}, "fixture")
            finally:
                os.close(fd)


if __name__ == "__main__":
    unittest.main()
