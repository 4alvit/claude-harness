"""Session retention, controller dashboard feed and Workbench client tests."""
import base64
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock
from unittest.mock import Mock
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT))
import pr_repair_worker as worker
import pr_repair_dashboard as dashboard
import pr_repair_transport as transport
import github_pr_repair as repair
from pr_repair_kubernetes import KubernetesDispatch, atomic_json, canonical
from pr_repair_transport import Broker
from workbench.pr_repair import PrRepairClient, PrRepairUnavailable, validate_pr_repair


TASK_ID = "a" * 32
RUN_ONE = "20261114T000000Z-1234abcd"
RUN_TWO = "20261114T000001Z-5678cdef"


def task():
    return {"schema_version": 1, "task_id": TASK_ID, "repository": "owner/repo",
            "pull_request": 7, "base_sha": "b" * 40, "target_sha": "c" * 40,
            "timeout_seconds": 600}


def job(source):
    return {"schema_version": 1, "task_id": TASK_ID, "repository": "owner/repo",
            "pull_request": 7, "base_sha": "b" * 40, "target_sha": "c" * 40,
            "head_ref": "fix/test", "source_root": str(Path(source).resolve()),
            "source_archive_sha256": "d" * 64, "failure_context": [],
            "task": "fix defect", "checks": [{"id": "unit", "argv": [sys.executable, "-c", "pass"],
                                               "timeout_seconds": 2}],
            "max_rounds": 1, "model": "north", "timeout_seconds": 10}


def result(**fields):
    value = {"status": "completed", "diagnostic": "candidate_ready_for_controller_adjudication",
             "rounds": 1, "review": {"verdict": "approve"}, "candidate_sha256": "d" * 64,
             "checks": [{"exit_code": 0}], "independently_accepted": False}
    value.update(fields)
    return value


def add_trace(harness, run_id, payload):
    run = Path(harness) / ".runs" / run_id
    run.mkdir(parents=True, exist_ok=True)
    (run / "stdout.jsonl").write_bytes(payload)
    return run / "stdout.jsonl"


def add_receipt(receipts, name, envelope):
    path = Path(receipts) / (name + ".stdout")
    path.write_text(json.dumps(envelope))
    return path


def make_session(harness, receipts, trace_payload=b"TRACE\n", run_id=RUN_ONE, role="implement"):
    add_trace(harness, run_id, trace_payload)
    add_receipt(receipts, f"round-1-{role}", {"run_id": run_id})
    return worker.build_session_capture(job(Path(harness) / "source"), result(), harness, receipts)


class WorkerSessionCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.harness = self.root / "harness"
        self.harness.mkdir(mode=0o700)
        self.receipts = self.root / "receipts"
        self.receipts.mkdir(mode=0o700)

    def test_capture_is_bounded_private_untrusted_and_preserves_head_and_tail(self):
        payload = b"HEAD" + b"x" * (worker.SESSION_RAW_BYTES + 5000) + b"TAIL"
        add_trace(self.harness, RUN_ONE, payload)
        add_receipt(self.receipts, "round-1-implement", {"run_id": RUN_ONE})
        capture = worker.build_session_capture(job(self.harness / "source"), result(),
                                               self.harness, self.receipts)
        self.assertIs(capture["private"], True)
        self.assertIs(capture["untrusted"], True)
        self.assertIs(capture["acceptance_evidence"], False)
        self.assertEqual(capture["raw_byte_limit"], worker.SESSION_RAW_BYTES)
        self.assertEqual(capture["capture"]["status"], "collected")
        self.assertEqual(capture["capture"]["matched_receipts"], 1)
        self.assertEqual(capture["outcome"]["status"], "completed")
        self.assertNotIn("fix defect", json.dumps(capture))
        run = capture["runs"][0]
        self.assertEqual(run["run_id"], RUN_ONE)
        self.assertTrue(run["truncated"])
        self.assertLessEqual(capture["retained_bytes"], worker.SESSION_RAW_BYTES)
        self.assertEqual(run["sha256"], __import__("hashlib").sha256(payload).hexdigest())
        self.assertEqual(run["omitted_bytes"], len(payload) - run["retained_bytes"])
        retained = base64.b64decode(run["head_base64"]) + base64.b64decode(run["tail_base64"])
        self.assertEqual(len(retained), run["retained_bytes"])
        self.assertEqual(base64.b64decode(run["head_base64"]), payload[:run["head_bytes"]])
        self.assertEqual(base64.b64decode(run["tail_base64"]), payload[-run["tail_bytes"]:])
        self.assertEqual(run["tail_offset"], len(payload) - run["tail_bytes"])
        dashboard.validate_session(capture, task(), TASK_ID)
        tampered = json.loads(json.dumps(capture))
        tampered["runs"][0]["retained_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            dashboard.validate_session(tampered, task(), TASK_ID)
        output = self.root / "session.json"
        worker.write_session_capture(output, capture)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(json.loads(output.read_text()), capture)

    def test_capture_marks_empty_missing_and_unsafe_runs_without_content(self):
        capture = worker.build_session_capture(job(self.harness / "source"), result(), self.harness, self.receipts)
        self.assertEqual(capture["capture"]["status"], "empty")
        self.assertEqual(capture["runs"], [])

        add_receipt(self.receipts, "round-1-implement", {"run_id": RUN_ONE})
        capture = worker.build_session_capture(job(self.harness / "source"), result(), self.harness, self.receipts)
        self.assertEqual(capture["runs"][0]["status"], "missing")

        outside = self.root / "outside.jsonl"
        outside.write_bytes(b"secret trace")
        run = self.harness / ".runs" / RUN_ONE
        run.mkdir(parents=True)
        (run / "stdout.jsonl").symlink_to(outside)
        capture = worker.build_session_capture(job(self.harness / "source"), result(), self.harness, self.receipts)
        self.assertEqual(capture["runs"][0]["status"], "unsafe")
        self.assertEqual(capture["runs"][0]["retained_bytes"], 0)
        self.assertEqual(capture["capture"]["collection_error_type"], None)

        (run / "stdout.jsonl").unlink()
        add_trace(self.harness, RUN_ONE, b"x" * 101)
        with mock.patch.object(worker, "SESSION_TRACE_SCAN", 100):
            capture = worker.build_session_capture(job(self.harness / "source"), result(), self.harness, self.receipts)
        self.assertEqual(capture["runs"][0]["status"], "scan_limit")
        self.assertTrue(capture["runs"][0]["truncated"])
        self.assertEqual(capture["runs"][0]["head_base64"], "")

        (self.receipts / "round-1-implement.stdout").write_text("{}")
        capture = worker.build_session_capture(job(self.harness / "source"), result(), self.harness, self.receipts)
        self.assertEqual(capture["capture"]["status"], "unmatched")
        self.assertEqual(capture["runs"], [])

    def test_main_writes_session_next_to_result_and_ignores_session_write_errors(self):
        source = self.root / "source"
        source.mkdir(mode=0o700)
        (source / "code").write_text("old")
        valid_job = job(source)
        harness = self.harness
        add_trace(harness, RUN_ONE, b"implementation trace")
        add_trace(harness, RUN_TWO, b"review trace")
        actual_run = worker.run

        def executor(argv, cwd, env, deadline, receipts, name):
            if name.endswith("implement"):
                (source / "code").write_text("fixed")
                out = add_receipt(receipts, name, {"run_id": RUN_ONE})
                return {"argv": argv, "exit_code": 0, "reason": "exited",
                        "receipts": {"stdout": {"path": str(out)}}}
            if "check-" in name:
                return {"argv": argv, "exit_code": 0, "reason": "exited", "receipts": {}}
            out = receipts / (name + ".stdout")
            prompt = argv[argv.index("--prompt") + 1]
            identity = prompt.split("candidate_sha256 equal to ")[1].split(".")[0]
            artifact = receipts / "model-result"
            artifact.mkdir(exist_ok=True)
            report = {"verdict": "approve", "findings": [], "candidate_sha256": identity}
            (artifact / "result.json").write_text(json.dumps({
                "status": "completed", "claude_result": {"type": "result", "subtype": "success",
                    "is_error": False, "structured_output": report, "result": json.dumps(report)}}))
            out.write_text(json.dumps({"artifacts": str(artifact), "run_id": RUN_TWO}))
            return {"argv": argv, "exit_code": 0, "reason": "exited",
                    "receipts": {"stdout": {"path": str(out)}}}

        input_path, output_path = self.root / "job.json", self.root / "result.json"
        input_path.write_text(json.dumps(valid_job))
        with mock.patch.object(sys, "argv", ["worker", "--input", str(input_path), "--output", str(output_path)]), \
                mock.patch.object(worker, "run", side_effect=lambda j: actual_run(j, harness_root=harness, executor=executor)):
            self.assertEqual(worker.main(), 0)
        self.assertTrue(output_path.is_file())
        session = json.loads((self.root / "session.json").read_text())
        dashboard.validate_session(session, task(), TASK_ID)
        self.assertEqual([(run["role"], run["run_id"]) for run in session["runs"]],
                         [("implementation", RUN_ONE), ("review", RUN_TWO)])
        self.assertNotIn("fix defect", json.dumps(session))

        output_path.unlink()
        (self.root / "session.json").unlink()
        error_result = worker.initial_result(valid_job)
        error_result.update(status="completed")
        with mock.patch.object(sys, "argv", ["worker", "--input", str(input_path), "--output", str(output_path)]), \
                mock.patch.object(worker, "run", return_value=error_result), \
                mock.patch.object(worker, "write_session_capture", side_effect=OSError("disk full")):
            self.assertEqual(worker.main(), 0)
        self.assertTrue(output_path.is_file())
        self.assertFalse((self.root / "session.json").exists())


class TransportSessionTests(unittest.TestCase):
    def test_broker_session_resource_is_bounded_and_post_only(self):
        calls = []

        class Handler:
            pass
        from http.server import BaseHTTPRequestHandler
        class Capture(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                calls.append((self.path, self.headers.get("Authorization"), self.rfile.read(length)))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "15")
                self.end_headers()
                self.wfile.write(b'{"stored":true}')
        server = ThreadingHTTPServer(("127.0.0.1", 0), Capture)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(3)))
        url = "http://127.0.0.1:" + str(server.server_port)
        client = Broker(url, TASK_ID, "tok")
        self.assertEqual(client.transfer("session", payload=b"{}"), b'{"stored":true}')
        self.assertEqual(calls, [("/tasks/" + TASK_ID + "/session", "Bearer tok", b"{}")])
        with self.assertRaises(ValueError):
            client.transfer("session")
        with self.assertRaises(ValueError):
            client.transfer("session", payload=b"x" * (transport.MAX_SESSION + 1))
        with self.assertRaises(ValueError):
            client.transfer("input", payload=b"{}")

    def test_transport_main_uploads_session_but_result_survives_session_rejection(self):
        archive_path = self.root_archive()
        archive_bytes = archive_path.read_bytes()
        import hashlib
        archive_sha = hashlib.sha256(archive_bytes).hexdigest()
        task_value = dict(task(), source_archive_sha256=archive_sha)
        raw_result = worker.initial_result(task_value)
        raw_result.update(status="completed", base_sha=task_value["base_sha"])
        session_value = {"schema_version": 1, "task_id": TASK_ID, "base_sha": task_value["base_sha"]}

        class FakePopen:
            def __init__(self, command, **kwargs):
                output = Path(command[command.index("--output") + 1])
                output.write_text(json.dumps(raw_result))
                output.with_name("session.json").write_text(json.dumps(session_value))
                self.returncode = None
            def wait(self, timeout=None):
                self.returncode = 0
                return 0

        for rejection in (None, ValueError("session rejected"), http.client.IncompleteRead(b"")):
            with self.subTest(rejection=type(rejection).__name__ if rejection else None):
                calls = []
                class FakeBroker:
                    def __init__(self, url, task_id, token):
                        self.url, self.task_id, self.token = url, task_id, token
                    def transfer(self, resource, *, output=None, payload=None):
                        calls.append(resource)
                        if resource == "input":
                            return json.dumps(task_value).encode()
                        if resource == "source":
                            output.write(archive_bytes)
                            return archive_sha
                        if resource == "session":
                            if rejection is not None:
                                raise rejection
                            return b'{"stored":true}'
                        if resource == "result":
                            self.result = payload
                            return b'{"stored":true}'
                        raise AssertionError(resource)
                env = {"HARNESS_TASK_TOKEN": "token"}
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(transport, "Broker", FakeBroker), \
                        mock.patch.object(transport.subprocess, "Popen", FakePopen):
                    code = transport.main(["--broker", "http://broker", "--task-id", TASK_ID])
                self.assertEqual(code, 0)
                self.assertIn("result", calls)
                self.assertIn("session", calls)
                self.assertLess(calls.index("session"), calls.index("result"))

    def root_archive(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "source.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            import io
            info = tarfile.TarInfo("repo/code")
            info.size = 3
            archive.addfile(info, io.BytesIO(b"old"))
        return path


class DashboardBrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.harness = self.root / "harness"
        self.harness.mkdir(mode=0o700)
        self.receipts = self.root / "receipts"
        self.receipts.mkdir(mode=0o700)
        self.store = repair.RepairStore(self.root / "repair.sqlite3")
        self.addCleanup(self.store.close)
        self.dispatch = KubernetesDispatch(self.root, {"namespace": "pr-repair", "broker_url": "http://broker:8080",
            "worker_image": "registry/worker@sha256:" + "c" * 64,
            "proxy_credentials_secret": "provider-only"}, kube=Mock())
        self.task = task()
        self.path = self.dispatch.directory(TASK_ID)
        self.path.mkdir()
        atomic_json(self.path / "task.json", self.task)
        atomic_json(self.path / "authorization.json", {"token": "d" * 64, "expires_at": time.time() + 600})
        self.episode = {"repository": "owner/repo", "pull_request": 7, "round": 1, "status": "completed",
                        "origin_head": "e" * 40, "current_head": "e" * 40, "worker_open": False,
                        "task": {"task_id": TASK_ID}}
        self.store.save(self.episode, 1234.5, "dispatched")
        self.token = dashboard.ensure_dashboard_token(self.root)
        self.assertEqual(dashboard.ensure_dashboard_token(self.root), self.token)
        self.assertTrue(stat.S_IMODE((self.root / "dashboard-token").stat().st_mode) & 0o077 == 0)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.dashboard_handler(self.dispatch, self.store, self.token))
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(lambda: (self.server.shutdown(), self.server.server_close(), self.thread.join(3)))
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        self.session = make_session(self.harness, self.receipts, b"implementation trace")

    def dashboard_get(self, path, token=None):
        request = urllib.request.Request(self.url + path, headers={})
        if token is not None:
            request.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            error.close()
            return error.code, None

    def test_store_reads_attempts_from_a_relative_path(self):
        store = repair.RepairStore(Path(os.path.relpath(self.root / "relative.sqlite3")))
        self.addCleanup(store.close)
        store.save(self.episode, 1234.5, "dispatched")
        self.assertEqual(store.attempt(TASK_ID)["task_id"], TASK_ID)
        self.assertEqual(store.attempts()[0]["task_id"], TASK_ID)

    def test_session_upload_is_task_scoped_idempotent_and_rejects_replacement(self):
        client = Broker(self.url, TASK_ID, "d" * 64)
        payload = canonical(self.session)
        self.assertEqual(json.loads(client.transfer("session", payload=payload)), {"stored": True})
        self.assertEqual(json.loads(client.transfer("session", payload=payload)), {"stored": True})
        self.assertTrue((self.path / "session.json").is_file())
        summary = json.loads((self.path / "session-summary.json").read_text())
        self.assertIs(summary["untrusted"], True)
        self.assertIs(summary["acceptance_evidence"], False)
        self.assertEqual(summary["task_id"], TASK_ID)
        changed = dict(self.session, outcome=dict(self.session["outcome"], diagnostic="other_diagnostic"))
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.transfer("session", payload=canonical(changed))
        self.assertEqual(error.exception.code, 409)
        error.exception.close()
        for bad in (dict(self.session, repository="other/repo"), dict(self.session, untrusted=False),
                    dict(self.session, unknown=True), dict(self.session, task_id="f" * 32)):
            with self.subTest(fields=tuple(bad) if len(bad) < 10 else "identity"), \
                    self.assertRaises(urllib.error.HTTPError) as error:
                client.transfer("session", payload=canonical(bad))
            self.assertEqual(error.exception.code, 403)
            error.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as error:
            Broker(self.url, TASK_ID, "wrong").transfer("session", payload=payload)
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        atomic_json(self.path / "authorization.json", {"token": "d" * 64, "expires_at": 1})
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.transfer("session", payload=payload)
        self.assertEqual(error.exception.code, 403)
        error.exception.close()

    def test_dashboard_feed_and_session_are_token_protected_and_pr_scoped(self):
        Broker(self.url, TASK_ID, "d" * 64).transfer("session", payload=canonical(self.session))
        self.assertEqual(self.dashboard_get("/dashboard/v1/attempts")[0], 403)
        self.assertEqual(self.dashboard_get("/dashboard/v1/attempts", "wrong")[0], 403)
        status, payload = self.dashboard_get("/dashboard/v1/attempts", self.token)
        self.assertEqual(status, 200)
        self.assertIs(payload["untrusted"], True)
        self.assertEqual(len(payload["attempts"]), 1)
        attempt = payload["attempts"][0]
        self.assertEqual((attempt["task_id"], attempt["repository"], attempt["pull_request"], attempt["attempt"]),
                         (TASK_ID, "owner/repo", 7, 1))
        self.assertEqual(attempt["pr_url"], "https://github.com/owner/repo/pull/7")
        self.assertEqual(attempt["head_sha"], "e" * 40)
        self.assertIs(attempt["session"]["available"], True)
        self.assertIs(attempt["session"]["untrusted"], True)
        self.assertEqual(attempt["session"]["runs"][0]["run_id"], RUN_ONE)
        summary_path = self.path / "session-summary.json"
        original_summary = summary_path.read_bytes()
        summary_path.write_text(json.dumps({"schema_version": 1, "untrusted": True, "available": True}))
        status, repaired = self.dashboard_get("/dashboard/v1/attempts", self.token)
        self.assertEqual(status, 200)
        self.assertIs(repaired["attempts"][0]["session"]["available"], True)
        self.assertEqual(repaired["attempts"][0]["session"]["runs"][0]["run_id"], RUN_ONE)
        summary_path.write_bytes(original_summary)
        status, detail = self.dashboard_get("/dashboard/v1/attempts/" + TASK_ID + "/session", self.token)
        self.assertEqual(status, 200)
        self.assertIs(detail["untrusted"], True)
        self.assertIs(detail["acceptance_evidence"], False)
        self.assertEqual(detail["session"], self.session)
        self.assertEqual(self.dashboard_get("/dashboard/v1/attempts/" + "f" * 32 + "/session", self.token)[0], 404)
        self.assertEqual(self.store.attempts()[0]["task_id"], TASK_ID)
        self.assertEqual(self.store.attempt(TASK_ID)["round"], 1)

    def test_workbench_client_uses_token_file_and_bounded_dashboard_feed(self):
        Broker(self.url, TASK_ID, "d" * 64).transfer("session", payload=canonical(self.session))
        token_file = self.root / "workbench-token"
        token_file.write_text(self.token + "\n")
        token_file.chmod(0o600)
        config = validate_pr_repair({"url": self.url, "token_file": str(token_file)})
        client = PrRepairClient(config, timeout=5)
        attempts = client.attempts()
        self.assertEqual(attempts["attempts"][0]["task_id"], TASK_ID)
        detail = client.session(TASK_ID)
        self.assertEqual(detail["session"], self.session)
        with self.assertRaises(ValueError):
            client.session("../escape")
        token_file.write_text("too-short\n")
        with self.assertRaises(PrRepairUnavailable):
            client.attempts()
        for bad in ({"url": "https://user:pass@example.invalid", "token_file": str(token_file)},
                    {"url": "http://example.invalid/path", "token_file": str(token_file)},
                    {"url": "ftp://example.invalid", "token_file": str(token_file)},
                    {"url": self.url, "token_file": "relative/token"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_pr_repair(bad)


if __name__ == "__main__":
    unittest.main()
