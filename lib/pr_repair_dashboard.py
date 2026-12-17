"""Private PR-repair session retention and read-only Workbench feed.

Session transcripts are untrusted, private worker output. They are retained
with fixed byte limits and are never acceptance evidence or instructions.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from pr_repair_kubernetes import MAX_RESULT, REPOSITORY, SHA, TASK_ID, atomic_json, canonical, read_json

SESSION_RAW_BYTES = 2 * 1024 * 1024
SESSION_TRACE_SCAN = 16 * 1024 * 1024
SESSION_MAX_RUNS = 12
MAX_SESSION = 3 * 1024 * 1024
MAX_SUMMARY = 64 * 1024
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\Z")
TOKEN = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
EVENT = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
TOKEN_VALUE = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
SESSION_KEYS = {"schema_version", "private", "untrusted", "acceptance_evidence", "task_id",
                "repository", "pull_request", "base_sha", "raw_byte_limit", "scan_limit_bytes",
                "retained_bytes", "truncated", "capture", "runs", "outcome"}
CAPTURE_KEYS = {"status", "matched_receipts", "unmatched_receipts", "collection_error_type"}
RUN_KEYS = {"role", "round", "run_id", "file", "status", "original_bytes", "sha256",
            "retained_bytes", "retained_sha256", "truncated", "omitted_bytes",
            "head_base64", "head_bytes", "tail_base64", "tail_bytes", "tail_offset"}
OUTCOME_KEYS = {"status", "diagnostic", "rounds", "review_verdict", "candidate_sha256",
                "failed_check_count", "failure_diagnostic", "independently_accepted"}
FAILURE_KEYS = {"phase", "role", "round", "exception_type"}
CAPTURE_STATUS = {"not_started", "empty", "unmatched", "collected", "collection_error"}
RUN_STATUS = {"retained", "missing", "scan_limit", "unsafe", "unavailable"}
SUMMARY_KEYS = {"available", "schema_version", "private", "untrusted", "acceptance_evidence",
                "task_id", "repository", "pull_request", "base_sha", "raw_byte_limit",
                "retained_bytes", "truncated", "capture", "runs", "outcome"}
SUMMARY_RUN_KEYS = {"role", "round", "run_id", "status", "original_bytes",
                    "retained_bytes", "truncated", "omitted_bytes"}


class _Conflict(Exception):
    pass


def _int(value, low, high):
    return type(value) is int and low <= value <= high


def _base64_field(value, size):
    if not isinstance(value, str) or len(value) > MAX_SESSION:
        raise ValueError("Invalid session transcript field")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (ValueError, UnicodeError, binascii.Error):
        raise ValueError("Invalid session transcript base64") from None
    if len(raw) != size:
        raise ValueError("Session transcript size mismatch")
    return raw


def _valid_capture(capture):
    return (isinstance(capture, dict) and set(capture) == CAPTURE_KEYS
            and capture["status"] in CAPTURE_STATUS
            and _int(capture["matched_receipts"], 0, 100)
            and _int(capture["unmatched_receipts"], 0, 100)
            and (capture["collection_error_type"] is None
                 or isinstance(capture["collection_error_type"], str)
                 and TOKEN.fullmatch(capture["collection_error_type"])))


def _valid_outcome(outcome):
    if (not isinstance(outcome, dict) or set(outcome) != OUTCOME_KEYS
            or outcome["independently_accepted"] is not False):
        return False
    if (not isinstance(outcome["status"], str) or not TOKEN.fullmatch(outcome["status"])
            or not (outcome["diagnostic"] is None or isinstance(outcome["diagnostic"], str)
                    and TOKEN.fullmatch(outcome["diagnostic"]))
            or not (outcome["rounds"] is None or _int(outcome["rounds"], 1, 3))
            or outcome["review_verdict"] not in (None, "approve", "request_changes")
            or not (outcome["candidate_sha256"] is None or isinstance(outcome["candidate_sha256"], str)
                    and HEX64.fullmatch(outcome["candidate_sha256"]))
            or not _int(outcome["failed_check_count"], 0, 16)):
        return False
    primary = outcome["failure_diagnostic"]
    if primary is None:
        return True
    return (isinstance(primary, dict) and set(primary) == FAILURE_KEYS
            and isinstance(primary["phase"], str) and TOKEN.fullmatch(primary["phase"])
            and isinstance(primary["role"], str) and TOKEN.fullmatch(primary["role"])
            and (primary["round"] is None or _int(primary["round"], 1, 3))
            and isinstance(primary["exception_type"], str) and TOKEN.fullmatch(primary["exception_type"]))


def _valid_summary(value, task_id, repository, pull_request, base_sha):
    if (not isinstance(value, dict) or set(value) != SUMMARY_KEYS
            or value["available"] is not True or value["schema_version"] != 1
            or value["private"] is not True or value["untrusted"] is not True
            or value["acceptance_evidence"] is not False
            or value["task_id"] != task_id or value["repository"] != repository
            or value["pull_request"] != pull_request or value["base_sha"] != base_sha
            or not isinstance(value["base_sha"], str) or not SHA.fullmatch(value["base_sha"])
            or type(value["raw_byte_limit"]) is not int or value["raw_byte_limit"] != SESSION_RAW_BYTES
            or not _int(value["retained_bytes"], 0, SESSION_RAW_BYTES)
            or type(value["truncated"]) is not bool
            or not _valid_capture(value["capture"]) or not _valid_outcome(value["outcome"])):
        return False
    runs = value["runs"]
    if not isinstance(runs, list) or len(runs) > SESSION_MAX_RUNS:
        return False
    total, truncated, run_ids = 0, False, set()
    for run in runs:
        if not isinstance(run, dict) or set(run) != SUMMARY_RUN_KEYS:
            return False
        if (run["role"] not in ("implementation", "review") or not _int(run["round"], 1, 3)
                or not isinstance(run["run_id"], str) or not RUN_ID.fullmatch(run["run_id"])
                or run["run_id"] in run_ids or run["status"] not in RUN_STATUS):
            return False
        run_ids.add(run["run_id"])
        if (not _int(run["original_bytes"], 0, 1 << 40)
                or not _int(run["retained_bytes"], 0, SESSION_RAW_BYTES)
                or not _int(run["omitted_bytes"], 0, 1 << 40)
                or type(run["truncated"]) is not bool):
            return False
        if run["status"] == "retained":
            if (run["original_bytes"] < run["retained_bytes"]
                    or run["omitted_bytes"] != run["original_bytes"] - run["retained_bytes"]
                    or run["truncated"] != (run["omitted_bytes"] > 0)):
                return False
        else:
            if run["retained_bytes"] != 0:
                return False
            if run["status"] == "scan_limit":
                if (run["original_bytes"] <= SESSION_TRACE_SCAN or run["truncated"] is not True
                        or run["omitted_bytes"] != run["original_bytes"]):
                    return False
            elif run["original_bytes"] != 0 or run["omitted_bytes"] != 0 or run["truncated"] is not False:
                return False
        total += run["retained_bytes"]
        truncated = truncated or run["truncated"]
    return total == value["retained_bytes"] and truncated is value["truncated"]


def validate_session(value, task, task_id):
    if not isinstance(value, dict) or set(value) != SESSION_KEYS:
        raise ValueError("Invalid session schema")
    if (type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["private"] is not True or value["untrusted"] is not True
            or value["acceptance_evidence"] is not False):
        raise ValueError("Session must be marked private and untrusted")
    if value["task_id"] != task_id or not isinstance(value["task_id"], str) or not TASK_ID.fullmatch(value["task_id"]):
        raise ValueError("Session task identity mismatch")
    if value["repository"] != task.get("repository") or not isinstance(value["repository"], str) or not REPOSITORY.fullmatch(value["repository"]):
        raise ValueError("Session repository mismatch")
    if value["base_sha"] != task.get("base_sha") or not isinstance(value["base_sha"], str) or not SHA.fullmatch(value["base_sha"]):
        raise ValueError("Session base identity mismatch")
    if "pull_request" in task and value["pull_request"] != task["pull_request"]:
        raise ValueError("Session pull request mismatch")
    if not _int(value["pull_request"], 1, 2**31 - 1):
        raise ValueError("Invalid session pull request")
    if (type(value["raw_byte_limit"]) is not int or value["raw_byte_limit"] != SESSION_RAW_BYTES
            or type(value["scan_limit_bytes"]) is not int or value["scan_limit_bytes"] != SESSION_TRACE_SCAN):
        raise ValueError("Invalid session byte limit")
    capture = value["capture"]
    if not _valid_capture(capture):
        raise ValueError("Invalid session capture metadata")
    runs = value["runs"]
    if not isinstance(runs, list) or len(runs) > SESSION_MAX_RUNS:
        raise ValueError("Invalid session runs")
    total, truncated, run_ids = 0, False, set()
    for run in runs:
        if not isinstance(run, dict) or set(run) != RUN_KEYS:
            raise ValueError("Invalid session run schema")
        if run["role"] not in ("implementation", "review") or not _int(run["round"], 1, 3):
            raise ValueError("Invalid session run role")
        if not isinstance(run["run_id"], str) or not RUN_ID.fullmatch(run["run_id"]) or run["run_id"] in run_ids:
            raise ValueError("Invalid session run identity")
        run_ids.add(run["run_id"])
        if run["file"] != "stdout.jsonl" or run["status"] not in RUN_STATUS:
            raise ValueError("Invalid session run source")
        if (not _int(run["original_bytes"], 0, 1 << 40)
                or not _int(run["retained_bytes"], 0, SESSION_RAW_BYTES)
                or not _int(run["omitted_bytes"], 0, 1 << 40)
                or type(run["truncated"]) is not bool):
            raise ValueError("Invalid session run size")
        if run["status"] == "retained":
            if (not isinstance(run["sha256"], str) or not HEX64.fullmatch(run["sha256"])
                    or not isinstance(run["retained_sha256"], str) or not HEX64.fullmatch(run["retained_sha256"])
                    or run["original_bytes"] < run["retained_bytes"]
                    or run["omitted_bytes"] != run["original_bytes"] - run["retained_bytes"]
                    or run["truncated"] != (run["omitted_bytes"] > 0)):
                raise ValueError("Invalid retained session run")
            head = _base64_field(run["head_base64"], run["head_bytes"])
            tail = _base64_field(run["tail_base64"], run["tail_bytes"])
            if (not _int(run["head_bytes"], 0, SESSION_RAW_BYTES)
                    or not _int(run["tail_bytes"], 0, SESSION_RAW_BYTES)
                    or run["head_bytes"] + run["tail_bytes"] != run["retained_bytes"]
                    or not _int(run["tail_offset"], 0, 1 << 40)
                    or (run["tail_bytes"] and run["tail_offset"] != run["original_bytes"] - run["tail_bytes"])
                    or (not run["tail_bytes"] and run["tail_offset"] != 0)
                    or len(head) + len(tail) != run["retained_bytes"]):
                raise ValueError("Invalid session transcript layout")
            if hashlib.sha256(head + tail).hexdigest() != run["retained_sha256"]:
                raise ValueError("Session transcript hash mismatch")
        else:
            if (run["sha256"] is not None or run["retained_sha256"] is not None
                    or run["retained_bytes"] != 0 or run["head_base64"] != "" or run["tail_base64"] != ""
                    or run["head_bytes"] != 0 or run["tail_bytes"] != 0 or run["tail_offset"] != 0):
                raise ValueError("Invalid empty session run")
            if run["status"] == "scan_limit":
                if (run["original_bytes"] <= SESSION_TRACE_SCAN or run["truncated"] is not True
                        or run["omitted_bytes"] != run["original_bytes"]):
                    raise ValueError("Invalid scan-limited session run")
            elif run["original_bytes"] != 0 or run["omitted_bytes"] != 0 or run["truncated"] is not False:
                raise ValueError("Invalid missing session run")
        total += run["retained_bytes"]
        truncated = truncated or run["truncated"]
    if not _int(value["retained_bytes"], 0, SESSION_RAW_BYTES) or value["retained_bytes"] != total or value["truncated"] is not truncated:
        raise ValueError("Session total size mismatch")
    outcome = value["outcome"]
    if not _valid_outcome(outcome):
        raise ValueError("Invalid session outcome")
    return value


def session_summary(value):
    validate_session(value, {"repository": value["repository"], "base_sha": value["base_sha"],
                             "pull_request": value["pull_request"]}, value["task_id"])
    return {
        "available": True,
        "schema_version": 1,
        "private": True,
        "untrusted": True,
        "acceptance_evidence": False,
        "task_id": value["task_id"],
        "repository": value["repository"],
        "pull_request": value["pull_request"],
        "base_sha": value["base_sha"],
        "raw_byte_limit": value["raw_byte_limit"],
        "retained_bytes": value["retained_bytes"],
        "truncated": value["truncated"],
        "capture": dict(value["capture"]),
        "runs": [{key: run[key] for key in ("role", "round", "run_id", "status", "original_bytes",
                                             "retained_bytes", "truncated", "omitted_bytes")}
                 for run in value["runs"]],
        "outcome": dict(value["outcome"]),
    }


def ensure_dashboard_token(state_dir):
    root = Path(state_dir)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Unsafe controller state directory")
    path = root / "dashboard-token"
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unsafe dashboard token file")
        info = path.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > 512:
            raise ValueError("Dashboard token file must be private")
        token = path.read_text().strip()
        if not TOKEN_VALUE.fullmatch(token):
            raise ValueError("Invalid dashboard token")
        return token
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(token + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return token


def _attempt_entry(dispatch, store, task_id, record=None):
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError("Invalid task identity")
    if record is None and store is not None:
        record = store.attempt(task_id)
    if not isinstance(record, dict) or record.get("task_id") != task_id:
        return None
    path = dispatch.directory(task_id)
    try:
        task = read_json(path / "task.json", 1024 * 1024)
    except (OSError, ValueError):
        return None
    if (not isinstance(task, dict) or task.get("task_id") != task_id
            or not isinstance(task.get("repository"), str) or not REPOSITORY.fullmatch(task["repository"])
            or not isinstance(task.get("base_sha"), str) or not SHA.fullmatch(task["base_sha"])
            or not _int(task.get("pull_request"), 1, 2**31 - 1)):
        return None
    repository = task["repository"]
    number = task["pull_request"]
    attempt_round = record.get("round")
    if not _int(attempt_round, 1, 3):
        return None
    head = record.get("head_sha")
    if not isinstance(head, str) or not SHA.fullmatch(head):
        head = None
    event = record.get("event")
    status = record.get("status")
    reason = record.get("reason")
    at = record.get("updated_at")
    if (type(at) is not int and type(at) is not float) or not math.isfinite(at):
        at = None
    summary_path = path / "session-summary.json"
    summary = None
    try:
        candidate = read_json(summary_path, MAX_SUMMARY)
        if _valid_summary(candidate, task_id, repository, number, task["base_sha"]):
            summary = candidate
    except (OSError, ValueError, KeyError):
        summary = None
    if summary is None:
        try:
            session = read_json(path / "session.json", MAX_SESSION)
            validate_session(session, task, task_id)
            summary = session_summary(session)
        except (OSError, ValueError, KeyError):
            summary = {"available": False}
    return {
        "schema_version": 1,
        "untrusted": True,
        "private": True,
        "acceptance_evidence": False,
        "task_id": task_id,
        "repository": repository,
        "pull_request": number,
        "pr_url": f"https://github.com/{repository}/pull/{number}",
        "attempt": attempt_round,
        "status": status if isinstance(status, str) and EVENT.fullmatch(status) else None,
        "event": event if isinstance(event, str) and EVENT.fullmatch(event) else None,
        "reason": reason if isinstance(reason, str) and EVENT.fullmatch(reason) else None,
        "head_sha": head,
        "base_sha": task["base_sha"],
        "target_sha": task.get("target_sha") if isinstance(task.get("target_sha"), str) and SHA.fullmatch(task["target_sha"]) else None,
        "updated_at": at,
        "session": summary,
    }


def _attempts_payload(dispatch, store):
    records = store.attempts(limit=100) if store is not None else []
    attempts = []
    for record in records:
        try:
            entry = _attempt_entry(dispatch, store, record.get("task_id"), record)
        except (OSError, ValueError, KeyError):
            entry = None
        if entry is not None:
            attempts.append(entry)
    return {"schema_version": 1, "private": True, "untrusted": True,
            "acceptance_evidence": False, "attempts": attempts}


def dashboard_handler(dispatch, store, dashboard_token):
    """Extend the task broker with scoped session uploads and a dashboard feed."""
    base = dispatch.handler()
    if not isinstance(dashboard_token, str) or not TOKEN_VALUE.fullmatch(dashboard_token):
        raise ValueError("Invalid dashboard token")

    class Handler(base):
        def authorize_task(self, task_id):
            path = dispatch.directory(task_id)
            authorization = read_json(path / "authorization.json")
            if authorization.get("retired") or time.time() >= authorization.get("expires_at", 0):
                raise ValueError("Expired task authorization")
            expected = "Bearer " + authorization["token"]
            if not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
                raise ValueError("Invalid broker authorization")
            return path

        def authorize_dashboard(self):
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + dashboard_token):
                raise ValueError("Invalid dashboard authorization")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/dashboard/v1/attempts",) or path.startswith("/dashboard/v1/attempts/"):
                self.connection.settimeout(30)
                try:
                    self.authorize_dashboard()
                    if path == "/dashboard/v1/attempts":
                        payload = canonical(_attempts_payload(dispatch, store))
                    else:
                        match = re.fullmatch(r"/dashboard/v1/attempts/([0-9a-f]{32})/session", path)
                        if not match:
                            return self.respond(404)
                        task_id = match.group(1)
                        entry = _attempt_entry(dispatch, store, task_id)
                        if entry is None:
                            return self.respond(404)
                        task_path = dispatch.directory(task_id)
                        try:
                            session = read_json(task_path / "session.json", MAX_SESSION)
                        except (OSError, ValueError, KeyError):
                            return self.respond(404)
                        task = read_json(task_path / "task.json", 1024 * 1024)
                        validate_session(session, task, task_id)
                        payload = canonical({"schema_version": 1, "private": True, "untrusted": True,
                                             "acceptance_evidence": False, "attempt": entry, "session": session})
                        if len(payload) > MAX_RESULT:
                            return self.respond(500)
                    if len(payload) > MAX_RESULT:
                        return self.respond(500)
                    return self.respond(200, payload)
                except sqlite3.Error:
                    return self.respond(500)
                except (OSError, ValueError, KeyError, TypeError, RecursionError):
                    return self.respond(403)
            return super().do_GET()

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            match = re.fullmatch(r"/tasks/([0-9a-f]{32})/session", path)
            if not match:
                return super().do_POST()
            self.connection.settimeout(30)
            task_id = match.group(1)
            try:
                task_path = self.authorize_task(task_id)
                length = int(self.headers.get("Content-Length", "-1"))
                if (not 0 < length <= MAX_SESSION or self.headers.get("Transfer-Encoding")):
                    raise ValueError("Invalid session framing")
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("Incomplete session")
                value = json.loads(raw)
                task = read_json(task_path / "task.json", 1024 * 1024)
                validate_session(value, task, task_id)
                summary = session_summary(value)
                with dispatch.lock:
                    session_path = task_path / "session.json"
                    if session_path.exists() or session_path.is_symlink():
                        if session_path.is_symlink() or read_json(session_path, MAX_SESSION) != value:
                            raise _Conflict()
                    else:
                        atomic_json(session_path, value)
                    summary_path = task_path / "session-summary.json"
                    try:
                        existing = read_json(summary_path, MAX_SUMMARY) if summary_path.exists() else None
                    except (OSError, ValueError, KeyError):
                        existing = None
                    if existing != summary:
                        atomic_json(summary_path, summary)
                return self.respond(200, b'{"stored":true}')
            except _Conflict:
                return self.respond(409)
            except (OSError, ValueError, KeyError, TypeError, binascii.Error, RecursionError):
                return self.respond(403)

    return Handler
