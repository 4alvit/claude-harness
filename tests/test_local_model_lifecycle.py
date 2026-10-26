"""Optional-model orchestration preserves unrelated state and retry evidence."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import local_model_lifecycle as lifecycle
import local_model_runtime as runtime


def config():
    return {"schema_version": 1, "provider": "ollama", "base_url": runtime.BASE_URL,
            "model": runtime.MODEL, "source_model": runtime.SOURCE_MODEL,
            "source_digest": runtime.SOURCE_DIGEST, "model_digest": "a" * 64,
            "context_length": runtime.CONTEXT_LENGTH,
            "max_completion_tokens": runtime.MAX_COMPLETION_TOKENS,
            "ollama_version": runtime.VERSION, "archive_url": runtime.ARCHIVE_URL,
            "archive_sha256": runtime.ARCHIVE_SHA256}


class LocalModelLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        runtime._private_dirs(self.root)
        self.config_path = runtime.state_dir(self.root) / "config.json"
        self.server_path = runtime.state_dir(self.root) / "server.json"
        runtime._write_json(self.config_path, config())
        self.original_config = self.config_path.read_bytes()
        self.owner = {"pid": 12345, "identity": {"command": "private ollama serve", "started": "first"},
                      "base_url": runtime.BASE_URL}
        runtime._write_json(self.server_path, self.owner)
        self.running = True
        self.inventory = {runtime.MODEL: config()["model_digest"],
                          runtime.SOURCE_MODEL: runtime.SOURCE_DIGEST,
                          "unrelated/model:latest": "b" * 64}
        self.api_calls = []
        self.preserved = {}
        for name in (".vendor/ollama/keep", ".fcc/.env", ".state/local-model/server.log",
                     ".state/local-model/models/unrelated-partial", "runs/existing/evidence.json"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"preserve this existing data\n")
            self.preserved[path] = path.read_bytes()
        self.enterContext(patch.object(runtime, "_same_process", side_effect=self.same_process))
        self.enterContext(patch.object(runtime, "_require_server", side_effect=self.require_server))
        self.serve = self.enterContext(patch.object(runtime, "serve", side_effect=self.start_server))
        self.stop = self.enterContext(patch.object(runtime, "stop", side_effect=self.stop_server))
        self.api = self.enterContext(patch.object(runtime, "_api", side_effect=self.request))

    def same_process(self, state, root):
        self.assertEqual(root, self.root)
        return self.running and state == self.owner

    def require_server(self, root):
        self.assertEqual(root, self.root)
        if not self.running:
            raise runtime.LocalModelError("owned server unavailable")
        return deepcopy(self.owner)

    def start_server(self, root, *, preserve_cache=False):
        self.assertEqual(root, self.root)
        started = not self.running
        self.running = True
        runtime._write_json(self.server_path, self.owner)
        return {"status": "running", "pid": self.owner["pid"], "started": started}

    def stop_server(self, root, *, expected_state=None):
        self.assertEqual(root, self.root)
        if expected_state != self.owner:
            raise runtime.LocalModelError("server identity replaced; no signal sent")
        self.running = False
        self.server_path.unlink(missing_ok=True)
        return {"status": "stopped", "signalled": True}

    def request(self, path, payload=None, **kwargs):
        self.api_calls.append((path, deepcopy(payload), dict(kwargs)))
        if path == "/api/tags":
            return {"models": [{"name": name, "digest": digest}
                               for name, digest in self.inventory.items()]}
        self.assertIn(payload["model"], (runtime.MODEL, runtime.SOURCE_MODEL,
                                         runtime.IMPORTED_MODEL, runtime.IMPORTED_SOURCE_MODEL))
        if path == "/api/show":
            return {"capabilities": ["completion", "tools"]}
        if path == "/api/generate":
            self.assertEqual(payload, {"model": payload["model"], "keep_alive": 0, "stream": False})
            return {"done": True, "done_reason": "unload"}
        if path == "/api/delete":
            self.assertEqual(kwargs.get("method"), "DELETE")
            del self.inventory[payload["model"]]
            return {}
        self.fail(f"Unexpected API request: {path}")

    def mutation_calls(self):
        return [(path, payload["model"]) for path, payload, _ in self.api_calls
                if path in ("/api/generate", "/api/delete")]

    def assert_preserved(self):
        for path, content in self.preserved.items():
            self.assertEqual(path.read_bytes(), content, str(path))
        self.assertEqual(self.inventory["unrelated/model:latest"], "b" * 64)

    def test_install_orders_explicit_provisioning_and_combines_changes(self):
        for binary_changed, model_changed in ((False, False), (True, False), (False, True)):
            events = []
            with self.subTest(binary=binary_changed, model=model_changed), \
                    patch.object(runtime, "install", side_effect=lambda root: events.append(("install", root)) or {"changed": binary_changed}), \
                    patch.object(runtime, "serve", side_effect=lambda root: events.append(("serve", root)) or {}), \
                    patch.object(runtime, "download_model", side_effect=lambda root: events.append(("download", root)) or {"status": "configured", "changed": model_changed}):
                result = lifecycle.install(self.root)
            self.assertEqual(events, [(name, self.root) for name in ("install", "serve", "download")])
            self.assertEqual(result["operation"], "install")
            self.assertEqual(result["changed"], binary_changed or model_changed)

    def test_install_failure_does_not_continue_to_download(self):
        with patch.object(runtime, "install", side_effect=runtime.LocalModelError("bad archive")), \
                patch.object(runtime, "download_model") as download:
            with self.assertRaises(runtime.LocalModelError):
                lifecycle.install(self.root)
        self.serve.assert_not_called()
        download.assert_not_called()

    def test_start_validates_saved_config_before_start_and_never_downloads(self):
        events = []
        load = runtime.load_config
        with patch.object(runtime, "load_config", side_effect=lambda root: events.append("config") or load(root)), \
                patch.object(runtime, "serve", side_effect=lambda root: events.append("serve") or {}), \
                patch.object(runtime, "verify_config", side_effect=lambda root: events.append("verify") or config()), \
                patch.object(runtime, "install") as install, patch.object(runtime, "download_model") as download:
            result = lifecycle.start(self.root)
        self.assertEqual(events, ["config", "serve", "verify"])
        self.assertEqual(result["status"], "running")
        install.assert_not_called()
        download.assert_not_called()
        self.config_path.unlink()
        with self.assertRaises(runtime.LocalModelError):
            lifecycle.start(self.root)
        self.serve.assert_not_called()

    def test_unconfigured_uninstall_has_no_server_or_inventory_side_effects(self):
        self.config_path.unlink()
        result = lifecycle.uninstall(self.root)
        self.assertEqual(result["status"], "not_configured")
        self.assertFalse(result["changed"])
        self.assertEqual(result["removed"], [])
        self.serve.assert_not_called()
        self.stop.assert_not_called()
        self.api.assert_not_called()
        self.assert_preserved()

    def test_invalid_saved_configuration_fails_before_server_access(self):
        self.config_path.write_text('{"model":"unrelated/model:latest"}')
        with self.assertRaises(runtime.LocalModelError):
            lifecycle.uninstall(self.root)
        self.serve.assert_not_called()
        self.stop.assert_not_called()
        self.api.assert_not_called()
        self.assertTrue(self.config_path.exists())

    def test_running_uninstall_only_unloads_and_deletes_two_exact_tags(self):
        before = self.server_path.read_bytes()
        similar = {"harness-qwen3-coder:latest": "c" * 64, "qwen3-coder:30b-copy": "d" * 64}
        self.inventory.update(similar)
        result = lifecycle.uninstall(self.root)
        self.assertEqual(result["removed"], [runtime.MODEL, runtime.SOURCE_MODEL])
        self.assertEqual(self.mutation_calls(), [(action, model)
            for model in (runtime.MODEL, runtime.SOURCE_MODEL)
            for action in ("/api/generate", "/api/delete")])
        self.assertFalse(self.config_path.exists())
        self.assertEqual(self.server_path.read_bytes(), before)
        self.assertTrue(self.running)
        self.assertTrue(result["runtime_retained"])
        self.serve.assert_not_called()
        self.stop.assert_not_called()
        self.assertTrue(similar.items() <= self.inventory.items())
        self.assert_preserved()

    def test_temporary_uninstall_server_restores_stopped_state(self):
        self.running = False
        self.server_path.unlink()
        lifecycle.uninstall(self.root)
        self.serve.assert_called_once_with(self.root, preserve_cache=True)
        self.stop.assert_called_once_with(self.root, expected_state=self.owner)
        self.assertFalse(self.running)
        self.assertFalse(self.config_path.exists())
        self.assert_preserved()

    def test_imported_uninstall_keeps_legacy_rollback_models(self):
        active = {**config(), "schema_version": 2, "model": runtime.IMPORTED_MODEL,
                  "source_model": runtime.IMPORTED_SOURCE_MODEL, "source_digest": "b" * 64,
                  "source_kind": "local_gguf", "gguf_sha256": runtime.IMPORTED_GGUF_SHA256,
                  "gguf_bytes": runtime.IMPORTED_GGUF_BYTES}
        runtime._write_json(self.config_path, active)
        self.inventory.update({active["model"]: active["model_digest"],
                               active["source_model"]: active["source_digest"]})
        result = lifecycle.uninstall(self.root)
        self.assertEqual(result["removed"], [runtime.IMPORTED_MODEL, runtime.IMPORTED_SOURCE_MODEL])
        self.assertEqual(self.inventory[runtime.MODEL], config()["model_digest"])
        self.assertEqual(self.inventory[runtime.SOURCE_MODEL], runtime.SOURCE_DIGEST)
        self.assert_preserved()

    def test_both_digests_are_checked_before_first_unload(self):
        for target in (runtime.MODEL, runtime.SOURCE_MODEL):
            with self.subTest(target=target):
                old = self.inventory[target]
                self.inventory[target] = "c" * 64
                with self.assertRaises(runtime.LocalModelError):
                    lifecycle.uninstall(self.root)
                self.inventory[target] = old
                self.assertEqual(self.mutation_calls(), [])
                self.assertEqual(self.config_path.read_bytes(), self.original_config)

    def test_ambiguous_or_invalid_inventory_never_mutates_models(self):
        row = {"name": runtime.MODEL, "digest": config()["model_digest"]}
        for rows in (None, {}, [row, row], [{**row, "digest": "bad"}], [False]):
            with self.subTest(rows=rows), patch.object(runtime, "_api", return_value={"models": rows}) as api:
                with self.assertRaises(runtime.LocalModelError):
                    lifecycle.uninstall(self.root)
                self.assertTrue(all(call.args[0] == "/api/tags" for call in api.call_args_list))
                self.assertEqual(self.config_path.read_bytes(), self.original_config)

    def test_partial_delete_failure_keeps_config_and_retry_skips_absent_tag(self):
        def fail_second(path, payload=None, **kwargs):
            if path == "/api/delete" and payload["model"] == runtime.SOURCE_MODEL:
                raise runtime.LocalModelError("synthetic transport failure")
            return self.request(path, payload, **kwargs)
        with patch.object(runtime, "_api", side_effect=fail_second):
            with self.assertRaises(runtime.LocalModelError):
                lifecycle.uninstall(self.root)
        self.assertNotIn(runtime.MODEL, self.inventory)
        self.assertIn(runtime.SOURCE_MODEL, self.inventory)
        self.assertEqual(self.config_path.read_bytes(), self.original_config)
        self.api_calls.clear()
        result = lifecycle.uninstall(self.root)
        self.assertEqual(result["removed"], [runtime.SOURCE_MODEL])
        self.assertEqual(self.mutation_calls(), [(action, runtime.SOURCE_MODEL)
            for action in ("/api/generate", "/api/delete")])
        self.assert_preserved()

    def test_lost_delete_ack_is_confirmed_by_inventory(self):
        def lost_ack(path, payload=None, **kwargs):
            result = self.request(path, payload, **kwargs)
            if path == "/api/delete":
                raise runtime.LocalModelError("response lost after deletion")
            return result
        with patch.object(runtime, "_api", side_effect=lost_ack):
            self.assertEqual(lifecycle.uninstall(self.root)["status"], "uninstalled")
        self.assertFalse(self.config_path.exists())

    def test_unconfirmed_unload_and_unconfirmed_delete_keep_configuration(self):
        for failing_path in ("/api/generate", "/api/delete"):
            def unconfirmed(path, payload=None, **kwargs):
                if path == failing_path:
                    return {}
                return self.request(path, payload, **kwargs)
            with self.subTest(path=failing_path), patch.object(runtime, "_api", side_effect=unconfirmed):
                with self.assertRaises(runtime.LocalModelError):
                    lifecycle.uninstall(self.root)
            self.assertEqual(self.config_path.read_bytes(), self.original_config)
            self.assertIn(runtime.MODEL, self.inventory)

    def test_disappeared_targets_allow_completion_without_extra_mutations(self):
        del self.inventory[runtime.MODEL]
        del self.inventory[runtime.SOURCE_MODEL]
        result = lifecycle.uninstall(self.root)
        self.assertEqual(result["removed"], [])
        self.assertEqual(self.mutation_calls(), [])
        self.assertFalse(self.config_path.exists())
        self.assert_preserved()

    def test_replaced_owner_blocks_mutations_and_preserves_config(self):
        def replace_owner(path, payload=None, **kwargs):
            result = self.request(path, payload, **kwargs)
            if path == "/api/tags":
                self.owner = {**self.owner, "pid": 54321}
                runtime._write_json(self.server_path, self.owner)
            return result
        with patch.object(runtime, "_api", side_effect=replace_owner):
            with self.assertRaises(runtime.LocalModelError):
                lifecycle.uninstall(self.root)
        self.assertEqual(self.mutation_calls(), [])
        self.assertEqual(self.config_path.read_bytes(), self.original_config)
        self.stop.assert_not_called()

    def test_foreign_listener_prevents_start_without_api_or_cleanup(self):
        self.running = False
        self.serve.side_effect = runtime.LocalModelError("foreign listener; not owned")
        with self.assertRaises(runtime.LocalModelError):
            lifecycle.uninstall(self.root)
        self.api.assert_not_called()
        self.stop.assert_not_called()
        self.assertEqual(self.config_path.read_bytes(), self.original_config)

    def test_failed_start_does_not_adopt_unchanged_prior_record(self):
        self.serve.side_effect = runtime.LocalModelError("prior server not ready")
        with patch.object(runtime, "_same_process", side_effect=[False, True]):
            with self.assertRaises(runtime.LocalModelError):
                lifecycle.uninstall(self.root)
        self.stop.assert_not_called()
        self.api.assert_not_called()
        self.assertEqual(self.config_path.read_bytes(), self.original_config)

    def test_failed_start_cleans_up_new_owned_process_and_retains_config(self):
        self.running = False
        self.server_path.unlink()
        def start_then_fail(root, *, preserve_cache):
            self.start_server(root, preserve_cache=preserve_cache)
            raise runtime.LocalModelError("owned server not ready yet")
        self.serve.side_effect = start_then_fail
        with self.assertRaises(runtime.LocalModelError):
            lifecycle.uninstall(self.root)
        self.stop.assert_called_once_with(self.root, expected_state=self.owner)
        self.api.assert_not_called()
        self.assertFalse(self.running)
        self.assertEqual(self.config_path.read_bytes(), self.original_config)

    def test_changed_config_is_not_unlinked(self):
        changed = {**config(), "model_digest": "d" * 64}
        def concurrent_change(path, payload=None, **kwargs):
            result = self.request(path, payload, **kwargs)
            if path == "/api/delete" and payload["model"] == runtime.SOURCE_MODEL:
                runtime._write_json(self.config_path, changed)
            return result
        with patch.object(runtime, "_api", side_effect=concurrent_change):
            with self.assertRaises(runtime.LocalModelError):
                lifecycle.uninstall(self.root)
        self.assertEqual(runtime.load_config(self.root), changed)

    def test_temporary_cleanup_failure_retains_config_for_retry(self):
        self.running = False
        self.server_path.unlink()
        self.stop.side_effect = runtime.LocalModelError("replacement must not be stopped")
        with self.assertRaises(runtime.LocalModelError):
            lifecycle.uninstall(self.root)
        self.assertEqual(self.config_path.read_bytes(), self.original_config)
        self.assert_preserved()

    def test_server_reused_during_start_race_is_never_stopped(self):
        # The initial process check races with a previously started server
        # becoming available. serve() reports reuse, not ownership creation.
        with patch.object(runtime, "_same_process", side_effect=[False, True]), \
                patch.object(runtime, "serve", return_value={"started": False, "pid": self.owner["pid"]}):
            lifecycle.uninstall(self.root)
        self.stop.assert_not_called()
        self.assertTrue(self.running)

    def test_replacement_between_serve_return_and_capture_is_not_adopted(self):
        self.running = False
        self.server_path.unlink()
        def start_then_replace(root, *, preserve_cache):
            result = self.start_server(root, preserve_cache=preserve_cache)
            self.owner = {**self.owner, "pid": 54321}
            runtime._write_json(self.server_path, self.owner)
            return result  # started pid=12345; the new record is not that child.
        self.serve.side_effect = start_then_replace
        with self.assertRaises(runtime.LocalModelError):
            lifecycle.uninstall(self.root)
        self.stop.assert_not_called()
        self.api.assert_not_called()
        self.assertEqual(self.config_path.read_bytes(), self.original_config)
        self.assertEqual(runtime._read_json(self.server_path)["pid"], 54321)

    def test_cli_dispatches_lifecycle_and_low_level_setup_separately(self):
        for action in ("install", "start", "uninstall"):
            with self.subTest(action=action), patch.object(runtime, "ROOT", self.root), \
                    patch.object(lifecycle, action, return_value={"operation": action}) as operation, \
                    patch.object(runtime.os, "umask"), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(runtime.main([action]), 0)
                self.assertEqual(json.loads(output.getvalue()), {"operation": action})
                operation.assert_called_once_with()
        with patch.object(runtime, "ROOT", self.root), \
                patch.object(runtime, "install", return_value={"status": "installed"}) as install, \
                patch.object(lifecycle, "install") as lifecycle_install, \
                patch.object(runtime.os, "umask"), redirect_stdout(io.StringIO()):
            self.assertEqual(runtime.main(["install"], setup=True), 0)
            install.assert_called_once_with()
            lifecycle_install.assert_not_called()

    def test_cli_refuses_a_second_mutation_while_lifecycle_lock_is_held(self):
        with runtime._lock(self.root), patch.object(runtime, "ROOT", self.root), \
                patch.object(lifecycle, "uninstall") as uninstall, \
                patch.object(runtime.os, "umask"), redirect_stderr(io.StringIO()) as error:
            self.assertEqual(runtime.main(["uninstall"]), 2)
        uninstall.assert_not_called()
        self.assertIn("in progress", error.getvalue())
        self.assertEqual(self.config_path.read_bytes(), self.original_config)


if __name__ == "__main__":
    unittest.main()
