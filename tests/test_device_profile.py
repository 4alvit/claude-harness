"""Offline checks for the opt-in device profiles and MCP bridge."""
import base64
import http.server
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
import tool_capabilities as capabilities
import worker_instructions as instructions
from agent import protocol

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
ADMIN_TOKEN = "hha_test_admin_token_1234567890abcdef"
ONLINE_ID = "dev_0123456789abcdef"
OFFLINE_ID = "dev_fedcba9876543210"


class StubHub:
    def __init__(self):
        self.requests = []
        self.state = {"devices": [{"id": ONLINE_ID, "name": "Test Mac", "platform": "macos", "online": True},
                                  {"id": OFFLINE_ID, "name": "Old Phone", "platform": "android", "online": False}],
                      "result": {"value": "ok"},
                      "ok": True, "error": None, "status": 200}
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _reply(self, status, body):
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                hub.requests.append((self.command, self.path, dict(self.headers), None))
                if self.headers.get(protocol.ADMIN_HEADER) != ADMIN_TOKEN:
                    self._reply(403, {"error": "Forbidden"})
                elif self.path == protocol.HUB_DEVICES_PATH:
                    self._reply(200, {"devices": hub.state["devices"]})
                else:
                    self._reply(404, {"error": "Not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                hub.requests.append((self.command, self.path, dict(self.headers), body))
                if self.headers.get(protocol.ADMIN_HEADER) != ADMIN_TOKEN:
                    self._reply(403, {"error": "Forbidden"})
                elif self.path == protocol.HUB_REQUEST_PATH:
                    if hub.state["status"] != 200:
                        self._reply(hub.state["status"], {"error": hub.state.get("error") or "error"})
                        return
                    result = hub.state["result"]
                    if isinstance(result, dict) and result.get("__screenshot__"):
                        result = {"png_base64": base64.b64encode(PNG).decode("ascii"), "width": 1,
                                  "height": 1, "window_id": 101, "coordinate_space": "window_points",
                                  "untrusted_content": True}
                    self._reply(200, {"ok": hub.state["ok"], "result": result, "error": hub.state["error"],
                                      "device_id": body.get("device_id"),
                                      "command_id": "cmd_0123456789abcdef"})
                else:
                    self._reply(404, {"error": "Not found"})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class McpProcess:
    def __init__(self, state_dir, *extra):
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "bin/device-mcp"), "--state-dir", str(state_dir), *extra],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.identifier = 0

    def request(self, method, params=None):
        self.identifier += 1
        message = {"jsonrpc": "2.0", "id": self.identifier, "method": method}
        if params is not None:
            message["params"] = params
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError("MCP server closed: " + self.process.stderr.read())
        return json.loads(line)

    def call(self, name, arguments=None):
        response = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        return response["result"]

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
            self.process.stderr.close()


class DeviceProfileTests(unittest.TestCase):
    def test_profiles_are_opt_in_and_tools_are_exact(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        setup = runpy.run_path(str(ROOT / "bin/setup"))
        import execution_backend
        import model_policy
        observe = {"mcp__device__list_devices", "mcp__device__info", "mcp__device__list_apps",
                   "mcp__device__list_windows", "mcp__device__screenshot", "mcp__device__ui_tree"}
        control = {"mcp__device__click", "mcp__device__move", "mcp__device__type", "mcp__device__key",
                   "mcp__device__scroll", "mcp__device__drag", "mcp__device__set_value",
                   "mcp__device__launch_app", "mcp__device__open_url", "mcp__device__cursor"}
        for profile in ("device", "device-observe"):
            self.assertIn(profile, execution_backend.NATIVE_PROFILES)
            self.assertIn(profile, model_policy.PROFILES)
            self.assertNotIn(profile, setup["DEFAULT_PROFILES"])
        self.assertEqual(set(runner["permitted_tools"]("device-observe")), observe)
        self.assertEqual(set(runner["permitted_tools"]("device")), observe | control)
        self.assertNotIn("device", setup["configurations"]("fcc")["mcp.full.json"])
        self.assertFalse(any("__device__" in name for name in runner["permitted_tools"]("full")))
        with self.assertRaises(ValueError):
            runner["selected_tools"]("device-observe", "mcp__device__click")
        configs = setup["configurations"]("claude-native")
        self.assertEqual(Path(configs["mcp.device.json"]["device"]["command"]).resolve(),
                         Path(sys.executable).resolve())
        self.assertEqual(configs["mcp.device.json"]["device"]["args"][-2], "--state-dir")
        self.assertEqual(configs["mcp.device-observe.json"]["device"]["args"][-1], "--observe")

    def test_capabilities_are_text_or_image_as_selected_without_desktop_lock(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        observe = ["mcp__device__ui_tree"]
        self.assertFalse(capabilities.requirements("device-observe", observe)["requires_image"])
        self.assertFalse(capabilities.requirements("device-observe", observe)["desktop_lock"])
        self.assertEqual(capabilities.allowed_modes("device-observe", observe), ["read", "act"])
        self.assertTrue(capabilities.requirements("device", ["mcp__device__screenshot"])["requires_image"])
        self.assertNotIn("read", capabilities.allowed_modes("device", ["mcp__device__click"]))
        self.assertEqual(capabilities.allowed_modes("device", ["mcp__device__click"]), ["act"])
        for profile in ("device", "device-observe"):
            for name in runner["permitted_tools"](profile):
                self.assertEqual(capabilities.describe(name, profile)["server"], "device")
        import model_policy
        self.assertEqual(model_policy.select_model(None, "device-observe", offline=True,
                                                   require_image=False)["alias"], "north")
        self.assertEqual(model_policy.default_model("device"), "qwen")

    def test_instructions_load_only_when_selected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            shutil.copy2(ROOT / "WORKER_CONTRACT.md", root / "WORKER_CONTRACT.md")
            shutil.copytree(ROOT / "instructions", root / "instructions")
            runner = runpy.run_path(str(ROOT / "bin/harness"))
            for profile in ("device", "device-observe"):
                text, metadata = instructions.load(root, profile, runner["permitted_tools"](profile))
                self.assertEqual(metadata["sections"], ["device"])
                self.assertIn("Remote device agent", text)
            text, metadata = instructions.load(root, "full", ("Bash",))
            self.assertNotIn("Remote device agent", text)
            self.assertNotIn("device", metadata["sections"])

    def test_doctor_readiness_flags_and_selected_server_gate(self):
        sys.path.insert(0, str(ROOT / "bin"))
        self.addCleanup(lambda: sys.path.remove(str(ROOT / "bin")) if str(ROOT / "bin") in sys.path else None)
        doctor = runpy.run_path(str(ROOT / "bin/doctor"))
        checks = {"backend": "claude-native",
                  "native_runtime": {"compatible": True},
                  "claude_cli": {"compatible": True},
                  "native_auth": {"ready": True},
                  "reporting_available": True,
                  "device_available": True,
                  "profile_configs": {"device": {"valid": True}, "device-observe": {"valid": True}}}
        ready = doctor["profile_readiness"](checks)
        self.assertTrue(ready["device_ready"])
        self.assertTrue(ready["device-observe_ready"])
        selected = dict(checks)
        selected["device_available"] = False
        self.assertFalse(doctor["selected_readiness"](selected, "device-observe",
                                                      ["mcp__device__info"]))

    def test_check_command_is_local_and_validates_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            missing = subprocess.run([sys.executable, str(ROOT / "bin/device-mcp"),
                                      "--state-dir", str(directory), "check"],
                                     capture_output=True, text=True, timeout=15)
            self.assertEqual(missing.returncode, 2)
            details = json.loads(missing.stdout)
            self.assertFalse(details["compatible"])
            self.assertFalse(details["device_verified"])
            (directory / "state.json").write_text(json.dumps(
                {"schema_version": 1, "url": "http://127.0.0.1:18789", "admin_token": ADMIN_TOKEN}))
            os.chmod(directory / "state.json", 0o600)
            ok = subprocess.run([sys.executable, str(ROOT / "bin/device-mcp"),
                                 "--state-dir", str(directory), "--observe", "check"],
                                capture_output=True, text=True, timeout=15)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            details = json.loads(ok.stdout)
            self.assertTrue(details["compatible"])
            self.assertTrue(details["hub_configured"])
            self.assertFalse(details["device_verified"])
            self.assertTrue(details["observe"])
            self.assertNotIn(ADMIN_TOKEN, ok.stdout + ok.stderr)
            if os.name != "nt":
                os.chmod(directory / "state.json", 0o644)
                loose = subprocess.run([sys.executable, str(ROOT / "bin/device-mcp"),
                                        "--state-dir", str(directory), "check"],
                                       capture_output=True, text=True, timeout=15)
                self.assertEqual(loose.returncode, 2)
                self.assertIn("private permissions", loose.stdout)


class DeviceBridgeTests(unittest.TestCase):
    def setUp(self):
        self.hub = StubHub()
        self.addCleanup(self.hub.close)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state_dir = Path(self.temporary.name)
        (self.state_dir / "state.json").write_text(json.dumps(
            {"schema_version": 1, "url": self.hub.url, "admin_token": ADMIN_TOKEN}))
        os.chmod(self.state_dir / "state.json", 0o600)

    def client(self, *extra):
        client = McpProcess(self.state_dir, *extra)
        self.addCleanup(client.close)
        return client

    def test_catalog_initialize_and_protocol_errors(self):
        client = self.client()
        initialized = client.request("initialize", {"protocolVersion": "2024-11-05"})
        self.assertEqual(initialized["result"]["serverInfo"]["name"], "device")
        tools = client.request("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertEqual(names, {"list_devices", "info", "list_apps", "list_windows", "screenshot",
                                 "ui_tree", "click", "move", "type", "key", "scroll", "drag",
                                 "set_value", "launch_app", "open_url", "cursor"})
        by_name = {tool["name"]: tool for tool in tools}
        self.assertTrue(by_name["ui_tree"]["annotations"]["readOnlyHint"])
        self.assertTrue(by_name["screenshot"]["annotations"]["readOnlyHint"])
        self.assertFalse(by_name["click"]["annotations"]["readOnlyHint"])
        self.assertTrue(by_name["click"]["annotations"]["destructiveHint"])
        self.assertFalse(by_name["list_devices"]["inputSchema"]["additionalProperties"])
        self.assertEqual(client.request("ping")["result"], {})
        unknown = client.request("nope/method")
        self.assertEqual(unknown["error"]["code"], -32601)
        response = client.request("tools/call", {"name": "no_such_tool", "arguments": {}})
        self.assertTrue(response["result"]["isError"])
        self.assertEqual(self.hub.requests, [])

    def test_observe_profile_hides_and_rejects_control_tools(self):
        client = self.client("--observe")
        names = {tool["name"] for tool in client.request("tools/list")["result"]["tools"]}
        self.assertEqual(names, {"list_devices", "info", "list_apps", "list_windows",
                                 "screenshot", "ui_tree"})
        result = client.call("click", {"x": 1, "y": 2})
        self.assertTrue(result["isError"])
        self.assertIn("observe profile", result["content"][0]["text"])
        self.assertEqual(self.hub.requests, [])

    def test_list_devices_and_request_forwarding_resolve_single_online_device(self):
        client = self.client()
        listed = client.call("list_devices")
        self.assertFalse(listed["isError"])
        devices = json.loads(listed["content"][0]["text"])["devices"]
        self.assertEqual({row["id"] for row in devices}, {ONLINE_ID, OFFLINE_ID})
        self.hub.requests.clear()
        self.hub.state["result"] = {"platform": "macos"}
        result = client.call("info")
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["platform"], "macos")
        posts = [item for item in self.hub.requests if item[1] == protocol.HUB_REQUEST_PATH]
        self.assertEqual(len(posts), 1)
        method, path, headers, body = posts[0]
        self.assertEqual(headers.get(protocol.ADMIN_HEADER), ADMIN_TOKEN)
        self.assertEqual(body, {"device_id": ONLINE_ID, "action": "info", "arguments": {},
                                "timeout_ms": 30000})

    def test_invalid_arguments_fail_before_any_network_request(self):
        client = self.client()
        for name, arguments in (("click", {"x": -1, "y": 5}),
                                ("click", {"x": 1, "y": 2, "activate": "yes"}),
                                ("screenshot", {"window_id": 0}),
                                ("type", {"text": "x", "unknown": 1}),
                                ("info", {"device_id": "../bad"})):
            with self.subTest(name=name, arguments=arguments):
                result = client.call(name, arguments)
                self.assertTrue(result["isError"])
        self.assertEqual(self.hub.requests, [])

    def test_multiple_online_devices_require_explicit_id(self):
        self.hub.state["devices"].append({"id": "dev_aaaaaaaaaaaaaaaa", "name": "Second", "platform": "linux",
                                          "online": True})
        client = self.client()
        result = client.call("list_windows")
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn(ONLINE_ID, text)
        self.assertIn("dev_aaaaaaaaaaaaaaaa", text)
        self.assertNotIn(protocol.HUB_REQUEST_PATH, [item[1] for item in self.hub.requests])
        self.hub.requests.clear()
        explicit = client.call("list_windows", {"device_id": "dev_aaaaaaaaaaaaaaaa"})
        self.assertFalse(explicit["isError"])
        body = [item[3] for item in self.hub.requests if item[1] == protocol.HUB_REQUEST_PATH][0]
        self.assertEqual(body["device_id"], "dev_aaaaaaaaaaaaaaaa")

    def test_screenshot_splits_image_from_metadata(self):
        self.hub.state["result"] = {"__screenshot__": True}
        client = self.client()
        result = client.call("screenshot", {"window_id": 101})
        self.assertFalse(result["isError"])
        self.assertEqual([block["type"] for block in result["content"]], ["text", "image"])
        metadata = json.loads(result["content"][0]["text"])
        self.assertNotIn("png_base64", metadata)
        self.assertEqual(metadata["width"], 1)
        self.assertEqual(metadata["coordinate_space"], "window_points")
        image = result["content"][1]
        self.assertEqual(image["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(image["data"]), PNG)
        body = [item[3] for item in self.hub.requests if item[1] == protocol.HUB_REQUEST_PATH][0]
        self.assertEqual(body["timeout_ms"], 45000)

    def test_control_receipt_and_error_dispatch_state(self):
        self.hub.state["result"] = {}
        client = self.client()
        result = client.call("click", {"window_id": 101, "x": 10, "y": 20})
        self.assertFalse(result["isError"])
        self.assertEqual(len(result["content"]), 2)
        receipt = result["content"][1]["text"]
        self.assertIn("DEVICE_ACTION_RECEIPT", receipt)
        self.assertIn("do not repeat", receipt)
        self.assertIn('"dispatch_state":"dispatched"', receipt)
        # Use the hub's real timeout text: the bridge must treat it as an unknown outcome.
        self.hub.state.update({"ok": False, "result": None,
                               "error": "Device did not respond before timeout"})
        failed = client.call("click", {"window_id": 101, "x": 10, "y": 20})
        self.assertTrue(failed["isError"])
        payload = json.loads(failed["content"][0]["text"])
        self.assertEqual(payload["dispatch_state"], "unknown")
        self.assertTrue(payload["requires_fresh_observation"])
        self.assertFalse(payload["retry_safe"])
        self.hub.state["error"] = "Command timed out waiting for device"
        also_failed = client.call("click", {"window_id": 101, "x": 10, "y": 20})
        self.assertEqual(json.loads(also_failed["content"][0]["text"])["dispatch_state"],
                         "unknown")
        read_failed = client.call("ui_tree", {"window_id": 101})
        read_payload = json.loads(read_failed["content"][0]["text"])
        self.assertNotIn("dispatch_state", read_payload)

    def test_bad_screenshot_payload_is_rejected(self):
        self.hub.state["result"] = {"png_base64": "not-base64!", "width": 1, "height": 1}
        client = self.client()
        result = client.call("screenshot", {})
        self.assertTrue(result["isError"])
        self.assertIn("invalid screenshot", result["content"][0]["text"])

    def test_serve_survives_unexpected_tool_exception(self):
        from agent import mcp_server

        class BrokenBridge:
            observe = True

            def call(self, _name, _arguments):
                raise RuntimeError("unexpected bridge failure")

        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "info", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        ]) + "\n"
        output = io.StringIO()
        mcp_server.serve(BrokenBridge(), source=io.StringIO(requests), output=output)
        responses = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]["error"]["code"], -32603)
        self.assertEqual(responses[1]["result"], {})

    def test_hub_credential_rejection_is_safe(self):
        (self.state_dir / "state.json").write_text(json.dumps(
            {"schema_version": 1, "url": self.hub.url, "admin_token": "hha_wrong_token_1234567890"}))
        os.chmod(self.state_dir / "state.json", 0o600)
        client = self.client()
        result = client.call("info")
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("rejected", text)
        self.assertNotIn("hha_wrong_token", text)


if __name__ == "__main__":
    unittest.main()
