"""Read-only CLI response usage, never a substitute for context admission.

Completed response counts are CLI-reported evidence, not an independent
measurement of the next request. Final result usage is cumulative.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat

from nofollow import open_directory_component

MAX_BYTES = 16 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_EVENTS = 20000
MAX_COUNT = 10**9
COUNTS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
COMPLETE_STOPS = {"end_turn", "tool_use", "stop_sequence"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}\Z")


def _identifier(value):
    return value if isinstance(value, str) and IDENTIFIER.fullmatch(value) else None


def _usage(value):
    if not isinstance(value, dict) or not {"input_tokens", "output_tokens"} <= value.keys():
        return None
    result = {}
    for key in COUNTS:
        count = value.get(key)
        if count is not None and (type(count) is not int or not 0 <= count <= MAX_COUNT):
            return None
        if key in {"input_tokens", "output_tokens"} and count is None:
            return None
        result[key] = count
    return result if any(value for value in result.values() if value is not None) else None


def _json(raw):
    def fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate event field")
            result[key] = value
        return result
    return json.loads(raw.decode("utf-8"), object_pairs_hook=fields,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")))


class Observation:
    """Keep bounded metadata, never message content or aggregate totals."""
    def __init__(self):
        self.session = None
        self.model = None
        self.last = None
        self.reason = "no_completed_response_usage"
        self.fresh = False
        self.seen = {}
        self.counts = {key: 0 for key in ("events", "completed_responses", "duplicates",
                                        "partial_or_unmeasured", "subagent_events", "aggregate_results")}

    def invalidate(self, reason):
        self.fresh = False
        self.reason = reason

    def feed(self, event, line):
        self.counts["events"] += 1
        if not isinstance(event, dict):
            raise ValueError("Event must be an object")
        if event.get("parent_tool_use_id") is not None:
            self.counts["subagent_events"] += 1
            return
        session = _identifier(event.get("session_id"))
        if session is not None:
            if session != self.session and (self.session is not None or self.last is not None):
                self.invalidate("session_changed")
                self.model = None
            self.session = session
        kind = event.get("type")
        if kind == "system":
            if (event.get("subtype") == "compact_boundary"
                    or event.get("subtype") == "status" and event.get("status") == "compacting"):
                self.invalidate("compaction_observed")
            elif event.get("subtype") == "init":
                new_model = _identifier(event.get("model"))
                if new_model != self.model and (self.model is not None or self.last is not None):
                    self.invalidate("model_changed")
                self.model = new_model
            return
        if kind == "stream_event":
            # Partial stream fragments never establish a completed response.
            self.invalidate("partial_stream_observed")
            return
        if kind == "result":
            self.counts["aggregate_results"] += 1
            if event.get("is_error") is not False or event.get("subtype") != "success":
                self.invalidate("run_error_or_incomplete")
            return
        if kind == "error":
            self.invalidate("run_error_or_incomplete")
            return
        if kind == "user":
            self.invalidate("later_input_observed")
            return
        if kind != "assistant":
            return
        message = event.get("message")
        if not isinstance(message, dict):
            self.invalidate("invalid_assistant_metadata")
            return
        model = _identifier(message.get("model"))
        if model is not None:
            if self.model is not None and model != self.model:
                self.invalidate("model_changed")
            self.model = model
        usage = _usage(message.get("usage"))
        identifier = _identifier(message.get("id"))
        stop_reason = message.get("stop_reason")
        if (not isinstance(stop_reason, str) or stop_reason not in COMPLETE_STOPS or usage is None
                or identifier is None or event.get("error") is not None):
            self.counts["partial_or_unmeasured"] += 1
            self.invalidate("later_response_unmeasured")
            return
        key = (self.session, identifier)
        fingerprint = (model, tuple(usage.items()), message["stop_reason"])
        if key in self.seen:
            self.counts["duplicates"] += 1
            if self.seen[key] != fingerprint:
                self.invalidate("conflicting_duplicate_response")
            return
        self.seen[key] = fingerprint
        self.counts["completed_responses"] += 1
        self.last = {**usage, "model": model, "source_line": line,
                     "stop_reason": message["stop_reason"], "basis": "cli_reported_completed_response"}
        self.fresh = True
        self.reason = "latest_completed_response"

    def report(self):
        return {"schema": 1,
                "freshness": "latest_completed_response" if self.fresh else "historical" if self.last else "unknown",
                "reason": self.reason, "model": self.model,
                "last_complete_response": self.last,
                "current_context_tokens": None, "context_window_tokens": None,
                "counts": self.counts,
                "scope": "CLI-reported response counts only; no current-context total, token estimate, remaining capacity or billing calculation"}


def _directory(path):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Run directory must be an absolute path without parent components")
    fd = open_directory_component(path.anchor)
    try:
        for part in path.parts[1:]:
            child = open_directory_component(part, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def observe(run_dir, *, max_bytes=MAX_BYTES, max_line_bytes=MAX_LINE_BYTES, max_events=MAX_EVENTS):
    for value, maximum in ((max_bytes, MAX_BYTES), (max_line_bytes, MAX_LINE_BYTES), (max_events, MAX_EVENTS)):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Scan bounds must be positive integers within the supported maximum")
    observation = Observation()
    root = _directory(run_dir)
    try:
        fd = os.open("stdout.jsonl", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
    finally:
        os.close(root)
    digest = hashlib.sha256()
    read_bytes = lines = 0
    issue = None
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("stdout.jsonl must be a regular file")
        while True:
            raw = stream.readline(min(max_line_bytes, max_bytes - read_bytes) + 1)
            if not raw:
                break
            digest.update(raw)
            read_bytes += len(raw)
            lines += 1
            if read_bytes > max_bytes or len(raw) > max_line_bytes or lines > max_events:
                issue = "scan_limit_reached"
                break
            if not raw.endswith(b"\n"):
                issue = "incomplete_last_line"
                break
            try:
                observation.feed(_json(raw), lines)
            except (ValueError, UnicodeError, RecursionError):
                issue = "invalid_event"
                break
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            issue = "source_changed_during_read"
    if issue:
        observation.invalidate(issue)
    return {**observation.report(), "scan_complete": issue is None,
            "source": {"name": "stdout.jsonl", "bytes_read": read_bytes, "lines_read": lines,
                       "read_sha256": digest.hexdigest(), "hash_scope": "complete_file" if issue is None else "read_prefix"}}


def describe(report):
    lines = ["Current context: unknown (response usage is not the next request's size)",
             "Context window: unknown", f"Observation: {report['freshness']} ({report['reason']})"]
    last = report["last_complete_response"]
    if last:
        values = ", ".join(f"{key}={last[key] if last[key] is not None else 'unknown'}" for key in COUNTS)
        lines.append(f"Last complete response at line {last['source_line']}: {values}")
    else:
        lines.append("No qualifying complete response usage was observed.")
    lines.append("Scan: " + ("complete" if report["scan_complete"] else "incomplete; prior values are historical only"))
    return "\n".join(lines)
