"""Owner lifecycle fixtures: no native service or provider is started."""
from http.client import BadStatusLine, IncompleteRead
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from workbench.access import connection_url, server_health
from workbench.config import write_private
from workbench.diagnostics import diagnose, summary
from workbench.launcher import (APP_ID, SERVICE_ID, install_application, launch,
                                service_configuration, show_launch_error)
from workbench.runtime import instance_lock, owner_info


class OwnerOperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)

    def service(self):
        path = self.root / "Library/LaunchAgents" / (SERVICE_ID + ".plist")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps({"Label": SERVICE_ID, "WorkingDirectory": str(self.root),
            "ProgramArguments": [sys.executable, "-m", "workbench.server", "serve", "--state-dir", str(self.state)]}))
        return path

    def test_owner_lock_rejects_second_process_and_ignores_stale_pid(self):
        with instance_lock(self.state):
            self.assertEqual(owner_info(self.state), {"running": True, "pid": os.getpid()})
            program = ("from pathlib import Path; from workbench.runtime import instance_lock; "
                       "import sys\nwith instance_lock(Path(sys.argv[1])): pass")
            result = subprocess.run([sys.executable, "-c", program, str(self.state)],
                                    capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already owns", result.stderr)
        self.assertEqual(owner_info(self.state), {"running": False, "pid": None})
        with instance_lock(self.state):
            self.assertTrue(owner_info(self.state)["running"])

    def test_owner_lock_rejects_fifo_symlink_and_hardlink(self):
        lock = self.state / "http-owner.lock"
        target = self.state / "target"
        target.write_text("untouched")
        for kind in ("fifo", "symlink", "hardlink"):
            with self.subTest(kind=kind):
                if kind == "fifo":
                    os.mkfifo(lock)
                elif kind == "symlink":
                    lock.symlink_to(target)
                else:
                    os.link(target, lock)
                try:
                    with self.assertRaises((OSError, ValueError)):
                        with instance_lock(self.state):
                            self.fail("invalid lock accepted")
                    with self.assertRaises((OSError, ValueError)):
                        owner_info(self.state)
                    self.assertEqual(target.read_text(), "untouched")
                finally:
                    lock.unlink()

    def test_owner_probe_does_not_create_state(self):
        missing = self.root / "missing"
        self.assertFalse(owner_info(missing)["running"])
        self.assertFalse(missing.exists())

    def test_malformed_http_is_unavailable_not_an_uncaught_error(self):
        for error in (BadStatusLine("garbage"), IncompleteRead(b"partial")):
            with self.subTest(error=type(error).__name__), patch("workbench.access.local_opener") as opener:
                opener.return_value.open.side_effect = error
                self.assertIsNone(server_health(18787))
                write_private(self.state / "login-token", "x" * 48)
                with self.assertRaisesRegex(RuntimeError, "invalid connection response"):
                    connection_url(self.state, 18787)

    def test_malformed_connection_json_is_bounded_and_not_disclosed(self):
        write_private(self.state / "login-token", "x" * 48)
        for raw in (b"[" * 1500 + b"0" + b"]" * 1500,
                    b'{"ticket":"PRIVATE_RESPONSE",', b"\xff"):
            with self.subTest(raw_bytes=len(raw)), patch("workbench.access.local_opener") as opener:
                opener.return_value.open.return_value = io.BytesIO(raw)
                self.assertIsNone(server_health(18787))
                opener.return_value.open.return_value = io.BytesIO(raw)
                with self.assertRaisesRegex((ValueError, RuntimeError), "[Ii]nvalid.*connection response") as error:
                    connection_url(self.state, 18787)
                self.assertNotIn("PRIVATE_RESPONSE", str(error.exception))

    def test_plist_must_be_mapping_and_match_owner(self):
        path = self.service()
        self.assertEqual(service_configuration(self.root, self.state, self.root), path)
        for value in ([], "text", {"Label": SERVICE_ID}):
            with self.subTest(value=value):
                path.write_bytes(plistlib.dumps(value))
                with self.assertRaises(ValueError):
                    service_configuration(self.root, self.state, self.root)
        path.write_bytes(b'<?xml version="1.0"?><plist><dict>')
        with self.assertRaises(ValueError):
            service_configuration(self.root, self.state, self.root)

    def test_app_preserves_unmanaged_bundle(self):
        self.service()
        metadata = self.root / "Applications/Harness Workbench.app/Contents/Info.plist"
        metadata.parent.mkdir(parents=True)
        for value in ([], {"CFBundleIdentifier": "unrelated"}):
            original = plistlib.dumps(value)
            metadata.write_bytes(original)
            with self.assertRaises(ValueError):
                install_application(self.root, self.state, home=self.root)
            self.assertEqual(metadata.read_bytes(), original)

    def test_app_launcher_quotes_paths_and_can_be_updated(self):
        special = self.root / "space ' $(touch injected)"
        special.mkdir()
        fake_python = special / "python"
        captured = self.root / "captured.json"
        fake_python.write_text("#!" + sys.executable + "\nimport json,os,sys\n"
                               "with open(os.environ['CAPTURE'], 'w') as output:\n"
                               "    output.write(json.dumps(sys.argv[1:]))\n")
        fake_python.chmod(0o700)
        self.service()
        with patch("workbench.launcher.service_configuration"):
            app = install_application(special, self.state, home=self.root, python=fake_python)
            self.assertEqual(install_application(special, self.state, home=self.root, python=fake_python), app)
        result = subprocess.run([str(app / "Contents/MacOS/launcher")], check=True, timeout=10,
                                capture_output=True, text=True,
                                env={**os.environ, "CAPTURE": str(captured),
                                     "PYTHONWARNINGS": "error::ResourceWarning"})
        self.assertEqual(result.stderr, "", result.stderr)
        self.assertEqual(json.loads(captured.read_text()), ["-m", "workbench.service", "launch", "--state-dir", str(self.state)])
        self.assertFalse((special / "injected").exists())
        self.assertEqual(plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleIdentifier"], APP_ID)

    def test_launch_does_not_restart_active_service(self):
        with patch("workbench.launcher.service_configuration", return_value=self.service()), \
             patch("workbench.launcher.subprocess.run", return_value=Mock(returncode=0)) as run, \
             patch("workbench.launcher.server_health", return_value={"pid": 41}), \
             patch("workbench.launcher.owner_info", return_value={"running": True, "pid": 41}), \
             patch("workbench.launcher.open_browser") as opened:
            launch(self.root, self.state)
        opened.assert_called_once_with(self.state, 18787)
        self.assertEqual([call.args[0][1] for call in run.call_args_list], ["print", "kickstart"])
        self.assertNotIn("-k", run.call_args_list[1].args[0])

    def test_launch_does_not_pair_with_wrong_state(self):
        with patch("workbench.launcher.service_configuration", return_value=self.service()), \
             patch("workbench.launcher.subprocess.run", return_value=Mock(returncode=0)), \
             patch("workbench.launcher.server_health", return_value={"pid": 41}), \
             patch("workbench.launcher.owner_info", return_value={"running": True, "pid": 42}), \
             patch("workbench.launcher.time.monotonic", side_effect=[0, 1, 20]), \
             patch("workbench.launcher.time.sleep"), patch("workbench.launcher.open_browser") as opened:
            with self.assertRaisesRegex(RuntimeError, "did not become ready"):
                launch(self.root, self.state)
        opened.assert_not_called()

    def test_launch_error_falls_back_to_private_report(self):
        fallback = self.root / "fallback"
        fallback.mkdir(mode=0o700)
        with patch("workbench.launcher.private_dir", side_effect=PermissionError), \
             patch("workbench.launcher.tempfile.mkdtemp", return_value=str(fallback)), \
             patch("workbench.launcher.webbrowser.open", return_value=True) as opened:
            show_launch_error(self.state, ValueError("<script>example</script>"))
        report = fallback / "launcher-error.html"
        self.assertIn("&lt;script&gt;", report.read_text())
        self.assertNotIn("<script>", report.read_text())
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        opened.assert_called_once_with(report.as_uri())

    def config(self):
        write_private(self.state / "config.json", json.dumps({"version": 1,
            "projects": {"demo": {"path": str(self.root)}}, "commands": {}, "providers": {}}))
        assets = self.root / "workbench/ui/dist"
        assets.mkdir(parents=True)
        names = ["app.js", "app.css", "job-detail.css", "job-detail-FIXTURE.js", "chunk-FIXTURE.js"]
        for name in ["index.html", *names]:
            (assets / name).write_text("fixture")
        (assets / "asset-manifest.json").write_text(json.dumps({"version": 1, "entry": "app.js", "assets": names}))

    def ui_report(self):
        with patch("workbench.diagnostics.server_health", return_value=None):
            return diagnose(self.state, root=self.root)

    def test_doctor_rejects_missing_deferred_and_shared_build_outputs(self):
        self.config()
        assets = self.root / "workbench/ui/dist"
        self.assertTrue(self.ui_report()["ui_built"])
        for name in ("job-detail.css", "job-detail-FIXTURE.js", "chunk-FIXTURE.js", "asset-manifest.json"):
            with self.subTest(name=name):
                path = assets / name
                original = path.read_bytes()
                path.unlink()
                report = self.ui_report()
                self.assertFalse(report["ui_built"])
                self.assertTrue(any("build manifest" in error for error in report["errors"]))
                path.write_bytes(original)
        self.assertTrue(self.ui_report()["ui_built"])

    def test_doctor_rejects_invalid_or_incomplete_build_manifest(self):
        self.config()
        path = self.root / "workbench/ui/dist/asset-manifest.json"
        manifest = json.loads(path.read_text())
        cases = [None, [], {}, {**manifest, "version": True}, {**manifest, "entry": "other.js"},
                 {**manifest, "assets": ["app.js", "app.css"]},
                 {**manifest, "assets": [*manifest["assets"], "../outside.js"]},
                 {**manifest, "assets": [*manifest["assets"], "app.js"]},
                 {**manifest, "assets": [*manifest["assets"], 7]}]
        for value in cases:
            with self.subTest(value=value):
                path.write_text(json.dumps(value))
                self.assertFalse(self.ui_report()["ui_built"])
        for raw in (b"{", b"\xff", b" " * 32768, b"[" * 2000):
            with self.subTest(length=len(raw)):
                path.write_bytes(raw)
                self.assertFalse(self.ui_report()["ui_built"])

    def test_doctor_rejects_nonregular_empty_and_linked_build_outputs(self):
        self.config()
        assets = self.root / "workbench/ui/dist"
        for name in ("job-detail-FIXTURE.js", "asset-manifest.json"):
            path = assets / name
            original = path.read_bytes()
            for kind in ("symlink", "fifo", "empty", "directory"):
                with self.subTest(name=name, kind=kind):
                    path.unlink()
                    if kind == "symlink":
                        path.symlink_to(assets / "app.js")
                    elif kind == "fifo":
                        os.mkfifo(path)
                    elif kind == "directory":
                        path.mkdir()
                    else:
                        path.touch()
                    self.assertFalse(self.ui_report()["ui_built"])
                    path.rmdir() if kind == "directory" else path.unlink()
                    path.write_bytes(original)

    def test_doctor_is_read_only_checks_pid_and_omits_secrets(self):
        self.config()
        write_private(self.state / "login-token", "PRIVATE_OWNER_TOKEN")
        with instance_lock(self.state), patch("workbench.diagnostics.server_health", return_value={"version": "0.4", "pid": os.getpid()}):
            before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.state.iterdir()}
            assets = self.root / "workbench/ui/dist"
            ui_before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in assets.iterdir()}
            report = diagnose(self.state, root=self.root)
            self.assertTrue(report["healthy"], report)
            self.assertNotIn("PRIVATE_OWNER_TOKEN", json.dumps(report) + summary(report))
            self.assertFalse(report["lan"]["enabled"])
            after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.state.iterdir()}
            self.assertEqual(before, after)
            self.assertEqual(ui_before, {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in assets.iterdir()})
        with patch("workbench.diagnostics.server_health", return_value={"version": "0.4", "pid": os.getpid()}):
            report = diagnose(self.state, root=self.root)
        self.assertFalse(report["healthy"])
        self.assertTrue(any("owner lock" in error for error in report["errors"]))

    def test_doctor_reports_bad_config_and_missing_state(self):
        os.mkfifo(self.state / "config.json")
        with patch("workbench.diagnostics.server_health", return_value=None):
            report = diagnose(self.state, root=self.root)
            self.assertFalse(report["config_valid"])
            self.assertFalse(report["healthy"])
            missing = self.root / "nonexistent"
            self.assertFalse(diagnose(missing, root=self.root)["healthy"])
            self.assertFalse(missing.exists())

    def test_doctor_reports_deep_config_without_rewriting_it(self):
        self.config()
        path = self.state / "config.json"
        raw = b"[" * 1500 + b"0" + b"]" * 1500
        path.write_bytes(raw)
        report = self.ui_report()
        self.assertFalse(report["config_valid"])
        self.assertFalse(report["healthy"])
        self.assertTrue(any("Configuration is missing, invalid" in error for error in report["errors"]))
        self.assertEqual(path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
