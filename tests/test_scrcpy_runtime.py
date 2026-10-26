"""Pinned archive/target boundaries; no download or Android device access."""
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import sys
import subprocess
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile"))
import scrcpy_runtime as mirror


class ScrcpyRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.variant = "macos-aarch64"
        self.prefix = f"scrcpy-{self.variant}-v{mirror.VERSION}/"

    def archive(self, extras=()):
        target = self.root / "release.tar.gz"
        with tarfile.open(target, "w:gz") as output:
            for name in ("scrcpy", "adb", "scrcpy-server"):
                data = ("fixture-" + name).encode()
                member = tarfile.TarInfo(self.prefix + name)
                member.size = len(data)
                output.addfile(member, io.BytesIO(data))
            for name, kind in extras:
                member = tarfile.TarInfo(name)
                member.type = kind
                member.linkname = "/tmp/outside"
                output.addfile(member)
        return target

    def install(self):
        archive = self.archive()
        selected = (self.variant, hashlib.sha256(archive.read_bytes()).hexdigest(), archive.stat().st_size)
        with patch.object(mirror, "selection", return_value=selected), patch.object(mirror, "inspect_architecture"):
            result = mirror.install(self.root, archive)
        return selected, result

    def test_missing_check_is_read_only_and_has_no_device_claim(self):
        self.assertFalse(mirror.verify(self.root)["installed"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_install_pins_archive_hashes_every_file_and_reuses_verified_runtime(self):
        selected, result = self.install()
        self.assertTrue(result["installed"])
        self.assertFalse(result["device_verified"])
        with patch.object(mirror, "selection", return_value=selected):
            self.assertFalse(mirror.install(self.root)["changed"])
            (mirror.location(self.root) / "scrcpy").write_text("changed")
            with self.assertRaisesRegex(mirror.MirrorError, "changed"):
                mirror.verify(self.root)

    def test_bad_archive_digest_never_publishes_runtime(self):
        archive = self.archive()
        with patch.object(mirror, "selection", return_value=(self.variant, "0" * 64, archive.stat().st_size)):
            with self.assertRaisesRegex(mirror.MirrorError, "SHA-256"):
                mirror.install(self.root, archive)
        self.assertFalse(mirror.location(self.root).exists())

    def test_nonobject_receipt_is_rejected_without_an_unhandled_exception(self):
        selected, _ = self.install()
        receipt = mirror.location(self.root) / "installation.json"
        with patch.object(mirror, "selection", return_value=selected):
            for value in ([], None, True, "invalid", 17):
                receipt.write_text(json.dumps(value))
                with self.subTest(value=value), self.assertRaises(mirror.MirrorError):
                    mirror.verify(self.root)

    def test_archive_traversal_links_duplicates_and_nested_paths_are_rejected(self):
        for name, kind in [(self.prefix + "../outside", tarfile.REGTYPE), (self.prefix + "link", tarfile.SYMTYPE),
                           (self.prefix + "hard", tarfile.LNKTYPE), (self.prefix + "scrcpy", tarfile.REGTYPE),
                           (self.prefix + "dir/file", tarfile.REGTYPE)]:
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=self.root) as directory:
                with self.assertRaises(mirror.MirrorError):
                    mirror.extract(self.archive([(name, kind)]), Path(directory), self.variant)

    def test_view_cannot_send_control_clipboard_audio_or_power_on(self):
        args = mirror.arguments("view", "192.0.2.1:5555", 30, 5038)
        for option in ("--no-control", "--no-audio", "--no-clipboard-autosync", "--no-power-on"):
            self.assertIn(option, args)
        self.assertIn("--serial=192.0.2.1:5555", args)
        self.assertIn("--time-limit=30", args)
        self.assertNotIn("--no-control", mirror.arguments("control", "physical-id", 30, 5037))

    def test_target_duration_and_endpoint_are_explicit_and_bounded(self):
        for serial in ("", "--select-usb", "x y", "x\n--tcpip", "$(id)"):
            with self.subTest(serial=serial), self.assertRaises(mirror.MirrorError):
                mirror.arguments("view", serial, 30, 5037)
        for seconds, port in [(0, 5037), (3601, 5037), (True, 5037), (10, 0), (10, 65536)]:
            with self.subTest(seconds=seconds, port=port), self.assertRaises(mirror.MirrorError):
                mirror.arguments("view", "serial", seconds, port)

    def test_launch_uses_bundled_tools_exact_local_endpoint_and_no_inherited_overrides(self):
        selected, _ = self.install()
        with patch.object(mirror, "selection", return_value=selected), \
                patch.dict(os.environ, {"ADB_SERVER_SOCKET": "tcp:remote:5037", "ANDROID_SERIAL": "wrong",
                                        "ANTHROPIC_API_KEY": "secret", "SCRCPY_SERVER_PATH": "/tmp/wrong"}), \
                patch.object(mirror.subprocess, "Popen") as run, \
                patch.object(mirror.os, "waitid"), patch.object(mirror, "_stop_command"):
            run.return_value.returncode = 0
            self.assertEqual(mirror.launch(self.root, "view", "exact-id", 20, 5038), 0)
            command = run.call_args.args[0]
            env = run.call_args.kwargs["env"]
            self.assertIn("--serial=exact-id", command)
            self.assertEqual(env["ADB_SERVER_SOCKET"], "tcp:127.0.0.1:5038")
            self.assertNotIn("ANDROID_SERIAL", env)
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertEqual(env["ADB"], str(mirror.location(self.root) / "adb"))

    def test_watchdog_uses_owned_mobile_cleanup_and_reports_timeout(self):
        selected, _ = self.install()
        with patch.object(mirror, "selection", return_value=selected), \
                patch.object(mirror.subprocess, "Popen") as run, patch.object(mirror, "_stop_command") as stop, \
                patch.object(mirror.os, "waitid", return_value=None), \
                patch.object(mirror.time, "monotonic", side_effect=(0, 17)):
            self.assertEqual(mirror.launch(self.root, "view", "exact-id", 1, 5037), 124)
            run.return_value.wait.assert_not_called()
            stop.assert_called_once_with(run.return_value)

    @unittest.skipUnless(hasattr(os, "fork") and hasattr(os, "WNOWAIT"), "requires POSIX process ownership")
    def test_early_leader_exit_preserves_status_and_drains_owned_descendants(self):
        target = mirror.location(self.root)
        target.mkdir(parents=True)
        child_file = self.root / "child.pid"
        script = target / "scrcpy"
        script.write_text(f"#!{sys.executable}\n"
                          "import os,pathlib,time\n"
                          f"marker=pathlib.Path({str(child_file)!r})\n"
                          "if os.fork() == 0:\n"
                          "    marker.write_text(str(os.getpid()))\n"
                          "    time.sleep(30)\n"
                          "else:\n"
                          "    deadline=time.monotonic()+5\n"
                          "    while not marker.exists() and time.monotonic()<deadline: time.sleep(.01)\n"
                          "    os._exit(7)\n")
        script.chmod(0o700)
        child = None
        try:
            with patch.object(mirror, "verify", return_value={"installed": True}):
                self.assertEqual(mirror.launch(self.root, "view", "fixture", 1, 5037), 7)
            child = int(child_file.read_text())
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                status = subprocess.run(["ps", "-o", "stat=", "-p", str(child)],
                                        capture_output=True, text=True, timeout=2).stdout.strip()
                if not status or status.startswith("Z"):
                    break
                time.sleep(0.02)
            else:
                self.fail("scrcpy leader exited but its owned descendant survived")
        finally:
            if child is None and child_file.exists():
                child = int(child_file.read_text())
            if child is not None:
                try:
                    os.kill(child, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_wrong_architecture_is_rejected_before_publication(self):
        archive = self.archive()
        selected = (self.variant, hashlib.sha256(archive.read_bytes()).hexdigest(), archive.stat().st_size)
        with patch.object(mirror, "selection", return_value=selected), \
                patch.object(mirror.subprocess, "run") as command:
            command.return_value.stdout = "Mach-O 64-bit executable x86_64"
            with self.assertRaisesRegex(mirror.MirrorError, "architecture"):
                mirror.install(self.root, archive)
        self.assertFalse(mirror.location(self.root).exists())

    def test_unrecognized_or_linked_files_fail_before_execution(self):
        selected, _ = self.install()
        with patch.object(mirror, "selection", return_value=selected):
            extra = mirror.location(self.root) / "extra"
            extra.touch()
            with self.assertRaisesRegex(mirror.MirrorError, "Unrecognized"):
                mirror.verify(self.root)
            extra.unlink()
            binary = mirror.location(self.root) / "scrcpy"
            binary.unlink()
            binary.symlink_to(self.root / "release.tar.gz")
            with self.assertRaises(mirror.MirrorError):
                mirror.verify(self.root)


if __name__ == "__main__":
    unittest.main()
