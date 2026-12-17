"""Offline tests for the Harness Device Agent client and pairing flow."""
from __future__ import annotations

from contextlib import redirect_stderr
import http.server
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import client, protocol
from agent.backends.base import FakeBackend

DEVICE_CODE = "a" * 64
DEVICE_ID = "dev_0123456789abcdef"
DEVICE_TOKEN = "hda_" + "A" * 43


class FakeHub:
    """Minimal local hub implementing the pairing and poll protocol."""

    def __init__(self):
        self.registrations = []
        self.token_requests = []
        self.results = []
        self.commands = []
        self.token_sequence = ["approved"]
        self.poll_status = None
        self.token_status = 200
        self.lock = threading.Lock()
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _read(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{"
                return json.loads(raw or b"{}")

            def _send(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self):
                return self.headers.get("Authorization") == "Bearer " + DEVICE_TOKEN

            def do_POST(self):
                path = urlsplit(self.path).path
                if path == protocol.AGENT_REGISTER_PATH:
                    body = self._read()
                    with hub.lock:
                        hub.registrations.append(body)
                    try:
                        protocol.validate_register(body)
                    except protocol.ProtocolError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {
                        "device_code": DEVICE_CODE,
                        "user_code": "ABCD",
                        "verification_url": f"http://127.0.0.1:{hub.port}/pair",
                        "expires_in": 600,
                        "poll_interval": 0.1,
                    })
                    return
                if path == protocol.AGENT_TOKEN_PATH:
                    body = self._read()
                    with hub.lock:
                        hub.token_requests.append(body)
                        sequence = list(hub.token_sequence)
                        if len(sequence) > 1:
                            hub.token_sequence = hub.token_sequence[1:]
                        else:
                            hub.token_sequence = sequence
                    if hub.token_status != 200:
                        self._send(hub.token_status, {"error": "unavailable"})
                        return
                    state = sequence[0]
                    if state == "approved":
                        self._send(200, {
                            "status": "approved",
                            "device_id": DEVICE_ID,
                            "device_token": DEVICE_TOKEN,
                        })
                    else:
                        self._send(200, {"status": state})
                    return
                if path == protocol.AGENT_RESULT_PATH:
                    if not self._authorized():
                        self._send(401, {"error": "unauthorized"})
                        return
                    body = self._read()
                    with hub.lock:
                        hub.results.append(body)
                    self._send(200, {})
                    return
                self._send(404, {"error": "not found"})

            def do_GET(self):
                parsed = urlsplit(self.path)
                if parsed.path != protocol.AGENT_POLL_PATH:
                    self._send(404, {"error": "not found"})
                    return
                if not self._authorized():
                    self._send(401, {"error": "unauthorized"})
                    return
                if hub.poll_status is not None:
                    self._send(hub.poll_status, {"error": "poll failure"})
                    return
                with hub.lock:
                    command = hub.commands.pop(0) if hub.commands else None
                self._send(200, {"command": command})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config_path = self.root / "config" / "config.json"
        self.hub = FakeHub()
        self.addCleanup(self.hub.close)

    def write_config(self, hub_url=None):
        config = {
            "schema_version": 1,
            "hub_url": hub_url or self.hub.url,
            "device_id": DEVICE_ID,
            "device_token": DEVICE_TOKEN,
            "name": "Test Mac",
            "platform": "macos",
        }
        client.save_config(self.config_path, config)
        return config

    def test_register_polls_until_approved_and_saves_private_config(self):
        self.hub.token_sequence = ["pending", "approved"]
        output = io.StringIO()
        with mock.patch.object(client.sys, "platform", "darwin"):
            code = client.register(
                self.hub.url, name="Test Mac", config_path=self.config_path,
                no_browser=True, timeout=5, stream=output,
            )
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn(f"http://127.0.0.1:{self.hub.port}/pair", text)
        self.assertIn("Code: ABCD", text)
        self.assertNotIn(DEVICE_TOKEN, text)
        self.assertNotIn(DEVICE_CODE, text)
        summary = json.loads(text.strip().splitlines()[-1])
        self.assertTrue(summary["paired"])
        self.assertEqual(summary["device_id"], DEVICE_ID)
        self.assertEqual(summary["platform"], "macos")
        self.assertNotIn("device_token", summary)
        saved = client.load_config(self.config_path)
        self.assertEqual(saved["device_token"], DEVICE_TOKEN)
        self.assertEqual(saved["hub_url"], self.hub.url)
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(self.config_path.parent.stat().st_mode) & 0o077, 0)
        self.assertEqual(self.hub.registrations[0]["platform"], "macos")
        self.assertEqual(self.hub.registrations[0]["name"], "Test Mac")
        self.assertEqual(len(self.hub.token_requests), 2)
        self.assertEqual(self.hub.token_requests[0], {"device_code": DEVICE_CODE})

    def test_register_denied_and_expired_leave_no_config(self):
        for state in ("denied", "expired"):
            with self.subTest(state=state):
                self.hub.token_sequence = [state]
                error = io.StringIO()
                with redirect_stderr(error):
                    code = client.register(
                        self.hub.url, name="Test Mac", config_path=self.config_path,
                        no_browser=True, timeout=5, stream=io.StringIO(),
                    )
                self.assertEqual(code, 2)
                self.assertFalse(self.config_path.exists())
                self.assertIn(state, error.getvalue())

    def test_register_rejects_unreachable_hub_and_invalid_urls(self):
        result = client.main([
            "register", "--hub", "http://127.0.0.1:1", "--name", "X",
            "--config", str(self.config_path), "--no-browser", "--timeout", "1",
        ])
        self.assertEqual(result, 2)
        for bad in ("ftp://hub.example", "https://user:pass@hub.example", "https://hub.example/path",
                    "https://hub.example?x=1", "not-a-url"):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                client.validate_hub_url(bad)
        warning = io.StringIO()
        client.warn_if_insecure("http://192.168.1.20:18789", warning)
        self.assertIn("unencrypted HTTP", warning.getvalue())
        warning = io.StringIO()
        client.warn_if_insecure("http://127.0.0.1:18789", warning)
        self.assertEqual(warning.getvalue(), "")

    def test_register_ignores_http_proxy_environment(self):
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9",
                                          "http_proxy": "http://127.0.0.1:9"}):
            self.hub.token_sequence = ["approved"]
            code = client.register(
                self.hub.url, name="Test Mac", config_path=self.config_path,
                no_browser=True, timeout=5, stream=io.StringIO(),
            )
        self.assertEqual(code, 0)
        self.assertTrue(self.config_path.is_file())

    def test_config_rejects_unsafe_files_and_logout_removes_it(self):
        self.write_config()
        os.chmod(self.config_path, 0o644)
        with self.assertRaisesRegex(ValueError, "private"):
            client.load_config(self.config_path)
        os.chmod(self.config_path, 0o600)
        link = self.root / "link.json"
        link.symlink_to(self.config_path)
        with self.assertRaisesRegex(ValueError, "symlink"):
            client.load_config(link)
        output = io.StringIO()
        self.assertEqual(client.status(self.config_path, stream=output), 0)
        status = json.loads(output.getvalue())
        self.assertTrue(status["configured"])
        self.assertNotIn("device_token", output.getvalue())
        self.assertNotIn(DEVICE_TOKEN, output.getvalue())
        output = io.StringIO()
        self.assertEqual(client.logout(self.config_path, stream=output), 0)
        self.assertTrue(json.loads(output.getvalue())["logged_out"])
        self.assertFalse(self.config_path.exists())
        output = io.StringIO()
        self.assertEqual(client.status(self.config_path, stream=output), 1)
        self.assertFalse(json.loads(output.getvalue())["configured"])

    def test_run_once_executes_fake_backend_command_and_posts_result(self):
        self.write_config()
        self.hub.commands = [
            {"id": "cmd-1", "action": "list_windows", "arguments": {}, "timeout_ms": 30000,
             "created_at": 1.0},
            {"id": "cmd-2", "action": "click", "arguments": {"x": 10, "y": 20, "window_id": 101},
             "timeout_ms": 30000, "created_at": 1.0},
        ]
        for _ in range(2):
            self.assertEqual(client.run_agent(self.config_path, backend_name="fake", once=True), 0)
        self.assertEqual(len(self.hub.results), 2)
        first, second = self.hub.results
        self.assertTrue(first["ok"])
        self.assertIn("windows", first["result"])
        self.assertEqual(first["id"], "cmd-1")
        self.assertTrue(second["ok"])
        self.assertEqual(second["id"], "cmd-2")
        self.assertEqual(second["result"]["dispatch_state"], "dispatched")
        self.assertTrue(second["result"]["requires_fresh_observation"])

    def test_poll_once_uploads_result_larger_than_default_request_limit(self):
        class LargeScreenshotBackend(FakeBackend):
            def screenshot(self, window_id=None, app=None):
                # A real full-screen PNG easily exceeds the 1 MB default request bound.
                return {
                    "png_base64": "A" * 1_200_000,
                    "width": 1,
                    "height": 1,
                    "window_id": window_id,
                    "coordinate_space": "window_points",
                }

        self.hub.commands = [
            {"id": "cmd-big", "action": "screenshot", "arguments": {},
             "timeout_ms": 30000, "created_at": 1.0},
        ]
        error = io.StringIO()
        with redirect_stderr(error):
            outcome, code = client.poll_once(
                self.hub.url, DEVICE_TOKEN, LargeScreenshotBackend(),
                wait=0, poll_timeout=5.0,
            )
        self.assertEqual((outcome, code), ("command", 0))
        self.assertNotIn("Warning", error.getvalue())
        self.assertEqual(len(self.hub.results), 1)
        body = self.hub.results[0]
        self.assertEqual(body["id"], "cmd-big")
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["result"]["png_base64"]), 1_200_000)
        self.assertGreater(len(json.dumps(body, separators=(",", ":"))),
                           protocol.MAX_REQUEST_BYTES)
        self.assertLessEqual(len(json.dumps(body, separators=(",", ":"))),
                             protocol.MAX_RESULT_BYTES)

    def test_hub_json_default_request_limit_is_still_enforced(self):
        with self.assertRaisesRegex(client.HubError, "Request exceeds the size limit"):
            client.hub_json(
                self.hub.url, protocol.AGENT_RESULT_PATH, method="POST",
                payload={"data": "x" * protocol.MAX_REQUEST_BYTES},
                token=DEVICE_TOKEN,
            )
        self.assertEqual(self.hub.results, [])

    def test_result_whose_body_exceeds_wire_limit_becomes_failure(self):
        class BigResultBackend(FakeBackend):
            def list_windows(self, app=None, pid=None):
                # Fits the result limit alone, but the JSON envelope pushes the body over it.
                return {"windows": [{"blob": "x" * (protocol.MAX_RESULT_BYTES - 40)}]}

        body = client.handle_command(
            BigResultBackend(),
            {"id": "cmd-big", "action": "list_windows", "arguments": {}},
        )
        self.assertFalse(body["ok"])
        self.assertIn("size limit", body["error"])
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(encoded), protocol.MAX_RESULT_BYTES)

    def test_invalid_command_returns_error_without_dispatching(self):
        self.write_config()
        self.hub.commands = [
            {"id": "cmd-bad", "action": "click", "arguments": {"x": 1}, "timeout_ms": 30000,
             "created_at": 1.0},
            {"id": "cmd-unknown", "action": "format_disk", "arguments": {},
             "timeout_ms": 30000, "created_at": 1.0},
        ]
        for _ in range(2):
            self.assertEqual(client.run_agent(self.config_path, backend_name="fake", once=True), 0)
        self.assertEqual(len(self.hub.results), 2)
        for body in self.hub.results:
            self.assertFalse(body["ok"])
            self.assertIsNone(body["result"])
            self.assertTrue(body["error"])
            self.assertNotIn(DEVICE_TOKEN, body["error"])
        self.assertIn("y", self.hub.results[0]["error"])
        self.assertIn("Unknown device action", self.hub.results[1]["error"])

    def test_backend_failure_is_reported_as_failed_result(self):
        class Exploding(FakeBackend):
            def list_windows(self, app=None, pid=None):
                raise RuntimeError("secret path /Users/private should not leak")

        body = client.handle_command(
            Exploding(),
            {"id": "cmd-1", "action": "list_windows", "arguments": {}},
        )
        self.assertFalse(body["ok"])
        self.assertIn("failed", body["error"].lower())
        self.assertNotIn("/Users/private", body["error"])

    def test_poll_rejection_exits_with_pairing_message(self):
        self.write_config()
        self.hub.poll_status = 401
        error = io.StringIO()
        with redirect_stderr(error):
            code = client.run_agent(self.config_path, backend_name="fake", once=True)
        self.assertEqual(code, 2)
        self.assertIn("rejected", error.getvalue())
        self.assertNotIn(DEVICE_TOKEN, error.getvalue())

    def test_poll_network_failure_once_returns_error(self):
        self.write_config(hub_url="http://127.0.0.1:1")
        error = io.StringIO()
        with redirect_stderr(error):
            code = client.run_agent(self.config_path, backend_name="fake", once=True)
        self.assertEqual(code, 2)
        self.assertIn("Cannot reach", error.getvalue())

    def test_unknown_backend_name_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown backend"):
            client._backend_name("bogus")


if __name__ == "__main__":
    unittest.main()
