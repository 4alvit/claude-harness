"""Private, bounded activity receipts and conserved budgets for owned runs.

These receipts describe local observations, never remote delivery or billing.
They are not a security boundary against other programs running as the same user.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import fcntl
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import time

try:
    from .nofollow import open_directory_component
except ImportError:
    from nofollow import open_directory_component

ROOT = Path(__file__).resolve().parents[1]
HEADER = "X-Harness-Liveness"
MAX_BYTES = 256 * 1024
MAX_REQUESTS = 128
MAX_RUNS = 4  # One initial attempt and at most three explicitly permitted retries.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
_NONCE = re.compile(r"[0-9a-f]{32}\Z")
CLOCKS = frozenset(name + "_monotonic" for name in (
    "admitted", "headers", "first_output", "last_output", "first_meaningful",
    "last_meaningful", "first_body", "last_body",
))
COUNTERS = frozenset(("body_bytes", "delivered_bytes", "text_events", "tool_events",
                      "thinking_events", "heartbeat_events"))
FLAGS = frozenset(("terminal", "response_terminal_observed", "local_stream_closed",
                   "dispatch_observed", "close_error", "remote_completion_verified"))
BOUNDARY = "fcc_converted_response_before_downstream_send"


class LivenessError(ValueError):
    """Missing or uncertain local evidence must prevent automatic replay."""


class LivenessChanged(LivenessError):
    """Fresh activity won a compare-and-seal race; reassess before cancelling."""


class LivenessBusy(LivenessError):
    """Bounded lock contention; an idempotent operation may be retried."""


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value) or value in {".", ".."}:
        raise LivenessError("Invalid liveness identity")
    return value


def _nonce(value):
    if not isinstance(value, str) or not _NONCE.fullmatch(value):
        raise LivenessError("Invalid liveness nonce")
    return value


def _model(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 512 or any(ord(c) < 33 for c in value):
        raise LivenessError("Invalid pinned model identity")
    return value


def _integer(value, maximum=1_000_000_000_000):
    if type(value) is not int or not 0 <= value <= maximum:
        raise LivenessError("Invalid bounded liveness counter")
    return value


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise LivenessError("Duplicate liveness field")
        result[key] = value
    return result


def _encode(value):
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                     allow_nan=False).encode()
    if len(raw) > MAX_BYTES:
        raise LivenessError("Liveness receipt exceeds its bound")
    return raw


def _safe_file(fd):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077):
        raise LivenessError("Unsafe liveness file")


@contextmanager
def _directory(path, *, create=False):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise LivenessError("Liveness paths must be absolute and canonical")
    fd = open_directory_component("/")
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = open_directory_component(part, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise LivenessError("Unsafe liveness directory")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _locked(path, *, create=False, lock_timeout=1):
    if (type(lock_timeout) not in (int, float) or not math.isfinite(lock_timeout)
            or not 0 <= lock_timeout <= 1):
        raise LivenessError("Liveness lock timeout must be between 0 and 1 seconds")
    end = time.monotonic() + lock_timeout
    with _directory(path, create=create) as directory:
        fd = os.open("liveness.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                     0o600, dir_fd=directory)
        try:
            _safe_file(fd)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise LivenessBusy("Liveness lock did not become available")
                    time.sleep(min(0.01, max(0, end - time.monotonic())))
            yield directory
        finally:
            os.close(fd)


def _read(directory):
    fd = os.open("liveness.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        _safe_file(fd)
        if os.fstat(fd).st_size > MAX_BYTES:
            raise LivenessError("Liveness receipt exceeds its bound")
        raw = bytearray()
        while len(raw) <= MAX_BYTES:
            part = os.read(fd, min(65536, MAX_BYTES + 1 - len(raw)))
            if not part:
                break
            raw.extend(part)
        if len(raw) > MAX_BYTES:
            raise LivenessError("Liveness receipt exceeds its bound")
    finally:
        os.close(fd)
    try:
        value = json.loads(raw, object_pairs_hook=_pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(LivenessError("Nonfinite liveness field")))
    except (ValueError, UnicodeError, RecursionError) as error:
        raise LivenessError("Invalid liveness receipt") from error
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1:
        raise LivenessError("Invalid liveness receipt version")
    return value


def _write(directory, value):
    raw = _encode(value)
    name = ".liveness-" + secrets.token_hex(12)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, "liveness.json", src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass


def _absent(directory):
    try:
        os.stat("liveness.json", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise LivenessError("Existing liveness evidence cannot be reused")


def _run_path(run_id, root):
    return Path(root) / ".runs" / _identifier(run_id)


def _lineage_path(binding, root):
    _binding(binding)
    return Path(root) / ".state" / "liveness" / binding["lineage_id"]


def _binding(value):
    if not isinstance(value, dict) or set(value) != {"lineage_id", "nonce", "model"}:
        raise LivenessError("Invalid liveness lineage binding")
    _identifier(value["lineage_id"])
    _nonce(value["nonce"])
    _model(value["model"])


def _check_lineage(value, binding):
    if set(value) - {"completion"} != {"version", "lineage_id", "nonce", "model", "limits", "used", "runs"}:
        raise LivenessError("Invalid liveness lineage fields")
    if any(value.get(key) != expected for key, expected in binding.items()):
        raise LivenessError("Liveness lineage binding changed")
    limits = value.get("limits")
    used = value.get("used")
    names = {"dispatches", "input_tokens_per_dispatch", "output_tokens_per_dispatch",
             "tool_calls", "tool_output_bytes"}
    if (not isinstance(limits, dict) or set(limits) != names or not isinstance(used, dict)
            or set(used) != {"dispatches", "reserved_tokens", "tool_calls", "tool_output_bytes"}
            or not isinstance(value.get("runs"), list) or len(value["runs"]) > MAX_RUNS):
        raise LivenessError("Invalid liveness budget")
    for counter in (*limits.values(), *used.values()):
        _integer(counter)
    if (not all(limits.values()) or limits["dispatches"] > MAX_REQUESTS
            or limits["dispatches"] * (limits["input_tokens_per_dispatch"]
                                      + limits["output_tokens_per_dispatch"]) > 1_000_000_000_000):
        raise LivenessError("Invalid liveness budget limits")
    if (any(not isinstance(run_id, str) or not _ID.fullmatch(run_id) for run_id in value["runs"])
            or len(set(value["runs"])) != len(value["runs"])):
        raise LivenessError("Invalid liveness attempt identities")
    for name in ("dispatches", "tool_calls", "tool_output_bytes"):
        if used[name] > limits[name]:
            raise LivenessError("Liveness budget already exceeded")
    expected = used["dispatches"] * (limits["input_tokens_per_dispatch"] + limits["output_tokens_per_dispatch"])
    if used["reserved_tokens"] != expected:
        raise LivenessError("Ambiguous requests must retain their token reservation")
    completion = value.get("completion")
    if "completion" in value:
        if (not isinstance(completion, dict) or set(completion) != {"dispatches", "run_id", "used_dispatches"}
                or completion["dispatches"] != 2 or type(completion["dispatches"]) is not int
                or type(completion["used_dispatches"]) is not int or not 0 <= completion["used_dispatches"] <= 2
                or completion["run_id"] is not None and (
                    not isinstance(completion["run_id"], str) or not _ID.fullmatch(completion["run_id"]))
                or limits["dispatches"] <= 2
                or completion["used_dispatches"] > used["dispatches"]
                or used["dispatches"] - completion["used_dispatches"] > limits["dispatches"] - 2):
            raise LivenessError("Invalid completion reservation")


def _check_run(value, run_id, nonce):
    _identifier(run_id)
    _nonce(nonce)
    if (set(value) != {"version", "run_id", "nonce", "model", "controller_binding",
                      "sealed", "sequence", "updated_at", "requests"}
            or value.get("run_id") != run_id or value.get("nonce") != nonce
            or type(value.get("sealed")) is not bool or type(value.get("sequence")) is not int
            or value["sequence"] < 0
            or not isinstance(value.get("requests"), list) or len(value["requests"]) > MAX_REQUESTS):
        raise LivenessError("Invalid or mismatched run activity receipt")
    if (type(value["updated_at"]) not in (int, float) or not math.isfinite(value["updated_at"])
            or not 0 <= value["updated_at"] <= time.monotonic() + 1):
        raise LivenessError("Invalid activity update clock")
    _model(value.get("model"))
    if value.get("controller_binding") is not None:
        _binding(value["controller_binding"])
        if value["model"] != value["controller_binding"]["model"]:
            raise LivenessError("Run model differs from its lineage")
    identities = set()
    for request in value["requests"]:
        if not isinstance(request, dict) or not _ID.fullmatch(str(request.get("request_id", ""))):
            raise LivenessError("Invalid request activity receipt")
        if request["request_id"] in identities:
            raise LivenessError("Duplicate request activity identity")
        identities.add(request["request_id"])
        _validate_update(request, {}, full=True)


def prepare_lineage(lineage_id, nonce, model, *, max_dispatches, input_tokens, output_tokens,
                    max_tool_calls, max_tool_output_bytes, root=ROOT, completion_reserve=False):
    """Reserve a finite budget shared by at most four fresh runs, never refunded."""
    if type(completion_reserve) is not bool:
        raise LivenessError("Completion reserve must be an explicit boolean")
    binding = {"lineage_id": _identifier(lineage_id), "nonce": _nonce(nonce), "model": _model(model)}
    limits = {"dispatches": max_dispatches, "input_tokens_per_dispatch": input_tokens,
              "output_tokens_per_dispatch": output_tokens, "tool_calls": max_tool_calls,
              "tool_output_bytes": max_tool_output_bytes}
    for value in limits.values():
        if _integer(value) < 1:
            raise LivenessError("Liveness budget must be positive")
    if max_dispatches > MAX_REQUESTS:
        raise LivenessError("Too many liveness dispatches")
    if max_dispatches * (input_tokens + output_tokens) > 1_000_000_000_000:
        raise LivenessError("Token exposure exceeds the supported budget bound")
    with _locked(_lineage_path(binding, root), create=True) as directory:
        _absent(directory)
        value = {"version": 1, **binding, "limits": limits,
                 "used": {"dispatches": 0, "reserved_tokens": 0,
                          "tool_calls": 0, "tool_output_bytes": 0}, "runs": []}
        if completion_reserve:
            value["completion"] = {"dispatches": 2, "run_id": None, "used_dispatches": 0}
            _check_lineage(value, binding)
        _write(directory, value)
    return binding


def claim_completion(binding, run_id, *, root=ROOT):
    """Bind the protected two-dispatch slot once, before its uncertain launch."""
    _identifier(run_id)
    with _locked(_lineage_path(binding, root)) as directory:
        value = _read(directory)
        _check_lineage(value, binding)
        completion = value.get("completion")
        if completion is None or completion["run_id"] is not None or run_id in value["runs"]:
            raise LivenessError("Completion slot is absent or already claimed; never relaunch")
        completion["run_id"] = run_id
        _write(directory, value)


def prepare_run(run_dir, run_id, nonce, controller_binding=None, *, model=None, root=ROOT):
    _identifier(run_id)
    _nonce(nonce)
    if Path(run_dir) != _run_path(run_id, root):
        raise LivenessError("Activity directory must match its owned run")
    if controller_binding is not None:
        _binding(controller_binding)
        if model is not None and model != controller_binding["model"]:
            raise LivenessError("Run model differs from its lineage")
        model = controller_binding["model"]
    _model(model)
    context = (_locked(_lineage_path(controller_binding, root)) if controller_binding is not None
               else nullcontext(None))
    with context as lineage_dir:
        lineage = None
        if lineage_dir is not None:
            lineage = _read(lineage_dir)
            _check_lineage(lineage, controller_binding)
            if run_id in lineage["runs"] or len(lineage["runs"]) >= MAX_RUNS:
                raise LivenessError("Liveness attempt budget is exhausted")
            completion = lineage.get("completion")
            if completion and run_id != completion["run_id"] and len(lineage["runs"]) >= MAX_RUNS - 1:
                raise LivenessError("Final run slot is reserved for report completion")
        with _locked(run_dir) as directory:
            _absent(directory)
            if lineage is not None:
                # A crash after this reservation consumes the attempt.
                lineage["runs"].append(run_id)
                _write(lineage_dir, lineage)
            config = {"version": 1, "run_id": run_id, "nonce": nonce, "model": model,
                      "controller_binding": controller_binding, "sealed": False,
                      "sequence": 0, "updated_at": time.monotonic(), "requests": []}
            _write(directory, config)
    return config


def _validate_update(value, old, *, full=False):
    allowed = CLOCKS | COUNTERS | FLAGS | {"version", "stage", "observation_boundary"}
    if full:
        allowed = allowed | {"request_id"}
    if (set(value) - allowed or type(value.get("version", 1)) is not int
            or value.get("version", 1) != 1):
        raise LivenessError("Unrecognized activity field")
    if "stage" in value and value["stage"] not in {"admitted", "headers", "streaming", "closed"}:
        raise LivenessError("Invalid activity stage")
    if "observation_boundary" in value and value["observation_boundary"] != BOUNDARY:
        raise LivenessError("Invalid activity boundary")
    for key in CLOCKS & value.keys():
        current = value[key]
        before = old.get(key)
        if current is None:
            if before is not None:
                raise LivenessError("Activity clock cannot be erased")
            continue
        if (type(current) not in (int, float) or not math.isfinite(current) or current < 0
                or current > time.monotonic() + 1):
            raise LivenessError("Invalid activity clock")
        if before is not None and (current < before or (key.startswith("first_") and current != before)):
            raise LivenessError("Activity clock cannot go backwards")
    for key in COUNTERS & value.keys():
        if _integer(value[key]) < old.get(key, 0):
            raise LivenessError("Activity counter cannot go backwards")
    for key in FLAGS & value.keys():
        if type(value[key]) is not bool or (old.get(key) is True and value[key] is not True):
            raise LivenessError("Activity flags cannot lose evidence")
    if value.get("remote_completion_verified") is True:
        raise LivenessError("Local observations cannot verify remote completion")
    merged = {**old, **value}
    order = {"admitted": 0, "headers": 1, "streaming": 2, "closed": 3}
    if "stage" in old and "stage" in value and order[value["stage"]] < order[old["stage"]]:
        raise LivenessError("Activity stage cannot go backwards")
    if merged.get("terminal") and merged.get("stage") != "closed":
        raise LivenessError("Terminal request must have a closed stage")
    if merged.get("close_error") and merged.get("local_stream_closed"):
        raise LivenessError("Failed stream close cannot authorize replay")
    admitted = merged.get("admitted_monotonic")
    if admitted is not None and any(v is not None and v < admitted for k, v in merged.items() if k in CLOCKS):
        raise LivenessError("Activity predates request admission")
    if full and (not CLOCKS <= value.keys() or not COUNTERS <= value.keys() or not FLAGS <= value.keys()):
        raise LivenessError("Incomplete request activity receipt")


def snapshot(run_id, nonce, *, root=ROOT, lock_timeout=1):
    _nonce(nonce)
    with _locked(_run_path(run_id, root), lock_timeout=lock_timeout) as directory:
        value = _read(directory)
        _check_run(value, run_id, nonce)
    return {**value, "all_closed": value["sealed"] and all(
        row["terminal"] and not row["close_error"] and row["local_stream_closed"]
        for row in value["requests"])}


def seal_run(run_id, nonce, *, root=ROOT, expected_sequence=None):
    _nonce(nonce)
    if expected_sequence is not None:
        _integer(expected_sequence)
    with _locked(_run_path(run_id, root)) as directory:
        value = _read(directory)
        _check_run(value, run_id, nonce)
        if expected_sequence is not None and value["sequence"] != expected_sequence:
            raise LivenessChanged("Activity changed before cancellation")
        value.update(sealed=True, sequence=value["sequence"] + 1, updated_at=time.monotonic())
        _write(directory, value)
    return snapshot(run_id, nonce, root=root)


class RequestActivity:
    def __init__(self, run_id, nonce, request_id, root, admitted_monotonic):
        self.run_id, self.nonce, self.request_id, self.root = run_id, nonce, request_id, root
        self.admitted_monotonic = admitted_monotonic

    def write(self, update):
        if not isinstance(update, dict):
            raise LivenessError("Activity update must be an object")
        with _locked(_run_path(self.run_id, self.root)) as directory:
            value = _read(directory)
            _check_run(value, self.run_id, self.nonce)
            row = next((item for item in value["requests"] if item["request_id"] == self.request_id), None)
            if row is None:
                raise LivenessError("Unknown request activity identity")
            _validate_update(update, row)
            if (value["sealed"] and update.get("dispatch_observed") is True
                    and row["dispatch_observed"] is not True):
                raise LivenessError("Sealed run cannot begin an upstream dispatch")
            if row["terminal"] and any(row.get(key) != item for key, item in update.items()):
                raise LivenessError("Terminal activity receipt cannot change")
            row.update(update)
            value.update(sequence=value["sequence"] + 1, updated_at=time.monotonic())
            _write(directory, value)


def open_request_activity(run_id, nonce, request_id, *, model=None, root=ROOT):
    """Reserve one request before dispatch; a sealed run can never admit again."""
    if nonce is None:
        # Legacy requests remain unchanged, but dropping a required header must
        # never bypass a monitored run's admission seal.
        if requires_liveness(run_id, root=root):
            raise LivenessError("Monitored run requires its liveness nonce")
        return None
    _nonce(nonce)
    _identifier(request_id)
    config = snapshot(run_id, nonce, root=root)
    if model is not None and config["model"] != model:
        raise LivenessError("Observed model differs from the pinned run")
    binding = config.get("controller_binding")
    context = _locked(_lineage_path(binding, root)) if binding is not None else nullcontext(None)
    with context as lineage_dir:
        with _locked(_run_path(run_id, root)) as directory:
            value = _read(directory)
            _check_run(value, run_id, nonce)
            if value["controller_binding"] != binding or value["model"] != config["model"]:
                raise LivenessError("Run binding changed during admission")
            if value["sealed"]:
                raise LivenessError("Run admission is sealed")
            if len(value["requests"]) >= MAX_REQUESTS or any(row["request_id"] == request_id for row in value["requests"]):
                raise LivenessError("Request identity reused or activity bound exceeded")
            if lineage_dir is not None:
                lineage = _read(lineage_dir)
                _check_lineage(lineage, binding)
                if run_id not in lineage["runs"] or lineage["used"]["dispatches"] >= lineage["limits"]["dispatches"]:
                    raise LivenessError("Shared inference budget is exhausted")
                completion = lineage.get("completion")
                if completion is not None:
                    if run_id == completion["run_id"]:
                        if completion["used_dispatches"] >= completion["dispatches"]:
                            raise LivenessError("Completion inference budget is exhausted")
                        completion["used_dispatches"] += 1
                    elif lineage["used"]["dispatches"] >= lineage["limits"]["dispatches"] - completion["dispatches"]:
                        raise LivenessError("Remaining inference budget is reserved for report completion")
                lineage["used"]["dispatches"] += 1
                lineage["used"]["reserved_tokens"] += (lineage["limits"]["input_tokens_per_dispatch"]
                                                       + lineage["limits"]["output_tokens_per_dispatch"])
                _write(lineage_dir, lineage)
            row = {"version": 1, "request_id": request_id, "stage": "admitted",
                   "observation_boundary": BOUNDARY, **{key: None for key in CLOCKS},
                   **{key: 0 for key in COUNTERS}, **{key: False for key in FLAGS}}
            row["admitted_monotonic"] = time.monotonic()
            value["requests"].append(row)
            value.update(sequence=value["sequence"] + 1, updated_at=time.monotonic())
            _write(directory, value)
    return RequestActivity(run_id, nonce, request_id, root, row["admitted_monotonic"])


def requires_liveness(run_id, *, root=ROOT):
    try:
        with _directory(_run_path(run_id, root)) as directory:
            try:
                os.stat("liveness.json", dir_fd=directory, follow_symlinks=False)
                return True
            except FileNotFoundError:
                return False
    except FileNotFoundError:
        return False


def budget_snapshot(binding, *, root=ROOT):
    with _locked(_lineage_path(binding, root)) as directory:
        value = _read(directory)
        _check_lineage(value, binding)
    return value


def reserve_tool(run_id, nonce, *, output_bytes=None, root=ROOT):
    """Count calls before work and full payload bytes before delivery, no refunds."""
    if output_bytes is not None:
        _integer(output_bytes)
    config = snapshot(run_id, nonce, root=root)
    binding = config.get("controller_binding")
    context = _locked(_lineage_path(binding, root)) if binding is not None else nullcontext(None)
    with context as lineage_dir:
        with _locked(_run_path(run_id, root)) as directory:
            value = _read(directory)
            _check_run(value, run_id, nonce)
            if value["sealed"]:
                raise LivenessError("Run admission is sealed")
            if binding != value["controller_binding"]:
                raise LivenessError("Run binding changed during tool admission")
            if lineage_dir is not None:
                lineage = _read(lineage_dir)
                _check_lineage(lineage, binding)
                name, amount = ("tool_calls", 1) if output_bytes is None else ("tool_output_bytes", output_bytes)
                if run_id not in lineage["runs"] or lineage["used"][name] + amount > lineage["limits"][name]:
                    raise LivenessError("Shared evidence budget is exhausted")
                lineage["used"][name] += amount
                _write(lineage_dir, lineage)


def evidence_budget(artifact_dir):
    """Discover a host-created run binding; absence keeps ordinary runs unchanged."""
    if artifact_dir is None:
        return None
    path = Path(artifact_dir)
    if not path.is_absolute() or path.name != "artifacts" or path.parent.parent.name != ".runs":
        return None
    run_dir = path.parent
    # lexists also detects a broken symlink: unsafe evidence is never ignored.
    if not os.path.lexists(run_dir / "liveness.json"):
        return None
    with _locked(run_dir) as directory:
        value = _read(directory)
    run_id, nonce = value.get("run_id"), value.get("nonce")
    _check_run(value, run_id, nonce)
    if run_id != run_dir.name:
        raise LivenessError("Evidence run identity does not match its directory")
    return {"run_id": run_id, "nonce": nonce, "root": run_dir.parent.parent}
