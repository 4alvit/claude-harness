"""Offline model-tokenizer diagnostics never weaken context admission."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import token_accounting as accounting
from context_budget import ContextBudgetError, admit_request


def request():
    return {"model": "open_router/fixture/model:free", "max_tokens": 128,
            "system": "Rules Привет", "tools": [{"name": "read", "input_schema": {"type": "object"}}],
            "messages": [{"role": "user", "content": "你好 🌍 read file"},
                         {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "read", "input": {"path": "private"}}]},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "private tool output"}]}]}


def selection(context=65536):
    return {"catalog_id": "fixture/model:free", "fcc_model": "open_router/fixture/model:free", "hugging_face_id": "fixture/offline",
            "context_limits": {"context_length": context, "max_completion_tokens": 1024}}


class TokenAccountingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.cache = Path(self.tmp)
        # Small genuine byte-level BPE fixture, exercising the pinned engine.
        # IDs remain deterministic without downloading any model assets.
        byte_values = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
        chars = byte_values[:]
        for value in range(256):
            if value not in byte_values:
                byte_values.append(value)
                chars.append(256 + len(chars) - 188)
        vocab = {chr(char): i for i, char in enumerate(chars)}
        vocab["ab"] = 256
        self.raw = json.dumps({"version": "1.0", "truncation": None, "padding": None,
            "added_tokens": [], "normalizer": None,
            "pre_tokenizer": {"type": "ByteLevel", "add_prefix_space": False, "trim_offsets": True, "use_regex": True},
            "post_processor": None, "decoder": {"type": "ByteLevel", "add_prefix_space": False, "trim_offsets": True, "use_regex": True},
            "model": {"type": "BPE", "dropout": None, "unk_token": None, "continuing_subword_prefix": None,
                      "end_of_word_suffix": None, "fuse_unk": False, "byte_fallback": False,
                      "vocab": vocab, "merges": [["a", "b"]]}}).encode()
        self.entry = {"route": "fixture/model:free", "repo": "fixture/offline", "revision": "a" * 40,
                      "sha256": hashlib.sha256(self.raw).hexdigest(), "bytes": len(self.raw)}
        self.asset = self.cache / (self.entry["sha256"] + ".json")
        self.asset.write_bytes(self.raw)
        self.enterContext(patch.dict(accounting.REGISTRY, {"fixture": self.entry}, clear=True))
        self.enterContext(patch.object(accounting, "DEFAULT_CACHE", self.cache))
        # Fail on attempted networking even with a cold tokenizer cache.
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")))
        self.enterContext(patch.object(socket, "getaddrinfo", side_effect=AssertionError("network forbidden")))

    def require_backend(self):
        try:
            return accounting._backend()
        except accounting.TokenizerUnavailable:
            self.skipTest("optional tokenizers==0.22.2 backend unavailable")

    def test_real_backend_merges_and_unicode_are_counted_offline(self):
        backend = self.require_backend()
        text = "ab Привет 你好 🌍 ab"
        metrics = accounting.diagnostics(selection(), text, '{"tools":[]}')
        expected = backend.Tokenizer.from_str(self.raw.decode()).encode(text, add_special_tokens=False)
        self.assertEqual(metrics["tokenizer_status"], "ready")
        self.assertEqual(backend.Tokenizer.from_str(self.raw.decode()).decode(expected.ids), text)
        self.assertEqual(metrics["tokenizer_anthropic_json_tokens"], len(expected.ids))
        self.assertLess(metrics["tokenizer_anthropic_json_tokens"], len(text.encode()))
        self.assertFalse(metrics["tokenizer_exact_request"])
        self.assertEqual(metrics["tokenizer_fingerprint"], self.entry["sha256"])
        self.assertNotIn(text, json.dumps(metrics))

    def test_unknown_mismatched_and_router_routes_never_guess_an_encoder(self):
        for selected, expected in [({}, "unsupported_route"), ({"catalog_id": "openrouter/free"}, "unsupported_route"),
                                   ({**selection(), "fcc_model": "open_router/wrong/model"}, "route_mismatch"),
                                   ({**selection(), "hugging_face_id": "different/model"}, "route_mismatch"),
                                   ({**selection(), "hugging_face_id": None}, "route_mismatch")]:
            with self.subTest(expected=expected), patch.object(accounting, "_run_count", side_effect=AssertionError("must not load")):
                self.assertEqual(accounting.diagnostics(selected, "private")["tokenizer_status"], expected)

    def test_missing_backend_version_mismatch_and_backend_errors_are_content_free(self):
        with patch.object(accounting.importlib, "import_module", side_effect=ImportError("SECRET")):
            self.assertEqual(accounting.diagnostics(selection(), "private")["tokenizer_status"], "backend_unavailable")
        with patch.object(accounting.importlib, "import_module", return_value=types.SimpleNamespace(__version__="0.0.0")):
            self.assertEqual(accounting.diagnostics(selection(), "private")["tokenizer_status"], "backend_version_mismatch")
        with patch.object(accounting, "_run_count", side_effect=RuntimeError("SECRET")):
            metrics = accounting.diagnostics(selection(), "private")
            self.assertEqual(metrics["tokenizer_status"], "tokenization_failed")
            self.assertNotIn("SECRET", json.dumps(metrics))

    def test_missing_corrupt_oversized_and_nonregular_assets_fall_back(self):
        self.require_backend()
        self.asset.unlink()
        self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "asset_missing")
        for raw in (b"x" * len(self.raw), self.raw + b"x"):
            self.asset.write_bytes(raw)
            self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "asset_invalid")
        self.asset.unlink()
        self.asset.mkdir()
        self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "asset_invalid")
        self.asset.rmdir()
        other = self.cache / "other.json"
        other.write_bytes(self.raw)
        self.asset.symlink_to(other)
        self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "asset_invalid")
        if hasattr(os, "mkfifo"):
            self.asset.unlink()
            os.mkfifo(self.asset)
            self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "asset_invalid")

    def test_asset_replacement_is_reverified_after_success(self):
        self.require_backend()
        self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "ready")
        self.asset.write_bytes(b"x" * len(self.raw))
        self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "asset_invalid")

    def test_input_limit_applies_to_both_complete_serializations_before_loading(self):
        oversized = "я" * (accounting.MAX_TEXT_BYTES // 2 + 1)
        with patch.object(accounting, "_run_count", side_effect=AssertionError("must not load")):
            for incoming, converted in ((oversized, None), ("ab", oversized)):
                self.assertEqual(accounting.diagnostics(selection(), incoming, converted)["tokenizer_status"], "input_limit")

    def test_history_tools_unicode_projection_and_admission_are_unchanged(self):
        self.require_backend()
        payload = request()
        projection = {"messages": [{"role": "system", "content": "different serialization"}], "tools": payload["tools"]}
        before = deepcopy(payload)
        metrics = admit_request(payload, selection(), converted_payload=projection)
        self.assertEqual(payload, before)
        self.assertEqual(metrics["tokenizer_status"], "ready")
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        direct = accounting.diagnostics(selection(), serialized)
        self.assertEqual(metrics["tokenizer_anthropic_json_tokens"], direct["tokenizer_anthropic_json_tokens"])
        self.assertEqual(metrics["input_token_estimate"], max(metrics["text_json_bytes"], metrics["converted_text_json_bytes"]))
        # A very small diagnostic count must not authorize a byte-rejected body.
        payload["system"] = "ab" * 20000
        with self.assertRaises(ContextBudgetError) as caught:
            admit_request(payload, selection(context=16384))
        self.assertEqual(caught.exception.details["tokenizer_status"], "ready")
        self.assertFalse(caught.exception.details["exact_tokens"])

    def test_images_use_reservation_not_base64_text_tokenization(self):
        self.require_backend()
        from tests.test_context_budget import png
        payload = request()
        block = png()
        payload["messages"][0]["content"] = [block]
        metrics = admit_request(payload, selection())
        payload["messages"][0]["content"][0]["source"]["data"] = ""
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        self.assertEqual(metrics["tokenizer_anthropic_json_tokens"], accounting.diagnostics(selection(), serialized)["tokenizer_anthropic_json_tokens"])
        self.assertEqual(metrics["image_count"], 1)
        self.assertGreater(metrics["image_token_reserve"], 0)

    def test_native_backend_timeout_falls_back_without_weakening_admission(self):
        self.require_backend()
        with patch.object(accounting.subprocess, "run", side_effect=subprocess.TimeoutExpired("hidden", 3)) as run:
            metrics = admit_request(request(), selection())
        self.assertEqual(metrics["tokenizer_status"], "timeout")
        self.assertEqual(metrics["input_token_estimate"], metrics["text_json_bytes"])
        self.assertEqual(run.call_args.kwargs["timeout"], accounting.COUNT_TIMEOUT_SECONDS)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.args[0][1], "-I")

    def test_concurrent_diagnostic_capacity_returns_busy_without_spawning(self):
        self.require_backend()
        self.assertTrue(accounting._COUNT_SLOTS.acquire(blocking=False))
        self.assertTrue(accounting._COUNT_SLOTS.acquire(blocking=False))
        try:
            with patch.object(accounting.subprocess, "run", side_effect=AssertionError("must not spawn")):
                self.assertEqual(accounting.diagnostics(selection(), "ab")["tokenizer_status"], "busy")
        finally:
            accounting._COUNT_SLOTS.release()
            accounting._COUNT_SLOTS.release()

    def test_saved_truncation_and_padding_are_disabled(self):
        self.require_backend()
        obj = json.loads(self.raw)
        obj["truncation"] = {"direction": "Right", "max_length": 1, "strategy": "LongestFirst", "stride": 0}
        obj["padding"] = {"strategy": {"Fixed": 128}, "direction": "Right", "pad_to_multiple_of": None,
                          "pad_id": 0, "pad_type_id": 0, "pad_token": "[UNK]"}
        raw = json.dumps(obj).encode()
        entry = {**self.entry, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
        (self.cache / (entry["sha256"] + ".json")).write_bytes(raw)
        tokenizer = accounting._load(entry, self.cache)
        self.assertIsNone(tokenizer.truncation)
        self.assertIsNone(tokenizer.padding)
        self.assertEqual(len(tokenizer.encode("ababab", add_special_tokens=False).ids), 3)

    def test_fetch_is_explicit_bounded_verified_and_atomic(self):
        response = unittest.mock.MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = self.raw
        with patch("urllib.request.urlopen", return_value=response) as fetch:
            result = accounting.fetch_asset("fixture", cache_dir=self.cache)
        self.assertEqual(result["status"], "asset_ready")
        response.read.assert_called_once_with(accounting.MAX_ASSET_BYTES + 1)
        self.assertIn(self.entry["revision"], fetch.call_args.args[0])
        self.assertEqual(self.asset.stat().st_mode & 0o777, 0o600)
        response.read.return_value = b"bad"
        with patch("urllib.request.urlopen", return_value=response), self.assertRaises(accounting.TokenizerUnavailable):
            accounting.fetch_asset("fixture", cache_dir=self.cache)
        self.assertEqual(self.asset.read_bytes(), self.raw)

    def test_isolated_helper_disables_python_network_entrypoints(self):
        code = (
            "import socket, sys; sys.path.insert(0, " + repr(str(ROOT / "lib")) + "); "
            "import token_accounting; token_accounting._disable_helper_network()\n"
            "checks = [(socket.getaddrinfo, ('localhost', 9)), "
            "(socket.create_connection, (('127.0.0.1', 9),)), "
            "(socket.socket().connect, (('127.0.0.1', 9),)), "
            "(socket.socket().connect_ex, (('127.0.0.1', 9),))]\n"
            "for fn, args in checks:\n"
            " try: fn(*args)\n"
            " except OSError as error: assert str(error) == 'Tokenizer helper network access is disabled'\n"
            " else: raise AssertionError('network entrypoint was not denied')\n"
        )
        result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_offline_cli_is_content_free_and_never_authorizes_inference(self):
        payload = request()
        result = subprocess.run([sys.executable, str(ROOT / "lib/context_count.py"), "--model", "north", "--context-length", "65536", "--anthropic-only"],
                                input=json.dumps(payload), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["status"], "admitted_preview")
        self.assertFalse(out["inference_allowed"])
        self.assertNotIn("private", result.stdout)
        self.assertNotIn("Привет", result.stdout)


if __name__ == "__main__":
    unittest.main()
