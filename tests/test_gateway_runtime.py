"""Gateway transport is fixed-route, one-dispatch and separate from cloud/local."""
import asyncio
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import httpx2
import gateway_policy as policy
import gateway_runtime as runtime
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app
from model_policy import select_model
if __package__:
    from .test_model_policy import snapshot
else:
    from test_model_policy import snapshot

SECRET = "synthetic-gateway-key-never-record"
CONNECTION_ID = "11111111-1111-4111-8111-111111111111"


class GatewayFixture:
    def fixture(self, port=20128):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.directory.chmod(0o700)
        self.path = self.directory / "gateway.json"
        self.config_value = {"schema_version": 1, "provider": "omniroute", "base_url": f"http://127.0.0.1:{port}/v1",
            "connection_id": CONNECTION_ID,
            "routes": {name: policy.gateway_model(name) for name in ("omni", "nemotron")},
            "auth": {"env": "CLAUDE_HARNESS_GATEWAY_RUNTIME_TEST_KEY"}}
        self.save_config()
        self.enterContext(patch.dict(os.environ, {"CLAUDE_HARNESS_GATEWAY_RUNTIME_TEST_KEY": SECRET,
                                                  policy.CONFIG_ENV: str(self.path)}))
        self.config = policy.load_config(self.path)
        self.selected = self.select("nemotron")

    def save_config(self):
        self.path.write_text(json.dumps(self.config_value))
        self.path.chmod(0o600)

    def select(self, alias):
        return policy.bind_selection(select_model(alias, "workspace", snapshot=snapshot()), "gateway:" + alias,
                                     config_path=self.path)


class GatewayTransportTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture()

    def request(self, selection=None, *, url=None, **updates):
        selected = selection or self.selected
        return httpx2.Request("POST", url or self.config["base_url"] + "/chat/completions",
                              json={"model": selected["gateway_runtime"]["model"], "messages": [], **updates},
                              headers={"Authorization": "wrong", "Cookie": "ambient=must-not-pass"})

    async def test_exact_route_and_credential_replace_ambient_headers_once(self):
        seen = []
        async def handler(request):
            seen.append(request)
            return httpx2.Response(200, headers={"x-omniroute-provider": "openrouter", "x-omniroute-model": self.selected["catalog_id"]}, content=b"body")
        transport = runtime.GatewayTransport(self.config, transport=httpx2.MockTransport(handler))
        with runtime.request_scope(self.selected) as metrics:
            response = await transport.handle_async_request(self.request())
            self.assertEqual(await response.aread(), b"body")
            repeated = await transport.handle_async_request(self.request())
        self.assertEqual(repeated.status_code, 400)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].headers["authorization"], "Bearer " + SECRET)
        self.assertEqual(seen[0].headers["x-omniroute-connection"], CONNECTION_ID)
        self.assertNotIn("cookie", seen[0].headers)
        self.assertEqual(metrics["gateway_attempt_count"], 1)
        self.assertTrue(metrics["gateway_retry_blocked"])
        self.assertNotIn(SECRET, json.dumps(metrics))

    async def test_missing_duplicate_and_wrong_route_headers_hide_body(self):
        variants = [[], [("x-omniroute-provider", "other"), ("x-omniroute-model", self.selected["catalog_id"])],
                    [("x-omniroute-provider", "openrouter"), ("x-omniroute-model", "paid-model")],
                    [("x-omniroute-provider", "openrouter"), ("x-omniroute-provider", "openrouter"), ("x-omniroute-model", self.selected["catalog_id"])]]
        for headers in variants:
            async def handler(request):
                return httpx2.Response(200, headers=headers, content=SECRET.encode())
            transport = runtime.GatewayTransport(self.config, transport=httpx2.MockTransport(handler))
            with runtime.request_scope(self.selected) as metrics:
                response = await transport.handle_async_request(self.request())
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(SECRET, (await response.aread()).decode())
            self.assertEqual(metrics["gateway_route_metadata"], "missing_or_mismatch")

    async def test_errors_and_redirects_are_sanitized_and_not_followed(self):
        for status in (302, 429, 500):
            seen = []
            async def handler(request):
                seen.append(request)
                return httpx2.Response(status, headers={"location": "https://example.invalid/" + SECRET, "retry-after": "90"}, content=SECRET.encode())
            transport = runtime.GatewayTransport(self.config, transport=httpx2.MockTransport(handler))
            with runtime.request_scope(self.selected) as metrics:
                response = await transport.handle_async_request(self.request())
            self.assertEqual(len(seen), 1)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(SECRET, (await response.aread()).decode())
            self.assertNotIn("location", response.headers)
            self.assertNotIn("retry-after", response.headers)
            self.assertEqual(metrics["gateway_http_status"], status)
            self.assertEqual(metrics["gateway_retry_after_seconds"], 90)
            self.assertIsInstance(metrics["gateway_retry_after_observed_at"], float)

    async def test_no_scope_bad_endpoint_model_and_config_never_dispatch(self):
        seen = []
        async def handler(request):
            seen.append(request)
            return httpx2.Response(200)
        transport = runtime.GatewayTransport(self.config, transport=httpx2.MockTransport(handler))
        self.assertEqual((await transport.handle_async_request(self.request())).status_code, 400)
        duplicated = httpx2.Request("POST", self.config["base_url"] + "/chat/completions",
            content=('{"model":"paid","model":' + json.dumps(self.selected["gateway_runtime"]["model"]) + '}').encode())
        for request in (self.request(url="https://example.invalid/v1/chat/completions"),
                        self.request(model="paid"), self.request(provider={"order": ["other"]}), duplicated):
            with runtime.request_scope(self.selected):
                self.assertEqual((await transport.handle_async_request(request)).status_code, 400)
        self.config_value["base_url"] = "http://127.0.0.1:20129/v1"
        self.save_config()
        with runtime.request_scope(self.selected):
            self.assertEqual((await transport.handle_async_request(self.request())).status_code, 400)
        self.assertEqual(seen, [])

    async def test_network_failure_is_bounded_and_does_not_leak_error(self):
        async def handler(request):
            raise httpx2.ConnectError(SECRET)
        transport = runtime.GatewayTransport(self.config, transport=httpx2.MockTransport(handler))
        with runtime.request_scope(self.selected) as metrics:
            response = await transport.handle_async_request(self.request())
        self.assertEqual(metrics["gateway_transport_status"], "network_error")
        self.assertNotIn(SECRET, (await response.aread()).decode())

    async def test_concurrent_scopes_preserve_route_and_attempt_evidence(self):
        seen = []
        async def handler(request):
            value = json.loads(await request.aread())
            seen.append(value["model"])
            await asyncio.sleep(0)
            return httpx2.Response(200, headers={"x-omniroute-provider": "openrouter", "x-omniroute-model": value["model"]})
        transport = runtime.GatewayTransport(self.config, transport=httpx2.MockTransport(handler))
        async def run(alias):
            selection = self.select(alias)
            with runtime.request_scope(selection) as metrics:
                response = await transport.handle_async_request(self.request(selection))
            self.assertEqual(response.status_code, 200)
            return metrics
        results = await asyncio.gather(run("omni"), run("nemotron"))
        self.assertEqual(len(seen), 2)
        self.assertEqual([row["gateway_attempt_count"] for row in results], [1, 1])
        self.assertNotEqual(results[0]["gateway_reported_model"], results[1]["gateway_reported_model"])
        self.assertIsNone(runtime._CURRENT.get())


class GatewayMiddlewareTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture()

    async def test_mode_and_changed_configuration_fail_before_dispatch(self):
        async def app(*_args):
            self.fail("A rejected route must never reach FCC")
        async def receive():
            return {"type": "http.request", "body": b'{"model":"haiku","messages":[],"max_tokens":16}'}
        cases = [("open_router/cohere/north-mini-code:free", self.config, None), (self.selected["fcc_model"], None, None),
                 (self.selected["fcc_model"], None, {"fcc_model": "ollama/managed"})]
        for route, gateway_config, local_selection in cases:
            sent = []
            async def send(value):
                sent.append(value)
            scope = {"type": "http", "method": "POST", "path": "/v1/messages", "headers": [
                (b"x-harness-model", route.encode()), (b"x-harness-run-id", b"gateway-mode-test")]}
            await ModelRoutingMiddleware(app, selector=lambda *_a, **_k: self.selected,
                gateway_config=gateway_config, local_selection=local_selection)(scope, receive, send)
            self.assertEqual(sent[0]["status"], 400)
        self.config_value["base_url"] = "http://127.0.0.1:20129/v1"
        self.save_config()
        sent = []
        scope["headers"][0] = (b"x-harness-model", self.selected["fcc_model"].encode())
        await ModelRoutingMiddleware(app, selector=lambda *_a, **_k: self.selected,
            gateway_config=self.config)(scope, receive, send)
        self.assertEqual(sent[0]["status"], 400)


class GatewaySettingsTests(GatewayFixture, unittest.TestCase):
    def setUp(self):
        self.fixture()

    def test_settings_have_no_cloud_credentials_or_ambient_fallbacks(self):
        from free_claude_code.application.routing import ModelRouter
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": SECRET, "MODEL_FALLBACKS": "open_router/paid", "ANTHROPIC_AUTH_TOKEN": "other"}):
            settings = runtime.gateway_settings(self.config)
        self.assertEqual(settings.providers["open_router"].api_keys, ())
        self.assertEqual(settings.custom_providers[0].api_keys, ())
        self.assertEqual(len(settings.custom_providers), 1)
        self.assertEqual(settings.proxy_auth_token, "freecc")
        self.assertIsNone(settings.model_fallbacks)
        for alias in ("haiku", "sonnet", "opus"):
            self.assertEqual(ModelRouter(settings).resolve(alias).primary.provider_id, policy.CUSTOM_PROVIDER_ID)
        self.assertNotIn(SECRET, settings.model_dump_json())

    def test_projection_matches_custom_provider_policy_and_strips_effort(self):
        from free_claude_code.core.anthropic import MessagesRequest
        from free_claude_code.core.reasoning import DEFAULT_REASONING_POLICY
        from free_claude_code.providers.custom import CustomProvider
        from free_claude_code.providers.runtime.config import build_custom_provider_config
        from free_claude_code.providers.admission_registry import ProviderAdmissionRegistry
        from free_claude_code.providers.admission_policy import ProviderAdmissionLimits
        settings = runtime.gateway_settings(self.config)
        definition = settings.custom_providers[0]
        registry = ProviderAdmissionRegistry(ProviderAdmissionLimits.from_settings(settings))
        provider = CustomProvider(build_custom_provider_config(definition, settings), definition=definition, admission=registry.get(policy.CUSTOM_PROVIDER_ID))
        payload = {"model": self.selected["fcc_model"], "max_tokens": 100, "messages": [{"role": "user", "content": "test"}],
                   "thinking": {"type": "enabled", "budget_tokens": 50}, "output_config": {"effort": "high"}}
        actual = runtime.preview_request(payload, self.selected)
        request = MessagesRequest.model_validate({**payload, "model": self.selected["gateway_runtime"]["model"], "thinking": None, "output_config": {}})
        expected = provider._chat._behavior.build_messages_body(request, reasoning=DEFAULT_REASONING_POLICY)
        self.assertEqual(actual, expected)
        asyncio.run(provider.cleanup())


class SyntheticGateway(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, value, self.headers.get("Authorization"),
                                     self.headers.get("X-OmniRoute-Connection")))
        status = getattr(self.server, "response_status", 200)
        if status != 200:
            body = json.dumps({"error": SECRET}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Retry-After", "9999999999")
            self.end_headers()
            self.wfile.write(body)
            return
        chunks = [{"id": "synthetic", "object": "chat.completion.chunk", "model": value["model"],
                   "choices": [{"index": 0, "delta": {"role": "assistant", "content": "gateway response"}, "finish_reason": None}]},
                  {"id": "synthetic", "object": "chat.completion.chunk", "model": value["model"],
                   "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
        body = ("".join("data: " + json.dumps(row) + "\n\n" for row in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-OmniRoute-Provider", "openrouter")
        self.send_header("X-OmniRoute-Model", value["model"])
        self.end_headers()
        self.wfile.write(body)


class GatewayRuntimeTests(GatewayFixture, unittest.TestCase):
    def test_actual_fcc_custom_provider_roundtrip_uses_only_loopback_gateway(self):
        from starlette.testclient import TestClient
        from free_claude_code.config.loader import ManagedConfigStore
        server = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticGateway)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.fixture(server.server_port)
        health = self.directory / "health.jsonl"
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1"}), \
                patch.object(ManagedConfigStore, "initialize", side_effect=AssertionError("No saved config")):
            settings = runtime.gateway_settings(self.config)
            app = build_inference_app(settings, runtime_factory=runtime.runtime_factory(self.config))
            wrapped = ModelRoutingMiddleware(app, selector=lambda *_a, **_k: self.selected,
                                             gateway_config=self.config, health_path=health)
            with TestClient(wrapped) as client:
                headers = {"authorization": "Bearer freecc", "x-harness-model": self.selected["fcc_model"], "x-harness-run-id": "gateway-runtime"}
                body = {"model": "haiku", "max_tokens": 100, "stream": True,
                        "messages": [{"role": "user", "content": "test"}]}
                counted = client.post("/v1/messages/count_tokens", headers=headers, json=body)
                self.assertEqual(counted.status_code, 200, counted.text)
                self.assertEqual(server.requests, [])
                response = client.post("/v1/messages", headers=headers, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("gateway response", response.text)
                self.assertIn("event: message_stop", response.text)
                self.assertEqual(set(app.state.services.requests._current.initialized), {policy.CUSTOM_PROVIDER_ID})
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(server.requests[0][0], "/v1/chat/completions")
        self.assertEqual(server.requests[0][1]["model"], policy.gateway_model("nemotron"))
        self.assertEqual(server.requests[0][2], "Bearer " + SECRET)
        self.assertEqual(server.requests[0][3], CONNECTION_ID)
        rows = [json.loads(row) for row in health.read_text().splitlines()]
        self.assertEqual(rows[-1]["gateway_attempt_count"], 1)
        self.assertEqual(rows[-1]["gateway_route_metadata"], "matched")
        self.assertEqual(rows[-1]["response_state"], "complete")
        self.assertTrue(rows[-1]["response_body_complete"])
        self.assertTrue(rows[-1]["response_terminal_observed"])
        self.assertIsNone(rows[-1]["resolved_upstream_model"])
        self.assertNotIn(SECRET, health.read_text())
        self.assertEqual(rows[0]["request_observation_id"], rows[1]["request_observation_id"])
        self.assertNotEqual(rows[0]["request_observation_id"], rows[2]["request_observation_id"])


class GatewayRuntimeFailureTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    async def test_actual_fcc_error_has_one_dispatch_and_never_sleeps_for_retry_after(self):
        import httpx
        server = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticGateway)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.fixture(server.server_port)
        health = self.directory / "health.jsonl"
        for status in (429, 503):
            with self.subTest(status=status):
                server.response_status = status
                count = len(server.requests)
                settings = runtime.gateway_settings(self.config)
                app = build_inference_app(settings, runtime_factory=runtime.runtime_factory(self.config))
                wrapped = ModelRoutingMiddleware(app, selector=lambda *_a, **_k: self.selected,
                    gateway_config=self.config, health_path=health)
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped),
                                                 base_url="http://testserver") as client:
                        started = time.monotonic()
                        response = await asyncio.wait_for(client.post("/v1/messages", headers={
                            "authorization": "Bearer freecc", "x-harness-model": self.selected["fcc_model"],
                            "x-harness-run-id": "gateway-error"}, json={"model": "haiku", "max_tokens": 100,
                            "messages": [{"role": "user", "content": "test"}]}), timeout=3)
                        self.assertLess(time.monotonic() - started, 3)
                        self.assertGreaterEqual(response.status_code, 400, response.text)
                        self.assertNotIn(SECRET, response.text)
                self.assertEqual(len(server.requests) - count, 1)
                event = json.loads(health.read_text().splitlines()[-1])
                self.assertEqual(event["gateway_http_status"], status)
                self.assertEqual(event["gateway_retry_after_seconds"], 86400)
                self.assertEqual(event["gateway_attempt_count"], 1)
                self.assertFalse(event["gateway_retry_blocked"])
                self.assertEqual(event["gateway_transport_status"], "http_error")
                self.assertNotIn(SECRET, health.read_text())
