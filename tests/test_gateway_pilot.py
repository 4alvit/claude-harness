"""The optional lifecycle must stay isolated and make no inference claim."""
import copy
from contextlib import redirect_stdout
import io
import hashlib
import json
import os
import signal
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import gateway_pilot as pilot


class GatewayPilotTests(unittest.TestCase):
    def test_direct_environment_drops_proxies_and_credentials(self):
        inherited = {"PATH": "/bin", "HOME": "/unchanged", "HTTPS_PROXY": "secret-proxy",
                     "ANTHROPIC_API_KEY": "secret", "OPENROUTER_API_KEY": "secret",
                     "npm_config_proxy": "secret-proxy", "NODE_OPTIONS": "--require evil"}
        env = pilot.direct_environment(Path("/private/pilot"), inherited)
        self.assertEqual(env["HOME"], "/unchanged")
        self.assertEqual(env["NO_PROXY"], "*")
        self.assertFalse(any(value in {"secret", "secret-proxy", "--require evil"} for value in env.values()))
        self.assertEqual(env["npm_config_registry"], "https://registry.npmjs.org")
        self.assertNotIn("npm_config_devdir", env)
        self.assertEqual(env["npm_package_config_node_gyp_devdir"], "/private/pilot/node-gyp")

    def _fetched_repository(self, root):
        upstream = root / "upstream"
        upstream.mkdir()
        env = pilot._git_environment()
        def git(path, *args):
            return subprocess.check_output(["git", "-C", str(path), *args],
                env=env, stderr=subprocess.DEVNULL, text=True).strip()
        git(upstream, "init", "--quiet")
        (upstream / "fixture.txt").write_text("reviewed fixture\n")
        git(upstream, "add", "fixture.txt")
        git(upstream, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "fixture")
        revision = git(upstream, "rev-parse", "HEAD")
        checkout = pilot.state_dir(root) / "source"
        checkout.mkdir(parents=True)
        git(checkout, "init", "--quiet")
        git(checkout, "remote", "add", "origin", pilot.REPOSITORY)
        git(checkout, "fetch", "--quiet", str(upstream), revision)
        return checkout, revision, git

    def test_install_resumes_only_the_reviewed_empty_fetched_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            checkout, revision, _ = self._fetched_repository(root)
            original_run = pilot._run
            def run(command, *args):
                if command[0] == "git":
                    return original_run(command, *args)
                if command == ["node", "scripts/build/build-next-isolated.mjs"]:
                    server = checkout / pilot.SERVER_PATH
                    server.parent.mkdir(parents=True)
                    server.write_text("// fixture")
            with patch.object(pilot, "REVISION", revision), patch.object(pilot, "_validate_node", return_value="v24.1.0"), patch.object(pilot, "_run", side_effect=run):
                result = pilot.install(root)
            self.assertEqual(result["status"], "installed")
            self.assertEqual(pilot._revision(checkout), revision)
            self.assertEqual((checkout / "fixture.txt").read_text(), "reviewed fixture\n")

    def test_interrupted_checkout_with_ambiguous_state_is_preserved(self):
        for fault in ("worktree_file", "wrong_remote", "wrong_fetch", "local_config", "branch", "index", "symlink", "commondir", "gitdir"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                checkout, revision, git = self._fetched_repository(root)
                if fault == "worktree_file":
                    (checkout / "precious.txt").write_text("preserve this")
                elif fault == "wrong_remote":
                    git(checkout, "remote", "set-url", "origin", "https://example.invalid/other.git")
                elif fault == "wrong_fetch":
                    (checkout / ".git/FETCH_HEAD").write_text("0" * 40 + "\t\twrong\n")
                elif fault == "local_config":
                    git(checkout, "config", "core.hooksPath", "/tmp/untrusted-hooks")
                elif fault == "branch":
                    git(checkout, "update-ref", "refs/heads/other", revision)
                elif fault == "index":
                    (checkout / ".git/index").write_bytes(b"preserve index")
                elif fault == "symlink":
                    (checkout / ".git/linked").symlink_to(root / "upstream")
                elif fault in {"commondir", "gitdir"}:
                    (checkout / ".git" / fault).write_text(str(root / "upstream/.git"))
                before = (checkout / ".git/HEAD").read_bytes()
                with patch.object(pilot, "REVISION", revision), patch.object(pilot, "_run") as run:
                    with self.assertRaisesRegex(pilot.PilotError, "preserve it"):
                        pilot._resume_fetched_checkout(checkout, {}, root / "log")
                    run.assert_not_called()
                self.assertEqual((checkout / ".git/HEAD").read_bytes(), before)
                self.assertFalse((checkout / "fixture.txt").exists())

    def test_git_revision_ignores_inherited_repository_overrides(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, revision, _ = self._fetched_repository(root)
            with patch.dict(os.environ, {"GIT_DIR": str(root / "missing"), "GIT_WORK_TREE": "/wrong"}):
                self.assertEqual(pilot._revision(root / "upstream"), revision)

    def test_checkout_failure_has_a_persisted_stage_and_reason(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(pilot, "_validate_node", return_value="v24.1.0"), patch.object(pilot, "_run", side_effect=pilot.PilotError("interrupted fetch")):
                with self.assertRaisesRegex(pilot.PilotError, "interrupted fetch"):
                    pilot.install(root)
            receipt = pilot._read(pilot.state_dir(root) / "installation.json")
            self.assertEqual(receipt["status"], "failed")
            self.assertEqual(receipt["stage"], "source_checkout")
            self.assertEqual(receipt["error"], "interrupted fetch")

    def test_command_start_failure_retains_command_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "install.log"
            with self.assertRaisesRegex(pilot.PilotError, "Cannot start"):
                pilot._run(["/missing-gateway-command", "fixture"], Path(temp), {}, log, 1)
            self.assertIn("/missing-gateway-command fixture", log.read_text())

    def test_keyboard_interrupt_stops_detached_command_before_unlock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pid_file = root / "child.pid"
            command = [sys.executable, "-c", "import os, pathlib, time; "
                       f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(60)"]
            real_wait = subprocess.Popen.wait
            interrupted = []
            def wait(child, timeout=None):
                if not interrupted:
                    deadline = time.monotonic() + 5
                    while not pid_file.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(pid_file.exists(), "fixture did not start")
                    interrupted.append(child.pid)
                    raise KeyboardInterrupt
                return real_wait(child, timeout=timeout)
            with pilot._lock(root), patch.object(subprocess.Popen, "wait", wait):
                with self.assertRaises(KeyboardInterrupt):
                    pilot._run(command, root, pilot._git_environment(), root / "install.log", 60)
                with self.assertRaises(ProcessLookupError):
                    os.kill(interrupted[0], 0)
            self.assertIn("KeyboardInterrupt; process group stopped", (root / "install.log").read_text())

    def test_interrupted_installation_retains_failure_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(pilot, "_validate_node", return_value="v24.1.0"), patch.object(pilot, "_run", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    pilot.install(root)
            receipt = pilot._read(pilot.state_dir(root) / "installation.json")
            self.assertEqual(receipt["status"], "failed")
            self.assertEqual(receipt["stage"], "source_checkout")
            self.assertTrue(receipt["interrupted"])
            self.assertEqual(receipt["error"], "KeyboardInterrupt")

    def test_cli_interrupt_signals_stop_child_and_retain_failure(self):
        for signum, ignored in ((signal.SIGINT, False), (signal.SIGTERM, False),
                                (signal.SIGINT, True), (signal.SIGTERM, True)):
            with self.subTest(signal=signum, inherited_ignore=ignored), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                pid_file = root / "child.pid"
                command = [sys.executable, "-c", "import os, pathlib, time; "
                    f"pid = pathlib.Path({str(pid_file)!r}); pending = pid.with_suffix('.tmp'); "
                    "pending.write_text(str(os.getpid())); pending.replace(pid); time.sleep(60)"]
                program = (
                    "import pathlib, signal, sys\n"
                    f"sys.path.insert(0, {str(Path(pilot.__file__).parent)!r})\n"
                    "import gateway_pilot as p\n"
                    f"p.ROOT = pathlib.Path({str(root)!r})\n"
                    "p._validate_node = lambda env: 'v24.1.0'\n"
                    "install = p.install\n"
                    "p.install = lambda source=None: install(p.ROOT, source=source)\n"
                    "run = p._run\n"
                    f"p._run = lambda cmd, directory, env, log, timeout: run({command!r}, directory, env, log, 60)\n"
                    f"signal.signal(signal.SIGINT, signal.SIG_IGN if {ignored!r} else signal.default_int_handler)\n"
                    f"signal.signal(signal.SIGTERM, signal.SIG_IGN if {ignored!r} else signal.SIG_DFL)\n"
                    "previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}\n"
                    "code = p.main(['install'])\n"
                    "assert all(signal.getsignal(sig) == handler for sig, handler in previous.items())\n"
                    "raise SystemExit(code)\n"
                )
                parent = subprocess.Popen([sys.executable, "-c", program],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                child_pid = None
                try:
                    deadline = time.monotonic() + 10
                    while not pid_file.exists() and parent.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue(pid_file.exists(), "CLI fixture did not launch its command")
                    # Publication is atomic: readiness includes a complete PID.
                    child_pid = int(pid_file.read_text())
                    parent.send_signal(signum)
                    _, stderr = parent.communicate(timeout=10)
                    self.assertEqual(parent.returncode, 128 + signum, stderr)
                    self.assertIn(signal.Signals(signum).name, stderr)
                    with self.assertRaises(ProcessLookupError):
                        os.kill(child_pid, 0)
                    receipt = pilot._read(pilot.state_dir(root) / "installation.json")
                    self.assertEqual(receipt["status"], "failed")
                    self.assertTrue(receipt["interrupted"])
                    with pilot._lock(root):
                        pass
                finally:
                    if parent.poll() is None:
                        parent.kill()
                    parent.communicate(timeout=5)
                    if child_pid is None and pid_file.exists():
                        child_pid = int(pid_file.read_text())
                    if child_pid is not None:
                        try:
                            os.killpg(child_pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_timeout_kills_descendant_that_ignores_sigterm(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pid_file = root / "grandchild.pid"
            descendant = ("import os, pathlib, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                          f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(60)")
            program = f"import subprocess, time; subprocess.Popen([{sys.executable!r}, '-c', {descendant!r}]); time.sleep(60)"
            try:
                with self.assertRaisesRegex(pilot.PilotError, "timed out"):
                    pilot._run([sys.executable, "-c", program], root, pilot._git_environment(), root / "log", 2)
                self.assertTrue(pid_file.exists())
                deadline = time.monotonic() + 3
                state = ""
                while time.monotonic() < deadline:
                    status = subprocess.run(["ps", "-p", pid_file.read_text(), "-o", "stat="],
                        text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    state = status.stdout.strip()
                    if not state or state.startswith("Z"):
                        break
                    time.sleep(0.02)
                self.assertTrue(not state or state.startswith("Z"), state)
            finally:
                if pid_file.exists():
                    try:
                        os.kill(int(pid_file.read_text()), signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_start_failure_to_save_ownership_reaps_spawned_server(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            server = pilot.state_dir(root) / "source" / pilot.SERVER_PATH
            server.parent.mkdir(parents=True)
            server.write_text("import time\ntime.sleep(60)\n")
            pilot._write(pilot.state_dir(root) / "installation.json", {
                "status": "installed", "revision": pilot.REVISION,
                "server": str(server), "node": sys.executable,
                "entrypoint_sha256": hashlib.sha256(server.read_bytes()).hexdigest()})
            write, popen = pilot._write, subprocess.Popen
            children = []
            def failing_write(path, value):
                if path.name == "server.json":
                    raise OSError("cannot retain ownership")
                return write(path, value)
            def spawn(*args, **kwargs):
                child = popen(*args, **kwargs)
                children.append(child)
                return child
            with patch.object(pilot, "_revision", return_value=pilot.REVISION), patch.object(pilot, "_write", side_effect=failing_write), patch.object(pilot.subprocess, "Popen", side_effect=spawn):
                with self.assertRaisesRegex(OSError, "ownership"):
                    pilot.start(root, port=0)
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].returncode)
            with self.assertRaises(ProcessLookupError):
                os.kill(children[0].pid, 0)

    def test_plan_is_explicitly_experimental_and_side_effect_free(self):
        with tempfile.TemporaryDirectory() as temp:
            value = pilot.plan(Path(temp))
            self.assertTrue(value["experimental"])
            self.assertFalse(value["automatic_inference"])
            self.assertFalse(value["model_acceptance"])
            self.assertFalse(pilot.state_dir(Path(temp)).exists())

    def test_state_requires_owned_private_regular_files(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "private" / "state.json"
            pilot._write(path, {"safe": True})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            self.assertEqual(pilot._read(path), {"safe": True})
            path.chmod(0o644)
            with self.assertRaises(pilot.PilotError):
                pilot._read(path)

    def test_symlink_state_and_directory_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "state.json"
            target.write_text("{}")
            target.chmod(0o600)
            link = root / "linked.json"
            link.symlink_to(target)
            with self.assertRaises(pilot.PilotError):
                pilot._read(link)
            link.unlink()
            link.symlink_to(root, target_is_directory=True)
            with self.assertRaises(pilot.PilotError):
                pilot._private_dir(link)

    def test_incorrect_source_revision_never_starts_installation(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(pilot, "_revision", return_value="wrong"), patch.object(pilot, "_run") as run:
            with self.assertRaises(pilot.PilotError):
                pilot.install(Path(temp), Path(temp))
            run.assert_not_called()

    def test_unowned_process_is_never_signalled(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(pilot, "_read", return_value={"pid": 99}), patch.object(pilot, "_owned", return_value=False), patch.object(pilot.os, "killpg") as kill:
            self.assertEqual(pilot.stop(Path(temp))["status"], "not_running")
            kill.assert_not_called()

    def test_process_ownership_requires_own_group_and_nonce(self):
        state = {"pid": 42, "server": "/pilot/dist/server-ws.mjs", "nonce": "unique"}
        with patch.object(pilot.subprocess, "check_output", return_value="node /pilot/dist/server-ws.mjs --harness-pilot=unique"), patch.object(pilot.os, "getpgid", return_value=99):
            self.assertFalse(pilot._owned(state))
        with patch.object(pilot.subprocess, "check_output", return_value="node /pilot/dist/server-ws.mjs --harness-pilot=other"), patch.object(pilot.os, "getpgid", return_value=42):
            self.assertFalse(pilot._owned(state))

    def test_process_ownership_refuses_a_nonpositive_pid(self):
        with patch.object(pilot.subprocess, "check_output") as check, patch.object(pilot.os, "getpgid") as group:
            for pid in (0, -1, 42.0, "42"):
                self.assertFalse(pilot._owned({"pid": pid, "server": "/pilot/dist/server-ws.mjs", "nonce": "unique"}))
            check.assert_not_called()
            group.assert_not_called()

    def test_start_refuses_a_recorded_interpreter_that_is_not_an_executable(self):
        missing = str(pilot.state_dir(Path("/nonexistent")) / "missing" / "node")
        for node in (None, "node", "bin/node", missing):
            with tempfile.TemporaryDirectory() as temp, self.subTest(node=node):
                root = Path(temp)
                server = pilot.state_dir(root) / "source" / pilot.SERVER_PATH
                server.parent.mkdir(parents=True)
                server.write_text("import time\ntime.sleep(60)\n")
                pilot._write(pilot.state_dir(root) / "installation.json", {
                    "status": "installed", "revision": pilot.REVISION, "server": str(server), "node": node,
                    "entrypoint_sha256": hashlib.sha256(server.read_bytes()).hexdigest()})
                with patch.object(pilot, "_revision", return_value=pilot.REVISION), patch.object(pilot.subprocess, "Popen") as popen:
                    with self.assertRaisesRegex(pilot.PilotError, "Node executable"):
                        pilot.start(root, port=0)
                popen.assert_not_called()

    def test_configure_does_not_adopt_existing_credentials(self):
        calls = []
        def api(path, *args):
            calls.append(path)
            return {"connections": [{"id": "existing"}]}
        with patch.object(pilot, "_api", return_value=api):
            with self.assertRaises(pilot.PilotError):
                pilot.configure(fixture_url="http://127.0.0.1:9999/v1")
        self.assertEqual(calls, ["/api/providers"])

    def test_failed_readback_cannot_be_reported_verified(self):
        with patch.object(pilot, "_api", return_value=lambda *_: {}):
            with self.assertRaises(pilot.PilotError):
                pilot.audit_configuration()

    def test_fixture_overrides_validation_and_inference_urls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pilot._write(pilot.state_dir(root) / "server.json", {"port": 12345})
            calls = []
            created = []
            def api(path, body=None, method=None):
                calls.append((path, body, method))
                if path == "/api/providers" and method == "POST":
                    created.append(True)
                    return {"connection": {"id": "11111111-1111-4111-8111-111111111111"}}
                if path == "/api/providers":
                    return {"connections": [{"id": "11111111-1111-4111-8111-111111111111", "isActive": True}] if created else []}
                if path == "/api/keys":
                    return {"id": "fixture-key", "key": "synthetic-inference"}
                return {}
            with patch.object(pilot, "_api", return_value=api), patch.object(pilot, "audit_configuration", return_value={"verified": True}):
                pilot.configure(root, fixture_url="http://127.0.0.1:12346/v1")
            provider = next(body for path, body, method in calls if path == "/api/providers" and method == "POST")
            self.assertEqual(provider["providerSpecificData"], {
                "baseUrl": "http://127.0.0.1:12346/v1", "modelsUrl": "http://127.0.0.1:12346/v1/models",
                "validationModelId": pilot.MODELS["nemotron"], "autoFetchModels": False})
            key_patch = next(body for path, body, method in calls if path == "/api/keys/fixture-key")
            self.assertFalse(key_patch["allowAutoCombos"])
            self.assertFalse(key_patch["autoResolve"])
            self.assertEqual(key_patch["cacheDefaultMode"], "bypass")
            config = pilot._read(pilot.state_dir(root) / "connection.json")
            self.assertEqual(config["connection_id"], "11111111-1111-4111-8111-111111111111")
            self.assertEqual(config["auth"], {"file": str(pilot.state_dir(root) / "inference-key")})
            self.assertNotIn("synthetic-inference", json.dumps(config))

    def test_configure_requires_explicit_private_credential(self):
        with patch.object(pilot, "_api", return_value=lambda *_: {"connections": []}):
            with self.assertRaisesRegex(pilot.PilotError, "explicit private"):
                pilot.configure()

    def test_required_settings_contain_no_dynamic_or_paid_route(self):
        self.assertEqual(pilot.SAFE_SETTINGS["requestRetry"], 0)
        self.assertEqual(pilot.SAFE_SETTINGS["freeAccessPolicy"], "strict")
        self.assertTrue(pilot.SAFE_SETTINGS["hideAutoCombos"])
        self.assertTrue(all(route.startswith("openrouter/") and route.endswith(":free")
                            for route in pilot.SAFE_SETTINGS["modelVisibilityAllowlist"]))

    def test_rejected_redirect_never_sends_credentials_to_second_endpoint(self):
        received = []
        class Target(pilot.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass
            def do_GET(self):
                received.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
        target = pilot.ThreadingHTTPServer(("127.0.0.1", 0), Target)
        class Redirect(pilot.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{target.server_port}/target")
                self.end_headers()
        redirect = pilot.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in (target, redirect)]
        for thread in threads:
            thread.start()
        try:
            with self.assertRaises(pilot.PilotError):
                pilot._request(redirect.server_port, "/source", "private-token")
            request = urllib.request.Request(f"http://127.0.0.1:{redirect.server_port}/source",
                headers={"Authorization": "Bearer private-token"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                pilot._opener().open(request, timeout=5)
            self.assertEqual(error.exception.code, 302)
            error.exception.close()
            self.assertEqual(received, [])
        finally:
            for server in (target, redirect):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=2)

    def test_install_verifies_native_runtime_before_build_and_uses_real_output_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            checkout = pilot.state_dir(root) / "source"
            checkout.mkdir(parents=True)
            commands = []
            def run(command, *_args):
                commands.append(command)
                if command == ["node", "scripts/build/build-next-isolated.mjs"]:
                    server = checkout / ".build/next/standalone/server-ws.mjs"
                    server.parent.mkdir(parents=True)
                    server.write_text("// synthetic build output")
            with patch.object(pilot, "_revision", return_value=pilot.REVISION), patch.object(pilot, "_validate_node", return_value="v24.1.0"), patch.object(pilot, "_run", side_effect=run):
                result = pilot.install(root)
            self.assertEqual(result["server"], str(checkout / ".build/next/standalone/server-ws.mjs"))
            native = commands.index(["npm", "rebuild", "--foreground-scripts", "better-sqlite3", "esbuild"])
            load = next(index for index, command in enumerate(commands) if command[:2] == ["node", "-e"])
            build = commands.index(["node", "scripts/build/build-next-isolated.mjs"])
            self.assertLess(native, load)
            self.assertLess(load, build)
            self.assertIn("new DB(':memory:')", commands[load][2])
            self.assertEqual(result["status"], "installed")

    def test_missing_standalone_artifact_marks_installation_failed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (pilot.state_dir(root) / "source").mkdir(parents=True)
            with patch.object(pilot, "_revision", return_value=pilot.REVISION), patch.object(pilot, "_validate_node", return_value="v24.1.0"), patch.object(pilot, "_run"):
                with self.assertRaisesRegex(pilot.PilotError, "entrypoint"):
                    pilot.install(root)
            result = pilot._read(pilot.state_dir(root) / "installation.json")
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["stage"], "backend_build")

    def test_node_engine_range_is_checked(self):
        for version, supported in (("v22.22.1", False), ("v22.22.2", True), ("v23.0.0", False),
                                   ("v24.0.0", True), ("v26.1.0", True), ("v27.0.0", False)):
            with self.subTest(version=version), patch.object(pilot.subprocess, "check_output", return_value=version):
                if supported:
                    self.assertEqual(pilot._validate_node({}), version)
                else:
                    with self.assertRaises(pilot.PilotError):
                        pilot._validate_node({})

    def test_synthetic_failure_retains_receipt_even_when_stop_also_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pilot._write(pilot.state_dir(root) / "installation.json", {"status": "installed", "revision": pilot.REVISION})
            with patch.object(pilot, "start", side_effect=pilot.PilotError("original startup failure")), patch.object(pilot, "stop", side_effect=pilot.PilotError("cleanup failure")):
                result = pilot.synthetic_check(root)
            saved = pilot._read(Path(result["evidence_directory"]) / "receipt.json")
            self.assertFalse(saved["accepted"])
            self.assertIn("original startup failure", saved["error"])
            self.assertIn("cleanup failure", saved["cleanup_errors"][0])
            self.assertEqual(pilot._read(Path(result["evidence_directory"]) / "upstream-observed.json"), [])

    def _check_with_evidence_failure(self, failed_file):
        """Complete every fixture check through a local test relay, then fail storage."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pilot._write(pilot.state_dir(root) / "installation.json", {"status": "installed", "revision": pilot.REVISION})
            relay = {}
            class Relay(pilot.BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass
                def do_POST(self):
                    raw = self.rfile.read(int(self.headers["Content-Length"]))
                    body = json.loads(raw)
                    body["model"] = body["model"].removeprefix("openrouter/")
                    request = urllib.request.Request(relay["fixture"] + "/chat/completions",
                        data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
                    try:
                        response = pilot._opener().open(request, timeout=5)
                    except urllib.error.HTTPError as error:
                        response = error
                    with response:
                        self.send_response(response.status)
                        self.send_header("Content-Type", response.headers["Content-Type"])
                        self.end_headers()
                        self.wfile.write(response.read())
            def start(_root, *, port, fixture):
                relay["server"] = pilot.ThreadingHTTPServer(("127.0.0.1", port), Relay)
                relay["thread"] = threading.Thread(target=relay["server"].serve_forever, daemon=True)
                relay["thread"].start()
            def configure(test_root, *, fixture_url):
                relay["fixture"] = fixture_url
                directory = pilot.state_dir(test_root)
                pilot._write(directory / "binding.json", {"connection_id": "11111111-1111-4111-8111-111111111111"})
                (directory / "inference-key").write_text("synthetic-inference")
            def stop(_root):
                relay["server"].shutdown()
                relay["server"].server_close()
                relay["thread"].join(timeout=2)
            original_write = pilot._write
            def write(path, value):
                if path.name == failed_file:
                    raise OSError("synthetic storage failure")
                return original_write(path, value)
            original_check = pilot.synthetic_check
            stdout = io.StringIO()
            with patch.object(pilot, "ROOT", root), patch.object(pilot, "start", side_effect=start), patch.object(pilot, "configure", side_effect=configure), patch.object(pilot, "stop", side_effect=stop) as stopped, patch.object(pilot, "_write", side_effect=write), patch.object(pilot, "synthetic_check", side_effect=lambda: original_check(root)), redirect_stdout(stdout):
                code = pilot.main(["check"])
            stopped.assert_called_once()
            result = json.loads(stdout.getvalue())
            self.assertEqual(code, 2)
            self.assertTrue(result["checks"])
            self.assertTrue(all(result["checks"].values()), result)
            self.assertFalse(result["accepted"])
            self.assertIn({"file": failed_file, "error_type": "OSError"}, result["evidence_errors"])
            if failed_file != "receipt.json":
                self.assertEqual(pilot._read(Path(result["evidence_directory"]) / "receipt.json"), result)
            else:
                self.assertFalse((Path(result["evidence_directory"]) / "receipt.json").exists())

    def test_transcript_write_failure_cannot_be_accepted(self):
        self._check_with_evidence_failure("transcript.json")

    def test_upstream_observation_write_failure_cannot_be_accepted(self):
        self._check_with_evidence_failure("upstream-observed.json")

    def test_final_receipt_write_failure_returns_failed_cli_report(self):
        self._check_with_evidence_failure("receipt.json")

    def test_fixture_rejects_deceptive_loopback_urls_before_writes(self):
        for url in ("http://127.0.0.1:12@example.org/v1", "http://127.0.0.1:12/v1?x=/v1", "http://127.0.0.1:99999/v1"):
            calls = []
            def api(path, *args):
                calls.append(path)
                return {"connections": []}
            with self.subTest(url=url), patch.object(pilot, "_api", return_value=api):
                with self.assertRaises(pilot.PilotError):
                    pilot.configure(fixture_url=url)
            self.assertEqual(calls, ["/api/providers"])

    def test_audit_rejects_reenabled_retries_memory_cache_fallback_or_scopes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = pilot.state_dir(root)
            connection = "11111111-1111-4111-8111-111111111111"
            pilot._write(directory / "server.json", {"port": 12345})
            pilot._write(directory / "binding.json", {"connection_id": connection, "key_id": "inference",
                "upstream_url": "https://openrouter.ai/api/v1", "synthetic": False})
            pilot._write(directory / "connection.json", {"schema_version": 1, "provider": "omniroute",
                "connection_id": connection, "base_url": "http://127.0.0.1:12345/v1",
                "routes": {key: "openrouter/" + value for key, value in pilot.MODELS.items()},
                "auth": {"file": str(directory / "inference-key")}})
            baseline = {
                "/api/settings": pilot.SAFE_SETTINGS,
                "/api/settings/compression": {"enabled": False, "defaultMode": "off"},
                "/api/settings/cache-config": pilot.CACHE_SETTINGS,
                "/api/settings/memory": pilot.MEMORY_SETTINGS,
                "/api/resilience": pilot.RESILIENCE_SETTINGS,
                "/api/settings/feature-flags": {"flags": [{"key": "OMNIROUTE_EMERGENCY_FALLBACK", "effectiveValue": "false"}]},
                "/api/combos": {"combos": []}, "/api/models/alias": {"aliases": {}},
                "/api/settings/model-aliases": {"custom": {}},
                "/api/providers": {"connections": [{"id": connection, "provider": "openrouter", "isActive": True,
                    "providerSpecificData": {"baseUrl": "https://openrouter.ai/api/v1"}}]},
                "/api/keys": {"keys": [{"id": "inference", "modelAccessMode": "restricted",
                    "allowedModels": ["openrouter/" + value for value in pilot.MODELS.values()],
                    "allowedCombos": [], "allowedConnections": [connection], "autoResolve": False,
                    "allowAutoCombos": False, "compressionEnabled": False, "cacheDefaultMode": "bypass",
                    "chaosModeEnabled": False, "noLog": True, "scopes": []}]},
            }
            with patch.object(pilot, "_api", return_value=lambda path: baseline[path]):
                self.assertEqual(pilot.audit_configuration(root)["status"], "configuration_verified")
            mutations = [
                ("/api/resilience", ("streamRecovery", "enabled"), True),
                ("/api/resilience", ("streamRecovery", "continueMidStream"), True),
                ("/api/resilience", ("waitForCooldown", "enabled"), True),
                ("/api/resilience", ("comboCooldownWait", "enabled"), True),
                ("/api/settings/cache-config", ("semanticCacheVectorEnabled",), True),
                ("/api/settings/memory", ("skillsEnabled",), True),
                ("/api/settings/feature-flags", ("flags", 0, "effectiveValue"), "true"),
                ("/api/keys", ("keys", 0, "scopes"), ["self:usage"]),
                ("/api/keys", ("keys", 0, "noLog"), False),
            ]
            for endpoint, keys, value in mutations:
                changed = copy.deepcopy(baseline)
                node = changed[endpoint]
                for key in keys[:-1]:
                    node = node[key]
                node[keys[-1]] = value
                with self.subTest(endpoint=endpoint, keys=keys), patch.object(pilot, "_api", return_value=lambda path: changed[path]):
                    with self.assertRaises(pilot.PilotError):
                        pilot.audit_configuration(root)


if __name__ == "__main__":
    unittest.main()
