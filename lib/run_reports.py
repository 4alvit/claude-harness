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

if __package__:
    from . import evidence_receipts, evidence_task_contracts as contracts
    from .nofollow import open_directory_component
else:
    import evidence_receipts
    import evidence_task_contracts as contracts
    from nofollow import open_directory_component

TOOL_NAME = "mcp__reporting__report_result"
CONTEXT_FILE = "report-context.json"
REPORT_FILE = "worker-report.json"
UNVERIFIED_OUTPUT_FILE = "unverified-output.json"
CONTRACT_FILE = "evidence-contract.json"
RUN_ID_PATTERN = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}"
MAX_REPORT_BYTES = 96 * 1024
MAX_RECORD_BYTES = MAX_REPORT_BYTES + 4096
MAX_UNVERIFIED_OUTPUT_BYTES = 8 * 1024
MAX_UNVERIFIED_OUTPUT_RECORD_BYTES = 64 * 1024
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

# This extension is advertised only to runs selecting retained-evidence tools.
# Keeping it out of REPORT_SCHEMA preserves the other profiles' startup catalog.
EVIDENCE_CLAIMS_SCHEMA = {
    "type": "array", "maxItems": 32,
    "description": "One claim per indexed source. read_complete means all bytes returned by evidence_read, not searched. Empty only when not succeeded. Cite returned byte ranges; the host derives quotes and physical lines.",
    "items": {"type": "object", "additionalProperties": False,
              "required": ["source_id", "read_complete", "citations"], "properties": {
                  "source_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                  "read_complete": {"type": "boolean"},
                  "citations": {"type": "array", "maxItems": 16, "items": {
                      "type": "object", "additionalProperties": False,
                      "required": ["byte_start", "byte_end"], "properties": {
                          "byte_start": {"type": "integer", "minimum": 0},
                          "byte_end": {"type": "integer", "minimum": 1},
                          "quote": {"type": "string", "minLength": 1, "maxLength": 2048,
                                    "description": "Optional exact-text assertion; omit to let the host quote the retained range."},
                          "line_start": {"type": "integer", "minimum": 1},
                          "line_end": {"type": "integer", "minimum": 1},
                      }}}}}}


def report_schema(evidence_required=False):
    if not evidence_required:
        return REPORT_SCHEMA
    return {**REPORT_SCHEMA, "required": [*REPORT_SCHEMA["required"], "evidence_claims"],
            "properties": {**REPORT_SCHEMA["properties"], "evidence_claims": EVIDENCE_CLAIMS_SCHEMA}}


def validate_evidence_claims(value):
    """Shape only; receipt-backed validation happens separately at publication."""
    invalid = ReportError("INVALID_REPORT", "evidence_claims must match the published source/citation schema; omit line numbers or supply both physical line_start and line_end.",
                          field="/evidence_claims", rule="source_citation_schema")
    if not isinstance(value, list) or len(value) > 32:
        raise invalid
    for claim in value:
        if (not isinstance(claim, dict) or set(claim) != {"source_id", "read_complete", "citations"}
                or not isinstance(claim["source_id"], str) or not re.fullmatch(r"[0-9a-f]{64}", claim["source_id"])
                or type(claim["read_complete"]) is not bool
                or not isinstance(claim["citations"], list) or len(claim["citations"]) > 16):
            raise invalid
        for citation in claim["citations"]:
            required = {"byte_start", "byte_end"}
            if (not isinstance(citation, dict) or not required <= set(citation)
                    or set(citation) - (required | {"quote", "line_start", "line_end"})
                    or type(citation["byte_start"]) is not int or type(citation["byte_end"]) is not int
                    or not 0 <= citation["byte_start"] < citation["byte_end"] <= 8 * 1024**2
                    or ("quote" in citation and (not isinstance(citation["quote"], str)
                        or not 1 <= len(citation["quote"]) <= 2048 or "\x00" in citation["quote"]))
                    or (("line_start" in citation) != ("line_end" in citation))
                    or any(type(citation[key]) is not int or citation[key] < 1
                           for key in ("line_start", "line_end") if key in citation)):
                raise invalid


class ReportError(ValueError):
    """Invalid reporting request or integrity failure, without raw input data."""

    def __init__(self, code: str, message: str, *, field: str | None = None,
                 rule: str | None = None):
        super().__init__(message)
        self.code = code
        # Only validators supply these fixed schema paths/rules. Never derive
        # correction metadata from submitted keys, prose or integrity errors.
        self.correction = None if field is None or rule is None else {
            "field": field, "rule": rule, "scope": "report_arguments_only",
            "repeat_task_actions": False, "preserve_observed_facts": True,
        }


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
                "next_action": "Process completed without a valid structured report; task remains unverified. Inspect the separate bounded unverified-output.json artifact when present as untrusted data, and verify claims before acceptance."}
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
        raise ReportError("INVALID_REPORT", "Report fields must match the published schema exactly.",
                          field="", rule="object")
    missing = required - set(value)
    if missing:
        raise ReportError("INVALID_REPORT", "Report is missing required fields: " + ", ".join(sorted(missing))
                          + ". Include every required field; use [] for empty lists.",
                          field="", rule="required_fields")
    if set(value) - (required | {"next_action", "evidence_claims"}):
        raise ReportError("INVALID_REPORT", "Report fields must match the published schema exactly.",
                          field="", rule="allowed_fields")
    if not isinstance(value["outcome"], str) or value["outcome"] not in OUTCOMES:
        raise ReportError("INVALID_REPORT", "Report outcome is unsupported.",
                          field="/outcome", rule="outcome_enum")
    def valid_text(text, limit):
        return isinstance(text, str) and bool(text.strip()) and len(text) <= limit and "\x00" not in text
    if not isinstance(value["summary"], str):
        raise ReportError("INVALID_REPORT", "Report summary must be a string. Serialize any nested JSON object into that string.",
                          field="/summary", rule="string")
    if not valid_text(value["summary"], 4000):
        raise ReportError("INVALID_REPORT", "Report summary must be nonempty and at most 4000 characters.",
                          field="/summary", rule="bounded_text")
    for field in ("evidence", "changes", "blockers"):
        items = value[field]
        if not isinstance(items, list) or len(items) > 64 or any(not valid_text(item, 2048) for item in items):
            raise ReportError("INVALID_REPORT", f"Report {field} must contain at most 64 nonempty strings of at most 2048 characters.",
                              field="/" + field, rule="bounded_text_list")
    if "next_action" in value and not valid_text(value["next_action"], 2000):
        raise ReportError("INVALID_REPORT", "Omit optional next_action when no follow-up is needed; otherwise supply a nonempty string of at most 2000 characters.",
                          field="/next_action", rule="optional_bounded_text")
    if "evidence_claims" in value:
        validate_evidence_claims(value["evidence_claims"])
    if value["outcome"] == "succeeded" and not value["evidence"]:
        raise ReportError("INVALID_REPORT", "Succeeded requires observed evidence. If none exists, choose an accurate non-succeeded outcome; do not invent evidence.",
                          field="/evidence", rule="observed_evidence_required")
    if value["outcome"] == "succeeded" and value["blockers"]:
        raise ReportError("INVALID_REPORT", "Succeeded cannot have unresolved blockers. Choose an accurate outcome without removing unresolved facts.",
                          field="/outcome", rule="unresolved_blockers")
    if value["outcome"] in {"blocked", "needs_input"} and not value["blockers"]:
        raise ReportError("INVALID_REPORT", "Blocked and needs_input outcomes require a concrete blocker.",
                          field="/blockers", rule="concrete_blocker_required")
    try:
        data = _encoded(value)
    except ReportError as error:
        raise ReportError(error.code, str(error), field="", rule="utf8_json") from error
    if len(data) > MAX_REPORT_BYTES:
        raise ReportError("REPORT_TOO_LARGE", "Report exceeds the 96 KiB limit.",
                          field="", rule="serialized_byte_limit")
    return json.loads(data)


def _unverified_output_record(run_id: str, text: str) -> dict | None:
    """Build a bounded, run-bound copy of prose that was not a worker report."""
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise ReportError("INVALID_RUN_DIRECTORY", "Unverified output needs a valid run ID.")
    if not isinstance(text, str):
        raise ReportError("INVALID_UNVERIFIED_OUTPUT", "Unverified worker output must be text.")
    if not text.strip():
        return None
    raw = text.encode("utf-8", errors="replace")
    retained = raw[:MAX_UNVERIFIED_OUTPUT_BYTES].decode("utf-8", errors="ignore")
    retained_raw = retained.encode("utf-8")
    return {
        "schema_version": 1,
        "kind": "unverified_worker_output",
        "run_id": run_id,
        "source": "claude_result.result",
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_bytes": len(raw),
        "retained_bytes": len(retained_raw),
        "text": retained,
        "truncated": len(retained_raw) < len(raw),
        "untrusted": True,
        "independently_accepted": False,
    }


def store_unverified_output(directory: Path, run_id: str, text: str) -> dict | None:
    """Exclusively retain a bounded final response without classifying it as a report."""
    record = _unverified_output_record(run_id, text)
    if record is None:
        return None
    path, fd = _open_directory(Path(directory))
    try:
        if run_id != path.name:
            raise ReportError("CONTEXT_MISMATCH", "Unverified output run ID does not match its directory.")
        _write_exclusive(fd, UNVERIFIED_OUTPUT_FILE, record)
    finally:
        os.close(fd)
    return record


def read_unverified_output(directory: Path, run_id: str, source_text: str) -> dict | None:
    """Read and bind a sidecar to the exact final event; never trust stored metadata."""
    expected = _unverified_output_record(run_id, source_text)
    if expected is None:
        return None
    path, fd = _open_directory(Path(directory))
    try:
        if run_id != path.name:
            raise ReportError("CONTEXT_MISMATCH", "Unverified output run ID does not match its directory.")
        record = _read_json(fd, UNVERIFIED_OUTPUT_FILE,
                            MAX_UNVERIFIED_OUTPUT_RECORD_BYTES, missing_ok=True)
    finally:
        os.close(fd)
    if record is None:
        return None
    if record != expected:
        raise ReportError("INVALID_UNVERIFIED_OUTPUT", "Unverified output artifact does not match the retained final event.")
    return record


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
        fd = open_directory_component(path.anchor)
        try:
            for component in path.parts[1:]:
                child = open_directory_component(component, dir_fd=fd)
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
    if (set(context) - {"evidence_required", "evidence_contract_sha256"} != expected_keys
            or ("evidence_required" in context and context["evidence_required"] is not True)
            or ("evidence_contract_sha256" in context and (context.get("evidence_required") is not True
                or not isinstance(context["evidence_contract_sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", context["evidence_contract_sha256"])))
            or type(context["schema_version"]) is not int or context["schema_version"] != 1
            or context["run_id"] != path.name or (run_id is not None and context["run_id"] != run_id)
            or not isinstance(context["nonce"], str) or not re.fullmatch(r"[0-9a-f]{64}", context["nonce"])
            or type(context["directory_device"]) is not int or context["directory_device"] != details.st_dev
            or type(context["directory_inode"]) is not int or context["directory_inode"] != details.st_ino
            or (nonce is not None and (not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{64}", nonce)
                                       or not hmac.compare_digest(context["nonce"], nonce)))):
        raise ReportError("CONTEXT_MISMATCH", "Report context does not belong to the current run.")
    return context


def prepare_run(directory: Path, run_id: str, *, evidence_required: bool = False,
                evidence_contract: dict | None = None) -> str:
    """Exclusively create context and return a fresh nonce for the runner."""
    path, fd = _open_directory(directory)
    try:
        if run_id != path.name:
            raise ReportError("CONTEXT_MISMATCH", "Run ID must match the run directory.")
        # An old/corrupt report must never become associated with a new context.
        for name in (REPORT_FILE, CONTEXT_FILE, CONTRACT_FILE):
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ReportError("REPORT_EXISTS", "Run directory already contains reporting state.")
        nonce = secrets.token_hex(32)
        details = os.fstat(fd)
        context = {"schema_version": 1, "run_id": run_id, "nonce": nonce,
                   "directory_device": details.st_dev, "directory_inode": details.st_ino}
        if evidence_required:
            context["evidence_required"] = True
        if evidence_contract is not None:
            if not evidence_required:
                raise ReportError("INVALID_CONTRACT", "An evidence contract requires selected evidence tools.")
            try:
                context["evidence_contract_sha256"] = contracts.contract_digest(evidence_contract)
            except (ValueError, TypeError, RecursionError) as error:
                raise ReportError("INVALID_CONTRACT", "Evidence contract does not match the bounded host schema.") from error
            _write_exclusive(fd, CONTRACT_FILE, evidence_contract)
        _write_exclusive(fd, CONTEXT_FILE, context)
        return nonce
    finally:
        os.close(fd)


def evidence_required(directory: Path) -> bool:
    path, fd = _open_directory(directory)
    try:
        return _context(fd, path).get("evidence_required", False)
    finally:
        os.close(fd)


def validate_evidence_contract(contract: dict, workdir: Path, tools) -> dict:
    """Validate static scope/capabilities without reading or changing source files."""
    contracts.validate_contract(contract)
    root = Path(workdir)
    selected = set(tools)
    if "mcp__evidence__evidence_index" not in selected:
        raise ValueError("Evidence contracts require evidence_index in the selected tools")
    for item in contract["requirements"]:
        source = Path(item["source_path"])
        if source == root or not source.is_relative_to(root):
            raise ValueError("Evidence contract sources must be inside the declared workdir")
        needed = {"read_complete": "mcp__evidence__evidence_read",
                  "literal_search": "mcp__evidence__evidence_search"}.get(item["kind"])
        if needed is not None and needed not in selected:
            raise ValueError("Evidence contract requires a missing evidence tool")
        if item["kind"] == "complete_line" and not selected.intersection(
                {"mcp__evidence__evidence_read", "mcp__evidence__evidence_search"}):
            raise ValueError("Complete-line evidence requires a read or search tool")
    return contract


def read_evidence_contract(path: Path) -> dict:
    """Load bounded host input once; the run stores a private immutable copy."""
    try:
        child = os.open(Path(path).expanduser(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(child, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > 16 * 1024:
                raise ValueError("Evidence contract must be a regular JSON file within 16 KiB")
            raw = stream.read(16 * 1024 + 1)
            after = os.fstat(stream.fileno())
        if len(raw) > 16 * 1024 or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("Evidence contract changed or exceeded its size bound")
        def pairs(items):
            result = {}
            for key, value in items:
                if key in result:
                    raise ValueError("Duplicate evidence contract field")
                result[key] = value
            return result
        value = json.loads(raw, object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
        return contracts.validate_contract(value)
    except (OSError, UnicodeError, RecursionError) as error:
        raise ValueError("Evidence contract could not be read safely") from error


def load_evidence_contract(directory: Path) -> dict | None:
    """Require the pinned context and verify its private contract copy."""
    path, fd = _open_directory(directory)
    try:
        context = _context(fd, path)
        expected = context.get("evidence_contract_sha256")
        if expected is None:
            try:
                os.stat(CONTRACT_FILE, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            except OSError as error:
                raise ReportError("INVALID_CONTRACT", "Evidence contract could not be inspected safely.") from error
            raise ReportError("INVALID_CONTRACT", "Unbound evidence contract exists in this run.")
        contract = _read_json(fd, CONTRACT_FILE, 16 * 1024 + 1)
        try:
            actual = contracts.contract_digest(contract)
        except ValueError as error:
            raise ReportError("INVALID_CONTRACT", "Pinned evidence contract is invalid.") from error
        if not hmac.compare_digest(expected, actual):
            raise ReportError("INVALID_CONTRACT", "Pinned evidence contract fingerprint changed.")
        return contract
    finally:
        os.close(fd)


def verify_evidence_report(directory: Path, report: dict | None, *, required=False) -> dict | None:
    """Recompute narrowly scoped facts; prose and task acceptance remain unverified."""
    context = Path(directory) / CONTEXT_FILE
    contract_path = Path(directory) / CONTRACT_FILE
    if context.exists() or context.is_symlink():
        contract = load_evidence_contract(directory)
    elif contract_path.exists() or contract_path.is_symlink():
        raise ReportError("MISSING_CONTEXT", "Evidence contract has no pinned reporting context.")
    else:
        contract = None
    if not required and contract is None and (report is None or "evidence_claims" not in report):
        return None
    artifacts = Path(directory) / "artifacts"
    def inspect_without_claims():
        try:
            result = evidence_receipts.inspect_evidence(artifacts)
            if contract is not None:
                result["task_verification"] = contracts.evaluate([], [], contract)
                result = evidence_receipts._bounded_export(result)
            return result
        except evidence_receipts.EvidenceVerificationError as error:
            raise ReportError("INVALID_REPORT", str(error)) from error
    if report is None:
        return inspect_without_claims()
    if required and "evidence_claims" not in report:
        raise ReportError("INVALID_REPORT", "evidence_claims is required for this run. Include every indexed source, read_complete from coverage.read_tool_complete, and exact returned citations; use [] only for a non-succeeded report.",
                          field="/evidence_claims", rule="required_field")
    claims = report.get("evidence_claims", [])
    if not claims:
        if report["outcome"] == "succeeded":
            raise ReportError("INVALID_REPORT", "Succeeded evidence reports require source claims backed by retained tool receipts.",
                              field="/evidence_claims", rule="retained_sources_required")
        return inspect_without_claims()
    try:
        return evidence_receipts.verify_evidence_report(artifacts, claims, contract=contract)
    except evidence_receipts.EvidenceVerificationError as error:
        raise ReportError("INVALID_REPORT", str(error)) from error


def store_report(directory: Path, value: object) -> dict:
    """MCP-side single assignment. The caller supplies no path in tool args."""
    report = validate_report(value)
    path, fd = _open_directory(directory)
    try:
        context = _context(fd, path)
        # Check exclusive assignment before potentially changed tool evidence.
        # An already recorded report is never a reason to repeat task actions.
        # Presence is sufficient here: a concurrent publisher briefly holds
        # two links while removing its temporary name. Do not read its record.
        try:
            os.stat(REPORT_FILE, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise ReportError("INVALID_RECORD", "Report record could not be checked safely.") from error
        else:
            raise ReportError("REPORT_EXISTS", "A report already exists; reports cannot be replaced or replayed.")
        verification = verify_evidence_report(path, report, required=context.get("evidence_required", False))
        task_verification = (verification or {}).get("task_verification")
        if report["outcome"] == "succeeded" and task_verification and not task_verification["requirements_passed"]:
            failures = [item for item in task_verification["requirements"] if not item["passed"]]
            details = ", ".join(item["id"] + ":" + item["code"] for item in failures[:8])
            if len(failures) > 8:
                details += f", +{len(failures) - 8} more"
            raise ReportError("INVALID_REPORT", "Pinned evidence requirements are unmet (" + details
                              + "); correct only report arguments, or report a partial/blocked result without replaying task actions.")
        record = {"schema_version": 1, "run_id": context["run_id"], "nonce": context["nonce"],
                  "reported_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                  "report_sha256": hashlib.sha256(_encoded(report)).hexdigest(), "report": report}
        _write_exclusive(fd, REPORT_FILE, record)
        return {"ok": True, "recorded": True, "outcome": report["outcome"],
                "run_id": path.name, "independently_verified": False,
                "evidence_claims_verified": bool(verification and verification["claims_verified"]),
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
