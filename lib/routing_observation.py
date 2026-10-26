"""Bounded response-shape observations, never model quality or upstream identity.

Only fixed labels, booleans and a clamped Retry-After leave the observer. Response
content stays in bounded transient buffers and is discarded at finalization.
Gateway route reports are handled separately by the optional owned transport.
"""
from __future__ import annotations

from email.utils import parsedate_to_datetime
import json
import math
import re
import time

MAX_JSON_BYTES = 1024 * 1024
MAX_SSE_EVENT_BYTES = 64 * 1024
MAX_SSE_BYTES = 8 * 1024 * 1024
MAX_RETRY_AFTER_SECONDS = 86400
HEALTH_KEYS = frozenset({
    "response_observation_version", "response_state", "response_format",
    "response_body_complete", "response_terminal_observed", "response_observation_limited",
    "response_model_matches_requested", "retry_after_seconds", "retry_after_observed_at",
})
_LINE_END = re.compile(br"\r\n|\r|\n")


def _json_value(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError("Duplicate response field")
            value[key] = item
        return value
    def constant(_value):
        raise ValueError("Nonfinite response value")
    def number(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("Nonfinite response value")
        return parsed
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                      parse_constant=constant, parse_float=number)


def _header(headers, name):
    values = [value for key, value in headers if isinstance(key, bytes)
              and key.lower() == name and isinstance(value, bytes)]
    return values[0] if len(values) == 1 else None


def retry_after_seconds(headers, *, now=None):
    """Accept one standard delay or HTTP date; never retain arbitrary header text."""
    raw = _header(headers, b"retry-after")
    if raw is None or len(raw) > 128:
        return None
    try:
        value = raw.decode("ascii").strip()
        if re.fullmatch(r"[0-9]{1,10}", value):
            return min(int(value), MAX_RETRY_AFTER_SECONDS)
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            return None
        delay = date.timestamp() - (time.time() if now is None else now)
        return min(MAX_RETRY_AFTER_SECONDS, max(0, math.ceil(delay)))
    except (ValueError, TypeError, UnicodeError, OverflowError):
        return None


class ResponseObservation:
    def __init__(self, *, request_kind="inference", requested_model=None, payload_observer=None):
        if request_kind not in {"inference", "token_count"}:
            raise ValueError("Unknown response observation request kind")
        self.request_kind = request_kind
        self.requested_model = requested_model
        self.status = None
        self.format = "unknown"
        self.complete = False
        self.terminal = False
        self.limited = False
        self.invalid = False
        self.error = False
        self.model_matches = None
        self.retry_after = None
        self.retry_after_observed_at = None
        self._json = bytearray()
        self._line = bytearray()
        self._data = bytearray()
        self._event_name = b""
        self._event_bytes = 0
        self._sse_bytes = 0
        self._body_seen = False
        self._skip_lf = False
        self._message_started = False
        self._disconnected_early = False
        self._finished = None
        self._payload_observer = payload_observer

    def start(self, status, headers):
        if self.status is not None:
            self.invalid = True
            return
        self.status = status if type(status) is int and 100 <= status <= 599 else 0
        if self.status == 0:
            self.invalid = True
        observed_at = time.time()
        self.retry_after = retry_after_seconds(headers, now=observed_at)
        self.retry_after_observed_at = observed_at if self.retry_after is not None else None
        content_type = _header(headers, b"content-type")
        encoding = _header(headers, b"content-encoding")
        if encoding not in (None, b"identity"):
            self.format = "unsupported"
        elif content_type is not None:
            kind = content_type.split(b";", 1)[0].strip().lower()
            self.format = {b"application/json": "json", b"text/event-stream": "anthropic_sse"}.get(kind, "unsupported")

    def _limit(self):
        self.limited = True
        self._clear_buffers()

    def _clear_buffers(self):
        self._json.clear()
        self._line.clear()
        self._data.clear()
        self._event_name = b""

    def _model(self, value):
        # Arbitrary response model strings can contain user data. Retain only a
        # comparison to the already recorded requested route, never that string.
        if isinstance(value, str) and isinstance(self.requested_model, str):
            matches = value == self.requested_model
            self.model_matches = matches if self.model_matches is None else self.model_matches and matches

    def body(self, chunk, *, more_body=False):
        if self._finished is not None:
            return
        if self.status is None or self.complete:
            self.invalid = True
        if not isinstance(chunk, bytes):
            self.invalid = True
            return
        self._body_seen = self._body_seen or bool(chunk)
        if not self.limited:
            if self.format == "json":
                if len(self._json) + len(chunk) > MAX_JSON_BYTES:
                    self._limit()
                else:
                    self._json.extend(chunk)
            elif self.format == "anthropic_sse":
                self._sse_bytes += len(chunk)
                if self._sse_bytes > MAX_SSE_BYTES:
                    self._limit()
                else:
                    self._sse(chunk)
        if not more_body:
            self.complete = True
            if self.format == "json" and not self.limited:
                self._json_result()

    def _json_result(self):
        try:
            value = _json_value(self._json)
        except (ValueError, UnicodeError, RecursionError):
            self.invalid = True
            return
        finally:
            self._json.clear()
        if not isinstance(value, dict):
            self.invalid = True
        elif value.get("type") == "error" or "error" in value:
            self.error = True
        elif self.request_kind == "token_count":
            self.terminal = type(value.get("input_tokens")) is int and value["input_tokens"] >= 0
        else:
            self.terminal = (value.get("type") == "message" and value.get("role") == "assistant"
                             and isinstance(value.get("content"), list)
                             and isinstance(value.get("stop_reason"), str) and bool(value["stop_reason"]))
            self._model(value.get("model"))
            if self._payload_observer is not None and self.terminal:
                self._payload_observer(value)

    def _sse(self, chunk):
        start = 0
        if self._skip_lf and chunk:
            start = int(chunk[0] == 10)
            self._skip_lf = False
        for match in _LINE_END.finditer(chunk, start):
            self._append_line(chunk[start:match.start()])
            if self.limited:
                return
            self._sse_line(bytes(self._line))
            self._line.clear()
            if self.limited:
                return
            start = match.end()
            self._skip_lf = match.group() == b"\r" and start == len(chunk)
        self._append_line(chunk[start:])

    def _append_line(self, part):
        if len(self._line) + len(part) > MAX_SSE_EVENT_BYTES:
            self._limit()
        else:
            self._line.extend(part)

    def _sse_line(self, line):
        if not line:
            self._sse_event()
            self._data.clear()
            self._event_name = b""
            self._event_bytes = 0
            return
        self._event_bytes += len(line)
        if self._event_bytes > MAX_SSE_EVENT_BYTES:
            self._limit()
            return
        field, _, value = line.partition(b":")
        if not field and self._payload_observer is not None:
            self._payload_observer({"type": "ping"})
        if value.startswith(b" "):
            value = value[1:]
        if field == b"event":
            self._event_name = value
        elif field == b"data":
            self._data.extend(value + b"\n")

    def _sse_event(self):
        if not self._data:
            return
        if self._event_name == b"error":
            self.error = True
        try:
            value = _json_value(self._data)
        except (ValueError, UnicodeError, RecursionError):
            self.invalid = True
            return
        if not isinstance(value, dict):
            self.invalid = True
            return
        kind = value.get("type")
        if self._event_name and self._event_name != str(kind).encode("utf-8", errors="replace"):
            self.invalid = True
        if kind == "error":
            self.error = True
        elif kind == "message_start":
            if self._message_started or self.terminal or not isinstance(value.get("message"), dict):
                self.invalid = True
            else:
                self._message_started = True
                self._model(value["message"].get("model"))
        elif kind == "message_stop":
            if not self._message_started or self.terminal:
                self.invalid = True
            else:
                self.terminal = True
        elif self.terminal and kind != "ping":
            self.invalid = True
        if (self._payload_observer is not None and not self.invalid and not self.error
                and (self._message_started or kind == "ping")):
            self._payload_observer(value)

    def disconnect(self):
        # ASGI servers/test transports can report disconnect once the final
        # body was delivered normally. Only a disconnect before that boundary
        # makes delivery uncertain, even if the app writes more bytes later.
        if not self.complete:
            self._disconnected_early = True

    def finish(self, *, cancelled=False, interrupted=False):
        if self._finished is not None:
            return dict(self._finished)
        if cancelled:
            state = "cancelled"
        elif self._disconnected_early:
            state = "disconnected"
        elif interrupted:
            state = "interrupted"
        elif self.status is None:
            state = "not_started"
        elif not 200 <= self.status < 300:
            state = "http_error"
        elif self.error:
            state = "stream_error" if self.format == "anthropic_sse" else "response_error"
        elif self.limited:
            state = "observation_limit"
        elif self.invalid:
            state = "invalid"
        elif not self.complete:
            state = "truncated" if self._body_seen else "headers_only"
        elif self.format in {"unknown", "unsupported"}:
            state = "unrecognized"
        elif self.format == "anthropic_sse" and (self._line or self._data or self._event_bytes or not self.terminal):
            state = "truncated"
        else:
            state = "complete" if self.terminal else "unrecognized"
        result = {"response_observation_version": 1, "response_state": state,
                  "response_format": self.format, "response_body_complete": self.complete,
                  "response_terminal_observed": self.terminal,
                  "response_observation_limited": self.limited,
                  "response_model_matches_requested": self.model_matches,
                  "retry_after_seconds": self.retry_after, "retry_after_observed_at": self.retry_after_observed_at}
        self._clear_buffers()
        self._finished = result
        return dict(result)


class ResponseActivity:
    """Content-free progress at the converted-response boundary, before send().

    This uses a separate bounded parser so downstream completion observations
    retain their existing after-send semantics. Neither bytes nor heartbeat
    events establish model output or successful task completion.
    """

    def __init__(self, *, clock=time.monotonic, admitted_monotonic=None):
        self.clock = clock
        self.values = {
            "stage": "admitted", "admitted_monotonic": clock() if admitted_monotonic is None else admitted_monotonic,
            **{name + "_monotonic": None for name in (
                "headers", "first_output", "last_output", "first_meaningful",
                "last_meaningful", "first_body", "last_body")},
            **{name: 0 for name in ("body_bytes", "delivered_bytes", "text_events",
                                   "tool_events", "thinking_events", "heartbeat_events")},
        }
        self.parser = ResponseObservation(payload_observer=self._payload)

    def _increment(self, name, value=1):
        self.values[name] = min(1_000_000_000_000, self.values[name] + value)

    def _output(self, category, value):
        if not isinstance(value, str) or not value.strip():
            return
        now = self.clock()
        self._increment(category + "_events")
        if self.values["first_output_monotonic"] is None:
            self.values["first_output_monotonic"] = now
        self.values["last_output_monotonic"] = now
        if category != "thinking":
            if self.values["first_meaningful_monotonic"] is None:
                self.values["first_meaningful_monotonic"] = now
            self.values["last_meaningful_monotonic"] = now

    def _block(self, block):
        if not isinstance(block, dict):
            return
        kind = block.get("type")
        if kind == "text":
            self._output("text", block.get("text"))
        elif kind == "thinking":
            self._output("thinking", block.get("thinking"))
        elif kind == "tool_use" and isinstance(block.get("input"), dict):
            self._output("tool", block.get("name"))

    def _payload(self, value):
        kind = value.get("type")
        if not isinstance(kind, str):
            return
        if kind == "ping":
            self._increment("heartbeat_events")
        elif kind == "content_block_delta":
            delta = value.get("delta")
            if not isinstance(delta, dict):
                return
            delta_kind = delta.get("type")
            if not isinstance(delta_kind, str):
                return
            category = {"text_delta": ("text", "text"),
                        "thinking_delta": ("thinking", "thinking"),
                        "input_json_delta": ("tool", "partial_json")}.get(delta_kind)
            if category is not None:
                self._output(category[0], delta.get(category[1]))
        elif kind == "content_block_start":
            self._block(value.get("content_block"))
        elif kind in {"message", "message_start"}:
            message = value.get("message") if kind == "message_start" else value
            if isinstance(message, dict) and isinstance(message.get("content"), list):
                for block in message["content"][:256]:
                    self._block(block)

    def headers(self, status, headers):
        self.values.update(stage="headers", headers_monotonic=self.clock())
        self.parser.start(status, headers)

    def received(self, chunk, *, more_body):
        if isinstance(chunk, bytes) and chunk:
            now = self.clock()
            if self.values["first_body_monotonic"] is None:
                self.values["first_body_monotonic"] = now
            self.values["last_body_monotonic"] = now
            self.values["stage"] = "streaming"
            self._increment("body_bytes", len(chunk))
        self.parser.body(chunk, more_body=more_body)

    def delivered(self, chunk):
        if isinstance(chunk, bytes):
            self._increment("delivered_bytes", len(chunk))

    def snapshot(self, *, terminal=False, metrics=None):
        metrics = metrics or {}
        prefix = "upstream_" if "upstream_dispatch_observed" in metrics else "temporary_"
        return {
            **self.values, "stage": "closed" if terminal else self.values["stage"],
            "terminal": terminal, "response_terminal_observed": self.parser.terminal,
            "local_stream_closed": metrics.get(prefix + "local_stream_closed") is True,
            "close_error": metrics.get(prefix + "local_stream_close_error") is True,
            "dispatch_observed": metrics.get(prefix + "dispatch_observed") is True,
            "remote_completion_verified": False,
            "observation_boundary": "fcc_converted_response_before_downstream_send",
        }
