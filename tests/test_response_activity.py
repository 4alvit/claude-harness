"""Synthetic progress and stream-close receipts; no provider calls."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from routing_observation import ResponseActivity
from temporary_model_runtime import _ExpiringStream
from fcc_vision_server import ModelRoutingMiddleware
import liveness_store
from model_policy import select_model
try:
    from .test_model_policy import snapshot
except ImportError:
    from test_model_policy import snapshot


SECRET = "DO_NOT_PERSIST_MODEL_CONTENT"


def event(kind, **values):
    return ("event: " + kind + "\ndata: " + json.dumps({"type": kind, **values}) + "\n\n").encode()


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.activity = ResponseActivity(clock=lambda: self.now, admitted_monotonic=9.0)
        self.activity.headers(200, [(b"content-type", b"text/event-stream")])
        self.activity.received(event("message_start", message={"content": []}), more_body=True)

    def feed(self, data):
        self.now += 1
        self.activity.received(data, more_body=True)

    def test_headers_empty_chunks_pings_and_metadata_are_not_output(self):
        self.feed(b"")
        self.feed(b": heartbeat\n\n" + event("ping"))
        self.feed(event("content_block_delta", delta={"type": "signature_delta", "signature": SECRET}))
        self.feed(event("content_block_delta", delta={"type": "thinking_delta", "thinking": " \n"}))
        result = self.activity.snapshot()
        self.assertIsNone(result["first_output_monotonic"])
        self.assertIsNone(result["last_meaningful_monotonic"])
        self.assertEqual(result["heartbeat_events"], 2)
        self.assertGreater(result["body_bytes"], 0)
        self.assertEqual(result["delivered_bytes"], 0)

    def test_actual_thinking_counts_output_but_not_text_or_tool_progress(self):
        self.feed(event("content_block_delta", delta={"type": "thinking_delta", "thinking": SECRET}))
        first = self.activity.snapshot()
        self.assertEqual(first["thinking_events"], 1)
        self.assertEqual(first["first_output_monotonic"], 11.0)
        self.assertIsNone(first["first_meaningful_monotonic"])
        self.feed(event("content_block_delta", delta={"type": "text_delta", "text": SECRET}))
        second = self.activity.snapshot()
        self.assertEqual(second["first_output_monotonic"], 11.0)
        self.assertEqual(second["first_meaningful_monotonic"], 12.0)
        self.assertEqual(second["last_output_monotonic"], 12.0)
        self.assertEqual(second["text_events"], 1)
        self.assertNotIn(SECRET, json.dumps(second))
        self.assertFalse(second["remote_completion_verified"])

    def test_tool_start_and_nonempty_json_delta_are_progress(self):
        self.feed(event("content_block_start", index=0,
                        content_block={"type": "tool_use", "id": "synthetic", "name": SECRET, "input": {}}))
        self.feed(event("content_block_delta", index=0,
                        delta={"type": "input_json_delta", "partial_json": '{"x":1}'}))
        self.assertEqual(self.activity.snapshot()["tool_events"], 2)
        self.assertEqual(self.activity.snapshot()["last_meaningful_monotonic"], 12.0)

    def test_split_events_and_received_vs_delivered_bytes(self):
        raw = event("content_block_delta", delta={"type": "text_delta", "text": "ü" + SECRET})
        initial_bytes = self.activity.snapshot()["body_bytes"]
        for byte in raw:
            self.feed(bytes([byte]))
        result = self.activity.snapshot()
        self.assertEqual(result["text_events"], 1)
        self.assertEqual(result["body_bytes"], initial_bytes + len(raw))
        self.assertEqual(result["delivered_bytes"], 0)
        self.activity.delivered(raw[:10])
        self.assertEqual(self.activity.snapshot()["delivered_bytes"], 10)

    def test_malformed_and_oversized_payloads_do_not_invent_progress(self):
        self.feed(event("content_block_delta", delta={"type": [], "text": SECRET}))
        self.feed(event("content_block_delta", delta={"type": "text_delta", "text": {"bad": SECRET}}))
        self.feed(b"data: " + b"x" * (65 * 1024) + b"\n\n")
        self.feed(event("content_block_delta", delta={"type": "text_delta", "text": SECRET}))
        self.assertIsNone(self.activity.snapshot()["first_output_monotonic"])
        self.assertTrue(self.activity.parser.limited)

    def test_json_content_requires_complete_parse_and_is_never_persisted(self):
        self.activity = ResponseActivity(clock=lambda: self.now)
        self.activity.headers(200, [(b"content-type", b"application/json")])
        raw = json.dumps({"type": "message", "role": "assistant", "stop_reason": "end_turn",
                          "content": [{"type": "text", "text": SECRET}]}).encode()
        self.activity.received(raw[:-1], more_body=True)
        self.assertIsNone(self.activity.snapshot()["first_output_monotonic"])
        self.activity.received(raw[-1:], more_body=False)
        self.assertEqual(self.activity.snapshot()["text_events"], 1)
        self.assertNotIn(SECRET, json.dumps(self.activity.snapshot()))

    def test_application_terminal_does_not_imply_upstream_stream_closed(self):
        result = self.activity.snapshot(terminal=True)
        self.assertTrue(result["terminal"])
        self.assertFalse(result["local_stream_closed"])
        self.assertFalse(result["dispatch_observed"])
        result = self.activity.snapshot(terminal=True, metrics={
            "temporary_dispatch_observed": True, "temporary_local_stream_closed": True})
        self.assertTrue(result["local_stream_closed"])
        self.assertFalse(result["remote_completion_verified"])

    def test_pre_start_and_post_terminal_deltas_do_not_refresh_progress(self):
        activity = ResponseActivity(clock=lambda: self.now)
        activity.headers(200, [(b"content-type", b"text/event-stream")])
        delta = event("content_block_delta", delta={"type": "text_delta", "text": SECRET})
        activity.received(delta, more_body=True)
        self.assertIsNone(activity.snapshot()["first_output_monotonic"])
        activity.received(event("message_start", message={"content": []}), more_body=True)
        activity.received(delta, more_body=True)
        first = activity.snapshot()["last_output_monotonic"]
        activity.received(event("message_stop"), more_body=True)
        self.now += 1
        activity.received(delta, more_body=True)
        self.assertEqual(activity.snapshot()["last_output_monotonic"], first)
        self.assertEqual(activity.snapshot()["text_events"], 1)
        self.assertTrue(activity.parser.invalid)


class StreamCloseTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_is_acknowledged_only_after_underlying_close_returns(self):
        entered, release = asyncio.Event(), asyncio.Event()
        metrics, records = {}, []
        class Stream:
            async def aclose(self):
                entered.set()
                await release.wait()
        stream = _ExpiringStream(Stream(), {}, metrics=metrics,
                                 activity_callback=lambda: records.append(dict(metrics)))
        task = asyncio.create_task(stream.aclose())
        await entered.wait()
        self.assertFalse(metrics.get("temporary_local_stream_closed", False))
        self.assertEqual(records, [])
        release.set()
        await task
        self.assertTrue(records[-1]["temporary_local_stream_closed"])
        await stream.aclose()
        self.assertEqual(len(records), 1)

    async def test_close_error_is_sticky_even_if_later_cleanup_returns(self):
        metrics = {}
        class Stream:
            calls = 0
            async def aclose(self):
                self.calls += 1
                if self.calls == 1:
                    raise OSError("synthetic close failure")
        stream = _ExpiringStream(Stream(), {}, metrics=metrics)
        with self.assertRaises(OSError):
            await stream.aclose()
        await stream.aclose()
        self.assertTrue(metrics["temporary_local_stream_close_error"])
        self.assertFalse(metrics["temporary_local_stream_closed"])

    async def test_cancelled_close_cannot_authorize_replay(self):
        class Stream:
            async def aclose(self):
                raise asyncio.CancelledError
        metrics = {}
        stream = _ExpiringStream(Stream(), {}, metrics=metrics)
        with self.assertRaises(asyncio.CancelledError):
            await stream.aclose()
        self.assertTrue(metrics["temporary_local_stream_close_error"])
        self.assertFalse(metrics.get("temporary_local_stream_closed", False))

    async def test_concurrent_close_only_closes_underlying_stream_once(self):
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []
        class Stream:
            async def aclose(self):
                calls.append("close")
                entered.set()
                await release.wait()
        metrics = {}
        stream = _ExpiringStream(Stream(), {}, metrics=metrics)
        first = asyncio.create_task(stream.aclose())
        await entered.wait()
        second = asyncio.create_task(stream.aclose())
        await asyncio.sleep(0)
        self.assertEqual(calls, ["close"])
        release.set()
        await asyncio.gather(first, second)
        self.assertEqual(calls, ["close"])
        self.assertTrue(metrics["temporary_local_stream_closed"])


class ActivityMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def run_request(self, *, nonce=True, token_count=False, fail_write=False, fail_send=False, sealed=False,
                          fail_health=False, fail_final_write=False, seal_after=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        root.chmod(0o700)
        run_id, secret = "activity-test", "a" * 32
        directory = root / ".runs" / run_id
        directory.mkdir(mode=0o700, parents=True)
        selection = select_model("qwen", "workspace", snapshot=snapshot())
        liveness_store.prepare_run(directory, run_id, secret, model=selection["fcc_model"], root=root)
        if sealed:
            liveness_store.seal_run(run_id, secret, root=root)
        invoked, sent, before_send = [], [], []
        async def app(scope, receive, send):
            invoked.append(scope["headers"])
            await receive()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream")]})
            await send({"type": "http.response.body", "body":
                        event("message_start", message={"content": []}) +
                        event("content_block_delta", delta={"type": "text_delta", "text": SECRET}),
                        "more_body": True})
        payload = {"model": "haiku", "max_tokens": 32, "messages": [{"role": "user", "content": "synthetic"}]}
        async def receive():
            return {"type": "http.request", "body": json.dumps(payload).encode(), "more_body": False}
        async def send(message):
            if message["type"] == "http.response.body" and invoked:
                before_send.append(liveness_store.snapshot(run_id, secret, root=root))
                if fail_send:
                    raise OSError("synthetic client disconnect")
            sent.append(message)
        headers = [(b"x-harness-model", selection["fcc_model"].encode()), (b"x-harness-run-id", run_id.encode())]
        if nonce:
            headers.append((b"x-harness-liveness", secret.encode()))
        scope = {"type": "http", "method": "POST", "path": "/v1/messages/count_tokens" if token_count else "/v1/messages",
                 "headers": headers}
        middleware = ModelRoutingMiddleware(app, selector=lambda *args, **kwargs: selection,
                                            activity_root=root, health_path=root/"health.jsonl")
        original_write = liveness_store.RequestActivity.write
        def write(recorder, update):
            if fail_final_write and update.get("terminal"):
                raise liveness_store.LivenessError("synthetic final write failure")
            return original_write(recorder, update)
        with patch("fcc_vision_server.preview_fcc_request", return_value={}), \
                patch.object(liveness_store.RequestActivity, "write", write):
            if fail_write:
                with patch.object(liveness_store.RequestActivity, "write", side_effect=liveness_store.LivenessError("write failed")):
                    await middleware(scope, receive, send)
            elif fail_send:
                with self.assertRaises(OSError):
                    await middleware(scope, receive, send)
            elif fail_health:
                with patch("fcc_vision_server.record_health", side_effect=OSError("synthetic audit failure")):
                    await middleware(scope, receive, send)
            else:
                await middleware(scope, receive, send)
        if seal_after:
            liveness_store.seal_run(run_id, secret, root=root)
        return liveness_store.snapshot(run_id, secret, root=root), invoked, sent, before_send

    async def test_records_received_progress_before_client_delivery_without_fake_close(self):
        state, invoked, _, before = await self.run_request(fail_send=True)
        row = state["requests"][0]
        self.assertEqual(row["text_events"], 1)
        self.assertEqual(row["delivered_bytes"], 0)
        self.assertIsNotNone(before[0]["requests"][0]["first_output_monotonic"])
        self.assertTrue(row["terminal"])
        self.assertFalse(row["local_stream_closed"])
        self.assertFalse(any(key.lower() == b"x-harness-liveness" for key, _ in invoked[0]))
        self.assertNotIn(SECRET, json.dumps(state))

    async def test_missing_nonce_and_sealed_admission_block_before_app(self):
        for options in ({"nonce": False}, {"sealed": True}):
            state, invoked, sent, _ = await self.run_request(**options)
            self.assertEqual(invoked, [])
            self.assertEqual(sent[0]["status"], 503)
            self.assertEqual(state["requests"], [])

    async def test_failed_activity_persistence_blocks_before_dispatch(self):
        _, invoked, sent, _ = await self.run_request(fail_write=True)
        self.assertEqual(invoked, [])
        self.assertEqual(sent[0]["status"], 503)

    async def test_token_count_is_excluded_from_model_progress(self):
        state, invoked, _, _ = await self.run_request(token_count=True)
        self.assertEqual(len(invoked), 1)
        self.assertEqual(state["requests"], [])

    async def test_missing_close_ack_never_proves_quiescence(self):
        state, invoked, _, _ = await self.run_request(seal_after=True)
        self.assertEqual(len(invoked), 1)
        self.assertTrue(state["requests"][0]["terminal"])
        self.assertFalse(state["requests"][0]["dispatch_observed"])
        self.assertFalse(state["all_closed"])

    async def test_audit_failure_after_admission_keeps_pending_receipt(self):
        state, invoked, sent, _ = await self.run_request(fail_health=True, seal_after=True)
        self.assertEqual(invoked, [])
        self.assertEqual(sent[0]["status"], 503)
        self.assertEqual(len(state["requests"]), 1)
        self.assertFalse(state["requests"][0]["terminal"])
        self.assertFalse(state["all_closed"])

    async def test_final_persistence_failure_cannot_invent_terminal_ack(self):
        state, invoked, _, _ = await self.run_request(fail_final_write=True, seal_after=True)
        self.assertEqual(len(invoked), 1)
        self.assertFalse(state["requests"][0]["terminal"])
        self.assertFalse(state["all_closed"])


class ActualFCCActivityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        try:
            from .test_temporary_model_policy import TemporaryPolicyTests
        except ImportError:
            from test_temporary_model_policy import TemporaryPolicyTests
        TemporaryPolicyTests.setUp(self)

    async def test_actual_fcc_stream_retains_content_free_progress_and_close_ack(self):
        try:
            from . import test_temporary_model_runtime as fixtures
        except ImportError:
            import test_temporary_model_runtime as fixtures
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        root = (self.path.parent / "journal-root").resolve()
        run_id, nonce = "temporary-runtime-test", "b" * 32
        directory = root / ".runs" / run_id
        directory.mkdir(mode=0o700, parents=True)
        original = fixtures.ModelRoutingMiddleware
        def monitored(app, **kwargs):
            selected = kwargs["selector"]()
            liveness_store.prepare_run(directory, run_id, nonce, model=selected["fcc_model"], root=root)
            middleware = original(app, **kwargs, activity_root=root)
            async def wrapped(scope, receive, send):
                scope = {**scope, "headers": [*scope["headers"], (b"x-harness-liveness", nonce.encode())]}
                await middleware(scope, receive, send)
            return wrapped
        with patch.object(fixtures, "ModelRoutingMiddleware", side_effect=monitored):
            response = await fixtures.TemporaryRuntimeTests.exercise(
                self, request_fields={"stream": True}, return_reasoning=True, streaming_transport=True)
        self.assertEqual(response.status_code, 200)
        state = liveness_store.seal_run(run_id, nonce, root=root)
        self.assertTrue(state["all_closed"], state)
        self.assertEqual(len(state["requests"]), 1)
        row = state["requests"][0]
        self.assertTrue(row["dispatch_observed"])
        self.assertTrue(row["response_terminal_observed"])
        self.assertGreater(row["thinking_events"], 0)
        self.assertGreater(row["text_events"], 0)
        self.assertEqual(row["body_bytes"], row["delivered_bytes"])
        self.assertFalse(row["remote_completion_verified"])
        self.assertNotIn("synthetic reasoning marker", json.dumps(state))
        self.assertNotIn("READY", json.dumps(state))

    async def test_headers_observation_failure_closes_acquired_response(self):
        import httpx2
        import temporary_model_policy as policy
        import temporary_model_runtime as runtime
        created = policy.enable_ollama(["workspace"])
        lease = policy.find(created["selector"])
        closed, sent = [], []
        class Stream(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b"data: synthetic\n\n"
            async def aclose(self):
                closed.append(True)
        async def upstream(request):
            sent.append(request)
            return httpx2.Response(200, stream=Stream())
        writes = []
        def observer():
            writes.append(True)
            if len(writes) >= 2:
                raise liveness_store.LivenessError("synthetic journal unavailable")
        transport = runtime.TemporaryTransport(lease, transport=httpx2.MockTransport(upstream))
        try:
            with runtime.request_scope({"temporary_runtime": policy.binding(lease)},
                                       activity_callback=observer) as metrics:
                with self.assertRaisesRegex(liveness_store.LivenessError, "journal unavailable"):
                    await transport.handle_async_request(httpx2.Request(
                        "POST", runtime.BASE_URLS["ollama_cloud"] + "/chat/completions",
                        json={"model": lease["model_id"], "max_tokens": 128}))
                self.assertEqual(len(sent), 1)
                self.assertEqual(closed, [True])
                self.assertTrue(metrics["temporary_local_stream_closed"])
        finally:
            await transport.aclose()

    async def test_sealed_admission_blocks_the_actual_transport_dispatch(self):
        import httpx2
        import temporary_model_policy as policy
        import temporary_model_runtime as runtime
        created = policy.enable_ollama(["workspace"])
        lease = policy.find(created["selector"])
        root = (self.path.parent / "sealed-journal").resolve()
        run_id, nonce = "sealed-run", "c" * 32
        directory = root / ".runs" / run_id
        directory.mkdir(mode=0o700, parents=True)
        liveness_store.prepare_run(directory, run_id, nonce, model=created["fcc_model"], root=root)
        recorder = liveness_store.open_request_activity(
            run_id, nonce, "request-one", model=created["fcc_model"], root=root)
        activity = ResponseActivity(admitted_monotonic=recorder.admitted_monotonic)
        liveness_store.seal_run(run_id, nonce, root=root)
        sent = []
        async def upstream(request):
            sent.append(request)
            return httpx2.Response(200, content=b"{}")
        transport = runtime.TemporaryTransport(lease, transport=httpx2.MockTransport(upstream))
        try:
            def observer():
                recorder.write(activity.snapshot(metrics=metrics))
            with runtime.request_scope({"temporary_runtime": policy.binding(lease)},
                                       activity_callback=observer) as metrics:
                request = httpx2.Request(
                    "POST", runtime.BASE_URLS["ollama_cloud"] + "/chat/completions",
                    json={"model": lease["model_id"], "max_tokens": 128})
                with self.assertRaises(liveness_store.LivenessError):
                    await transport.handle_async_request(request)
                # Even if an outer caller retries, the one-dispatch guard is
                # unchanged and there can be no new upstream request.
                self.assertEqual((await transport.handle_async_request(request)).status_code, 400)
            self.assertEqual(sent, [])
            row = liveness_store.snapshot(run_id, nonce, root=root)["requests"][0]
            self.assertFalse(row["dispatch_observed"])
        finally:
            await transport.aclose()

if __name__ == "__main__":
    unittest.main()
