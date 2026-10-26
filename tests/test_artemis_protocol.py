"""A loopback-only fake ADB/helper exercises the real isolated mobile worker."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import shlex
import socketserver
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile"))
import artemis_mcp as mobile

TOKEN = "a" * 64
PACKAGE = "org.example.fixture"
ANDROID_ID = "0123456789abcdef"
HIERARCHY = ('<?xml version="1.0"?><hierarchy rotation="0"><node package="' + PACKAGE +
             '" bounds="[0,0][2,2]" window-type="application" window-active="true" '
             'window-focused="true"><node package="' + PACKAGE +
             '" class="android.widget.EditText" focused="true" focusable="true" '
             'editable="true" enabled="true" visible-to-user="true" text="fixture" '
             'bounds="[0,0][2,2]" /></node></hierarchy>')


def png():
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\0\0" * 2) * 2)) + chunk(b"IEND", b""))


class FakeAdb(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.commands = []
        self.actions = []
        self.http_requests = []
        self.errors = []
        self.android_id = ANDROID_ID
        self.authenticated = True
        self.duplicate_serial = False
        self.truncated_ping = False
        self.hierarchy = HIERARCHY
        self.blur_on_tap = False
        self.blur_after_first_dump = False
        self.dump_count = 0
        self.targeted_capability = None
        self.targeted_requests = []
        self.pending_ticket = None
        self.reject_targeted_commit = False
        self.truncated_prepare = False


class Handler(socketserver.BaseRequestHandler):
    def read(self, count):
        output = bytearray()
        while len(output) < count:
            data = self.request.recv(count - len(output))
            if not data:
                raise EOFError("test peer closed")
            output.extend(data)
        return bytes(output)

    def command(self):
        length = int(self.read(4), 16)
        value = self.read(length).decode()
        self.server.commands.append(value)
        return value

    def handle(self):
        self.request.settimeout(5)
        try:
            command = self.command()
            if command == "host:devices-l":
                body = b"fixture-device\tdevice product:fixture model:Fixture transport_id:17\n"
                if self.server.duplicate_serial:
                    body += body.replace(b"transport_id:17", b"transport_id:18")
                self.request.sendall(b"OKAY" + f"{len(body):04x}".encode() + body)
                return
            if command != "host:transport-id:17":
                raise AssertionError("worker used an unbound or unexpected transport")
            self.request.sendall(b"OKAY")
            command = self.command()
            self.request.sendall(b"OKAY")
            if command.startswith("shell,v2:"):
                self.shell(shlex.split(command.partition(":")[2]))
            elif command == "tcp:18888":
                self.helper()
            elif command == "exec:screencap -p":
                self.request.sendall(png())
            else:
                raise AssertionError("unexpected ADB service: " + command)
        except (EOFError, BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self.server.errors.append(repr(exc))

    def shell(self, args):
        if args == ["getprop", "ro.product.model"]:
            output = "Fixture\n"
        elif args == ["getprop", "ro.build.version.sdk"]:
            output = "35\n"
        elif args == ["settings", "get", "secure", "android_id"]:
            output = self.server.android_id + "\n"
        elif args == ["wm", "size"]:
            output = "Physical size: 2x2\n"
        elif args == ["dumpsys", "input"]:
            output = "mCurrentFocus=Window{123 u0 " + PACKAGE + "/.Main}\n"
        else:
            raise AssertionError("unexpected shell command: " + repr(args))
        body = output.encode()
        self.request.sendall(b"\x01" + struct.pack("<I", len(body)) + body + b"\x03\x01\0\0\0\0")

    def helper(self):
        headers = bytearray()
        while not headers.endswith(b"\r\n\r\n"):
            headers.extend(self.read(1))
            if len(headers) > 16384:
                raise AssertionError("unbounded test HTTP headers")
        lines = headers.decode("iso-8859-1").split("\r\n")
        method, path, _ = lines[0].split()
        values = dict(line.split(":", 1) for line in lines[1:] if ":" in line)
        values = {key.lower(): value.strip() for key, value in values.items()}
        if values.get("x-artemis-token") != TOKEN:
            raise AssertionError("missing exact helper token header")
        payload = self.read(int(values.get("content-length", "0")))
        self.server.http_requests.append((method, path))
        if path == "/ping":
            ping = {"success": True, "service": "ArtemisAccessibilityService",
                "protocol_version": 2, "version_code": 6, "version_name": "1.2.0",
                "authenticated": self.server.authenticated, "auth_required": True,
                "token_set": True, "package": PACKAGE, "activity": PACKAGE + ".Main"}
            if self.server.targeted_capability is not None:
                ping["targeted_input_v1"] = self.server.targeted_capability
            body = json.dumps(ping).encode()
        elif path == "/dump_xml":
            body = self.server.hierarchy.encode()
        elif path == "/dump?fields=xml":
            self.server.dump_count += 1
            if self.server.blur_after_first_dump and self.server.dump_count > 1:
                self.server.hierarchy = self.server.hierarchy.replace('focused="true" focusable', 'focused="false" focusable')
            body = json.dumps({"success": True, "truncated": False, "width": 2, "height": 2,
                               "rotation": 0, "xml": self.server.hierarchy, "package": PACKAGE,
                               "window_count": 1, "node_count": 2, "skipped_invisible": 0}).encode()
        elif path == "/action":
            if method != "POST":
                raise AssertionError("helper action must use POST")
            self.server.actions.append(json.loads(payload))
            if self.server.blur_on_tap and self.server.actions[-1]["cmd"] == "tap":
                self.server.hierarchy = self.server.hierarchy.replace('focused="true" focusable', 'focused="false" focusable')
            body = b'{"success":true}'
        elif path in ("/input/prepare", "/input/commit"):
            if method != "POST":
                raise AssertionError("targeted input must use POST")
            request = json.loads(payload)
            cap = self.server.targeted_capability
            if cap is None or any(request[key] != value for key, value in
                                  {"protocol": 1, "instance": cap["instance"], "generation": cap["generation"]}.items()):
                raise AssertionError("targeted request lost negotiated binding")
            self.server.targeted_requests.append((path, request))
            binding = {key: request[key] for key in ("protocol", "instance", "generation")}
            if path == "/input/prepare":
                if set(request) != set(binding) | {"target", "ime_packages"} or self.server.pending_ticket is not None:
                    raise AssertionError("invalid or repeated preparation")
                expected = {"package": PACKAGE, "window_id": 9, "class": "android.widget.EditText",
                            "resource_id": "", "bounds": [0, 0, 2, 2], "coordinates": [1, 1]}
                if request["target"] != expected or request["ime_packages"] != []:
                    raise AssertionError("targeted request changed intended field")
                self.server.pending_ticket = "d" * 64
                response = {**binding, "success": True, "ticket": self.server.pending_ticket, "ttl_ms": 5000,
                            "target": request["target"], "dispatch_state": "not_dispatched"}
            else:
                if set(request) != set(binding) | {"ticket", "operation", "text"} or request["ticket"] != self.server.pending_ticket:
                    raise AssertionError("invalid or replayed commit")
                self.server.pending_ticket = None
                rejected = self.server.reject_targeted_commit
                response = {**binding, "success": not rejected, "dispatch_state": "not_dispatched" if rejected else "dispatched",
                            "code": "focus_rejected" if rejected else "applied"}
            body = json.dumps(response).encode()
        else:
            raise AssertionError("unexpected helper endpoint: " + path)
        truncated = (path == "/ping" and self.server.truncated_ping) or (path == "/input/prepare" and self.server.truncated_prepare)
        declared = len(body) + (19 if truncated else 0)
        self.request.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " +
                            str(declared).encode() + b"\r\n\r\n" + body)


class ArtemisProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, HOME=str(self.root))
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.server = FakeAdb()
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        token = self.root / "token"
        token.write_text(TOKEN)
        token.chmod(0o600)
        self.config = self.root / "target.json"
        self.config.write_text(json.dumps({"schema_version": 1,
            "adb": {"host": "127.0.0.1", "port": self.server.server_address[1]},
            "target": {"serial": "fixture-device", "model": "Fixture", "android_id": ANDROID_ID, "min_api": 24},
            "packages": [PACKAGE], "origins": [], "credential_file": str(token)}))
        self.config.chmod(0o600)
        self.session = mobile.Session(self.config)
        self.addCleanup(self.session.close)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.server.errors, [])

    def test_real_child_reads_authenticated_helper_and_uses_exact_transport(self):
        result = self.session.call("get_ui_hierarchy", {})
        self.assertFalse(result["isError"], result)
        content = json.loads(result["content"][0]["text"])
        self.assertIn(PACKAGE, content["xml"])
        self.assertTrue(content["untrusted_content"])
        self.assertIn("host:transport-id:17", self.server.commands)
        self.assertEqual(self.server.actions, [])

    def test_text_protocol_real_child_needs_no_site_packages_or_decoder(self):
        popen = mobile.subprocess.Popen
        def without_site_packages(argv, **kwargs):
            self.assertEqual(argv[1], "-I")
            return popen([*argv[:2], "-S", *argv[2:]], **kwargs)
        with patch.object(mobile.subprocess, "Popen", side_effect=without_site_packages):
            result = self.session.call("get_ui_hierarchy", {})
        self.assertFalse(result["isError"], result)
        self.assertIn(PACKAGE, json.loads(result["content"][0]["text"])["xml"])
        self.assertIn("host:transport-id:17", self.server.commands)
        self.assertEqual(self.server.actions, [])

    def test_real_child_action_fields_match_pinned_helper_protocol(self):
        cases = [
            ("long_press_on", {"coordinates": [1, 1], "duration": 900},
             [{"cmd": "long_press", "x": 1, "y": 1, "duration": 900}]),
            ("swipe", {"coordinates": [0, 0, 1, 1], "duration": 350},
             [{"cmd": "swipe", "x1": 0, "y1": 0, "x2": 1, "y2": 1, "duration": 350}]),
            ("focus_and_input_text", {"coordinates": [1, 1], "text": "Привет", "clear_before_input": False},
             [{"cmd": "type", "text": "Привет", "append": True}]),
            ("focus_and_input_text", {"coordinates": [1, 1], "text": "replace", "clear_before_input": True},
             [{"cmd": "type", "text": "replace", "append": False}]),
            ("focus_and_clear_text", {"coordinates": [1, 1]},
             [{"cmd": "clear"}]),
        ]
        for name, args, expected in cases:
            with self.subTest(tool=name, args=args):
                self.server.actions.clear()
                result = self.session.call(name, args)
                self.assertFalse(result["isError"], result)
                self.assertEqual(self.server.actions, expected)

    def configure_targeted(self):
        config = json.loads(self.config.read_text())
        config["targeted_input"] = {"protocol": 1, "ime_packages": []}
        self.config.write_text(json.dumps(config))
        self.server.targeted_capability = {"version": 1, "instance": "c" * 32, "generation": 7, "ttl_ms": 5000}
        self.server.hierarchy = HIERARCHY.replace('window-type="application"', 'window-type="application" window-id="9"').replace(
            'editable="true"', 'editable="true" password="false"')

    def test_real_child_targeted_request_uses_bound_transport_and_one_commit(self):
        self.configure_targeted()
        result = self.session.call("focus_and_input_text", {"coordinates": [1, 1], "text": "🟢", "clear_before_input": True})
        self.assertFalse(result["isError"], result)
        self.assertEqual([path for path, _ in self.server.targeted_requests], ["/input/prepare", "/input/commit"])
        commit = self.server.targeted_requests[-1][1]
        self.assertEqual((commit["operation"], commit["text"]), ("replace", "🟢"))
        self.assertIsNone(self.server.pending_ticket)
        self.assertEqual(self.server.actions, [])
        self.assertNotIn("d" * 64, str(result))
        self.assertNotIn(TOKEN, str(result))
        self.assertIn("host:transport-id:17", self.server.commands)

    def test_real_child_targeted_refusal_is_not_retried_or_sent_to_legacy(self):
        self.configure_targeted()
        self.server.reject_targeted_commit = True
        result = self.session.call("focus_and_clear_text", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"], result)
        self.assertEqual(json.loads(result["content"][0]["text"])["dispatch_state"], "not_dispatched")
        self.assertEqual(len(self.server.targeted_requests), 2)
        self.assertEqual(self.server.actions, [])

    def test_real_child_incomplete_preparation_does_not_commit(self):
        self.configure_targeted()
        self.server.truncated_prepare = True
        result = self.session.call("focus_and_clear_text", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"], result)
        self.assertEqual(json.loads(result["content"][0]["text"])["dispatch_state"], "not_dispatched")
        self.assertEqual([path for path, _ in self.server.targeted_requests], ["/input/prepare"])
        self.assertEqual(self.server.actions, [])

    def test_real_child_missing_targeted_capability_stops_at_authenticated_ping(self):
        self.configure_targeted()
        self.server.targeted_capability = None
        result = self.session.call("focus_and_clear_text", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"], result)
        self.assertEqual(self.server.http_requests, [("GET", "/ping")])
        self.assertEqual(self.server.actions, [])

    def test_identity_mismatch_refuses_before_helper_action(self):
        self.server.android_id = "fedcba9876543210"
        result = self.session.call("tap", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [])
        self.assertEqual(self.server.http_requests, [])

    def test_config_replacement_after_lock_refuses_before_any_device_io(self):
        original = mobile.load_config(self.config)
        other_token = self.root / "other-token"
        other_token.write_text(TOKEN)
        other_token.chmod(0o600)
        replacements = (
            {**original, "target": {**original["target"], "android_id": "fedcba9876543210"}},
            {**original, "credential_file": str(other_token)},
            {**original, "targeted_input": {"protocol": 1, "ime_packages": ["org.example.keyboard"]}},
        )
        real_load = mobile.load_config
        for replacement in replacements:
            with self.subTest(changed_target=replacement["target"] != original["target"]):
                self.config.write_text(json.dumps(original))
                self.server.android_id = replacement["target"]["android_id"]
                session = mobile.Session(self.config)
                try:
                    def replace_after_parent_read(path):
                        snapshot = real_load(path)
                        candidate = self.root / "replacement.json"
                        candidate.write_text(json.dumps(replacement))
                        candidate.chmod(0o600)
                        candidate.replace(self.config)
                        return snapshot

                    with patch.object(mobile, "load_config", side_effect=replace_after_parent_read):
                        result = session.call("tap", {"coordinates": [1, 1]})
                    self.assertTrue(result["isError"], result)
                    self.assertTrue(session.closed)
                    self.assertEqual(session.config_digest, hashlib.sha256(
                        json.dumps(original, sort_keys=True).encode()).hexdigest())
                    self.assertEqual(self.server.commands, [])
                    self.assertEqual(self.server.actions, [])
                    self.assertNotIn(TOKEN, str(result))
                finally:
                    session.close()

    def test_ambiguous_serial_refuses_before_transport_or_action(self):
        self.server.duplicate_serial = True
        result = self.session.call("tap", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.commands, ["host:devices-l"])
        self.assertEqual(self.server.actions, [])

    def test_missing_authentication_refuses_before_action(self):
        self.server.authenticated = False
        result = self.session.call("tap", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [])
        self.assertEqual(self.server.http_requests, [("GET", "/ping")])

    def test_truncated_json_prefix_is_not_accepted_as_complete_helper_reply(self):
        self.server.truncated_ping = True
        result = self.session.call("tap", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [])

    def test_text_does_not_fall_back_to_unfocused_editable_field(self):
        self.server.hierarchy = HIERARCHY.replace('focused="true" focusable', 'focused="false" focusable')
        result = self.session.call("focus_and_input_text", {"coordinates": [1, 1], "text": "private text"})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [{"cmd": "tap", "x": 1, "y": 1}])
        receipt = json.loads(result["content"][0]["text"])
        self.assertEqual(receipt["dispatch_state"], "unknown")

    def test_focused_field_is_not_retapped_before_typing_or_clearing(self):
        self.server.blur_on_tap = True
        for tool, args, action in (
            ("focus_and_input_text", {"coordinates": [1, 1], "text": "fixture"},
             {"cmd": "type", "text": "fixture", "append": True}),
            ("focus_and_clear_text", {"coordinates": [1, 1]}, {"cmd": "clear"}),
        ):
            with self.subTest(tool=tool):
                self.server.actions.clear()
                result = self.session.call(tool, args)
                self.assertFalse(result["isError"], result)
                self.assertEqual(self.server.actions, [action])

    def test_already_focused_field_is_revalidated_immediately_before_input(self):
        self.server.blur_after_first_dump = True
        result = self.session.call("focus_and_input_text", {"coordinates": [1, 1], "text": "fixture"})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [])
        self.assertEqual(json.loads(result["content"][0]["text"])["dispatch_state"], "not_dispatched")

    def test_other_focused_field_is_retapped_but_never_used_as_fallback(self):
        self.server.hierarchy = HIERARCHY.replace('bounds="[0,0][2,2]" /></node>',
                                                  'bounds="[0,0][1,1]" /></node>')
        result = self.session.call("focus_and_input_text", {"coordinates": [1, 1], "text": "fixture"})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [{"cmd": "tap", "x": 1, "y": 1}])
        self.assertEqual(json.loads(result["content"][0]["text"])["dispatch_state"], "unknown")

    def test_other_application_window_blocks_before_action_despite_cached_ping(self):
        self.server.hierarchy = HIERARCHY.replace(PACKAGE, "org.example.other")
        result = self.session.call("tap", {"coordinates": [1, 1]})
        self.assertTrue(result["isError"])
        self.assertEqual(self.server.actions, [])

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "optional Pillow is not installed")
    def test_real_child_returns_real_png_from_bound_adb_transport(self):
        import base64
        result = self.session.call("take_screenshot", {})
        self.assertFalse(result["isError"], result)
        images = [item for item in result["content"] if item["type"] == "image"]
        self.assertEqual(len(images), 1)
        self.assertEqual(base64.b64decode(images[0]["data"]), png())
        self.assertIn("exec:screencap -p", self.server.commands)


if __name__ == "__main__":
    unittest.main()
