"""The real proxy process must drain logging without changing owner FCC state."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[1]


class ProxyProcessTests(unittest.TestCase):
    def test_real_main_stops_without_semaphore_leaks_or_owner_state_changes(self):
        with tempfile.TemporaryDirectory(prefix="fcc-proxy-process-") as directory:
            base = Path(directory)
            owner = base / "owner"
            managed = owner / ".fcc" / ".env"
            managed.parent.mkdir(parents=True, mode=0o700)
            api_key = "synthetic-process-provider-key"
            token = "synthetic-process-proxy-token"
            original = (
                "# Preserve this owner configuration, including its old schema.\n"
                f"OPENROUTER_API_KEY={api_key}\n"
                f"ANTHROPIC_AUTH_TOKEN={token}\n"
                "PROXY_AUTH_ENABLED=true\n"
            ).encode()
            managed.write_bytes(original)
            managed.chmod(0o600)

            # Copy only the entry point so __file__ selects a private log root.
            # All real adapters and the installed FCC package remain unchanged.
            script = base / "harness" / "lib" / "fcc_vision_server.py"
            script.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "lib" / "fcc_vision_server.py", script)
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            environment = {
                "HOME": str(owner),
                "PATH": os.pathsep.join((str(Path(sys.executable).parent), "/usr/bin", "/bin")),
                "PYTHONPATH": os.pathsep.join((str(ROOT / "tests" / "offline_network"), str(ROOT / "lib"))),
                "PYTHONNOUSERSITE": "1",
                "HARNESS_PROXY_NONCE": "synthetic-process-nonce",
            }
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def request(path):
                try:
                    with opener.open(f"http://127.0.0.1:{port}{path}", timeout=1) as response:
                        return response.status, json.load(response)
                except urllib.error.HTTPError as error:
                    with error:
                        return error.code, json.load(error)

            # Assert that the child loaded the guard before running the actual
            # entry point; no provider request is part of this lifecycle test.
            bootstrap = (
                "import runpy, socket, sys\n"
                "assert socket.getaddrinfo.__module__ == 'sitecustomize'\n"
                "sys.argv = sys.argv[1:]\n"
                "runpy.run_path(sys.argv[0], run_name='__main__')\n"
            )
            child = subprocess.Popen(
                [sys.executable, "-c", bootstrap, str(script), "run", "--port", str(port)],
                env=environment, cwd=base, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                start_new_session=True,
            )
            failure = None
            timed_out = False
            status = None
            health = None
            forbidden = {}
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and child.poll() is None:
                    try:
                        code, status = request("/_harness/status")
                        if code == 200:
                            break
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.05)
                if status is not None:
                    health = request("/health")
                    for path in ("/admin", "/admin/api/config", "/openapi.json", "/v1/models"):
                        forbidden[path] = request(path)[0]
            except BaseException as error:
                failure = error
            finally:
                if child.poll() is None:
                    child.send_signal(signal.SIGTERM)
                try:
                    stdout, stderr = child.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    child.kill()
                    stdout, stderr = child.communicate(timeout=5)
            self.assertFalse(timed_out, f"SIGTERM did not stop the proxy: {stderr}")
            if failure is not None:
                raise AssertionError(f"Proxy lifecycle failed: {stdout}\n{stderr}") from failure
            self.assertIsNotNone(status, "Proxy never became ready")
            self.assertEqual(status["pid"], child.pid)
            self.assertEqual(status["runtime_scope"], "inference_only")
            self.assertEqual(status["fcc_version"], "6.19.81")
            self.assertEqual(health, (200, {"status": "healthy"}))
            for path in ("/admin", "/admin/api/config", "/openapi.json", "/v1/models"):
                self.assertEqual(forbidden.get(path), 403, path)
            # Uvicorn deliberately re-raises the signal after graceful cleanup.
            self.assertIn(child.returncode, (0, -signal.SIGTERM), stderr)
            self.assertNotIn("resource_tracker", stderr)
            self.assertNotIn("leaked semaphore", stderr)
            self.assertNotIn("Traceback", stderr)
            self.assertEqual(managed.read_bytes(), original)
            self.assertEqual(managed.stat().st_mode & 0o777, 0o600)
            self.assertEqual(sorted(str(path.relative_to(owner)) for path in owner.rglob("*") if path.is_file()), [".fcc/.env"])
            log_root = base / "harness" / "runs" / "vision-server"
            self.assertEqual(log_root.stat().st_mode & 0o777, 0o700)
            self.assertTrue((log_root / "server.log").is_file())
            recorded = stdout + stderr + "".join(path.read_text() for path in log_root.iterdir() if path.is_file())
            self.assertNotIn(api_key, recorded)
            self.assertNotIn(token, recorded)
            with self.assertRaises(OSError):
                request("/health")


if __name__ == "__main__":
    unittest.main()
