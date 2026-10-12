"""Exercise actual FCC routing with hostile saved model aliases/fallbacks."""
from pathlib import Path
import asyncio
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from fcc_vision_server import FREE_MODEL, MAX_REQUEST_BYTES, ModelRoutingMiddleware, harness_settings
from free_claude_code.application.routing import ModelRouter
from free_claude_code.config.settings import Settings
from model_policy import ModelPolicyError, select_model
if __package__:
    from .test_model_policy import snapshot
else:
    from test_model_policy import snapshot


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.saved = Settings.model_validate({
            "MODEL": "open_router/openai/gpt-4o",
            "MODEL_FABLE": "open_router/anthropic/claude-opus-4",
            "MODEL_OPUS": "open_router/anthropic/claude-opus-4",
            "MODEL_SONNET": "open_router/anthropic/claude-sonnet-4",
            "MODEL_HAIKU": "open_router/anthropic/claude-haiku-4",
            "MODEL_FALLBACKS": "open_router/openai/gpt-4o,open_router/anthropic/claude-opus-4",
            "VOICE_NOTE_ENABLED": False,
        })

    def assert_free_only(self, route):
        self.assertEqual(route.primary.provider_id, "open_router")
        self.assertEqual(route.primary.provider_model, "openrouter/free")
        self.assertEqual(route.primary.provider_model_ref, FREE_MODEL)
        self.assertEqual(route.fallbacks, ())

    def test_explicit_free_model_drops_saved_paid_fallbacks(self):
        self.assertTrue(ModelRouter(self.saved).resolve(FREE_MODEL).fallbacks)
        self.assert_free_only(ModelRouter(harness_settings(self.saved)).resolve(FREE_MODEL))

    def test_all_claude_aliases_and_auxiliary_default_are_free(self):
        router = ModelRouter(harness_settings(self.saved))
        for incoming in ["fable", "opus", "sonnet", "haiku", "claude-opus-4-6", "claude-sonnet-4-6", "claude-haiku-4-5-20251001", "title-generation", "claude-instant-1"]:
            with self.subTest(model=incoming):
                self.assert_free_only(router.resolve(incoming))

    def test_settings_copy_leaves_saved_routes_unchanged(self):
        before = self.saved.model_dump()
        isolated = harness_settings(self.saved)
        self.assertEqual(self.saved.model_dump(), before)
        self.assertIsNot(isolated, self.saved)
        self.assertIsNone(isolated.model_fallbacks)
        self.assertFalse(isolated.enable_web_server_tools)
        for field in ["model", "model_fable", "model_opus", "model_sonnet", "model_haiku"]:
            self.assertEqual(getattr(isolated, field), FREE_MODEL)

    def test_explicit_selected_model_owns_aliases_without_paid_fallbacks(self):
        selected = "open_router/qwen/qwen3.8-27b:free"
        router = ModelRouter(harness_settings(self.saved, selected))
        for model in ["haiku", "sonnet", "opus", "title-generation", selected]:
            routed = router.resolve(model)
            self.assertEqual(routed.primary.provider_model_ref, selected)
            self.assertEqual(routed.fallbacks, ())


class MiddlewareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from free_claude_code.core.anthropic.conversion import AnthropicToOpenAIConverter as converter
        self.enterContext(patch.object(converter, "convert_messages", staticmethod(converter.convert_messages)))
        self.enterContext(patch.object(converter, "_victron_vision_adapter", getattr(converter, "_victron_vision_adapter", False), create=True))
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.health = Path(self.directory.name) / "health.jsonl"
        self.seen = []
        self.router = ModelRouter(harness_settings(Settings.model_validate({"VOICE_NOTE_ENABLED": False})))

    async def app(self, scope, receive, send):
        body = json.loads((await receive())["body"])
        await asyncio.sleep(0)
        self.seen.append(body)
        route = self.router.resolve(body["model"])
        self.assertEqual(route.fallbacks, ())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": json.dumps({"route": route.primary.provider_model_ref}).encode()})

    async def request(self, model="qwen", incoming="haiku", payload=None, headers=None, raw=None, path="/v1/messages"):
        selection = select_model(model, "workspace", offline=True)
        headers = headers if headers is not None else [(b"x-harness-model", selection["fcc_model"].encode()), (b"x-harness-run-id", ("test-" + model).encode())]
        scope = {"type": "http", "method": "POST", "path": path, "headers": headers}
        payload = payload if payload is not None else {"model": incoming, "max_tokens": 32000, "messages": [{"role": "user", "content": "synthetic"}]}
        async def receive():
            return {"type": "http.request", "body": raw if raw is not None else json.dumps(payload).encode(), "more_body": False}
        responses = []
        async def send(message):
            responses.append(message)
        def selector(name, profile, **kwargs):
            return select_model(name, profile, snapshot=snapshot(), **kwargs)
        await ModelRoutingMiddleware(self.app, selector=selector, health_path=self.health)(scope, receive, send)
        return responses

    async def test_concurrent_runs_do_not_change_each_other_or_global_aliases(self):
        rows = await asyncio.gather(self.request("qwen", "haiku"), self.request("north", "sonnet"), self.request("nemotron", "open_router/openai/gpt-4o"))
        for name, result in zip(["qwen", "north", "nemotron"], rows):
            self.assertEqual(result[0]["status"], 200)
            self.assertEqual(json.loads(result[1]["body"])["route"], select_model(name, "workspace", offline=True)["fcc_model"])
        self.assertEqual(self.router.resolve("haiku").primary.provider_model_ref, FREE_MODEL)
        events = [json.loads(line) for line in self.health.read_text().splitlines()]
        self.assertEqual(len(events), 6)
        self.assertTrue(all(row["resolved_upstream_model"] is None for row in events))

    async def test_missing_duplicate_unknown_headers_and_endpoint_do_not_dispatch(self):
        for headers in [[], [(b"x-harness-model", b"qwen")], [(b"x-harness-model", b"open_router/openai/gpt-4o"), (b"x-harness-run-id", b"test")], [(b"x-harness-model", b"qwen"), (b"x-harness-model", b"north"), (b"x-harness-run-id", b"test")]]:
            rows = await self.request(headers=headers)
            self.assertEqual(rows[0]["status"], 400)
        self.assertEqual((await self.request(path="/v1/responses"))[0]["status"], 403)
        self.assertEqual(self.seen, [])

    async def test_interactive_routes_and_websockets_never_reach_upstream(self):
        middleware = ModelRoutingMiddleware(self.app)
        async def receive():
            self.fail("Blocked endpoint must not consume a request body")
        for method in ("GET", "HEAD", "OPTIONS", "PUT", "DELETE"):
            for path in ("/", "/admin", "/code", "/v1/models", "/openapi.json", "/v1/messages"):
                with self.subTest(method=method, path=path):
                    responses = []
                    async def send(message):
                        responses.append(message)
                    await middleware({"type": "http", "method": method, "path": path}, receive, send)
                    self.assertEqual(responses[0]["status"], 403)
        responses = []
        async def send(message):
            responses.append(message)
        await middleware({"type": "websocket", "path": "/code/ws"}, receive, send)
        self.assertEqual(responses, [{"type": "websocket.close", "code": 1008}])
        self.assertEqual(self.seen, [])

    async def test_incompatible_image_extra_body_and_paid_server_tool_block(self):
        image = {"type": "image", "source": {"type": "base64", "data": "SECRET"}}
        base = {"model": "haiku", "messages": [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": [image]}]}]}
        self.assertEqual((await self.request("north", payload=base))[0]["status"], 400)
        for payload in [{"extra_body": {"models": ["paid"]}}, {"plugins": []}, {"tools": [{"type": "web_search_20250305", "name": "web_search"}]}, {"messages": [{"content": [{"type": "document"}]}]}]:
            self.assertEqual((await self.request(payload=payload))[0]["status"], 400)
        self.assertEqual(self.seen, [])
        self.assertFalse(self.health.exists())

    async def test_body_limits_and_invalid_json_block(self):
        self.assertEqual((await self.request(raw=b"x" * (MAX_REQUEST_BYTES + 1)))[0]["status"], 413)
        self.assertEqual((await self.request(raw=b"{SECRET"))[0]["status"], 400)
        self.assertEqual(self.seen, [])

    async def test_token_count_requests_keep_selected_route(self):
        for path, payload in [("/v1/messages/count_tokens", {"model": "sonnet", "messages": []})]:
            responses = await self.request("north", payload=payload, path=path)
            self.assertEqual(responses[0]["status"], 200)
            self.assertEqual(json.loads(responses[1]["body"])["route"], "open_router/cohere/north-mini-code:free")
        events = [json.loads(line) for line in self.health.read_text().splitlines()]
        self.assertEqual([row["request_kind"] for row in events], ["token_count", "token_count"])
        self.assertTrue(all(row["provider_dispatch_observed"] is None for row in events))


    async def test_context_overflow_never_dispatches_or_leaks_input(self):
        for payload in [
            {"model": "haiku", "max_tokens": 64001, "messages": []},
            {"model": "haiku", "max_tokens": 0, "messages": []},
            {"model": "haiku", "max_tokens": 32000, "system": "SECRET" * 23000, "messages": []},
            {"model": "haiku", "max_tokens": 32000, "messages": [{"role": "assistant", "content": "history"}, {"role": "user", "content": "SECRET" * 34000}]},
        ]:
            responses = await self.request("north", payload=payload)
            self.assertEqual(responses[0]["status"], 400)
            error = json.loads(responses[1]["body"])["error"]
            self.assertIn("context_budget", error)
            self.assertNotIn("SECRET", json.dumps(error))
        self.assertEqual(self.seen, [])
        self.assertNotIn("SECRET", self.health.read_text())
        events = [json.loads(line) for line in self.health.read_text().splitlines()]
        self.assertTrue(all(event["status"] == "rejected" for event in events))
        self.assertEqual(events[-1]["context_stage"], "continued")

    async def test_request_metrics_are_retained_without_content(self):
        responses = await self.request("north")
        self.assertEqual(responses[0]["status"], 200)
        event = json.loads(self.health.read_text().splitlines()[0])
        self.assertEqual(event["output_token_reserve"], 32000)
        self.assertEqual(event["context_length"], 256000)
        self.assertEqual(event["context_stage"], "initial")
        self.assertNotIn("synthetic", self.health.read_text())


if __name__ == "__main__":
    unittest.main()
