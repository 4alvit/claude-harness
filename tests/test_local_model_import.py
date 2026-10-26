"""Pinned local imports preserve active state until weights and metadata agree."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import local_model_import as importer
import local_model_runtime as runtime


def legacy_config():
    return {"schema_version": 1, "provider": "ollama", "base_url": runtime.BASE_URL,
            "model": runtime.MODEL, "source_model": runtime.SOURCE_MODEL,
            "source_digest": runtime.SOURCE_DIGEST, "model_digest": "a" * 64,
            "context_length": runtime.CONTEXT_LENGTH,
            "max_completion_tokens": runtime.MAX_COMPLETION_TOKENS,
            "ollama_version": runtime.VERSION, "archive_url": runtime.ARCHIVE_URL,
            "archive_sha256": runtime.ARCHIVE_SHA256}


def gguf():
    def string(text):
        raw = text.encode()
        return struct.pack("<Q", len(raw)) + raw
    entries = [("general.architecture", 8, string("qwen35")),
               ("general.file_type", 4, struct.pack("<I", 15)),
               ("qwen35.context_length", 4, struct.pack("<I", 262144)),
               ("tokenizer.chat_template", 8, string("fixture tools tool_calls"))]
    return b"GGUF" + struct.pack("<IQQ", 3, 1, len(entries)) + b"".join(
        string(key) + struct.pack("<I", kind) + value for key, kind, value in entries)


def imported_config():
    value = legacy_config()
    value.update(schema_version=2, model=runtime.IMPORTED_MODEL,
                 source_model=runtime.IMPORTED_SOURCE_MODEL, source_digest="b" * 64,
                 source_kind="local_gguf", gguf_sha256=runtime.IMPORTED_GGUF_SHA256,
                 gguf_bytes=runtime.IMPORTED_GGUF_BYTES)
    return value


class LocalModelImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        runtime._private_dirs(self.root)
        self.source = self.root / "download.gguf"
        self.source.write_bytes(gguf())
        self.enterContext(patch.object(runtime, "IMPORTED_GGUF_BYTES", self.source.stat().st_size))
        self.enterContext(patch.object(runtime, "IMPORTED_GGUF_SHA256", hashlib.sha256(gguf()).hexdigest()))
        self.enterContext(patch.object(runtime, "IMPORTED_TEMPLATE_SHA256", hashlib.sha256(b"fixture tools tool_calls").hexdigest()))
        self.enterContext(patch.object(runtime, "_require_native_host"))
        self.owner = self.enterContext(patch.object(runtime, "_require_server", return_value={"pid": 11}))
        self.enterContext(patch.object(importer._Progress, "report"))
        self.clone = self.enterContext(patch.object(importer, "_clone_file", side_effect=shutil.copyfile))
        self.config_path = runtime.state_dir(self.root) / "config.json"
        runtime._write_json(self.config_path, legacy_config())
        self.previous_path = runtime.state_dir(self.root) / "previous-config.json"
        self.inventory = {runtime.MODEL: legacy_config()["model_digest"], runtime.SOURCE_MODEL: runtime.SOURCE_DIGEST}
        self.requests = []
        self.api = self.enterContext(patch.object(runtime, "_api", side_effect=self.request))

    def manifest(self, name, *, wrong_blob=False):
        body = json.dumps({"schemaVersion": 2, "layers": [{
            "mediaType": "application/vnd.ollama.image.model",
            "digest": "sha256:" + ("f" * 64 if wrong_blob else runtime.IMPORTED_GGUF_SHA256),
            "size": runtime.IMPORTED_GGUF_BYTES}]}).encode()
        return self.bind_manifest(name, body)

    def bind_manifest(self, name, body):
        model, tag = name.split(":")
        folder = runtime.state_dir(self.root) / "models"
        tag_path = folder / "manifests-v2/ollama.com/library" / model / tag
        tag_path.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(body).hexdigest()
        path = folder / "blobs" / ("sha256-" + digest)
        path.write_bytes(body)
        tag_path.unlink(missing_ok=True)
        tag_path.symlink_to("../../../../blobs/sha256-" + digest)
        self.inventory[name] = digest
        return path

    def request(self, path, payload=None, **kwargs):
        self.requests.append((path, payload))
        if path == "/api/create":
            self.assertNotIn("from", payload)
            self.assertEqual(payload["files"], {"reviewed-local.gguf": "sha256:" + runtime.IMPORTED_GGUF_SHA256})
            self.manifest(payload["model"])
            return {"status": "success"}
        if path == "/api/tags":
            return {"models": [{"name": name, "digest": digest} for name, digest in self.inventory.items()]}
        if path == "/api/show":
            return {"capabilities": ["completion", "tools"],
                    "parameters": f"num_ctx {runtime.CONTEXT_LENGTH}\ndraft_num_predict 0\n",
                    "model_info": {"general.architecture": "qwen35"},
                    "details": {"quantization_level": "Q4_K_M"}}
        self.fail(f"Unexpected network operation: {path}")

    def test_verified_import_activates_only_after_local_checks_and_keeps_legacy(self):
        result = importer.import_model(self.source, self.root)
        self.assertTrue(result["changed"])
        self.assertEqual(runtime.load_config(self.root)["model"], runtime.IMPORTED_MODEL)
        self.assertEqual(runtime._read_json(self.previous_path), legacy_config())
        self.assertIn(runtime.MODEL, self.inventory)
        self.assertEqual(self.source.read_bytes(), gguf())
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sum(path == "/api/create" for path, _ in self.requests), 2)
        self.assertNotIn("/api/pull", [path for path, _ in self.requests])
        self.requests.clear()
        self.assertFalse(importer.import_model(self.source, self.root)["changed"])
        self.assertNotIn("/api/create", [path for path, _ in self.requests])
        self.assertEqual(runtime._read_json(self.previous_path), legacy_config())
        self.clone.assert_called_once()

    def test_bad_digest_size_and_symlink_do_not_create_or_change_config(self):
        for invalid in (gguf()[:-1], gguf()[:-1] + b"X"):
            self.source.write_bytes(invalid)
            with self.assertRaises(runtime.LocalModelError):
                importer.import_model(self.source, self.root)
        self.source.unlink()
        self.source.symlink_to(self.config_path)
        with self.assertRaises(runtime.LocalModelError):
            importer.import_model(self.source, self.root)
        self.api.assert_not_called()
        self.assertEqual(runtime.load_config(self.root), legacy_config())
        self.assertFalse(self.previous_path.exists())

    def test_clone_failure_never_falls_back_to_copy_or_deletes_source(self):
        with patch.object(importer, "_clone_file", side_effect=runtime.LocalModelError("APFS unavailable")):
            with self.assertRaisesRegex(runtime.LocalModelError, "APFS"):
                importer.import_model(self.source, self.root)
        self.assertEqual(self.source.read_bytes(), gguf())
        self.assertEqual(runtime.load_config(self.root), legacy_config())
        self.api.assert_not_called()

    def test_failed_capabilities_preserve_active_config(self):
        def request(path, payload=None, **kwargs):
            result = self.request(path, payload, **kwargs)
            if path == "/api/show":
                result["capabilities"] = ["completion"]
            return result
        with patch.object(runtime, "_api", side_effect=request):
            with self.assertRaisesRegex(runtime.LocalModelError, "tool capabilities"):
                importer.import_model(self.source, self.root)
        self.assertEqual(runtime.load_config(self.root), legacy_config())
        self.assertFalse(self.previous_path.exists())

    def test_explicit_import_repairs_missing_tags_without_losing_rollback(self):
        importer.import_model(self.source, self.root)
        del self.inventory[runtime.IMPORTED_MODEL]
        self.assertTrue(importer.import_model(self.source, self.root)["changed"])
        self.assertEqual(runtime._read_json(self.previous_path), legacy_config())

    def test_rebound_config_cannot_authorize_a_different_weight_layer(self):
        importer.import_model(self.source, self.root)
        active = runtime.load_config(self.root)
        self.manifest(runtime.IMPORTED_MODEL, wrong_blob=True)
        active["model_digest"] = self.inventory[runtime.IMPORTED_MODEL]
        runtime._write_json(self.config_path, active)
        with self.assertRaisesRegex(runtime.LocalModelError, "manifest"):
            runtime.verify_config(self.root)

    def test_manifest_digest_mismatch_malformed_and_symlink_fail(self):
        importer.import_model(self.source, self.root)
        path = self.manifest(runtime.IMPORTED_MODEL)
        for body in (b"{}", b"[]", b"invalid", b'{"layers":[false]}'):
            with self.subTest(body=body):
                path = self.bind_manifest(runtime.IMPORTED_MODEL, body)
                active = runtime.load_config(self.root)
                active["model_digest"] = self.inventory[runtime.IMPORTED_MODEL] = hashlib.sha256(body).hexdigest()
                runtime._write_json(self.config_path, active)
                with self.assertRaises(runtime.LocalModelError):
                    runtime.verify_config(self.root)
        path.unlink()
        path.symlink_to(self.source)
        with self.assertRaises(runtime.LocalModelError):
            runtime.verify_config(self.root)

    def test_manifest_tag_link_cannot_escape_blob_store_or_alias_another_digest(self):
        importer.import_model(self.source, self.root)
        model, tag = runtime.IMPORTED_MODEL.split(":")
        path = runtime.state_dir(self.root) / "models/manifests-v2/ollama.com/library" / model / tag
        for target in (str(self.source), "../../../../blobs/sha256-" + "f" * 64):
            with self.subTest(target=target):
                path.unlink()
                path.symlink_to(target)
                with self.assertRaisesRegex(runtime.LocalModelError, "manifest"):
                    runtime.verify_config(self.root)

    def test_imported_install_failure_does_not_pull_registry_model(self):
        runtime._write_json(self.config_path, imported_config())
        with patch.object(runtime, "verify_config", side_effect=runtime.LocalModelError("missing")), \
                patch.object(runtime, "_opener") as opener:
            with self.assertRaisesRegex(runtime.LocalModelError, "not downloaded"):
                runtime.download_model(self.root)
        opener.assert_not_called()
        self.assertEqual(runtime.load_config(self.root)["schema_version"], 2)

    def test_rollback_requires_verified_previous_and_can_switch_back(self):
        importer.import_model(self.source, self.root)
        imported = runtime.load_config(self.root)
        del self.inventory[runtime.MODEL]
        with self.assertRaises(runtime.LocalModelError):
            importer.rollback(self.root)
        self.assertEqual(runtime.load_config(self.root), imported)
        self.inventory[runtime.MODEL] = legacy_config()["model_digest"]
        self.assertEqual(importer.rollback(self.root)["model"], runtime.MODEL)
        self.assertEqual(runtime._read_json(self.previous_path), imported)
        self.assertEqual(importer.rollback(self.root)["model"], runtime.IMPORTED_MODEL)

    def test_concurrent_configuration_change_and_owner_change_abort(self):
        with self.assertRaisesRegex(runtime.LocalModelError, "concurrently"):
            importer._activate(imported_config(), None, self.root)
        self.owner.side_effect = [{"pid": 11}, {"pid": 12}]
        with self.assertRaisesRegex(runtime.LocalModelError, "server changed"):
            importer.import_model(self.source, self.root)
        self.api.assert_not_called()
        self.assertEqual(runtime.load_config(self.root), legacy_config())

    def test_invalid_gguf_metadata_fails_without_unbounded_read(self):
        for body in (b"GGUF", b"GGUF" + struct.pack("<IQQ", 3, 1, 1001),
                     b"GGUF" + struct.pack("<IQQQ", 3, 1, 1, 2**40)):
            with self.subTest(body=body), self.assertRaises((ValueError, struct.error)):
                importer._metadata(io.BytesIO(body))
        self.assertEqual(importer._metadata(io.BytesIO(gguf()))["general.architecture"], "qwen35")

    def test_reviewed_schema_rejects_overrides(self):
        self.assertEqual(runtime.validate_config(imported_config()), imported_config())
        for changes in ({"gguf_sha256": "f" * 64}, {"gguf_bytes": True}, {"source_kind": "cloud"},
                        {"source_digest": "bad"}, {"model": "other"}, {"extra": True}):
            with self.subTest(changes=changes), self.assertRaises(runtime.LocalModelError):
                runtime.validate_config({**imported_config(), **changes})


if __name__ == "__main__":
    unittest.main()
