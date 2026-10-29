"""Free routing requires current capabilities and every advertised price to be zero."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import http.client
import json
import io
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import model_policy as policy


def snapshot():
    return {"schema_version": 1, "source": policy.CATALOG_URL, "fetched_at": policy.utc_now(), "data": [{"id": entry["id"], "context_length": 256000, "top_provider": {"context_length": 256000, "max_completion_tokens": 64000}, "architecture": {"input_modalities": ["text"] + (["image"] if entry["image"] else []), "output_modalities": ["text"]}, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools", "tool_choice"]} for entry in policy.REGISTRY.values()]}


def http_response(body, *, extra_bytes=0, missing_chunk_terminator=False):
    if missing_chunk_terminator:
        wire = b"Transfer-Encoding: chunked\r\n\r\n" + f"{len(body):x}\r\n".encode() + body + b"\r\n"
    else:
        wire = f"Content-Length: {len(body) + extra_bytes}\r\n\r\n".encode() + body
    peer = Mock()
    peer.makefile.return_value = io.BytesIO(b"HTTP/1.1 200 OK\r\n" + wire)
    response = http.client.HTTPResponse(peer)
    response.begin()
    response.geturl = lambda: policy.CATALOG_URL
    return response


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

    def test_automatic_free_fallback_plan_filters_prices_tools_modalities_and_capacity(self):
        source = snapshot()
        source["sha256"] = "a" * 64
        def row(model_id, *, image=False, tools=True, price="0", context=196608, completion=65536):
            return {"id": model_id, "context_length": context,
                    "top_provider": {"context_length": context, "max_completion_tokens": completion},
                    "architecture": {"input_modalities": ["text"] + (["image"] if image else []),
                                     "output_modalities": ["text"]},
                    "pricing": {"prompt": price, "completion": "0", "request": "0", "image": "0"},
                    "supported_parameters": ["tools", "tool_choice"] if tools else ["tools"]}
        source["data"].extend([
            row("other-a/code:free"), row("other-b/vision:free", image=True),
            row("other-c/no-tools:free", tools=False), row("other-d/paid:free", price="0.0001"),
            row("other-e/tiny:free", context=32768, completion=8192),
            row("openrouter/free"),
            row("other-f/duplicate:free"), row("other-f/duplicate:free"),
        ])
        selected = policy.select_model("north", "workspace", snapshot=source)
        with patch.object(policy, "load_catalog", return_value=source):
            plan = policy.automatic_free_fallback_plan(
                selected, require_image=False, input_token_estimate=12000,
                output_tokens=32000, continued=False, rotation_key="run-one")
            visual = policy.automatic_free_fallback_plan(
                selected, require_image=True, input_token_estimate=12000,
                output_tokens=32000, continued=False, rotation_key="run-one")
        self.assertEqual(plan["eligible_count"], 7)  # Five registry rows plus two additional providers.
        self.assertEqual(len(plan["fallback_models"]), 3)
        self.assertNotIn("openrouter/free", plan["fallback_models"])
        self.assertNotIn("cohere/north-mini-code:free", plan["fallback_models"])
        self.assertTrue(all(value.endswith(":free") for value in plan["fallback_models"]))
        self.assertIn("other-b/vision:free", visual["fallback_models"])
        self.assertNotIn("other-a/code:free", visual["fallback_models"])

    def test_missing_implicit_default_selects_only_a_replacement_that_fits_this_request(self):
        source = snapshot()
        source["sha256"] = "9" * 64
        source["data"] = [row for row in source["data"] if row["id"] != policy.REGISTRY["north"]["id"]]

        def row(model_id, *, context, completion):
            return {"id": model_id, "context_length": context,
                    "top_provider": {"context_length": context, "max_completion_tokens": completion},
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "pricing": {"prompt": "0", "completion": "0"},
                    "supported_parameters": ["tools", "tool_choice"]}

        source["data"].extend([
            row("provider/too-short-output:free", context=262144, completion=64000),
            row("provider/too-small-context:free", context=150000, completion=100000),
            row("provider/request-compatible:free", context=262144, completion=100000),
        ])
        selected = policy.select_model(profile="workspace", snapshot=source,
                                       input_token_estimate=50000, output_tokens=81920,
                                       continued=False)
        self.assertEqual(selected["catalog_id"], "provider/request-compatible:free")
        self.assertTrue(selected["inference_allowed"])

        source["data"] = [row for row in source["data"]
                           if row["id"] != "provider/request-compatible:free"]
        with self.assertRaisesRegex(policy.ModelPolicyError, "no exact free replacement"):
            policy.select_model(profile="workspace", snapshot=source,
                                input_token_estimate=50000, output_tokens=81920,
                                continued=False)

    def test_explicit_output_budget_widens_only_the_eligible_free_pool(self):
        source = snapshot()
        source["sha256"] = "e" * 64
        source["data"] = [{"id": "sample/short-output:free", "context_length": 262144,
                            "top_provider": {"context_length": 262144, "max_completion_tokens": 32768},
                            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                            "pricing": {"prompt": "0", "completion": "0"},
                            "supported_parameters": ["tools", "tool_choice"]}]
        with tempfile.TemporaryDirectory() as directory:
            rotation = Path(directory) / "rotation.json"
            with patch.object(policy, "DEFAULT_AUTO_FREE_ROTATION", rotation):
                with self.assertRaises(policy.ModelPolicyError):
                    policy.select_model("auto-free", "workspace", snapshot=source,
                                        rotation_key="large-default", output_tokens=81920)
                selected = policy.select_model("auto-free", "workspace", snapshot=source,
                                               rotation_key="bounded-audit", output_tokens=32768)
        self.assertEqual(selected["catalog_id"], "sample/short-output:free")
        self.assertEqual(selected["automatic_selection"]["eligible_count"], 1)

    def test_free_catalog_inventory_is_metadata_and_labels_model_namespace_not_host_provider(self):
        source = snapshot()
        source["sha256"] = "d" * 64
        source["data"].append({"id": "openrouter/free", "context_length": 256000,
                               "top_provider": {"context_length": 256000, "max_completion_tokens": 64000},
                               "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                               "pricing": {"prompt": "0", "completion": "0"},
                               "supported_parameters": ["tools", "tool_choice"]})
        inventory = policy.free_catalog_inventory(snapshot=source)
        self.assertEqual(inventory["catalog_eligible_count"], len(policy.REGISTRY) - 1)
        self.assertFalse(inventory["live_probed"])
        self.assertEqual(inventory["nondeterministic_router_excluded"], "openrouter/free")
        self.assertEqual(inventory["models"][0]["model_namespace"],
                         inventory["models"][0]["id"].split("/", 1)[0])
        self.assertNotIn("provider", inventory["models"][0])

    def test_auto_free_round_robins_a_large_eligible_pool_and_pins_idempotent_runs(self):
        source = snapshot()
        source["sha256"] = "e" * 64
        source["data"] = [
            {"id": f"provider-{index:04d}/model-{index:04d}:free",
             "context_length": 262144,
             "top_provider": {"context_length": 262144, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]}
            for index in range(815)]
        with tempfile.TemporaryDirectory() as directory:
            rotation = Path(directory) / "automatic-free-rotation.json"
            with patch.object(policy, "DEFAULT_AUTO_FREE_ROTATION", rotation):
                chosen = [policy.select_model("auto-free", "workspace", snapshot=source,
                                              rotation_key=f"isolated-run-{index:04d}",
                                              input_token_estimate=4096)["catalog_id"]
                          for index in range(815)]
                repeated = policy.select_model("auto-free", "workspace", snapshot=source,
                                               rotation_key="isolated-run-0000",
                                               input_token_estimate=4096)
            self.assertEqual(len(set(chosen)), 815)
            self.assertEqual(repeated["catalog_id"], chosen[0])
            self.assertEqual(repeated["automatic_selection"]["pool_size"], 815)
            state = json.loads(rotation.read_text())
            pool = next(iter(state["pools"].values()))
            self.assertEqual(pool["next_index"], 815)
            self.assertNotIn("isolated-run-0000", rotation.read_text())

    def test_auto_free_filters_route_capability_context_and_zero_price_before_assignment(self):
        source = snapshot()
        source["sha256"] = "f" * 64
        source["data"] = [
            {"id": "eligible/text:free", "context_length": 262144,
             "top_provider": {"context_length": 262144, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]},
            {"id": "eligible/visual:free", "context_length": 262144,
             "top_provider": {"context_length": 262144, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]},
            {"id": "ineligible/paid:free", "context_length": 262144,
             "top_provider": {"context_length": 262144, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0.0001", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]},
            {"id": "ineligible/no-tools:free", "context_length": 262144,
             "top_provider": {"context_length": 262144, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools"]},
            {"id": "ineligible/small:free", "context_length": 32768,
             "top_provider": {"context_length": 32768, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]},
            {"id": "openrouter/free"},
        ]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(policy, "DEFAULT_AUTO_FREE_ROTATION", Path(directory) / "rotation.json"):
            text = policy.select_model("auto-free", "workspace", snapshot=source,
                                       rotation_key="text-run", input_token_estimate=4096)
            image = policy.select_model("auto-free", "observe", snapshot=source,
                                        rotation_key="image-run", input_token_estimate=4096)
            self.assertEqual(text["catalog_id"], "eligible/text:free")
            self.assertEqual(image["catalog_id"], "eligible/visual:free")
            self.assertTrue(text["catalog"]["fresh"])
            self.assertFalse(text["nondeterministic"])
            self.assertEqual(text["automatic_selection"]["eligible_count"], 2)
            self.assertTrue(text["automatic_selection"]["catalog_price_zero"])

    def test_auto_free_concurrent_assignments_are_serialized_without_duplicates(self):
        source = snapshot()
        source["sha256"] = "1" * 64
        source["data"] = [
            {"id": f"provider-{index:02d}/model-{index:02d}:free",
             "context_length": 262144,
             "top_provider": {"context_length": 262144, "max_completion_tokens": 81920},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]}
            for index in range(40)]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(policy, "DEFAULT_AUTO_FREE_ROTATION", Path(directory) / "rotation.json"):
            def assign(index):
                return policy.select_model("auto-free", "workspace", snapshot=source,
                                           rotation_key=f"parallel-run-{index:02d}",
                                           input_token_estimate=4096)["automatic_selection"]
            with ThreadPoolExecutor(max_workers=12) as pool:
                assignments = list(pool.map(assign, range(40)))
            ordered = sorted(assignments, key=lambda item: item["ordinal"])
            self.assertEqual([item["ordinal"] for item in ordered], list(range(1, 41)))
            self.assertEqual(len({item["model_id"] for item in assignments}), 40)

    def test_auto_free_offline_is_an_unresolved_plan_and_stale_catalog_blocks_assignment(self):
        offline = policy.select_model("auto-free", "workspace", offline=True)
        self.assertEqual(offline["fcc_model"], "auto-free")
        self.assertFalse(offline["inference_allowed"])
        source = snapshot()
        source["fetched_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7)).isoformat()
        with self.assertRaisesRegex(policy.ModelPolicyError, "stale"):
            policy.select_model("auto-free", "workspace", snapshot=source,
                                rotation_key="stale-run")

    def test_automatic_free_fallback_plan_rejects_stale_or_changed_catalog_and_rotates(self):
        source = snapshot()
        source["sha256"] = "b" * 64
        source["data"].extend([
            {"id": "provider-a/code:free", "context_length": 196608,
             "top_provider": {"context_length": 196608, "max_completion_tokens": 65536},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]},
            {"id": "provider-b/code:free", "context_length": 196608,
             "top_provider": {"context_length": 196608, "max_completion_tokens": 65536},
             "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
             "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools", "tool_choice"]},
        ])
        selected = policy.select_model("north", "workspace", snapshot=source)
        with patch.object(policy, "load_catalog", return_value=source):
            first = policy.automatic_free_fallback_plan(
                selected, require_image=False, input_token_estimate=12000,
                output_tokens=32000, continued=False, rotation_key="one")
            second = policy.automatic_free_fallback_plan(
                selected, require_image=False, input_token_estimate=12000,
                output_tokens=32000, continued=False, rotation_key="two")
            changed = dict(source, sha256="c" * 64)
            with patch.object(policy, "load_catalog", return_value=changed):
                stale = policy.automatic_free_fallback_plan(
                    selected, require_image=False, input_token_estimate=12000,
                    output_tokens=32000, continued=False, rotation_key="three")
        self.assertNotEqual(first["fallback_models"], second["fallback_models"])
        self.assertEqual(stale["fallback_models"], [])
        self.assertEqual(stale["reason"], "catalog_snapshot_changed_or_stale")

    def test_missing_implicit_profile_default_automatically_selects_exact_eligible_free_route(self):
        source = snapshot()
        source["data"] = [row for row in source["data"] if row["id"] != policy.REGISTRY["qwen"]["id"]]
        source["data"].append({"id": "provider/visual-capable:free", "context_length": 262144,
                                "top_provider": {"context_length": 262144, "max_completion_tokens": 100000},
                                "architecture": {"input_modalities": ["text", "image"],
                                                 "output_modalities": ["text"]},
                                "pricing": {"prompt": "0", "completion": "0"},
                                "supported_parameters": ["tools", "tool_choice"]})
        chosen = policy.select_model(profile="desktop", snapshot=source)
        self.assertEqual(chosen["alias"], "auto-free")
        self.assertTrue(chosen["automatic_selection"]["selected_because"])
        self.assertIn("image", chosen["input_modalities"])
        self.assertTrue(chosen["fcc_model"].endswith(":free"))
        self.assertTrue(chosen["inference_allowed"])
        self.assertTrue(policy.known_model_ref(chosen["fcc_model"]))

    def test_missing_text_profile_default_automatically_selects_exact_free_route(self):
        source = snapshot()
        source["data"] = [row for row in source["data"]
                          if row["id"] != policy.REGISTRY["north"]["id"]]
        source["data"].append({"id": "provider/text-capable:free", "context_length": 262144,
                                "top_provider": {"context_length": 262144, "max_completion_tokens": 100000},
                                "architecture": {"input_modalities": ["text"],
                                                 "output_modalities": ["text"]},
                                "pricing": {"prompt": "0", "completion": "0"},
                                "supported_parameters": ["tools", "tool_choice"]})
        chosen = policy.select_model(profile="workspace", snapshot=source)
        self.assertEqual(chosen["alias"], "auto-free")
        self.assertEqual(chosen["automatic_selection"]["requested_default"], "north")
        self.assertIn("tools", chosen["supported_parameters"])
        self.assertEqual(chosen["pricing"]["prompt"], "0")

    def test_exact_dynamic_free_route_can_be_selected_and_revalidated(self):
        source = snapshot()
        source["data"].append({"id": "new-provider/new-model:free", "context_length": 196608,
                                "top_provider": {"context_length": 196608, "max_completion_tokens": 65536},
                                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                                "pricing": {"prompt": "0", "completion": "0"},
                                "supported_parameters": ["tools", "tool_choice"]})
        chosen = policy.select_model("new-provider/new-model:free", "workspace", snapshot=source)
        self.assertEqual(chosen["alias"], "catalog")
        self.assertEqual(chosen["catalog_id"], "new-provider/new-model:free")
        self.assertTrue(chosen["inference_allowed"])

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

    def test_ambiguous_underflowed_or_nonfinite_catalogs_never_allow_inference(self):
        malformed = [
            '"prompt": 1e-999', '"prompt": -1e-999', '"prompt": 1E-999',
            '"prompt": 1e-999999999999999999999',
            '"prompt": "0.1", "prompt": "0"',
            '"prompt": NaN', '"prompt": Infinity', '"prompt": 1e999',
        ]

        class Response(io.BytesIO):
            def geturl(self):
                return policy.CATALOG_URL

        for source in ("cache", "network"):
            for pricing in malformed:
                data = snapshot()
                raw = json.dumps(data if source == "cache" else {"data": data["data"]})
                raw = raw.replace('"prompt": "0"', pricing, 1).encode()
                with self.subTest(source=source, pricing=pricing), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "catalog.json"
                    if source == "cache":
                        path.write_bytes(raw)
                    with patch.object(policy.urllib.request, "urlopen") as fetch:
                        if source == "cache":
                            fetch.side_effect = OSError("unavailable")
                        else:
                            fetch.return_value = Response(raw)
                        with self.assertRaises(policy.ModelPolicyError):
                            policy.select_model("qwen", cache_path=path)
                        self.assertEqual(fetch.call_count, 1)
                    if source == "network":
                        self.assertFalse(path.exists(), "Invalid network data must not enter the cache")

    def test_true_exponential_zeros_remain_valid_catalog_prices(self):
        for price in ("0e-999", "-0.0", "0e999"):
            raw = json.dumps(snapshot()).replace('"prompt": "0"', '"prompt": ' + price, 1)
            with self.subTest(price=price), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "catalog.json"
                path.write_text(raw)
                with patch.object(policy.urllib.request, "urlopen", side_effect=AssertionError("network")):
                    self.assertTrue(policy.select_model("qwen", cache_path=path)["inference_allowed"])

    def test_truncated_catalog_never_enters_cache_or_authorizes_inference(self):
        raw = json.dumps({"data": snapshot()["data"]}).encode()
        for framing in ({"extra_bytes": 99}, {"missing_chunk_terminator": True}):
            with self.subTest(framing=framing), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "catalog.json"
                with patch.object(policy.urllib.request, "urlopen", return_value=http_response(raw, **framing)) as fetch:
                    with self.assertRaises(policy.ModelPolicyError):
                        policy.select_model("qwen", cache_path=path)
                self.assertEqual(fetch.call_count, 1)
                self.assertFalse(path.exists())

    def test_complete_catalog_is_reused_without_a_second_fetch(self):
        raw = json.dumps({"data": snapshot()["data"]}).encode()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            with patch.object(policy.urllib.request, "urlopen", return_value=http_response(raw)) as fetch:
                for _ in range(2):
                    self.assertTrue(policy.select_model("qwen", cache_path=path)["inference_allowed"])
            self.assertEqual(fetch.call_count, 1)

    def test_invalid_and_oversized_caches_refresh_once(self):
        for kind in ("deep", "oversized"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "catalog.json"
                path.write_bytes(b"[" * 2000 if kind == "deep" else b" " * 8193)
                with patch.object(policy, "MAX_CATALOG_BYTES", 8192), \
                        patch.object(policy.urllib.request, "urlopen", side_effect=OSError("unavailable")) as fetch:
                    with self.assertRaises(policy.ModelPolicyError):
                        policy.select_model("qwen", cache_path=path)
                    self.assertEqual(fetch.call_count, 1)

    def test_fifo_cache_refreshes_once_without_hanging(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            os.mkfifo(path, 0o600)
            root = Path(__file__).resolve().parents[1]
            code = (
                "import sys\nfrom pathlib import Path\nfrom unittest.mock import patch\n"
                f"sys.path.insert(0, {str(root / 'lib')!r})\nimport model_policy as policy\n"
                "with patch.object(policy.urllib.request, 'urlopen', side_effect=OSError('unavailable')) as fetch:\n"
                "    try:\n"
                f"        policy.select_model('qwen', cache_path=Path({str(path)!r}))\n"
                "    except policy.ModelPolicyError:\n"
                "        pass\n"
                "    else:\n"
                "        raise AssertionError('FIFO cache must not authorize inference')\n"
                "    assert fetch.call_count == 1\n"
            )
            result = subprocess.run([sys.executable, "-I", "-c", code],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_directory_cache_descriptor_is_closed_after_rejection(self):
        opened = []
        real_open = os.open

        def track_open(*args, **kwargs):
            fd = real_open(*args, **kwargs)
            opened.append(fd)
            return fd

        with tempfile.TemporaryDirectory() as directory:
            try:
                with patch.object(policy.os, "open", side_effect=track_open), \
                        self.assertRaises(policy.ModelPolicyError):
                    policy._cached_catalog(Path(directory))
                self.assertEqual(len(opened), 1)
                with self.assertRaises(OSError):
                    os.fstat(opened[0])
            finally:
                for fd in opened:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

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
    def test_truncated_probe_bodies_never_pass_or_replay(self):
        first = b'{"content":[{"type":"tool_use","id":"a","name":"read_probe","input":{}}]}'
        second = json.dumps({"content": [{"type": "text", "text": '{"nonce":"fixture-nonce"}'}]}).encode()
        selected = policy.select_model("north", "workspace", snapshot=snapshot())
        for failing_request in (1, 2):
            for framing in ({"extra_bytes": 99}, {"missing_chunk_terminator": True}):
                responses = [http_response(raw, **(framing if index == failing_request else {}))
                             for index, raw in enumerate((first, second), 1)]
                for response in responses:
                    self.addCleanup(response.close)
                opener = Mock()
                opener.open.side_effect = responses
                with self.subTest(failing_request=failing_request, framing=framing), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "health.jsonl"
                    with patch.object(policy, "select_model", return_value=selected), \
                            patch.object(policy, "proxy_auth_headers", return_value={}), \
                            patch.object(policy.urllib.request, "build_opener", return_value=opener), \
                            patch.object(policy.secrets, "token_hex", side_effect=["fixture-run", "fixture-nonce"]):
                        result = policy.probe_model("north", health_path=path)
                    self.assertEqual(result["status"], "failed")
                    self.assertFalse(result["tool_roundtrip"])
                    self.assertEqual(opener.open.call_count, failing_request)
                    self.assertEqual(json.loads(path.read_text())["status"], "failed")

    def test_truncated_local_proxy_status_blocks_before_inference(self):
        selected = policy.select_model("north", "workspace", snapshot=snapshot())
        selected["local_config_sha256"] = "fixture-config"
        raw = json.dumps({"local_only": True, "local_model_protocol": 1,
                          "local_config_sha256": "fixture-config", "local_model": selected["fcc_model"],
                          "configured_fallbacks": []}).encode()
        opener = Mock()
        opener.open.return_value = http_response(raw, extra_bytes=99)
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(policy, "select_model", return_value=selected), \
                patch.object(policy.urllib.request, "build_opener", return_value=opener):
            result = policy.probe_model("local", health_path=Path(directory) / "health.jsonl")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_type"], "ModelPolicyError")
        self.assertEqual(opener.open.call_count, 1)
        self.assertIsNone(opener.open.call_args.args[0].data)

    def test_duplicate_and_deep_probe_json_is_failed_without_replay(self):
        first = b'{"content":[{"type":"tool_use","id":"a","name":"read_probe","input":{}}]}'
        cases = [
            ([first.replace(b'"input":{}', b'"input":{"unexpected":true},"input":{}')], 1),
            ([b"[" * 2000], 1),
            ([first, json.dumps({"content": [{"type": "text", "text":
                '{"nonce":"wrong","nonce":"fixture-nonce"}'}]}).encode()], 2),
        ]
        selected = policy.select_model("north", "workspace", snapshot=snapshot())

        class Response(io.BytesIO):
            status = 200

        for responses, expected_calls in cases:
            class Opener:
                count = 0

                def open(self, request, timeout):
                    self.count += 1
                    return Response(responses[self.count - 1])

            opener = Opener()
            with self.subTest(responses=responses), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "health.jsonl"
                with patch.object(policy, "select_model", return_value=selected), \
                        patch.object(policy, "proxy_auth_headers", return_value={}), \
                        patch.object(policy.urllib.request, "build_opener", return_value=opener), \
                        patch.object(policy.secrets, "token_hex", side_effect=["fixture-run", "fixture-nonce"]):
                    result = policy.probe_model("north", health_path=path)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error_type"], "ModelPolicyError")
                self.assertFalse(result["tool_roundtrip"])
                self.assertEqual(opener.count, expected_calls)
                self.assertEqual(json.loads(path.read_text())["status"], "failed")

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
