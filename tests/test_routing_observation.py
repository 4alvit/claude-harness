"""Response completion is bounded transport evidence, not successful task work."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import routing_observation as observation
from fcc_vision_server import ModelRoutingMiddleware
from model_policy import select_model
if __package__:
    from .test_model_policy import snapshot
else:
    from test_model_policy import snapshot


MODEL = "open_router/cohere/north-mini-code:free"
SECRET = "SECRET_PROMPT_TOOL_ARGUMENT_AND_CREDENTIAL"


def message():
    return {"type": "message", "role": "assistant", "model": MODEL,
            "content": [{"type": "text", "text": SECRET}], "stop_reason": "end_turn"}


def sse(kind, value=None):
    value = {"type": kind} if value is None else value
    return ("event: " + kind + "\ndata: " + json.dumps(value) + "\n\n").encode()


def stream():
    return (sse("message_start", {"type": "message_start", "message": {"model": MODEL}})
            + sse("content_block_delta", {"type": "content_block_delta", "delta": {"text": SECRET}})
            + sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
            + sse("message_stop"))


class ResponseObservationTests(unittest.TestCase):
    def observer(self, *, kind="json", status=200, **kwargs):
        item = observation.ResponseObservation(requested_model=MODEL, **kwargs)
        item.start(status, [(b"content-type", b"application/json" if kind == "json" else b"text/event-stream")])
        return item

    def assert_private(self, item):
        result = item.finish()
        self.assertLessEqual(set(result), observation.HEALTH_KEYS)
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(item._json, b"")
        self.assertEqual(item._line, b"")
        self.assertEqual(item._data, b"")
        self.assertNotIn("resolved_upstream_model", result)
        self.assertNotIn("provider_dispatch_observed", result)
        return result

    def test_complete_json_retains_only_model_comparison(self):
        item = self.observer()
        raw = json.dumps(message()).encode()
        item.body(raw[:25], more_body=True)
        item.body(raw[25:])
        result = self.assert_private(item)
        self.assertEqual(result["response_state"], "complete")
        self.assertTrue(result["response_terminal_observed"])
        self.assertTrue(result["response_model_matches_requested"])
        self.assertEqual(item.finish(), result)
        item = self.observer()
        item.body(json.dumps({**message(), "model": SECRET}).encode())
        self.assertFalse(self.assert_private(item)["response_model_matches_requested"])

    def test_token_count_is_not_an_inference_terminal(self):
        for request_kind, expected in (("token_count", "complete"), ("inference", "unrecognized")):
            item = self.observer(request_kind=request_kind)
            item.body(b'{"input_tokens": 42}')
            self.assertEqual(item.finish()["response_state"], expected)
        item = self.observer(request_kind="token_count")
        item.body(b'{"input_tokens": true}')
        self.assertFalse(item.finish()["response_terminal_observed"])

    def test_sse_split_at_every_byte_and_crlf_or_cr_has_terminal(self):
        for raw in (stream(), stream().replace(b"\n", b"\r\n"), stream().replace(b"\n", b"\r")):
            item = self.observer(kind="sse")
            for byte in raw:
                item.body(bytes([byte]), more_body=True)
            item.body(b"")
            self.assertEqual(self.assert_private(item)["response_state"], "complete")

    def test_stream_error_after_http_200_and_even_after_terminal_wins(self):
        item = self.observer(kind="sse")
        item.body(stream() + sse("error", {"type": "error", "error": {"message": SECRET}}))
        self.assertEqual(self.assert_private(item)["response_state"], "stream_error")

    def test_truncated_stream_cannot_become_complete_from_a_stop_substring(self):
        for raw in (stream()[:-2], sse("message_start", {"type": "message_start", "message": {}}),
                    sse("content_block_delta", {"type": "content_block_delta", "delta": {"text": "message_stop"}})):
            item = self.observer(kind="sse")
            item.body(raw)
            self.assertEqual(item.finish()["response_state"], "truncated")

    def test_stop_without_start_or_duplicate_start_and_stop_are_invalid(self):
        for raw in (sse("message_stop"), stream() + sse("message_stop"), stream() + sse("message_start", {"type": "message_start", "message": {}})):
            item = self.observer(kind="sse")
            item.body(raw)
            self.assertEqual(item.finish()["response_state"], "invalid")

    def test_malformed_duplicate_nonfinite_or_wrong_utf8_are_invalid(self):
        for raw in (b'{"type":"message","type":"error"}', b'{"x":NaN}', b'\xff', b'[' * 2000):
            item = self.observer()
            item.body(raw)
            self.assertEqual(item.finish()["response_state"], "invalid")
        item = self.observer(kind="sse")
        item.body(b"event: message_stop\ndata: " + SECRET.encode() + b"\n\n")
        self.assertEqual(self.assert_private(item)["response_state"], "invalid")

    def test_overflowed_numbers_cannot_produce_completed_json_or_sse_observations(self):
        for number in (b"1e999", b"-1e999"):
            raw = json.dumps({**message(), "usage": {"output_tokens": "NUMBER"}}).encode()
            raw = raw.replace(b'"NUMBER"', number)
            item = self.observer()
            item.body(raw)
            with self.subTest(format="json", number=number):
                self.assertEqual(self.assert_private(item)["response_state"], "invalid")
            raw = sse("message_start", {"type": "message_start", "message": {"model": MODEL},
                                       "usage": {"output_tokens": "NUMBER"}})
            item = self.observer(kind="sse")
            item.body(raw.replace(b'"NUMBER"', number) + sse("message_stop"))
            with self.subTest(format="sse", number=number):
                self.assertEqual(self.assert_private(item)["response_state"], "invalid")

    def test_json_body_bound_does_not_buffer_oversized_response(self):
        item = self.observer()
        item.body(SECRET.encode() * observation.MAX_JSON_BYTES)
        result = self.assert_private(item)
        self.assertEqual(result["response_state"], "observation_limit")
        self.assertTrue(result["response_observation_limited"])

    def test_sse_event_line_and_total_bounds_do_not_accept_a_later_stop(self):
        cases = [b"data: " + b"x" * observation.MAX_SSE_EVENT_BYTES,
                 (b"data: {}\n" * 9000), b":" * (observation.MAX_SSE_BYTES + 1)]
        for raw in cases:
            item = self.observer(kind="sse")
            item.body(raw, more_body=True)
            item.body(stream())
            self.assertEqual(self.assert_private(item)["response_state"], "observation_limit")

    def test_cancellation_and_interruption_override_a_terminal(self):
        for flag, expected in (("cancelled", "cancelled"), ("interrupted", "interrupted")):
            item = self.observer(kind="sse")
            item.body(stream())
            self.assertEqual(item.finish(**{flag: True})["response_state"], expected)

    def test_disconnect_after_final_body_preserves_response_verdict(self):
        for kind, raw, expected in (("sse", stream(), "complete"),
                                   ("json", json.dumps(message()).encode(), "complete"),
                                   ("sse", stream()[:-2], "truncated"),
                                   ("sse", stream() + sse("error"), "stream_error"),
                                   ("json", b"invalid", "invalid")):
            item = self.observer(kind=kind)
            item.body(raw)
            item.disconnect()
            self.assertEqual(item.finish()["response_state"], expected)

    def test_disconnect_before_final_body_stays_failure_even_if_app_finishes(self):
        for app_finishes in (False, True):
            item = self.observer(kind="sse")
            item.body(stream(), more_body=True)
            item.disconnect()
            if app_finishes:
                item.body(b"")
            self.assertEqual(item.finish()["response_state"], "disconnected")

    def test_headers_only_missing_headers_unsupported_and_truncated_json(self):
        self.assertEqual(self.observer().finish()["response_state"], "headers_only")
        self.assertEqual(observation.ResponseObservation().finish()["response_state"], "not_started")
        item = self.observer()
        item.body(b'{"type":', more_body=True)
        self.assertEqual(item.finish()["response_state"], "truncated")
        for headers in ([], [(b"content-type", b"application/json"), (b"content-encoding", b"gzip")]):
            item = observation.ResponseObservation()
            item.start(200, headers)
            item.body(SECRET.encode())
            self.assertEqual(self.assert_private(item)["response_state"], "unrecognized")

    def test_http_error_and_json_error_are_not_success(self):
        item = self.observer(status=429)
        item.body(json.dumps({"error": SECRET}).encode())
        self.assertEqual(self.assert_private(item)["response_state"], "http_error")
        item = self.observer()
        item.body(json.dumps({"type": "error", "error": SECRET}).encode())
        self.assertEqual(self.assert_private(item)["response_state"], "response_error")

    def test_retry_after_is_bounded_numeric_or_aware_http_date_only(self):
        cases = [(b"0", 0), (b"120", 120), (b"9999999999", 86400), (b"-2", None),
                 (b"1.5", None), (SECRET.encode(), None), (b"9" * 200, None),
                 (b"Thu, 01 Jan 1970 00:02:00 GMT", 120),
                 (b"Wed, 31 Dec 1969 23:59:00 GMT", 0),
                 (b"Thu, 01 Jan 1970 00:02:00", None)]
        for raw, expected in cases:
            self.assertEqual(observation.retry_after_seconds([(b"retry-after", raw)], now=0), expected)
        self.assertIsNone(observation.retry_after_seconds([(b"retry-after", b"2"), (b"retry-after", b"3")]))

    def test_arbitrary_upstream_headers_do_not_establish_gateway_identity(self):
        item = observation.ResponseObservation()
        item.start(200, [(b"x-harness-upstream-provider", SECRET.encode()),
                         (b"x-omniroute-model", SECRET.encode())])
        result = self.assert_private(item)
        self.assertFalse(any(key.startswith("gateway_") for key in result))


class MiddlewareObservationTests(unittest.IsolatedAsyncioTestCase):
    async def execute(self, behavior, *, client_failure=False, audit_failure=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        health = Path(directory.name) / "health.jsonl"
        sent, dispatches = [], []
        payload = {"model": "haiku", "max_tokens": 32, "messages": [{"role": "user", "content": SECRET}]}
        receives = 0
        async def receive():
            nonlocal receives
            receives += 1
            return {"type": "http.request", "body": json.dumps(payload).encode()} if receives == 1 else {"type": "http.disconnect"}
        async def send(value):
            if client_failure and value["type"] == "http.response.body":
                raise OSError(SECRET)
            sent.append(value)
        async def app(scope, get, put):
            dispatches.append(json.loads((await get())["body"])["model"])
            await behavior(get, put)
        def selector(name, profile, **kwargs):
            return select_model(name, profile, snapshot=snapshot(), **kwargs)
        scope = {"type": "http", "method": "POST", "path": "/v1/messages",
                 "headers": [(b"x-harness-model", MODEL.encode()), (b"x-harness-run-id", b"observe-test")]}
        middleware = ModelRoutingMiddleware(app, selector=selector, health_path=health)
        import fcc_vision_server
        original_record = fcc_vision_server.record_health
        writes = 0
        def record(value, **kwargs):
            nonlocal writes
            writes += 1
            if writes == audit_failure:
                raise OSError(SECRET)
            original_record(value, **kwargs)
        error = None
        with patch.object(fcc_vision_server, "preview_fcc_request", return_value={}), patch.object(fcc_vision_server, "record_health", side_effect=record):
            try:
                await middleware(scope, receive, send)
            except (OSError, asyncio.CancelledError) as caught:
                error = caught
        events = [json.loads(line) for line in health.read_text().splitlines()] if health.exists() else []
        self.assertNotIn(SECRET, json.dumps(events))
        return events, dispatches, sent, error

    async def test_stream_200_error_has_one_dispatch_and_unchanged_response(self):
        raw = stream() + sse("error", {"type": "error", "error": {"message": SECRET}})
        async def behavior(get, put):
            await put({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
            await put({"type": "http.response.body", "body": raw})
        events, dispatched, sent, error = await self.execute(behavior)
        self.assertEqual(dispatched, [MODEL])
        self.assertEqual(sent[-1]["body"], raw)
        self.assertEqual(events[-1]["status"], "http_response")
        self.assertEqual(events[-1]["response_state"], "stream_error")
        self.assertIsNone(events[-1]["resolved_upstream_model"])
        self.assertIsNone(events[-1]["provider_dispatch_observed"])
        self.assertIsNone(error)

    async def test_cancel_disconnect_truncation_and_send_failure_never_replay(self):
        for case, expected in (("cancel", "cancelled"), ("disconnect", "disconnected"),
                               ("truncate", "truncated"), ("send_failure", "interrupted")):
            async def behavior(get, put):
                await put({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
                await put({"type": "http.response.body", "body": stream()[:-2], "more_body": True})
                if case == "cancel":
                    raise asyncio.CancelledError(SECRET)
                if case == "disconnect":
                    await get()
            events, dispatched, sent, error = await self.execute(behavior, client_failure=case == "send_failure")
            self.assertEqual(dispatched, [MODEL])
            self.assertEqual(events[-1]["response_state"], expected)
            self.assertFalse(events[-1]["response_body_complete"])

    async def test_normal_disconnect_after_delivered_terminal_body_is_complete(self):
        async def behavior(get, put):
            await put({"type": "http.response.start", "status": 200,
                       "headers": [(b"content-type", b"text/event-stream")]})
            await put({"type": "http.response.body", "body": stream()})
            self.assertEqual((await get())["type"], "http.disconnect")
        events, dispatched, sent, error = await self.execute(behavior)
        self.assertEqual(dispatched, [MODEL])
        self.assertEqual(events[-1]["response_state"], "complete")
        self.assertTrue(events[-1]["response_body_complete"])
        self.assertTrue(events[-1]["response_terminal_observed"])
        self.assertIsNone(error)

    async def test_pre_dispatch_audit_failure_blocks_and_completion_failure_never_replays(self):
        async def behavior(get, put):
            await put({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await put({"type": "http.response.body", "body": json.dumps(message()).encode()})
        events, dispatched, sent, error = await self.execute(behavior, audit_failure=1)
        self.assertEqual(dispatched, [])
        self.assertEqual(sent[0]["status"], 503)
        events, dispatched, sent, error = await self.execute(behavior, audit_failure=2)
        self.assertEqual(dispatched, [MODEL])
        self.assertEqual(len(events), 1)
        self.assertEqual(sent[0]["status"], 200)
