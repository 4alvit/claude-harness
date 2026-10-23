"""A content-free terminal view of bounded, read-only harness work.

The console observes retained receipts. It never reads task text, transcripts,
tool arguments, model reasoning, or report bodies into its display.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
import uuid

from nofollow import open_directory_component
from run_liveness import duration

ROOT = Path(__file__).resolve().parents[1]
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
TERMINAL = {"completed", "stopped", "deadline", "uncertain", "cancelled", "failed", "timeout", "dry_run",
            "blocked", "invalid_output", "interrupted", "interactive_closed", "reported"}
STATES = TERMINAL | {"prepared", "starting", "running", "backoff", "cancelling", "closing", "reserved", "finished", "reporting"}
OUTCOMES = {"succeeded", "partial", "blocked", "needs_input", "unverified"}
TOOLS = ",".join("mcp__evidence__" + name for name in ("evidence_index", "evidence_read", "evidence_search"))
COMPLETION_REASONS = {
    "report_already_present": "a report already exists and cannot be replaced",
    "source_run_ineligible": "the original run does not satisfy the closed read-only contract",
    "local_stream_closure_unverified": "local stream closure remains unverified",
    "source_not_read": "no usable source reads, or an indexed source was never read",
    "context_budget_exceeded": "the complete retained evidence exceeds the report context budget",
    "frozen_inputs_changed": "the frozen task, source or runtime changed",
    "unexpected_tool": "an unexpected task tool was observed",
    "evidence_unavailable_or_invalid": "retained evidence is unavailable or failed verification",
}


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Expected a run or retry ID, not a path")
    return value


def terminal_text(value, limit=220):
    """Escape all terminal control and bidirectional characters, then bound it."""
    text = str(value)
    return "".join(c if 32 <= ord(c) < 127 else "?" for c in text)[:limit]


def model_label(value):
    # No arbitrary metadata prose, endpoint URLs, bearer tokens or credentials.
    if (not isinstance(value, str) or len(value) > 180
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]*", value)
            or re.search(r"(?i)(https?:|bearer|api[_-]?key|token|secret|^sk-)", value)):
        return "unavailable"
    return value


@contextmanager
def directory(root, parts, *, create=False):
    """Walk every path component without following links, including the root."""
    root = Path(root)
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("Console root must be an absolute canonical directory")
    fd = open_directory_component("/")
    try:
        for index, part in enumerate((*root.parts[1:], *parts)):
            if part in {"", ".", ".."} or "/" in part:
                raise ValueError("Invalid retained record path")
            if create and index >= len(root.parts) - 1:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = open_directory_component(part, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_record(root, parts, *, limit=4 * 1024 * 1024):
    """Missing is distinct from unsafe, corrupt or oversized evidence."""
    try:
        with directory(root, parts[:-1]) as folder:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                    raise ValueError("Retained console record is not a bounded regular file")
                raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Retained console record exceeds its limit")
        value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite record")))
        if not isinstance(value, dict):
            raise ValueError("Retained console record must be an object")
        return value
    except FileNotFoundError:
        return None


def number(value, default=None):
    return value if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1_000_000_000_000 else default


def stamp(value):
    if number(value) is not None:
        return value
    if isinstance(value, str) and len(value) <= 40:
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp() if parsed.tzinfo is not None else None
        except ValueError:
            pass
    return None


def choice(value, choices, default="unavailable"):
    return value if isinstance(value, str) and value in choices else default


def report_presence(root, run_id):
    """A present self-report is visible before the runner validates it at exit."""
    if run_id is None:
        return "not received", "unverified"
    try:
        record = read_record(root, (".runs", run_id, "worker-report.json"), limit=100 * 1024)
    except (OSError, ValueError, RecursionError):
        return "invalid or incomplete receipt", "unverified"
    if record is None:
        return "not received", "unverified"
    report = record.get("report")
    if (record.get("run_id") != run_id or record.get("schema_version") != 1
            or not isinstance(report, dict) or choice(report.get("outcome"), OUTCOMES - {"unverified"}) == "unavailable"):
        return "invalid or incomplete receipt", "unverified"
    return "present; validation pending", report["outcome"]


def result_presence(root, run_id, status):
    """Advertise only a readable result belonging to this terminal run."""
    if run_id is None:
        return "missing", None
    parts = (".runs", run_id, "result.json")
    try:
        record = read_record(root, parts)
    except (OSError, ValueError, RecursionError):
        return "invalid or unavailable", None
    if record is None:
        return "missing", None
    finished = {"completed", "failed", "blocked", "invalid_output", "timeout", "interrupted",
                "cancelled", "interactive_closed", "dry_run"}
    # Ordinary/native runner results predate the optional liveness identity.
    # Their same-directory terminal status must supply the missing identity.
    identity_matches = (record["run_id"] == run_id if "run_id" in record else
                        status.get("run_id") == run_id and choice(status.get("status"), finished) != "unavailable")
    if (not identity_matches or choice(record.get("status"), finished) == "unavailable"
            or status.get("status") is not None and record["status"] != status["status"]
            or record.get("model") is not None and status.get("model") is not None
            and record["model"] != status["model"]):
        return "invalid or unavailable", None
    return "present", str(Path(root).joinpath(*parts))


def existing_regular_path(root, parts):
    """Locate a private diagnostic without reading its possibly sensitive text."""
    try:
        with directory(root, parts[:-1]) as folder:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return None
            finally:
                os.close(fd)
    except (OSError, ValueError):
        return None
    return str(Path(root).joinpath(*parts))


def snapshot(root, kind, identity, *, now=None, previous=None):
    """Project only typed, content-free fields from fixed local record paths."""
    identifier(identity)
    now = time.time() if now is None else now
    if kind not in {"retry", "run"}:
        raise ValueError("Unknown console target")
    controller = read_record(root, (".state", "retries", identity, "controller.json")) if kind == "retry" else None
    if controller is not None and controller.get("retry_id") != identity:
        raise ValueError("Retry receipt identity does not match")
    attempts = controller.get("attempts", []) if controller else []
    if not isinstance(attempts, list) or len(attempts) > 4 or any(not isinstance(x, dict) for x in attempts):
        raise ValueError("Invalid bounded attempt list")
    attempt = attempts[-1] if attempts else {}
    run_id = identifier(attempt["run_id"]) if attempt else identity if kind == "run" else None
    status = read_record(root, (".runs", run_id, "status.json")) if run_id else None
    live = read_record(root, (".runs", run_id, "liveness.json"), limit=256 * 1024) if run_id else None
    for record in (status, live):
        if record is not None and record.get("run_id") != run_id:
            raise ValueError("Run receipt identity does not match")
    status = status or {}
    controller = controller or {}
    state = choice(controller.get("state") if kind == "retry" else status.get("status"), STATES, "preparing")
    start = stamp(controller.get("started_at") if kind == "retry" else status.get("started_at"))
    deadline = stamp(controller.get("deadline") if kind == "retry" else status.get("dispatch_deadline"))
    if deadline is None and start is not None and number(status.get("timeout_seconds")) is not None:
        deadline = start + status["timeout_seconds"]
    end = stamp(controller.get("finished_at") if kind == "retry" else status.get("finished_at"))
    rows = live.get("requests", []) if live else []
    if not isinstance(rows, list) or len(rows) > 128 or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Invalid bounded activity list")
    counts = {name: sum(number(row.get(name), 0) for row in rows)
              for name in ("thinking_events", "text_events", "tool_events")}
    active = [row for row in rows if row.get("terminal") is not True]
    latest = rows[-1] if rows else {}
    telemetry_available = live is not None
    phase = ("waiting for provider" if active else "waiting for request" if telemetry_available
             else "running; activity telemetry unavailable" if state == "running"
             else "activity telemetry unavailable")
    prior = previous if previous and previous.get("run_id") == run_id else {}
    prior_counts = prior.get("counts") or {}
    changed = [name for name in counts if counts[name] > prior_counts.get(name, 0)]
    if active or rows:
        if "tool_events" in changed:
            phase = "tool activity"
        elif "text_events" in changed:
            phase = "text activity (not task completion)"
        elif "thinking_events" in changed:
            phase = "thinking (not task completion)"
        elif prior.get("activity_phase") and number(latest.get("first_output_monotonic")) is not None:
            phase = prior["activity_phase"]
        elif latest.get("thinking_events", 0):
            phase = "thinking (not task completion)"
        if rows and not active:
            locally_closed = all(row.get("local_stream_closed") is True and row.get("close_error") is not True
                                 for row in rows)
            phase = ("local streams closed; waiting for runner" if locally_closed
                     else "local stream closure unverified; waiting for runner")
    activity_phase = phase
    if state == "reporting":
        phase = "report-only synthesis from retained evidence; no task actions"
    elif state == "closing":
        phase = "local stream closure pending; waiting for retained receipts"
    elif state == "cancelling":
        phase = "cleanup pending; waiting for owned processes and local streams to close"
    elif state == "backoff":
        phase = "backoff; next read-only attempt pending"
    elif state == "uncertain":
        phase = "finalization or closure unverified; inspect retained evidence"
    elif state in TERMINAL:
        phase = "finished" if state == "completed" else "synthesis ready; original task failure retained" if state == "reported" else "stopped; inspect retained evidence"
    report, reported_outcome = report_presence(root, run_id)
    outcome = choice(status.get("task_outcome"), OUTCOMES, reported_outcome)
    if status.get("report_error") is not None:
        report = "invalid"
    elif status.get("report_source"):
        report = "received"
    final_result, result_path = result_presence(root, run_id, status)
    launcher_log = None
    if kind == "retry" and attempt:
        log_parts = (("completion", "launcher.log") if attempt.get("kind") == "report_completion"
                     else (f"attempt-{len(attempts)}.log",))
        launcher_log = existing_regular_path(root, (".state", "retries", identity, *log_parts))
    result = {"kind": kind, "id": identity, "run_id": run_id,
              "state": state, "phase": phase, "activity_phase": activity_phase,
              "model": model_label(controller.get("model", status.get("model"))),
              "attempt": len(attempts) if kind == "retry" else 1,
              "max_attempts": min(4, int(number(controller.get("max_retries"), 0)) + 1 + int(bool(controller.get("report_reserve_seconds")))) if kind == "retry" else 1,
              "report_reserve": number(controller.get("report_reserve_seconds")),
              "elapsed": max(0, (end or now) - start) if start is not None else None,
              "remaining": max(0, deadline - now) if deadline is not None else None,
              "attempt_remaining": max(0, stamp(attempt.get("deadline")) - now) if stamp(attempt.get("deadline")) else None,
              "backoff_remaining": max(0, stamp(controller.get("next_retry_at")) - now) if stamp(controller.get("next_retry_at")) else None,
              "telemetry_available": telemetry_available,
              "counts": counts if telemetry_available else None,
              "requests": len(rows) if telemetry_available else None,
              "active_requests": len(active) if telemetry_available else None,
              "report": report, "outcome": outcome, "terminal": state in TERMINAL,
              "independently_accepted": False,
              "final_result": final_result, "result_path": result_path,
              "status_path": str(Path(root) / ".runs" / run_id / "status.json") if status else None,
              "launcher_log_path": launcher_log,
              "stderr_path": existing_regular_path(root, (".runs", run_id, "stderr.log")) if run_id else None,
              "controller_log_path": existing_regular_path(root, (".state", "console", identity, "controller.log")) if kind == "retry" else None,
              "report_path": str(Path(root) / ".runs" / run_id / "worker-report.json") if run_id and report in {"received", "present; validation pending"} else None,
              "controller_path": str(Path(root) / ".state/retries" / identity / "controller.json") if controller else None}
    # No arbitrary stop-reason prose can cross into the terminal.
    reasons = {"retry_limit", "total_deadline", "backoff_exceeds_total_deadline", "first_output_timeout",
               "output_idle_timeout", "wall_clock", "cancelled", "KeyboardInterrupt", "ValueError", "TimeoutExpired",
               "not_a_liveness_timeout", "worker_group_closure_unverified", "local_stream_closure_unverified",
               "report_already_present", "invalid_report_or_evidence", "unexpected_tool",
               "prior_attempt_changed_during_backoff", "attempt_receipts_changed", "runner_completed_not_independent_acceptance",
               "frozen_inputs_changed", "runner_closure_deadline", "attempt_timeout_unverified",
               "cancellation_requested", "shared_budget_exhausted:dispatches",
               "shared_budget_exhausted:tool_calls", "shared_budget_exhausted:tool_output_bytes",
               "report_synthesis_completed_original_failed", "completion_failed", "completion_deadline", "completion_citations_invalid",
               "completion_runner_closure_deadline", "completion_finalization_unverified"}
    liveness = status.get("liveness") if isinstance(status.get("liveness"), dict) else {}
    reason = controller.get("stop_reason") or attempt.get("retry_reason") or liveness.get("timeout_reason") or status.get("reason")
    result["reason"] = choice(reason, reasons, "see retained receipt" if reason else "none")
    # A completion run has its own live status. Explain the transition using
    # its exact parent attempt, not a possibly stale controller-wide timeout.
    parent = {}
    if state == "reporting" and attempt.get("parent_run_id"):
        parent = next((item for item in attempts if item.get("run_id") == attempt["parent_run_id"]), {})
    origin_reason = parent.get("timeout_reason") or parent.get("retry_reason")
    result["report_origin_reason"] = choice(origin_reason, reasons, "see retained receipt")
    completion = controller.get("completion")
    result["completion_unavailable"] = (COMPLETION_REASONS.get(completion.get("reason"), "see retained receipt")
        if isinstance(completion, dict) and completion.get("state") == "unavailable" else None)
    return result


def seconds(value):
    if value is None:
        return "unknown"
    value = min(999999, int(value))
    return f"{value // 60}m {value % 60:02d}s"


def inspect_evidence_usage(root, run_id, stream):
    """Explicitly replay retained evidence once; print counters, never content."""
    import evidence_receipts

    identifier(run_id)
    status = read_record(root, (".runs", run_id, "status.json"))
    if status is None or status.get("run_id") != run_id:
        raise ValueError("Evidence inspection requires this run's retained status")
    inspection = evidence_receipts.inspect_evidence(Path(root) / ".runs" / run_id / "artifacts")
    state = choice(inspection.get("status"), {"verified", "unavailable", "invalid"})
    lines = [f"Evidence for run {run_id}", f"Evidence receipts: {state}"]
    usage = inspection.get("usage")
    if state != "verified" or not isinstance(usage, dict):
        lines.append("No verified evidence usage available. Inspect retained records without replaying task actions.")
        stream.write("\n".join(lines) + "\n")
        return 2
    repetition = usage["repetition"]
    lines += [f"Admitted responses: {usage['admitted_responses']} | canonical payload: {usage['canonical_payload_utf8_bytes']} bytes",
              f"Unique returned source bytes: {usage['unique_returned_source_bytes']} | evidence sessions: {usage['session_count']}",
              f"Repeated identical responses: {repetition['repeated_response_count']} | longest consecutive admitted run: {repetition['longest_identical_run']}"]
    if repetition["advisory"] == "inspect_repeated_evidence":
        lines.append("Inspect earlier evidence before repeating the same request; consider a focused follow-up if needed.")
    lines += ["Counts cover admitted evidence responses only; failed attempts and other tools are excluded.",
              "Repetition does not prove stalled work. Tokens, delivery and independent acceptance are not established."]
    stream.write("\n".join(terminal_text(line, 500) for line in lines) + "\n")
    return 0


def render(value):
    activity = (f"Activity: {value['requests']} requests ({value['active_requests']} active); "
                f"thinking {value['counts']['thinking_events']}, text {value['counts']['text_events']}, tools {value['counts']['tool_events']} events"
                if value.get("telemetry_available") else "Activity: unavailable; no liveness telemetry receipt")
    lines = [f"Harness {value['kind']} {value['id']}",
             f"Model: {value['model']} | attempt {value['attempt']}/{value['max_attempts']}",
             f"Stage: {value['state']} | {value['phase']}",
             f"Elapsed: {seconds(value['elapsed'])} | remaining: {seconds(value['remaining'])} | attempt remaining: {seconds(value['attempt_remaining'])}",
             activity,
             f"Report: {value['report']} | worker outcome: {value['outcome']} | independent acceptance: not established"]
    if not value["terminal"] and value["report"] == "not received" and number(value["elapsed"], 0) >= 30:
        lines.append("Model active or waiting; no final report yet. Activity is not verified progress.")
    if value["backoff_remaining"] is not None:
        lines.append(f"Next attempt in: {seconds(value['backoff_remaining'])}")
    if value["state"] == "backoff":
        lines.append(f"Retry reason: {value['reason']}")
    elif value["state"] == "reporting":
        lines.append(f"Original attempt reason: {value.get('report_origin_reason', 'see retained receipt')}")
    if value.get("report_reserve") is not None:
        lines.append(f"Report-only reserve: {seconds(value['report_reserve'])}; one completion stage, two provider requests maximum")
    if value.get("completion_unavailable"):
        lines.append(f"Report-only completion unavailable: {value['completion_unavailable']}")
    if value["terminal"]:
        lines.append(f"Stop reason: {value['reason']}")
        if value["reason"] == "TimeoutExpired":
            lines.append("A controller subprocess exceeded its deadline; inspect retained logs.")
        elif value["reason"] == "completion_runner_closure_deadline":
            lines.append("The report-only runner did not finish within its reserved shutdown time.")
        elif value["reason"] == "completion_finalization_unverified":
            lines.append("The report-only runner exited, but its final receipts could not be verified.")
        if value["result_path"]:
            lines.append(f"Result: {value['result_path']}")
        else:
            lines.append(f"Final result is {value.get('final_result', 'missing')}; runner finalization is unverified. Preserve this run before any new attempt.")
            for key, label in (("status_path", "Retained status"), ("launcher_log_path", "Private launcher log"),
                               ("stderr_path", "Private runner log"), ("controller_log_path", "Private controller log")):
                if value.get(key):
                    lines.append(f"{label}: {value[key]}")
        if value["report_path"]:
            lines.append(f"Worker report: {value['report_path']}")
    if value["controller_path"]:
        lines.append(f"Controller: {value['controller_path']}")
    return "\n".join(terminal_text(line, 500) for line in lines)


class Display:
    def __init__(self, stream, *, tty=None):
        self.stream = stream
        self.tty = stream.isatty() if tty is None else tty
        self.last_key = None
        self.last_printed = -math.inf
        self.drawn = False

    def show(self, value, *, force=False, now=None):
        now = time.monotonic() if now is None else now
        key = (value["run_id"], value["state"], value["phase"], value["report"], value["outcome"], value["reason"])
        if not force and not self.tty and key == self.last_key and now - self.last_printed < 10:
            return
        if self.tty:
            # Use a complete alternate screen, avoiding line-wrap cursor errors.
            if not self.drawn:
                self.stream.write("\x1b[?1049h")
            self.stream.write("\x1b[H\x1b[2J")
        self.stream.write(render(value) + "\n")
        self.stream.flush()
        self.last_key, self.last_printed, self.drawn = key, now, True

    def close(self):
        if self.tty and self.drawn:
            self.stream.write("\x1b[?1049l")
            self.stream.flush()
            self.drawn = False


def bounded_int(value):
    parsed = int(value)
    if not 1 <= parsed <= 1_000_000:
        raise argparse.ArgumentTypeError("Expected a positive bounded integer")
    return parsed


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Run a frozen read-only task with finite, closure-checked retries")
    run.add_argument("--workdir", type=Path, required=True, help="Prepared source snapshot, not an active checkout")
    run.add_argument("--task-file", type=Path, required=True)
    run.add_argument("--model", required=True, help="Explicit active temporary:ID route; never switches provider")
    run.add_argument("--proxy-port", type=int, default=18082)
    run.add_argument("--timeout", type=duration, default=1200, help="Total seconds including retries (default:1200)")
    run.add_argument("--attempt-timeout", type=duration, default=300)
    run.add_argument("--first-output-timeout", type=duration, default=90)
    run.add_argument("--idle-output-timeout", type=duration, default=120)
    run.add_argument("--max-retries", type=int, choices=range(4), default=2)
    run.add_argument("--max-turns", type=bounded_int, help="Total turns shared by attempts (default:24; report-only:3 per attempt)")
    run.add_argument("--max-dispatches", type=bounded_int, default=24)
    run.add_argument("--max-tool-calls", type=bounded_int, default=24)
    run.add_argument("--max-tool-output-bytes", type=bounded_int, default=65536)
    run.add_argument("--backoff", type=duration, default=2)
    run.add_argument("--report-only", action="store_true", help="No task tools; synthetic/report qualification only")
    run.add_argument("--report-reserve-timeout", type=duration, help="Reserved completion seconds; default:min(90,total/3) when total>=90")
    run.add_argument("--report-context-bytes", type=bounded_int, default=65536)
    run.add_argument("--no-report-completion", action="store_true", help="Disable the separate retained-evidence completion stage")
    watch = commands.add_parser("watch", help="Observe an existing run; Ctrl-C stops watching without cancelling it")
    target = watch.add_mutually_exclusive_group(required=True)
    target.add_argument("--retry", type=identifier)
    target.add_argument("--run", type=identifier)
    watch.add_argument("--once", action="store_true", help="Show one snapshot and exit")
    evidence = commands.add_parser("evidence", help="Recompute retained evidence usage and identical-response diagnostics once")
    evidence.add_argument("--run", type=identifier, required=True)
    return result


def retry_command(args, root, identity):
    if not re.fullmatch(r"temporary:[A-Za-z0-9_-]{1,80}", args.model):
        raise ValueError("Console runs require an explicit temporary:ID route")
    if args.max_turns is None:
        args.max_turns = 3 * (args.max_retries + 1) if args.report_only else 24
    if args.max_turns < args.max_retries + 1 or args.report_only and args.max_turns // (args.max_retries + 1) > 3:
        raise ValueError("Each attempt needs turns; report-only allows at most three per attempt")
    command = [sys.executable, str(Path(root) / "bin/harness-retry"), "--retry-id", identity,
               "--workdir", str(args.workdir.expanduser().resolve(strict=True)),
               "--task-file", str(args.task_file.expanduser().resolve(strict=True)), "--model", args.model]
    for name in ("proxy_port", "timeout", "attempt_timeout", "first_output_timeout", "idle_output_timeout",
                 "max_retries", "max_turns", "max_dispatches", "max_tool_calls", "max_tool_output_bytes", "backoff"):
        command += ["--" + name.replace("_", "-"), str(getattr(args, name))]
    command += ["--profile", "workspace", "--report-only"] if args.report_only else ["--profile", "evidence", "--only-tools", TOOLS]
    reserve = args.report_reserve_timeout
    if reserve is None and not args.no_report_completion and not args.report_only and args.timeout >= 90:
        reserve = min(90, args.timeout / 3)
    if reserve is not None:
        if args.no_report_completion or args.report_only or args.max_retries > 2:
            raise ValueError("Report completion requires evidence mode, at most two retries and no disable flag")
        if args.max_turns < args.max_retries + 1 + 3:
            raise ValueError("Completion reserves three turns in addition to at least one per task attempt")
        command += ["--report-reserve-timeout", str(reserve), "--report-context-bytes", str(args.report_context_bytes)]
    return command


def drain_controller(process, root, identity, stream):
    """Bound cooperative cleanup; uncertainty never authorizes a forced kill."""
    if process.poll() is not None:
        return True
    stream.write("Cancellation requested; waiting for the owned controller to close its worker.\n")
    stream.flush()
    try:
        process.terminate()
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pass
    if process.poll() is None:
        # This command authenticates its own retained run/control identity. The
        # console never signals a PID read from a file or kills a process tree.
        try:
            current = snapshot(root, "retry", identity)
            if current["run_id"]:
                subprocess.run([sys.executable, str(Path(root) / "bin/harness"), "stop",
                                current["run_id"], "--wait", "10"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=12, check=False)
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    closed = process.poll() is not None
    if not closed:
        stream.write("Cleanup uncertain: the retained controller may still be active until its deadline.\n"
                     "No forced kill or retry was attempted. Inspect with: bin/harness-console watch --retry "
                     + identifier(identity) + "\n")
        stream.flush()
    return closed


def run_console(args, root, stream):
    identity = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
    command = retry_command(args, root, identity)
    interrupted = False
    drain_attempted = False
    closed = True
    process = None
    value = None
    display = Display(stream)
    previous_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    def interrupt(*_):
        nonlocal interrupted
        interrupted = True

    for sig in previous_handlers:
        signal.signal(sig, interrupt)
    try:
        with directory(root, (".state", "console", identity), create=True) as folder:
            fd = os.open("controller.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            with os.fdopen(fd, "wb") as output:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output,
                                           stderr=subprocess.STDOUT, start_new_session=True)
        while True:
            if interrupted:
                drain_attempted = True
                closed = drain_controller(process, root, identity, stream)
            value = snapshot(root, "retry", identity, previous=value)
            if interrupted and process.poll() is None:
                value.update(state="uncertain", phase="cleanup uncertain; retained controller may still be active", terminal=True)
            elif process.poll() is not None and not value["terminal"]:
                value.update(state="uncertain", phase="controller exited without a terminal receipt; inspect private log",
                             reason="controller_exit_without_receipt", terminal=True)
            display.show(value)
            if interrupted or process.poll() is not None:
                break
            time.sleep(1)
    finally:
        # Display/receipt errors also request bounded cleanup, never a replay.
        if process is not None and not drain_attempted and process.poll() is None:
            closed = drain_controller(process, root, identity, stream)
        try:
            display.close()
        finally:
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)
    if value is not None and display.tty:
        stream.write(render(value) + "\n")
    stream.write("Private controller log: " + terminal_text(Path(root) / ".state/console" / identity / "controller.log", 500) + "\n")
    if not closed:
        return 2
    if interrupted:
        return 130
    return 0 if process.returncode == 0 and value and value["state"] == "completed" else 2


def main(argv=None, *, root=ROOT, stream=None):
    args = parser().parse_args(argv)
    stream = sys.stdout if stream is None else stream
    root = Path(root).resolve(strict=True)
    if args.command == "run":
        return run_console(args, root, stream)
    if args.command == "evidence":
        return inspect_evidence_usage(root, args.run, stream)
    kind, identity = ("retry", args.retry) if args.retry else ("run", args.run)
    display = Display(stream)
    value = None
    try:
        while True:
            value = snapshot(root, kind, identity, previous=value)
            if value["state"] == "preparing":
                raise ValueError("No retained record exists for that ID")
            display.show(value)
            if args.once or value["terminal"]:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        return 130
    finally:
        display.close()
    if display.tty and value is not None:
        stream.write(render(value) + "\n")
    return 0
