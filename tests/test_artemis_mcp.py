"""Offline ARTEMIS identity, bounds, scope, protocol and process-lifetime tests."""
import base64
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("tested_artemis", ROOT / "mobile/artemis_mcp.py")
mobile = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mobile)
PING = {"success": True, "service": "ArtemisAccessibilityService", "protocol_version": 2,
        "version_code": 6, "authenticated": True, "package": "com.example.app"}
XML = '<hierarchy display-width="720" display-height="1280"><node package="com.example.app" window-type="application" window-active="true" window-focused="true" bounds="[0,0][720,1280]"><node package="com.example.app" editable="true" focused="true" enabled="true" visible-to-user="true" bounds="[0,0][100,100]"/></node></hierarchy>'


class ArtemisRuntimeTests(unittest.TestCase):
    def test_old_or_mixed_decoder_is_rejected(self):
        for metadata, module in (("12.3.0", "12.3.0"), ("13.0.0", "12.3.0"), ("12.3.0", "13.0.0")):
            with self.subTest(metadata=metadata, module=module), \
                    patch.object(mobile.importlib.metadata, "version", return_value=metadata), \
                    patch.dict(sys.modules, PIL=types.SimpleNamespace(__version__=module)):
                with self.assertRaisesRegex(mobile.MobileError, "Pillow 13.0.0"):
                    mobile.require_image_runtime()

    def test_absent_decoder_metadata_is_rejected(self):
        with patch.object(mobile.importlib.metadata, "version",
                          side_effect=mobile.importlib.metadata.PackageNotFoundError):
            with self.assertRaisesRegex(mobile.MobileError, "Pillow 13.0.0"):
                mobile.require_image_runtime()

    def test_direct_screenshot_refuses_old_decoder_before_transport(self):
        target = object.__new__(mobile.Target)
        with patch.object(mobile.importlib.metadata, "version", return_value="12.3.0"), \
                patch.object(mobile.Target, "connection") as connection:
            with self.assertRaises(mobile.MobileError):
                target.screenshot()
            connection.assert_not_called()

    def test_readiness_check_refuses_old_decoder_before_configuration(self):
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["artemis_mcp.py", "--config", "/missing", "check"]), \
                patch.object(mobile.importlib.metadata, "version", return_value="12.3.0"), \
                patch.object(mobile, "load_config") as config, redirect_stdout(stdout):
            self.assertEqual(mobile.main(), 2)
            config.assert_not_called()
        self.assertFalse(json.loads(stdout.getvalue())["compatible"])

    def test_screenshot_session_execution_and_worker_refuse_before_configuration_or_target(self):
        request = {"name": "take_screenshot", "arguments": {}}
        stdout = io.StringIO()
        with patch.object(mobile.importlib.metadata, "version", return_value="12.3.0"), \
                patch.object(mobile, "load_config") as config, \
                patch.object(mobile, "Target") as target, \
                patch.object(mobile.subprocess, "Popen") as child:
            session = mobile.Session("/missing")
            self.assert_not_dispatched(session.call("take_screenshot", {}))
            reply = mobile.execute({}, "take_screenshot", {}, target_factory=target)
            self.assert_not_dispatched(reply["result"])
            with patch.object(sys, "argv", ["artemis_mcp.py", "--config", "/missing", "_call"]), \
                    patch.object(sys, "stdin", io.StringIO(json.dumps(request))), \
                    patch.object(mobile.signal, "signal"), patch.object(mobile.signal, "setitimer"), \
                    redirect_stdout(stdout):
                self.assertEqual(mobile.main(), 0)
            self.assert_not_dispatched(json.loads(stdout.getvalue())["result"])
            config.assert_not_called()
            target.assert_not_called()
            child.assert_not_called()

    def assert_not_dispatched(self, result):
        self.assertTrue(result["isError"])
        value = json.loads(result["content"][0]["text"])
        self.assertEqual(value["dispatch_state"], "not_dispatched")
        self.assertIn("Pillow 13.0.0", value["error"])

    def test_no_site_packages_allows_public_catalog_but_refuses_screenshot(self):
        requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "take_screenshot", "arguments": {}}}]
        process = subprocess.run([sys.executable, "-I", "-S", str(ROOT / "mobile/artemis_mcp.py"),
                                  "--config", "/missing", "mcp"],
                                 input="\n".join(map(json.dumps, requests)), capture_output=True, text=True, timeout=5)
        self.assertEqual(process.returncode, 0, process.stderr)
        responses = list(map(json.loads, process.stdout.splitlines()))
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "artemis")
        self.assertEqual(len(responses[1]["result"]["tools"]), 13)
        self.assert_not_dispatched(responses[2]["result"])

    def test_no_site_packages_check_and_worker_refuse_before_missing_config(self):
        command = [sys.executable, "-I", "-S", str(ROOT / "mobile/artemis_mcp.py"), "--config", "/missing"]
        check = subprocess.run([*command, "check"], capture_output=True, text=True, timeout=5)
        self.assertEqual(check.returncode, 2, check.stderr)
        self.assertIn("Pillow 13.0.0", json.loads(check.stdout)["error"])
        worker = subprocess.run([*command, "_call"], input=json.dumps({"name": "take_screenshot", "arguments": {}}),
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(worker.returncode, 0, worker.stderr)
        self.assert_not_dispatched(json.loads(worker.stdout)["result"])

    def test_reviewed_direct_runtime_check_needs_no_installation_receipt(self):
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["artemis_mcp.py", "--config", "/fixture", "check"]), \
                patch.object(mobile.importlib.metadata, "version", return_value="13.0.0"), \
                patch.dict(sys.modules, PIL=types.SimpleNamespace(__version__="13.0.0")), \
                patch.object(mobile, "load_config", return_value={}), \
                patch.object(mobile, "Session") as session, redirect_stdout(stdout):
            self.assertEqual(mobile.main(), 0)
            session.assert_not_called()
        result = json.loads(stdout.getvalue())
        self.assertTrue(result["compatible"])
        self.assertFalse(result["device_verified"])
        self.assertEqual(result["pillow_version"], "13.0.0")


def frame(kind, data):
    return bytes([kind]) + len(data).to_bytes(4, "little") + data


class FakeADB:
    """Synthetic smart-socket peer. It opens no sockets and performs no device IO."""
    def __init__(self):
        self.rows = b"fixture device model:Fixture transport_id:7\n"
        self.outputs = {"getprop ro.product.model": "Fixture", "getprop ro.build.version.sdk": "28",
                        "settings get secure android_id": "0123456789abcdef", "wm size": "Physical size: 1080x1920"}
        self.services = []
        self.http_paths = []
        self.ping = dict(PING)
        self.http_body = None
        self.http_status = 200
        self.http_headers = None
        self.screenshot = b"not a png"
        self.shell_exit = 0

    def connect(self, endpoint, timeout):
        self.endpoint = endpoint
        peer = self

        class Connection:
            def __init__(self):
                self.buffer = bytearray()

            def sendall(self, data):
                if data.startswith((b"GET ", b"POST ")):
                    path = data.split(b" ")[1].decode()
                    peer.http_paths.append(path)
                    body = peer.http_body if peer.http_body is not None else json.dumps(peer.ping).encode()
                    headers = peer.http_headers if peer.http_headers is not None else f"Content-Length: {len(body)}\r\n"
                    self.buffer.extend(f"HTTP/1.1 {peer.http_status} Test\r\n{headers}Connection: close\r\n\r\n".encode() + body)
                    return
                if data.startswith(b"{"):
                    return
                service = data[4:].decode()
                peer.services.append(service)
                self.buffer.extend(b"OKAY")
                if service == "host:devices-l":
                    self.buffer.extend(f"{len(peer.rows):04x}".encode() + peer.rows)
                elif service.startswith("shell,v2:"):
                    self.buffer.extend(frame(1, peer.outputs.get(service[9:], "").encode()) + frame(3, bytes([peer.shell_exit])))
                elif service == "exec:screencap -p":
                    self.buffer.extend(peer.screenshot)

            def recv(self, size):
                data = bytes(self.buffer[:size])
                del self.buffer[:size]
                return data

            def makefile(self, mode):
                result = io.BytesIO(self.buffer)
                self.buffer.clear()
                return result

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        return Connection()


class MockTarget:
    def __init__(self, config):
        self.config = config
        self.transport_id = "7"
        self.dispatched = False
        self.calls = []
        self.ping = dict(PING)
        self.fail_action = False

    def verify(self, expected):
        mobile.require(expected in (None, "7"), "Target reconnected.")
        return self.ping

    def shell(self, argv):
        self.calls.append(argv)
        if argv == ["wm", "size"]:
            return "Physical size: 1080x1920\nOverride size: 720x1280"
        return "com.example.app/.MainActivity"

    def action(self, payload, input_coordinates=None):
        self.dispatched = True
        self.calls.append(payload)
        if self.fail_action:
            raise socket.timeout("private untrusted error token")

    def mutate_shell(self, argv, scoped_package=False):
        self.dispatched = True
        self.calls.append(argv)

    def helper(self, path, xml=False):
        self.calls.append(path)
        return "<hierarchy/>"

    def ensure_foreground(self):
        mobile.require(self.ping["package"] in self.config["packages"], "Unapproved foreground package.")
        return ET.fromstring(XML)

    def scoped_hierarchy(self, document):
        return {"xml": ET.tostring(document, encoding="unicode"), "full_system_hierarchy": False}

    def screenshot(self):
        return {"type": "image", "mimeType": "image/png", "data": "fixture"}, 720, 1280


class ArtemisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.token = self.directory / "token"
        self.token.write_text("a" * 64)
        self.token.chmod(0o600)
        self.path = self.directory / "target.json"
        self.config = {"schema_version": 1, "adb": {"host": "127.0.0.1", "port": 5037},
                       "target": {"serial": "fixture", "model": "Fixture", "android_id": "0123456789abcdef", "min_api": 24},
                       "packages": ["com.example.app"], "origins": ["https://example.test"], "credential_file": str(self.token)}
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.config))
        self.path.chmod(0o600)

    def run_tool(self, name, args, configure=None, expected=None):
        target = MockTarget(self.config)
        if configure:
            configure(target)
        # MockTarget's image is synthetic and never invokes an image decoder.
        # Real decoder availability and old-version refusal have separate tests.
        with patch.object(mobile, "require_image_runtime", return_value="13.0.0"):
            result = mobile.execute(self.config, name, args, expected, lambda _: target)
        return result["result"], target

    def test_config_validates_offline(self):
        with patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")):
            self.assertEqual(mobile.load_config(self.path), self.config)
        self.assertNotIn("a" * 64, str(self.config))

    def test_config_rejects_unsafe_fields_and_api22(self):
        cases = [("adb", {"host": "example.test", "port": 5037}), ("adb", {"host": "127.0.0.1", "port": True}),
                 ("target", {**self.config["target"], "min_api": 22}), ("target", {**self.config["target"], "android_id": "wrong"}),
                 ("packages", []), ("packages", ["com.example.app;id"]), ("origins", ["https://example.test/path"]),
                 ("origins", ["http://example.test"]), ("allowed_keycodes", [26]), ("unknown", True)]
        original = dict(self.config)
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.config = {**original, key: value}
                self.save()
                with self.assertRaises(ValueError):
                    mobile.load_config(self.path)

    def test_private_config_token_symlinks_and_modes_rejected(self):
        for path in (self.path, self.token):
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                mobile.load_config(self.path)
            path.chmod(0o600)
        alias = self.directory / "alias"
        alias.symlink_to(self.path)
        with self.assertRaises(OSError):
            mobile.load_config(alias)
        self.token.write_text("token\nHeader: injected")
        with self.assertRaises(ValueError):
            mobile.load_config(self.path)

    def test_duplicate_nonfinite_and_oversized_json_rejected(self):
        for body in ('{"a":1,"a":2}', '{"a":NaN}'):
            with self.assertRaises(ValueError):
                mobile.strict_json(body)
        self.path.write_bytes(b" " * (mobile.REQUEST_LIMIT + 1))
        with self.assertRaises(ValueError):
            mobile.load_config(self.path)

    def test_catalog_and_discovery_never_read_config_or_open_network(self):
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        for observe, count in ((False, 13), (True, 2)):
            output = io.StringIO()
            with patch.object(mobile, "load_config", side_effect=AssertionError("config IO")), patch.object(socket, "create_connection", side_effect=AssertionError("network IO")):
                mobile.serve(mobile.Session("/missing", observe), io.StringIO("\n".join(map(json.dumps, messages))), output)
            responses = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "artemis")
            self.assertEqual(len(responses[1]["result"]["tools"]), count)

    def test_hidden_tools_and_observe_mutations_rejected_before_io(self):
        session = mobile.Session(self.path, True)
        with patch.object(mobile, "load_config", side_effect=AssertionError("config IO")):
            for name in ("_probe", "shell", "tap"):
                self.assertTrue(session.call(name, {})["isError"])
        for name, args in (("tap", {"coordinates": [True, 1]}), ("tap", {"coordinates": [0, 0], "extra": 1}),
                           ("tap", {"coordinates": [0, 0], "times": 0}), ("press_key", {"keycode": 26}),
                           ("long_press_on", {"coordinates": [0, 0], "duration": 499}),
                           ("swipe", {"coordinates": [0, 0, 1, 1], "duration": 49})):
            with self.assertRaises(ValueError):
                mobile.arguments_valid(name, args)

    def test_bound_adb_and_authenticated_helper_protocol(self):
        fake = FakeADB()
        with patch.object(socket, "create_connection", side_effect=fake.connect):
            target = mobile.Target(self.config)
            self.assertEqual(target.verify(), PING)
        self.assertEqual(target.transport_id, "7")
        self.assertEqual(fake.endpoint, ("127.0.0.1", 5037))
        self.assertEqual(fake.http_paths, ["/ping"])
        self.assertEqual(fake.services.count("host:transport-id:7"), 4)
        self.assertNotIn("host:transport:fixture", fake.services)

    def test_absent_duplicate_offline_and_reconnected_target(self):
        for rows in (b"", b"fixture unauthorized transport_id:7\n", b"fixture device transport_id:7\nfixture device transport_id:8\n"):
            fake = FakeADB()
            fake.rows = rows
            with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
                mobile.Target(self.config).verify()
            self.assertEqual(fake.http_paths, [])
        fake = FakeADB()
        with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
            mobile.Target(self.config).verify("6")
        self.assertEqual(fake.http_paths, [])

    def test_identity_version_and_auth_mismatch_fail_closed(self):
        variants = [("getprop ro.product.model", "Other"), ("getprop ro.build.version.sdk", "22"),
                    ("settings get secure android_id", "fedcba9876543210")]
        for command, value in variants:
            fake = FakeADB()
            fake.outputs[command] = value
            with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
                mobile.Target(self.config).verify()
            self.assertEqual(fake.http_paths, [])
        for field, value in (("authenticated", False), ("protocol_version", 1), ("version_code", 5)):
            fake = FakeADB()
            fake.ping[field] = value
            with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
                mobile.Target(self.config).verify()
            self.assertEqual(fake.http_paths, ["/ping"])

    def test_helper_failure_does_not_retry_or_provision(self):
        fake = FakeADB()
        fake.http_status = 401
        with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
            mobile.Target(self.config).verify()
        self.assertEqual(fake.http_paths, ["/ping"])
        self.assertFalse(any("broadcast" in service or "install" in service for service in fake.services))

    def test_truncated_and_ambiguous_http_framing_rejected(self):
        body = json.dumps(PING).encode()
        variants = [f"Content-Length: {len(body) + 1}\r\n",
                    f"Content-Length: {len(body)}\r\nContent-Length: {len(body)}\r\n",
                    f"Content-Length: {len(body)}\r\nTransfer-Encoding: chunked\r\n",
                    "Content-Length: 2000000\r\n", ""]
        for headers in variants:
            fake = FakeADB()
            fake.http_headers = headers
            with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
                mobile.Target(self.config).verify()
            self.assertEqual(fake.http_paths, ["/ping"])

    def test_shell_exit_and_truncated_protocol_rejected(self):
        fake = FakeADB()
        fake.shell_exit = 1
        with patch.object(socket, "create_connection", side_effect=fake.connect), self.assertRaises(ValueError):
            mobile.Target(self.config).verify()
        with self.assertRaises(ValueError):
            mobile.exact_read(type("Empty", (), {"recv": lambda self, count: b""})(), 4)

    def test_screenshot_is_real_bounded_and_no_placeholder(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Optional Pillow is unavailable")
        fake = FakeADB()
        target = mobile.Target(self.config)
        target.transport_id = "7"
        with patch.object(socket, "create_connection", side_effect=fake.connect):
            with self.assertRaises(Exception):
                target.screenshot()
            buffer = io.BytesIO()
            Image.new("RGB", (2, 2)).save(buffer, format="PNG")
            fake.screenshot = buffer.getvalue()
            image, width, height = target.screenshot()
            self.assertEqual(base64.b64decode(image["data"]), fake.screenshot)
            self.assertEqual((width, height), (2, 2))
            with patch.object(mobile, "PIXEL_LIMIT", 3), self.assertRaises(ValueError):
                target.screenshot()
            with patch.object(mobile, "IMAGE_LIMIT", 3), self.assertRaises(ValueError):
                target.screenshot()

    def test_package_coordinate_and_origin_scope(self):
        cases = [("tap", {"coordinates": [720, 0]}), ("stop_app", {"package_name": "com.other.app"}),
                 ("open_link", {"url": "https://other.test"}), ("open_link", {"url": "https://example.test@evil.test"}),
                 ("press_key", {"keycode": "26"}), ("press_key", {"keycode": "82"})]
        for name, args in cases:
            with self.subTest(name=name, args=args):
                result, target = self.run_tool(name, args)
                self.assertTrue(result["isError"])
                self.assertFalse(target.dispatched)
        result, target = self.run_tool("take_screenshot", {}, lambda t: t.ping.update(package="com.other.app"))
        self.assertTrue(result["isError"])
        self.assertEqual(target.calls, [])

    def test_exact_link_quoting_and_opt_in_power(self):
        url = "https://example.test/path?value=';$(id)"
        result, target = self.run_tool("open_link", {"url": url})
        self.assertFalse(result["isError"])
        self.assertEqual(target.calls[-1], ["am", "start", "-a", "android.intent.action.VIEW", "-d", url, "-p", "com.example.app"])
        self.config["allowed_keycodes"] = ["26"]
        result, target = self.run_tool("press_key", {"keycode": "26"})
        self.assertFalse(result["isError"])
        self.assertEqual(target.calls[-1], ["input", "keyevent", "26"])

    def test_atomic_dispatch_receipts_and_no_replay_after_partial_failure(self):
        result, target = self.run_tool("focus_and_input_text", {"coordinates": [10, 20], "text": "fixture"})
        self.assertFalse(result["isError"])
        self.assertEqual(target.calls[-1], {"cmd": "type", "text": "fixture", "append": True})
        receipt = json.loads(result["content"][0]["text"])
        self.assertFalse(receipt["application_outcome_verified"])
        result, target = self.run_tool("tap", {"coordinates": [1, 2], "times": 3}, lambda t: setattr(t, "fail_action", True))
        self.assertTrue(result["isError"])
        receipt = json.loads(result["content"][0]["text"])
        self.assertEqual(receipt["dispatch_state"], "unknown")
        self.assertFalse(receipt["retry_safe"])
        self.assertNotIn("private untrusted", str(result))
        self.assertEqual(sum(isinstance(c, dict) for c in target.calls), 1)

    def test_remaining_atomic_tools_and_probe(self):
        calls = [("back", {}), ("long_press_on", {"coordinates": [1, 2]}), ("swipe", {"coordinates": [1, 2, 3, 4]}),
                 ("focus_and_clear_text", {"coordinates": [1, 2]}), ("erase_one_char", {}), ("launch_app", {"package_name": "com.example.app"}),
                 ("stop_app", {"package_name": "com.example.app"}), ("get_ui_hierarchy", {}), ("take_screenshot", {}), ("_probe", {})]
        for name, args in calls:
            result, target = self.run_tool(name, args)
            self.assertFalse(result["isError"], (name, result))
            if name == "_probe":
                self.assertEqual(target.calls, [])
                self.assertFalse(target.dispatched)
            if name == "take_screenshot":
                metadata = json.loads(result["content"][0]["text"])
                self.assertEqual((metadata["width"], metadata["height"]), (720, 1280))
                self.assertEqual(result["content"][1]["type"], "image")

    def test_session_target_lock_shared_across_usb_tcp_and_config_aliases(self):
        with patch.object(Path, "home", return_value=self.directory):
            first, second = mobile.Session(self.path), mobile.Session(self.directory / "other.json")
            self.addCleanup(first.close)
            self.addCleanup(second.close)
            first.acquire(self.config)
            altered = {**self.config, "origins": [], "adb": {"host": "127.0.0.1", "port": 5038},
                       "target": {**self.config["target"], "serial": "192.0.2.10:5555"}}
            with self.assertRaisesRegex(ValueError, "Another mobile session"):
                second.acquire(altered)
            with self.assertRaisesRegex(ValueError, "configuration changed"):
                first.acquire(altered)
            first.close()
            second.acquire(altered)

    def test_fresh_hierarchy_rejects_foreign_windows_and_filters_system_bars(self):
        target = mobile.Target(self.config)
        bar = '<node package="com.android.systemui" window-type="system" bounds="[0,1280][720,1320]" text="private bar content"/>'
        document = XML.replace("</hierarchy>", bar + "</hierarchy>")
        snapshot = {"success": True, "truncated": False, "xml": document, "width": 720, "height": 1320}
        with patch.object(target, "helper", return_value=snapshot):
            tree = target.ensure_foreground()
            scoped = target.scoped_hierarchy(tree)
            self.assertEqual(scoped["filtered_nodes"], 1)
            self.assertFalse(scoped["full_system_hierarchy"])
            self.assertNotIn("private bar content", scoped["xml"])
        for extra in (bar.replace('window-type="system"', 'window-type="accessibility_overlay"'),
                      bar.replace('window-type="system"', 'window-type="system" window-focused="true"'),
                      bar.replace("com.android.systemui", "com.foreign.app")):
            snapshot["xml"] = XML.replace("</hierarchy>", extra + "</hierarchy>")
            with patch.object(target, "helper", return_value=snapshot), self.assertRaises(ValueError):
                target.ensure_foreground()
        snapshot["xml"] = XML
        snapshot["truncated"] = True
        with patch.object(target, "helper", return_value=snapshot), self.assertRaises(ValueError):
            target.ensure_foreground()

    def test_text_focus_rejects_additional_ime_focus_even_when_noneditable(self):
        target = mobile.Target({**self.config, "packages": [*self.config["packages"], "com.example.ime"]})
        ime = ('<node package="com.example.ime" window-type="input_method" bounds="[0,800][720,1280]">'
               '<node package="com.example.ime" focused="true" class="android.widget.FrameLayout"/>'
               '</node>')
        document = XML.replace("</hierarchy>", ime + "</hierarchy>")
        snapshot = {"success": True, "truncated": False, "xml": document, "width": 720, "height": 1280}
        duplicate = document.replace('focused="true" class="android.widget.FrameLayout"',
                                     'focused="true" editable="true" class="android.widget.EditText"')
        for config, xml in ((target.config, document), (target.config, duplicate), (self.config, document)):
            with self.subTest(allowed_ime="com.example.ime" in config["packages"], duplicate=xml == duplicate):
                guarded = mobile.Target(config)
                with patch.object(guarded, "helper", return_value={**snapshot, "xml": xml}) as helper:
                    with self.assertRaises(ValueError):
                        guarded.action({"cmd": "type", "text": "fixture"}, input_coordinates=[1, 2])
                    self.assertFalse(guarded.dispatched)
                    helper.assert_called_once_with("/dump?fields=xml")

    def test_text_focus_and_gesture_window_guards_before_dispatch(self):
        target = mobile.Target(self.config)
        for xml, coords in ((XML.replace('focused="true" enabled=', 'focused="false" enabled='), [1, 2]),
                            (XML, [101, 101]),
                            (XML.replace('editable="true"', 'editable="false"'), [1, 2])):
            with patch.object(target, "ensure_foreground", return_value=ET.fromstring(xml)), patch.object(target, "helper") as helper:
                with self.assertRaises(ValueError):
                    target.action({"cmd": "type", "text": "fixture"}, input_coordinates=coords)
                helper.assert_not_called()
                self.assertFalse(target.dispatched)
        with patch.object(target, "ensure_foreground", return_value=ET.fromstring(XML)), patch.object(target, "helper", return_value={"success": True}) as helper:
            target.action({"cmd": "type", "text": "fixture"}, input_coordinates=[1, 2])
            helper.assert_called_once()
        target.dispatched = False
        with patch.object(target, "ensure_foreground", return_value=ET.fromstring(XML)), patch.object(target, "helper") as helper:
            with self.assertRaises(ValueError):
                target.action({"cmd": "tap", "x": 730, "y": 0})
            helper.assert_not_called()

    def test_session_lock_symlink_rejected(self):
        private = self.directory / ".local/state/claude-harness/mobile-locks"
        private.parent.mkdir(parents=True)
        other = self.directory / "other"
        other.mkdir(mode=0o700)
        private.symlink_to(other)
        with patch.object(Path, "home", return_value=self.directory), self.assertRaises(ValueError):
            mobile.Session(self.path).acquire(self.config)

    def test_runtime_lease_descriptor_must_match_private_installation_lock(self):
        lock = self.directory / ".state/artemis/runtime.lock"
        lock.parent.mkdir(parents=True)
        fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, fd)
        with patch.object(mobile, "__file__", str(self.directory / "mobile/artemis_mcp.py")), patch.dict(os.environ, {"ARTEMIS_RUNTIME_LOCK_FD": str(fd)}):
            self.assertEqual(mobile.runtime_lease_fd(), fd)
            lock.unlink()
            lock.symlink_to(self.token)
            with self.assertRaises(ValueError):
                mobile.runtime_lease_fd()
        with patch.dict(os.environ, {"ARTEMIS_RUNTIME_LOCK_FD": "not-a-descriptor"}), self.assertRaises(ValueError):
            mobile.runtime_lease_fd()

    def test_timeout_reaps_child_closes_session_and_keeps_lock_until_close(self):
        events = []

        class Child:
            returncode = -9
            def __init__(self, *args, **kwargs):
                events.append(("start", kwargs["pass_fds"]))
            def communicate(self, *args, **kwargs):
                if kwargs.get("timeout"):
                    raise subprocess.TimeoutExpired("fixture", 30)
                events.append("reaped")
                return "", None
            def kill(self):
                events.append("killed")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                events.append("exit")

        with patch.object(Path, "home", return_value=self.directory), patch.object(subprocess, "Popen", Child), patch.object(mobile, "runtime_lease_fd", return_value=123):
            session = mobile.Session(self.path)
            self.addCleanup(session.close)
            result = session.call("back", {})
            self.assertTrue(result["isError"])
            self.assertTrue(session.closed)
            self.assertEqual(events[0][1], (session.lock_fd, 123))
            self.assertEqual(events[1:], ["killed", "reaped", "exit"])
            self.assertIsNotNone(session.lock_fd)
            session.call("back", {})
            self.assertEqual(len(events), 4)

    def test_post_start_worker_failure_is_unknown_and_session_closed(self):
        for returncode, output in ((1, ""), (0, "invalid"), (0, "{}"), (0, '{"result":{}}')):
            class Child:
                def __init__(self, *args, **kwargs):
                    self.returncode = returncode
                def communicate(self, *args, **kwargs):
                    return output, None
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
            with self.subTest(returncode=returncode, output=output), patch.object(Path, "home", return_value=self.directory), patch.object(subprocess, "Popen", Child):
                session = mobile.Session(self.path)
                try:
                    result = session.call("back", {})
                    receipt = json.loads(result["content"][0]["text"])
                    self.assertTrue(result["isError"])
                    self.assertEqual(receipt["dispatch_state"], "unknown")
                    self.assertTrue(session.closed)
                finally:
                    session.close()

    def test_real_parent_sigterm_reaps_child_before_releasing_lock(self):
        marker = self.directory / "started"
        fixture = self.directory / "child.py"
        fixture.write_text("import os,pathlib,time\npathlib.Path(" + repr(str(marker)) + ").write_text(str(os.getpid()))\ntime.sleep(20)\n")
        driver = self.directory / "driver.py"
        driver.write_text("""import importlib.util,pathlib,subprocess,sys
spec=importlib.util.spec_from_file_location('mobile',sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
real=subprocess.Popen
def child(command, **options): return real([sys.executable,sys.argv[3]], **options)
m.subprocess.Popen=child
m.Path.home=classmethod(lambda cls:pathlib.Path(sys.argv[4]))
s=m.Session(sys.argv[2])
try: s.call('back', {})
except m.Interrupted as exc: sys.exit(128+exc.signum)
finally: s.close()
""")
        process = subprocess.Popen([sys.executable, str(driver), str(ROOT / "mobile/artemis_mcp.py"), str(self.path), str(fixture), str(self.directory)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline and process.poll() is None:
            time.sleep(0.01)
        self.assertTrue(marker.exists())
        child_pid = int(marker.read_text())
        process.send_signal(signal.SIGTERM)
        output, errors = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 143, (output, errors))
        with self.assertRaises(ProcessLookupError):
            os.kill(child_pid, 0)
        with patch.object(Path, "home", return_value=self.directory):
            next_session = mobile.Session(self.path)
            try:
                next_session.acquire(self.config)
            finally:
                next_session.close()

    def test_stdio_cli_catalog_works_without_install_or_config(self):
        request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
        process = subprocess.run([sys.executable, "-I", str(ROOT / "mobile/artemis_mcp.py"), "--config", "/missing", "--observe", "mcp"],
                                 input=request, capture_output=True, text=True, timeout=5)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual({tool["name"] for tool in json.loads(process.stdout)["result"]["tools"]}, mobile.OBSERVE)


if __name__ == "__main__":
    unittest.main()
