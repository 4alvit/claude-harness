"""The explicit local route never depends on cloud metadata or FCC imports."""
from copy import deepcopy
from contextlib import redirect_stdout
from pathlib import Path
import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import local_model_runtime as runtime
import model_policy as policy


def configuration():
    return {"provider": "ollama", "base_url": runtime.BASE_URL, "model": runtime.MODEL,
            "model_digest": "a" * 64, "context_length": runtime.CONTEXT_LENGTH,
            "max_completion_tokens": runtime.MAX_COMPLETION_TOKENS,
            "verified_at": "2026-10-13T00:00:00+00:00"}


def selection():
    with patch.object(runtime, "verify_config", return_value=configuration()):
        return policy.select_model("local", "workspace")


class LocalPolicyTests(unittest.TestCase):
    def test_local_alias_is_exact_and_available_without_fcc_or_configuration(self):
        for name in ("local", "ollama/" + runtime.MODEL):
            self.assertTrue(policy.is_local_model(name))
            self.assertEqual(policy.resolve_alias(name)[0], "local")
        for name in (None, "ollama/qwen3-coder:cloud", "ollama/other", "local\nX: bad", "north"):
            self.assertFalse(policy.is_local_model(name))
        self.assertTrue(policy.known_model_ref("ollama/" + runtime.MODEL))
        self.assertFalse(policy.known_model_ref("local"))
        source = "import sys; sys.path.insert(0, " + repr(str(Path(__file__).resolve().parents[1])) + "); from lib.model_policy import resolve_alias; assert resolve_alias('local')[0] == 'local'; assert not any(n.startswith('free_claude_code') for n in sys.modules)"
        process = subprocess.run([sys.executable, "-I", "-c", source], capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_offline_model_list_includes_optional_local_route_without_network(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["models", "list", "--offline"]), redirect_stdout(output), \
                patch.object(runtime, "load_config", return_value=configuration()), \
                patch.object(policy, "load_catalog", side_effect=AssertionError("No catalog IO")), \
                patch.object(runtime, "verify_config", side_effect=AssertionError("No daemon IO")):
            self.assertEqual(policy.main(), 0)
        rows = json.loads(output.getvalue())["models"]
        self.assertEqual(rows[-1]["alias"], "local")
        self.assertFalse(rows[-1]["inference_allowed"])

    def test_planning_reads_config_but_never_checks_daemon_or_cloud(self):
        with patch.object(runtime, "load_config", return_value=configuration()) as load, \
                patch.object(runtime, "verify_config", side_effect=AssertionError("No daemon in planning")), \
                patch.object(policy, "load_catalog", side_effect=AssertionError("No cloud")):
            result = policy.select_model("local", "workspace", offline=True)
        load.assert_called_once_with(root=policy.ROOT)
        self.assertFalse(result["inference_allowed"])
        self.assertFalse(result["verified"])
        self.assertIsNone(result["catalog"]["fetched_at"])
        self.assertEqual(result["context_limits"]["context_length"], runtime.CONTEXT_LENGTH)

    def test_live_local_selection_uses_verified_identity_without_cloud(self):
        with patch.object(runtime, "verify_config", return_value=configuration()) as verify, \
                patch.object(policy, "load_catalog", side_effect=AssertionError("No cloud")):
            result = policy.select_model("ollama/" + runtime.MODEL, "workspace")
        verify.assert_called_once_with(root=policy.ROOT)
        self.assertTrue(result["inference_allowed"])
        self.assertEqual(result["local_config_sha256"], policy.local_config_fingerprint(configuration()))
        self.assertEqual(result["configured_fallbacks"], [])
        self.assertIsNone(result["resolved_upstream_model"])
        self.assertIn(result["fcc_model"], policy.custom_headers(result, "local-test"))

    def test_unavailable_daemon_is_not_replaced_with_another_model(self):
        with patch.object(runtime, "verify_config", side_effect=runtime.LocalModelError("Model missing")), \
                patch.object(policy, "load_catalog", side_effect=AssertionError("No fallback")):
            with self.assertRaisesRegex(policy.ModelPolicyError, "Model missing"):
                policy.select_model("local", "workspace")

    def test_imported_model_tracks_active_selection_and_rejects_old_explicit_ref(self):
        imported = {**configuration(), "model": runtime.IMPORTED_MODEL, "model_digest": "b" * 64}
        with patch.object(runtime, "verify_config", return_value=imported), \
                patch.object(runtime, "load_config", return_value=imported):
            self.assertEqual(policy.resolve_alias("local")[1]["id"], runtime.IMPORTED_MODEL)
            self.assertTrue(policy.is_local_model("ollama/" + runtime.IMPORTED_MODEL))
            result = policy.select_model("local", "workspace")
            self.assertEqual(result["fcc_model"], "ollama/" + runtime.IMPORTED_MODEL)
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model("ollama/" + runtime.MODEL, "workspace")

    def test_images_and_catalog_overrides_fail_before_local_io(self):
        with patch.object(runtime, "verify_config", side_effect=AssertionError("No local IO")):
            for options in ({"require_image": True}, {"refresh": True}, {"snapshot": {}}, {"cache_path": Path("unused")}):
                with self.subTest(options=options), self.assertRaises(policy.ModelPolicyError):
                    policy.select_model("local", "workspace", **options)
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model("local", "desktop", offline=True)

    def test_endpoint_weights_and_limits_all_change_the_process_binding(self):
        original = configuration()
        expected = policy.local_config_fingerprint(original)
        for key, value in (("base_url", "http://127.0.0.1:1"), ("model", "other"),
                           ("model_digest", "b" * 64), ("context_length", 32768), ("max_completion_tokens", 2048)):
            changed = deepcopy(original)
            changed[key] = value
            self.assertNotEqual(policy.local_config_fingerprint(changed), expected)
        original["verified_at"] = "later"
        self.assertEqual(policy.local_config_fingerprint(original), expected)

    def test_probe_refuses_wrong_or_malformed_proxy_before_inference(self):
        chosen = selection()
        for status in ({"local_only": False}, []):
            requests = []
            class Opener:
                def open(self, request, **_kwargs):
                    requests.append(request)
                    return io.BytesIO(json.dumps(status).encode())
            with tempfile.TemporaryDirectory() as directory, \
                    patch.object(policy, "select_model", return_value=chosen), \
                    patch.object(policy, "proxy_auth_headers", side_effect=AssertionError("No saved keys")), \
                    patch.object(policy.urllib.request, "build_opener", return_value=Opener()):
                result = policy.probe_model("local", health_path=Path(directory) / "health.jsonl")
            self.assertEqual(result["status"], "failed")
            self.assertEqual([request.full_url for request in requests], ["http://127.0.0.1:18083/_harness/status"])

    def test_probe_uses_local_auth_and_bounded_real_tool_protocol(self):
        chosen = selection()
        requests = []
        class Response(io.BytesIO):
            status = 200
        class Opener:
            def open(self, request, **_kwargs):
                requests.append(request)
                if request.data is None:
                    value = {"local_only": True, "local_model_protocol": 1,
                             "local_config_sha256": chosen["local_config_sha256"],
                             "local_model": chosen["fcc_model"], "configured_fallbacks": []}
                elif len(requests) == 2:
                    value = {"content": [{"type": "tool_use", "name": "read_probe", "id": "probe", "input": {}}]}
                else:
                    body = json.loads(request.data)
                    evidence = body["messages"][-1]["content"][0]["content"][0]["text"]
                    value = {"content": [{"type": "text", "text": evidence}]}
                return Response(json.dumps(value).encode())
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(policy, "select_model", return_value=chosen), \
                patch.object(policy, "proxy_auth_headers", side_effect=AssertionError("No saved keys")), \
                patch.object(policy.urllib.request, "build_opener", return_value=Opener()):
            result = policy.probe_model("local", health_path=Path(directory) / "health.jsonl")
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(requests), 3)
        self.assertTrue(all(request.get_header("Authorization") == "Bearer freecc" for request in requests[1:]))


if __name__ == "__main__":
    unittest.main()
