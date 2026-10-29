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
import fcc_liveness_transport as owned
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
        with owned._COOLDOWN_LOCK:
            owned._MODEL_COOLDOWNS.clear()
            owned._RUN_COOLDOWNS.clear()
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

    async def test_context_pressure_forces_report_only_before_task_context_exhaustion(self):
        from context_budget import admit_request as actual_admit
        from fcc_vision_server import REPORT_TOOL_NAME
        payload = {"model": "haiku", "max_tokens": 32000, "system": "Report observed work accurately.",
            "tools": [
                {"name": "read_file", "description": "Read one authorized file.",
                 "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
                {"name": REPORT_TOOL_NAME, "description": "Publish the worker report.",
                 "input_schema": {"type": "object", "properties": {"outcome": {"type": "string"}},
                                  "required": ["outcome"], "additionalProperties": False}},
            ],
            "messages": [
                {"role": "user", "content": "Inspect the authorized target."},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "read-1",
                    "name": "read_file", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "read-1",
                    "content": "Observed bounded evidence."}]},
            ]}
        calls = 0
        def near_pressure(value, selected, **kwargs):
            nonlocal calls
            result = actual_admit(value, selected, **kwargs)
            calls += 1
            if calls == 1:
                return {**result, "estimated_remaining_tokens": 12000}
            return result
        with patch("fcc_vision_server.admit_request", side_effect=near_pressure):
            responses = await self.request("north", payload=payload)
        self.assertEqual(responses[0]["status"], 200)
        sent = self.seen[0]
        self.assertEqual([tool["name"] for tool in sent["tools"]], [REPORT_TOOL_NAME])
        self.assertEqual(sent["tool_choice"], {"type": "tool", "name": REPORT_TOOL_NAME})
        self.assertLessEqual(sent["max_tokens"], 4096)
        self.assertIn("Harness context is nearly exhausted", sent["system"])
        from fcc_vision_server import preview_fcc_request
        projected = preview_fcc_request(sent)
        self.assertEqual(projected["tool_choice"], {
            "type": "function", "function": {"name": REPORT_TOOL_NAME}})
        event = json.loads(self.health.read_text().splitlines()[0])
        self.assertEqual(event["context_pressure_mode"], "report_only")

    async def test_hard_context_overflow_retries_only_a_small_final_report(self):
        from fcc_vision_server import REPORT_TOOL_NAME
        payload = {"model": "haiku", "max_tokens": 32000, "system": "Report observed work.",
            "tools": [
                {"name": "read_file", "description": "x" * 190000,
                 "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
                {"name": REPORT_TOOL_NAME, "description": "Publish a report.",
                 "input_schema": {"type": "object", "properties": {"outcome": {"type": "string"}},
                                  "required": ["outcome"], "additionalProperties": False}},
            ],
            "messages": [
                {"role": "user", "content": "Inspect the authorized target."},
                {"role": "assistant", "content": "I read one file."},
                {"role": "user", "content": "Continue."},
            ]}
        responses = await self.request("north", payload=payload)
        self.assertEqual(responses[0]["status"], 200, responses)
        self.assertEqual([tool["name"] for tool in self.seen[0]["tools"]], [REPORT_TOOL_NAME])
        self.assertLessEqual(self.seen[0]["max_tokens"], 4096)
        event = json.loads(self.health.read_text().splitlines()[0])
        self.assertEqual(event["context_pressure_mode"], "report_only")

    async def test_successful_report_pressure_allows_only_a_short_final_response(self):
        from context_budget import admit_request as actual_admit
        from fcc_vision_server import REPORT_TOOL_NAME
        payload = {"model": "haiku", "max_tokens": 32000, "system": "Report observed work.",
            "tools": [{"name": REPORT_TOOL_NAME, "description": "Publish a report.",
                       "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}],
            "messages": [
                {"role": "user", "content": "Inspect the authorized target."},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "report-1",
                    "name": REPORT_TOOL_NAME, "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "report-1",
                    "content": [{"type": "text", "text": json.dumps({"ok": True, "recorded": True,
                        "outcome": "partial", "independently_verified": False})}]}]},
            ]}
        for tool_state in ("missing", "empty"):
            with self.subTest(tool_state=tool_state):
                self.seen.clear()
                if self.health.exists():
                    self.health.unlink()
                request_payload = dict(payload)
                request_payload["tools"] = [] if tool_state == "empty" else None
                if tool_state == "missing":
                    request_payload.pop("tools")
                calls = 0
                def near_pressure(value, selected, **kwargs):
                    nonlocal calls
                    result = actual_admit(value, selected, **kwargs)
                    calls += 1
                    if calls == 1:
                        return {**result, "estimated_remaining_tokens": 12000}
                    return result
                with patch("fcc_vision_server.admit_request", side_effect=near_pressure):
                    responses = await self.request("north", payload=request_payload)
                self.assertEqual(responses[0]["status"], 200)
                sent = self.seen[0]
                self.assertNotIn("tools", sent)
                self.assertLessEqual(sent["max_tokens"], 256)
                self.assertIn("already been recorded", sent["system"])
                event = json.loads(self.health.read_text().splitlines()[0])
                self.assertEqual(event["context_pressure_mode"], "final_response_only")

    async def test_initial_and_token_count_requests_never_enter_context_pressure_mode(self):
        from context_budget import admit_request as actual_admit
        from fcc_vision_server import REPORT_TOOL_NAME
        payload = {"model": "haiku", "max_tokens": 32000,
            "tools": [{"name": REPORT_TOOL_NAME, "description": "Publish a report.",
                       "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}],
            "messages": [{"role": "user", "content": "New task."}]}
        def low_headroom(value, selected, **kwargs):
            return {**actual_admit(value, selected, **kwargs), "estimated_remaining_tokens": 1000}
        with patch("fcc_vision_server.admit_request", side_effect=low_headroom):
            await self.request("north", payload=payload)
        self.assertEqual(self.seen[0]["tools"], payload["tools"])
        events = [json.loads(line) for line in self.health.read_text().splitlines()]
        self.assertNotIn("context_pressure_mode", events[0])

        self.seen.clear()
        self.health.unlink()
        count_payload = {"model": "haiku", "messages": [], "tools": payload["tools"]}
        with patch("fcc_vision_server.admit_request", side_effect=low_headroom):
            await self.request("north", payload=count_payload, path="/v1/messages/count_tokens")
        self.assertEqual(self.seen[0]["tools"], payload["tools"])
        count_events = [json.loads(line) for line in self.health.read_text().splitlines()]
        self.assertTrue(all("context_pressure_mode" not in event for event in count_events))

    async def test_request_metrics_are_retained_without_content(self):
        responses = await self.request("north")
        self.assertEqual(responses[0]["status"], 200)
        event = json.loads(self.health.read_text().splitlines()[0])
        self.assertEqual(event["output_token_reserve"], 32000)
        self.assertEqual(event["context_length"], 256000)
        self.assertEqual(event["context_stage"], "initial")
        self.assertNotIn("synthetic", self.health.read_text())

    async def test_bounded_auto_free_response_cap_is_preserved_on_the_routed_request(self):
        payload = {"model": "sonnet", "max_tokens": 16384,
                   "messages": [{"role": "user", "content": "synthetic"}]}
        responses = await self.request("north", payload=payload)
        self.assertEqual(responses[0]["status"], 200)
        self.assertEqual(self.seen[0]["model"], "open_router/cohere/north-mini-code:free")
        event = json.loads(self.health.read_text().splitlines()[0])
        self.assertEqual(event["catalog_id"], "cohere/north-mini-code:free")
        self.assertEqual(event["output_token_reserve"], 16384)
        self.assertNotIn("synthetic", self.health.read_text())

    async def test_middleware_automatically_builds_and_records_a_bounded_free_fallback(self):
        source = snapshot()
        source["sha256"] = "d" * 64
        selected = select_model("north", "workspace", snapshot=source)
        captured = []
        statuses = iter([503, 200])
        class Capture:
            def __init__(self):
                self.closes = 0
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                return owned.httpx2.Response(next(statuses), stream=owned.httpx2.ByteStream(b"synthetic"))
            async def aclose(self):
                self.closes += 1
        pools = []
        transport = owned.ObservedTransport(transport_factory=lambda: pools.append(Capture()) or pools[-1])
        async def app(scope, receive, send):
            await receive()
            upstream = await transport.handle_async_request(owned.httpx2.Request(
                "POST", "https://openrouter.ai/api/v1/chat/completions",
                json={"model": selected["catalog_id"], "max_tokens": 128,
                      "messages": [{"role": "user", "content": "synthetic"}]}))
            await upstream.aread()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
        def selector(name, profile, **kwargs):
            return select_model(name, profile, snapshot=source, **kwargs)
        middleware = ModelRoutingMiddleware(app, selector=selector, health_path=self.health)
        responses = []
        async def receive():
            return {"type": "http.request", "body": json.dumps({
                "model": "haiku", "max_tokens": 128, "messages": [{"role": "user", "content": "synthetic"}]}
            ).encode(), "more_body": False}
        async def send(message):
            responses.append(message)
        with patch("model_policy.load_catalog", return_value=source):
            await middleware({"type": "http", "method": "POST", "path": "/v1/messages",
                              "headers": [(b"x-harness-model", selected["fcc_model"].encode()),
                                          (b"x-harness-run-id", b"failover-integration")]}, receive, send)
        self.assertEqual(responses[0]["status"], 200)
        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[0]["model"], selected["catalog_id"])
        self.assertNotEqual(captured[1]["model"], selected["catalog_id"])
        self.assertTrue(all(item["model"].endswith(":free") for item in captured))
        self.assertTrue(all(item["provider"] == owned.FREE_PRICE_ROUTING for item in captured))
        final = [json.loads(line) for line in self.health.read_text().splitlines()][-1]
        self.assertEqual(final["free_failover_attempt_count"], 2)
        self.assertEqual(final["free_failover_outcome"], "alternate_success")
        self.assertEqual(final["free_failover_selected_model"], captured[1]["model"])
        self.assertNotIn("synthetic", self.health.read_text())
        self.assertTrue(all(pool.closes == 1 for pool in pools))
        await transport.aclose()


if __name__ == "__main__":
    unittest.main()
