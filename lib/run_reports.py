"""Bounded, single-assignment worker self-reports tied to one local run.

This detects accidental corruption, stale runs and unsupported replay. It is not
an authentication boundary against the current OS user or independent evidence
that the worker's statements are true.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat

TOOL_NAME = "mcp__reporting__report_result"
CONTEXT_FILE = "report-context.json"
REPORT_FILE = "worker-report.json"
RUN_ID_PATTERN = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}"
MAX_REPORT_BYTES = 96 * 1024
MAX_RECORD_BYTES = MAX_REPORT_BYTES + 4096
OUTCOMES = ("succeeded", "partial", "blocked", "needs_input")
REPORT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["outcome", "summary", "evidence", "changes", "blockers"],
    "properties": {
        "outcome": {"type": "string", "enum": list(OUTCOMES)},
        "summary": {"type": "string", "minLength": 1, "maxLength": 4000},
        **{name: {"type": "array", "maxItems": 64, "description": description,
                  "items": {"type": "string", "minLength": 1, "maxLength": 2048}}
           for name, description in (
               ("evidence", "Required list. Use [] when none; succeeded requires observed evidence."),
               ("changes", "Required list. Use [] when no changes were made."),
               ("blockers", "Required list. Use [] when no blockers remain."))},
        "next_action": {"type": "string", "minLength": 1, "maxLength": 2000,
                        "description": "Optional concrete follow-up. Omit this field when none; do not use null or an empty string."},
    },
}


class ReportError(ValueError):
    """Invalid reporting request or integrity failure, without raw input data."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def result_diagnostic(status: str, event: dict | None, report: dict | None,
                      report_error: str | None = None) -> dict | None:
    """Classify known terminal evidence without forwarding arbitrary error text.

    This is recovery guidance, not model-quality scoring or independent
    acceptance. Unknown provider errors remain unknown; never infer a safe replay.
    """
    event = event if isinstance(event, dict) else {}
    text = event.get("result")
    if (status == "failed" and event.get("is_error") is True
            and event.get("api_error_status") == 400 and isinstance(text, str)
            and text.startswith("API Error: 400 Complete request exceeds the harness context budget;")):
        return {"code": "context_budget_exceeded", "source": "claude_terminal_event",
                "retryable_unchanged": False,
                "next_action": "Inspect prior actions; split the task into bounded file ranges and start a new job with a new idempotency key. This is harness admission, not proof of provider context exhaustion."}
    if status == "failed" and event.get("subtype") == "error_max_turns":
        return {"code": "max_turns_exceeded", "source": "claude_terminal_event",
                "retryable_unchanged": False,
                "next_action": "Inspect prior actions and partial evidence; narrow the remaining task before starting another job."}
    if status == "invalid_output" and report_error:
        return {"code": "invalid_worker_report", "source": "runner_report_validation",
                "retryable_unchanged": False,
                "next_action": "Inspect retained evidence. Do not repeat task actions merely to repair the report."}
    if status == "completed" and report is None:
        return {"code": "missing_worker_report", "source": "runner_report_validation",
                "retryable_unchanged": False,
                "next_action": "Process completed without a valid structured report; task remains unverified. Inspect the transcript and verify claims before acceptance."}
    return None


def server_config(root: Path) -> dict:
    """Return the reviewed local MCP server entry (server name: reporting)."""
    return {"command": str(Path(root).resolve() / "reporting" / "reporting-mcp"), "args": []}


def _encoded(value: object) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError) as error:
        raise ReportError("INVALID_REPORT", "Report must contain valid UTF-8 JSON values.") from error


def validate_report(value: object) -> dict:
    """Validate both structured MCP reports and parsed legacy final JSON."""
    required = {"outcome", "summary", "evidence", "changes", "blockers"}
    if not isinstance(value, dict):
        raise ReportError("INVALID_REPORT", "Report fields must match the published schema exactly.")
    missing = required - set(value)
    if missing:
        raise ReportError("INVALID_REPORT", "Report is missing required fields: " + ", ".join(sorted(missing))
                          + ". Include every required field; use [] for empty lists.")
    if set(value) - (required | {"next_action"}):
        raise ReportError("INVALID_REPORT", "Report fields must match the published schema exactly.")
    if not isinstance(value["outcome"], str) or value["outcome"] not in OUTCOMES:
        raise ReportError("INVALID_REPORT", "Report outcome is unsupported.")
    def valid_text(text, limit):
        return isinstance(text, str) and bool(text.strip()) and len(text) <= limit and "\x00" not in text
    if not isinstance(value["summary"], str):
        raise ReportError("INVALID_REPORT", "Report summary must be a string. Serialize any nested JSON object into that string.")
    if not valid_text(value["summary"], 4000):
        raise ReportError("INVALID_REPORT", "Report summary must be nonempty and at most 4000 characters.")
    for field in ("evidence", "changes", "blockers"):
        items = value[field]
        if not isinstance(items, list) or len(items) > 64 or any(not valid_text(item, 2048) for item in items):
            raise ReportError("INVALID_REPORT", f"Report {field} must contain at most 64 nonempty strings of at most 2048 characters.")
    if "next_action" in value and not valid_text(value["next_action"], 2000):
        raise ReportError("INVALID_REPORT", "Omit optional next_action when no follow-up is needed; otherwise supply a nonempty string of at most 2000 characters.")
    if value["outcome"] == "succeeded" and (not value["evidence"] or value["blockers"]):
        raise ReportError("INVALID_REPORT", "Succeeded requires evidence and no unresolved blockers.")
    if value["outcome"] in {"blocked", "needs_input"} and not value["blockers"]:
        raise ReportError("INVALID_REPORT", "Blocked and needs_input outcomes require a concrete blocker.")
    data = _encoded(value)
    if len(data) > MAX_REPORT_BYTES:
        raise ReportError("REPORT_TOO_LARGE", "Report exceeds the 96 KiB limit.")
    return json.loads(data)


def _open_directory(directory: Path) -> tuple[Path, int]:
    """Pin an existing private directory; all child operations use its fd."""
    path = Path(directory)
    try:
        if not path.is_absolute() or path != path.resolve(strict=True):
            raise ReportError("INVALID_RUN_DIRECTORY", "Report directory must be absolute and contain no symlink components.")
        if path.parent.name != ".runs" or not re.fullmatch(RUN_ID_PATTERN, path.name):
            raise ReportError("INVALID_RUN_DIRECTORY", "Report directory must be an existing run directly inside .runs.")
        # Resolve each component through a pinned fd so a renamed parent or
        # a symlink swap cannot redirect access between validation and open.
        fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for component in path.parts[1:]:
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            details = os.fstat(fd)
            if details.st_uid != os.getuid() or stat.S_IMODE(details.st_mode) & 0o077:
                raise ReportError("INVALID_RUN_DIRECTORY", "Report directory must be private and owned by the current user.")
            return path, fd
        except BaseException:
            os.close(fd)
            raise
    except OSError as error:
        raise ReportError("INVALID_RUN_DIRECTORY", "Report directory could not be opened safely.") from error


def _read_json(fd: int, name: str, limit: int, *, missing_ok: bool = False) -> dict | None:
    try:
        child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError as error:
        if missing_ok:
            return None
        raise ReportError("MISSING_CONTEXT", "Reporting context is missing; launch with the harness runner.") from error
    except OSError as error:
        raise ReportError("INVALID_RECORD", "Report record could not be opened safely.") from error
    try:
        details = os.fstat(child)
        if (not stat.S_ISREG(details.st_mode) or details.st_nlink != 1 or details.st_uid != os.getuid()
                or stat.S_IMODE(details.st_mode) & 0o077 or details.st_size > limit):
            raise ReportError("INVALID_RECORD", "Report record must be a bounded, private, unlinked regular file.")
        with os.fdopen(child, "rb") as stream:
            child = -1
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ReportError("INVALID_RECORD", "Report record exceeds its size limit.")
        def no_duplicates(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result
        value = json.loads(data, object_pairs_hook=no_duplicates,
                           parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
        if not isinstance(value, dict):
            raise ValueError("record must be an object")
        return value
    except (ValueError, UnicodeError, RecursionError) as error:
        if isinstance(error, ReportError):
            raise
        raise ReportError("INVALID_RECORD", "Report record contains malformed JSON.") from error
    finally:
        if child >= 0:
            os.close(child)


def _write_exclusive(fd: int, name: str, value: dict) -> None:
    temporary = ".report-tmp-" + secrets.token_hex(16)
    child = None
    try:
        child = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(child, "wb") as stream:
            child = None
            stream.write(_encoded(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        # link() atomically publishes a complete record and cannot replace a
        # previous record, including a symlink. The temporary name is ours only.
        os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    except FileExistsError as error:
        raise ReportError("REPORT_EXISTS", "A report or context already exists; reports cannot be replaced or replayed.") from error
    except OSError as error:
        raise ReportError("REPORT_WRITE_FAILED", "Report could not be written; inspect the run before retrying.") from error
    finally:
        if child is not None:
            os.close(child)
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


def _context(fd: int, path: Path, run_id: str | None = None, nonce: str | None = None) -> dict:
    context = _read_json(fd, CONTEXT_FILE, 4096)
    details = os.fstat(fd)
    expected_keys = {"schema_version", "run_id", "nonce", "directory_device", "directory_inode"}
    if (set(context) != expected_keys or type(context["schema_version"]) is not int or context["schema_version"] != 1
            or context["run_id"] != path.name or (run_id is not None and context["run_id"] != run_id)
            or not isinstance(context["nonce"], str) or not re.fullmatch(r"[0-9a-f]{64}", context["nonce"])
            or type(context["directory_device"]) is not int or context["directory_device"] != details.st_dev
            or type(context["directory_inode"]) is not int or context["directory_inode"] != details.st_ino
            or (nonce is not None and (not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{64}", nonce)
                                       or not hmac.compare_digest(context["nonce"], nonce)))):
        raise ReportError("CONTEXT_MISMATCH", "Report context does not belong to the current run.")
    return context


def prepare_run(directory: Path, run_id: str) -> str:
    """Exclusively create context and return a fresh nonce for the runner."""
    path, fd = _open_directory(directory)
    try:
        if run_id != path.name:
            raise ReportError("CONTEXT_MISMATCH", "Run ID must match the run directory.")
        # An old/corrupt report must never become associated with a new context.
        try:
            os.stat(REPORT_FILE, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ReportError("REPORT_EXISTS", "Run directory already contains a report.")
        nonce = secrets.token_hex(32)
        details = os.fstat(fd)
        _write_exclusive(fd, CONTEXT_FILE, {"schema_version": 1, "run_id": run_id, "nonce": nonce,
                                          "directory_device": details.st_dev, "directory_inode": details.st_ino})
        return nonce
    finally:
        os.close(fd)


def store_report(directory: Path, value: object) -> dict:
    """MCP-side single assignment. The caller supplies no path in tool args."""
    report = validate_report(value)
    path, fd = _open_directory(directory)
    try:
        context = _context(fd, path)
        record = {"schema_version": 1, "run_id": context["run_id"], "nonce": context["nonce"],
                  "reported_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                  "report_sha256": hashlib.sha256(_encoded(report)).hexdigest(), "report": report}
        _write_exclusive(fd, REPORT_FILE, record)
        return {"ok": True, "recorded": True, "outcome": report["outcome"],
                "run_id": path.name, "independently_verified": False,
                "message": "Worker self-report recorded. The orchestrator must inspect independent evidence."}
    finally:
        os.close(fd)


def read_report(directory: Path, run_id: str, nonce: str) -> dict | None:
    """Read only this run's report. Missing is None; malformed is an error."""
    path, fd = _open_directory(directory)
    try:
        context = _context(fd, path, run_id, nonce)
        record = _read_json(fd, REPORT_FILE, MAX_RECORD_BYTES, missing_ok=True)
        if record is None:
            return None
        expected = {"schema_version", "run_id", "nonce", "reported_at", "report_sha256", "report"}
        if (set(record) != expected or type(record["schema_version"]) is not int or record["schema_version"] != 1
                or record["run_id"] != run_id or not isinstance(record["nonce"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", record["nonce"])
                or not hmac.compare_digest(record["nonce"], context["nonce"])
                or not isinstance(record["reported_at"], str) or len(record["reported_at"]) > 64
                or not isinstance(record["report_sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", record["report_sha256"])):
            raise ReportError("REPORT_MISMATCH", "Report record does not match this run's context.")
        try:
            timestamp = dt.datetime.fromisoformat(record["reported_at"])
            if timestamp.utcoffset() != dt.timedelta(0):
                raise ValueError("UTC required")
        except ValueError as error:
            raise ReportError("INVALID_RECORD", "Report timestamp must be valid UTC.") from error
        report = validate_report(record["report"])
        digest = hashlib.sha256(_encoded(report)).hexdigest()
        if not hmac.compare_digest(record["report_sha256"], digest):
            raise ReportError("REPORT_MISMATCH", "Report content fingerprint does not match.")
        return report
    finally:
        os.close(fd)
