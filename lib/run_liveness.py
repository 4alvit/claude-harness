"""Opt-in wall-clock watchdogs over trusted, content-free proxy observations."""
from __future__ import annotations

import math
import time


class LivenessTimeout(Exception):
    """An explicitly configured liveness deadline expired."""

    def __init__(self, code, observation):
        super().__init__(code)
        self.code = code
        self.observation = observation


def duration(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Liveness timeout must be numeric, not boolean")
    value = float(value)
    if not math.isfinite(value) or not 0.1 <= value <= 7200:
        raise ValueError("Liveness timeout must be between 0.1 and 7200 seconds")
    return value


def _stamp(value, now):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or value > now:
        raise ValueError("Invalid monotonic liveness timestamp")
    return value


class Watchdog:
    """Distinguish model activity from meaningful text/tool progress.

    Nonempty thinking deltas are model activity, but never evidence of task
    progress or correctness. HTTP headers, pings and arbitrary bytes satisfy
    neither timer. The total deadline still bounds endless active reasoning.
    """

    def __init__(self, *, started, first_output_timeout=None, idle_output_timeout=None):
        self.started = started
        self.first = duration(first_output_timeout)
        self.idle = duration(idle_output_timeout)
        self.last_observation = None
        self.last_sequence = None
        self.last_updated = None

    def check(self, snapshot, *, now=None):
        now = time.monotonic() if now is None else now
        _stamp(self.started, now)
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("requests"), list):
            raise ValueError("Trusted liveness snapshot is unavailable")
        sequence = snapshot.get("sequence")
        updated = _stamp(snapshot.get("updated_at"), now)
        if (type(sequence) is not int or sequence < 0
                or self.last_sequence is not None and sequence < self.last_sequence
                or self.last_updated is not None and updated < self.last_updated):
            raise ValueError("Liveness telemetry moved backwards")
        self.last_sequence, self.last_updated = sequence, updated
        rows = snapshot["requests"]
        first_events, output_events, meaningful_events, active = [], [], [], []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid liveness request record")
            admitted = _stamp(row.get("admitted_monotonic"), now)
            first = row.get("first_output_monotonic")
            output = row.get("last_output_monotonic")
            meaningful = row.get("last_meaningful_monotonic")
            if first is not None:
                first = _stamp(first, now)
                if first < admitted:
                    raise ValueError("Output predates request admission")
                first_events.append(first)
            if output is not None:
                output = _stamp(output, now)
                if first is None or output < first:
                    raise ValueError("Last output predates first output")
                output_events.append(output)
            if meaningful is not None:
                meaningful = _stamp(meaningful, now)
                if first is None or meaningful < first:
                    raise ValueError("Meaningful output predates first output")
                meaningful_events.append(meaningful)
            if row.get("terminal") is not True:
                active.append((admitted, first, output))
        observation = {
            "version": 1,
            "observed_requests": len(rows),
            "active_requests": len(active),
            "elapsed_seconds": round(now - self.started, 3),
            "first_output_observed": bool(first_events),
            "meaningful_output_observed": bool(meaningful_events),
            "first_output_timeout_seconds": self.first,
            "idle_output_timeout_seconds": self.idle,
        }
        self.last_observation = observation
        if self.first is not None:
            waiting = [admitted for admitted, first, _ in active if first is None]
            if not rows:
                waiting.append(self.started)
            if waiting and now - min(waiting) >= self.first:
                raise LivenessTimeout("first_output_timeout", observation)
        if self.idle is not None:
            # An in-flight request with no output is governed by first-output,
            # not by a shorter idle deadline.
            anchors = [output if output is not None else first
                       for _, first, output in active if first is not None]
            if anchors and now - min(anchors) >= self.idle:
                raise LivenessTimeout("output_idle_timeout", observation)
        return observation
