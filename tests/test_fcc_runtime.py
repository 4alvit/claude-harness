"""Actual FCC inference runtime against a synthetic loopback OpenRouter server.

Only the provider's destination and model catalog are fixtures. HTTP routing,
authentication, token counting, conversion, streaming and provider cleanup use
the reviewed installed package. No public provider or user configuration is used.
"""
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, harness_settings
from model_policy import select_model
from free_claude_code.config.loader import ManagedConfigStore
from free_claude_code.config.provider_catalog import PROVIDER_CATALOG
from free_claude_code.config.loader import settings_from_env
from free_claude_code.runtime import bootstrap
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

if __package__:
    from .test_context_budget import png
    from .test_model_policy import snapshot
else:
    from test_context_budget import png
    from test_model_policy import snapshot


MODEL = "qwen/qwen3.8-27b:free"
TOKEN = "synthetic-runtime-token"


class SyntheticOpenRouter(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def respond(self, body, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append(("GET", self.path, None))
        if self.path != "/v1/models":
            self.send_error(404)
            return
        self.respond(json.dumps({"data": [{"id": MODEL, "supported_parameters": ["tools", "tool_choice"],
            "context_length": 256000, "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}}]}).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(("POST", self.path, payload))
        self.server.authorizations.append(self.headers.get("Authorization"))
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        chunks = [
            {"id": "synthetic-response", "object": "chat.completion.chunk", "model": MODEL,
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Synthetic answer"}, "finish_reason": None}]},
            {"id": "synthetic-response", "object": "chat.completion.chunk", "model": MODEL,
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"id": "synthetic-response", "object": "chat.completion.chunk", "model": MODEL, "choices": [],
             "usage": {"prompt_tokens": 23, "completion_tokens": 4, "total_tokens": 27}},
        ]
        encoded = [("data: " + json.dumps(chunk) + "\n\n").encode() for chunk in chunks]
        if self.server.pause_response:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            self.server.response_started.set()
            self.wfile.write(encoded[0])
            self.wfile.flush()
            self.server.release_response.wait(10)
            try:
                self.wfile.write(b"".join(encoded[1:]) + b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        self.respond(b"".join(encoded) + b"data: [DONE]\n\n", "text/event-stream")


class InferenceRuntimeTests(unittest.TestCase):
    def setUp(self):
        from free_claude_code.core.anthropic.conversion import AnthropicToOpenAIConverter as converter
        self.enterContext(patch.object(converter, "convert_messages", staticmethod(converter.convert_messages)))
        self.enterContext(patch.object(converter, "_victron_vision_adapter", getattr(converter, "_victron_vision_adapter", False), create=True))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.home = self.directory / "home"
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.enterContext(patch.object(bootstrap, "ApplicationRuntime", side_effect=AssertionError("No interactive runtime")))
        self.enterContext(patch.object(ManagedConfigStore, "initialize", side_effect=AssertionError("No config migration")))
        self.enterContext(patch.object(sqlite3, "connect", side_effect=AssertionError("No shared SQLite state")))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticOpenRouter)
        self.server.requests = []
        self.server.authorizations = []
        self.server.pause_response = False
        self.server.response_started = threading.Event()
        self.server.release_response = threading.Event()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        descriptor = replace(PROVIDER_CATALOG["open_router"], default_base_url=f"http://127.0.0.1:{self.server.server_port}/v1")
        self.enterContext(patch.dict(PROVIDER_CATALOG, {"open_router": descriptor}))
        self.catalog = snapshot()
        self.headers = {"authorization": "Bearer " + TOKEN, "x-harness-model": "open_router/" + MODEL,
                        "x-harness-run-id": "runtime-fixture", "anthropic-version": "2023-06-01"}
        self.settings = harness_settings(settings_from_env({
            "PROXY_AUTH_ENABLED": True, "ANTHROPIC_AUTH_TOKEN": TOKEN,
            "OPENROUTER_API_KEY": "synthetic-provider-key", "VOICE_NOTE_ENABLED": False,
            "MODEL_FALLBACKS": "open_router/openai/gpt-4o",
        }))

    def stop_server(self):
        self.server.release_response.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    @contextmanager
    def runtime(self):
        app, manager, wrapped = self.application()
        with TestClient(wrapped) as client:
            yield client, app, manager
        self.assertTrue(manager._closed)
        self.assertEqual(list(self.home.iterdir()), [])

    def application(self):
        def selector(name, profile, **options):
            return select_model(name, profile, snapshot=self.catalog, **options)
        app = build_inference_app(self.settings)
        manager = app.state.services.requests
        wrapped = ModelRoutingMiddleware(app, selector=selector, health_path=self.directory / "routing.jsonl")
        return app, manager, wrapped

    @staticmethod
    def payload(**updates):
        return {"model": "haiku", "max_tokens": 128, "messages": [{"role": "user", "content": "Synthetic question"}], **updates}

    def test_lifespan_has_only_inference_routes_and_no_interactive_state(self):
        with self.runtime() as (client, app, manager):
            self.assertEqual(set(app.openapi()["paths"]), {"/health", "/v1/messages", "/v1/messages/count_tokens"})
            self.assertEqual(client.get("/health").json(), {"status": "healthy"})
            self.assertEqual(client.head("/health").status_code, 204)
            for path in ("/admin", "/admin/api/config", "/v1/models", "/v1/responses", "/docs", "/openapi.json"):
                self.assertEqual(client.get(path).status_code, 403, path)
            with self.assertRaises(WebSocketDisconnect) as denied:
                with client.websocket_connect("/muse-code/ws"):
                    self.fail("WebSocket must never open")
            self.assertEqual(denied.exception.code, 1008)
            self.assertFalse(manager._current.runtime._providers)
            self.assertFalse(self.server.requests)

    def test_authentication_and_local_counting_do_not_dispatch_provider_requests(self):
        with self.runtime() as (client, _app, manager):
            for path in ("/v1/messages", "/v1/messages/count_tokens"):
                for token in (None, "Bearer incorrect"):
                    headers = dict(self.headers)
                    headers.pop("authorization")
                    if token is not None:
                        headers["authorization"] = token
                    response = client.post(path, headers=headers, json=self.payload())
                    self.assertEqual(response.status_code, 401, response.text)
            response = client.post("/v1/messages/count_tokens", headers=self.headers, json=self.payload())
            self.assertEqual(response.status_code, 200, response.text)
            self.assertGreater(response.json()["input_tokens"], 0)
            self.assertFalse(self.server.requests)
            self.assertEqual(manager._current.active_leases, 0)

    def test_real_provider_receives_one_routed_image_and_exact_tool_schema(self):
        image = png()
        payload = self.payload(messages=[
            {"role": "user", "content": "Read the synthetic image"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "tool-read", "name": "see", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tool-read", "content": [image]}]},
        ], tools=[{"name": "see", "description": "Synthetic inspection", "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}])
        with self.runtime() as (client, _app, manager):
            response = client.post("/v1/messages", headers=self.headers, json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["content"], [{"type": "text", "text": "Synthetic answer"}])
            posts = [body for method, _path, body in self.server.requests if method == "POST"]
            self.assertEqual(len(posts), 1)
            sent = posts[0]
            self.assertEqual(sent["model"], MODEL)
            self.assertEqual(sent["max_tokens"], 128)
            self.assertTrue(sent["stream"])
            self.assertEqual([tool["function"]["name"] for tool in sent["tools"]], ["see"])
            images = [part for row in sent["messages"] if isinstance(row.get("content"), list)
                      for part in row["content"] if part["type"] == "image_url"]
            self.assertEqual(images, [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + image["source"]["data"]}}])
            self.assertEqual(self.server.authorizations, ["Bearer synthetic-provider-key"])
            self.assertEqual(manager._current.active_leases, 0)
            provider = manager._current.runtime._providers[("open_router", 1)]
            self.assertFalse(provider._client.is_closed())
        self.assertTrue(provider._client.is_closed())

    def test_actual_default_output_reserve_matches_upstream_and_stream_releases_lease(self):
        from free_claude_code.config.constants import ANTHROPIC_DEFAULT_MAX_OUTPUT_TOKENS
        for entry in self.catalog["data"]:
            entry["top_provider"]["max_completion_tokens"] = 128000
        with self.runtime() as (client, _app, manager):
            for mode in ("missing", None, 0):
                payload = self.payload(stream=True)
                if mode == "missing":
                    del payload["max_tokens"]
                else:
                    payload["max_tokens"] = mode
                response = client.post("/v1/messages", headers=self.headers, json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("event: message_stop", response.text)
                self.assertIn("Synthetic answer", response.text)
                self.assertEqual(manager._current.active_leases, 0)
            posts = [body for method, _path, body in self.server.requests if method == "POST"]
            self.assertEqual(len(posts), 3)
            self.assertTrue(all(body["max_tokens"] == ANTHROPIC_DEFAULT_MAX_OUTPUT_TOKENS for body in posts))
            evidence = [json.loads(row) for row in (self.directory / "routing.jsonl").read_text().splitlines()]
            self.assertTrue(all(row["output_token_reserve"] == ANTHROPIC_DEFAULT_MAX_OUTPUT_TOKENS for row in evidence))

    def test_client_disconnect_releases_active_upstream_stream_without_replay(self):
        self.server.pause_response = True

        async def scenario():
            app, manager, wrapped = self.application()
            received_body = asyncio.Event()
            incoming = asyncio.Queue()
            await incoming.put({"type": "http.request", "body": json.dumps(self.payload(stream=True)).encode(), "more_body": False})

            async def send(message):
                if message["type"] == "http.response.body" and b"Synthetic answer" in message.get("body", b""):
                    received_body.set()

            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
                     "method": "POST", "scheme": "http", "path": "/v1/messages", "raw_path": b"/v1/messages", "query_string": b"",
                     "headers": [(key.encode(), value.encode()) for key, value in self.headers.items()] + [(b"content-type", b"application/json")],
                     "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 18083)}
            async with app.router.lifespan_context(app):
                task = asyncio.create_task(wrapped(scope, incoming.get, send))
                try:
                    await asyncio.wait_for(received_body.wait(), 5)
                    self.assertTrue(self.server.response_started.is_set())
                    self.assertEqual(manager._current.active_leases, 1)
                    await incoming.put({"type": "http.disconnect"})
                    await asyncio.wait_for(task, 5)
                    self.assertEqual(manager._current.active_leases, 0)
                    self.assertEqual(sum(method == "POST" for method, *_ in self.server.requests), 1)
                    provider = manager._current.runtime._providers[("open_router", 1)]
                finally:
                    self.server.release_response.set()
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(provider._client.is_closed())
            self.assertTrue(manager._closed)

        asyncio.run(scenario())
        self.assertFalse(list(self.home.iterdir()))


if __name__ == "__main__":
    unittest.main()
