"""Local-only FCC routing, conservative admission and offline transport guards."""
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, local_harness_settings, preview_fcc_request
from free_claude_code.application.routing import ModelRouter
from free_claude_code.config.loader import ManagedConfigStore
from free_claude_code.runtime.provider_manager import ProviderRuntimeManager
from starlette.testclient import TestClient
from tests.test_local_model_policy import selection


class LocalMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.health = Path(temporary.name) / "health.jsonl"
        self.selected = selection()
        self.dispatched = []

    async def request(self, *, route=None, selected=None, payload=None, local=True):
        async def app(scope, receive, send):
            self.dispatched.append(json.loads((await receive())["body"]))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})
        output = []
        async def send(message):
            output.append(message)
        async def receive():
            return {"type": "http.request", "body": json.dumps(payload or {"model": "haiku", "messages": [{"role": "user", "content": "Inspect the file"}]}).encode()}
        scope = {"type": "http", "method": "POST", "path": "/v1/messages", "headers": [
            (b"x-harness-model", (route or self.selected["fcc_model"]).encode()), (b"x-harness-run-id", b"local-test")]}
        chosen = selected or self.selected
        def selector(*_args, **_kwargs):
            return chosen
        await ModelRoutingMiddleware(app, selector=selector, health_path=self.health,
                                     local_selection=self.selected if local else None)(scope, receive, send)
        return output

    async def test_local_defaults_output_and_routes_auxiliary_alias(self):
        result = await self.request()
        self.assertEqual(result[0]["status"], 200)
        self.assertEqual(self.dispatched[0]["model"], self.selected["fcc_model"])
        self.assertEqual(self.dispatched[0]["max_tokens"], 4096)

    async def test_cloud_and_arbitrary_local_routes_fail_before_selection(self):
        for route in ("open_router/openrouter/free", "north", "ollama/other"):
            self.assertEqual((await self.request(route=route))[0]["status"], 400)
        self.assertEqual(self.dispatched, [])

    async def test_local_request_cannot_use_cloud_proxy(self):
        self.assertEqual((await self.request(local=False))[0]["status"], 400)
        self.assertEqual(self.dispatched, [])

    async def test_changed_weight_or_context_binding_fails_closed(self):
        updated = deepcopy(self.selected)
        updated["local_config_sha256"] = "b" * 64
        self.assertEqual((await self.request(selected=updated))[0]["status"], 400)
        self.assertEqual(self.dispatched, [])

    async def test_request_budget_is_not_relaxed_for_local_inference(self):
        for updates in ({"max_tokens": 81920}, {"messages": [{"role": "user", "content": "x" * 40000}]}):
            payload = {"model": "sonnet", "max_tokens": 4096, "messages": [{"role": "user", "content": "short"}], **updates}
            result = await self.request(payload=payload)
            self.assertEqual(result[0]["status"], 400)
            details = json.loads(result[1]["body"])["error"]["context_budget"]
            self.assertEqual(details["measurement_scope"], "anthropic_and_fcc_ollama_projection")
        self.assertEqual(self.dispatched, [])

    async def test_output_defaults_never_coerce_booleans_or_float_zero(self):
        for value in (False, True, 0.0, "0"):
            result = await self.request(payload={"model": "haiku", "max_tokens": value,
                "messages": [{"role": "user", "content": "short"}]})
            self.assertEqual(result[0]["status"], 400)
        self.assertEqual(self.dispatched, [])


class LocalSettingsTests(unittest.TestCase):
    def test_stock_fcc_accepts_full_model_reference_without_changing_default(self):
        from free_claude_code.config.loader import settings_from_env
        from free_claude_code.cli.launchers.claude import _configure
        from free_claude_code.cli.launchers.runner import LaunchContext
        selected = selection()
        settings = settings_from_env({"MODEL": "open_router/openrouter/free"})
        route = ModelRouter(settings).resolve(selected["fcc_model"])
        self.assertEqual(route.primary.provider_model_ref, selected["fcc_model"])
        self.assertEqual(settings.model, "open_router/openrouter/free")
        context = LaunchContext("/synthetic/claude", settings, "http://127.0.0.1:8082", "synthetic", {"CLAUDE_CONFIG_DIR": "/synthetic/claude-config"}, None)
        arguments = ["--model", selected["fcc_model"]]
        prepared = _configure(context, arguments, None)
        self.assertEqual(prepared.command, ["/synthetic/claude", *arguments])
        self.assertEqual(prepared.env["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"], "1")

    def test_registration_uses_real_fcc_transaction_on_synthetic_config_only(self):
        from free_claude_code.config import loader, env_migrations
        from free_claude_code.config.env_files import dotenv_values_from_file
        import local_fcc_registration
        import local_model_runtime
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.env"
            values = {"FCC_CONFIG_SCHEMA": env_migrations.CONFIG_SCHEMA_VERSION,
                      "MODEL": "open_router/openrouter/free", "MODEL_HAIKU": "open_router/example/model",
                      "OPENROUTER_API_KEY": "synthetic-key", "ANTHROPIC_AUTH_TOKEN": "synthetic-token",
                      "UNKNOWN_SETTING": "preserve exactly"}
            env_migrations.atomic_write_managed_config(values, path=path)
            with patch.dict(os.environ, {}, clear=True), \
                    patch.object(loader, "managed_env_path", return_value=path), \
                    patch.object(loader, "config_lock_path", return_value=Path(directory) / "config.lock"), \
                    patch.object(loader, "atomic_write_managed_config", side_effect=lambda data, **_kwargs: env_migrations.atomic_write_managed_config(data, path=path)), \
                    patch.object(local_model_runtime, "verify_config", return_value={"base_url": local_model_runtime.BASE_URL, "model": local_model_runtime.MODEL}):
                result = local_fcc_registration.register()
            self.assertTrue(result["changed"])
            self.assertEqual(dotenv_values_from_file(path), {**values, "OLLAMA_BASE_URL": local_model_runtime.BASE_URL})

    def test_registration_diagnoses_old_schema_without_migrating_or_exposing_values(self):
        from free_claude_code.config import loader
        import local_fcc_registration
        import local_model_runtime
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.env"
            for schema, diagnostic in (("1", "schema 1; installed FCC requires schema 2"),
                                       ("synthetic-secret-schema", "unsupported schema")):
                original = (f"FCC_CONFIG_SCHEMA={schema}\nMODEL=open_router/openrouter/free\n"
                            "OPENROUTER_API_KEY=synthetic-private-value\n")
                path.write_text(original)
                with patch.object(loader, "managed_env_path", return_value=path), \
                        patch.object(loader, "config_lock_path", return_value=Path(directory) / "config.lock"), \
                        patch.object(loader.ManagedConfigStore, "initialize", side_effect=AssertionError("No implicit migration")), \
                        patch.object(loader.ManagedConfigStore, "commit", side_effect=AssertionError("No unsupported write")), \
                        patch.object(local_model_runtime, "verify_config", return_value={"base_url": local_model_runtime.BASE_URL, "model": local_model_runtime.MODEL}):
                    for check in (False, True):
                        with self.assertRaises(local_fcc_registration.RegistrationError) as caught:
                            local_fcc_registration.register(check=check)
                        self.assertIn(diagnostic, str(caught.exception))
                        self.assertNotIn("synthetic", str(caught.exception))
                        self.assertEqual(path.read_text(), original)

    def test_cloud_environment_is_not_loaded_and_all_aliases_stay_local(self):
        selected = selection()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic-secret", "OLLAMA_BASE_URL": "https://example.invalid", "MODEL_FALLBACKS": "open_router/openrouter/free", "ANTHROPIC_AUTH_TOKEN": "synthetic-other"}):
            settings = local_harness_settings(selected)
        self.assertEqual(settings.providers["open_router"].api_keys, ())
        self.assertEqual(settings.custom_providers, ())
        self.assertEqual(settings.proxy_auth_token, "freecc")
        self.assertTrue(settings.proxy_auth_enabled)
        self.assertEqual(settings.providers["ollama"].base_url, selected["local_runtime"]["base_url"])
        for alias in ("haiku", "sonnet", "opus", "fable", "title-generation"):
            route = ModelRouter(settings).resolve(alias)
            self.assertEqual(route.primary.provider_model_ref, selected["fcc_model"])
            self.assertEqual(route.fallbacks, ())

    def test_projected_body_matches_real_ollama_profile_and_disables_reasoning(self):
        from free_claude_code.core.anthropic.models import MessagesRequest
        from free_claude_code.core.reasoning import ReasoningPolicy
        from free_claude_code.providers.openai_chat.behavior import OpenAIChatBehavior
        from free_claude_code.providers.openai_chat.profiles import OPENAI_CHAT_PROFILES
        body = {"model": selection()["fcc_model"], "max_tokens": 4096, "messages": [{"role": "user", "content": "short"}], "tools": [{"name": "read", "input_schema": {"type": "object", "properties": {}}}]}
        projection = preview_fcc_request(body, local=True)
        real = OpenAIChatBehavior(OPENAI_CHAT_PROFILES["ollama"]).build_messages_body(MessagesRequest.model_validate(body), reasoning=ReasoningPolicy.off())
        self.assertEqual(projection, real)


class SyntheticOllama(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, payload, *, content_type="application/json"):
        body = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append(("GET", self.path, None))
        self.respond({"data": [{"id": self.server.model, "object": "model", "created": 0, "owned_by": "local"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(("POST", self.path, body))
        self.server.auth.append(self.headers.get("Authorization"))
        chunks = [
            {"id": "synthetic", "object": "chat.completion.chunk", "model": self.server.model, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "local response"}, "finish_reason": None}]},
            {"id": "synthetic", "object": "chat.completion.chunk", "model": self.server.model, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
        self.respond("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n", content_type="text/event-stream")


class LocalRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.selected = selection()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticOllama)
        self.server.model = self.selected["local_runtime"]["model"]
        self.server.requests, self.server.auth = [], []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.selected["local_runtime"]["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def test_real_fcc_runtime_discovers_only_ollama_and_counts_tokens_without_network(self):
        with patch.dict(os.environ, {"HTTP_PROXY": "", "HTTPS_PROXY": "", "ALL_PROXY": "", "http_proxy": "", "https_proxy": "", "all_proxy": "", "NO_PROXY": "*", "no_proxy": "*"}), \
                patch.object(ManagedConfigStore, "initialize", side_effect=AssertionError("No config migration")), \
                patch.object(ProviderRuntimeManager, "_start_pass", side_effect=AssertionError("No full provider discovery")):
            app = build_inference_app(local_harness_settings(self.selected))
            wrapped = ModelRoutingMiddleware(app, selector=lambda *_a, **_k: self.selected,
                local_selection=self.selected, health_path=Path(self.temporary.name) / "health.jsonl")
            with TestClient(wrapped) as client:
                headers = {"authorization": "Bearer freecc", "x-harness-model": self.selected["fcc_model"], "x-harness-run-id": "local-runtime"}
                body = {"model": "haiku", "max_tokens": 4096, "messages": [{"role": "user", "content": "short"}]}
                counted = client.post("/v1/messages/count_tokens", headers=headers, json=body)
                self.assertEqual(counted.status_code, 200, counted.text)
                self.assertGreater(counted.json()["input_tokens"], 0)
                self.assertEqual(self.server.requests, [])
                response = client.post("/v1/messages", headers=headers, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("local response", response.text)
                self.assertEqual(set(app.state.services.requests._current.initialized), {"ollama"})
        self.assertEqual([(method, path) for method, path, _ in self.server.requests], [("GET", "/v1/models"), ("POST", "/v1/chat/completions")])
        self.assertEqual(self.server.requests[-1][2]["model"], self.server.model)
        self.assertEqual(self.server.auth, ["Bearer ollama"])

    def test_network_guard_allows_only_exact_numeric_ollama_destination(self):
        # A fresh process contains the irreversible audit hook and any global
        # environment changes. No real model or external address is contacted.
        source = """
import json, os, socket, sys, tempfile, urllib.request
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from fcc_vision_server import install_local_network_guard
os.environ['HTTPS_PROXY'] = 'http://example.invalid:3128'
base = sys.argv[2]
install_local_network_guard(base)
assert 'HTTPS_PROXY' not in os.environ
assert json.load(urllib.request.urlopen(base + '/v1/models'))['data']
for action in (
    lambda: socket.getaddrinfo('example.invalid', 443),
    lambda: socket.gethostbyname('example.invalid'),
    lambda: socket.create_connection(('127.0.0.1', 1)),
    lambda: socket.create_connection(('192.0.2.1', 443)),
):
    try: action()
    except OSError: pass
    else: raise AssertionError('Unexpected network access')
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, local_harness_settings
from starlette.testclient import TestClient
chosen = json.loads(sys.argv[3])
with tempfile.TemporaryDirectory() as directory:
    app = ModelRoutingMiddleware(build_inference_app(local_harness_settings(chosen)),
        local_selection=chosen, selector=lambda *_a, **_k: chosen,
        health_path=Path(directory) / 'health.jsonl')
    with TestClient(app) as client:
        response = client.post('/v1/messages',
            headers={'authorization': 'Bearer freecc', 'x-harness-model': chosen['fcc_model'], 'x-harness-run-id': 'guarded-runtime'},
            json={'model': 'haiku', 'max_tokens': 4096, 'messages': [{'role': 'user', 'content': 'short'}]})
        assert response.status_code == 200, response.text
        assert 'local response' in response.text
"""
        result = subprocess.run([sys.executable, "-I", "-c", source,
            str(Path(__file__).resolve().parents[1] / "lib"), self.selected["local_runtime"]["base_url"], json.dumps(self.selected)],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
