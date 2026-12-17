"""Tests for the macOS device backend, helper RPC and installer pieces."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import install, protocol
from agent.backends import macos
from agent.backends.base import BackendError, BackendUnavailable

FAKE_HELPER = r'''#!/usr/bin/env python3
import json, sys, time

def respond(value):
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    request = json.loads(line)
    request_id = request.get("id")
    action = request.get("action")
    args = request.get("arguments", {})
    app = args.get("app")
    if app == "slow":
        time.sleep(3)
        respond({"id": request_id, "ok": True, "result": {}, "error": None})
    elif app == "crash":
        sys.exit(3)
    elif app == "badjson":
        sys.stdout.write("not json\n")
        sys.stdout.flush()
    elif app == "wrongid":
        respond({"id": request_id + 100, "ok": True, "result": {}, "error": None})
    elif app == "truncated":
        sys.stdout.write('{"id": 1')
        sys.stdout.flush()
        sys.exit(4)
    elif app == "error":
        respond({"id": request_id, "ok": False, "result": None,
                 "error": "Target window was not found"})
    elif action == "info":
        respond({"id": request_id, "ok": True, "result": {"platform": "fake-mac"}, "error": None})
    elif action == "list_windows":
        respond({"id": request_id, "ok": True,
                 "result": {"windows": [{"window_id": 1, "app": app or "Demo"}]},
                 "error": None})
    elif action == "cursor":
        respond({"id": request_id, "ok": True,
                 "result": {"cursor": {"visible": args.get("visible")}}, "error": None})
    elif action == "move":
        respond({"id": request_id, "ok": True,
                 "result": {"cursor": {"visible": True}}, "error": None})
    else:
        respond({"id": request_id, "ok": True, "result": {"echo": action}, "error": None})
'''


class FakeHelperTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.helper = self.root / "fake-helper"
        self.helper.write_text(FAKE_HELPER, encoding="utf-8")
        self.helper.chmod(0o755)
        self.backends = []

    def make_backend(self):
        backend = macos.MacBackend(helper_path=str(self.helper))
        self.backends.append(backend)
        self.addCleanup(backend.close)
        return backend

    def test_info_list_windows_and_receipts(self):
        backend = self.make_backend()
        self.assertEqual(backend.info(), {"platform": "fake-mac"})
        self.assertEqual(backend.list_windows(), {"windows": [{"window_id": 1, "app": "Demo"}]})
        result = backend.execute("click", {"x": 10, "y": 20, "window_id": 5})
        self.assertEqual(result["dispatch_state"], "dispatched")
        self.assertTrue(result["requires_fresh_observation"])
        self.assertEqual(result["echo"], "click")
        move = backend.execute("move", {"x": 1, "y": 2})
        self.assertEqual(move["cursor"], {"visible": True})

    def test_validation_fails_before_helper_call(self):
        backend = self.make_backend()
        with self.assertRaises(protocol.ProtocolError):
            backend.execute("click", {"x": 1})

    def test_helper_error_is_reported_safely(self):
        backend = self.make_backend()
        with self.assertRaisesRegex(BackendError, "not found"):
            backend.list_windows(app="error")

    def test_helper_crash_and_reuse(self):
        backend = self.make_backend()
        with self.assertRaisesRegex(BackendError, "exited unexpectedly"):
            backend.list_windows(app="crash")
        with self.assertRaisesRegex(BackendUnavailable, "exited unexpectedly"):
            backend.list_windows()

    def test_helper_bad_json_wrong_id_and_truncated(self):
        for app, message in (("badjson", "invalid JSON"), ("wrongid", "unexpected response"),
                             ("truncated", "oversized or truncated")):
            with self.subTest(app=app):
                backend = self.make_backend()
                with self.assertRaisesRegex(BackendError, message):
                    backend.list_windows(app=app)

    def test_timeout_kills_helper(self):
        backend = self.make_backend()
        with mock.patch.object(macos, "CONTROL_TIMEOUT", 0.3):
            with self.assertRaisesRegex(BackendError, "timed out"):
                backend.list_windows(app="slow")
        process = backend._process
        self.assertIsNone(process)

    def test_close_is_idempotent(self):
        backend = self.make_backend()
        backend.info()
        backend.close()
        backend.close()
        with self.assertRaises(BackendUnavailable):
            backend.info()

    def test_helper_path_resolution(self):
        with mock.patch.dict(os.environ, {"HARNESS_AGENT_MACOS_HELPER": str(self.helper)}):
            self.assertEqual(macos.resolve_helper_path(), self.helper)
        missing = self.root / "missing-helper"
        with self.assertRaises(BackendUnavailable):
            macos.resolve_helper_path(override=str(missing))
        with mock.patch.dict(os.environ, {"HARNESS_AGENT_MACOS_HELPER": ""}):
            paths = macos.default_helper_paths(home=self.root)
            self.assertTrue(paths)
            self.assertEqual(paths[0], self.root / "Library" / "Application Support"
                             / "HarnessAgent" / "bin" / "HarnessAgentHelper")
            self.assertIn(macos.ROOT / ".vendor" / "harness-device-agent" / "macos"
                          / "HarnessAgentHelper", paths)

    def test_installed_helper_wins_over_vendor_copy(self):
        home = self.root / "home"
        repo = self.root / "repo"
        installed = home / "Library" / "Application Support" / "HarnessAgent" / "bin" / "HarnessAgentHelper"
        vendor = repo / ".vendor" / "harness-device-agent" / "macos" / "HarnessAgentHelper"
        for path in (installed, vendor):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(FAKE_HELPER, encoding="utf-8")
            path.chmod(0o755)
        with mock.patch.dict(os.environ, {"HARNESS_AGENT_MACOS_HELPER": ""}), \
             mock.patch.object(macos, "ROOT", repo):
            self.assertEqual(macos.resolve_helper_path(home=home), installed)
            installed.unlink()
            self.assertEqual(macos.resolve_helper_path(home=home), vendor)


class SwiftHelperRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "agent/macos/HarnessAgentHelper.swift").read_text(encoding="utf-8")

    @staticmethod
    def function_body(source, signature, next_marker):
        start = source.index(signature)
        end = source.index(next_marker, start)
        return source[start:end]

    def test_fullscreen_screenshot_reports_screen_points(self):
        body = self.function_body(self.source, "func actionScreenshot", "// MARK: - Input")
        self.assertIn(
            '\"coordinate_space\": target == nil ? \"screen_points\" : \"window_points\"',
            body,
        )
        self.assertNotIn('\"coordinate_space\": \"window_points\"', body)

    def test_background_mouse_events_stamp_window_routing_fields(self):
        self.assertIn("import Darwin", self.source)
        body = self.function_body(
            self.source, "func stampBackgroundMouseEvent", "func postMouse"
        )
        self.assertIn(".eventTargetUnixProcessID", body)
        self.assertIn("CGEventField(rawValue: 51)!", body)
        self.assertIn("CGEventField(rawValue: 58)!", body)
        self.assertIn(".mouseEventWindowUnderMousePointer", body)
        self.assertIn(".mouseEventWindowUnderMousePointerThatCanHandleThisEvent", body)
        # SkyLight's private setter is optional so a missing symbol cannot crash clicks.
        self.assertIn("if let windowOrigin = windowOrigin, let setter = privateWindowLocationSetter", body)

    def test_background_click_primes_with_moved_event_and_posts_to_pid(self):
        post_mouse = self.function_body(self.source, "func postMouse", "func activateApplication")
        stamp_at = post_mouse.index("stampBackgroundMouseEvent(event")
        post_at = post_mouse.index("event.postToPid(pid)")
        self.assertLess(stamp_at, post_at)
        click = self.function_body(self.source, "func postCoordinateClick", "func actionMove")
        move_at = click.index("postMouse(.mouseMoved")
        loop_at = click.index("for index in 1...count")
        self.assertLess(move_at, loop_at)
        self.assertIn("phase: 2, subtype: 0, group: group, activate: false", click)
        self.assertNotIn("group: Int64 =", self.source)

    def test_drag_and_scroll_use_background_mouse_routing(self):
        drag = self.function_body(self.source, "func actionDrag", "func actionSetValue")
        self.assertIn("stampBackgroundMouseEvent(event", drag)
        self.assertIn("CGEvent(mouseEventSource: source, mouseType: .mouseMoved", drag)
        scroll = self.function_body(self.source, "func actionScroll", "func actionDrag")
        self.assertIn("stampBackgroundMouseEvent(event", scroll)
        self.assertIn("stampBackgroundMouseEvent(prime", scroll)

    def test_key_uppercase_keeps_shift_before_lowercasing(self):
        key = self.function_body(self.source, "func actionKey", "func actionScroll")
        self.assertIn("guard let rawKey = keyToken", key)
        self.assertIn("CharacterSet.uppercaseLetters.contains(scalar)", key)
        self.assertIn("let token = rawKey.lowercased()", key)
        self.assertIn("flags.insert(.maskShift)", key)

    def test_text_and_click_guards(self):
        unicode_text = self.function_body(self.source, "func postUnicodeText", "func actionType")
        self.assertIn("0xD800", unicode_text)
        typing = self.function_body(self.source, "func actionType", "let keyCodes")
        self.assertIn("replace requires an element ref", typing)
        click = self.function_body(self.source, "func actionClick", "func postCoordinateClick")
        self.assertIn('["left", "right", "middle"].contains(buttonName)', click)
        shot = self.function_body(self.source, "func actionScreenshot", "// MARK: - Input")
        self.assertNotIn("image_width", shot)


class InstallPiecesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)

    def test_app_bundle_and_service_plist_in_temp_home(self):
        bundle = install.create_app_bundle(home=self.home)
        app = Path(bundle["app"])
        self.assertTrue((app / "Contents" / "Info.plist").is_file())
        launcher = app / "Contents" / "MacOS" / "HarnessDeviceAgent"
        self.assertTrue(launcher.is_file())
        self.assertTrue(os.access(launcher, os.X_OK))
        import plistlib
        with (app / "Contents" / "Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        self.assertEqual(info["CFBundleIdentifier"], "xyz.harness.device-agent")
        with mock.patch.object(install.sys, "platform", "darwin"):
            service = install.install_service(home=self.home, load=False)
        plist_path = Path(service["plist"])
        self.assertTrue(plist_path.is_file())
        self.assertFalse(service["loaded"])
        with plist_path.open("rb") as stream:
            document = plistlib.load(stream)
        self.assertEqual(document["Label"], "xyz.harness.device-agent")
        self.assertEqual(Path(document["ProgramArguments"][0]).name, "harness-agent")
        self.assertEqual(document["ProgramArguments"][1], "run")

    def test_build_helper_requires_darwin_and_swiftc(self):
        if sys.platform != "darwin":
            self.skipTest("macOS only")
        with mock.patch.object(install.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "swiftc"):
                install.build_helper(destination=self.home / "helper", force=True)

    def test_build_helper_compiles_swift_source(self):
        if sys.platform != "darwin" or not shutil.which("swiftc"):
            self.skipTest("swiftc is unavailable")
        destination = self.home / "bin" / "HarnessAgentHelper"
        result = install.build_helper(destination=destination, force=True)
        self.assertTrue(result["built"])
        self.assertTrue(destination.is_file())
        self.assertTrue(os.access(destination, os.X_OK))
        again = install.build_helper(destination=destination)
        self.assertFalse(again["built"])
        self.assertEqual(again["reason"], "already up to date")


class RealHelperSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != "darwin" or not shutil.which("swiftc"):
            raise unittest.SkipTest("swiftc is unavailable")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.helper = cls.root / "HarnessAgentHelper"
        result = install.build_helper(destination=cls.helper, force=True)
        if not result.get("helper"):
            raise unittest.SkipTest("helper did not build")

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_helper_info_and_clean_exit(self):
        try:
            completed = subprocess.run(
                [str(self.helper)],
                input=json.dumps({"id": 1, "action": "info", "arguments": {}}) + "\n",
                capture_output=True, text=True, timeout=15,
            )
        except subprocess.TimeoutExpired:
            self.skipTest("no GUI session for the AppKit helper in this environment")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, completed.stdout)
        response = json.loads(lines[0])
        self.assertEqual(response["id"], 1)
        self.assertTrue(response["ok"], response.get("error"))
        info = response["result"]
        self.assertEqual(info["platform"], "macos")
        self.assertEqual(info["backend"], "macos-helper")
        self.assertIn("accessibility", info["permissions"])
        self.assertIn("screen_recording", info["permissions"])
        self.assertIn("display", info)
        self.assertTrue(info["capabilities"]["virtual_cursor"])

    def test_helper_rejects_invalid_request_without_crashing(self):
        requests = "\n".join([
            "not json",
            json.dumps({"id": 2, "action": "does_not_exist", "arguments": {}}),
            json.dumps({"id": 3, "action": "info", "arguments": {}}),
        ]) + "\n"
        try:
            completed = subprocess.run(
                [str(self.helper)], input=requests, capture_output=True, text=True, timeout=15
            )
        except subprocess.TimeoutExpired:
            self.skipTest("no GUI session for the AppKit helper in this environment")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        responses = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(responses), 3)
        self.assertFalse(responses[0]["ok"])
        self.assertFalse(responses[1]["ok"])
        self.assertIn("Unknown action", responses[1]["error"])
        self.assertTrue(responses[2]["ok"])

    def test_real_backend_info(self):
        backend = macos.MacBackend(helper_path=str(self.helper))
        try:
            try:
                info = backend.info()
            except BackendError as exc:
                if "timed out" in str(exc):
                    self.skipTest("no GUI session for the AppKit helper in this environment")
                raise
        finally:
            backend.close()
        self.assertEqual(info["platform"], "macos")
        self.assertTrue(info["permissions"]["accessibility"] in (True, False))


if __name__ == "__main__":
    unittest.main()
