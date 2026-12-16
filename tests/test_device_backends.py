"""Offline checks for the Windows PowerShell bridge and Linux X11 backend."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import protocol
from agent.backends import linux as linux_backend
from agent.backends.base import BackendError, BackendUnavailable
from agent.backends.windows import HelperProcess, WindowsBackend


FAKE_HELPER = r'''
import json, os, sys, time

log_path = os.environ.get("FAKE_HELPER_LOG")
def record(message):
    if log_path:
        with open(log_path, "a", encoding="utf-8") as stream:
            stream.write(message + "\n")

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    request = json.loads(raw)
    identifier = request.get("id")
    action = request.get("action")
    arguments = request.get("arguments") or {}
    record(action)
    if action == "info":
        reply = {"id": identifier, "ok": True,
                 "result": {"platform": "windows", "backend": "windows",
                            "echo": arguments.get("value")}, "error": None}
    elif action == "list_windows":
        # Noise on stdout before a valid reply must be tolerated.
        sys.stdout.write("helper diagnostic line\n")
        reply = {"id": identifier, "ok": True, "result": {"windows": []}, "error": None}
    elif action == "click":
        if arguments.get("x") == 99:
            time.sleep(1.0)
        reply = {"id": identifier, "ok": True,
                 "result": {"method": "postmessage", "window_id": arguments.get("window_id"),
                            "dispatch_state": "dispatched"}, "error": None}
    elif action == "key":
        reply = {"id": identifier, "ok": False, "result": None,
                 "error": "Simulated helper failure"}
    elif action == "move":
        record("exit")
        sys.stdout.flush()
        os._exit(3)
    else:
        reply = {"id": identifier, "ok": True, "result": {}, "error": None}
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
'''


class WindowsBackendTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.script = Path(self.temporary.name) / "fake_helper.py"
        self.script.write_text(FAKE_HELPER, encoding="utf-8")
        self.log = Path(self.temporary.name) / "helper.log"
        os.environ["FAKE_HELPER_LOG"] = str(self.log)
        self.addCleanup(os.environ.pop, "FAKE_HELPER_LOG", None)
        self.command = [sys.executable, "-u", str(self.script)]

    def test_request_response_and_dispatch_receipt(self):
        backend = WindowsBackend(helper_command=self.command)
        self.addCleanup(backend.close)
        info = backend.execute("info", {})
        self.assertEqual(info["platform"], "windows")
        self.assertEqual(info["backend"], "windows")
        # Noise line on stdout is skipped before the matching response.
        windows = backend.execute("list_windows", {})
        self.assertEqual(windows, {"windows": []})
        clicked = backend.execute("click", {"x": 10, "y": 20, "window_id": 101})
        self.assertEqual(clicked["method"], "postmessage")
        self.assertEqual(clicked["window_id"], 101)
        self.assertEqual(clicked["dispatch_state"], "dispatched")
        self.assertFalse(clicked["outcome_verified"])
        self.assertTrue(clicked["requires_fresh_observation"])
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(),
                         ["info", "list_windows", "click"])

    def test_protocol_validation_happens_before_helper_dispatch(self):
        backend = WindowsBackend(helper_command=self.command)
        self.addCleanup(backend.close)
        with self.assertRaises(protocol.ProtocolError):
            backend.execute("click", {"window_id": 101})
        self.assertFalse(self.log.exists())

    def test_helper_error_is_bounded_backend_error(self):
        backend = WindowsBackend(helper_command=self.command)
        self.addCleanup(backend.close)
        with self.assertRaisesRegex(BackendError, "Simulated helper failure"):
            backend.execute("key", {"keys": "ctrl+t", "window_id": 101})

    def test_timeout_does_not_reuse_late_reply_for_next_request(self):
        backend = WindowsBackend(helper_command=self.command, control_timeout=0.15,
                                 observe_timeout=5.0)
        self.addCleanup(backend.close)
        with self.assertRaisesRegex(BackendError, "deadline"):
            backend.execute("click", {"x": 99, "y": 1, "window_id": 101})
        # The fake helper sleeps for one second, then emits the late reply and handles info.
        result = backend.execute("info", {})
        self.assertEqual(result["platform"], "windows")

    def test_crashed_helper_reports_unavailable(self):
        backend = WindowsBackend(helper_command=self.command)
        self.addCleanup(backend.close)
        with self.assertRaises(BackendUnavailable):
            backend.execute("move", {"x": 1, "y": 2})
        with self.assertRaisesRegex(BackendUnavailable, "not running"):
            backend.info()

    def test_close_stops_using_helper(self):
        backend = WindowsBackend(helper_command=self.command)
        self.assertEqual(backend.info()["platform"], "windows")
        backend.close()
        with self.assertRaisesRegex(BackendUnavailable, "closed"):
            backend.info()
        backend.close()  # idempotent

    def test_invalid_helper_command_is_rejected(self):
        for value in ([], "", [""], ["ok", ""]):
            with self.subTest(value=value), self.assertRaises(BackendUnavailable):
                HelperProcess(value)
        backend = WindowsBackend(helper_command=["/definitely/missing/helper"])
        self.addCleanup(backend.close)
        with self.assertRaises(BackendUnavailable):
            backend.info()


class LinuxHelperTests(unittest.TestCase):
    def test_png_encoder_produces_valid_rgb_png(self):
        rows = [bytes([255, 0, 0, 0, 255, 0])]
        png = linux_backend.encode_png_rgb(2, 1, rows)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        offset = 8
        chunks = []
        while offset < len(png):
            length = struct.unpack(">I", png[offset:offset + 4])[0]
            kind = png[offset + 4:offset + 8]
            data = png[offset + 8:offset + 8 + length]
            crc = struct.unpack(">I", png[offset + 8 + length:offset + 12 + length])[0]
            self.assertEqual(crc, zlib.crc32(kind + data) & 0xFFFFFFFF)
            chunks.append((kind, data))
            offset += 12 + length
        self.assertEqual(chunks[0][0], b"IHDR")
        width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
        self.assertEqual((width, height, depth, color, compression, filtering, interlace),
                         (2, 1, 8, 2, 0, 0, 0))
        self.assertEqual(chunks[-1][0], b"IEND")
        idat = b"".join(data for kind, data in chunks if kind == b"IDAT")
        self.assertEqual(zlib.decompress(idat), b"\x00" + rows[0])

    def test_png_encoder_rejects_bad_dimensions_and_rows(self):
        with self.assertRaises(ValueError):
            linux_backend.encode_png_rgb(0, 1, [b""])
        with self.assertRaises(ValueError):
            linux_backend.encode_png_rgb(1, 2, [b"\x00\x00\x00"])
        with self.assertRaises(ValueError):
            linux_backend.encode_png_rgb(1, 1, [b"\x00"])

    def test_raw_bgrx_rows_convert_to_rgb_png(self):
        # Little-endian BGRX: red pixel then green pixel.
        row = bytes([0, 0, 255, 255, 0, 255, 0, 255])
        png = linux_backend.raw_to_png(
            2, 1, [row], bits_per_pixel=32, red_mask=0xFF0000,
            green_mask=0xFF00, blue_mask=0xFF)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        # Verify the decompressed scanline holds RGB red, green.
        offset = 8
        idat = b""
        while offset < len(png):
            length = struct.unpack(">I", png[offset:offset + 4])[0]
            kind = png[offset + 4:offset + 8]
            if kind == b"IDAT":
                idat += png[offset + 8:offset + 8 + length]
            offset += 12 + length
        self.assertEqual(zlib.decompress(idat), b"\x00\xff\x00\x00\x00\xff\x00")

    def test_masks_scale_channels(self):
        self.assertEqual(linux_backend.extract_channel(0xF800, 0xF800), 255)
        self.assertEqual(linux_backend.extract_channel(0x07E0, 0x07E0), 255)
        self.assertEqual(linux_backend.extract_channel(0x001F, 0x001F), 255)
        self.assertEqual(linux_backend.extract_channel(0, 0xF800), 0)
        self.assertEqual(linux_backend.extract_channel(5, 0), 0)

    def test_window_local_to_global(self):
        window = {"x": 100, "y": 50, "width": 800, "height": 600}
        self.assertEqual(linux_backend.window_local_to_global(window, 10, 20), (110, 70))
        with self.assertRaises(ValueError):
            linux_backend.window_local_to_global(None, 1, 2)

    def test_scroll_steps_are_bounded(self):
        self.assertEqual(linux_backend.scroll_steps(0), 0)
        self.assertEqual(linux_backend.scroll_steps(1), 1)
        self.assertEqual(linux_backend.scroll_steps(120), 1)
        self.assertEqual(linux_backend.scroll_steps(121), 2)
        self.assertEqual(linux_backend.scroll_steps(-240), 2)
        self.assertEqual(linux_backend.scroll_steps(5000), 20)

    def test_key_combo_parsing(self):
        parsed = linux_backend.parse_key_combo("ctrl+shift+t")
        self.assertEqual(parsed["symbol"], "t")
        self.assertEqual(parsed["modifiers"], ["ctrl", "shift"])
        self.assertTrue(parsed["shifted"])
        self.assertEqual(linux_backend.parse_key_combo("Return")["symbol"], "Return")
        self.assertEqual(linux_backend.parse_key_combo("cmd+alt+Left"),
                         {"modifiers": ["super", "alt"], "symbol": "Left", "shifted": False})
        self.assertEqual(linux_backend.parse_key_combo("pageup")["symbol"], "Prior")
        self.assertEqual(linux_backend.parse_key_combo("f12")["symbol"], "F12")
        upper = linux_backend.parse_key_combo("A")
        self.assertEqual(upper["symbol"], "a")
        self.assertTrue(upper["shifted"])
        self.assertIn("shift", upper["modifiers"])
        for bad in ("", "ctrl+", "ctrl+bogus", "ctrl+space+foo+bar+return+x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                linux_backend.parse_key_combo(bad)

    @unittest.skipIf(sys.platform == "linux", "Linux display may exist on Linux runners")
    def test_non_linux_platform_is_rejected_cleanly(self):
        backend = linux_backend.LinuxBackend()
        with self.assertRaisesRegex(BackendUnavailable, "only on Linux"):
            backend.info()
        with self.assertRaises(BackendUnavailable):
            backend.execute("info", {})
        backend.close()

    @unittest.skipIf(sys.platform == "linux", "Linux display may exist on Linux runners")
    def test_wayland_without_display_message_is_specific(self):
        backend = linux_backend.LinuxBackend()
        original = sys.platform
        try:
            sys.platform = "linux"
            os.environ.pop("DISPLAY", None)
            old_type = os.environ.get("XDG_SESSION_TYPE")
            os.environ["XDG_SESSION_TYPE"] = "wayland"
            try:
                with self.assertRaisesRegex(BackendUnavailable, "Wayland"):
                    backend.info()
            finally:
                if old_type is None:
                    os.environ.pop("XDG_SESSION_TYPE", None)
                else:
                    os.environ["XDG_SESSION_TYPE"] = old_type
        finally:
            sys.platform = original
            backend.close()


class StaticPackagingTests(unittest.TestCase):
    def test_platform_files_exist(self):
        for relative in ("agent/windows/HarnessAgentHelper.ps1", "agent/windows/install.ps1",
                         "agent/linux/install.sh", "agent/backends/windows.py",
                         "agent/backends/linux.py"):
            with self.subTest(relative=relative):
                self.assertTrue((ROOT / relative).is_file(), relative)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell parser is unavailable")
    def test_powershell_scripts_parse(self):
        for relative in ("agent/windows/HarnessAgentHelper.ps1", "agent/windows/install.ps1"):
            with self.subTest(relative=relative):
                path = str(ROOT / relative).replace("'", "''")
                script = (
                    "$errors = $null; $tokens = $null; "
                    "[System.Management.Automation.Language.Parser]::ParseFile("
                    "'" + path + "', [ref]$tokens, [ref]$errors) | Out-Null; "
                    "if ($errors) { $errors | ForEach-Object { $_.ToString() }; exit 1 }"
                )
                result = subprocess.run(["pwsh", "-NoProfile", "-Command", script],
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_windows_script_has_no_invoke_expression(self):
        script = (ROOT / "agent/windows/HarnessAgentHelper.ps1").read_text(encoding="utf-8")
        lowered = script.lower()
        self.assertNotIn("invoke-expression", lowered)
        self.assertNotIn("iex ", lowered)
        self.assertIn("printwindow", lowered)
        self.assertIn("postmessagew", lowered)
        self.assertIn("uiautomation", lowered)


if __name__ == "__main__":
    unittest.main()
