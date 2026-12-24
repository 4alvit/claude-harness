"""Gateway integration contracts without a real gateway or model account."""
from contextlib import redirect_stdout
from copy import deepcopy
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import execution_backend
import gateway_policy as gateway
import model_policy as policy
import proxy_control

try:
    import fcc_harness_client as client
except ModuleNotFoundError:
    client = None

RUNNER = runpy.run_path(str(ROOT / "bin/harness"))


def catalog():
    return {"schema_version": 1, "source": policy.CATALOG_URL, "fetched_at": policy.utc_now(),
            "sha256": "a" * 64,
            "data": [{"id": row["id"], "context_length": 65536,
                      "top_provider": {"context_length": 65536, "max_completion_tokens": 4096},
                      "architecture": {"input_modalities": ["text"] + (["image"] if row["image"] else []),
                                       "output_modalities": ["text"]},
                      "pricing": {"prompt": "0", "completion": "0"},
                      "supported_parameters": ["tools", "tool_choice"]} for row in {row["id"]: row for row in policy.REGISTRY.values()}.values()]}


class GatewayFixture(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.root.chmod(0o700)
        self.path = self.root / "gateway.json"
        self.config = {"schema_version": 1, "provider": "omniroute", "base_url": "http://127.0.0.1:20138/v1",
                       "connection_id": "11111111-1111-4111-8111-111111111111",
                       "routes": {alias: gateway.gateway_model(alias) for alias in gateway.REVIEWED_MODELS},
                       "auth": {"env": "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET"}}
        self.write_config()
        self.env = patch.dict(os.environ, {gateway.CONFIG_ENV: str(self.path), "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET": "synthetic-gateway-secret"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write_config(self):
        self.path.write_text(json.dumps(self.config))
        self.path.chmod(0o600)

    def selection(self):
        return policy.select_model("gateway:nemotron", "workspace", snapshot=catalog())


class GatewayCatalogIntegrationTests(GatewayFixture):
    def test_source_catalog_capabilities_limits_and_zero_prices_remain_authoritative(self):
        selected = self.selection()
        self.assertEqual(selected["fcc_model"], gateway.gateway_ref("nemotron"))
        self.assertEqual(selected["context_limits"]["context_length"], 65536)
        self.assertTrue(selected["catalog"]["fresh"])
        self.assertTrue(selected["inference_allowed"])
        self.assertIsNone(selected["resolved_upstream_model"])
        for change in ("paid", "no_tools", "small_context", "stale", "absent"):
            source = catalog()
            row = next(row for row in source["data"] if row["id"] == gateway.REVIEWED_MODELS["nemotron"])
            if change == "paid":
                row["pricing"]["request"] = "0.001"
            elif change == "no_tools":
                row["supported_parameters"] = []
            elif change == "small_context":
                row["context_length"] = 0
            elif change == "stale":
                source["fetched_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()
            else:
                source["data"].remove(row)
            with self.subTest(change=change), self.assertRaises(policy.ModelPolicyError):
                policy.select_model("gateway:nemotron", "workspace", snapshot=source)

    def test_offline_gateway_plan_neither_loads_catalog_nor_resolves_secret(self):
        with patch.object(policy, "load_catalog", side_effect=AssertionError("No catalog network")), \
                patch.object(gateway, "resolve_credential", side_effect=AssertionError("No credential read")):
            selected = policy.select_model("gateway:omni", "workspace", offline=True)
        self.assertFalse(selected["verified"])
        self.assertFalse(selected["inference_allowed"])
        self.assertEqual(selected["configured_fallbacks"], [])

    def test_native_model_selection_does_not_read_gateway_configuration(self):
        with patch.object(gateway, "load_config", side_effect=AssertionError("Native must be independent")):
            result = execution_backend.select_native_model("sonnet", profile="workspace", offline=True)
            self.assertEqual(result["model"], "sonnet")
            for model in ("gateway:nemotron", gateway.gateway_ref("nemotron")):
                with self.assertRaises(ValueError):
                    execution_backend.select_native_model(model, profile="workspace", offline=True)

    def test_native_environment_removes_gateway_setup_but_preserves_native_transport(self):
        source = {gateway.CONFIG_ENV: str(self.path), "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET": "synthetic-gateway-secret",
                  "CLAUDE_CODE_OAUTH_TOKEN": "synthetic-native-token", "HTTPS_PROXY": "http://native-proxy.invalid",
                  "ANTHROPIC_BASE_URL": "http://127.0.0.1:18084", "OPENROUTER_API_KEY": "synthetic-provider-key"}
        actual = execution_backend.native_environment(source)
        self.assertEqual(actual["CLAUDE_CODE_OAUTH_TOKEN"], "synthetic-native-token")
        self.assertEqual(actual["HTTPS_PROXY"], "http://native-proxy.invalid")
        for key in (gateway.CONFIG_ENV, "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET", "ANTHROPIC_BASE_URL", "OPENROUTER_API_KEY"):
            self.assertNotIn(key, actual)
        self.assertNotIn("synthetic-gateway-secret", json.dumps(actual))

    def test_broken_optional_gateway_config_does_not_block_native_launch(self):
        self.config.pop("connection_id")
        self.write_config()
        actual = execution_backend.native_environment({gateway.CONFIG_ENV: str(self.path),
            "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET": "synthetic-gateway-secret", "HOME": str(self.root)})
        self.assertEqual(actual["HOME"], str(self.root))
        self.assertNotIn(gateway.CONFIG_ENV, actual)
        self.assertNotIn("synthetic-gateway-secret", json.dumps(actual))


@unittest.skipIf(client is None, "FCC Python is required for the actual launcher contract")
class GatewayLauncherIntegrationTests(GatewayFixture):
    def test_gateway_launcher_never_reads_saved_provider_credentials(self):
        with patch.dict(os.environ, {"CLAUDE_HARNESS_MODEL": gateway.gateway_ref("nemotron"),
                         "PORT": "18123", "ANTHROPIC_AUTH_TOKEN": "secret", "OPENROUTER_API_KEY": "secret",
                         "MODEL_FALLBACKS": "openrouter/paid"}), \
                patch.object(client, "managed_env_path", side_effect=AssertionError("Saved keys must not be read")):
            settings = client.read_settings()
        self.assertEqual(settings.port, 18123)
        self.assertEqual(settings.proxy_auth_token, "freecc")
        self.assertIsNone(settings.model_fallbacks)

    def test_gateway_worker_does_not_inherit_gateway_key_or_ambient_proxy(self):
        base = {"CLAUDE_HARNESS_MODEL": gateway.gateway_ref("nemotron"), "CLAUDE_HARNESS_CURRENT_RUN_ID": "gateway-test",
                gateway.CONFIG_ENV: str(self.path), "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET": "synthetic-gateway-secret",
                "HTTP_PROXY": "http://proxy.invalid", "https_proxy": "http://proxy.invalid",
                "ALL_PROXY": "socks5://proxy.invalid", "NO_PROXY": "", "CLAUDE_CODE_USE_GATEWAY": "1"}
        actual = client.build_harness_env(proxy_root_url="http://127.0.0.1:18084", auth_token="freecc", base_env=base)
        self.assertNotIn("CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET", actual)
        self.assertNotIn("synthetic-gateway-secret", json.dumps(actual))
        self.assertTrue(all(key.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"} for key in actual))
        self.assertNotIn("CLAUDE_CODE_USE_GATEWAY", actual)
        self.assertEqual(actual["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18084")
        self.assertIn("127.0.0.1", actual["NO_PROXY"])
        self.assertIn(gateway.gateway_ref("nemotron"), actual["ANTHROPIC_CUSTOM_HEADERS"])

    def test_ordinary_fcc_worker_removes_gateway_key_even_when_optional_config_is_broken(self):
        self.config.pop("connection_id")
        self.write_config()
        source = {"CLAUDE_HARNESS_MODEL": "open_router/" + gateway.REVIEWED_MODELS["nemotron"],
                  "CLAUDE_HARNESS_CURRENT_RUN_ID": "ordinary-no-gateway", gateway.CONFIG_ENV: str(self.path),
                  "CLAUDE_HARNESS_GATEWAY_FIXTURE_SECRET": "synthetic-gateway-secret"}
        actual = client.build_harness_env(proxy_root_url="http://127.0.0.1:18082", auth_token="freecc", base_env=source)
        self.assertFalse(any(key.startswith("CLAUDE_HARNESS_GATEWAY_") for key in actual))
        self.assertNotIn("synthetic-gateway-secret", json.dumps(actual))
        self.assertEqual(actual["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18082")


class GatewayProxyPreflightTests(GatewayFixture):
    def setUp(self):
        super().setUp()
        self.selected = self.selection()
        self.marker = {"harness": "victron-claude", "vision_adapter": True,
            "context_admission_policy": 1, "model_routing_protocol": 1,
            "routing_headers": ["X-Harness-Model", "X-Harness-Run-ID"], "configured_fallbacks": [],
            "gateway_only": True, "gateway_model_protocol": 1,
            "gateway_config_sha256": self.selected["gateway_config_sha256"]}
        self.redirect = False
        self.paths = []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                owner.paths.append(self.path)
                self.send_response(302 if owner.redirect else 200)
                if owner.redirect:
                    self.send_header("Location", "https://must-not-be-contacted.invalid/")
                self.end_headers()
                if not owner.redirect:
                    self.wfile.write(json.dumps(owner.marker).encode())
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_preflight_checks_binding_and_uses_direct_loopback(self):
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
            result = RUNNER["proxy_preflight"](self.server.server_port, self.selected)
        self.assertTrue(result["gateway_only"])
        self.assertEqual(self.paths, ["/_harness/status"])
        self.config["base_url"] = "http://127.0.0.1:20139/v1"
        self.write_config()
        with self.assertRaisesRegex(ValueError, "changed"):
            RUNNER["proxy_preflight"](self.server.server_port, self.selected)

    def test_proxy_cannot_cross_normal_local_and_gateway_modes(self):
        for change in ({"gateway_only": False}, {"gateway_model_protocol": 2}, {"gateway_config_sha256": "b" * 64}):
            with self.subTest(change=change), patch.dict(self.marker, change), self.assertRaises(ValueError):
                RUNNER["proxy_preflight"](self.server.server_port, self.selected)
        with self.assertRaises(ValueError):
            RUNNER["proxy_preflight"](self.server.server_port, {"fcc_model": "open_router/" + gateway.REVIEWED_MODELS["nemotron"]})

    def test_preflight_never_follows_redirects(self):
        self.redirect = True
        with self.assertRaisesRegex(ValueError, "redirect"):
            RUNNER["proxy_preflight"](self.server.server_port, self.selected)
        self.assertEqual(self.paths, ["/_harness/status"])

    def test_completed_runner_retains_gateway_metrics_without_accepting_model_report(self):
        shutil.copy2(ROOT / "WORKER_CONTRACT.md", self.root / "WORKER_CONTRACT.md")
        shutil.copytree(ROOT / "instructions", self.root / "instructions")
        shutil.copytree(ROOT / "reporting", self.root / "reporting", ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "mcp.workspace.json").write_text('{"mcpServers":{}}')
        catalog_path = self.root / "catalog.json"
        catalog_path.write_text(json.dumps(catalog()))
        health_path = self.root / "health.jsonl"
        fixture = self.root / "worker"
        fixture.write_text("#!" + sys.executable + "\n" + "import json, os, pathlib, sys\n" +
            "sys.path.insert(0, " + repr(str(ROOT / "lib")) + ")\n" +
            "import model_policy, run_reports\n" +
            "sys.stdin.read()\n" +
            "event = {\"kind\":\"proxy_request\",\"request_kind\":\"inference\",\"run_id\":os.environ['CLAUDE_HARNESS_CURRENT_RUN_ID'],"
            "\"request_observation_id\":\"1234567890abcdef\",\"alias\":\"gateway:nemotron\","
            "\"fcc_model\":os.environ['CLAUDE_HARNESS_MODEL'],\"status\":\"http_response\",\"http_status\":200,"
            "\"response_state\":\"complete\",\"response_body_complete\":True,\"response_terminal_observed\":True,"
            "\"gateway_attempt_count\":1,\"gateway_dispatch_observed\":True}\n" +
            "model_policy.record_health(event, path=pathlib.Path(" + repr(str(health_path)) + "))\n" +
            "run_reports.store_report(pathlib.Path(os.environ['HARNESS_RUN_DIR']), "
            "{'outcome':'succeeded','summary':'Fixture completed','evidence':['synthetic transport'], 'changes':[], 'blockers':[]})\n" +
            "print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'Fixture done'}))\n")
        fixture.chmod(0o700)
        args = RUNNER["parser"]().parse_args(["run", "--backend", "fcc", "--model", "gateway:nemotron", "--profile", "workspace",
            "--workdir", str(self.root), "--executable", str(fixture), "--prompt", "Synthetic test only",
            "--catalog-file", str(catalog_path), "--proxy-port", str(self.server.server_port)])
        execute = RUNNER["run_task"]
        with patch.dict(execute.__globals__, {"ROOT": self.root}), \
                patch.object(policy, "DEFAULT_HEALTH", health_path), redirect_stdout(io.StringIO()):
            result = execute(args)
        self.assertEqual(result, 0)
        paths = list(self.root.glob(".runs/*/status.json"))
        self.assertEqual(len(paths), 1)
        status = json.loads(paths[0].read_text())
        self.assertFalse(status["independently_accepted"])
        receipt = status["transport_observations"]
        self.assertEqual(receipt["gateway_attempt_metrics"]["linked_request_attempt_total"], 1)
        self.assertFalse(receipt["task_acceptance_changed"])
        self.assertNotIn("synthetic-gateway-secret", json.dumps(status))


class GatewayControllerAndCliTests(unittest.TestCase):
    def test_existing_other_mode_is_never_reused_or_restarted(self):
        for state in ({"port": 18084, "local_only": True}, {"port": 18084, "gateway_only": False}):
            with patch.object(proxy_control, "read_state", return_value=state), \
                    patch.object(proxy_control, "running", return_value=True), \
                    patch.object(proxy_control.subprocess, "Popen") as popen, self.assertRaises(RuntimeError):
                proxy_control.start(18084, gateway_only=True)
            popen.assert_not_called()
        with self.assertRaises(ValueError):
            proxy_control.start(18084, local_only=True, gateway_only=True)

    def test_health_cli_is_read_only_and_returns_clean_validation_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing-health.jsonl"
            result = subprocess.run([sys.executable, str(ROOT / "lib/model_policy.py"), "health", "--health-path", str(missing)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["source"]["status"], "missing")
            self.assertFalse(missing.exists())
            for option in (["--limit", "0"], ["--model", "SECRET_INVALID_MODEL"]):
                bad = subprocess.run([sys.executable, str(ROOT / "lib/model_policy.py"), "health", *option],
                                     capture_output=True, text=True, timeout=10)
                self.assertEqual(bad.returncode, 2)
                self.assertNotIn("Traceback", bad.stderr)
                self.assertNotIn("SECRET_INVALID_MODEL", bad.stdout + bad.stderr)
                self.assertIn("error", json.loads(bad.stdout))


if __name__ == "__main__":
    unittest.main()
