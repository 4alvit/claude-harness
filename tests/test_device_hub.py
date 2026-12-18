"""Offline checks for the Harness Device Agent pairing hub."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import hub as hub_module  # noqa: E402
from agent import protocol  # noqa: E402


class FakeClock:
    def __init__(self, start=1000.0):
        self.value = start

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class HubTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state_dir = Path(self.temporary.name) / "hub-state"
        self.clock = FakeClock()
        self.hub = hub_module.Hub(self.state_dir, clock=self.clock)
        self.server = hub_module.create_server(self.hub, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.admin_token = self.hub.admin_token

    def _stop(self):
        self.hub.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, method, path, *, json_body=None, form=None, body=None,
                headers=None, timeout=10):
        hdrs = dict(headers or {})
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif body is not None:
            data = body if isinstance(body, bytes) else body.encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return response.status, response.read(), dict(response.headers.items())
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers.items())

    def json_request(self, method, path, *, json_body=None, headers=None, timeout=10):
        status, raw, response_headers = self.request(
            method, path, json_body=json_body, headers=headers, timeout=timeout)
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeError):
            self.fail(f"Response was not JSON: {raw[:200]!r}")
        return status, payload, response_headers

    def admin_headers(self, token=None):
        return {protocol.ADMIN_HEADER: self.admin_token if token is None else token}

    def register(self, name="Demo Mac", platform="macos", version="1.0.0"):
        status, payload, _ = self.json_request("POST", protocol.AGENT_REGISTER_PATH, json_body={
            "name": name, "platform": platform, "version": version})
        self.assertEqual(status, 200, payload)
        return payload

    def decide(self, code, decision="approve"):
        return self.request("POST", protocol.HUB_PAIR_DECISION_PATH, headers=self.admin_headers(),
                            json_body={"code": code, "decision": decision})

    def pair_device(self, name="Demo Mac", platform="macos", version="1.0.0"):
        registration = self.register(name=name, platform=platform, version=version)
        status, raw, _ = self.request("POST", protocol.PAIR_PATH, form={"code": registration["user_code"]})
        self.assertEqual(status, 200)
        self.assertIn(registration["user_code"].encode(), raw)
        status, raw, _ = self.decide(registration["user_code"])
        self.assertEqual(status, 200)
        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": registration["device_code"]})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["status"], "approved")
        return {**registration, "device_id": payload["device_id"],
                "device_token": payload["device_token"]}

    def start_async(self, function):
        box = {}

        def run():
            try:
                box["value"] = function()
            except BaseException as exc:  # surfaced in the assertion message
                box["error"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, box

    def wait_online(self, device_id, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, payload, _ = self.json_request(
                "GET", protocol.HUB_DEVICES_PATH, headers=self.admin_headers())
            self.assertEqual(status, 200)
            for device in payload["devices"]:
                if device["id"] == device_id and device["online"]:
                    return device
            time.sleep(0.02)
        self.fail("Device did not become online")

    def test_full_pairing_command_and_result_flow(self):
        info = os.stat(self.state_dir)
        self.assertEqual(info.st_mode & 0o777, 0o700)
        state = json.loads((self.state_dir / "state.json").read_text())
        self.assertEqual(state["schema_version"], 1)
        self.assertTrue(state["admin_token"].startswith("hha_"))
        self.assertEqual(state["url"], self.base)
        self.assertEqual(os.stat(self.state_dir / "state.json").st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.state_dir / "devices.json").st_mode & 0o777, 0o600)

        name = "Mac <script>alert(1)</script>"
        registration = self.register(name=name)
        self.assertRegex(registration["user_code"], r"^[A-Z]{4}$")
        self.assertRegex(registration["device_code"], r"^[0-9a-f]{64}$")
        self.assertEqual(registration["verification_url"], self.base + "/pair")
        self.assertEqual(registration["expires_in"], protocol.CODE_TTL_SECONDS)
        self.assertEqual(registration["poll_interval"], protocol.POLL_INTERVAL_SECONDS)
        self.assertTrue(set(registration["user_code"]) <= set(protocol.USER_CODE_ALPHABET))

        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": registration["device_code"]})
        self.assertEqual((status, payload), (200, {"status": "pending"}))

        status, raw, headers = self.request("GET", protocol.PAIR_PATH)
        self.assertEqual(status, 200)
        self.assertIn(b"Pairing code", raw)
        self.assertIn("default-src 'none'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("no-store", headers.get("Cache-Control", ""))

        code = registration["user_code"]
        messy = " " + code[:2].lower() + "-" + code[2:].lower() + " "
        status, raw, _ = self.request("POST", protocol.PAIR_PATH, form={"code": messy})
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertIn("Mac &lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("macos", html)
        self.assertIn("1.0.0", html)
        self.assertIn(code, html)
        self.assertIn("bin/harness-device-hub approve --code " + code, html)
        self.assertIn("bin/harness-device-hub deny --code " + code, html)
        self.assertNotIn("/pair/decision", html)

        status, raw, _ = self.decide(code, "approve")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"approved": True})
        status, raw, _ = self.decide(code, "approve")
        self.assertEqual(status, 410)
        status, raw, _ = self.request("POST", protocol.PAIR_PATH, form={"code": code})
        self.assertEqual(status, 404)

        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": registration["device_code"]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "approved")
        self.assertRegex(payload["device_id"], r"^dev_[0-9a-f]{16}$")
        self.assertRegex(payload["device_token"], r"^hda_[A-Za-z0-9_-]{32,128}$")
        device_id = payload["device_id"]
        token = payload["device_token"]
        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": registration["device_code"]})
        self.assertEqual((status, payload), (410, {"status": "already_issued"}))

        devices_raw = (self.state_dir / "devices.json").read_text()
        self.assertNotIn(token, devices_raw)
        self.assertNotIn(registration["device_code"], devices_raw)
        self.assertIn(protocol.hash_token(token), devices_raw)
        self.assertEqual(os.stat(self.state_dir / "devices.json").st_mode & 0o777, 0o600)

        status, payload, _ = self.json_request(
            "GET", protocol.HUB_DEVICES_PATH, headers=self.admin_headers())
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["devices"]), 1)
        device = payload["devices"][0]
        self.assertEqual(set(device), {"id", "name", "platform", "version",
                                       "created_at", "last_seen", "online"})
        self.assertEqual(device["id"], device_id)
        self.assertEqual(device["name"], name)
        self.assertFalse(device["online"])

        auth = {"Authorization": "Bearer " + token}
        poll_thread, poll_box = self.start_async(
            lambda: self.json_request("GET", protocol.AGENT_POLL_PATH + "?wait=3",
                                      headers=auth, timeout=6))
        self.wait_online(device_id)
        request_thread, request_box = self.start_async(
            lambda: self.json_request("POST", protocol.HUB_REQUEST_PATH, headers=self.admin_headers(),
                                      json_body={"action": "info", "arguments": {}, "timeout_ms": 3000}))
        poll_thread.join(4)
        self.assertNotIn("error", poll_box)
        poll_status, poll_payload, _ = poll_box["value"]
        self.assertEqual(poll_status, 200)
        command = poll_payload["command"]
        self.assertIsNotNone(command)
        self.assertEqual(set(command), {"id", "action", "arguments", "timeout_ms", "created_at"})
        self.assertEqual(command["action"], "info")
        self.assertEqual(command["arguments"], {})
        self.assertEqual(command["timeout_ms"], 3000)
        self.assertTrue(command["id"].startswith("cmd_"))
        self.assertEqual(command["created_at"], self.clock.value)

        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_RESULT_PATH, headers=auth, json_body={
                "id": command["id"], "ok": True,
                "result": {"platform": "macos", "permissions": {"accessibility": True}},
                "error": None})
        self.assertEqual((status, payload), (200, {}))
        request_thread.join(4)
        self.assertNotIn("error", request_box)
        request_status, request_payload, _ = request_box["value"]
        self.assertEqual(request_status, 200)
        self.assertTrue(request_payload["ok"])
        self.assertEqual(request_payload["result"]["platform"], "macos")
        self.assertEqual(request_payload["device_id"], device_id)
        self.assertEqual(request_payload["command_id"], command["id"])

    def test_denial_expiry_and_auth_failures(self):
        registration = self.register(name="Denied Phone", platform="android")
        status, raw, _ = self.decide(registration["user_code"], "deny")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"approved": False})
        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": registration["device_code"]})
        self.assertEqual((status, payload), (200, {"status": "denied"}))
        status, _, _ = self.request("POST", protocol.PAIR_PATH, form={"code": registration["user_code"]})
        self.assertEqual(status, 404)
        status, payload, _ = self.json_request(
            "GET", protocol.HUB_DEVICES_PATH, headers=self.admin_headers())
        self.assertEqual(payload["devices"], [])

        expiring = self.register(name="Slow Device", platform="linux")
        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": expiring["device_code"]})
        self.assertEqual(payload, {"status": "pending"})
        self.clock.advance(protocol.CODE_TTL_SECONDS + 1)
        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": expiring["device_code"]})
        self.assertEqual((status, payload), (200, {"status": "expired"}))
        status, _, _ = self.request("POST", protocol.PAIR_PATH, form={"code": expiring["user_code"]})
        self.assertEqual(status, 404)
        status, _, _ = self.decide(expiring["user_code"], "approve")
        self.assertEqual(status, 410)

        status, payload, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH, json_body={
            "device_code": "0" * 64})
        self.assertEqual((status, payload), (404, {"status": "unknown"}))

        for headers in (None, {}, self.admin_headers("hha_wrong")):
            status, payload, _ = self.json_request(
                "GET", protocol.HUB_DEVICES_PATH, headers=headers)
            self.assertEqual(status, 401)

        status, payload, _ = self.json_request(
            "GET", protocol.AGENT_POLL_PATH + "?wait=0")
        self.assertEqual(status, 401)
        for value in ("Basic abc", "Bearer not-a-token", "Bearer hda_" + "a" * 40):
            status, _, _ = self.json_request(
                "GET", protocol.AGENT_POLL_PATH + "?wait=0", headers={"Authorization": value})
            self.assertEqual(status, 401)

    def test_validation_limits_html_escaping_and_rate_limits(self):
        duplicate = b'{"name":"a","name":"b","platform":"macos","version":"1"}'
        status, _, _ = self.request("POST", protocol.AGENT_REGISTER_PATH, body=duplicate,
                                    headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        for body in ({"name": "a", "platform": "beos", "version": "1"},
                     {"name": "a", "platform": "macos", "version": "1", "extra": 1},
                     {"name": " ", "platform": "macos", "version": "1"}):
            status, payload, _ = self.json_request(
                "POST", protocol.AGENT_REGISTER_PATH, json_body=body)
            self.assertEqual(status, 400, payload)
        status, _, _ = self.request("POST", protocol.AGENT_REGISTER_PATH, body=b"")
        self.assertEqual(status, 400)
        status, _, _ = self.json_request("POST", protocol.AGENT_TOKEN_PATH,
                                         json_body={"device_code": "abc"})
        self.assertEqual(status, 400)

        status, payload, _ = self.json_request(
            "GET", "/api/unknown", headers=self.admin_headers())
        self.assertEqual(status, 404)
        status, payload, headers = self.json_request(
            "POST", protocol.HUB_DEVICES_PATH, headers=self.admin_headers(), json_body={})
        self.assertEqual(status, 405)
        self.assertEqual(headers.get("Allow"), "GET")

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.putrequest("POST", protocol.AGENT_REGISTER_PATH)
        connection.putheader("Content-Length", str(protocol.MAX_REQUEST_BYTES + 1))
        connection.putheader("Content-Type", "application/json")
        connection.endheaders()
        response = connection.getresponse()
        self.assertEqual(response.status, 413)
        response.read()
        connection.close()

        for _ in range(10):
            status, _, _ = self.request("POST", protocol.PAIR_PATH, form={"code": "QQQQ"})
            self.assertEqual(status, 404)
        status, _, _ = self.request("POST", protocol.PAIR_PATH, form={"code": "QQQQ"})
        self.assertEqual(status, 429)

        for _ in range(10):
            self.register(name="Rate Test")
        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_REGISTER_PATH,
            json_body={"name": "Eleventh", "platform": "macos", "version": "1"})
        self.assertEqual(status, 429)

    def test_result_limits_and_wrong_device(self):
        first = self.pair_device(name="First", platform="macos")
        second = self.pair_device(name="Second", platform="windows")
        first_auth = {"Authorization": "Bearer " + first["device_token"]}
        second_auth = {"Authorization": "Bearer " + second["device_token"]}

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.putrequest("POST", protocol.AGENT_RESULT_PATH)
        connection.putheader("Content-Length", str(protocol.MAX_RESULT_BYTES + 1))
        connection.putheader("Authorization", first_auth["Authorization"])
        connection.putheader("Content-Type", "application/json")
        connection.endheaders()
        response = connection.getresponse()
        self.assertEqual(response.status, 413)
        response.read()
        connection.close()

        dispatch_thread, dispatch_box = self.start_async(
            lambda: self.json_request("POST", protocol.HUB_REQUEST_PATH, headers=self.admin_headers(),
                                      json_body={"device_id": first["device_id"], "action": "info",
                                                 "arguments": {}, "timeout_ms": 3000}))
        poll_status, poll_payload, _ = self.json_request(
            "GET", protocol.AGENT_POLL_PATH + "?wait=2", headers=first_auth)
        self.assertEqual(poll_status, 200)
        command_id = poll_payload["command"]["id"]
        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_RESULT_PATH, headers=second_auth,
            json_body={"id": command_id, "ok": True, "result": {}, "error": None})
        self.assertEqual(status, 404)
        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_RESULT_PATH, headers=first_auth,
            json_body={"id": command_id, "ok": True, "result": {"ok": 1}, "error": None})
        self.assertEqual(status, 200)
        dispatch_thread.join(4)
        self.assertTrue(dispatch_box["value"][1]["ok"])

    def test_timeout_device_selection_and_revoke(self):
        first = self.pair_device(name="First Mac", platform="macos")
        second = self.pair_device(name="Second Linux", platform="linux")
        first_auth = {"Authorization": "Bearer " + first["device_token"]}
        second_auth = {"Authorization": "Bearer " + second["device_token"]}

        started = time.monotonic()
        status, payload, _ = self.json_request(
            "POST", protocol.HUB_REQUEST_PATH, headers=self.admin_headers(),
            json_body={"device_id": first["device_id"], "action": "info",
                       "arguments": {}, "timeout_ms": 150})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertIn("timeout", payload["error"].lower())
        self.assertTrue(payload["command_id"].startswith("cmd_"))
        self.assertLess(time.monotonic() - started, 3)
        status, _, _ = self.json_request(
            "POST", protocol.AGENT_RESULT_PATH, headers=first_auth,
            json_body={"id": payload["command_id"], "ok": True, "result": {}, "error": None})
        self.assertEqual(status, 404)

        status, payload, _ = self.json_request(
            "POST", protocol.HUB_REQUEST_PATH, headers=self.admin_headers(),
            json_body={"action": "info", "arguments": {}, "timeout_ms": 200})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "No paired device is online")

        for body in ({"device_id": "dev_" + "0" * 16, "action": "info", "arguments": {}},
                     {"device_id": first["device_id"], "action": "nope", "arguments": {}},
                     {"device_id": first["device_id"], "action": "click",
                      "arguments": {"x": -1, "y": 2}},
                     {"device_id": first["device_id"], "action": "info", "arguments": {},
                      "timeout_ms": 0}):
            status, payload, _ = self.json_request(
                "POST", protocol.HUB_REQUEST_PATH, headers=self.admin_headers(), json_body=body)
            if "device_id" in body and body["device_id"].startswith("dev_") and body["device_id"] != first["device_id"]:
                self.assertEqual(status, 200)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error"], "Unknown paired device")
            else:
                self.assertEqual(status, 400, (body, payload))

        for auth in (first_auth, second_auth):
            status, payload, _ = self.json_request(
                "GET", protocol.AGENT_POLL_PATH + "?wait=0", headers=auth)
            self.assertEqual(status, 200)
            self.assertIsNone(payload["command"])
        status, payload, _ = self.json_request(
            "POST", protocol.HUB_REQUEST_PATH, headers=self.admin_headers(),
            json_body={"action": "info", "arguments": {}, "timeout_ms": 200})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertIn("Multiple paired devices are online", payload["error"])
        self.assertIn(first["device_id"], payload["error"])
        self.assertIn(second["device_id"], payload["error"])

        # A waiting poll on the second device wakes with 401 when it is revoked.
        poll_thread, poll_box = self.start_async(
            lambda: self.json_request("GET", protocol.AGENT_POLL_PATH + "?wait=5",
                                      headers=second_auth, timeout=8))
        time.sleep(0.1)
        status, payload, _ = self.json_request(
            "POST", protocol.HUB_REVOKE_PATH, headers=self.admin_headers(),
            json_body={"device_id": second["device_id"]})
        self.assertEqual((status, payload), (200, {"revoked": True}))
        status, payload, _ = self.json_request(
            "POST", protocol.HUB_REVOKE_PATH, headers=self.admin_headers(),
            json_body={"device_id": second["device_id"]})
        self.assertEqual((status, payload), (200, {"revoked": False}))
        poll_thread.join(3)
        self.assertNotIn("error", poll_box)
        self.assertEqual(poll_box["value"][0], 401)
        status, _, _ = self.json_request(
            "GET", protocol.AGENT_POLL_PATH + "?wait=0", headers=second_auth)
        self.assertEqual(status, 401)
        status, payload, _ = self.json_request(
            "GET", protocol.HUB_DEVICES_PATH, headers=self.admin_headers())
        self.assertEqual([device["id"] for device in payload["devices"]], [first["device_id"]])

    def test_pair_decision_requires_owner_admin_token(self):
        registration = self.register(name="Self Approve")
        code = registration["user_code"]
        # The old unauthenticated page form is gone: a device cannot approve itself.
        status, _, _ = self.request("POST", "/pair/decision",
                                    form={"code": code, "decision": "approve"})
        self.assertEqual(status, 404)
        for headers in (None, {}, {"X-Harness-Hub-Token": "hha_wrong_token_1234567890"}):
            status, payload, _ = self.json_request(
                "POST", protocol.HUB_PAIR_DECISION_PATH, headers=headers,
                json_body={"code": code, "decision": "approve"})
            self.assertEqual(status, 401)
        for body in ({"code": code}, {"code": code, "decision": "approve", "extra": 1},
                     {"code": code, "decision": "maybe"}, {"code": 1, "decision": "approve"}):
            status, payload, _ = self.json_request(
                "POST", protocol.HUB_PAIR_DECISION_PATH, headers=self.admin_headers(),
                json_body=body)
            self.assertEqual(status, 400, payload)
        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_TOKEN_PATH,
            json_body={"device_code": registration["device_code"]})
        self.assertEqual((status, payload), (200, {"status": "pending"}))
        status, raw, _ = self.request("POST", protocol.PAIR_PATH, form={"code": code})
        self.assertEqual(status, 200)
        self.assertNotIn(b"/pair/decision", raw)
        self.assertIn(b"harness-device-hub approve --code", raw)

    def test_cli_approve_and_deny(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        helper = str(ROOT / "bin" / "harness-device-hub")
        first = self.register(name="CLI Approve", platform="macos")
        result = subprocess.run(
            [sys.executable, helper, "approve", "--code", first["user_code"].lower(),
             "--state-dir", str(self.state_dir)],
            capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"approved": True})
        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_TOKEN_PATH, json_body={"device_code": first["device_code"]})
        self.assertEqual(payload["status"], "approved")
        second = self.register(name="CLI Deny", platform="linux")
        result = subprocess.run(
            [sys.executable, helper, "deny", "--code", second["user_code"],
             "--state-dir", str(self.state_dir)],
            capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"approved": False})
        status, payload, _ = self.json_request(
            "POST", protocol.AGENT_TOKEN_PATH, json_body={"device_code": second["device_code"]})
        self.assertEqual(payload["status"], "denied")
        bad = subprocess.run(
            [sys.executable, helper, "approve", "--code", "nope",
             "--state-dir", str(self.state_dir)],
            capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("four letters", bad.stderr)

    def test_pair_decision_unknown_codes_are_rate_limited(self):
        for _ in range(hub_module.PAIR_FAIL_LIMIT):
            status, _, _ = self.decide("ZZZZ", "approve")
            self.assertEqual(status, 404)
        status, raw, _ = self.decide("ZZZZ", "approve")
        self.assertEqual(status, 429)
        self.assertIn(b"Too many incorrect pairing codes", raw)

    def test_cli_help_devices_url_and_revoke(self):
        paired = self.pair_device(name="CLI Mac", platform="macos")
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        helper = str(ROOT / "bin" / "harness-device-hub")
        result = subprocess.run([sys.executable, helper, "--help"], capture_output=True,
                                text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run([sys.executable, helper, "url", "--state-dir", str(self.state_dir)],
                                capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), self.base + "/pair")
        result = subprocess.run([sys.executable, helper, "devices", "--state-dir", str(self.state_dir)],
                                capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        devices = json.loads(result.stdout)["devices"]
        self.assertEqual([device["id"] for device in devices], [paired["device_id"]])
        self.assertNotIn("token_hash", devices[0])
        result = subprocess.run([sys.executable, helper, "revoke", "--state-dir", str(self.state_dir),
                                 "--device-id", paired["device_id"]],
                                capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"revoked": True})

    def test_state_directory_rejects_symlink_and_loose_permissions(self):
        link = Path(self.temporary.name) / "link"
        link.symlink_to(self.state_dir, target_is_directory=True)
        with self.assertRaises(ValueError):
            hub_module.Hub(link, clock=self.clock)
        loose = Path(self.temporary.name) / "loose"
        loose.mkdir()
        os.chmod(loose, 0o755)
        with self.assertRaises(ValueError):
            hub_module.Hub(loose, clock=self.clock)
        bad_file = Path(self.temporary.name) / "bad-state"
        bad_file.mkdir(mode=0o700)
        os.chmod(bad_file, 0o700)
        (bad_file / "state.json").write_text("{}")
        os.chmod(bad_file / "state.json", 0o644)
        with self.assertRaises(ValueError):
            hub_module.Hub(bad_file, clock=self.clock)


if __name__ == "__main__":
    unittest.main()
