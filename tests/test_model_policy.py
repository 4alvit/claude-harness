"""Free routing requires current capabilities and every advertised price to be zero."""
from copy import deepcopy
import datetime as dt
import json
import io
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import model_policy as policy


def snapshot():
    return {"schema_version": 1, "source": policy.CATALOG_URL, "fetched_at": policy.utc_now(), "data": [{"id": entry["id"], "context_length": 256000, "top_provider": {"context_length": 256000, "max_completion_tokens": 64000}, "architecture": {"input_modalities": ["text"] + (["image"] if entry["image"] else []), "output_modalities": ["text"]}, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools", "tool_choice"]} for entry in policy.REGISTRY.values()]}


class ModelPolicyTests(unittest.TestCase):
    def test_package_import_works_without_launcher_library_path(self):
        root = Path(__file__).resolve().parents[1]
        code = ("import sys; sys.path.insert(0, " + repr(str(root)) + "); "
                "from lib.model_policy import select_model; "
                "assert not select_model('north', 'workspace', offline=True)['inference_allowed']")
        result = subprocess.run([sys.executable, "-I", "-c", code],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_profile_defaults_and_all_aliases(self):
        for profile in policy.PROFILES:
            chosen = policy.select_model(profile=profile, snapshot=snapshot())
            self.assertTrue(chosen["verified"])
            self.assertTrue(chosen["inference_allowed"])
        for alias in policy.REGISTRY:
            chosen = policy.select_model(alias, "workspace", snapshot=snapshot())
            self.assertEqual(chosen["alias"], alias)
            self.assertTrue(policy.known_model_ref(chosen["fcc_model"]))
            self.assertIsNone(chosen["resolved_upstream_model"])
            self.assertEqual(chosen["configured_fallbacks"], [])
        self.assertEqual(policy.default_model("research"), "nemotron")
        self.assertEqual(policy.default_model("browser"), "north")

    def test_context_limits_are_validated_and_exposed(self):
        source = snapshot()
        north = next(row for row in source["data"] if row["id"] == policy.REGISTRY["north"]["id"])
        north["hugging_face_id"] = "CohereLabs/North-Mini-Code-1.0"
        chosen = policy.select_model("north", "workspace", snapshot=source)
        self.assertEqual(chosen["context_limits"]["context_length"], 256000)
        self.assertEqual(chosen["context_limits"]["max_completion_tokens"], 64000)
        self.assertEqual(chosen["hugging_face_id"], north["hugging_face_id"])
        self.assertIsNone(chosen["resolved_upstream_model"])
        for value in (None, 0, True, "256000"):
            data = snapshot()
            data["data"][0]["context_length"] = value
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model("qwen", snapshot=data)

    def test_all_paid_unknown_and_nonfinite_prices_fail_closed(self):
        for value in ["0.00001", "-1", "NaN", "Infinity", "unknown", None, False, {}, []]:
            with self.subTest(value=value):
                data = snapshot()
                data["data"][0]["pricing"]["request"] = value
                with self.assertRaises(policy.ModelPolicyError):
                    policy.select_model("qwen", snapshot=data)
        for key in ("prompt", "completion"):
            data = snapshot()
            del data["data"][0]["pricing"][key]
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model("qwen", snapshot=data)

    def test_catalog_absence_duplicates_and_missing_capabilities_block(self):
        for mutation in [lambda d: d["data"].pop(0), lambda d: d["data"].append(deepcopy(d["data"][0])), lambda d: d["data"][0].update(supported_parameters=["tools"]), lambda d: d["data"][0]["architecture"].update(input_modalities=["text"]), lambda d: d["data"][0]["architecture"].update(output_modalities=[])]:
            data = snapshot()
            mutation(data)
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model("qwen", snapshot=data)

    def test_stale_future_and_missing_provenance_fail(self):
        for hours in (-7, 1):
            data = snapshot()
            data["fetched_at"] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours)).isoformat()
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model("qwen", snapshot=data)
        data = snapshot()
        data["source"] = "http://example.invalid"
        with self.assertRaises(policy.ModelPolicyError):
            policy.select_model("qwen", snapshot=data)

    def test_stale_cache_fetch_failure_never_uses_stale_metadata(self):
        data = snapshot()
        data["fetched_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text(json.dumps(data))
            with patch.object(policy.urllib.request, "urlopen", side_effect=OSError("unavailable")):
                with self.assertRaises(policy.ModelPolicyError):
                    policy.select_model("qwen", cache_path=path)

    def test_offline_never_fetches_or_claims_verification(self):
        with patch.object(policy, "load_catalog", side_effect=AssertionError("network")):
            chosen = policy.select_model("qwen", offline=True)
        self.assertFalse(chosen["inference_allowed"])
        self.assertFalse(chosen["verified"])
        self.assertFalse(chosen["catalog"]["fresh"])
        with self.assertRaises(policy.ModelPolicyError):
            policy.select_model("north", "desktop", offline=True)

    def test_headers_reject_injection_and_unknown_models(self):
        selected = policy.select_model("qwen", offline=True)
        self.assertIn("X-Harness-Model: open_router/qwen/", policy.custom_headers(selected, "test-run"))
        for run_id in ("bad\nHeader: value", "", "/tmp/out"):
            with self.assertRaises(policy.ModelPolicyError):
                policy.custom_headers(selected, run_id)
        for model in ("open_router/openai/gpt-4o", "qwen\nX: 1", "claude-opus-4"):
            self.assertFalse(policy.known_model_ref(model))
            with self.assertRaises(policy.ModelPolicyError):
                policy.select_model(model, offline=True)
        self.assertTrue(policy.known_model_ref("open_router/openrouter/free"))

    def test_health_is_private_concurrent_and_excludes_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "health.jsonl"
            threads = [threading.Thread(target=policy.record_health, args=({"run_id": f"run-{i}", "kind": "test", "prompt": "SECRET", "authorization": "SECRET", "tokenizer_status": "counted", "tokenizer_anthropic_json_tokens": 17, "tokenizer_exact_request": False, "tokenizer_text": "SECRET", "tokenizer_source": {"private": "SECRET"}},), kwargs={"path": path}) for i in range(30)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            text = path.read_text()
            rows = [json.loads(line) for line in text.splitlines()]
            self.assertEqual(len(rows), 30)
            for row in rows:
                self.assertEqual(row["tokenizer_anthropic_json_tokens"], 17)
                self.assertFalse(row["tokenizer_exact_request"])
                self.assertNotIn("tokenizer_source", row)
            self.assertNotIn("SECRET", text)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class ProbeTests(unittest.TestCase):
    def test_probe_uses_two_auxiliary_aliases_one_fixed_route_and_records_no_secrets(self):
        requests = []

        class Response(io.BytesIO):
            status = 200

        class Opener:
            def open(self, request, timeout):
                requests.append(request)
                if len(requests) == 1:
                    return Response(json.dumps({"content": [{"type": "tool_use", "id": "test-call", "name": "read_probe", "input": {}}]}).encode())
                return Response(json.dumps({"content": [{"type": "text", "text": '{"nonce":"fixture-nonce","color":"red"}'}]}).encode())

        selected = policy.select_model("qwen", snapshot=snapshot())
        with tempfile.TemporaryDirectory() as directory:
            health = Path(directory) / "health.jsonl"
            with patch.object(policy, "select_model", return_value=selected), patch.object(policy, "proxy_auth_headers", return_value={"Authorization": "Bearer SECRET"}), patch.object(policy.urllib.request, "build_opener", return_value=Opener()), patch.object(policy.secrets, "token_hex", side_effect=["fixture-run", "fixture-nonce"]), patch.object(policy.secrets, "choice", return_value=("red", (240, 0, 0))):
                result = policy.probe_model("qwen", image=True, health_path=health)
            self.assertEqual(result["status"], "passed")
            self.assertEqual([json.loads(request.data)["model"] for request in requests], ["haiku", "sonnet"])
            self.assertTrue(all(request.get_header("X-harness-model") == selected["fcc_model"] for request in requests))
            self.assertNotIn("SECRET", health.read_text())
            self.assertNotIn("fixture-nonce", health.read_text())
            self.assertIsNone(result["resolved_upstream_model"])

    def test_rate_limit_records_unknown_origin_without_retry(self):
        class Opener:
            count = 0

            def open(self, request, timeout):
                self.count += 1
                raise urllib.error.HTTPError(request.full_url, 429, "rate limited", {}, io.BytesIO(b"SECRET RESPONSE"))

        opener = Opener()
        selected = policy.select_model("north", "workspace", snapshot=snapshot())
        with tempfile.TemporaryDirectory() as directory:
            health = Path(directory) / "health.jsonl"
            with patch.object(policy, "select_model", return_value=selected), patch.object(policy, "proxy_auth_headers", return_value={}), patch.object(policy.urllib.request, "build_opener", return_value=opener):
                result = policy.probe_model("north", health_path=health)
            self.assertEqual(opener.count, 1)
            self.assertEqual(result["status"], "rate_limited")
            self.assertEqual(result["rate_limit_origin"], "unknown_upstream_or_fcc_recovery")
            self.assertNotIn("SECRET", health.read_text())

    def test_proxy_redirect_is_not_followed(self):
        with self.assertRaises(policy.ModelPolicyError):
            policy._NoRedirect().redirect_request(None, None, 302, "redirect", {}, "https://example.invalid")

    def test_malformed_provider_json_always_records_failed_probe(self):
        valid_first = {"content": [{"type": "tool_use", "id": "call-a", "name": "read_probe", "input": {}}]}
        malformed = [None, [], 1, "text", {}, {"content": None}, {"content": {}}, {"content": [None]}, {"content": ["text"]}, {"content": [{"type": "text", "text": None}]}]
        cases = [(first, None) for first in malformed]
        cases += [(valid_first, second) for second in malformed]
        cases += [(valid_first, {"content": [{"type": "text", "text": json.dumps(value)}]}) for value in [None, [], "text", 1, True]]

        class Response(io.BytesIO):
            status = 200

        selected = policy.select_model("north", "workspace", snapshot=snapshot())
        for first, second in cases:
            with self.subTest(first=first, second=second), tempfile.TemporaryDirectory() as directory:
                class Opener:
                    count = 0

                    def open(self, request, timeout):
                        self.count += 1
                        return Response(json.dumps(first if self.count == 1 else second).encode())

                opener = Opener()
                health = Path(directory) / "health.jsonl"
                with patch.object(policy, "select_model", return_value=selected), patch.object(policy, "proxy_auth_headers", return_value={}), patch.object(policy.urllib.request, "build_opener", return_value=opener):
                    result = policy.probe_model("north", health_path=health)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error_type"], "ModelPolicyError")
                self.assertFalse(result["tool_roundtrip"])
                self.assertLessEqual(opener.count, 2)
                self.assertEqual(json.loads(health.read_text())["status"], "failed")


if __name__ == "__main__":
    unittest.main()
