"""Offline coordinator lifecycle tests with a separate fake harness process."""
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
import coordinator_jobs as jobs
import model_policy

FAKE_RUNNER = r'''
import argparse, json, os, pathlib, sys, time
root = pathlib.Path(__file__).parent
parser = argparse.ArgumentParser()
parser.add_argument('command')
parser.add_argument('id', nargs='?')
parser.add_argument('--run-id')
parser.add_argument('--task-file')
parser.add_argument('--workdir')
parser.add_argument('--profile')
parser.add_argument('--only-tools')
parser.add_argument('--timeout')
parser.add_argument('--max-turns')
parser.add_argument('--max-output-tokens')
parser.add_argument('--model')
parser.add_argument('--backend')
parser.add_argument('--auth')
parser.add_argument('--wait')
a = parser.parse_args()
run = root / '.runs' / (a.run_id or a.id)
if a.command == 'stop':
    (run / 'cancel').touch()
    sys.exit(0)
if a.command == 'status':
    value = json.loads((run / 'status.json').read_text())
    try:
        os.kill(value['controller_pid'], 0)
        value['controller_live'] = True
    except OSError:
        value['controller_live'] = False
    print(json.dumps(value))
    sys.exit(0)
run.mkdir(parents=True)
task = pathlib.Path(a.task_file).read_text()
(run / 'task.md').write_text(task)
status = {'run_id': a.run_id, 'workdir': a.workdir, 'profile': a.profile,
          'controller_pid': os.getpid(), 'status': 'running', 'permitted_tools': a.only_tools.split(','),
          'model': a.model, 'backend': a.backend or 'fcc', 'auth': a.auth, 'max_turns': int(a.max_turns), 'timeout_seconds': float(a.timeout),
          'output_token_budget': int(a.max_output_tokens) if a.max_output_tokens else 81920}
def write(name, value):
    temporary = run / (name + '.tmp')
    temporary.write_text(json.dumps(value))
    temporary.replace(run / name)
write('status.json', status)
with (root / 'launches').open('a') as stream:
    stream.write(a.run_id + '\n')
if 'mutate' in task:
    pathlib.Path(a.workdir, 'changed.txt').write_text('isolated change')
finish = time.monotonic() + (1.0 if 'slow' in task else 0.1)
while time.monotonic() < finish and not (run / 'cancel').exists():
    time.sleep(.02)
state = 'cancelled' if (run / 'cancel').exists() else 'failed' if 'failure' in task else 'completed'
status.update(status=state, exit_code=0 if state == 'completed' else 1)
write('status.json', status)
write('result.json', {'status': state, 'task_outcome': 'succeeded', 'reason': 'fake runner finished',
                     'worker_report': {'outcome': 'succeeded', 'summary': 'fixture',
                                       'evidence': ['observed'], 'changes': [], 'blockers': []}})
print(json.dumps(status))
if 'late-exit' in task:
    sys.exit(7)
'''


class EvidenceReadTests(unittest.TestCase):
    def test_reader_enforces_utf8_byte_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "evidence.json"
            raw = '{"text":"é"}'.encode("utf-8")
            path.write_bytes(raw)
            self.assertEqual(jobs._read_json(path, len(raw)), {"text": "é"})
            with self.assertRaisesRegex(ValueError, "bounded regular evidence"):
                jobs._read_json(path, len(raw) - 1)

    def test_reader_rejects_growth_after_descriptor_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "evidence.json"
            path.write_text("{}")
            original_fstat = os.fstat
            changed = False

            def grow_after_stat(fd):
                nonlocal changed
                value = original_fstat(fd)
                if not changed:
                    changed = True
                    path.write_text(json.dumps({"text": "x" * 4096}))
                return value

            with mock.patch.object(os, "fstat", side_effect=grow_after_stat):
                with self.assertRaisesRegex(ValueError, "Evidence file changed"):
                    jobs._read_json(path, 20)
            self.assertTrue(changed)

    def test_reader_rejects_same_size_rewrite_after_descriptor_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "evidence.json"
            path.write_text('{"n":1}')
            original_fstat = os.fstat
            changed = False

            def rewrite_after_stat(fd):
                nonlocal changed
                value = original_fstat(fd)
                if not changed:
                    changed = True
                    path.write_text('{"n":2}')
                    os.utime(path, ns=(value.st_atime_ns, value.st_mtime_ns + 1_000_000_000))
                return value

            with mock.patch.object(os, "fstat", side_effect=rewrite_after_stat):
                with self.assertRaisesRegex(ValueError, "Evidence file changed"):
                    jobs._read_json(path)
            self.assertTrue(changed)

    def test_replacement_at_open_cannot_follow_link_wait_for_fifo_or_leak_descriptor(self):
        # Bound this in a separate process: an ordinary blocking open of the
        # replacement FIFO would otherwise hang the complete regression suite.
        script = r'''
import os, sys
from pathlib import Path
from unittest import mock
sys.path.insert(0, sys.argv[1])
import coordinator_jobs as jobs
root = Path(sys.argv[2])
path = root / "evidence.json"
target = root / "target.json"
target.write_text('{"private":"must-not-be-followed"}')
original_open = os.open
for kind in ("fifo", "symlink", "directory"):
    path.write_text("{}")
    opened = []
    def replace_before_open(name, *args, **kwargs):
        if Path(name) == path:
            path.unlink()
            if kind == "fifo":
                os.mkfifo(path)
            elif kind == "directory":
                path.mkdir()
            else:
                path.symlink_to(target)
        fd = original_open(name, *args, **kwargs)
        opened.append(fd)
        return fd
    with mock.patch.object(os, "open", side_effect=replace_before_open):
        try:
            jobs._read_json(path)
        except (OSError, ValueError):
            pass
        else:
            raise AssertionError("Replacement evidence must be rejected")
    for fd in opened:
        try:
            os.fstat(fd)
        except OSError:
            pass
        else:
            raise AssertionError("Rejected evidence descriptor must be closed")
    path.rmdir() if kind == "directory" else path.unlink()
'''
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run([sys.executable, "-c", script,
                                     str(Path(jobs.__file__).parent), temporary],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)


class CoordinatorJobsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.harness = self.root / "harness"
        self.harness.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.runner = self.harness / "fake.py"
        self.runner.write_text(FAKE_RUNNER)
        self.state = self.root / "state"
        self.store = self.make_store()

    def make_store(self, max_running=2):
        return jobs.Store(self.state, harness_root=self.harness, allowed_roots=[self.workspace],
                          max_running=max_running, runner_command=[sys.executable, str(self.runner)])

    def tearDown(self):
        # Cancel known jobs and wait for owned workers before removing fixtures.
        for row in self.store.list():
            self.store.cancel(row["job_id"])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            rows = self.store.list()
            if all(row["state"] in jobs.TERMINAL or row["state"] == "uncertain" for row in rows):
                held = [jobs._lease_held(self.store._directory(row["job_id"]) / "worker.lock") for row in rows]
                if not any(held):
                    break
            self.store.tick()
            time.sleep(.05)
        self.temp.cleanup()

    def submit(self, task="read fixture", key="one", **kwargs):
        return self.store.submit(task=task, workdir=self.workspace, idempotency_key=key, **kwargs)

    def finished(self, job_id, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.store.tick()
            result = self.store.result(job_id)
            if result["state"] in jobs.TERMINAL:
                return result
            time.sleep(.05)
        directory = self.store._directory(job_id)
        diagnostics = []
        for name in ("worker.log", "runner.stderr"):
            path = directory / name
            if path.is_file() and not path.is_symlink():
                with path.open("rb") as stream:
                    stream.seek(0, os.SEEK_END)
                    size = stream.tell()
                    stream.seek(max(0, size - 4000))
                    tail = stream.read(4000).decode("utf-8", errors="replace")
                diagnostics.append(f"{name} tail:\n{tail}")
        detail = "\n".join(diagnostics)
        self.fail(f"Job failed to finish: {result}" + (f"\n{detail}" if detail else ""))

    def started(self, job_id):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = self.store._job(job_id)
            if row["runner_pid"] and (self.harness / ".runs" / row["run_id"] / "status.json").exists():
                return row
            time.sleep(.02)
        self.fail("Runner never started")

    def test_durable_idempotent_result_and_cursor(self):
        submitted = self.submit()
        self.store = self.make_store()
        duplicate = self.submit()
        self.assertEqual(submitted["job_id"], duplicate["job_id"])
        self.assertTrue(duplicate["deduplicated"])
        with self.assertRaisesRegex(ValueError, "different task"):
            self.submit(task="different")
        result = self.finished(submitted["job_id"])
        self.assertEqual(result["state"], "completed")
        self.assertFalse(result["result"]["independently_accepted"])
        self.assertEqual(result["result"]["worker_report"]["summary"], "fixture")
        first = self.store.wait(submitted["job_id"])
        self.assertGreater(first["cursor"], 0)
        self.assertEqual(self.store.wait(submitted["job_id"], cursor=first["cursor"])["events"], [])
        self.assertEqual(len((self.harness / "launches").read_text().splitlines()), 1)

    def test_concurrent_clients_share_capacity_and_idempotency(self):
        # Every submission runs an independent Store/SQLite connection.
        with ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(lambda _: self.make_store().submit(task="slow", workdir=self.workspace,
                                                                    idempotency_key="same"), range(8)))
        self.assertEqual(len({value["job_id"] for value in values}), 1)
        second = self.submit(task="slow", key="second")
        third = self.submit(task="slow", key="third")
        self.assertEqual(third["state"], "queued")
        self.assertEqual(sum(row["state"] in jobs.ACTIVE for row in self.store.list()), 2)
        for value in [values[0], second, third]:
            self.finished(value["job_id"])
        self.assertEqual(len((self.harness / "launches").read_text().splitlines()), 3)

    def test_cancel_running_and_queued(self):
        first = self.submit(task="slow", key="one")
        second = self.submit(task="slow", key="two")
        third = self.submit(task="slow", key="three")
        self.assertEqual(self.store.cancel(third["job_id"])["state"], "cancelled")
        self.started(first["job_id"])
        self.store.cancel(first["job_id"])
        self.assertEqual(self.finished(first["job_id"])["state"], "cancelled")
        self.finished(second["job_id"])
        self.assertEqual(len((self.harness / "launches").read_text().splitlines()), 2)

    def test_cancel_during_dispatch_prevents_launch(self):
        with mock.patch.object(self.store, "_launch"):
            value = self.submit()
        # Simulate the detached worker starting after cancellation arrived.
        self.store.cancel(value["job_id"])
        self.store.work(value["job_id"])
        self.assertEqual(self.store.result(value["job_id"])["state"], "cancelled")
        self.assertFalse((self.harness / "launches").exists())

    def test_detached_worker_holds_lease_during_python_bootstrap(self):
        bootstrap = self.root / "bootstrap"
        bootstrap.mkdir()
        marker = self.root / "worker-bootstrap-started"
        (bootstrap / "sitecustomize.py").write_text(
            "import os, pathlib, sys, time\n"
            "if len(sys.argv) > 1 and sys.argv[1] == 'worker':\n"
            "    pathlib.Path(os.environ['HARNESS_TEST_BOOTSTRAP_MARKER']).write_text('started')\n"
            "    time.sleep(float(os.environ['HARNESS_TEST_BOOTSTRAP_SECONDS']))\n"
        )
        pythonpath = str(bootstrap)
        if os.environ.get("PYTHONPATH"):
            pythonpath += os.pathsep + os.environ["PYTHONPATH"]
        environment = {"PYTHONPATH": pythonpath,
                       "HARNESS_TEST_BOOTSTRAP_MARKER": str(marker),
                       "HARNESS_TEST_BOOTSTRAP_SECONDS": "1.2"}
        with mock.patch.dict(os.environ, environment), mock.patch.object(jobs, "START_GRACE_SECONDS", .2):
            value = self.submit()
            marker_deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < marker_deadline:
                time.sleep(.01)
            self.assertTrue(marker.exists(), "Detached worker did not enter its delayed bootstrap")
            time.sleep(.3)  # Exceed the coordinator grace period while bootstrap still owns the lease.
            self.store.tick()
            result = self.store.result(value["job_id"])
            self.assertNotEqual(result["state"], "uncertain", result)
            self.assertTrue(jobs._lease_held(self.store._directory(value["job_id"]) / "worker.lock"))
            result = self.finished(value["job_id"], timeout=10)
        self.assertEqual(result["state"], "completed", result)

    def test_failed_detached_worker_spawn_releases_parent_lease(self):
        with mock.patch.object(subprocess, "Popen", side_effect=OSError("synthetic spawn failure")):
            value = self.submit()
        result = self.store.result(value["job_id"])
        self.assertEqual(result["state"], "failed", result)
        self.assertIn("could not be launched", result["reason"])
        self.assertFalse(jobs._lease_held(self.store._directory(value["job_id"]) / "worker.lock"))

    def test_lost_dispatch_is_uncertain_and_never_replayed(self):
        with mock.patch.object(self.store, "_launch"):
            value = self.submit()
        with self.store._db() as db:
            db.execute("UPDATE jobs SET dispatch_time=0 WHERE job_id=?", (value["job_id"],))
        for _ in range(3):
            self.store.tick()
        result = self.store.result(value["job_id"])
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(self.submit()["job_id"], value["job_id"])
        self.assertFalse((self.harness / "launches").exists())

    def test_invalid_uncertain_hint_preserves_other_job_and_deadline_progress(self):
        with mock.patch.object(self.store, "_launch") as launch:
            damaged = self.submit(key="damaged")
            lost = self.submit(key="lost")
            expired = self.submit(key="expired")
            self.store._uncertain(damaged["job_id"], "Retain the original uncertainty")
            original = self.store._job(damaged["job_id"])
            lock = self.store._directory(damaged["job_id"]) / "worker.lock"
            os.mkfifo(lock)
            try:
                with self.store._db() as db:
                    db.execute("UPDATE jobs SET dispatch_time=0 WHERE job_id=?", (lost["job_id"],))
                    request = json.loads(self.store._job(expired["job_id"], db)["request"])
                    request["dispatch_deadline"] = time.time() - 1
                    db.execute("UPDATE jobs SET request=? WHERE job_id=?",
                               (json.dumps(request), expired["job_id"]))
                launch.reset_mock()
                result = self.store.tick()
                self.assertEqual(result["deferred_jobs"], [damaged["job_id"]])
                self.assertEqual(self.store._job(lost["job_id"])["state"], "uncertain")
                self.assertEqual(self.store._job(expired["job_id"])["state"], "failed")
                self.assertEqual(self.store._job(damaged["job_id"]), original)
                launch.assert_not_called()

                # Repeated corrupt hints neither rewrite uncertainty nor hash
                # source every two seconds. The reservation remains occupied.
                self.store._terminal(lost["job_id"], "cancelled", "Synthetic fixture cleanup")
                with mock.patch.object(self.store.runtime, "assert_current", side_effect=AssertionError("Idle runtime hash")):
                    for _ in range(3):
                        self.assertEqual(self.store.tick()["deferred_jobs"], [damaged["job_id"]])
                self.assertEqual(self.store._job(damaged["job_id"]), original)
            finally:
                lock.unlink()
            # Repairing the invalid hint restores normal inspection, never a
            # replay of the uncertain job.
            self.assertNotIn("deferred_jobs", self.store.tick())
            self.assertEqual(self.store._job(damaged["job_id"])["state"], "uncertain")
            launch.assert_not_called()

    def test_uninspectable_evidence_retries_periodically_but_stale_runtime_stops_tick(self):
        with mock.patch.object(self.store, "_launch"):
            job = self.submit()
        self.store._uncertain(job["job_id"], "Synthetic interrupted dispatch")
        self.store.tick()
        (self.store._directory(job["job_id"]) / "runner-exit.json").write_text("{}")
        with mock.patch.object(self.store, "_reconcile", side_effect=OSError("private-path-canary")) as reconcile:
            self.assertEqual(self.store.tick()["deferred_jobs"], [job["job_id"]])
            self.assertEqual(self.store.tick(), {"dispatched": []})
            self.assertEqual(reconcile.call_count, 1)
            _, due = self.store._uncertain_observations[job["job_id"]]
            with mock.patch.object(jobs.time, "monotonic", return_value=due + 1):
                self.assertEqual(self.store.tick()["deferred_jobs"], [job["job_id"]])
            self.assertEqual(reconcile.call_count, 2)
        self.store._uncertain_observations.clear()
        with mock.patch.object(self.store, "_reconcile", side_effect=jobs.runtime_identity.RuntimeMismatchError("stale")), \
             mock.patch.object(self.store, "_dispatch_queued") as dispatch:
            with self.assertRaises(jobs.runtime_identity.RuntimeMismatchError):
                self.store.tick()
            dispatch.assert_not_called()
        self.assertEqual(self.store._job(job["job_id"])["state"], "uncertain")

    def test_evidence_reader_normalizes_parser_recursion_failure(self):
        evidence = self.harness / "nested.json"
        evidence.write_text("{}")
        # Python versions differ in their JSON parser's nesting limit. Exercise
        # the normalization even on runtimes that accept the deep fixture below.
        with mock.patch.object(jobs.json, "loads", side_effect=RecursionError("private-parser-canary")):
            with self.assertRaisesRegex(ValueError, "Evidence JSON nesting exceeds the parser limit") as raised:
                jobs._read_json(evidence)
        self.assertNotIn("private-parser-canary", str(raised.exception))

    def test_deep_evidence_preserves_uncertainty_and_other_queue_deadlines(self):
        with mock.patch.object(self.store, "_launch") as launch:
            damaged = self.submit(key="deep-evidence")
            self.store._uncertain(damaged["job_id"], "Retain the original uncertainty")
            original = self.store._job(damaged["job_id"])
            with mock.patch.object(self.store, "_dispatch_queued"):
                expired = self.submit(key="expired-after-deep-evidence", dispatch_deadline=time.time() - 1)
            run = self.harness / ".runs" / damaged["run_id"]
            run.mkdir(parents=True)
            status = run / "status.json"
            # Valid JSON of only 4 KiB exceeds Python 3.11's parser recursion
            # limit despite satisfying the evidence reader's byte bound.
            status.write_text('{"x":' + '[' * 2000 + '0' + ']' * 2000 + '}')
            try:
                launch.reset_mock()
                self.store.tick()
                self.assertEqual(self.store._job(damaged["job_id"]), original)
                self.assertEqual(self.store._job(expired["job_id"])["state"], "failed")
                launch.assert_not_called()
            finally:
                status.unlink()

    def test_detached_runner_survives_worker_crash_and_is_reconciled(self):
        value = self.submit(task="slow")
        row = self.started(value["job_id"])
        os.kill(row["worker_pid"], signal.SIGKILL)
        self.store = self.make_store()
        result = self.finished(value["job_id"])
        self.assertEqual(result["state"], "completed")
        self.assertEqual(len((self.harness / "launches").read_text().splitlines()), 1)

    def test_runner_keeps_lease_after_supervisor_death(self):
        job = self.submit(task="slow")
        row = self.started(job["job_id"])
        os.kill(row["worker_pid"], signal.SIGKILL)
        self.store._uncertain(job["job_id"], "Supervisor died while runner remained active")
        evidence = self.store._directory(job["job_id"]) / "inspection.txt"
        evidence.write_text("Runner is still alive")
        with self.assertRaisesRegex(ValueError, "lease"):
            self.store.resolve_uncertain(job["job_id"], reason="must fail while runner is alive", evidence_paths=[evidence])
        self.assertEqual(self.finished(job["job_id"])["state"], "completed")

    def test_failed_process_never_becomes_accepted_by_report(self):
        value = self.submit(task="failure")
        result = self.finished(value["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["result"]["worker_report"]["outcome"], "succeeded")
        self.assertEqual(result["result"]["task_outcome"], "unverified")
        self.assertFalse(result["independently_accepted"])

    def test_terminal_report_is_validated_before_exposing_task_outcome(self):
        job = self.submit()
        self.finished(job["job_id"])
        row = self.store._job(job["job_id"])
        path = self.harness / ".runs" / row["run_id"] / "result.json"
        original = json.loads(path.read_text())
        for report in ("succeeded", {"outcome": "succeeded", "summary": "fixture"},
                       dict(original["worker_report"], independently_verified=True)):
            with self.subTest(report=report):
                path.write_text(json.dumps(dict(original, worker_report=report)))
                with self.assertRaisesRegex(ValueError, "published schema"):
                    self.store._run_evidence(row)
        path.write_text(json.dumps(dict(original, evidence_verification={"claims_verified": True,
                                                                        "independently_accepted": True})))
        self.assertIsNone(self.store._run_evidence(row)["evidence_verification"])
        path.write_text(json.dumps(original))

    def test_evidence_verification_recomputed_from_receipts_not_the_stored_blob(self):
        import evidence_receipts

        job = self.submit(profile="evidence", only_tools=["mcp__evidence__evidence_index", "mcp__evidence__evidence_read"])
        self.finished(job["job_id"])
        row = self.store._job(job["job_id"])
        directory = self.harness / ".runs" / row["run_id"]
        directory.chmod(0o700)
        artifacts = directory / "artifacts"
        artifacts.mkdir(mode=0o700)
        jobs.run_reports.prepare_run(directory, row["run_id"], evidence_required=True)
        text = "heading\n008888 ERROR packet=4819\n"
        (self.workspace / "gateway.log").write_text(text)
        session = evidence_receipts._adapter().Session(self.workspace, artifacts)
        source = session.call("evidence_index", {"path": "gateway.log"})
        read_response = session.call("evidence_read", {"source_id": source["source_id"]})
        path = directory / "result.json"
        result = json.loads(path.read_text())
        result["worker_report"]["evidence_claims"] = [{"source_id": source["source_id"], "read_complete": True,
            "citations": [{"byte_start": 8, "byte_end": len(text), "quote": text[8:], "line_start": 2, "line_end": 2}]}]
        result["evidence_verification"] = {"claims_verified": False, "narrative_verified": True,
                                           "usage": {"admitted_responses": 999, "model_tokens_measured": True}}
        path.write_text(json.dumps(result))
        observed = self.store._run_evidence(row)
        self.assertTrue(observed["worker_report"]["truncated"])
        verified = observed["evidence_verification"]
        usage = verified.pop("usage")
        self.assertEqual(usage["admitted_responses"], 2)
        self.assertEqual(usage["responses_by_tool"], {"evidence_index": 1, "evidence_read": 1})
        self.assertEqual(usage["canonical_payload_utf8_bytes"],
                         len(evidence_receipts.encoded(source)) + len(evidence_receipts.encoded(read_response)))
        self.assertEqual(usage["unique_returned_source_bytes"], len(text.encode("utf-8")))
        self.assertFalse(usage["model_tokens_measured"])
        self.assertFalse(usage["delivery_acknowledged"])
        self.assertEqual(verified, {"status": "verified", "claims_verified": True, "source_count": 1,
                                   "citation_count": 1, "narrative_verified": False, "independently_accepted": False})
        context_path = directory / jobs.run_reports.CONTEXT_FILE
        context = context_path.read_bytes()
        context_path.unlink()
        with self.assertRaisesRegex(ValueError, "evidence claims could not be verified"):
            self.store._run_evidence(row)
        context_path.write_bytes(context)
        context_path.chmod(0o600)
        result["worker_report"]["evidence_claims"][0]["read_complete"] = False
        result["evidence_verification"]["claims_verified"] = True
        path.write_text(json.dumps(result))
        with self.assertRaisesRegex(ValueError, "evidence claims could not be verified"):
            self.store._run_evidence(row)
        # Invalid claims in a run that already failed remain a failed,
        # unverified result rather than manufacturing process success.
        status_path = directory / "status.json"
        status = json.loads(status_path.read_text())
        status.update(status="invalid_output", exit_code=1)
        result.update(status="invalid_output", task_outcome="unverified")
        status_path.write_text(json.dumps(status))
        path.write_text(json.dumps(result))
        failed = self.store._run_evidence(row)
        self.assertEqual(failed["task_outcome"], "unverified")
        self.assertEqual(failed["evidence_verification"]["status"], "invalid")
        self.assertFalse(failed["evidence_verification"]["claims_verified"])
        self.assertIsNone(failed["evidence_verification"]["usage"])

    def test_completed_task_outcome_must_match_the_validated_report(self):
        job = self.submit()
        self.finished(job["job_id"])
        row = self.store._job(job["job_id"])
        directory = self.harness / ".runs" / row["run_id"]
        originals = {name: json.loads((directory / name).read_text()) for name in ("status.json", "result.json")}
        for name in originals:
            with self.subTest(name=name):
                (directory / name).write_text(json.dumps(dict(originals[name], task_outcome="blocked")))
                with self.assertRaisesRegex(ValueError, "task outcome disagrees"):
                    self.store._run_evidence(row)
                (directory / name).write_text(json.dumps(originals[name]))
        # Historical records may omit the duplicated outcome field. Derive it
        # from validated evidence instead of trusting a missing/default value.
        result = dict(originals["result.json"])
        result.pop("task_outcome")
        (directory / "result.json").write_text(json.dumps(result))
        self.assertEqual(self.store._run_evidence(row)["task_outcome"], "succeeded")
        result.update(worker_report=None, task_outcome="succeeded")
        (directory / "result.json").write_text(json.dumps(result))
        with self.assertRaisesRegex(ValueError, "task outcome disagrees"):
            self.store._run_evidence(row)
        result["task_outcome"] = "unverified"
        (directory / "result.json").write_text(json.dumps(result))
        self.assertEqual(self.store._run_evidence(row)["task_outcome"], "unverified")
        (directory / "result.json").write_text(json.dumps(originals["result.json"]))

    def test_scope_tools_and_state_configuration_are_validated(self):
        with self.assertRaisesRegex(ValueError, "allowed workspace"):
            self.store.submit(task="read", workdir=self.root, idempotency_key="outside")
        with self.assertRaisesRegex(ValueError, "mutation-capable"):
            self.submit(only_tools=["Bash"])
        with self.assertRaisesRegex(ValueError, "explicit exact"):
            self.submit(profile="browser")
        with self.assertRaisesRegex(ValueError, "mutation-capable"):
            self.submit(profile="browser", only_tools=["mcp__chrome__browser_click"])
        with self.assertRaisesRegex(ValueError, "different coordinator"):
            self.make_store(max_running=1)
        with self.assertRaisesRegex(ValueError, "byte limit"):
            self.submit(task="a" * (jobs.MAX_TASK_BYTES + 1))
        for invalid in (True, float("nan"), 7201):
            with self.assertRaises(ValueError):
                self.submit(timeout=invalid)

    def test_workspace_graphify_allows_bounded_read_and_edit_modes(self):
        self.git_repo()
        read = self.submit(task="inspect graph", profile="workspace-graphify", mode="read", key="graph-read")
        self.assertIn(read["state"], jobs.ACTIVE)
        request = json.loads(self.store._job(read["job_id"])["request"])
        self.assertIn("mcp__graphify__graphify_find", request["only_tools"])
        self.assertIn("Read", request["only_tools"])
        self.assertNotIn("Bash", request["only_tools"])
        self.assertEqual(request["mode"], "read")
        edit = self.submit(task="mutate graph", profile="workspace-graphify", mode="edit", key="graph-edit")
        self.finished(edit["job_id"])
        self.assertEqual(self.finished(read["job_id"])["state"], "completed")
        with self.assertRaisesRegex(ValueError, "Workspace mutations require edit mode"):
            self.submit(task="act", profile="workspace-graphify", mode="act", key="graph-act")

    def test_read_workspace_symlink_escape_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.workspace / "link").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "allowed workspace"):
            self.store.submit(task="read", workdir=self.workspace / "link", idempotency_key="symlink")

    def git_repo(self):
        subprocess.run(["git", "init", "-q", str(self.workspace)], check=True)
        (self.workspace / "original.txt").write_text("base\n")
        subprocess.run(["git", "-C", str(self.workspace), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.workspace), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], check=True)

    def test_edit_isolated_worktree_retains_source_and_provenance(self):
        self.git_repo()
        value = self.submit(task="mutate", mode="edit")
        result = self.finished(value["job_id"])
        self.assertEqual(result["state"], "completed")
        worktree = Path(result["provenance"]["execution_workdir"])
        self.assertEqual((worktree / "changed.txt").read_text(), "isolated change")
        self.assertFalse((self.workspace / "changed.txt").exists())
        self.assertRegex(result["provenance"]["base_commit"], r"^[0-9a-f]{40}$")


    def test_edit_retry_after_source_change_returns_original_job(self):
        self.git_repo()
        with mock.patch.object(self.store, "_launch"):
            original = self.submit(mode="edit")
        (self.workspace / "original.txt").write_text("late change\n")
        retry = self.submit(mode="edit")
        self.assertEqual(retry["job_id"], original["job_id"])
        self.assertTrue(retry["deduplicated"])

    def test_desktop_jobs_queue_behind_shared_owner(self):
        first = self.submit(task="slow", profile="browser", mode="act",
                            only_tools=["mcp__chrome__browser_open"])
        second = self.submit(task="slow", key="second", profile="observe",
                             only_tools=["mcp__peekaboo__see"])
        self.assertEqual(second["state"], "queued")
        ordinary = self.submit(task="slow", key="ordinary")
        self.assertIn(ordinary["state"], jobs.ACTIVE)
        for job in [first, second, ordinary]:
            self.finished(job["job_id"])

    def test_outstanding_jobs_are_bounded(self):
        with mock.patch.object(self.store, "_launch"), mock.patch.object(jobs, "MAX_OUTSTANDING", 2):
            original = self.submit(key="one")
            self.submit(key="two")
            with self.assertRaisesRegex(ValueError, "outstanding job limit"):
                self.submit(key="three")
            self.assertEqual(self.submit(key="one")["job_id"], original["job_id"])

    def test_mismatched_task_evidence_never_completes_job(self):
        job = self.submit(task="slow")
        row = self.started(job["job_id"])
        run = self.harness / ".runs" / row["run_id"]
        (run / "task.md").write_text("another task")
        self.store.tick()
        self.assertEqual(self.store.result(job["job_id"])["state"], "uncertain")
        # Restore fixture evidence to let normal cancellation/cleanup finish.
        (run / "task.md").write_text("slow")
        self.finished(job["job_id"])

    def test_host_resolution_preserves_uncertainty_and_never_replays(self):
        with mock.patch.object(self.store, "_launch"):
            job = self.submit()
        with self.store._db() as db:
            db.execute("UPDATE jobs SET dispatch_time=0 WHERE job_id=?", (job["job_id"],))
        self.store.tick()
        evidence = self.store._directory(job["job_id"]) / "inspection.txt"
        evidence.write_text("Inspected reserved run path and worker lease; no process or action remains.")
        resolved = self.store.resolve_uncertain(job["job_id"], reason="Host inspected the interrupted dispatch", evidence_paths=[evidence])
        self.assertEqual(resolved["state"], "resolved_uncertain")
        result = self.store.result(job["job_id"])["result"]
        self.assertTrue(result["uncertainty_retained"])
        self.assertFalse(result["independently_accepted"])
        self.assertFalse(result["replayed"])
        self.assertEqual(self.submit()["job_id"], job["job_id"])
        self.assertFalse((self.harness / "launches").exists())
        with self.assertRaisesRegex(ValueError, "Only uncertain"):
            self.store.resolve_uncertain(job["job_id"], reason="repeat", evidence_paths=[evidence])

    def test_host_resolution_rejects_live_worker_and_outside_evidence(self):
        job = self.submit(task="slow")
        self.started(job["job_id"])
        self.store._uncertain(job["job_id"], "Simulated supervision uncertainty")
        evidence = self.store._directory(job["job_id"]) / "inspection.txt"
        evidence.write_text("inspection")
        with self.assertRaisesRegex(ValueError, "lease"):
            self.store.resolve_uncertain(job["job_id"], reason="must fail", evidence_paths=[evidence])
        with self.assertRaisesRegex(ValueError, "within this job"):
            self.store.resolve_uncertain(job["job_id"], reason="must fail", evidence_paths=[self.runner])
        self.finished(job["job_id"])

    def test_wait_result_cancel_do_not_reconcile_unrelated_jobs(self):
        with mock.patch.object(self.store, "_launch"):
            job = self.submit()
        with mock.patch.object(self.store, "tick", side_effect=AssertionError("slow global reconciliation")):
            observed = self.store.wait(job["job_id"])
            start = time.monotonic()
            self.store.wait(job["job_id"], cursor=observed["cursor"], timeout=.05)
            self.assertLess(time.monotonic() - start, .3)
            self.store.result(job["job_id"])
            self.store.cancel(job["job_id"])

    def test_wrong_route_or_limits_in_evidence_stays_uncertain(self):
        job = self.submit(task="slow", model="north", max_turns=3, timeout=10)
        row = self.started(job["job_id"])
        status_path = self.harness / ".runs" / row["run_id"] / "status.json"
        original = json.loads(status_path.read_text())
        for field, wrong in (("model", "unreviewed-model"), ("max_turns", 100), ("timeout_seconds", 7000)):
            altered = dict(original, **{field: wrong})
            status_path.write_text(json.dumps(altered))
            with self.assertRaisesRegex(ValueError, "route or execution limits"):
                self.store._run_evidence(self.store._job(job["job_id"]))
        status_path.write_text(json.dumps(original))
        result = self.finished(job["job_id"])
        self.assertEqual(result["result"]["runner_model"], result["provenance"]["selected_model"])
        self.assertIsNone(result["result"]["resolved_upstream_model"])

    def test_auto_free_coordinator_selection_is_fresh_pinned_and_idempotent(self):
        chosen = "provider-a/code:free"
        selection = {"fcc_model": "open_router/" + chosen,
                     "automatic_selection": {"policy": "round_robin_exact_free_pool_v1",
                                             "model_id": chosen, "eligible_count": 8,
                                             "pool_size": 8, "pool_sha256": "a" * 64}}
        with mock.patch.object(model_policy, "select_model", return_value=selection) as select, \
                mock.patch.object(self.store, "_launch"):
            job = self.submit(model="auto-free", key="auto-free-one")
            again = self.submit(model="auto-free", key="auto-free-one")
        self.assertEqual(job["model"], "auto-free")
        self.assertEqual(job["selected_model"], "open_router/" + chosen)
        self.assertTrue(again["deduplicated"])
        self.assertEqual(select.call_count, 1)
        args = select.call_args.kwargs
        self.assertFalse(args["offline"])
        self.assertEqual(args["rotation_key"], "auto-free-one")
        self.assertEqual(args["output_tokens"], 32768)
        request = json.loads(self.store._job(job["job_id"])["request"])
        self.assertEqual(request["model_selection_policy"]["pool_size"], 8)
        self.assertEqual(request["max_output_tokens"], 32768)
        self.assertEqual(job["max_output_tokens"], 32768)
        with self.assertRaisesRegex(ValueError, "different task payload"):
            self.submit(model="auto-free", key="auto-free-one", max_output_tokens=16384)

    def test_auto_free_dispatch_pins_and_verifies_the_output_budget(self):
        selection = {"fcc_model": "open_router/provider-a/code:free",
                     "automatic_selection": {"model_id": "provider-a/code:free", "eligible_count": 8}}
        with mock.patch.object(model_policy, "select_model", return_value=selection):
            job = self.submit(model="auto-free", key="auto-free-budget-dispatch")
        result = self.finished(job["job_id"])
        row = self.store._job(job["job_id"])
        status = json.loads((self.harness / ".runs" / row["run_id"] / "status.json").read_text())
        self.assertEqual(result["state"], "completed")
        self.assertEqual(status["output_token_budget"], 32768)
        self.assertEqual(result["max_output_tokens"], 32768)
        status_path = self.harness / ".runs" / row["run_id"] / "status.json"
        status_path.write_text(json.dumps({**status, "output_token_budget": 16384}))
        with self.assertRaisesRegex(ValueError, "output-token budget"):
            self.store._run_evidence(row)

    def test_output_budget_requires_exact_free_fcc_route_and_valid_bounds(self):
        for value in (True, 1023, 81921, 32768.0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "integer from 1024 through 81920"):
                self.submit(model="auto-free", max_output_tokens=value)
        for model in ("north", "sonnet", None):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "requires model=auto-free"):
                self.submit(model=model, max_output_tokens=16384)

    def test_published_completion_does_not_override_observed_exit_failure(self):
        job = self.submit(task="late-exit")
        result = self.finished(job["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["result"]["process_status"], "completed")
        self.assertEqual(result["result"]["runner_exit_code"], 7)
        self.assertEqual(result["result"]["task_outcome"], "unverified")
        self.assertTrue(result["result"]["runner_exit_observed"])
        self.assertFalse(result["independently_accepted"])

    def test_dirty_edit_source_rejected(self):
        self.git_repo()
        (self.workspace / "original.txt").write_text("uncommitted\n")
        with self.assertRaisesRegex(ValueError, "dirty"):
            self.submit(mode="edit")

    def test_edit_rechecks_source_before_dispatch(self):
        self.git_repo()
        with mock.patch.object(self.store, "_launch"):
            value = self.submit(mode="edit")
        (self.workspace / "original.txt").write_text("late edit\n")
        self.store.work(value["job_id"])
        self.assertEqual(self.store.result(value["job_id"])["state"], "failed")
        self.assertFalse((self.harness / "launches").exists())


if __name__ == "__main__":
    unittest.main()
