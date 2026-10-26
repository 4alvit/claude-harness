"""Bounded host-configured verification, separate from worker self-reports.

Manifests are trusted host policy, never commands extracted from model output.
A receipt attests only the configured checks on one candidate, not universal
application acceptance. Files and hashes detect drift, not a malicious same-user
writer. A durable intent without a complete receipt is uncertain and is never
replayed automatically. Checks execute in a disposable candidate checkout.
"""
from __future__ import annotations

import datetime as dt
import fcntl
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import runpy
import selectors
import subprocess
import time

MAX_CHECKS = 16
MAX_MANIFEST_BYTES = 32768
MAX_OUTPUT_BYTES = 256 * 1024
MAX_TIMEOUT_SECONDS = 3600
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
_STATES = {"passed", "failed", "skipped", "manual", "timeout", "uncertain", "cancelled"}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def validate_checks(checks):
    """Normalize a small, immutable host manifest without running its commands."""
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise ValueError("Provide between 1 and 16 host checks")
    result, names = [], set()
    for check in checks:
        if not isinstance(check, dict) or set(check) - {
                "id", "kind", "argv", "timeout_seconds", "required", "mode"}:
            raise ValueError("Unknown host check fields")
        name = check.get("id")
        kind = check.get("kind", "cli")
        mode = check.get("mode", "execute")
        if (not isinstance(name, str) or not _ID.fullmatch(name) or name in names
                or not isinstance(kind, str) or not _ID.fullmatch(kind)
                or not isinstance(mode, str) or mode not in {"execute", "manual", "skip"}):
            raise ValueError("Host check needs a unique ID, kind and supported mode")
        names.add(name)
        required = check.get("required", True)
        timeout = check.get("timeout_seconds", 60)
        if (type(required) is not bool or type(timeout) not in {int, float}
                or not math.isfinite(timeout) or not 0 < timeout <= MAX_TIMEOUT_SECONDS):
            raise ValueError("Invalid host check timeout or required flag")
        argv = check.get("argv", [])
        if (not isinstance(argv, list) or len(argv) > 128
                or any(not isinstance(arg, str) or not arg or "\0" in arg for arg in argv)
                or (mode == "execute" and not argv) or (mode != "execute" and argv)):
            raise ValueError("Execute checks need fixed argv; manual and skipped checks have no command")
        result.append({"id": name, "kind": kind, "argv": list(argv), "timeout_seconds": timeout,
                       "required": required, "mode": mode})
    if len(_json(result).encode("utf-8")) > MAX_MANIFEST_BYTES:
        raise ValueError("Host check manifest exceeds its byte bound")
    return result


def _write(path, value):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(_json(value))
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(Path(path).parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def _read(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("Invalid verification evidence file")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Invalid verification evidence object")
    return value


def _candidate_binding(candidate):
    if not isinstance(candidate, dict):
        raise ValueError("Candidate metadata is required")
    binding = {key: candidate.get(key) for key in ("candidate_id", "commit", "tree")}
    if (not isinstance(binding["candidate_id"], str) or not re.fullmatch(r"candidate-[0-9a-f]{64}", binding["candidate_id"])
            or any(not isinstance(binding[key], str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", binding[key])
                   for key in ("commit", "tree"))):
        raise ValueError("Candidate must bind an ID, commit and tree")
    return binding


def _verify(directory, candidate, callback):
    import code_candidates
    code_candidates.verify_checkout(directory, candidate["commit"], candidate["tree"])
    if callback is not None and callback(directory, candidate) is False:
        raise ValueError("Host candidate verification failed")


@lru_cache(maxsize=1)
def _cleanup():
    # Reuse the runner's pinned, unreaped-PID cleanup contract; never poll/wait
    # before its last group signal, which could target a reused process group.
    terminate = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin" / "harness"),
                              run_name="workflow_check_cleanup")["terminate_group"]

    def cleanup(process):
        receipt = terminate(process)
        # The runner retains failures as receipts. Verification callers retain
        # their exception contract so failed cleanup cannot become a passed check.
        if (not isinstance(receipt, dict) or receipt.get("cleanup_complete") is not True
                or receipt.get("leader_reaped") is not True):
            raise ValueError("owned_process_cleanup_unverified")
        return receipt

    return cleanup


def _execute(check, cwd, log_path, timeout, allowance, cancelled, lease_fd, *, deadline=None):
    started = time.monotonic()
    check_deadline = min(started + timeout, deadline if deadline is not None else float("inf"))
    result = {"status": "failed", "returncode": None, "reason": None}
    process, size, truncated = None, 0, False
    digest = hashlib.sha256()
    output_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(output_fd, "wb") as output, selectors.DefaultSelector() as selector:
        def read_chunk():
            nonlocal size, truncated
            try:
                chunk = os.read(process.stdout.fileno(), 16384)
            except BlockingIOError:
                return False
            if not chunk:
                return False
            kept = chunk[:max(0, allowance - size)]
            output.write(kept)
            digest.update(kept)
            size += len(kept)
            if len(kept) < len(chunk):
                truncated = True
                result.update(status="failed", reason="output_limit_exceeded")
            return True
        try:
            # File setup and caller-side integrity checks may have consumed
            # the remaining budget. Never launch first and time out afterward.
            if cancelled is not None and cancelled():
                result.update(status="cancelled", reason="host_cancelled")
            elif time.monotonic() >= check_deadline:
                result.update(status="timeout", reason="workflow_time_budget_exhausted")
            else:
                process = subprocess.Popen(check["argv"], cwd=cwd, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           start_new_session=True, pass_fds=(lease_fd,))
                os.set_blocking(process.stdout.fileno(), False)
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    if cancelled is not None and cancelled():
                        result.update(status="cancelled", reason="host_cancelled")
                        break
                    remaining = check_deadline - time.monotonic()
                    if remaining <= 0:
                        result.update(status="timeout", reason="check_timeout")
                        break
                    for _key, _events in selector.select(min(.05, remaining)):
                        read_chunk()
                    if truncated:
                        break
                    exited = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                    if exited is not None:
                        result.update(status="passed" if exited.si_code == os.CLD_EXITED and exited.si_status == 0
                                      else "failed", reason="command_completed")
                        break
        except OSError as error:
            result.update(status="failed", reason="command_start_or_io_error:" + type(error).__name__)
        except BaseException:
            # Preserve the durable intent on interruption, never a false pass.
            raise
        finally:
            if process is not None:
                try:
                    _cleanup()(process)
                    while not truncated and read_chunk():
                        pass
                    result["returncode"] = process.returncode
                finally:
                    process.stdout.close()
            output.flush()
            os.fsync(output.fileno())
    result.update(elapsed_seconds=round(time.monotonic() - started, 6),
                  output={"path": log_path.name, "sha256": digest.hexdigest(), "bytes": size,
                          "truncated": truncated})
    return result


def _envelope(binding, manifest_hash, receipt_id, started, results, *, status=None, reason=None):
    required = [item for item in results if item["required"]]
    passed = bool(required) and all(item["status"] == "passed" for item in required)
    if status is None:
        statuses = {item["status"] for item in required}
        # Integrity loss invalidates the candidate even in an optional check.
        critical = {item["status"] for item in results} & {"uncertain", "cancelled"}
        statuses.update(critical)
        status = "passed" if passed and not critical else next((state for state in (
            "uncertain", "cancelled", "timeout", "failed", "manual", "skipped") if state in statuses), "skipped")
    return {"schema_version": 1, "receipt_id": receipt_id, "status": status,
            "all_required_passed": passed and status == "passed", "candidate": binding,
            "manifest_sha256": manifest_hash, "started_at": started, "finished_at": _now(),
            "checks": results, "failed_check_ids": [item["id"] for item in required if item["status"] != "passed"],
            "reason": reason, "independently_accepted": False}


def run_checks(directory, candidate_metadata, checks, *, receipts_dir, verify_candidate=None,
               timeout_budget_seconds=None, cancel_requested=None, require_existing=False):
    """Run a host manifest once; reuse intact terminal evidence, never replay intent.

    ``directory`` is the materialized whole repository root. Commands run under
    its captured repository_subdirectory. An optional provenance callback takes
    (directory, candidate_metadata); checkout integrity is always checked too.
    ``receipts_dir`` must be unique to this workflow stage and outside checkout.
    ``require_existing`` verifies retained evidence only, even if files disappear
    between checks; it never enters the command-execution path.
    """
    checks = validate_checks(checks)
    binding = _candidate_binding(candidate_metadata)
    if (timeout_budget_seconds is not None and (type(timeout_budget_seconds) not in {int, float}
            or not math.isfinite(timeout_budget_seconds) or timeout_budget_seconds <= 0)):
        raise ValueError("Verification needs a positive remaining wall-clock budget")
    if not all(hasattr(os, name) for name in ("waitid", "WNOWAIT", "CLD_EXITED")):
        raise ValueError("Safe process-group cleanup is unavailable on this platform")
    directory = Path(directory).resolve(strict=True)
    relative = candidate_metadata.get("repository_subdirectory", ".") or "."
    if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("Candidate working directory must stay inside its checkout")
    cwd = (directory / relative).resolve(strict=True)
    if not cwd.is_relative_to(directory) or not cwd.is_dir():
        raise ValueError("Candidate working directory must stay inside its checkout")
    destination = Path(receipts_dir).expanduser()
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.is_symlink() or destination.stat().st_uid != os.getuid():
        raise ValueError("Verification receipts need a private owned directory")
    destination = destination.resolve(strict=True)
    if destination.is_relative_to(directory):
        raise ValueError("Verification receipts must be outside the candidate checkout")
    destination.chmod(0o700)
    manifest_hash = _sha(_json(checks).encode("utf-8"))
    contract = {"candidate": binding, "manifest_sha256": manifest_hash, "directory": str(directory),
                "working_directory": str(cwd)}
    receipt_id = "checks-" + _sha(_json(contract).encode("utf-8"))[:32]
    start_time, started = time.monotonic(), _now()
    lock_fd = os.open(destination / "lease.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return _envelope(binding, manifest_hash, receipt_id, started, [], status="uncertain",
                             reason="verification_process_still_holds_lease")
        intent_path, receipt_path = destination / "intent.json", destination / "receipt.json"
        if intent_path.exists() or require_existing:
            try:
                intent = _read(intent_path)
                if intent.get("contract") != contract:
                    raise ValueError("Verification receipt directory belongs to another contract")
                started = intent["started_at"]
                if not receipt_path.exists():
                    return _envelope(binding, manifest_hash, receipt_id, started, [], status="uncertain",
                                     reason="verification_intent_without_terminal_receipt")
                value = _read(receipt_path)
                receipt_hash = value.pop("receipt_sha256", None)
                if (receipt_hash != _sha(_json(value).encode("utf-8")) or value.get("candidate") != binding
                        or value.get("manifest_sha256") != manifest_hash or value.get("receipt_id") != receipt_id
                        or value.get("status") not in _STATES):
                    raise ValueError("Verification receipt integrity changed")
                for item in value["checks"]:
                    evidence = item.get("output")
                    if evidence:
                        if evidence["path"] != item["id"] + ".log":
                            raise ValueError("Verification log path changed")
                        log = destination / evidence["path"]
                        if (log.is_symlink() or log.stat().st_size != evidence["bytes"]
                                or log.stat().st_size > MAX_OUTPUT_BYTES
                                or _sha(log.read_bytes()) != evidence["sha256"]):
                            raise ValueError("Verification log integrity changed")
                if value["status"] == "passed":
                    _verify(directory, candidate_metadata, verify_candidate)
                value["receipt_sha256"] = receipt_hash
                return value
            except (ValueError, OSError, KeyError, TypeError):
                return _envelope(binding, manifest_hash, receipt_id, started, [], status="uncertain",
                                 reason="verification_evidence_or_candidate_changed")
        _verify(directory, candidate_metadata, verify_candidate)
        _write(intent_path, {"schema_version": 1, "contract": contract, "receipt_id": receipt_id,
                             "started_at": started, "checks": checks})
        results, used = [], 0
        deadline = start_time + (timeout_budget_seconds if timeout_budget_seconds is not None
                                 else sum(check["timeout_seconds"] for check in checks))
        stop_reason = None
        for check in checks:
            item = {key: check[key] for key in ("id", "kind", "required")}
            if stop_reason:
                item.update(status="skipped", returncode=None, reason=stop_reason, elapsed_seconds=0)
            elif cancel_requested is not None and cancel_requested():
                item.update(status="cancelled", returncode=None, reason="host_cancelled", elapsed_seconds=0)
                stop_reason = "previous_check_cancelled"
            elif check["mode"] != "execute":
                item.update(status="manual" if check["mode"] == "manual" else "skipped", returncode=None,
                            reason="host_manifest_" + check["mode"], elapsed_seconds=0)
            elif time.monotonic() >= deadline:
                item.update(status="timeout", returncode=None, reason="workflow_time_budget_exhausted", elapsed_seconds=0)
                stop_reason = "workflow_time_budget_exhausted"
            elif used >= MAX_OUTPUT_BYTES:
                item.update(status="skipped", returncode=None, reason="output_budget_exhausted", elapsed_seconds=0)
                stop_reason = "output_budget_exhausted"
            else:
                try:
                    _verify(directory, candidate_metadata, verify_candidate)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        item.update(status="timeout", returncode=None,
                                    reason="workflow_time_budget_exhausted", elapsed_seconds=0)
                    elif cancel_requested is not None and cancel_requested():
                        item.update(status="cancelled", returncode=None, reason="host_cancelled", elapsed_seconds=0)
                    else:
                        item.update(_execute(check, cwd, destination / (check["id"] + ".log"),
                                             min(check["timeout_seconds"], remaining),
                                             MAX_OUTPUT_BYTES - used, cancel_requested, lock_fd, deadline=deadline))
                        used += item["output"]["bytes"]
                        _verify(directory, candidate_metadata, verify_candidate)
                except (ValueError, OSError) as error:
                    item.update(status="uncertain", reason="candidate_or_execution_integrity:" + type(error).__name__,
                                returncode=item.get("returncode"), elapsed_seconds=item.get("elapsed_seconds", 0))
                if item["status"] in {"uncertain", "cancelled", "timeout"}:
                    stop_reason = "previous_check_" + item["status"]
            results.append(item)
        receipt = _envelope(binding, manifest_hash, receipt_id, started, results)
        receipt["elapsed_seconds"] = round(time.monotonic() - start_time, 6)
        receipt["receipt_sha256"] = _sha(_json(receipt).encode("utf-8"))
        _write(receipt_path, receipt)
        return receipt
    finally:
        # Descendants inherit the flock file description. Close only, never
        # explicitly unlock: a surviving child must prevent another runner.
        os.close(lock_fd)
