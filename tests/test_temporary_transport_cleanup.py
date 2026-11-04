"""Request-owned cleanup, including real loopback HTTP in a fresh process."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import httpx2
import anyio
import temporary_model_runtime as runtime


async def http_probe(scenario):
    """No provider, credential, project input or internet access is involved."""
    admitted = {name: asyncio.Event() for name in ("abort", "survivor")}
    disconnected = {name: asyncio.Event() for name in admitted}
    release = asyncio.Event()
    handlers = set()

    async def serve(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        name = None
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = int(next(line.split(b":", 1)[1] for line in headers.split(b"\r\n")
                              if line.lower().startswith(b"content-length:")))
            body = json.loads(await reader.readexactly(length))
            name = body["messages"][0]["content"]
            admitted[name].set()
            if name == "survivor":
                await release.wait()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nalive")
                await writer.drain()
            elif scenario == "http_error":
                writer.write(b"HTTP/1.1 429 Too Many Requests\r\nContent-Length: 4\r\n\r\nslow")
                await writer.drain()
            # An EOF here is direct evidence of this local TCP connection closing.
            if await reader.read() == b"":
                disconnected[name].set()
        finally:
            writer.close()
            await writer.wait_closed()
            handlers.discard(task)

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    url = "http://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
    binding = {"lease_id": "a" * 32,
               "effective_cutoff": (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat().replace("+00:00", "Z")}
    lease = {"lease_id": binding["lease_id"], "provider": "ollama_cloud",
             "model_id": "synthetic-model", "max_completion_tokens": 128}
    metrics, callbacks, transports = {}, {}, []
    actual_transport = httpx2.AsyncHTTPTransport

    class TrackedTransport(actual_transport):
        def __init__(self, **options):
            super().__init__(**options)
            self.closed = False
            transports.append(self)

        async def aclose(self):
            await super().aclose()
            self.closed = True

    async def request(transport, name):
        callbacks[name] = []
        with runtime.request_scope({"temporary_runtime": binding},
                activity_callback=lambda: callbacks[name].append(dict(metrics[name]))) as current:
            metrics[name] = current
            response = await transport.handle_async_request(httpx2.Request(
                "POST", url + "/chat/completions", json={"model": lease["model_id"], "max_tokens": 128,
                "messages": [{"role": "user", "content": name}]}))
            return response.status_code, await response.aread()

    tasks = []
    with patch.dict(runtime.BASE_URLS, {"ollama_cloud": url}), \
         patch.object(runtime.policy, "verify_binding", return_value=lease), \
         patch.object(runtime.policy, "requested_reasoning_effort", return_value=None), \
         patch.object(runtime.policy, "header_timeout_seconds", return_value=0.1 if scenario == "timeout" else 5), \
         patch.object(runtime.httpx2, "AsyncHTTPTransport", TrackedTransport):
        transport = runtime.TemporaryTransport(lease)
        try:
            first = asyncio.create_task(request(transport, "abort"))
            tasks.append(first)
            try:
                await asyncio.wait_for(admitted["abort"].wait(), 3)
            except TimeoutError:
                raise AssertionError(("upstream did not receive request", metrics,
                                      first.result() if first.done() else "pending")) from None
            if scenario == "cancel":
                survivor = asyncio.create_task(request(transport, "survivor"))
                tasks.append(survivor)
                await asyncio.wait_for(admitted["survivor"].wait(), 3)
                first.cancel()
                try:
                    await first
                except asyncio.CancelledError:
                    pass
                else:
                    raise AssertionError("request cancellation was swallowed")
            else:
                status, _ = await asyncio.wait_for(first, 3)
                assert status == 400, status
            assert metrics["abort"]["temporary_local_stream_closed"], metrics["abort"]
            assert not metrics["abort"]["temporary_local_stream_close_error"]
            assert callbacks["abort"][-1]["temporary_local_stream_closed"]
            await asyncio.wait_for(disconnected["abort"].wait(), 2)
            assert transports[0].closed
            if scenario == "cancel":
                assert len(transports) == 2, "concurrent requests shared one owned transport"
                assert not transports[1].closed, "cancelling one request closed the other's transport"
                assert not survivor.done()
                release.set()
                assert await asyncio.wait_for(survivor, 3) == (200, b"alive")
                assert metrics["survivor"]["temporary_local_stream_closed"]
            print(json.dumps({"scenario": scenario, "request_count": len(tasks),
                              "owned_transports": len(transports), "local_close_verified": True,
                              "remote_completion_verified": False}))
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await transport.aclose()
            server.close()
            for task in tuple(handlers):
                task.cancel()
            await asyncio.gather(*tuple(handlers), return_exceptions=True)
            await server.wait_closed()


class TemporaryTransportHTTPTests(unittest.TestCase):
    def test_owned_cleanup_over_real_http_in_subprocess(self):
        for scenario in ("cancel", "timeout", "http_error"):
            with self.subTest(scenario=scenario):
                result = subprocess.run([sys.executable, __file__, "--http-probe", scenario],
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(json.loads(result.stdout)["local_close_verified"])


class TemporaryTransportCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.binding = {"lease_id": "b" * 32, "effective_cutoff": "2099-01-01T00:00:00Z"}
        self.lease = {"lease_id": self.binding["lease_id"], "provider": "ollama_cloud",
                      "model_id": "synthetic", "max_completion_tokens": 128}
        self.enterContext(patch.object(runtime.policy, "verify_binding", return_value=self.lease))
        self.enterContext(patch.object(runtime.policy, "requested_reasoning_effort", return_value=None))
        self.enterContext(patch.object(runtime.policy, "header_timeout_seconds", return_value=1))

    def request(self):
        return httpx2.Request("POST", runtime.BASE_URLS["ollama_cloud"] + "/chat/completions",
                              json={"model": "synthetic", "max_tokens": 128})

    def scope(self, **kwargs):
        return runtime.request_scope({"temporary_runtime": self.binding}, **kwargs)

    async def test_primary_success_stream_records_yielded_bytes_and_eof(self):
        expected = b"primary streaming answer"
        class PrimaryBody(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b"primary "
                yield b"streaming answer"
            async def aclose(self):
                pass
        async def respond(_request):
            return httpx2.Response(200, stream=PrimaryBody())
        transport = runtime.TemporaryTransport(
            self.lease, transport=httpx2.MockTransport(respond))
        with self.scope() as metrics:
            response = await transport.handle_async_request(self.request())
            self.assertEqual(await response.aread(), expected)
            self.assertEqual(metrics["temporary_primary_stream_bytes_yielded"], len(expected))
            self.assertEqual(metrics["temporary_primary_stream_end"], "eof")
            self.assertEqual(metrics["temporary_fallback_stream_bytes_yielded"], 0)
            self.assertEqual(metrics["temporary_fallback_stream_end"], "not_started")
        await transport.aclose()

    async def test_completed_drain_remains_eof_when_original_iterator_closes(self):
        for kind in ("primary", "fallback"):
            with self.subTest(kind=kind):
                class Body(httpx2.AsyncByteStream):
                    def __init__(self):
                        self.chunks = iter((b"first", b"remaining"))
                        self.closes = 0
                    async def __aiter__(self):
                        for chunk in self.chunks:
                            yield chunk
                    async def aclose(self):
                        self.closes += 1
                class Owner:
                    closes = 0
                    async def aclose(self):
                        self.closes += 1
                body, owner, metrics = Body(), Owner(), {}
                stream = runtime._ExpiringStream(body, self.binding, metrics=metrics,
                                                 owned_transport=owner, stream_kind=kind)
                initial = stream.__aiter__()
                self.assertEqual(await anext(initial), b"first")
                self.assertEqual([chunk async for chunk in stream], [b"remaining"])
                self.assertEqual(metrics[f"temporary_{kind}_stream_end"], "eof")
                await initial.aclose()
                self.assertEqual(metrics[f"temporary_{kind}_stream_end"], "eof")
                self.assertEqual(metrics[f"temporary_{kind}_stream_bytes_yielded"], 14)
                self.assertEqual((body.closes, owner.closes), (1, 1))
                self.assertTrue(metrics["temporary_local_stream_closed"])

    async def test_unfinished_stream_still_records_consumer_early_close(self):
        class Body(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b"first"
                yield b"unread"
            async def aclose(self):
                pass
        metrics = {}
        stream = runtime._ExpiringStream(Body(), self.binding, metrics=metrics)
        initial = stream.__aiter__()
        self.assertEqual(await anext(initial), b"first")
        await initial.aclose()
        self.assertEqual(metrics["temporary_primary_stream_end"], "consumer_closed_early")
        self.assertEqual(metrics["temporary_primary_stream_bytes_yielded"], 5)
        self.assertTrue(metrics["temporary_local_stream_closed"])

    async def test_stream_observation_distinguishes_buffered_and_cancelled(self):
        async def buffered(_request):
            return httpx2.Response(200, content=b"buffered bytes")
        empty_transport = runtime.TemporaryTransport(
            self.lease, transport=httpx2.MockTransport(buffered))
        with self.scope() as metrics:
            response = await empty_transport.handle_async_request(self.request())
            self.assertEqual(await response.aread(), b"buffered bytes")
            self.assertEqual(metrics["temporary_primary_stream_bytes_yielded"], 0)
            self.assertEqual(metrics["temporary_primary_stream_end"], "buffered_unobserved")
        await empty_transport.aclose()

        first_chunk, never_release = asyncio.Event(), asyncio.Event()
        class PartialBody(httpx2.AsyncByteStream):
            async def __aiter__(self):
                first_chunk.set()
                yield b"ab"
                await never_release.wait()
            async def aclose(self):
                pass
        binding = self.binding
        metrics = {}
        stream = runtime._ExpiringStream(PartialBody(), binding, metrics=metrics, stream_kind="fallback")
        async def consume():
            async for _chunk in stream:
                pass
        task = asyncio.create_task(consume())
        await first_chunk.wait()
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(metrics["temporary_fallback_stream_bytes_yielded"], 2)
        self.assertEqual(metrics["temporary_fallback_stream_end"], "cancelled")

    async def test_stream_error_is_preserved_when_owned_close_also_fails(self):
        class BrokenBody(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b"partial"
                raise ValueError("synthetic stream failure")
            async def aclose(self):
                raise OSError("synthetic close failure")
        metrics = {}
        stream = runtime._ExpiringStream(BrokenBody(), self.binding, metrics=metrics)
        async def consume():
            async for _chunk in stream:
                pass
        with self.assertRaisesRegex(ValueError, "synthetic stream failure"):
            await consume()
        self.assertEqual(metrics["temporary_primary_stream_bytes_yielded"], len(b"partial"))
        self.assertEqual(metrics["temporary_primary_stream_end"], "error")
        self.assertTrue(metrics["temporary_local_stream_close_error"])
        self.assertFalse(metrics["temporary_local_stream_closed"])

    async def test_http_error_body_close_failure_is_sticky_and_still_closes_owned_pool(self):
        calls = []
        class Body(httpx2.AsyncByteStream):
            async def aclose(self):
                calls.append("body")
                raise OSError("body close failed")
        class Owned(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, _):
                return httpx2.Response(429, stream=Body())
            async def aclose(self):
                calls.append("pool")
        transport = runtime.TemporaryTransport(self.lease, transport_factory=Owned)
        with self.scope() as metrics:
            with self.assertRaisesRegex(OSError, "body close failed"):
                await transport.handle_async_request(self.request())
        self.assertEqual(calls, ["body", "pool"])
        self.assertFalse(metrics["temporary_local_stream_closed"])
        self.assertTrue(metrics["temporary_local_stream_close_error"])

    async def test_preheader_cleanup_failure_preserves_cancellation_and_unknown_closure(self):
        class Owned(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, _):
                raise asyncio.CancelledError
            async def aclose(self):
                raise OSError("pool close failed")
        transport = runtime.TemporaryTransport(self.lease, transport_factory=Owned)
        with self.scope() as metrics:
            with self.assertRaises(asyncio.CancelledError):
                await transport.handle_async_request(self.request())
        self.assertFalse(metrics["temporary_local_stream_closed"])
        self.assertTrue(metrics["temporary_local_stream_close_error"])

    async def test_repeated_cancellation_during_cleanup_never_acknowledges_later(self):
        dispatched, closing, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        saved, callbacks = {}, []
        class Owned(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, _):
                dispatched.set()
                await asyncio.Event().wait()
            async def aclose(self):
                closing.set()
                await release.wait()
        transport = runtime.TemporaryTransport(self.lease, transport_factory=Owned)
        async def run():
            with self.scope(activity_callback=lambda: callbacks.append(dict(saved["metrics"]))) as metrics:
                saved["metrics"] = metrics
                await transport.handle_async_request(self.request())
        task = asyncio.create_task(run())
        await dispatched.wait()
        task.cancel()
        await closing.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(saved["metrics"]["temporary_local_stream_closed"])
        self.assertTrue(saved["metrics"]["temporary_local_stream_close_error"])
        count = len(callbacks)
        release.set()
        await asyncio.sleep(0.01)
        self.assertEqual(len(callbacks), count)
        self.assertTrue(all(item.done() for item in asyncio.all_tasks() if item is not asyncio.current_task()))

    async def test_asgi_cancel_scope_allows_same_task_bounded_cleanup(self):
        closed = []
        class Owned(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, _):
                scope.cancel()
                await anyio.sleep(0)
            async def aclose(self):
                await anyio.sleep(0)
                closed.append(True)
        transport = runtime.TemporaryTransport(self.lease, transport_factory=Owned)
        with self.scope() as metrics:
            with anyio.CancelScope() as scope:
                await transport.handle_async_request(self.request())
        self.assertEqual(closed, [True])
        self.assertTrue(metrics["temporary_local_stream_closed"])
        self.assertFalse(metrics["temporary_local_stream_close_error"])

    async def test_cleanup_timeout_is_bounded_and_never_starts_another_dispatch(self):
        created = []
        class Owned(httpx2.AsyncBaseTransport):
            def __init__(self):
                created.append(True)
            async def handle_async_request(self, _):
                raise httpx2.ReadTimeout("headers unavailable")
            async def aclose(self):
                await asyncio.Event().wait()
        transport = runtime.TemporaryTransport(self.lease, transport_factory=Owned)
        started = asyncio.get_running_loop().time()
        with self.scope() as metrics, patch.object(runtime, "CLOSE_TIMEOUT_SECONDS", 0.03):
            self.assertEqual((await transport.handle_async_request(self.request())).status_code, 400)
            self.assertEqual((await transport.handle_async_request(self.request())).status_code, 400)
        self.assertLess(asyncio.get_running_loop().time() - started, 0.5)
        self.assertEqual(created, [True])
        self.assertFalse(metrics["temporary_local_stream_closed"])
        self.assertTrue(metrics["temporary_local_stream_close_error"])

    async def test_borrowed_transport_is_not_closed_or_falsely_acknowledged_before_headers(self):
        closed = []
        class Borrowed(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, _):
                raise httpx2.ReadTimeout("headers unavailable")
            async def aclose(self):
                closed.append(True)
        transport = runtime.TemporaryTransport(self.lease, transport=Borrowed())
        with self.scope() as metrics:
            self.assertEqual((await transport.handle_async_request(self.request())).status_code, 400)
        self.assertEqual(closed, [])
        self.assertEqual(len(transport._active), 0)
        self.assertFalse(metrics["temporary_local_stream_closed"])
        self.assertFalse(metrics["temporary_local_stream_close_error"])
        await transport.aclose()
        self.assertEqual(closed, [True])

    async def test_provider_shutdown_attempts_every_owned_resource_after_failure(self):
        calls = []
        class Resource:
            def __init__(self, name):
                self.name = name
            async def aclose(self):
                calls.append(self.name)
                if self.name == "broken":
                    raise OSError("cannot close broken resource")
        transport = runtime.TemporaryTransport(self.lease)
        transport._active = [Resource("broken"), Resource("healthy")]
        with self.assertRaisesRegex(OSError, "cannot close broken resource"):
            await transport.aclose()
        self.assertEqual(calls, ["broken", "healthy"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--http-probe":
        asyncio.run(http_probe(sys.argv[2]))
    else:
        unittest.main()
