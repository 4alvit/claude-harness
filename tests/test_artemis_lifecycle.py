"""Offline lifecycle tests: no package download, Android action or user config."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile"))
import lifecycle as life


class ArtemisLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.wheels = tempfile.TemporaryDirectory()
        self.addCleanup(self.wheels.cleanup)
        self.wheel = Path(self.wheels.name) / "pillow-13.0.0-cp312-cp312-macosx_11_0_arm64.whl"
        self.wheel.write_bytes(b"offline wheel fixture")
        manifest = dict(life.PILLOW_OVERLAY)
        self.lock = b"unchanged upstream lock fixture"
        manifest["upstream_lock_sha256"] = hashlib.sha256(self.lock).hexdigest()
        manifest["wheels"] = [{"filename": self.wheel.name,
                               "size": self.wheel.stat().st_size,
                               "sha256": hashlib.sha256(self.wheel.read_bytes()).hexdigest(),
                               "platform": {"system": "Darwin", "architecture": "arm64",
                                            "runtime": "macos", "minimum_version": "11.0"}}]
        self.manifest = manifest
        replacement = patch.object(life, "PILLOW_OVERLAY", manifest)
        replacement.start()
        self.addCleanup(replacement.stop)
        host = patch.object(life, "_host_platform", return_value={"system": "Darwin",
                            "architecture": "arm64", "runtime": "macos", "version": "14.0"})
        host.start()
        self.addCleanup(host.stop)

    def fake_command(self, argv, *, cwd, env, timeout=900):
        self.calls.append((argv, env))
        if "init" in argv:
            (cwd / ".git").mkdir()
            (cwd / ".git" / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n")
        if "checkout" in argv:
            (cwd / "uv.lock").write_bytes(self.lock)
        if "rev-parse" in argv:
            return life.REVISION
        if argv[0] == "uv":
            python = cwd / ".venv" / "bin" / "python"
            python.parent.mkdir(parents=True, exist_ok=True)
            python.touch()
        if "-I" in argv:
            return json.dumps(life.DEPENDENCIES)
        return ""

    def install(self):
        self.calls = []
        with patch.object(life.shutil, "which", return_value="/fixture/tool"), \
                patch.object(life, "_command", side_effect=self.fake_command):
            return life.install(self.root, pillow_wheel=self.wheel)

    def config_args(self, **overrides):
        values = dict(config=None, adb_host="127.0.0.1", adb_port=5037,
                      serial="fixture-device", model="fixture-model",
                      android_id="0123456789abcdef", min_api=24,
                      package=["org.example.fixture"], origin=[], keycode=None,
                      credential_file=str(self.root / "helper-token"))
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_missing_status_and_uninstall_do_not_create_state(self):
        self.assertEqual(life.status(self.root), {"installed": False, "device_verified": False})
        self.assertTrue(life.uninstall(self.root)["uninstalled"])
        self.assertFalse((self.root / ".state").exists())

    def test_install_is_pinned_private_isolated_and_repeatable(self):
        result = self.install()
        self.assertTrue(result["installed"])
        self.assertFalse(result["device_verified"])
        managed = self.root / ".state" / "artemis"
        receipt = managed / "installation.json"
        self.assertEqual(stat.S_IMODE(receipt.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(managed.stat().st_mode), 0o700)
        self.assertEqual(json.loads(receipt.read_text())["dependencies"], life.DEPENDENCIES)
        commands = [call[0] for call in self.calls]
        self.assertIn(["git", "-c", "core.hooksPath=" + os.devnull,
                       "fetch", "--quiet", "--depth", "1", life.REPOSITORY, life.REVISION], commands)
        self.assertIn(["uv", "sync", "--frozen", "--no-dev", "--no-default-groups",
                       "--managed-python", "--python", "3.12"], commands)
        self.assertTrue(life.status(self.root)["installed"])
        self.assertTrue(self.install()["installed"])

    def test_environment_drops_credentials_proxies_and_import_overrides(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret", "GOOGLE_API_KEY": "secret",
                "PYTHONPATH": "unsafe", "UV_PROJECT": "unsafe", "GIT_CONFIG_COUNT": "1",
                "HTTP_PROXY": "secret", "ARTEMIS_RUNTIME_LOCK_FD": "9999",
                "ARTEMIS_HELPER_AUTO_INSTALL": "true"}):
            env = life._environment(self.root)
        self.assertNotIn("secret", env.values())
        self.assertNotIn("unsafe", env.values())
        self.assertNotIn("ARTEMIS_RUNTIME_LOCK_FD", env)
        self.assertEqual(env["ARTEMIS_HELPER_AUTO_INSTALL"], "false")
        self.assertEqual(env["ARTEMIS_KEEP_DEVICE_AWAKE"], "false")
        self.assertEqual(env["ARTEMIS_HIERARCHY_BACKEND"], "helper")
        self.assertEqual(env["UV_PYTHON_INSTALL_DIR"], str(self.root / "python"))

    def test_overlay_is_offline_after_frozen_sync_and_preserves_upstream_lock(self):
        self.install()
        commands = [call[0] for call in self.calls]
        sync = next(i for i, argv in enumerate(commands) if argv[:2] == ["uv", "sync"])
        overlay = next(i for i, argv in enumerate(commands) if argv[:3] == ["uv", "pip", "install"])
        self.assertGreater(overlay, sync)
        argv = commands[overlay]
        for flag in ("--offline", "--no-index", "--no-deps", "--require-hashes", "--only-binary"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--only-binary") + 1], ":all:")
        snapshot = Path(argv[argv.index("--find-links") + 1])
        self.assertFalse(snapshot.exists())
        managed = self.root / ".state" / "artemis"
        self.assertEqual((managed / "runtime" / "uv.lock").read_bytes(), self.lock)
        receipt = json.loads((managed / "installation.json").read_text())
        self.assertEqual(receipt["pillow_overlay"], life._overlay_identity(self.manifest["wheels"][0]))

    def test_missing_unknown_changed_and_linked_wheels_do_not_mutate_installation(self):
        with patch.object(life, "_command") as command:
            for path in (None, Path("relative.whl"), self.wheel.with_name("unknown.whl")):
                with self.subTest(path=path), self.assertRaises(life.LifecycleError):
                    life.install(self.root, pillow_wheel=path)
            original = self.wheel.read_bytes()
            for content in (original + b"x", b"x" * len(original)):
                self.wheel.write_bytes(content)
                with self.assertRaises(life.LifecycleError):
                    life.install(self.root, pillow_wheel=self.wheel)
            self.wheel.write_bytes(original)
            target = self.wheel.with_name("target")
            self.wheel.rename(target)
            self.wheel.symlink_to(target)
            with self.assertRaises(OSError):
                life.install(self.root, pillow_wheel=self.wheel)
            self.wheel.unlink()
            os.link(target, self.wheel)
            with self.assertRaises(life.LifecycleError):
                life.install(self.root, pillow_wheel=self.wheel)
            command.assert_not_called()
        self.assertFalse((self.root / ".state").exists())

    def test_wheel_snapshot_is_immutable_after_preflight(self):
        self.calls = []
        expected = self.wheel.read_bytes()
        def command(argv, **kwargs):
            self.wheel.write_bytes(b"changed after preflight")
            if argv[:3] == ["uv", "pip", "install"]:
                directory = Path(argv[argv.index("--find-links") + 1])
                self.assertEqual((directory / self.wheel.name).read_bytes(), expected)
            return self.fake_command(argv, **kwargs)
        with patch.object(life.shutil, "which", return_value="/fixture/tool"), \
                patch.object(life, "_command", side_effect=command):
            self.assertTrue(life.install(self.root, pillow_wheel=self.wheel)["installed"])

    def test_incompatible_or_unknown_host_preserves_existing_installation(self):
        self.install()
        receipt = self.root / ".state" / "artemis" / "installation.json"
        original = receipt.read_bytes()
        base = {"system": "Darwin", "architecture": "arm64", "runtime": "macos", "version": "14.0"}
        for change in ({"system": "Linux"}, {"architecture": "x86_64"},
                       {"runtime": "glibc"}, {"version": "10.15"}, {"version": ""}):
            with self.subTest(change=change), \
                    patch.object(life, "_host_platform", return_value={**base, **change}), \
                    patch.object(life, "_command") as command:
                with self.assertRaisesRegex(life.LifecycleError, "incompatible"):
                    life.install(self.root, pillow_wheel=self.wheel)
                command.assert_not_called()
                self.assertEqual(receipt.read_bytes(), original)
        self.assertTrue(life.status(self.root)["installed"])

    def test_linux_wheels_require_matching_architecture_libc_and_minimum_version(self):
        manifest = json.loads((life.OVERLAY_DIR / "manifest.json").read_text())
        for wheel in manifest["wheels"]:
            target = wheel["platform"]
            host = {key: target[key] for key in ("system", "architecture", "runtime")}
            host["version"] = target["minimum_version"]
            with self.subTest(wheel=wheel["filename"]), patch.object(life, "_host_platform", return_value=host):
                self.assertTrue(life._compatible_wheel(wheel))
                host["version"] = "0.0"
                self.assertFalse(life._compatible_wheel(wheel))

    def test_changed_upstream_lock_or_failed_overlay_never_claims_installation(self):
        for failure in ("lock", "overlay"):
            self.calls = []
            def command(argv, **kwargs):
                result = self.fake_command(argv, **kwargs)
                if failure == "lock" and "checkout" in argv:
                    (kwargs["cwd"] / "uv.lock").write_text("unexpected upstream")
                if failure == "overlay" and argv[:3] == ["uv", "pip", "install"]:
                    raise life.LifecycleError("overlay failed")
                return result
            with self.subTest(failure=failure), \
                    patch.object(life.shutil, "which", return_value="/fixture/tool"), \
                    patch.object(life, "_command", side_effect=command):
                with self.assertRaises(life.LifecycleError):
                    life.install(self.root, pillow_wheel=self.wheel)
            self.assertFalse(life.status(self.root)["installed"])
        self.assertEqual(list((self.root / ".state" / "artemis" / "cache").iterdir()), [])

    def test_legacy_receipt_refuses_status_and_launch_but_can_be_upgraded(self):
        self.install()
        path = self.root / ".state" / "artemis" / "installation.json"
        receipt = json.loads(path.read_text())
        receipt.pop("pillow_overlay")
        receipt["dependencies"]["pillow"] = "12.3.0"
        life._atomic_json(path, receipt)
        self.assertFalse(life.status(self.root)["installed"])
        self.assertTrue(life.status(self.root)["requires_update"])
        with patch.object(life.os, "execve") as execute, patch.object(life, "_command") as command:
            with self.assertRaisesRegex(life.LifecycleError, "pillow-wheel"):
                life.launch(["check"], self.root)
            execute.assert_not_called()
            command.assert_not_called()
        self.assertTrue(self.install()["installed"])

    def test_launch_rechecks_actual_runtime_even_when_receipt_is_current(self):
        self.install()
        old = dict(life.DEPENDENCIES, pillow="12.3.0")
        with patch.object(life.os, "execve") as execute, \
                patch.object(life, "_command", return_value=json.dumps(old)):
            with self.assertRaisesRegex(life.LifecycleError, "dependencies"):
                life.launch(["check"], self.root)
            execute.assert_not_called()

    def test_failed_install_retains_owned_receipt_and_can_retry(self):
        with patch.object(life.shutil, "which", return_value="/fixture/tool"), \
                patch.object(life, "_command", side_effect=life.LifecycleError("fixture failure")):
            with self.assertRaises(life.LifecycleError):
                life.install(self.root, pillow_wheel=self.wheel)
        receipt = self.root / ".state" / "artemis" / "installation.json"
        self.assertEqual(json.loads(receipt.read_text())["state"], "failed")
        self.assertFalse(life.status(self.root)["installed"])
        self.assertTrue(self.install()["installed"])

    def test_dependency_mismatch_never_marks_install_complete(self):
        self.calls = []
        def mismatch(argv, **kwargs):
            result = self.fake_command(argv, **kwargs)
            return json.dumps({"adbutils": "unexpected"}) if "-I" in argv else result
        with patch.object(life.shutil, "which", return_value="/fixture/tool"), \
                patch.object(life, "_command", side_effect=mismatch):
            with self.assertRaisesRegex(life.LifecycleError, "dependencies"):
                life.install(self.root, pillow_wheel=self.wheel)
        self.assertFalse(life.status(self.root)["installed"])

    def test_uninstall_preserves_configuration_credentials_and_internal_symlink_target(self):
        self.install()
        config = self.root / ".state" / "artemis-target.json"
        config.write_text("private configuration")
        credential = self.root / "helper-token"
        credential.write_text("secret fixture")
        managed = self.root / ".state" / "artemis"
        (managed / "runtime" / "external-link").symlink_to(credential)
        self.assertTrue(life.uninstall(self.root)["configuration_preserved"])
        self.assertEqual(config.read_text(), "private configuration")
        self.assertEqual(credential.read_text(), "secret fixture")
        self.assertEqual({p.name for p in managed.iterdir()}, {"runtime.lock"})
        self.assertTrue(self.install()["installed"])

    def test_unknown_files_and_unowned_installations_are_not_deleted(self):
        managed = life._state(self.root, create=True)
        unknown = managed / "notes.txt"
        unknown.write_text("keep me")
        with self.assertRaises(life.LifecycleError):
            life.uninstall(self.root)
        with self.assertRaises(life.LifecycleError):
            self.install()
        self.assertEqual(unknown.read_text(), "keep me")

    def test_symlinked_state_receipt_and_managed_children_are_rejected(self):
        (self.root / ".state").symlink_to(self.root)
        with self.assertRaises(life.LifecycleError):
            life.install(self.root, pillow_wheel=self.wheel)
        (self.root / ".state").unlink()
        self.install()
        managed = self.root / ".state" / "artemis"
        receipt = managed / "installation.json"
        saved = receipt.read_text()
        receipt.unlink()
        receipt.symlink_to(self.root / "outside")
        with self.assertRaises(life.LifecycleError):
            life.uninstall(self.root)
        receipt.unlink()
        life._atomic_json(receipt, json.loads(saved))
        (managed / "cache").rmdir()
        (managed / "cache").symlink_to(self.root)
        with self.assertRaises(life.LifecycleError):
            life.uninstall(self.root)

    def test_open_runtime_session_blocks_install_and_uninstall(self):
        self.install()
        managed = life._state(self.root)
        with life._lease(managed, shared=True):
            with self.assertRaisesRegex(life.LifecycleError, "in use"):
                life.install(self.root, pillow_wheel=self.wheel)
            with self.assertRaisesRegex(life.LifecycleError, "in use"):
                life.uninstall(self.root)
        self.assertTrue(life.uninstall(self.root)["uninstalled"])

    def test_modified_checkout_and_unsafe_git_config_are_preserved(self):
        self.install()
        managed = life._state(self.root)
        config = managed / "runtime" / ".git" / "config"
        config.write_text("[core]\n\tworktree = /outside\n")
        with patch.object(life.shutil, "which", return_value="/fixture/tool"), \
                patch.object(life, "_command") as command:
            with self.assertRaisesRegex(life.LifecycleError, "unrecognized"):
                life.install(self.root, pillow_wheel=self.wheel)
            command.assert_not_called()
        self.assertIn("/outside", config.read_text())

    def test_configure_validates_private_candidate_and_atomically_preserves_on_failure(self):
        observed = []
        def validate(path):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            observed.append(json.loads(path.read_text()))
        module = types.SimpleNamespace(load_config=validate)
        with patch.dict(sys.modules, artemis_mcp=module):
            result = life.configure(self.config_args(keycode=["4", "26"]), self.root)
        self.assertFalse(result["device_verified"])
        path = self.root / ".state" / "artemis-target.json"
        original = path.read_bytes()
        self.assertEqual(observed[0]["allowed_keycodes"], ["4", "26"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        module.load_config = lambda path: (_ for _ in ()).throw(ValueError("private bad token"))
        with patch.dict(sys.modules, artemis_mcp=module):
            with self.assertRaises(ValueError):
                life.configure(self.config_args(), self.root)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(path.parent.glob(".artemis-*")), [])

    def test_invalid_config_error_does_not_print_private_validator_data(self):
        module = types.SimpleNamespace(load_config=lambda path: (_ for _ in ()).throw(ValueError("secret fixture")))
        error = io.StringIO()
        with patch.dict(sys.modules, artemis_mcp=module), redirect_stderr(error):
            result = life.main(["configure", "--adb-host", "127.0.0.1", "--adb-port", "5037",
                "--serial", "serial", "--model", "model", "--android-id", "0123456789abcdef",
                "--package", "org.example.fixture", "--credential-file", "/missing"], root=self.root)
        self.assertEqual(result, 1)
        self.assertNotIn("secret fixture", error.getvalue())

    def test_configure_refuses_relative_path_and_symlink_destination(self):
        module = types.SimpleNamespace(load_config=lambda path: None)
        with patch.dict(sys.modules, artemis_mcp=module):
            with self.assertRaises(life.LifecycleError):
                life.configure(self.config_args(config="relative.json"), self.root)
            path = self.root / ".state" / "artemis-target.json"
            path.symlink_to(self.root / "outside")
            with self.assertRaises(life.LifecycleError):
                life.configure(self.config_args(), self.root)
            self.assertFalse((self.root / "outside").exists())

    def test_configure_uses_real_offline_contract_and_preserves_valid_target(self):
        import artemis_mcp
        credential = self.root / "helper-token"
        credential.write_text("a" * 64)
        credential.chmod(0o600)
        with patch("socket.create_connection", side_effect=AssertionError("configure must be offline")):
            life.configure(self.config_args(), self.root)
            target = self.root / ".state" / "artemis-target.json"
            original = target.read_bytes()
            loaded = artemis_mcp.load_config(target)
            self.assertEqual(loaded["target"]["android_id"], "0123456789abcdef")
            for bad in ({"min_api": 23}, {"adb_host": "192.0.2.1"},
                        {"android_id": "not-hex"}, {"credential_file": "/missing-token"}):
                with self.subTest(bad=bad), self.assertRaises((OSError, ValueError)):
                    life.configure(self.config_args(**bad), self.root)
                self.assertEqual(target.read_bytes(), original)

    def test_launch_uses_isolated_python_lease_and_forced_safe_environment(self):
        self.install()
        captured = {}
        def execve(program, argv, env):
            captured.update(program=program, argv=argv, env=env)
            lease = int(env["ARTEMIS_RUNTIME_LOCK_FD"])
            self.assertTrue(os.get_inheritable(lease))
            self.assertEqual(stat.S_IMODE(os.fstat(lease).st_mode), 0o600)
            managed = life._state(self.root)
            with self.assertRaises(life.LifecycleError):
                with life._lease(managed):
                    pass
        with patch.object(life.os, "execve", side_effect=execve), \
                patch.object(life, "_command", side_effect=self.fake_command):
            life.launch(["--config", "/fixture/private.json", "--observe", "mcp"], self.root)
        self.assertEqual(captured["argv"][1:3], ["-I", str(self.root / "mobile" / "artemis_mcp.py")])
        self.assertEqual(captured["argv"][-4:], ["--config", "/fixture/private.json", "--observe", "mcp"])
        self.assertEqual(captured["env"]["ARTEMIS_HELPER_AUTO_INSTALL"], "false")

    def test_check_and_probe_aliases_forward_explicit_or_default_private_config(self):
        for command in ("check", "probe"):
            with self.subTest(command=command), patch.object(life, "launch") as launch:
                self.assertEqual(life.main([command], root=self.root), 0)
                launch.assert_called_once_with(["--config", str(self.root / ".state" / "artemis-target.json"), command], self.root)
            with patch.object(life, "launch") as launch:
                self.assertEqual(life.main([command, "--config", "/explicit/target.json"], root=self.root), 0)
                launch.assert_called_once_with(["--config", "/explicit/target.json", command], self.root)
            with patch.object(life, "launch") as launch, redirect_stderr(io.StringIO()):
                self.assertEqual(life.main([command, "--config", "relative.json"], root=self.root), 1)
                launch.assert_not_called()

    def test_command_failure_and_timeout_are_bounded_and_do_not_echo_output(self):
        with self.assertRaises(life.LifecycleError) as error:
            life._command([sys.executable, "-c", "print('private output'); raise SystemExit(7)"],
                          cwd=self.root, env=life._environment(), timeout=3)
        self.assertNotIn("private output", str(error.exception))
        with self.assertRaises(subprocess.TimeoutExpired):
            life._command([sys.executable, "-c", "import time; time.sleep(60)"],
                          cwd=self.root, env=life._environment(), timeout=0.1)
        with patch.object(life, "MAX_COMMAND_OUTPUT_BYTES", 64 * 1024), \
                self.assertRaisesRegex(life.LifecycleError, "output limit"):
            life._command([sys.executable, "-c", "import sys; sys.stdout.write('x'*(128*1024))"],
                          cwd=self.root, env=life._environment(), timeout=3)

    def test_missing_process_controls_fail_before_install_writes_or_child_launch(self):
        for name in ("waitid", "WNOWAIT"):
            with self.subTest(missing=name), patch.dict(life.os.__dict__), \
                    patch.object(life.subprocess, "Popen") as launch:
                delattr(life.os, name)
                for action in (
                        lambda: life.install(self.root, pillow_wheel=self.wheel),
                        lambda: life._command(["fixture"], cwd=self.root, env={}, timeout=1)):
                    with self.assertRaisesRegex(life.LifecycleError, r"Python 3\.13\+ on macOS"):
                        action()
                launch.assert_not_called()
                self.assertEqual(list(self.root.iterdir()), [])

    def test_signal_during_spawn_and_repeated_signal_during_cleanup_reap_owned_child(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum):
                children = []
                launch, kill_group = subprocess.Popen, os.killpg
                before = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}

                def launch_then_interrupt(*args, **kwargs):
                    child = launch(*args, **kwargs)
                    children.append(child)
                    signal.raise_signal(signum)
                    return child

                def interrupt_cleanup(pid, number):
                    signal.raise_signal(signum)
                    return kill_group(pid, number)

                try:
                    with life._interrupt_cleanup(), \
                            patch.object(life.subprocess, "Popen", side_effect=launch_then_interrupt), \
                            patch.object(life.os, "killpg", side_effect=interrupt_cleanup) as stop:
                        with self.assertRaises(life._Interrupted) as caught:
                            life._command([sys.executable, "-c", "import time; time.sleep(60)"],
                                          cwd=self.root, env=life._environment(), timeout=1)
                    self.assertEqual(caught.exception.signum, signum)
                    stop.assert_called_once_with(children[0].pid, signal.SIGKILL)
                    self.assertIsNotNone(children[0].returncode)
                    self.assertTrue(children[0].stdout.closed)
                    self.assertEqual({number: signal.getsignal(number) for number in before}, before)
                finally:
                    for child in children:
                        if child.poll() is None:
                            kill_group(child.pid, signal.SIGKILL)
                        child.wait(timeout=3)
                        child.stdout.close()

    def test_cleanup_never_signals_a_reaped_or_unowned_child(self):
        process = Mock(pid=12345, returncode=0)
        with patch.object(life.os, "killpg") as group, patch.object(life.os, "waitid") as ownership:
            life._stop_command(process)
        group.assert_not_called()
        ownership.assert_not_called()
        process.returncode = None
        with patch.object(life.os, "killpg") as group, \
                patch.object(life.os, "waitid", side_effect=ChildProcessError):
            with self.assertRaisesRegex(life.LifecycleError, "ownership is unconfirmed"):
                life._stop_command(process)
        group.assert_not_called()
        process.wait.assert_not_called()

    def test_cleanup_failure_is_bounded_and_does_not_claim_group_was_stopped(self):
        process = Mock(pid=12345, returncode=None)
        with patch.object(life.os, "waitid", return_value=None), \
                patch.object(life.os, "killpg", side_effect=PermissionError), \
                patch.object(life.os, "kill") as direct:
            with self.assertRaisesRegex(life.LifecycleError, "group termination is unconfirmed"):
                life._stop_command(process)
        direct.assert_called_once_with(process.pid, signal.SIGKILL)
        process.wait.assert_called_once_with(timeout=3)
        process.wait.reset_mock()
        process.wait.side_effect = subprocess.TimeoutExpired(["fixture"], 3)
        with patch.object(life.os, "waitid", return_value=None), patch.object(life.os, "killpg"):
            with self.assertRaisesRegex(life.LifecycleError, "cleanup exceeded three seconds"):
                life._stop_command(process)
        process.wait.assert_called_once_with(timeout=3)

    def test_closed_output_does_not_end_command_deadline_or_reap_before_cleanup(self):
        with patch.object(life, "_stop_command", wraps=life._stop_command) as cleanup:
            with self.assertRaises(subprocess.TimeoutExpired):
                life._command([sys.executable, "-c", "import os,time; os.close(1); os.close(2); time.sleep(60)"],
                              cwd=self.root, env=life._environment(), timeout=.1)
        self.assertEqual(cleanup.call_count, 1)
        self.assertIsNotNone(cleanup.call_args.args[0].returncode)

    def test_cli_interrupt_kills_child_and_grandchild_and_restores_handlers(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum):
                pid_file = self.root / "child.json"
                pid_file.unlink(missing_ok=True)
                grandchild_code = "import time; time.sleep(60)"
                child_code = ("import json,os,pathlib,subprocess,sys,time; "
                    f"child=subprocess.Popen([sys.executable,'-c',{grandchild_code!r}]); "
                    f"p=pathlib.Path({str(pid_file)!r}); "
                    "p.with_suffix('.tmp').write_text(json.dumps([os.getpid(),child.pid])); "
                    "p.with_suffix('.tmp').replace(p); time.sleep(60)")
                parent_code = ("import pathlib,signal,sys; "
                    f"sys.path.insert(0,{str(Path(life.__file__).parent)!r}); import lifecycle as l; "
                    "signal.signal(signal.SIGINT,signal.SIG_IGN); "
                    "before={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM)}; "
                    f"l.install=lambda root,**kwargs:l._command([sys.executable,'-c',{child_code!r}],cwd=root,env=l._environment()); "
                    f"result=l.main(['install'],root=pathlib.Path({str(self.root)!r})); "
                    "assert all(signal.getsignal(s)==h for s,h in before.items()); sys.exit(result)")
                parent = subprocess.Popen([sys.executable, "-c", parent_code],
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                child_pids = []
                try:
                    deadline = time.monotonic() + 5
                    while not pid_file.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(pid_file.exists(), "child did not publish readiness")
                    child_pids = json.loads(pid_file.read_text())
                    parent.send_signal(signum)
                    stdout, stderr = parent.communicate(timeout=5)
                    self.assertEqual(parent.returncode, 128 + signum, stderr.decode())
                    self.assertFalse(stdout)
                    self.assertIn("interrupted", stderr.decode())
                    for pid in child_pids:
                        # An orphan killed on Linux may remain a zombie briefly until reaped.
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            try:
                                proc_status = Path(f"/proc/{pid}/status")
                                if proc_status.exists() and "State:\tZ" in proc_status.read_text():
                                    break
                                os.kill(pid, 0)
                            except (ProcessLookupError, FileNotFoundError):
                                break
                            time.sleep(0.01)
                        else:
                            self.fail("interrupted setup left a live descendant")
                finally:
                    if parent.poll() is None:
                        parent.kill()
                    parent.communicate()
                    for pid in child_pids:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass


if __name__ == "__main__":
    unittest.main()
