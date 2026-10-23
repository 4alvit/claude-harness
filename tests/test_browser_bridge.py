"""Local transport integration; never opens Chrome or touches live user tabs."""
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("browser_bridge", ROOT / "browser/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class BrowserPolicyTests(unittest.TestCase):
    def test_manifest_has_no_granted_hosts_or_debugger(self):
        manifest = json.loads((ROOT / "browser/extension/manifest.json").read_text())
        self.assertNotIn("host_permissions", manifest)
        self.assertNotIn("debugger", manifest["permissions"])
        self.assertNotIn("cookies", manifest["permissions"])
        self.assertEqual(bridge.extension_id(), "opnbpgebbeleegjdoocpgefbiimmkago")

    def test_observe_rejects_mutation(self):
        with self.assertRaises(ValueError):
            bridge.validate("browser_open", {"url": "https://example.com"}, "run-1", "observe")
        bridge.validate("browser_tabs", {}, "run-1", "observe")
        with self.assertRaises(ValueError):
            bridge.validate("browser_status", {}, "__proto__", "observe")

    def test_arguments_reject_extra_and_wrong_types(self):
        for method, args in [("browser_status", {"eval": "document.cookie"}), ("browser_close", {"tabId": True}), ("browser_group", {"tabIds": ["1"]}), ("browser_group_update", {"groupId": 1, "color": "black"})]:
            with self.subTest(method=method), self.assertRaises(ValueError):
                bridge.validate(method, args, "run-1", "control")

    def test_snapshot_modes_remain_read_only_and_reject_internal_arguments(self):
        for profile in ("observe", "control"):
            for mode in (None, "full", "interactive"):
                arguments = {"tabId": 4}
                if mode is not None:
                    arguments["mode"] = mode
                bridge.validate("browser_snapshot", arguments, "run-1", profile)
        for extra in ({"mode": "all"}, {"mode": False}, {"mode": []},
                      {"_readinessToken": "forged"}, {"_readinessTimeout": True}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                bridge.validate("browser_snapshot", {"tabId": 4, **extra}, "run-1", "observe")

    def test_new_browser_tools_are_bounded_and_control_only(self):
        common = {"tabId": 4, "snapshotId": "observed", "elementId": "e1"}
        cases = {
            "browser_history": {"tabId": 4, "direction": "back"},
            "browser_scroll": {"tabId": 4, "snapshotId": "observed", "direction": "down", "amount": 2000},
            "browser_select": {**common, "value": "direct"},
            "browser_check": {**common, "checked": True},
            "browser_submit": common,
        }
        for method, args in cases.items():
            with self.subTest(method=method):
                bridge.validate(method, args, "run", "control")
                with self.assertRaises(ValueError):
                    bridge.validate(method, args, "run", "observe")
        for amount in [0, -1, 2001, 1.5, True]:
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                bridge.validate("browser_scroll", {**cases["browser_scroll"], "amount": amount}, "run", "control")
        with self.assertRaises(ValueError):
            bridge.validate("browser_check", {**common, "checked": "true"}, "run", "control")
        with self.assertRaises(ValueError):
            bridge.validate("browser_history", {"tabId": 4, "direction": "https://example.com"}, "run", "control")

    def test_native_round_trip_utf8_and_partial_reads(self):
        value = {"title": "Русская вкладка 🐙"}
        buffer = io.BytesIO()
        bridge.write_native(buffer, value)
        raw = buffer.getvalue()
        self.assertEqual(struct.unpack("=I", raw[:4])[0], len(raw[4:]))
        class Chunks(io.BytesIO):
            def read(self, size=-1):
                return super().read(min(size, 2))
        self.assertEqual(bridge.read_native(Chunks(raw)), value)

    def test_native_oversize_rejected_before_payload(self):
        with self.assertRaises(ValueError):
            bridge.read_native(io.BytesIO(struct.pack("=I", bridge.LIMIT + 1)))

    def test_private_token_and_manifest_install(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "state"
            manifests = Path(folder) / "manifests"
            result = bridge.install_host(state, manifests)
            self.assertTrue(result["installed"])
            self.assertEqual((state / "token").stat().st_mode & 0o777, 0o600)
            manifest = json.loads((manifests / (bridge.HOST + ".json")).read_text())
            self.assertEqual(manifest["allowed_origins"], ["chrome-extension://opnbpgebbeleegjdoocpgefbiimmkago/"])
            original = bridge.read_token(state / "token")
            bridge.install_host(state, manifests)
            self.assertEqual(bridge.read_token(state / "token"), original)
            (state / "token").chmod(0o644)
            with self.assertRaises(ValueError):
                bridge.read_token(state / "token")

    def test_mcp_catalog_works_without_connected_browser(self):
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "browser_open", "arguments": {"url": "https://example.com"}}},
        ]
        result = subprocess.run([sys.executable, str(ROOT / "browser/browser-mcp"), "--profile", "observe", "--session", "test"], input="\n".join(map(json.dumps, lines)) + "\n", text=True, capture_output=True, check=True)
        output = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(output[0]["result"]["serverInfo"]["name"], "claude-harness-chrome")
        self.assertEqual({tool["name"] for tool in output[1]["result"]["tools"]}, bridge.READONLY)
        self.assertTrue(output[2]["result"]["isError"])

    def test_installer_refuses_foreign_manifest_and_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "state"
            manifests = Path(folder) / "manifests"
            manifests.mkdir()
            path = manifests / (bridge.HOST + ".json")
            path.write_text('{"name":"other"}')
            with self.assertRaisesRegex(ValueError, "not this installation"):
                bridge.install_host(state, manifests)
            self.assertEqual(json.loads(path.read_text()), {"name": "other"})
            path.unlink()
            target = Path(folder) / "untouched"
            target.write_text("untouched")
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "symlinked"):
                bridge.install_host(state, manifests)
            self.assertEqual(target.read_text(), "untouched")


class NativeHostIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cb-")
        self.state = Path(self.tmp.name)
        bridge.prepare_state(self.state)
        self.process = subprocess.Popen([sys.executable, str(ROOT / "browser/bridge.py"), "--state", str(self.state), "native", f"chrome-extension://{bridge.extension_id()}/"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(bridge.read_native(self.process.stdout)["kind"], "hello")

    def tearDown(self):
        self.process.stdin.close()
        self.process.wait(timeout=3)
        self.process.stdout.close()
        self.process.stderr.close()
        self.tmp.cleanup()

    def connect(self, payload):
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.settimeout(3)
        conn.connect(str(self.state / "bridge.sock"))
        conn.sendall(json.dumps(payload).encode() + b"\n")
        return conn

    def receive(self, conn):
        with conn, conn.makefile("rb") as stream:
            return json.loads(stream.readline())

    def test_unauthenticated_call_never_reaches_extension(self):
        conn = self.connect({"token": "wrong", "method": "browser_close", "arguments": {"tabId": 1}, "session": "test", "profile": "control"})
        result = self.receive(conn)
        self.assertIn("authentication", result["error"])
        self.assertFalse(result["dispatched"])

    def test_round_trip_through_real_socket_and_native_framing(self):
        conn = self.connect({"token": bridge.read_token(self.state / "token"), "method": "browser_status", "arguments": {}, "session": "test-session", "profile": "observe"})
        message = bridge.read_native(self.process.stdout)
        self.assertEqual(message["session"], "test-session")
        self.assertNotIn("token", message)
        self.assertGreater(message["expiresAt"], int(time.time() * 1000))
        bridge.write_native(self.process.stdin, {"id": message["id"], "result": {"connected": True, "session": "test-session"}})
        self.assertEqual(self.receive(conn), {"result": {"connected": True, "session": "test-session"}})

    def call_with_extension_response(self, method, arguments, response):
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(bridge.call, method, arguments, "test-session", "control", self.state)
            message = bridge.read_native(self.process.stdout)
            self.assertEqual(message["method"], method)
            self.assertEqual(message["arguments"], arguments)
            bridge.write_native(self.process.stdin, {"id": message["id"], **response})
            return result.result(timeout=3)

    def test_history_missing_entry_normalized_for_both_directions(self):
        for direction in ("back", "forward"):
            with self.subTest(direction=direction):
                result = self.call_with_extension_response(
                    "browser_history", {"tabId": 11, "direction": direction},
                    {"error": "Cannot find a next page in history.", "retrySafe": False})
                self.assertEqual(result["code"], "NO_NAVIGABLE_HISTORY")
                self.assertEqual(result["direction"], direction)
                self.assertIn(direction, result["error"])
                self.assertIn("empty", result["error"])
                self.assertIn("skipping", result["error"])
                self.assertFalse(result["retrySafe"])
                self.assertEqual(result["chromeError"], "Cannot find a next page in history.")
                self.assertIn("Do not repeat", result["hint"])
                self.assertIn("browser_tabs", result["hint"])
                # One request only: normalization must not attempt another API.
                import select
                self.assertFalse(select.select([self.process.stdout], [], [], 0)[0])

    def test_history_normalization_preserves_other_errors_operations_and_success(self):
        cases = [
            ("browser_history", {"tabId": 11, "direction": "back"}, {"error": "Browser response timed out; observe before retry", "retrySafe": False}),
            ("browser_history", {"tabId": 11, "direction": "back"}, {"error": "Cannot find a next page in history. Additional context", "retrySafe": False}),
            ("browser_navigate", {"tabId": 11, "url": "https://example.com"}, {"error": "Cannot find a next page in history.", "retrySafe": False}),
            ("browser_history", {"tabId": 11, "direction": "forward"}, {"result": {"tabId": 11, "direction": "forward", "dispatched": True, "retrySafe": False}}),
        ]
        for method, arguments, response in cases:
            with self.subTest(method=method, response=response):
                self.assertEqual(self.call_with_extension_response(method, arguments, response), response)

    def test_client_disconnect_cancels_pending_browser_work(self):
        conn = self.connect({"token": bridge.read_token(self.state / "token"), "method": "browser_close", "arguments": {"tabId": 11}, "session": "test", "profile": "control"})
        message = bridge.read_native(self.process.stdout)
        conn.close()
        self.assertEqual(bridge.read_native(self.process.stdout), {"kind": "cancel", "id": message["id"]})

    def test_observe_mutation_blocked_before_native_dispatch(self):
        conn = self.connect({"token": bridge.read_token(self.state / "token"), "method": "browser_close", "arguments": {"tabId": 1}, "session": "test", "profile": "observe"})
        result = self.receive(conn)
        self.assertIn("not allowed", result["error"])
        self.assertFalse(result["dispatched"])

    def test_second_host_cannot_replace_live_socket(self):
        before = (self.state / "bridge.sock").stat().st_ino
        second = subprocess.run([sys.executable, str(ROOT / "browser/bridge.py"), "--state", str(self.state), "native", f"chrome-extension://{bridge.extension_id()}/"], input=b"", capture_output=True, timeout=3)
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual((self.state / "bridge.sock").stat().st_ino, before)


if __name__ == "__main__":
    unittest.main()
