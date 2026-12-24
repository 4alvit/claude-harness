"""Real FCC OpenRouter conversion and isolated request-owned transport closure."""
import asyncio
import functools
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import httpx
import httpx2
import fcc_liveness_transport as owned
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, harness_settings
import liveness_store
import model_policy
import temporary_model_runtime
from test_model_policy import snapshot


class Stream(httpx2.AsyncByteStream):
    def __init__(self, body=b"data", *, fail=False):
        self.body, self.fail, self.closes = body, fail, 0
    async def __aiter__(self):
        yield self.body
    async def aclose(self):
        self.closes += 1
        if self.fail:
            raise OSError("synthetic close failure")


class Transport(httpx2.AsyncBaseTransport):
    def __init__(self, stream, *, wait=None, fail=False):
        self.stream, self.wait, self.fail, self.closes = stream, wait, fail, 0
        self.entered = asyncio.Event()
    async def handle_async_request(self, request):
        self.entered.set()
        if self.wait:
            await self.wait.wait()
        if self.fail:
            raise httpx2.ConnectError("synthetic headers failure")
        return httpx2.Response(200, stream=self.stream)
    async def aclose(self):
        self.closes += 1


class OwnedTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with owned._COOLDOWN_LOCK:
            owned._MODEL_COOLDOWNS.clear()
            owned._RUN_COOLDOWNS.clear()
            owned._PROVIDER_COOLDOWNS.clear()

    @staticmethod
    def free_plan():
        return {"enabled": True, "primary_model": "cohere/north-mini-code:free",
                "eligible_count": 6,
                "fallback_models": ["provider-a/one:free", "provider-b/two:free", "provider-c/three:free"],
                "attempt_limit": 4, "catalog_sha256": "a" * 64, "run_id": "transport-test"}

    @staticmethod
    def chat_request(model="cohere/north-mini-code:free", *, key=None):
        headers = {"authorization": "Bearer " + key} if key else {}
        return httpx2.Request("POST", "https://openrouter.ai/api/v1/chat/completions",
                              headers=headers,
                              json={"model": model, "messages": [{"role": "user", "content": "synthetic"}],
                                    "max_tokens": 512})

    async def test_free_model_failover_enforces_zero_price_and_retries_closed_503(self):
        captured, pools, streams = [], [], []
        class Capture(Transport):
            def __init__(self, status):
                super().__init__(None)
                self.status = status
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                self.entered.set()
                stream = Stream(b"ok")
                streams.append(stream)
                return httpx2.Response(self.status, stream=stream)
        queue = iter([503, 200])
        def factory():
            pool = Capture(next(queue))
            pools.append(pool)
            return pool
        transport = owned.ObservedTransport(transport_factory=factory)
        with owned.request_scope(free_failover=self.free_plan()) as metrics:
            response = await transport.handle_async_request(self.chat_request())
            self.assertEqual(response.status_code, 200)
            self.assertEqual(await response.aread(), b"ok")
            await owned.finish_request()
        self.assertEqual([row["model"] for row in captured], [
            "cohere/north-mini-code:free", "provider-a/one:free"])
        for payload in captured:
            self.assertEqual(payload["provider"], owned.FREE_PRICE_ROUTING)
        self.assertEqual(metrics["free_failover_attempt_count"], 2)
        self.assertEqual(metrics["free_failover_selected_model"], "provider-a/one:free")
        self.assertEqual(metrics["free_failover_outcome"], "alternate_success")
        self.assertEqual(len(pools), 2)
        self.assertTrue(all(pool.closes == 1 for pool in pools))
        self.assertTrue(all(stream.closes == 1 for stream in streams))
        await transport.aclose()

    async def test_connect_failure_can_fail_over_only_after_owned_transport_closes(self):
        captured, pools = [], []
        class Capture(Transport):
            def __init__(self, fail):
                super().__init__(None, fail=fail)
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                self.entered.set()
                if self.fail:
                    raise httpx2.ConnectError("synthetic connection refusal")
                return httpx2.Response(200, stream=Stream(b"ok"))
        flags = iter([True, False])
        def factory():
            pool = Capture(next(flags))
            pools.append(pool)
            return pool
        transport = owned.ObservedTransport(transport_factory=factory)
        with owned.request_scope(free_failover=self.free_plan()) as metrics:
            response = await transport.handle_async_request(self.chat_request())
            self.assertEqual(await response.aread(), b"ok")
            await owned.finish_request()
        self.assertEqual([row["model"] for row in captured], [
            "cohere/north-mini-code:free", "provider-a/one:free"])
        self.assertEqual(metrics["free_failover_outcome"], "alternate_success")
        self.assertTrue(all(pool.closes == 1 for pool in pools))
        await transport.aclose()

    async def test_cancellation_during_free_route_dispatch_is_not_converted_or_retried(self):
        source = Transport(Stream(), wait=asyncio.Event())
        transport = owned.ObservedTransport(transport_factory=lambda: source)
        observed = []
        async def request():
            with owned.request_scope(free_failover=self.free_plan()) as metrics:
                try:
                    await transport.handle_async_request(self.chat_request())
                finally:
                    await owned.finish_request()
                    observed.append(dict(metrics))
        task = asyncio.create_task(request())
        await source.entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(source.closes, 1)
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]["free_failover_attempt_count"], 1)
        self.assertEqual(observed[0]["free_failover_outcome"], "cancelled_during_dispatch")
        self.assertTrue(observed[0]["upstream_local_stream_closed"])
        await transport.aclose()

    async def test_recent_model_failure_is_cooled_and_next_run_starts_on_an_alternate(self):
        owned._cool_model("cohere/north-mini-code:free")
        captured, pools = [], []
        class Capture(Transport):
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                self.entered.set()
                return httpx2.Response(200, stream=Stream(b"ok"))
        transport = owned.ObservedTransport(transport_factory=lambda: pools.append(Capture(None)) or pools[-1])
        with owned.request_scope(free_failover=self.free_plan()) as metrics:
            response = await transport.handle_async_request(self.chat_request())
            self.assertEqual(await response.aread(), b"ok")
            await owned.finish_request()
        self.assertEqual(captured[0]["model"], "provider-a/one:free")
        self.assertEqual(metrics["free_failover_cooldown_skipped_count"], 1)
        self.assertEqual(metrics["free_failover_outcome"], "alternate_success")
        self.assertTrue(all(pool.closes == 1 for pool in pools))
        await transport.aclose()

    async def test_no_fallback_after_response_and_model_stays_pinned_for_followup_turns(self):
        captured, pools = [], []
        class Capture(Transport):
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                self.entered.set()
                return httpx2.Response(200, stream=Stream(b"ok"))
        transport = owned.ObservedTransport(transport_factory=lambda: pools.append(Capture(None)) or pools[-1])
        with owned.request_scope(free_failover=self.free_plan()) as metrics:
            for _ in range(2):
                response = await transport.handle_async_request(self.chat_request())
                self.assertEqual(await response.aread(), b"ok")
            await owned.finish_request()
        self.assertEqual([row["model"] for row in captured], [
            "cohere/north-mini-code:free", "cohere/north-mini-code:free"])
        self.assertEqual(metrics["free_failover_attempt_count"], 1)
        self.assertEqual(metrics["free_failover_outcome"], "primary_success")
        self.assertTrue(all(pool.closes == 1 for pool in pools))
        await transport.aclose()

    async def test_failover_is_bounded_and_does_not_repeat_after_exhaustion(self):
        captured, pools = [], []
        class Capture(Transport):
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                self.entered.set()
                return httpx2.Response(503, stream=Stream(b"unavailable"))
        queue = iter([None] * 4)
        def factory():
            next(queue)
            pool = Capture(None)
            pools.append(pool)
            return pool
        transport = owned.ObservedTransport(transport_factory=factory)
        with owned.request_scope(free_failover=self.free_plan()) as metrics:
            response = await transport.handle_async_request(self.chat_request())
            self.assertEqual(response.status_code, 400)
            await response.aclose()
            blocked = await transport.handle_async_request(self.chat_request())
            self.assertEqual(blocked.status_code, 400)
            await blocked.aclose()
            await owned.finish_request()
        self.assertEqual(len(captured), 4)
        self.assertEqual(metrics["free_failover_attempt_count"], 4)
        self.assertEqual(len({row["model"] for row in captured}), 4)
        self.assertEqual(metrics["free_failover_outcome"], "alternates_exhausted")
        self.assertTrue(all(pool.closes == 1 for pool in pools))
        await transport.aclose()

        async def no_dispatch(_request):
            self.fail("an exhausted run was dispatched again")
        blocked_transport = owned.ObservedTransport(transport_factory=lambda: no_dispatch)
        with owned.request_scope(free_failover=self.free_plan()) as cooldown_metrics:
            blocked = await blocked_transport.handle_async_request(self.chat_request())
            self.assertEqual(blocked.status_code, 400)
            await blocked.aclose()
            await owned.finish_request()
        self.assertEqual(cooldown_metrics["free_failover_outcome"], "all_routes_in_cooldown")
        await blocked_transport.aclose()

    async def test_non_retryable_http_error_never_switches_model(self):
        captured = []
        class Capture(Transport):
            async def handle_async_request(self, request):
                captured.append(json.loads(await request.aread()))
                return httpx2.Response(400, stream=Stream(b"bad request"))
        transport = owned.ObservedTransport(transport_factory=lambda: Capture(None))
        with owned.request_scope(free_failover=self.free_plan()) as metrics:
            response = await transport.handle_async_request(self.chat_request())
            self.assertEqual(response.status_code, 400)
            await response.aread()
            await owned.finish_request()
        self.assertEqual(len(captured), 1)
        self.assertEqual(metrics["free_failover_outcome"], "non_retryable_http_error")
        await transport.aclose()

    async def test_key_limit_moves_to_the_second_openrouter_key_within_the_same_run(self):
        import time
        reset = str(int((time.time() + 3600) * 1000))
        captured = []
        class Capture(Transport):
            def __init__(self, status, headers=None):
                super().__init__(None)
                self.status, self.headers = status, headers or {}
            async def handle_async_request(self, request):
                captured.append((str(request.url), request.headers.get("authorization"),
                                 json.loads(await request.aread())))
                return httpx2.Response(self.status, headers=self.headers, stream=Stream(b"ok"))
        queue = iter([(429, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}), (200, {})])
        transport = owned.ObservedTransport(
            transport_factory=lambda: Capture(*next(queue)))
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": json.dumps(["key-a", "key-b"])}, clear=True):
            with owned.request_scope(free_failover=self.free_plan()) as metrics:
                response = await transport.handle_async_request(self.chat_request(key="key-a"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(await response.aread(), b"ok")
                await owned.finish_request()
        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[0][1], "Bearer key-a")
        self.assertEqual(captured[1][1], "Bearer key-b")
        self.assertEqual(captured[1][2]["model"], "cohere/north-mini-code:free")
        self.assertEqual(captured[1][2]["provider"], owned.FREE_PRICE_ROUTING)
        self.assertEqual(metrics["free_failover_attempt_count"], 2)
        self.assertEqual(metrics["free_failover_attempted_models"],
                         "cohere/north-mini-code:free,cohere/north-mini-code:free@key2")
        self.assertEqual(metrics["free_failover_outcome"], "alternate_key_success")
        self.assertEqual(metrics["free_failover_selected_provider"], "open_router")
        self.assertEqual(metrics["free_failover_selected_model"], "cohere/north-mini-code:free@key2")
        self.assertTrue(any(key.startswith("open_router:")
                            for key in owned._PROVIDER_COOLDOWNS))
        await transport.aclose()

    async def test_key_limit_fails_over_to_nvidia_nim_and_pins_the_route(self):
        import time
        from model_policy import NVIDIA_NIM_CHAT_URL
        reset = str(int((time.time() + 3600) * 1000))
        plan = {"enabled": True, "primary_model": "nvidia/nemotron-3.5-super-vl:free",
                "eligible_count": 3,
                "fallback_models": ["provider-a/one:free", "provider-b/two:free"],
                "attempt_limit": 3, "catalog_sha256": "b" * 64, "run_id": "transport-nim"}
        captured = []
        class Capture(Transport):
            def __init__(self, status, headers=None):
                super().__init__(None)
                self.status, self.headers = status, headers or {}
            async def handle_async_request(self, request):
                captured.append((str(request.url), request.headers.get("authorization"),
                                 json.loads(await request.aread()), request.headers.get("host")))
                return httpx2.Response(self.status, headers=self.headers, stream=Stream(b"ok"))
        queue = iter([(429, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}),
                      (200, {}), (200, {})])
        transport = owned.ObservedTransport(
            transport_factory=lambda: Capture(*next(queue)))
        env = {"OPENROUTER_API_KEY": "key-a", "NVIDIA_NIM_API_KEY": "nim-key"}
        with patch.dict(os.environ, env, clear=True):
            with owned.request_scope(free_failover=plan) as metrics:
                first = await transport.handle_async_request(
                    self.chat_request("nvidia/nemotron-3.5-super-vl:free", key="key-a"))
                self.assertEqual(first.status_code, 200)
                self.assertEqual(await first.aread(), b"ok")
                second = await transport.handle_async_request(
                    self.chat_request("nvidia/nemotron-3.5-super-vl:free", key="key-a"))
                self.assertEqual(second.status_code, 200)
                self.assertEqual(await second.aread(), b"ok")
                await owned.finish_request()
        self.assertEqual(len(captured), 3)
        self.assertEqual(captured[0][0], "https://openrouter.ai/api/v1/chat/completions")
        for url, auth, payload, host in captured[1:]:
            self.assertEqual(url, NVIDIA_NIM_CHAT_URL)
            self.assertEqual(auth, "Bearer nim-key")
            self.assertNotEqual(host, "openrouter.ai")
            self.assertEqual(payload["model"], "nvidia/nemotron-3.5-super-vl-120b-a12b")
            self.assertNotIn("provider", payload)
            self.assertEqual(payload["max_tokens"], 512)
        self.assertEqual(metrics["free_failover_attempt_count"], 2)
        self.assertEqual(metrics["free_failover_attempted_models"],
                         "nvidia/nemotron-3.5-super-vl:free,"
                         "nvidia_nim/nvidia/nemotron-3.5-super-vl-120b-a12b")
        self.assertEqual(metrics["free_failover_last_http_status"], 429)
        self.assertEqual(metrics["free_failover_outcome"], "provider_failover_success")
        self.assertEqual(metrics["free_failover_selected_provider"], "nvidia_nim")
        self.assertEqual(metrics["free_failover_selected_model"],
                         "nvidia_nim/nvidia/nemotron-3.5-super-vl-120b-a12b")
        self.assertTrue(any(key.startswith("open_router:")
                            for key in owned._PROVIDER_COOLDOWNS))
        await transport.aclose()

    async def test_provider_limit_failover_is_bounded_and_never_repeats_after_exhaustion(self):
        import time
        reset = str(int((time.time() + 3600) * 1000))
        plan = {"enabled": True, "primary_model": "nvidia/nemotron-3.5-super-vl:free",
                "eligible_count": 6,
                "fallback_models": ["provider-a/one:free", "provider-b/two:free", "provider-c/three:free"],
                "attempt_limit": 4, "catalog_sha256": "c" * 64, "run_id": "transport-limit"}
        captured = []
        class Capture(Transport):
            async def handle_async_request(self, request):
                captured.append((str(request.url), request.headers.get("authorization"),
                                 json.loads(await request.aread())))
                return httpx2.Response(429, headers={"x-ratelimit-remaining": "0",
                                                     "x-ratelimit-reset": reset},
                                       stream=Stream(b"quota"))
        transport = owned.ObservedTransport(transport_factory=lambda: Capture(None))
        env = {"OPENROUTER_API_KEY": json.dumps(["key-a", "key-b"]),
               "NVIDIA_NIM_API_KEY": "nim-key"}
        with patch.dict(os.environ, env, clear=True):
            with owned.request_scope(free_failover=plan) as metrics:
                response = await transport.handle_async_request(
                    self.chat_request("nvidia/nemotron-3.5-super-vl:free", key="key-a"))
                self.assertEqual(response.status_code, 400)
                await response.aclose()
                again = await transport.handle_async_request(
                    self.chat_request("nvidia/nemotron-3.5-super-vl:free", key="key-a"))
                self.assertEqual(again.status_code, 400)
                await again.aclose()
                await owned.finish_request()
        # One attempt per provider credential: key-a, key-b and NIM. Models on a
        # limited credential are skipped instead of fanning out.
        self.assertEqual(len(captured), 3)
        self.assertLessEqual(len(captured), owned.MAX_PROVIDER_FAILOVER_ATTEMPTS)
        self.assertEqual([row[1] for row in captured],
                         ["Bearer key-a", "Bearer key-b", "Bearer nim-key"])
        self.assertTrue(captured[0][0].startswith("https://openrouter.ai/"))
        self.assertTrue(captured[1][0].startswith("https://openrouter.ai/"))
        self.assertTrue(captured[2][0].startswith("https://integrate.api.nvidia.com/"))
        self.assertEqual(metrics["free_failover_attempt_count"], 3)
        self.assertEqual(metrics["free_failover_outcome"], "provider_limit_exhausted")
        self.assertIsNone(metrics["free_failover_selected_model"])
        self.assertIsNone(metrics["free_failover_selected_provider"])
        self.assertFalse(any("key-a" in key or "key-b" in key or "nim-key" in key
                             for key in owned._PROVIDER_COOLDOWNS))
        await transport.aclose()

    async def test_only_scope_completion_acknowledges_all_internal_attempts(self):
        transports = [Transport(Stream()), Transport(Stream())]
        queue = iter(transports)
        transport = owned.ObservedTransport(transport_factory=lambda: next(queue))
        with owned.request_scope() as metrics:
            for _ in transports:
                response = await transport.handle_async_request(httpx2.Request("POST", "https://fixture.test/"))
                await response.aread()
                await response.aclose()
                self.assertFalse(metrics["upstream_local_stream_closed"])
                self.assertEqual(transport.active, set())
            await owned.finish_request()
            self.assertTrue(metrics["upstream_local_stream_closed"])
            self.assertTrue(metrics["upstream_dispatch_observed"])
            self.assertTrue(all(item.closes == 1 and item.stream.closes == 1 for item in transports))
        await transport.aclose()

    async def test_failed_stream_close_never_acknowledges_even_if_later_retry_closes(self):
        stream = Stream(fail=True)
        source = Transport(stream)
        transport = owned.ObservedTransport(transport_factory=lambda: source)
        with owned.request_scope() as metrics:
            await transport.handle_async_request(httpx2.Request("POST", "https://fixture.test/"))
            await owned.finish_request()
            self.assertFalse(metrics["upstream_local_stream_closed"])
            self.assertTrue(metrics["upstream_local_stream_close_error"])
            self.assertGreater(source.closes, 0)
            stream.fail = False
            await owned.finish_request()
            self.assertFalse(metrics["upstream_local_stream_closed"])
        await transport.aclose()

    async def test_headers_cancellation_closes_only_its_owned_transport(self):
        blocked = Transport(Stream(), wait=asyncio.Event())
        survivor = Transport(Stream())
        queue = iter([blocked, survivor])
        transport = owned.ObservedTransport(transport_factory=lambda: next(queue))
        observed = []
        async def request():
            with owned.request_scope() as metrics:
                try:
                    response = await transport.handle_async_request(httpx2.Request("POST", "https://fixture.test/"))
                    await response.aread()
                finally:
                    await owned.finish_request()
                    observed.append(dict(metrics))
        first = asyncio.create_task(request())
        await blocked.entered.wait()
        await request()
        self.assertEqual(blocked.closes, 0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertEqual(blocked.closes, 1)
        self.assertEqual(survivor.closes, 1)
        self.assertTrue(all(x["upstream_local_stream_closed"] for x in observed))
        await transport.aclose()

    async def test_scope_finish_cancels_and_joins_child_dispatch_before_closure(self):
        source = Transport(Stream(), wait=asyncio.Event())
        transport = owned.ObservedTransport(transport_factory=lambda: source)
        with owned.request_scope() as metrics:
            task = asyncio.create_task(transport.handle_async_request(
                httpx2.Request('POST', 'https://fixture.test/')))
            await source.entered.wait()
            await owned.finish_request()
            self.assertTrue(task.done())
            self.assertTrue(task.cancelled())
            self.assertTrue(metrics['upstream_local_stream_closed'])
            self.assertEqual(source.closes, 1)
            self.assertEqual(transport.active, set())
        await transport.aclose()

    async def test_cancellation_resistant_dispatch_stays_unknown_and_late_stream_is_closed(self):
        release = asyncio.Event()
        stream = Stream()
        class Resistant(Transport):
            async def handle_async_request(self, request):
                self.entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()
                return httpx2.Response(200, stream=stream)
        source = Resistant(stream)
        transport = owned.ObservedTransport(transport_factory=lambda: source)
        with patch.object(owned, 'CLOSE_TIMEOUT_SECONDS', 0.01), owned.request_scope() as metrics:
            task = asyncio.create_task(transport.handle_async_request(
                httpx2.Request('POST', 'https://fixture.test/')))
            await source.entered.wait()
            await asyncio.wait_for(owned.finish_request(), 1)
            self.assertFalse(task.done())
            self.assertFalse(metrics['upstream_local_stream_closed'])
            self.assertTrue(metrics['upstream_local_stream_close_error'])
            self.assertEqual(len(transport.active), 1)
            release.set()
            with self.assertRaisesRegex(RuntimeError, 'finished during dispatch'):
                await task
            self.assertEqual(stream.closes, 1)
            self.assertEqual(source.closes, 1)
            self.assertEqual(transport.active, set())
            await owned.finish_request()
            self.assertFalse(metrics['upstream_local_stream_closed'])
        await transport.aclose()

    async def test_no_dispatch_is_not_a_closure_claim_and_finished_scope_blocks_dispatch(self):
        seen = []
        transport = owned.ObservedTransport(transport_factory=lambda: seen.append(True))
        with owned.request_scope() as metrics:
            await owned.finish_request()
            self.assertFalse(metrics["upstream_local_stream_closed"])
            with self.assertRaises(RuntimeError):
                await transport.handle_async_request(httpx2.Request("POST", "https://fixture.test/"))
        self.assertEqual(seen, [])

    async def test_complete_dispatch_observation_closes_undispatched_finished_request(self):
        transport = owned.ObservedTransport(transport_factory=lambda: self.fail("unexpected dispatch"))
        with owned.request_scope(complete_dispatch_observation=True) as metrics:
            self.assertFalse(metrics["upstream_local_stream_closed"])
            await owned.finish_request()
            self.assertTrue(metrics["upstream_local_stream_closed"])
            self.assertFalse(metrics["upstream_dispatch_observed"])
            with self.assertRaises(RuntimeError):
                await transport.handle_async_request(httpx2.Request("POST", "https://fixture.test/"))
        await transport.aclose()

    async def test_observed_route_does_not_hide_failed_resource_close(self):
        transport = owned.ObservedTransport(transport_factory=lambda: Transport(Stream(fail=True)))
        with owned.request_scope(complete_dispatch_observation=True) as metrics:
            await transport.handle_async_request(httpx2.Request("POST", "https://fixture.test/"))
            await owned.finish_request()
            self.assertFalse(metrics["upstream_local_stream_closed"])
            self.assertTrue(metrics["upstream_local_stream_close_error"])
            for resource in transport.active:
                resource.stream.fail = False
        await transport.aclose()

    async def test_hanging_close_is_bounded_and_keeps_unknown_closure(self):
        class Hanging(Stream):
            async def aclose(self):
                await asyncio.Event().wait()
        source = Transport(Hanging())
        transport = owned.ObservedTransport(transport_factory=lambda: source)
        with patch.object(owned, 'CLOSE_TIMEOUT_SECONDS', 0.01), owned.request_scope() as metrics:
            await transport.handle_async_request(httpx2.Request('POST', 'https://fixture.test/'))
            await asyncio.wait_for(owned.finish_request(), 1)
            self.assertFalse(metrics['upstream_local_stream_closed'])
            self.assertTrue(metrics['upstream_local_stream_close_error'])
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(transport.aclose(), 1)

    async def test_headers_failure_closes_pool_before_acknowledgment(self):
        source = Transport(None, fail=True)
        transport = owned.ObservedTransport(transport_factory=lambda: source)
        with owned.request_scope() as metrics:
            with self.assertRaises(httpx2.ConnectError):
                await transport.handle_async_request(httpx2.Request('POST', 'https://fixture.test/'))
            self.assertEqual(source.closes, 1)
            self.assertFalse(metrics['upstream_local_stream_closed'])
            await owned.finish_request()
            self.assertTrue(metrics['upstream_local_stream_closed'])
        await transport.aclose()

    async def test_real_http_transport_disconnects_socket_when_cancelled_before_headers(self):
        connected, disconnected = asyncio.Event(), asyncio.Event()
        async def peer(reader, writer):
            try:
                await reader.readuntil(b'\r\n\r\n')
                connected.set()
                await reader.read()
                disconnected.set()
            finally:
                writer.close()
                await writer.wait_closed()
        server = await asyncio.start_server(peer, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        transport = owned.ObservedTransport()
        receipts = []
        async def call(client):
            with owned.request_scope() as metrics:
                try:
                    await client.get(f'http://127.0.0.1:{port}/')
                finally:
                    await owned.finish_request()
                    receipts.append(dict(metrics))
        try:
            async with httpx2.AsyncClient(transport=transport) as client:
                task = asyncio.create_task(call(client))
                await asyncio.wait_for(connected.wait(), 3)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                await asyncio.wait_for(disconnected.wait(), 3)
            self.assertTrue(receipts[0]['upstream_local_stream_closed'])
            self.assertFalse(receipts[0]['upstream_local_stream_close_error'])
            self.assertEqual(transport.active, set())
        finally:
            server.close()
            await server.wait_closed()

    async def test_environment_proxy_no_proxy_and_explicit_proxy_are_preserved(self):
        requests = []
        async def peer(reader, writer, label):
            try:
                request = await reader.readuntil(b'\r\n\r\n')
                requests.append((label, request.split(b'\r\n', 1)[0]))
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK')
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        proxy = await asyncio.start_server(lambda r, w: peer(r, w, 'proxy'), '127.0.0.1', 0)
        direct = await asyncio.start_server(lambda r, w: peer(r, w, 'direct'), '127.0.0.1', 0)
        proxy_url = f'http://127.0.0.1:{proxy.sockets[0].getsockname()[1]}'
        direct_url = f'http://127.0.0.1:{direct.sockets[0].getsockname()[1]}'
        try:
            for no_proxy, explicit, expected, url in (
                ('', None, 'proxy', 'http://synthetic.invalid/test'),
                ('127.0.0.1', None, 'direct', direct_url + '/test'),
                ('127.0.0.1', proxy_url, 'proxy', direct_url + '/test'),
            ):
                with patch.dict(os.environ, {'HTTP_PROXY': proxy_url, 'HTTPS_PROXY': proxy_url,
                                             'NO_PROXY': no_proxy}, clear=True), owned.request_scope() as metrics:
                    async with httpx2.AsyncClient(transport=owned.ObservedTransport(proxy=explicit)) as client:
                        response = await client.get(url)
                    await owned.finish_request()
                    self.assertEqual(response.text, 'OK')
                    self.assertEqual(requests[-1][0], expected)
                    self.assertTrue(metrics['upstream_local_stream_closed'])
            self.assertIn(b'http://synthetic.invalid/test', requests[0][1])
        finally:
            proxy.close(); direct.close()
            await proxy.wait_closed(); await direct.wait_closed()


class RealFCCOpenRouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_ordinary_openrouter_stream_has_verified_local_closure(self):
        await self.exercise()

    async def test_actual_ordinary_openrouter_keeps_sdk_redirect_policy(self):
        await self.exercise(redirect=True)

    async def test_actual_fcc_cooldown_closes_request_without_dispatch(self):
        await self.exercise(overload=True)

    async def test_unattested_fcc_cooldown_keeps_unknown_closure(self):
        await self.exercise(overload=True, observed=False)

    async def exercise(self, redirect=False, overload=False, observed=True):
        from free_claude_code.config.settings import Settings
        with owned._COOLDOWN_LOCK:
            owned._MODEL_COOLDOWNS.clear()
            owned._RUN_COOLDOWNS.clear()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            run_id, nonce = "ordinary-fcc", "c" * 32
            run_dir = root / ".runs" / run_id
            run_dir.mkdir(parents=True, mode=0o700)
            catalog = snapshot()
            catalog["sha256"] = "e" * 64
            selected = model_policy.select_model("nemotron", "workspace", snapshot=catalog)
            liveness_store.prepare_run(run_dir, run_id, nonce, model=selected["fcc_model"], root=root)
            seen, streams, pools = [], [], []
            chunk = {"id": "synthetic", "object": "chat.completion.chunk", "created": 1,
                     "model": selected["catalog_id"],
                     "choices": [{"index": 0, "delta": {"role": "assistant", "content": "READY"}, "finish_reason": None}]}
            end = {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            body = ("".join("data: " + json.dumps(x) + "\n\n" for x in (chunk, end)) + "data: [DONE]\n\n").encode()
            class Upstream(Transport):
                async def handle_async_request(self, request):
                    seen.append(request)
                    if request.method == "GET":
                        return httpx2.Response(200, json={"data": [{"id": selected["catalog_id"]}]})
                    if overload:
                        return httpx2.Response(529, json={"error": {"message": "Provider overloaded"}})
                    if redirect and request.url.path == '/api/v1/chat/completions':
                        return httpx2.Response(307, headers={'location': '/api/v1/redirected'})
                    stream = Stream(body)
                    streams.append(stream)
                    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)
            def factory(**kwargs):
                pool = Upstream(None)
                pools.append(pool)
                return pool
            from free_claude_code.config.loader import compose_settings_snapshot
            settings = harness_settings(compose_settings_snapshot({}, {
                       "OPENROUTER_API_KEY": "synthetic-key",
                       "PROXY_AUTH_ENABLED": "true", "ANTHROPIC_AUTH_TOKEN": "freecc",
                       "MESSAGING_PLATFORM": "none"}).settings)
            from free_claude_code.providers.admission import PROVIDER_MAX_ATTEMPTS_DEFAULT
            def synthetic_retry_delay(attempt, _retry_after, _timing, *, noise=0.0):
                # Keep intermediate probes fast without racing a one-second
                # terminal cooldown on a slower CI worker.
                return 30 if attempt >= PROVIDER_MAX_ATTEMPTS_DEFAULT else 0
            with patch.object(model_policy, "load_catalog", return_value=catalog), \
                    patch("httpx2._client.AsyncHTTPTransport", side_effect=factory), patch(
                    "free_claude_code.providers.recovery_policy.decision.retry_delay",
                    new=synthetic_retry_delay):
                runtime = functools.partial(temporary_model_runtime.runtime_factory, leases=[],
                                            provider_constructor=owned.create_provider)
                app = build_inference_app(settings, runtime_factory=runtime)
                wrapped = ModelRoutingMiddleware(app, selector=lambda *_a, **_kw: selected,
                           activity_root=root, health_path=root / "health.jsonl", observed_openrouter=observed)
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped), base_url="http://test") as client:
                        response = await client.post("/v1/messages", headers={"authorization": "Bearer freecc",
                            "x-harness-model": selected["fcc_model"], "x-harness-run-id": run_id,
                            "x-harness-liveness": nonce}, json={"model": "haiku", "max_tokens": 128,
                            "stream": True, "messages": [{"role": "user", "content": "Reply READY"}]})
                        if overload:
                            posts_before = len([r for r in seen if r.method == "POST"])
                            self.assertGreater(posts_before, 0)
                            await asyncio.sleep(1.1)  # Exceed the former fragile fixture window.
                            again = await client.post("/v1/messages", headers={"authorization": "Bearer freecc",
                                "x-harness-model": selected["fcc_model"], "x-harness-run-id": run_id,
                                "x-harness-liveness": nonce}, json={"model": "haiku", "max_tokens": 128,
                                "stream": True, "messages": [{"role": "user", "content": "Retry READY"}]})
                            self.assertEqual(again.status_code, 503, again.text)
                            self.assertEqual(len([r for r in seen if r.method == "POST"]), posts_before)
            if overload:
                self.assertEqual(response.status_code, 503, response.text)
                state = liveness_store.seal_run(run_id, nonce, root=root)
                self.assertEqual(state["all_closed"], observed, state)
                self.assertEqual(len(state["requests"]), 2)
                self.assertEqual(sum(r["dispatch_observed"] for r in state["requests"]), 1)
                self.assertTrue(all(r["terminal"] for r in state["requests"]))
                self.assertTrue(all(not r["remote_completion_verified"] for r in state["requests"]))
                return
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("READY", response.text)
            state = liveness_store.seal_run(run_id, nonce, root=root)
            self.assertTrue(state["all_closed"], state)
            self.assertEqual(len(state["requests"]), 1)
            self.assertTrue(state["requests"][0]["dispatch_observed"])
            self.assertTrue(state["requests"][0]["response_terminal_observed"])
            self.assertFalse(state["requests"][0]["remote_completion_verified"])
            posts = [request for request in seen if request.method == "POST"]
            self.assertEqual(len(posts), 2 if redirect else 1)
            self.assertEqual(str(posts[0].url), "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(posts[0].headers["authorization"], "Bearer synthetic-key")
            self.assertTrue(all(pool.closes == 1 for pool in pools))
            self.assertTrue(all(stream.closes == 1 for stream in streams))


if __name__ == "__main__":
    unittest.main()
