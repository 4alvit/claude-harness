"""One optional fresh retry of a frozen, locally closed read-only task."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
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
import worker_config
from nofollow import open_directory_component

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = tuple("mcp__evidence__" + name for name in ("evidence_index", "evidence_read", "evidence_search"))
REPORT = "mcp__reporting__report_result"
MAX_SOURCE_BYTES = 64 * 1024 * 1024
CLEANUP_RESERVE_SECONDS = 15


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
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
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
    paths = [root / "CLAUDE.md", root / f"mcp.{profile}.json", root / "bin/harness", root / "bin/fcc-harness-client",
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


def eligible(result, status, activity, *, report_exists=False, tool_names=()):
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
    if (result.get("status") != "timeout" or status.get("status") != "timeout"
            or not isinstance(liveness, dict) or liveness.get("timeout_reason") not in
            {"first_output_timeout", "output_idle_timeout"}):
        return False, "not_a_liveness_timeout"
    if not isinstance(cleanup, dict) or cleanup.get("owned_group_stopped") is not True:
        return False, "worker_group_closure_unverified"
    if activity.get("sealed") is not True or activity.get("all_closed") is not True:
        return False, "local_stream_closure_unverified"
    if any(name not in {*EVIDENCE, REPORT} for name in tool_names):
        return False, "unexpected_tool"
    return True, "eligible_read_only_retry"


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
    p.add_argument("--first-output-timeout", type=run_liveness.duration, required=True)
    p.add_argument("--idle-output-timeout", type=run_liveness.duration, required=True)
    p.add_argument("--max-turns", type=positive, default=20, help="Conserved total, split between attempts")
    p.add_argument("--max-retries", type=int, choices=(0, 1), default=0)
    p.add_argument("--max-dispatches", type=positive, default=20)
    p.add_argument("--max-tool-calls", type=positive, default=20)
    p.add_argument("--max-tool-output-bytes", type=positive, default=65536)
    p.add_argument("--backoff", type=run_liveness.duration, default=2)
    p.add_argument("--retry-id", help="New immutable controller identity; existing state is never resumed")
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
    per_attempt_turns = args.max_turns // attempt_count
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
        max_tool_output_bytes=args.max_tool_output_bytes, root=root)
    binding_file = directory / "binding.json"
    write(binding_file, {"nonce": nonce, "controller_binding": binding})
    state = {"version": 1, "retry_id": identity, "state": "prepared", "deadline": deadline,
             "worker_deadline": worker_deadline, "cleanup_reserve_seconds": CLEANUP_RESERVE_SECONDS,
             "model": selection["fcc_model"], "lease": lease_binding,
             "capacity": {"context_length": lease["context_length"],
                          "max_completion_tokens": lease["max_completion_tokens"]},
             "workdir": str(workdir),
             "source": source, "runtime": runtime, "task_sha256": hashlib.sha256(raw).hexdigest(),
             "tools": selected, "max_retries": args.max_retries, "max_turns": args.max_turns,
             "turns_reserved_per_attempt": per_attempt_turns, "attempts": [],
             "remote_completion_verified": False, "independently_accepted": False}
    write(directory / "controller.json", state)
    current = None
    previous_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        for index in range(attempt_count):
            if remaining_worker() <= 0:
                state.update(state="deadline", stop_reason="total_deadline")
                break
            if source_snapshot(workdir) != source or runtime_snapshot(root, args.profile) != runtime or read_bytes(task, 1_000_000) != raw:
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
            run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
            record = {"run_id": run_id, "parent_run_id": state["attempts"][-1]["run_id"] if index else None,
                      "state": "reserved", "turns_reserved": per_attempt_turns}
            state["attempts"].append(record)
            state["state"] = "running"
            write(directory / "controller.json", state)  # uncertain launch is never replayed
            remaining = remaining_worker()
            if remaining <= 0:
                state.update(state="deadline", stop_reason="total_deadline")
                break
            child_deadline = min(worker_deadline, time.time() + remaining)
            command = [sys.executable, str(root / "bin/harness"), "run", "--backend", "fcc",
                       "--run-id", run_id, "--profile", args.profile, "--model", selection["fcc_model"],
                       "--workdir", str(workdir), "--task-file", str(task), "--timeout", str(remaining),
                       "--deadline", str(child_deadline), "--max-turns", str(per_attempt_turns),
                       "--proxy-port", str(args.proxy_port), "--first-output-timeout", str(args.first_output_timeout),
                       "--idle-output-timeout", str(args.idle_output_timeout),
                       "--liveness-binding-file", str(binding_file)]
            command += ["--report-only"] if args.report_only else ["--only-tools", ",".join(selected)]
            write(directory / f"attempt-{index + 1}-command.json", {"argv": command})
            with (directory / f"attempt-{index + 1}.log").open("wb") as log:
                current = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True, env=child_environment)
                record.update(state="started", launcher_pid=current.pid)
                write(directory / "controller.json", state)
                try:
                    current.wait(timeout=max(0.1, min(deadline - time.time(),
                                                      monotonic_deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    current.terminate()
                    current.wait(timeout=8)
                    raise ValueError("Controller deadline reached before verified runner closure")
            record.update(state="finished", returncode=current.returncode)
            current = None
            run = root / ".runs" / run_id
            result, status = read(run / "result.json"), read(run / "status.json")
            if status.get("run_id") != run_id or result.get("run_id") != run_id:
                raise ValueError("Retained run identity differs")
            if (status.get("model") != selection["fcc_model"] or result.get("model") != selection["fcc_model"]
                    or status.get("status") != result.get("status")):
                raise ValueError("Retained run model or status differs")
            activity = liveness_store.snapshot(run_id, nonce, root=root)
            permitted, reason = eligible(result, status, activity,
                report_exists=(run / "worker-report.json").exists(),
                tool_names=transcript_tools(run / "stdout.jsonl"))
            record.update(status=result["status"], retry_eligible=permitted, retry_reason=reason,
                          local_streams_closed=activity["all_closed"],
                          receipt_hashes={name: digest_file(run / name)[0] for name in
                                         ("result.json", "status.json", "stdout.jsonl")})
            state["budget"] = liveness_store.budget_snapshot(binding, root=root)
            write(directory / "controller.json", state)
            if result["status"] == "completed":
                state.update(state="completed", stop_reason="runner_completed_not_independent_acceptance")
                break
            if not permitted or index + 1 == attempt_count:
                state.update(state="stopped", stop_reason=reason if not permitted else "retry_limit")
                break
            delay = args.backoff + random.SystemRandom().uniform(0, min(1, args.backoff / 2))
            if delay >= remaining_worker():
                state.update(state="deadline", stop_reason="backoff_exceeds_total_deadline")
                break
            record["backoff_seconds"] = delay
            write(directory / "controller.json", state)
            time.sleep(delay)
    except (KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError) as error:
        if current is not None and current.poll() is None:
            current.terminate()
            try:
                current.wait(timeout=8)
            except subprocess.TimeoutExpired:
                # Keep uncertain evidence: never launch another child.
                pass
        state.update(state="uncertain", stop_reason=type(error).__name__)
        write(directory / "controller.json", state)
        raise
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        write(directory / "controller.json", state)
    print(json.dumps({"retry_id": identity, "state": state["state"], "attempts": state["attempts"],
                      "path": str(directory), "independently_accepted": False}))
    return 0 if state["state"] == "completed" else 2
