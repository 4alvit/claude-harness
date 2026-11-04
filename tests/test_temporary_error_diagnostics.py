"""Bounded, content-free diagnostics at the real temporary transport boundary."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import httpx2
import model_policy
import temporary_model_runtime as runtime


SECRET = "PRIVATE_PROVIDER_MESSAGE_MUST_NOT_SURVIVE"


class TemporaryErrorDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.binding = {"lease_id": "b" * 32, "effective_cutoff": "2099-01-01T00:00:00Z"}
        self.lease = {"lease_id": self.binding["lease_id"], "provider": "ollama_cloud",
                      "model_id": "synthetic", "max_completion_tokens": 128}
        self.enterContext(patch.object(runtime.policy, "verify_binding", return_value=self.lease))
        self.enterContext(patch.object(runtime.policy, "requested_reasoning_effort", return_value=None))
        self.enterContext(patch.object(runtime.policy, "header_timeout_seconds", return_value=1))
        self.calls = []

    def transport(self, body, *, status=400, headers=None):
        calls = self.calls
        class Owned(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, _):
                calls.append("dispatch")
                return httpx2.Response(status, stream=body, headers=headers)
            async def aclose(self):
                calls.append("pool_close")
        return runtime.TemporaryTransport(self.lease, transport_factory=Owned)

    def body(self, *chunks, close_error=None):
        calls = self.calls
        class Body(httpx2.AsyncByteStream):
            async def __aiter__(self):
                for chunk in chunks:
                    calls.append("read")
                    if isinstance(chunk, BaseException):
                        raise chunk
                    yield chunk
            async def aclose(self):
                calls.append("body_close")
                if close_error is not None:
                    raise close_error
        return Body()

    def request(self):
        return httpx2.Request("POST", runtime.BASE_URLS["ollama_cloud"] + "/chat/completions",
                              json={"model": "synthetic", "max_tokens": 128})

    async def execute(self, body, **options):
        transport = self.transport(body, **options)
        try:
            with runtime.request_scope({"temporary_runtime": self.binding}) as metrics:
                response = await transport.handle_async_request(self.request())
                content = await response.aread()
            self.assertEqual(response.status_code, 400, "diagnostics must not enable retry")
            self.assertEqual(self.calls.count("dispatch"), 1)
            self.assertEqual(self.calls.count("body_close"), 1)
            self.assertEqual(self.calls.count("pool_close"), 1)
            self.assertNotIn(SECRET, content.decode())
            self.assertNotIn(SECRET, json.dumps(metrics))
            return metrics
        finally:
            await transport.aclose()

    async def test_real_error_fields_survive_before_close_without_message_or_retry(self):
        payload = json.dumps({"error": {"code": "unsupported_parameter",
            "type": "invalid_request_error", "param": "tool_choice", "message": SECRET,
            "metadata": {"credential": SECRET}}}).encode()
        metrics = await self.execute(self.body(payload[:15], payload[15:]), status=422)
        self.assertEqual(metrics.get("temporary_error_code"), "unsupported_parameter")
        self.assertEqual(metrics.get("temporary_error_type"), "invalid_request_error")
        self.assertEqual(metrics.get("temporary_error_param"), "tool_choice")
        self.assertEqual(metrics.get("temporary_error_body_status"), "parsed")
        self.assertEqual(metrics["temporary_http_status"], 422)
        self.assertLess(self.calls.index("read"), self.calls.index("body_close"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "health.jsonl"
            model_policy.record_health(metrics, path=path)
            event = json.loads(path.read_text())
        self.assertEqual(event.get("temporary_error_param"), "tool_choice")
        self.assertEqual(event.get("temporary_error_code"), "unsupported_parameter")
        self.assertNotIn(SECRET, json.dumps(event))

    async def test_unknown_and_nested_values_are_not_diagnostic_text(self):
        payload = json.dumps({"error": {"code": SECRET, "type": {"name": SECRET},
            "param": [SECRET], "message": SECRET}}).encode()
        metrics = await self.execute(self.body(payload))
        self.assertEqual(metrics.get("temporary_error_body_status"), "parsed")
        for field in ("code", "type", "param"):
            self.assertIsNone(metrics.get("temporary_error_" + field))

    async def test_oversized_body_stops_reading_and_keeps_no_partial_fields(self):
        payload = b'{"error":{"param":"tool_choice","message":"' + b"x" * 16384
        metrics = await self.execute(self.body(payload, AssertionError("read beyond body cap")))
        self.assertEqual(metrics.get("temporary_error_body_status"), "too_large")
        self.assertEqual(self.calls.count("read"), 1)
        self.assertIsNone(metrics.get("temporary_error_param"))

    async def test_empty_malformed_and_encoded_bodies_are_content_free(self):
        for payload, headers, expected in ((b"", None, "empty"),
                (SECRET.encode(), None, "invalid_json"),
                (b"not decoded", {"content-encoding": "gzip"}, "unsupported_encoding")):
            with self.subTest(expected=expected):
                self.calls.clear()
                metrics = await self.execute(self.body(payload), headers=headers)
                self.assertEqual(metrics.get("temporary_error_body_status"), expected)

    async def test_body_timeout_still_closes_without_retry(self):
        calls = self.calls
        class Slow(httpx2.AsyncByteStream):
            async def __aiter__(self):
                calls.append("read")
                await asyncio.Event().wait()
                yield b""
            async def aclose(self):
                calls.append("body_close")
        with patch.object(runtime, "ERROR_BODY_TIMEOUT_SECONDS", 0.01, create=True):
            metrics = await asyncio.wait_for(self.execute(Slow()), 1)
        self.assertEqual(metrics.get("temporary_error_body_status"), "timeout")

    async def test_body_read_failure_is_nonfatal_and_does_not_expose_exception(self):
        metrics = await self.execute(self.body(httpx2.ReadError(SECRET)))
        self.assertEqual(metrics.get("temporary_error_body_status"), "read_error")

    async def test_empty_chunk_stream_cannot_evade_the_read_deadline(self):
        calls = self.calls
        class EmptyForever(httpx2.AsyncByteStream):
            async def __aiter__(self):
                while True:
                    yield b""
            async def aclose(self):
                calls.append("body_close")
        with patch.object(runtime, "ERROR_BODY_TIMEOUT_SECONDS", 0.01):
            metrics = await asyncio.wait_for(self.execute(EmptyForever()), 1)
        self.assertEqual(metrics.get("temporary_error_body_status"), "timeout")

    async def test_cancellation_during_body_read_closes_and_propagates(self):
        started = asyncio.Event()
        calls = self.calls
        class Slow(httpx2.AsyncByteStream):
            async def __aiter__(self):
                started.set()
                await asyncio.Event().wait()
                yield b""
            async def aclose(self):
                calls.append("body_close")
        transport = self.transport(Slow())
        try:
            with runtime.request_scope({"temporary_runtime": self.binding}) as metrics:
                task = asyncio.create_task(transport.handle_async_request(self.request()))
                try:
                    await asyncio.wait_for(started.wait(), 0.3)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                finally:
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertEqual(metrics.get("temporary_error_body_status"), "cancelled")
            self.assertTrue(metrics["temporary_local_stream_closed"])
            self.assertEqual(self.calls, ["dispatch", "body_close", "pool_close"])
        finally:
            await transport.aclose()

    async def test_close_failure_is_still_sticky_after_successful_diagnostic_read(self):
        transport = self.transport(self.body(b'{"error":{"param":"tools"}}',
                                             close_error=OSError("close failed")))
        try:
            with runtime.request_scope({"temporary_runtime": self.binding}) as metrics:
                with self.assertRaisesRegex(OSError, "close failed"):
                    await transport.handle_async_request(self.request())
            self.assertEqual(metrics.get("temporary_error_param"), "tools")
            self.assertTrue(metrics["temporary_local_stream_close_error"])
            self.assertFalse(metrics["temporary_local_stream_closed"])
            self.assertEqual(self.calls, ["dispatch", "read", "body_close", "pool_close"])
        finally:
            # This test intentionally retains the failed resource close.
            with self.assertRaisesRegex(OSError, "close failed"):
                await transport.aclose()

    def test_health_writer_rejects_forged_arbitrary_error_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "health.jsonl"
            model_policy.record_health({"temporary_error_code": SECRET,
                "temporary_error_type": SECRET, "temporary_error_param": SECRET,
                "temporary_error_body_status": SECRET, "temporary_error_message": SECRET}, path=path)
            self.assertNotIn(SECRET, path.read_text())


if __name__ == "__main__":
    unittest.main()
