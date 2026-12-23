"""Bounded fresh retries of a frozen, locally closed read-only task."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid

import liveness_store
import model_policy
import run_liveness
import report_completion
import report_recovery
import worker_config
import worker_instructions
from nofollow import open_directory_component

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = tuple("mcp__evidence__" + name for name in ("evidence_index", "evidence_read", "evidence_search"))
REPORT = "mcp__reporting__report_result"
MAX_SOURCE_BYTES = 64 * 1024 * 1024
CLEANUP_RESERVE_SECONDS = 15
RUNNER_CLEANUP_SECONDS = 12
STREAM_RECONCILIATION_SECONDS = 3


def write(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.chmod(0o600)
    temporary.replace(path)


def read(path, limit=4 * 1024 * 1024):
    value = json.loads(read_bytes(path, limit))
    if not isinstance(value, dict):
        raise ValueError("Retained retry record must be an object")
    return value


def read_bytes(path, limit):
    # The path is the retained run directory the harness itself owns, or the operator's --task-file; it is
    # opened O_NOFOLLOW and must be a regular file.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:  # NOSONAR
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Retry input must be a regular file")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Retained retry evidence exceeds its bound")
    return raw


def digest_file(path, limit=MAX_SOURCE_BYTES):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError("Retry inputs must be bounded regular files")
        value = hashlib.sha256()
        size = 0
        while chunk := stream.read(65536):
            size += len(chunk)
            if size > limit:
                raise ValueError("Retry input exceeds its byte bound")
            value.update(chunk)
        after = os.fstat(stream.fileno())
        if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("Retry input changed during inspection")
    return value.hexdigest(), size


def source_snapshot(workdir):
    """Freeze every regular file in the selected root; do not follow symlinks."""
    files, total = {}, 0
    for directory, names, leaves in os.walk(workdir, followlinks=False):
        for name in names:
            if (Path(directory) / name).is_symlink():
                raise ValueError("Retry source directories must not be symlinks")
        for name in leaves:
            path = Path(directory) / name
            relative = path.relative_to(workdir)
            fd = open_directory_component("/")
            try:
                for part in (*workdir.parts[1:], *relative.parts[:-1]):
                    child = open_directory_component(part, dir_fd=fd)
                    os.close(fd)
                    fd = child
                leaf = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(leaf, "rb") as stream:
                    before = os.fstat(stream.fileno())
                    if not stat.S_ISREG(before.st_mode):
                        raise ValueError("Retry source contains a non-regular file")
                    value, size = hashlib.sha256(), 0
                    while chunk := stream.read(65536):
                        size += len(chunk)
                        if total + size > MAX_SOURCE_BYTES:
                            raise ValueError("Retry source exceeds its byte limit")
                        value.update(chunk)
                    after = os.fstat(stream.fileno())
                    if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                            after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                        raise ValueError("Retry source changed during inspection")
                    digest = value.hexdigest()
            finally:
                os.close(fd)
            total += size
            files[str(path.relative_to(workdir))] = digest
            if len(files) > 10000:
                raise ValueError("Retry source exceeds 10000 files")
    return files


def runtime_snapshot(root, profile):
    """Pin actual reviewed servers and launch inputs, not only tool labels."""
    fcc_command = os.environ.get("FCC_PYTHON", str(Path.home() / ".local/share/uv/tools/free-claude-code/bin/python"))
    fcc_python = Path(fcc_command).resolve()
    config = worker_config.load(root / f"mcp.{profile}.json", ["evidence"] if profile == "evidence" else [])
    paths = [root / worker_instructions.contract_name(root), root / f"mcp.{profile}.json", root / "bin/harness", root / "bin/fcc-harness-client",
             root / "reporting/reporting-mcp"]
    if profile == "evidence":
        server = config["mcpServers"]["evidence"]
        expected = root / "evidence/evidence_mcp.py"
        if (set(server) - {"command", "args", "type"} or server.get("args") != [str(expected), "mcp"]
                or Path(server["command"]).resolve() != fcc_python):
            raise ValueError("Retry requires the reviewed evidence entry point and FCC Python interpreter")
        paths.append(Path(server["command"]).resolve())
    for name in ("lib", "evidence", "reporting", "instructions"):
        folder = root / name
        if folder.exists():
            paths.extend(p for p in folder.rglob("*") if p.is_file() and p.suffix in {".py", ".md", ".sh"})
    paths.append(fcc_python)
    paths.append(Path(sys.executable).resolve())
    client = shutil.which("claude")
    if client is None:
        raise ValueError("Retry requires the installed Claude executable")
    paths.append(Path(client).resolve())
    # Inspect the installed distribution without importing credentials/settings.
    probe = subprocess.run([fcc_command,
        "-I", "-c", "import importlib.util; print(importlib.util.find_spec('free_claude_code').origin)"],
        capture_output=True, text=True, timeout=5, check=True)
    package = Path(probe.stdout.strip()).resolve().parent
    if package.name != "free_claude_code":
        raise ValueError("Cannot identify the installed FCC package")
    paths.extend(package.rglob("*.py"))
    return {str(p): digest_file(p, limit=512 * 1024 * 1024)[0] for p in sorted(set(paths))}


def eligible(result, status, activity, *, report_exists=False, tool_names=(), allow_wall_clock=False):
    """Uncertain closure, accepted output or any unknown tool forbids replay."""
    if report_exists or result.get("worker_report") is not None:
        return False, "report_already_present"
    for record in (result, status):
        if record.get("report_error") is not None:
            return False, "invalid_report_or_evidence"
        verification = record.get("evidence_verification")
        if verification is not None and (
                not isinstance(verification, dict)
                or verification.get("status") not in {"verified", "unavailable"}
                or verification.get("schema_version") != 1
                or type(verification.get("claims_verified")) is not bool
                or verification.get("narrative_verified") is not False
                or verification.get("independently_accepted") is not False
                or not isinstance(verification.get("sessions"), list)
                or not isinstance(verification.get("sources"), list)):
            return False, "invalid_report_or_evidence"
    liveness, cleanup = result.get("liveness"), result.get("cleanup")
    if isinstance(cleanup, dict) and cleanup.get("cleanup_complete", True) is not True:
        return False, "worker_group_closure_unverified"
    timeout_reasons = {"first_output_timeout", "output_idle_timeout"}
    if allow_wall_clock:
        timeout_reasons.add("wall_clock")
    if (result.get("status") != "timeout" or status.get("status") != "timeout"
            or not isinstance(liveness, dict) or liveness.get("timeout_reason") not in timeout_reasons):
        return False, "not_a_liveness_timeout"
    if not isinstance(cleanup, dict) or cleanup.get("owned_group_stopped") is not True:
        return False, "worker_group_closure_unverified"
    if any(name not in {*EVIDENCE, REPORT} for name in tool_names):
        return False, "unexpected_tool"
    if activity.get("sealed") is not True or activity.get("all_closed") is not True:
        return False, "local_stream_closure_unverified"
    return True, "eligible_read_only_retry"


def reconcile_stream_closure(run_id, nonce, result, status, activity, *, remaining,
                             report_exists=False, tool_names=(), allow_wall_clock=False,
                             on_wait=None, root=ROOT):
    """Allow the separate proxy to publish a late close acknowledgement.

    Only a sealed, otherwise retry-eligible attempt can wait. Terminal stream
    receipts are immutable: a close failure is final, never something to poll
    away. Historical runner receipts are not rewritten by reconciliation.
    """
    _, reason = eligible(result, status, activity, report_exists=report_exists,
                         tool_names=tool_names, allow_wall_clock=allow_wall_clock)
    if reason != "local_stream_closure_unverified" or activity.get("sealed") is not True:
        return activity, None
    started = time.monotonic()
    limit = min(STREAM_RECONCILIATION_SECONDS, max(0, remaining()))
    initial_sequence = activity.get("sequence")
    waiting = False
    while not activity["all_closed"]:
        rows = activity.get("requests", [])
        if (not rows or any(row.get("close_error") is True
                          or row.get("terminal") is True and row.get("local_stream_closed") is not True
                          for row in rows)):
            break
        delay = min(limit - (time.monotonic() - started), remaining(), 0.05)
        if delay <= 0 or (root / ".runs" / run_id / "worker-report.json").exists():
            break
        if not waiting:
            waiting = True
            if on_wait is not None:
                on_wait()
        time.sleep(delay)
        read_budget = min(1, limit - (time.monotonic() - started), remaining())
        if read_budget <= 0:
            break
        activity = liveness_store.snapshot(run_id, nonce, root=root, lock_timeout=read_budget)
        if activity.get("sealed") is not True:
            break
    receipt = {"waited_seconds": time.monotonic() - started, "limit_seconds": limit,
               "initial_sequence": initial_sequence, "final_sequence": activity.get("sequence"),
               "all_closed": activity.get("all_closed") is True,
               "activity_sha256": hashlib.sha256(json.dumps(activity, sort_keys=True,
                                                             allow_nan=False).encode()).hexdigest()}
    return activity, receipt


def observed_attempt_timeout(status, record, *, remaining):
    """Require a real capped worker timeout, never merely a caller's retry flag.

    The controller's monotonic elapsed time corroborates the retained runner
    receipt. A timeout at the shared deadline has no fresh-attempt authority.
    """
    worker_timeout = status.get("worker_timeout_seconds")
    liveness = status.get("liveness")
    return (record.get("deadline_kind") == "attempt" and remaining > 0
            and record.get("returncode") == 124 and status.get("exit_code") == 124
            and isinstance(liveness, dict) and liveness.get("timeout_reason") == "wall_clock"
            and status.get("timeout_seconds") == record.get("timeout_seconds")
            and status.get("dispatch_deadline") == record.get("deadline")
            and type(worker_timeout) in (int, float) and math.isfinite(worker_timeout)
            and 0 < worker_timeout <= record["timeout_seconds"]
            and record.get("elapsed_seconds", 0) >= record["timeout_seconds"] - 0.05)


def exhausted_budget(budget):
    """Do not launch a fresh worker when its shared admission is exhausted."""
    for name in ("dispatches", "tool_calls", "tool_output_bytes"):
        if budget["used"][name] >= budget["limits"][name]:
            return name
    return None


def transcript_tools(path):
    names = []
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Retry transcript must be a regular file")
        total = 0
        while line := stream.readline(2 * 1024 * 1024 + 1):
            total += len(line)
            if total > 16 * 1024 * 1024 or len(line) > 2 * 1024 * 1024:
                raise ValueError("Retry transcript exceeds its bound")
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError("Invalid retained transcript event")
            message = event.get("message", {})
            if not isinstance(message, dict):
                continue
            for block in message.get("content", []) if isinstance(message.get("content"), list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    names.append(block.get("name"))
    return names


def positive(value):
    parsed = int(value)
    if not 1 <= parsed <= 100000000:
        raise argparse.ArgumentTypeError("value must be a positive bounded integer")
    return parsed


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--task-file", type=Path, required=True)
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--model", required=True, help="Explicit active temporary route; no fallback")
    p.add_argument("--profile", choices=("evidence", "workspace"), default="evidence")
    p.add_argument("--report-only", action="store_true")
    p.add_argument("--only-tools", default=",".join(EVIDENCE))
    p.add_argument("--proxy-port", type=int, default=18082)
    p.add_argument("--timeout", type=run_liveness.duration, default=1200)
    p.add_argument("--attempt-timeout", type=run_liveness.duration,
                   help="Optional cap per attempt within the conserved total deadline")
    p.add_argument("--first-output-timeout", type=run_liveness.duration, required=True)
    p.add_argument("--idle-output-timeout", type=run_liveness.duration, required=True)
    p.add_argument("--max-turns", type=positive, default=20, help="Conserved total, split between attempts")
    p.add_argument("--max-retries", type=int, choices=range(4), default=0)
    p.add_argument("--max-dispatches", type=positive, default=20)
    p.add_argument("--max-tool-calls", type=positive, default=20)
    p.add_argument("--max-tool-output-bytes", type=positive, default=65536)
    p.add_argument("--backoff", type=run_liveness.duration, default=2)
    p.add_argument("--retry-id", help="New immutable controller identity; existing state is never resumed")
    p.add_argument("--report-reserve-timeout", type=run_liveness.duration,
                   help="Reserve seconds and one separate zero-tool completion stage; at most two task retries")
    p.add_argument("--report-context-bytes", type=positive, default=65536,
                   help="Bound the entire frozen completion prompt in UTF-8 bytes")
    return p


def main(argv=None, *, root=ROOT):
    args = parser().parse_args(argv)
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        raise ValueError("Delegated workers cannot start retry controllers")
    started = time.time()
    deadline = started + args.timeout
    monotonic_deadline = time.monotonic() + args.timeout
    if args.backoff > 30 or not 1024 <= args.proxy_port <= 65535:
        raise ValueError("Backoff must be at most30 seconds and proxy port must be valid")
    selected = tuple(args.only_tools.split(","))
    if args.report_only:
        if args.profile != "workspace" or args.only_tools != ",".join(EVIDENCE):
            raise ValueError("Report-only retry requires workspace and no task-tool overrides")
        selected = ()
    elif args.profile != "evidence" or not selected or len(set(selected)) != len(selected) or any(x not in EVIDENCE for x in selected):
        raise ValueError("Retry permits only the exact rooted evidence tools")
    attempt_count = args.max_retries + 1
    completion_enabled = args.report_reserve_timeout is not None
    if completion_enabled and (args.report_only or args.profile != "evidence" or args.max_retries > 2
            or args.report_reserve_timeout < 1
            or args.timeout <= args.report_reserve_timeout + CLEANUP_RESERVE_SECONDS + 1
            or args.max_dispatches <= report_completion.REPORT_DISPATCHES
            or not 4096 <= args.report_context_bytes <= report_completion.MAX_CONTEXT_BYTES):
        raise ValueError("Completion reserve needs evidence tasks, at most two retries, and remaining time/context/dispatch budget")
    per_attempt_turns = (args.max_turns - (report_completion.REPORT_TURNS if completion_enabled else 0)) // attempt_count
    if not 1 <= per_attempt_turns <= (3 if args.report_only else 100):
        raise ValueError("Invalid conserved per-attempt turn budget")
    workdir = args.workdir.resolve(strict=True)
    if workdir == root or root.is_relative_to(workdir):
        raise ValueError("Retry source must exclude the harness and its mutable run state")
    source = source_snapshot(workdir)
    runtime = runtime_snapshot(root, args.profile)
    child_environment = dict(os.environ)
    child_environment["FCC_PYTHON"] = os.environ.get("FCC_PYTHON", str(
        Path.home() / ".local/share/uv/tools/free-claude-code/bin/python"))
    child_environment["HARNESS_REPORTING_PYTHON"] = child_environment["FCC_PYTHON"]
    child_environment.pop("PYTHONPATH", None)
    child_environment.pop("PYTHONHOME", None)
    raw = read_bytes(args.task_file, 1_000_000)
    if not raw.strip() or len(raw) > 1_000_000:
        raise ValueError("Task must contain at most1MB of nonempty UTF-8 text")
    raw.decode("utf-8")
    selection = model_policy.select_model(args.model, profile=args.profile)
    lease_binding = selection.get("temporary_runtime")
    if not lease_binding:
        raise ValueError("Automatic retry currently requires an owned temporary route")
    lease = model_policy.temporary.verify_binding(lease_binding)
    deadline = min(deadline, model_policy.temporary._timestamp(lease_binding["effective_cutoff"]))
    monotonic_deadline = min(monotonic_deadline, time.monotonic() + max(0, deadline - time.time()))
    worker_deadline = deadline - CLEANUP_RESERVE_SECONDS
    def remaining_worker():
        return min(worker_deadline - time.time(),
                   monotonic_deadline - time.monotonic() - CLEANUP_RESERVE_SECONDS)
    def remaining_task():
        return remaining_worker() - (args.report_reserve_timeout or 0)
    identity = args.retry_id or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", identity):
        raise ValueError("Invalid retry identity")
    directory = root / ".state/retries" / identity
    directory.mkdir(parents=True, mode=0o700)
    directory.chmod(0o700)
    task = directory / "task.md"
    task.write_bytes(raw)
    task.chmod(0o600)
    nonce = uuid.uuid4().hex
    binding = liveness_store.prepare_lineage(identity, nonce, selection["fcc_model"],
        max_dispatches=args.max_dispatches, input_tokens=lease["context_length"],
        output_tokens=lease["max_completion_tokens"], max_tool_calls=args.max_tool_calls,
        max_tool_output_bytes=args.max_tool_output_bytes, root=root, completion_reserve=completion_enabled)
    binding_file = directory / "binding.json"
    write(binding_file, {"nonce": nonce, "controller_binding": binding})
    state = {"version": 1, "retry_id": identity, "state": "prepared", "phase": "prepared", "deadline": deadline,
             "started_at": started, "updated_at": time.time(), "controller_pid": os.getpid(),
             "total_timeout_seconds": args.timeout, "attempt_timeout_seconds": args.attempt_timeout,
             "backoff_seconds": None, "next_retry_at": None, "last_timeout_reason": None,
             "worker_deadline": worker_deadline, "cleanup_reserve_seconds": CLEANUP_RESERVE_SECONDS,
             "model": selection["fcc_model"], "lease": lease_binding,
             "capacity": {"context_length": lease["context_length"],
                          "max_completion_tokens": lease["max_completion_tokens"]},
             "workdir": str(workdir),
             "source": source, "runtime": runtime, "task_sha256": hashlib.sha256(raw).hexdigest(),
             "tools": selected, "max_retries": args.max_retries, "max_turns": args.max_turns,
             "turns_reserved_per_attempt": per_attempt_turns, "attempts": [],
             "report_reserve_seconds": args.report_reserve_timeout,
             "report_context_limit_bytes": args.report_context_bytes if completion_enabled else None,
             "remote_completion_verified": False, "independently_accepted": False}
    def persist():
        state.update(phase=state["state"], updated_at=time.time())
        write(directory / "controller.json", state)

    persist()
    current = None
    previous_term = signal.getsignal(signal.SIGTERM)
    previous_int = None
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        for index in range(attempt_count):
            if remaining_task() < 0.1:
                state.update(state="deadline", stop_reason="total_deadline")
                break
            if source_snapshot(workdir) != source or runtime_snapshot(root, args.profile) != runtime or read_bytes(task, 1_000_000) != raw:
                state["stop_reason"] = "frozen_inputs_changed"
                raise ValueError("Frozen retry inputs changed")
            model_policy.temporary.verify_binding(lease_binding)
            if index:
                previous = root / ".runs" / state["attempts"][-1]["run_id"]
                if ((previous / "worker-report.json").exists()
                        or read(previous / "result.json").get("worker_report") is not None
                        or not liveness_store.snapshot(previous.name, nonce, root=root)["all_closed"]
                        or any(digest_file(previous / name)[0] != digest for name, digest in
                               state["attempts"][-1]["receipt_hashes"].items())):
                    state.update(state="stopped", stop_reason="prior_attempt_changed_during_backoff")
                    break
            state["budget"] = liveness_store.budget_snapshot(binding, root=root)
            exhausted = exhausted_budget(state["budget"])
            if exhausted:
                state.update(state="stopped", stop_reason="shared_budget_exhausted:" + exhausted)
                break
            run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
            record = {"run_id": run_id, "parent_run_id": state["attempts"][-1]["run_id"] if index else None,
                      "attempt_number": index + 1, "state": "reserved", "turns_reserved": per_attempt_turns}
            state["attempts"].append(record)
            state.update(state="running", backoff_seconds=None, next_retry_at=None)
            persist()  # uncertain launch is never replayed
            remaining = remaining_task()
            if remaining < 0.1:
                state.update(state="deadline", stop_reason="total_deadline")
                break
            attempt_timeout = min(remaining, args.attempt_timeout or remaining)
            child_deadline = min(worker_deadline, time.time() + attempt_timeout)
            record.update(timeout_seconds=attempt_timeout, deadline=child_deadline,
                          deadline_kind="attempt" if args.attempt_timeout is not None
                          and args.attempt_timeout < remaining and child_deadline < worker_deadline else "total")
            command = [sys.executable, str(root / "bin/harness"), "run", "--backend", "fcc",
                       "--run-id", run_id, "--profile", args.profile, "--model", selection["fcc_model"],
                       "--workdir", str(workdir), "--task-file", str(task), "--timeout", str(attempt_timeout),
                       "--deadline", str(child_deadline), "--max-turns", str(per_attempt_turns),
                       "--proxy-port", str(args.proxy_port), "--first-output-timeout", str(args.first_output_timeout),
                       "--idle-output-timeout", str(args.idle_output_timeout),
                       "--liveness-binding-file", str(binding_file)]
            command += ["--report-only"] if args.report_only else ["--only-tools", ",".join(selected)]
            write(directory / f"attempt-{index + 1}-command.json", {"argv": command})
            with (directory / f"attempt-{index + 1}.log").open("wb") as log:
                attempt_started = time.monotonic()
                record["started_at"] = time.time()
                persist()
                # command is built from this launcher's own flags (a Path, ints and reviewed literals) and run
                # as an argv list with no shell.
                current = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,  # NOSONAR
                                           start_new_session=True, env=child_environment)
                record.update(state="started", launcher_pid=current.pid)
                persist()
                try:
                    current.wait(timeout=max(0.1, min(deadline - time.time() - RUNNER_CLEANUP_SECONDS,
                        monotonic_deadline - time.monotonic() - RUNNER_CLEANUP_SECONDS,
                        attempt_timeout + RUNNER_CLEANUP_SECONDS)))
                except subprocess.TimeoutExpired:
                    state["stop_reason"] = "runner_closure_deadline"
                    raise ValueError("Controller deadline reached before verified runner closure")
            record.update(state="finished", returncode=current.returncode, finished_at=time.time(),
                          elapsed_seconds=time.monotonic() - attempt_started)
            current = None
            run = root / ".runs" / run_id
            result, status = read(run / "result.json"), read(run / "status.json")
            if status.get("run_id") != run_id or result.get("run_id") != run_id:
                raise ValueError("Retained run identity differs")
            if (not isinstance(result.get("status"), str)
                    or status.get("model") != selection["fcc_model"] or result.get("model") != selection["fcc_model"]
                    or status.get("status") != result.get("status")):
                raise ValueError("Retained run model or status differs")
            activity = liveness_store.snapshot(run_id, nonce, root=root)
            wall_clock_observed = observed_attempt_timeout(status, record, remaining=remaining_worker())
            tool_names = transcript_tools(run / "stdout.jsonl")
            receipt_hashes = {name: digest_file(run / name)[0] for name in
                              ("result.json", "status.json", "stdout.jsonl")}
            if index + 1 < attempt_count or completion_enabled:
                def waiting_for_stream():
                    state["state"] = "closing"
                    record["state"] = "closing"
                    persist()
                activity, reconciliation = reconcile_stream_closure(
                    run_id, nonce, result, status, activity, remaining=remaining_worker,
                    report_exists=(run / "worker-report.json").exists(), tool_names=tool_names,
                    allow_wall_clock=wall_clock_observed, on_wait=waiting_for_stream, root=root)
                if reconciliation is not None:
                    record["closure_reconciliation"] = reconciliation
                    if any(digest_file(run / name)[0] != digest for name, digest in receipt_hashes.items()):
                        state["stop_reason"] = "attempt_receipts_changed"
                        raise ValueError("Runner receipts changed during stream closure reconciliation")
                state["state"], record["state"] = "running", "finished"
            permitted, reason = eligible(result, status, activity,
                report_exists=(run / "worker-report.json").exists(),
                tool_names=tool_names, allow_wall_clock=wall_clock_observed)
            timeout_reason = (result["liveness"].get("timeout_reason")
                              if isinstance(result.get("liveness"), dict) else None)
            if timeout_reason == "wall_clock" and not wall_clock_observed and reason == "not_a_liveness_timeout":
                reason = "total_deadline" if record["deadline_kind"] == "total" or remaining_worker() <= 0 else "attempt_timeout_unverified"
            if timeout_reason:
                state["last_timeout_reason"] = timeout_reason
            record.update(status=result["status"], retry_eligible=permitted, retry_reason=reason,
                          timeout_reason=timeout_reason, attempt_timeout_verified=wall_clock_observed,
                          local_streams_closed=activity["all_closed"],
                          receipt_hashes=receipt_hashes)
            state["budget"] = liveness_store.budget_snapshot(binding, root=root)
            persist()
            if result["status"] == "completed":
                state.update(state="completed", stop_reason="runner_completed_not_independent_acceptance")
                break
            if completion_enabled and result["status"] in {"timeout", "invalid_output", "failed"}:
                # A source-read attempt may finish its report without repeating
                # any task action. Invalid/missing receipts cannot enter this stage.
                completion_dir = directory / "completion"
                prepared = None
                try:
                    if (source_snapshot(workdir) != source or runtime_snapshot(root, args.profile) != runtime
                            or read_bytes(task, 1_000_000) != raw):
                        raise ValueError("Frozen completion inputs changed")
                    prepared = report_completion.prepare(root, run_id, nonce, completion_dir,
                                                         context_bytes=args.report_context_bytes)
                except (OSError, ValueError) as error:
                    state["completion"] = {"state": "unavailable", "reason": report_completion.unavailable_reason(error)}
                    persist()
                if prepared is not None:
                    timeout = min(args.report_reserve_timeout, remaining_worker())
                    if timeout < 1:
                        state.update(state="deadline", stop_reason="completion_deadline")
                        break
                    model_policy.temporary.verify_binding(lease_binding)
                    report_completion.recheck(root, nonce, completion_dir, prepared)
                    timeout = min(args.report_reserve_timeout, remaining_worker())
                    if timeout < 1:
                        state.update(state="deadline", stop_reason="completion_deadline")
                        break
                    completion_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
                    completion_deadline = min(worker_deadline, time.time() + timeout)
                    intent = {**prepared, "run_id": completion_id, "source_run_id": run_id,
                              "model": selection["fcc_model"], "deadline": completion_deadline,
                              "timeout_seconds": timeout, "max_turns": report_completion.REPORT_TURNS,
                              "max_dispatches": report_completion.REPORT_DISPATCHES}
                    # Exclusive durable intent precedes both slot claim and launch.
                    report_completion.report_recovery._write(completion_dir / "intent.json",
                                                              report_completion.canonical(intent))
                    liveness_store.claim_completion(binding, completion_id, root=root)
                    completion_record = {"run_id": completion_id, "parent_run_id": run_id,
                                         "kind": "report_completion", "state": "reserved",
                                         "attempt_number": len(state["attempts"]) + 1,
                                         "timeout_seconds": timeout, "deadline": completion_deadline,
                                         "turns_reserved": report_completion.REPORT_TURNS}
                    state["attempts"].append(completion_record)
                    state.update(state="reporting", completion={**intent, "state": "reserved"})
                    persist()
                    command = [sys.executable, str(root / "bin/harness"), "run", "--backend", "fcc",
                               "--report-only", "--profile", "evidence", "--run-id", completion_id,
                               "--model", selection["fcc_model"], "--workdir", str(completion_dir),
                               "--task-file", str(completion_dir / "task.md"), "--timeout", str(timeout),
                               "--deadline", str(completion_deadline), "--max-turns", str(report_completion.REPORT_TURNS),
                               "--proxy-port", str(args.proxy_port), "--first-output-timeout", str(min(timeout, args.first_output_timeout)),
                               "--idle-output-timeout", str(min(timeout, args.idle_output_timeout)),
                               "--liveness-binding-file", str(binding_file)]
                    write(completion_dir / "command.json", {"argv": command})
                    with (completion_dir / "launcher.log").open("xb") as log:
                        current = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,  # NOSONAR
                                                   start_new_session=True, env=child_environment)
                        completion_record.update(state="started", started_at=time.time(), launcher_pid=current.pid)
                        state["completion"]["state"] = "running"
                        persist()
                        try:
                            # Preserve the same cooperative drain window as a
                            # primary attempt, even on a tight total budget.
                            current.wait(timeout=max(0.1, min(deadline - time.time() - RUNNER_CLEANUP_SECONDS,
                                monotonic_deadline - time.monotonic() - RUNNER_CLEANUP_SECONDS,
                                timeout + RUNNER_CLEANUP_SECONDS)))
                        except subprocess.TimeoutExpired:
                            state["stop_reason"] = "completion_runner_closure_deadline"
                            raise ValueError("Completion runner exceeded its reserved closure deadline")
                    completion_record.update(state="finished", returncode=current.returncode, finished_at=time.time())
                    current = None
                    state["stop_reason"] = "completion_finalization_unverified"
                    receipt = report_completion.record(root, nonce, completion_dir, prepared, completion_id)
                    state["completion"].update(state="finished", receipt=receipt)
                    state["budget"] = liveness_store.budget_snapshot(binding, root=root)
                    state.update(state="reported" if receipt["report_completed"] and receipt["citation_verification"]["claims_verified"] else "stopped",
                                 stop_reason="report_synthesis_completed_original_failed" if receipt["report_completed"] and receipt["citation_verification"]["claims_verified"]
                                 else "completion_citations_invalid" if receipt["report_completed"] else "completion_failed")
                    persist()
                    break
            if not permitted or index + 1 == attempt_count:
                state.update(state="deadline" if reason == "total_deadline" else "stopped",
                             stop_reason=reason if not permitted else "retry_limit")
                break
            exhausted = exhausted_budget(state["budget"])
            if exhausted:
                state.update(state="stopped", stop_reason="shared_budget_exhausted:" + exhausted)
                break
            delay = min(30, args.backoff * (2 ** index) + random.SystemRandom().uniform(0, min(1, args.backoff / 2)))
            if delay >= remaining_task():
                state.update(state="deadline", stop_reason="backoff_exceeds_total_deadline")
                break
            record["backoff_seconds"] = delay
            state.update(state="backoff", backoff_seconds=delay, next_retry_at=time.time() + delay)
            persist()
            time.sleep(delay)
    except (KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError) as error:
        cancelled = isinstance(error, KeyboardInterrupt)
        # Repeated Ctrl-C/SIGTERM must not interrupt the only cleanup attempt.
        previous_int = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if cancelled:
            state.update(state="cancelling", stop_reason="cancellation_requested")
            persist()
        if current is not None and current.poll() is None:
            try:
                current.terminate()
                current.wait(timeout=max(0.01, min(RUNNER_CLEANUP_SECONDS,
                    deadline - time.time(), monotonic_deadline - time.monotonic())))
            except (OSError, subprocess.TimeoutExpired):
                # Keep uncertain evidence: never launch another child.
                pass
        closure_verified = not state["attempts"]
        try:
            if state["attempts"] and (current is None or current.poll() is not None):
                last = state["attempts"][-1]
                run = root / ".runs" / last["run_id"]
                terminal = read(run / "result.json")
                activity = liveness_store.snapshot(last["run_id"], nonce, root=root,
                    lock_timeout=max(0, min(1, deadline - time.time(), monotonic_deadline - time.monotonic())))
                closure_verified = (terminal.get("run_id") == last["run_id"]
                    and terminal.get("model") == selection["fcc_model"]
                    and isinstance(terminal.get("status"), str)
                    and terminal.get("status") in report_recovery.TERMINAL
                    and terminal.get("cleanup", {}).get("cleanup_complete", True) is True
                    and terminal.get("cleanup", {}).get("owned_group_stopped") is True
                    and activity["sealed"] is True and activity["all_closed"] is True)
                if closure_verified:
                    last.update(state="finished", status=terminal.get("status"),
                                finished_at=time.time(), local_streams_closed=True)
        except (OSError, ValueError, AttributeError):
            closure_verified = False
        if state["attempts"]:
            last = state["attempts"][-1]
            if not closure_verified:
                last.update(state="uncertain", local_closure_verified=False)
            if last.get("kind") == "report_completion":
                state["completion"].update(state="finished" if closure_verified else "uncertain",
                    local_closure_verified=closure_verified, finalized_at=time.time())
        state["budget_refreshed_after_cleanup"] = False
        if min(deadline - time.time(), monotonic_deadline - time.monotonic()) >= 1:
            try:
                state["budget"] = liveness_store.budget_snapshot(binding, root=root)
                state["budget_refreshed_after_cleanup"] = True
            except (OSError, ValueError):
                pass  # A stale counter cannot authorize another attempt.
        state.update(state="cancelled" if cancelled and closure_verified else "uncertain",
                     stop_reason=state.get("stop_reason", type(error).__name__),
                     local_closure_verified=closure_verified)
        persist()
        if not cancelled:
            raise
    finally:
        try:
            state.update(backoff_seconds=None, next_retry_at=None, finished_at=time.time())
            persist()
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            if previous_int is not None:
                signal.signal(signal.SIGINT, previous_int)
    print(json.dumps({"retry_id": identity, "state": state["state"], "attempts": state["attempts"],
                      "path": str(directory), "independently_accepted": False}))
    return 0 if state["state"] == "completed" else 130 if state["state"] == "cancelled" else 2
