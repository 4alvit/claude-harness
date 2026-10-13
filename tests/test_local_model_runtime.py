"""Local runtime operations are explicit, isolated, pinned and fail closed."""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import local_model_runtime as runtime


def config():
    return {"schema_version": 1, "provider": "ollama", "base_url": runtime.BASE_URL,
        "model": runtime.MODEL, "source_model": runtime.SOURCE_MODEL,
        "source_digest": runtime.SOURCE_DIGEST, "model_digest": "a" * 64,
        "context_length": runtime.CONTEXT_LENGTH, "max_completion_tokens": runtime.MAX_COMPLETION_TOKENS,
        "ollama_version": runtime.VERSION, "archive_url": runtime.ARCHIVE_URL,
        "archive_sha256": runtime.ARCHIVE_SHA256}


def model_info():
    return {"capabilities": ["completion", "tools"], "parameters": f"num_ctx {runtime.CONTEXT_LENGTH}\n"}


class FakeOpener:
    def __init__(self, body):
        self.body = body
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return io.BytesIO(self.body)


class LocalModelRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # These fixture operations model the reviewed Mac host on every CI OS.
        self.enterContext(patch.object(runtime.platform, "system", return_value="Darwin"))
        self.enterContext(patch.object(runtime.platform, "machine", return_value="arm64"))
        self.root = Path(self.temp.name).resolve()
        runtime._private_dirs(self.root)
        self.config_path = runtime.state_dir(self.root) / "config.json"
        self.server_path = runtime.state_dir(self.root) / "server.json"

    def save_config(self):
        runtime._write_json(self.config_path, config())

    def state(self):
        return {"pid": 12345, "identity": {"command": f"{runtime.binary_path(self.root)} serve", "started": "today"},
                "base_url": runtime.BASE_URL}

    def test_no_config_never_downloads_or_uses_network(self):
        with patch.object(runtime, "_api") as api, patch.object(runtime, "download_model") as download:
            with self.assertRaises(runtime.LocalModelError):
                runtime.load_config(self.root)
            with self.assertRaises(runtime.LocalModelError):
                runtime.verify_config(self.root)
        api.assert_not_called()
        download.assert_not_called()

    def test_config_is_private_and_only_exact_reviewed_contract_loads(self):
        self.save_config()
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(runtime.load_config(self.root), config())
        for changes in ({"base_url": "https://ollama.com"}, {"context_length": True},
                        {"context_length": runtime.CONTEXT_LENGTH * 2}, {"model": "a:cloud"},
                        {"model_digest": "invalid"}, {"source_digest": "a" * 64}, {"extra": "field"}):
            runtime._write_json(self.config_path, {**config(), **changes})
            with self.subTest(changes=changes), self.assertRaises(runtime.LocalModelError):
                runtime.load_config(self.root)

    def test_fifo_and_symlink_state_fail_without_blocking(self):
        os.mkfifo(self.config_path)
        with self.assertRaises(runtime.LocalModelError):
            runtime.load_config(self.root)
        self.config_path.unlink()
        target = self.root / "config"
        target.write_text(json.dumps(config()))
        self.config_path.symlink_to(target)
        with self.assertRaises(runtime.LocalModelError):
            runtime.load_config(self.root)

    def test_environment_does_not_inherit_credentials_or_proxies(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "SECRET", "OLLAMA_HOST": "https://cloud",
                                    "OLLAMA_API_KEY": "SECRET", "OPENROUTER_API_KEY": "SECRET"}):
            env = runtime.runtime_environment(self.root)
        self.assertNotIn("SECRET", json.dumps(env))
        self.assertEqual(env["OLLAMA_HOST"], runtime.BASE_URL)
        self.assertEqual(env["OLLAMA_NO_CLOUD"], "1")
        self.assertEqual(env["OLLAMA_NUM_PARALLEL"], "1")
        self.assertEqual(env["OLLAMA_MAX_LOADED_MODELS"], "1")
        self.assertEqual(env["OLLAMA_CONTEXT_LENGTH"], str(runtime.CONTEXT_LENGTH))
        self.assertEqual(env["OLLAMA_KV_CACHE_TYPE"], "q8_0")
        self.assertNotEqual(env["HOME"], os.environ["HOME"])
        self.assertTrue(Path(env["OLLAMA_MODELS"]).is_relative_to(self.root))
        opener = runtime._opener()
        # Empty ProxyHandler adds no proxy_open method; no environment-derived
        # proxy handler should appear in the assembled opener.
        self.assertFalse(any(getattr(handler, "proxies", {}) for handler in opener.handlers))

    def test_delete_accepts_empty_body_but_other_requests_require_json(self):
        opener = FakeOpener(b"")
        with patch.object(runtime, "_opener", return_value=opener):
            self.assertEqual(runtime._api("/api/delete", {"model": runtime.MODEL}, method="DELETE"), {})
            with self.assertRaises(runtime.LocalModelError):
                runtime._api("/api/tags")
        request = opener.requests[0][0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(json.loads(request.data), {"model": runtime.MODEL})

    def test_delete_does_not_accept_invalid_response_or_unsupported_method(self):
        for body in (b'{"error":"private response"}', b"not-json"):
            with self.subTest(body=body), patch.object(runtime, "_opener", return_value=FakeOpener(body)):
                with self.assertRaises(runtime.LocalModelError) as error:
                    runtime._api("/api/delete", {"model": runtime.MODEL}, method="DELETE")
                self.assertNotIn("private response", str(error.exception))
        with patch.object(runtime, "_opener") as opener:
            with self.assertRaises(runtime.LocalModelError):
                runtime._api("/api/generate", method="DELETE")
            opener.assert_not_called()

    def test_metadata_verification_uses_no_inference_or_pull(self):
        self.save_config()
        calls = []
        def api(path, payload=None):
            calls.append((path, payload))
            if path == "/api/tags":
                return {"models": [{"name": runtime.MODEL, "digest": "a" * 64},
                                   {"name": runtime.SOURCE_MODEL, "digest": runtime.SOURCE_DIGEST}]}
            if path == "/api/show":
                return model_info()
            raise AssertionError(path)
        with patch.object(runtime, "_require_server"), patch.object(runtime, "_api", side_effect=api):
            value = runtime.verify_config(self.root)
        self.assertIn("verified_at", value)
        self.assertEqual(set(path for path, _ in calls), {"/api/tags", "/api/show"})

    def test_changed_or_missing_model_fails_without_create(self):
        self.save_config()
        for models in ([], [{"name": runtime.MODEL, "digest": "b" * 64}]):
            with patch.object(runtime, "_require_server"), patch.object(runtime, "_api", return_value={"models": models}) as api:
                with self.assertRaises(runtime.LocalModelError):
                    runtime.verify_config(self.root)
            self.assertEqual(api.call_args.args[0], "/api/tags")

    def test_remote_models_context_mismatch_and_missing_tools_fail(self):
        for changes in ({"remote_model": "model"}, {"remote_host": "https://ollama.com"},
                        {"capabilities": ["completion"]}, {"parameters": "num_ctx 4096"},
                        {"parameters": f"num_ctx {runtime.CONTEXT_LENGTH}\nnum_ctx 4096\n"}):
            with self.subTest(changes=changes), self.assertRaises(runtime.LocalModelError):
                runtime._check_model_info({**model_info(), **changes})

    def test_api_rejects_redirects_and_hides_upstream_error(self):
        with self.assertRaises(runtime.LocalModelError):
            runtime._NoRedirect().redirect_request(None, None, 302, "", {}, "https://remote")
        for body in (b'{"error":"SECRET response"}', b'not JSON SECRET', b'[]'):
            with patch.object(runtime, "_opener", return_value=FakeOpener(body)):
                with self.assertRaises(runtime.LocalModelError) as error:
                    runtime._api("/api/show", {"model": runtime.MODEL})
            self.assertNotIn("SECRET", str(error.exception))

    def test_api_response_bound(self):
        with patch.object(runtime, "MAX_JSON_BYTES", 10), patch.object(runtime, "_opener", return_value=FakeOpener(b"x" * 11)):
            with self.assertRaisesRegex(runtime.LocalModelError, "size limit"):
                runtime._api("/api/tags")

    def test_server_requires_exact_process_listener_and_version(self):
        state = self.state()
        runtime._write_json(self.server_path, state)
        with patch.object(runtime, "process_identity", return_value=state["identity"]):
            self.assertTrue(runtime._same_process(state, self.root))
        with patch.object(runtime, "process_identity", return_value={**state["identity"], "started": "tomorrow"}):
            self.assertFalse(runtime._same_process(state, self.root))
        with patch.object(runtime, "_same_process", return_value=True), patch.object(runtime, "_owns_listener", return_value=False), patch.object(runtime, "_api") as api:
            with self.assertRaises(runtime.LocalModelError):
                runtime._require_server(self.root)
            api.assert_not_called()
        with patch.object(runtime, "_same_process", return_value=True), patch.object(runtime, "_owns_listener", return_value=True), patch.object(runtime, "_api", return_value={"version": "wrong"}):
            with self.assertRaises(runtime.LocalModelError):
                runtime._require_server(self.root)

    def test_occupied_port_does_not_adopt_or_spawn(self):
        with patch.object(runtime, "_port_available", return_value=False), patch.object(runtime.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(runtime.LocalModelError, "occupied"):
                runtime.serve(self.root)
        spawn.assert_not_called()

    def test_install_and_serve_reject_rosetta_and_non_mac_hosts_before_side_effects(self):
        destination = self.root / "not-created"
        for system, machine in (("Darwin", "x86_64"), ("Linux", "aarch64"),
                                ("Linux", "arm64"), ("Windows", "ARM64")):
            for operation in (runtime.install, runtime.serve):
                with self.subTest(system=system, machine=machine, operation=operation.__name__), patch.object(runtime.platform, "system", return_value=system), patch.object(runtime.platform, "machine", return_value=machine), patch.object(runtime, "_opener") as opener, patch.object(runtime.subprocess, "Popen") as spawn:
                    with self.assertRaisesRegex(runtime.LocalModelError, "native arm64 Python.*Rosetta"):
                        operation(destination)
                opener.assert_not_called()
                spawn.assert_not_called()
                self.assertFalse(destination.exists())

    def test_read_only_status_and_install_check_remain_portable(self):
        with patch.object(runtime, "_require_native_host", side_effect=AssertionError("read-only checks do not execute native code")), patch.object(runtime.platform, "system", return_value="Linux"):
            self.assertEqual(runtime.status(self.root)["status"], "stopped")
            # A missing receipt is diagnosed without a host-architecture gate.
            with self.assertRaisesRegex(runtime.LocalModelError, "not configured"):
                runtime._check_install(self.root)

    def test_port_probe_rejects_active_loopback_and_wildcard_listeners(self):
        for address in ("127.0.0.1", "0.0.0.0"):
            with self.subTest(address=address), socket.socket() as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind((address, 0))
                listener.listen()
                with patch.object(runtime, "PORT", listener.getsockname()[1]):
                    self.assertFalse(runtime._port_available())

    def test_port_probe_allows_restart_with_closed_connection_in_time_wait(self):
        with socket.socket() as listener, socket.socket() as client:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            address = listener.getsockname()
            client.settimeout(2)
            client.connect(address)
            accepted, _ = listener.accept()
            accepted.close()  # Server initiates close and retains TIME_WAIT.
            self.assertEqual(client.recv(1), b"")
        with socket.socket() as raw_probe:
            with self.assertRaises(OSError):
                raw_probe.bind(address)
        with patch.object(runtime, "PORT", address[1]):
            self.assertTrue(runtime._port_available())

    def test_alive_unready_child_does_not_spawn_duplicate(self):
        runtime._write_json(self.server_path, self.state())
        with patch.object(runtime, "_same_process", return_value=True), patch.object(runtime, "_require_server", side_effect=runtime.LocalModelError("not ready")), patch.object(runtime.subprocess, "Popen") as spawn:
            with self.assertRaises(runtime.LocalModelError):
                runtime.serve(self.root)
        spawn.assert_not_called()

    def test_serve_records_only_stabilized_child_identity(self):
        from unittest.mock import Mock
        child = Mock(pid=12345)
        child.poll.return_value = None
        expected = self.state()["identity"]
        unstable = {"command": "parent process", "started": "today"}
        with patch.object(runtime, "_port_available", return_value=True), patch.object(runtime, "_check_install"), patch.object(runtime.subprocess, "Popen", return_value=child) as spawn, patch.object(runtime, "process_identity", side_effect=[unstable, expected]), patch.object(runtime.time, "sleep"), patch.object(runtime, "_require_server"):
            result = runtime.serve(self.root)
        self.assertEqual(result["pid"], 12345)
        self.assertEqual(json.loads(self.server_path.read_text())["identity"], expected)
        arguments = spawn.call_args
        self.assertEqual(arguments.args[0], [str(runtime.binary_path(self.root)), "serve"])
        self.assertTrue(arguments.kwargs["start_new_session"])
        self.assertEqual(arguments.kwargs["env"]["OLLAMA_NO_CLOUD"], "1")
        child.terminate.assert_not_called()

    def test_temporary_serve_disables_automatic_cache_pruning(self):
        from unittest.mock import Mock
        child = Mock(pid=12345)
        child.poll.return_value = None
        with patch.object(runtime, "_port_available", return_value=True), \
                patch.object(runtime, "_check_install"), \
                patch.object(runtime.subprocess, "Popen", return_value=child) as spawn, \
                patch.object(runtime, "process_identity", return_value=self.state()["identity"]), \
                patch.object(runtime, "_require_server"):
            runtime.serve(self.root, preserve_cache=True)
        self.assertEqual(spawn.call_args.kwargs["env"]["OLLAMA_NOPRUNE"], "1")

    def test_failed_identity_terminates_only_the_owned_child_handle(self):
        from unittest.mock import Mock
        child = Mock(pid=12345)
        child.poll.return_value = 1
        with patch.object(runtime, "_port_available", return_value=True), patch.object(runtime, "_check_install"), patch.object(runtime.subprocess, "Popen", return_value=child), patch.object(runtime.os, "kill") as kill:
            with self.assertRaises(runtime.LocalModelError):
                runtime.serve(self.root)
        self.assertFalse(self.server_path.exists())
        child.terminate.assert_called_once_with()
        kill.assert_not_called()

    def test_failed_ownership_write_stops_started_child_and_hides_io_details(self):
        from unittest.mock import Mock
        child = Mock(pid=12345)
        child.poll.return_value = None
        with patch.object(runtime, "_port_available", return_value=True), patch.object(runtime, "_check_install"), patch.object(runtime.subprocess, "Popen", return_value=child), patch.object(runtime, "process_identity", return_value=self.state()["identity"]), patch.object(runtime, "_write_json", side_effect=OSError("SECRET disk failure")), patch.object(runtime.os, "kill") as kill:
            with self.assertRaisesRegex(runtime.LocalModelError, "Cannot persist local server ownership") as error:
                runtime.serve(self.root)
        child.terminate.assert_called_once_with()
        child.wait.assert_called_once_with(timeout=10)
        kill.assert_not_called()
        self.assertNotIn("SECRET", str(error.exception))
        self.assertFalse(self.server_path.exists())

    def test_failed_ownership_write_reports_incomplete_owned_child_cleanup(self):
        from unittest.mock import Mock
        child = Mock(pid=12345)
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired("SECRET command", 10)
        with patch.object(runtime, "_port_available", return_value=True), patch.object(runtime, "_check_install"), patch.object(runtime.subprocess, "Popen", return_value=child), patch.object(runtime, "process_identity", return_value=self.state()["identity"]), patch.object(runtime, "_write_json", side_effect=OSError("SECRET disk failure")), patch.object(runtime.os, "kill") as kill:
            with self.assertRaisesRegex(runtime.LocalModelError, "cleanup incomplete.*12345") as error:
                runtime.serve(self.root)
        child.terminate.assert_called_once_with()
        child.wait.assert_called_once_with(timeout=10)
        kill.assert_not_called()
        self.assertNotIn("SECRET", str(error.exception))

    def test_stale_process_is_not_signalled_and_record_removed(self):
        runtime._write_json(self.server_path, self.state())
        with patch.object(runtime, "_same_process", return_value=False), patch.object(runtime.os, "kill") as kill:
            self.assertEqual(runtime.stop(self.root), {"status": "stopped", "signalled": False})
        kill.assert_not_called()
        self.assertFalse(self.server_path.exists())

    def test_verified_process_only_receives_sigterm(self):
        runtime._write_json(self.server_path, self.state())
        with patch.object(runtime, "_same_process", side_effect=[True, True, False]), patch.object(runtime.os, "kill") as kill:
            self.assertEqual(runtime.stop(self.root), {"status": "stopped", "signalled": True})
        kill.assert_called_once_with(12345, signal.SIGTERM)

    def test_expected_stop_refuses_replaced_ownership_without_mutation(self):
        old = self.state()
        replacement = {**old, "pid": 54321}
        runtime._write_json(self.server_path, replacement)
        with patch.object(runtime.os, "kill") as kill:
            with self.assertRaisesRegex(runtime.LocalModelError, "ownership changed"):
                runtime.stop(self.root, expected_state=old)
        kill.assert_not_called()
        self.assertEqual(json.loads(self.server_path.read_text()), replacement)

    def test_explicit_download_checks_digest_and_creates_bounded_alias(self):
        opener = FakeOpener(b'{"status":"pulling manifest"}\n{"status":"success"}\n')
        calls = []
        def api(path, payload=None, **kwargs):
            calls.append((path, payload))
            if path == "/api/create":
                return {"status": "success"}
            if path == "/api/show":
                return model_info()
            raise AssertionError(path)
        with patch.object(runtime, "_require_server"), patch.object(runtime.shutil, "disk_usage", return_value=type("Disk", (), {"free": 99 * 1024**3})()), patch.object(runtime, "_opener", return_value=opener), patch.object(runtime, "_tag_digest", side_effect=[runtime.SOURCE_DIGEST, "a" * 64]), patch.object(runtime, "_api", side_effect=api):
            runtime.download_model(self.root)
        self.assertEqual(runtime.load_config(self.root), config())
        request = opener.requests[0][0]
        self.assertEqual(request.full_url, runtime.BASE_URL + "/api/pull")
        self.assertEqual(json.loads(request.data), {"model": runtime.SOURCE_MODEL, "stream": True})
        self.assertIn(("/api/create", {"model": runtime.MODEL, "from": runtime.SOURCE_MODEL,
                       "parameters": {"num_ctx": runtime.CONTEXT_LENGTH}, "stream": False}), calls)

    def test_repeat_download_with_verified_assets_never_contacts_registry_or_creates(self):
        self.save_config()
        with patch.object(runtime, "_require_server"), patch.object(runtime, "verify_config", return_value={**config(), "verified_at": "now"}) as verify, patch.object(runtime, "_opener") as opener, patch.object(runtime.shutil, "disk_usage") as disk, patch.object(runtime, "_api") as api:
            result = runtime.download_model(self.root)
        self.assertFalse(result["changed"])
        self.assertNotIn("verified_at", result)
        verify.assert_called_once_with(self.root)
        opener.assert_not_called()
        api.assert_not_called()
        disk.assert_not_called()

    def test_wrong_download_digest_does_not_publish_configuration(self):
        opener = FakeOpener(b'{"status":"success"}\n')
        with patch.object(runtime, "_require_server"), patch.object(runtime.shutil, "disk_usage", return_value=type("Disk", (), {"free": 99 * 1024**3})()), patch.object(runtime, "_opener", return_value=opener), patch.object(runtime, "_tag_digest", return_value="b" * 64), patch.object(runtime, "_api") as api:
            with self.assertRaisesRegex(runtime.LocalModelError, "source digest"):
                runtime.download_model(self.root)
        api.assert_not_called()
        self.assertFalse(self.config_path.exists())

    def test_pull_errors_preserve_existing_configuration(self):
        self.save_config()
        original = self.config_path.read_bytes()
        for body in (b'{"error":"SECRET upstream failure"}\n', b'{broken SECRET json}\n', b''):
            with self.subTest(body=body), patch.object(runtime, "_require_server"), patch.object(runtime, "verify_config", side_effect=runtime.LocalModelError("Missing local weights")), patch.object(runtime.shutil, "disk_usage", return_value=type("Disk", (), {"free": 99 * 1024**3})()), patch.object(runtime, "_opener", return_value=FakeOpener(body)), patch.object(runtime, "_api") as api:
                with self.assertRaises(runtime.LocalModelError) as error:
                    runtime.download_model(self.root)
            self.assertNotIn("SECRET", str(error.exception))
            self.assertEqual(self.config_path.read_bytes(), original)
            api.assert_not_called()

    def test_low_disk_refuses_download_before_request(self):
        with patch.object(runtime, "_require_server"), patch.object(runtime.shutil, "disk_usage", return_value=type("Disk", (), {"free": 1})()), patch.object(runtime, "_opener") as opener:
            with self.assertRaisesRegex(runtime.LocalModelError, "24 GiB"):
                runtime.download_model(self.root)
        opener.assert_not_called()

    def test_progress_is_numeric_and_rate_limited_with_stalled_stream_heartbeat(self):
        clock = [0]
        output = io.StringIO()
        progress = runtime._DownloadProgress(clock=lambda: clock[0], stream=output)
        progress.update({"total": 4 * 1024**3, "completed": 1024**3, "status": "SECRET"})
        self.assertIn("1.00 / 4.00 GiB (25.0%)", output.getvalue())
        for clock[0] in range(1, 30):
            progress.update({"total": 4 * 1024**3, "completed": 2 * 1024**3})
            progress.heartbeat()
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        clock[0] = 30
        progress.heartbeat()
        self.assertIn("2.00 / 4.00 GiB (50.0%); elapsed 0m 30s", output.getvalue())
        clock[0] = 60
        progress.heartbeat()  # No further upstream events: still reports.
        self.assertEqual(len(output.getvalue().splitlines()), 3)
        self.assertNotIn("SECRET", output.getvalue())
        self.assertEqual(runtime.DOWNLOAD_TIMEOUT_SECONDS, 4 * 3600)

    def test_progress_before_metadata_and_malformed_counts_stay_safe(self):
        clock = [0]
        output = io.StringIO()
        progress = runtime._DownloadProgress(clock=lambda: clock[0], stream=output)
        for event in ({"total": True, "completed": 1}, {"total": 1, "completed": 2},
                      {"total": "SECRET", "completed": 1}):
            progress.update(event)
        clock[0] = 30
        progress.heartbeat()
        self.assertIn("waiting for progress", output.getvalue())
        self.assertNotIn("SECRET", output.getvalue())

    def test_same_layer_progress_rollback_is_reported_once_per_heartbeat(self):
        clock = [0]
        output = io.StringIO()
        progress = runtime._DownloadProgress(clock=lambda: clock[0], stream=output)
        event = {"digest": "sha256:" + "a" * 64, "total": 4 * 1024**3, "status": "SECRET"}
        progress.update({**event, "completed": 3 * 1024**3})
        clock[0] = 5
        progress.update({**event, "completed": 5 * 1024**3 // 2})
        progress.update({**event, "completed": 2 * 1024**3})
        self.assertNotIn("retrying", output.getvalue())
        clock[0] = 30
        progress.heartbeat()
        self.assertIn("reported completed-byte count decreased for the same layer", output.getvalue())
        self.assertIn("Final integrity verification is still pending", output.getvalue())
        self.assertIn("2.00 / 4.00 GiB (50.0%); elapsed 0m 30s", output.getvalue())
        clock[0] = 60
        progress.heartbeat()
        self.assertEqual(output.getvalue().count("Ollama is retrying data"), 1)
        self.assertNotIn("SECRET", output.getvalue())

    def test_new_or_unidentified_layer_does_not_report_a_retry(self):
        for first, second in (("a" * 64, "b" * 64), ("a" * 64, None),
                              (None, None), ("SECRET", "SECRET")):
            with self.subTest(first=first, second=second):
                clock = [0]
                output = io.StringIO()
                progress = runtime._DownloadProgress(clock=lambda: clock[0], stream=output)
                progress.update({"digest": first, "total": 100, "completed": 90})
                progress.update({"digest": second, "total": 100, "completed": 10})
                clock[0] = 30
                progress.heartbeat()
                self.assertNotIn("retrying", output.getvalue())
                self.assertNotIn("SECRET", output.getvalue())

    def test_progress_thread_stops_on_context_exit(self):
        progress = runtime._DownloadProgress(stream=io.StringIO())
        with progress:
            self.assertTrue(progress.thread.is_alive())
        self.assertFalse(progress.thread.is_alive())

    def test_download_survives_old_one_hour_cutoff_but_stops_after_four_hours(self):
        def api(path, payload=None, **kwargs):
            return {"status": "success"} if path == "/api/create" else model_info()
        for elapsed, allowed in ((3601, True), (4 * 3600 + 1, False)):
            with self.subTest(elapsed=elapsed), ExitStack() as stack:
                self.config_path.unlink(missing_ok=True)
                stack.enter_context(patch.object(runtime, "_require_server"))
                stack.enter_context(patch.object(runtime.shutil, "disk_usage", return_value=type("Disk", (), {"free": 99 * 1024**3})()))
                stack.enter_context(patch.object(runtime, "_opener", return_value=FakeOpener(b'{"status":"success"}\n')))
                stack.enter_context(patch.object(runtime, "_tag_digest", side_effect=[runtime.SOURCE_DIGEST, "a" * 64]))
                stack.enter_context(patch.object(runtime, "_api", side_effect=api))
                stack.enter_context(patch.object(runtime, "_DownloadProgress"))
                stack.enter_context(patch.object(runtime.time, "monotonic", side_effect=[0, elapsed]))
                if allowed:
                    self.assertTrue(runtime.download_model(self.root)["changed"])
                else:
                    with self.assertRaisesRegex(runtime.LocalModelError, "time or response limit"):
                        runtime.download_model(self.root)
                    self.assertFalse(self.config_path.exists())

    def archive(self, *, unsafe=False):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as package:
            for name in ("ollama", "llama-server"):
                info = tarfile.TarInfo("../escape" if unsafe else name)
                info.mode = 0o755
                content = self.macho()
                info.size = len(content)
                package.addfile(info, io.BytesIO(content))
        return data.getvalue()

    @staticmethod
    def macho(cpu=0x0100000C):
        return b"\xcf\xfa\xed\xfe" + struct.pack("<I", cpu) + bytes(24)

    def test_native_and_universal_macho_slices_are_checked(self):
        executable = self.root / "executable"
        executable.write_bytes(self.macho())
        self.assertEqual(runtime._macho_architectures(executable), ["arm64"])
        table = b"\xca\xfe\xba\xbe" + struct.pack(">I", 2)
        table += struct.pack(">IIIII", 0x01000007, 3, 48, 32, 0)
        table += struct.pack(">IIIII", 0x0100000C, 0, 80, 32, 0)
        universal = table + self.macho(0x01000007) + self.macho()
        executable.write_bytes(universal)
        self.assertEqual(runtime._macho_architectures(executable), ["arm64", "x86_64"])
        for broken in (universal[:-1], table + self.macho(0x01000007) * 2, b"not a MachO" * 4):
            executable.write_bytes(broken)
            with self.assertRaises(runtime.LocalModelError):
                runtime._macho_architectures(executable)

    def test_inference_runner_must_have_arm64_too(self):
        (self.root / "ollama").write_bytes(self.macho())
        (self.root / "llama-server").write_bytes(self.macho(0x01000007))
        with self.assertRaisesRegex(runtime.LocalModelError, "both include native arm64"):
            runtime._architecture_metadata(self.root)
        (self.root / "llama-server").write_bytes(self.macho())
        metadata = runtime._architecture_metadata(self.root)
        self.assertTrue(metadata["native_arm64"])
        self.assertFalse(metadata["active_gpu_verified"])

    def test_install_checks_archive_and_receipt_then_detects_changed_binary(self):
        data = self.archive()
        with ExitStack() as stack:
            stack.enter_context(patch.object(runtime.platform, "system", return_value="Darwin"))
            stack.enter_context(patch.object(runtime.platform, "machine", return_value="arm64"))
            stack.enter_context(patch.object(runtime, "ARCHIVE_BYTES", len(data)))
            stack.enter_context(patch.object(runtime, "ARCHIVE_SHA256", hashlib.sha256(data).hexdigest()))
            stack.enter_context(patch.object(runtime, "_opener", return_value=FakeOpener(data)))
            self.assertTrue(runtime.install(self.root)["changed"])
            self.assertFalse(runtime.install(self.root)["changed"])
            runtime.binary_path(self.root).write_text("changed")
            with self.assertRaisesRegex(runtime.LocalModelError, "files changed"):
                runtime.install(self.root)

    def test_wrong_archive_checksum_never_extracts_or_publishes_installation(self):
        data = self.archive()
        with patch.object(runtime.platform, "system", return_value="Darwin"), patch.object(runtime.platform, "machine", return_value="arm64"), patch.object(runtime, "ARCHIVE_BYTES", len(data)), patch.object(runtime, "ARCHIVE_SHA256", "f" * 64), patch.object(runtime, "_opener", return_value=FakeOpener(data)), patch.object(runtime, "_extract_archive") as extract:
            with self.assertRaisesRegex(runtime.LocalModelError, "checksum or size mismatch"):
                runtime.install(self.root)
        extract.assert_not_called()
        self.assertFalse(runtime.install_dir(self.root).exists())

    def test_archive_traversal_rejected(self):
        archive = self.root / "unsafe.tgz"
        archive.write_bytes(self.archive(unsafe=True))
        with self.assertRaisesRegex(runtime.LocalModelError, "Unsafe path"):
            runtime._extract_archive(archive, self.root / "extract")
        self.assertFalse((self.root / "escape").exists())

    def test_archive_escaping_symlink_rejected(self):
        archive = self.root / "unsafe.tgz"
        with tarfile.open(archive, mode="w:gz") as package:
            info = tarfile.TarInfo("badlink")
            info.type = tarfile.SYMTYPE
            info.linkname = "/tmp/outside"
            package.addfile(info)
        with self.assertRaises(runtime.LocalModelError):
            runtime._extract_archive(archive, self.root / "extract")

    def test_concurrent_lifecycle_refused(self):
        with runtime._lock(self.root):
            with self.assertRaisesRegex(runtime.LocalModelError, "in progress"), runtime._lock(self.root):
                self.fail("second lifecycle lock must not be acquired")

    def test_status_does_not_create_runtime_directories(self):
        empty = self.root / "empty"
        self.assertEqual(runtime.status(empty)["status"], "stopped")
        self.assertFalse(empty.exists())


if __name__ == "__main__":
    unittest.main()
