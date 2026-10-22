"""Durable, bounded jobs for the single-owner local Workbench.

Provider argv/environment are trusted startup policy, never browser inputs.
Completion records an observed process result; ``accept`` is a separate host
attestation. A lost launch is uncertain and is never automatically replayed.
"""
from __future__ import annotations

import asyncio
import copy
from .config import native_auth_environment

from contextlib import closing
import errno
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import sqlite3
import threading
import time
import uuid


MAX_TASK_BYTES = 12_000
MAX_OUTPUT_BYTES = 256 * 1024
MAX_OUTSTANDING = 100
MAX_HISTORY = 500
# This is a display threshold, not a timeout or evidence that a job is stuck.
QUIET_OUTPUT_SECONDS = 30
# Cleanup may outlast the execution budget while a native macOS exit callback
# arrives. This grace only confirms termination after signals were attempted;
# it never grants the provider additional execution time or proves an exit.
TERMINATION_CONFIRMATION_SECONDS = 10
TERMINAL = frozenset({"completed", "failed", "timed_out", "cancelled", "uncertain", "accepted"})
DELIVERY_SUMMARIES = {
    "completed": "Background process completed; inspect its evidence before acceptance.",
    "failed": "Background job failed; inspect its evidence and any effects.",
    "timed_out": "Background job timed out; inspect its evidence and any effects.",
    "cancelled": "Background job was cancelled; inspect any effects already performed.",
    "uncertain": "Background job outcome is uncertain; inspect effects before further work.",
}
ENV_ALLOWLIST = ("PATH", "HOME", "USER", "LANG", "TMPDIR")
_QUOTA_CODES = frozenset({"quota_exhausted", "insufficient_quota", "resource_exhausted",
                          "rate_limit_exceeded", "rate_limit_error", "ratelimiterror",
                          "credits_exhausted", "usage_limit_reached"})
_QUOTA_MESSAGES = frozenset({"quota exhausted", "insufficient quota", "rate limit exceeded",
                             "quota exceeded", "usage limit exceeded", "resource exhausted", "rate limit reached",
                             "usage limit reached", "you have exceeded your quota",
                             "you have exhausted your quota"})
_FAILED_STATES = frozenset({"failed", "error", "blocked", "partial", "needs_input", "invalid_output",
                            "timeout", "timed_out", "cancelled", "interrupted", "busy"})


def _text(data: bytes | bytearray) -> str:
    # Invalid UTF-8 must not expand a bounded byte stream into unbounded output.
    return data.decode("utf-8", "replace").encode("utf-8")[:MAX_OUTPUT_BYTES].decode("utf-8", "ignore")


def _timestamp(value):
    """Keep observations finite even for incomplete or old durable rows."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def _elapsed(start, end):
    start, end = _timestamp(start), _timestamp(end)
    return None if start is None or end is None else round(max(0, end - start), 3)


def _guidance(row, code, blocking):
    """Project host state into navigation hints, never worker claims or commands."""
    phase, action = "unknown", "inspect_effects"
    status = row.get("status")
    if status == "queued":
        phase, action = "queued", "inspect_effects" if code == "workspace_uncertain" else "wait"
    elif status == "running":
        if code == "cancellation_pending":
            phase, action = "stopping", "wait"
        else:
            phase, action = "executing", "inspect_output" if code == "running_quiet" else "wait"
    elif status == "completed":
        phase, action = "review", "review_result"
    elif status == "accepted":
        if row.get("independently_accepted") is True and _timestamp(row.get("accepted_at")) is not None:
            phase, action = "finished", "none"
    elif status == "uncertain":
        phase, action = "inspection", "inspect_effects"
    elif status in {"failed", "timed_out"}:
        phase, action = "inspection", "review_failure"
        for timestamp, note in (("attention_acknowledged_at", "attention_note"),
                                ("resolved_at", "resolution_note")):
            text = row.get(note)
            if (_timestamp(row.get(timestamp)) is not None and isinstance(text, str)
                    and 10 <= len(text.strip()) <= 2000):
                phase, action = "finished", "none"
                break
    elif status == "cancelled":
        phase, action = "finished", "none"
    result = {"schema_version": 1, "phase": phase, "next_action": action}
    # The caller selects blockers from this workspace's retained host rows.
    if (status == "queued" and isinstance(blocking, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", blocking)):
        result["related_job_id"] = blocking
    return result


def policy_hash(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _quota_message(value):
    return isinstance(value, str) and value.strip().lower().rstrip(".!") in _QUOTA_MESSAGES


def _failed_state(value):
    return isinstance(value, str) and value.lower() in _FAILED_STATES


def _quota_signal(key, value):
    if key in {"code", "type", "name", "status"} and isinstance(value, str):
        if value.lower().replace("-", "_") in _QUOTA_CODES:
            return True
    return key in {"code", "status", "status_code", "statusCode"} and value in (429, "429")


def _quota_error(value):
    """Inspect an error envelope, not arbitrary text produced by an assistant."""
    pending = [value]
    for _ in range(10_000):
        if not pending:
            return False
        item = pending.pop()
        if isinstance(item, dict):
            for key, val in item.items():
                if _quota_signal(key, val):
                    return True
                pending.append(val)
        elif isinstance(item, list):
            pending.extend(item)
        elif _quota_message(item):
            return True
    return False


def classify_output(stdout: str, stderr: str, exit_code: int) -> tuple[str, str | None, str]:
    """Recognize harness summaries, agy result JSON, and OpenCode JSONL errors."""
    failed = False
    quota = False
    empty_result = False
    denied = False
    for stream in (stdout, stderr):
        stripped = stream.strip()
        try:
            parsed = json.loads(stripped)
            events = parsed if isinstance(parsed, list) else [parsed]
        except (ValueError, RecursionError):
            events = []
            for line in stripped.splitlines():
                if _quota_message(line):
                    quota = True
                try:
                    events.append(json.loads(line))
                except (ValueError, RecursionError):
                    pass
        for event in events:
            if not isinstance(event, dict):
                continue
            denied = denied or bool(event.get("denied_actions"))
            if isinstance(event.get("status"), str) and event["status"].lower() == "success" and "response" in event:
                empty_result = not isinstance(event["response"], str) or not event["response"].strip()
            is_error = (event.get("is_error") is True or bool(event.get("error"))
                        or bool(event.get("errors")) or event.get("type") == "error"
                        or _failed_state(event.get("status"))
                        or _failed_state(event.get("task_outcome"))
                        or _failed_state(event.get("outcome"))
                        or any(_quota_signal(key, value) for key, value in event.items())
                        or (isinstance(event.get("subtype"), str)
                            and event["subtype"].startswith("error")))
            if is_error:
                failed = True
                quota = quota or _quota_error(event)
    if quota:
        return "failed", "quota_exhausted", "Provider reported a quota or rate limit; this job will not retry."
    if denied:
        return "failed", "permission_denied", "A required native tool was denied; inspect permissions and effects before submitting again."
    if exit_code != 0:
        return "failed", "process_failed", "Provider process exited unsuccessfully."
    if failed:
        return "failed", "provider_error", "Provider output reported an unsuccessful result."
    if not stdout.strip() or empty_result:
        return "failed", "empty_output", "Provider exited without a result on stdout."
    return "completed", None, "Process completed; independent acceptance is still required."


class JobManager:
    """One event-loop owner per state directory; use start/stop for its lifetime.

    start, stop, submit, cancel, resolve and acknowledge are async. list, get, accept and
    provider_states and deliveries are synchronous and return detached JSON-compatible values.
    acknowledge_delivery is async and marks a delivery seen, never accepted.
    Calls must originate on the owner's event loop. ``projects`` is retained by
    reference so newly created server-owned worktrees can be registered.
    """

    def __init__(self, state_dir: Path, projects: dict[str, Path],
                 providers: dict[str, dict], max_running=2, *, executor=None):
        if type(max_running) is not int or not 1 <= max_running <= 8:
            raise ValueError("max_running must be an integer between 1 and 8")
        self.state_dir = Path(state_dir).expanduser().absolute()
        self.db_path = self.state_dir / "jobs.sqlite3"
        self.projects = projects
        self.executor = executor
        self.providers = copy.deepcopy(providers)
        for key, cfg in self.providers.items():
            argv = cfg.get("argv")
            if not isinstance(key, str) or not key or not isinstance(argv, list) or not argv:
                raise ValueError("Each provider requires an ID and a nonempty argv list")
            if any(not isinstance(arg, str) or not arg or "\0" in arg for arg in argv):
                raise ValueError("Provider argv must contain nonempty strings without NUL")
            if cfg.get("cost_class") not in {"free", "subscription"}:
                raise ValueError("Provider cost_class must be free or subscription")
            if cfg.get("prompt_style", "arg") not in {"arg", "stdin", "fcc", "harness", "opencode", "agy"}:
                raise ValueError("Unsupported provider prompt_style")
            cooldown = cfg.get("cooldown_seconds", 900)
            if (isinstance(cooldown, bool) or not isinstance(cooldown, (int, float))
                    or not math.isfinite(cooldown) or not 0 <= cooldown <= 86400):
                raise ValueError("Provider cooldown_seconds must be between 0 and 86400")
            env = cfg.get("env", {})
            if not isinstance(env, dict) or any(
                not isinstance(k, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k)
                or not isinstance(v, str) or "\0" in v for k, v in env.items()
            ):
                raise ValueError("Provider env must contain explicit string environment entries")
        self.max_running = max_running
        self._jobs = {}
        self._cooldowns = {}
        self._tasks = {}
        self._cancel_events = {}
        self._mutex = asyncio.Lock()
        self._db_mutex = threading.Lock()
        self._wake = asyncio.Event()
        self._scheduler = None
        self._lease = None
        self._started = False
        self._closing = False

    def _open_store(self):
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.state_dir.is_symlink() or self.state_dir.stat().st_uid != os.getuid():
            raise ValueError("Job state must be an owned real directory")
        self.state_dir.chmod(0o700)
        fd = os.open(self.state_dir / "owner.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        lease = os.fdopen(fd, "a+")
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for suffix in ("", "-wal", "-shm", "-journal"):
                if Path(str(self.db_path) + suffix).is_symlink():
                    raise ValueError("Job database files must not be symlinks")
            fd = os.open(self.db_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            self.db_path.chmod(0o600)
            with closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL, request_key TEXT)")
                if "request_key" not in {row[1] for row in db.execute("PRAGMA table_info(jobs)")}:
                    db.execute("ALTER TABLE jobs ADD COLUMN request_key TEXT")
                db.execute("CREATE UNIQUE INDEX IF NOT EXISTS job_request_key ON jobs(request_key) WHERE request_key IS NOT NULL")
                db.execute("CREATE TABLE IF NOT EXISTS cooldowns (provider_id TEXT PRIMARY KEY, until REAL NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS deliveries (id TEXT PRIMARY KEY, "
                           "origin_job_id TEXT NOT NULL, child_job_id TEXT NOT NULL UNIQUE, "
                           "data TEXT NOT NULL, acknowledged_at REAL)")
                db.execute("CREATE INDEX IF NOT EXISTS delivery_origin ON deliveries(origin_job_id)")
                rows = {key: json.loads(data) for key, data in db.execute("SELECT id, data FROM jobs")}
                cooldowns = dict(db.execute("SELECT provider_id, until FROM cooldowns"))
                for row in rows.values():
                    if row["status"] == "running":
                        row.update(status="uncertain", finished_at=time.time(),
                                   last_output_at=None, output_bytes=None,
                                   error_code="interrupted", reason="Previous owner stopped during execution; inspect effects before submitting again.")
                        db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(row), row["id"]))
                    elif row["status"] == "completed":
                        status, code, reason = classify_output(row.get("stdout", ""), row.get("stderr", ""), row.get("exit_code", 0))
                        if status == "failed":
                            row.update(status=status, error_code=code, reason=reason)
                            db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(row), row["id"]))
                    self._record_delivery(db, row)
            return lease, rows, cooldowns
        except BaseException:
            lease.close()
            raise

    def _write(self, row, cooldown=None):
        # Disk I/O runs off the event loop, except the small explicit accept write.
        with self._db_mutex, closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
            previous = db.execute("SELECT data FROM jobs WHERE id=?", (row["id"],)).fetchone()
            if previous is not None and json.loads(previous[0]).get("origin_job_id") != row.get("origin_job_id"):
                raise ValueError("A job's origin cannot change after submission")
            db.execute("INSERT INTO jobs(id,data,request_key) VALUES(?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET data=excluded.data, request_key=excluded.request_key",
                       (row["id"], json.dumps(row, ensure_ascii=False, allow_nan=False), row.get("idempotency_key")))
            self._record_delivery(db, row)
            if cooldown is not None:
                db.execute("INSERT OR REPLACE INTO cooldowns(provider_id,until) VALUES(?,?)", cooldown)

    def _record_delivery(self, db, row):
        """Capture the first terminal observation in the job's own transaction."""
        origin_id = row.get("origin_job_id")
        if origin_id is None or row["status"] not in TERMINAL:
            return
        origin = db.execute("SELECT data FROM jobs WHERE id=?", (origin_id,)).fetchone()
        if (origin is None or origin_id == row["id"]
                or json.loads(origin[0])["project_id"] != row["project_id"]):
            raise ValueError("A delivery requires an existing origin in the same project")
        status = "completed" if row["status"] == "accepted" else row["status"]
        delivery_id = "delivery-" + hashlib.sha256((origin_id + ":" + row["id"]).encode()).hexdigest()
        delivery = {"id": delivery_id, "origin_job_id": origin_id, "child_job_id": row["id"],
                    "project_id": row["project_id"], "provider_id": row["provider_id"],
                    "status": status, "summary": DELIVERY_SUMMARIES[status],
                    "created_at": _timestamp(row.get("finished_at")) or time.time(),
                    "evidence_ref": {"job_id": row["id"]}}
        # Never replace an uncertain observation after resolution or acceptance.
        db.execute("INSERT OR IGNORE INTO deliveries(id,origin_job_id,child_job_id,data) VALUES(?,?,?,?)",
                   (delivery_id, origin_id, row["id"], json.dumps(delivery, allow_nan=False)))

    def _delivery_snapshot(self, data, acknowledged_at, child_data):
        result = json.loads(data)
        child = json.loads(child_data)
        result.update(acknowledged_at=acknowledged_at, current_status=child["status"],
                      independently_accepted=child.get("independently_accepted", False))
        return result

    def deliveries(self, origin_job_id):
        """List retained notifications without copying task text or transcripts."""
        self._require_started()
        if not isinstance(origin_job_id, str) or origin_job_id not in self._jobs:
            raise KeyError("Unknown origin job")
        with self._db_mutex, closing(sqlite3.connect(self.db_path, timeout=5)) as db:
            rows = db.execute("SELECT d.data,d.acknowledged_at,j.data FROM deliveries d "
                              "JOIN jobs j ON j.id=d.child_job_id WHERE d.origin_job_id=? "
                              "ORDER BY d.rowid LIMIT ?", (origin_job_id, MAX_HISTORY)).fetchall()
        return [self._delivery_snapshot(*row) for row in rows]

    async def acknowledge_delivery(self, delivery_id):
        """Persist 'seen' once; this does not inspect, accept or replay a child."""
        self._require_started()
        if not isinstance(delivery_id, str):
            raise KeyError("Unknown delivery")

        def write_acknowledgment():
            with self._db_mutex, closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
                db.execute("UPDATE deliveries SET acknowledged_at=COALESCE(acknowledged_at,?) WHERE id=?",
                           (time.time(), delivery_id))
                row = db.execute("SELECT d.data,d.acknowledged_at,j.data FROM deliveries d "
                                 "JOIN jobs j ON j.id=d.child_job_id WHERE d.id=?", (delivery_id,)).fetchone()
                if row is None:
                    raise KeyError("Unknown delivery")
                return row

        async with self._mutex:
            self._require_started()
            operation = asyncio.create_task(asyncio.to_thread(write_acknowledgment))
            try:
                record = await asyncio.shield(operation)
            except asyncio.CancelledError:
                await operation
                raise
            return self._delivery_snapshot(*record)

    async def _persist(self, row, cooldown=None):
        operation = asyncio.create_task(asyncio.to_thread(self._write, row, cooldown))
        cancelled = False
        try:
            await asyncio.shield(operation)
        except asyncio.CancelledError:
            # A disconnected submitter must not leave a committed request out of
            # the in-memory idempotency index and accidentally launch it twice.
            await operation
            cancelled = True
        self._jobs[row["id"]] = row
        if cooldown is not None:
            self._cooldowns[cooldown[0]] = cooldown[1]
        if cancelled:
            self._wake.set()
            raise asyncio.CancelledError

    async def start(self):
        if self._started:
            return
        async with self._mutex:
            if self._started:
                return
            self._lease, self._jobs, self._cooldowns = await asyncio.to_thread(self._open_store)
            self._closing = False
            self._started = True
            self._scheduler = asyncio.create_task(self._schedule(), name="workbench-jobs")

    async def stop(self):
        if not self._started:
            return
        self._closing = True
        self._wake.set()
        await self._scheduler
        tasks = list(self._tasks.values())
        for event in self._cancel_events.values():
            event.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        # Accepted HTTP mutations can still be awaiting their disk writes.
        # Keep ownership until those transactions have settled, so a replacement
        # owner cannot load an earlier state and overwrite a committed record.
        async with self._mutex:
            if self._lease is not None:
                self._lease.close()
            self._lease = None
            self._started = False

    def _require_started(self):
        if not self._started or self._closing:
            raise RuntimeError("Job manager is not running")

    def list(self):
        now = time.time()
        return [self._snapshot(row, now=now) for row in
                sorted(self._jobs.values(), key=lambda row: row["created_at"], reverse=True)]

    def _observation(self, row, now):
        """Describe host-visible state without interpreting the worker's claims."""
        status = row["status"]
        last_output = _timestamp(row.get("last_output_at"))
        output_bytes = row.get("output_bytes")
        if type(output_bytes) is not int or not 0 <= output_bytes <= 2**53 - 1:
            output_bytes = None
        origin = row.get("started_at")
        if status == "queued" or (status == "cancelled" and origin is None):
            origin = row.get("created_at")
        end = now if status in {"queued", "running"} else row.get("finished_at")
        quiet = (_elapsed(last_output if last_output is not None else row.get("started_at"), now)
                 if status == "running" and output_bytes is not None else None)
        code, reason = status, row.get("reason", "Job state has no recorded explanation.")
        blocking = None
        if status == "queued":
            same_project = [other for other in self._jobs.values()
                            if other.get("project_id") == row.get("project_id")]
            uncertain = next((other for other in same_project if other["status"] == "uncertain"), None)
            running = next((other for other in same_project if other["status"] == "running"), None)
            cooldown = _timestamp(self._cooldowns.get(row.get("provider_id")))
            if uncertain is not None:
                code, reason, blocking = "workspace_uncertain", "A previous workspace job requires inspection before another job can start.", uncertain["id"]
            elif cooldown is not None and now < cooldown:
                code, reason = "provider_cooldown", "The selected provider is in cooldown; this queued job has not started."
            elif running is not None:
                code, reason, blocking = "workspace_busy", "Another job is running in this workspace.", running["id"]
            elif len(self._tasks) >= self.max_running:
                code, reason = "capacity", "All configured worker slots are occupied."
            else:
                code, reason = "queued", "Waiting for the scheduler to dispatch this job."
        elif status == "running":
            cancel = self._cancel_events.get(row["id"])
            if cancel is not None and cancel.is_set():
                code, reason = "cancellation_pending", "Cancellation requested; provider termination has not yet been confirmed."
            elif quiet is not None and quiet >= QUIET_OUTPUT_SECONDS:
                code, reason = "running_quiet", "No recent stdout or stderr received; this does not establish that the provider is stuck."
            else:
                code, reason = "running", "Provider execution is in progress; output receipt does not establish task progress."
        elif status == "completed":
            code, reason = "needs_review", "Process completed; independent inspection and explicit acceptance are still required."
        result = {"reason_code": code, "reason": reason, "elapsed_seconds": _elapsed(origin, end),
                  "quiet_seconds": quiet, "last_output_at": last_output, "output_bytes": output_bytes,
                  "guidance": _guidance(row, code, blocking)}
        if blocking is not None:
            result["blocking_job_id"] = blocking
        return result

    def _snapshot(self, row, *, now=None, include_output=True):
        result = {key: copy.deepcopy(value) for key, value in row.items()
                  if key != "observation" and (include_output or key not in {"stdout", "stderr"})}
        result["observation"] = self._observation(row, time.time() if now is None else now)
        return result

    def summaries(self):
        """Retain every unresolved job without copying transcript buffers."""
        ordered = sorted(self._jobs.values(), key=lambda row: row["created_at"], reverse=True)
        active = [row for row in ordered if row["status"] in {"queued", "running", "uncertain"}]
        attention = [row for row in ordered
                     if row["status"] in {"completed", "failed", "timed_out"}
                     and row.get("resolved_at") is None and row.get("error_code") != "operator_resolved"
                     and row.get("attention_acknowledged_at") is None]
        retained = {row["id"] for row in active + attention}
        history = [row for row in ordered if row["id"] not in retained][:100]
        now = time.time()
        return [self._snapshot(row, now=now, include_output=False) for row in active + attention + history]

    def _copy_job(self, job_id):
        if job_id not in self._jobs:
            raise KeyError("Unknown job")
        return copy.deepcopy(self._jobs[job_id])

    def get(self, job_id):
        if job_id not in self._jobs:
            raise KeyError("Unknown job")
        return self._snapshot(self._jobs[job_id])

    def provider_states(self):
        now = time.time()
        return {key: {"id": key, "name": cfg.get("name", key), "cost_class": cfg["cost_class"],
                      "model": cfg.get("model"), "role": cfg.get("role", "planner" if key == "fcc-planner" else "worker" if key == "fcc" else None), "status": "cooldown" if self._cooldowns.get(key, 0) > now else "ready",
                      "cooldown_until": self._cooldowns.get(key),
                      "cooldown_remaining_seconds": max(0, self._cooldowns.get(key, 0) - now),
                      "quota_remaining": None}
                for key, cfg in self.providers.items()}

    async def submit(self, project_id, provider_id, task, timeout_seconds=600, *, idempotency_key=None,
                     origin_job_id=None):
        self._require_started()
        if not isinstance(project_id, str) or project_id not in self.projects:
            raise ValueError("Unknown project")
        if not isinstance(provider_id, str) or provider_id not in self.providers:
            raise ValueError("Unknown provider; select an explicitly configured route")
        if not isinstance(task, str) or not task.strip() or "\0" in task:
            raise ValueError("Task must be nonempty text without NUL")
        if self.providers[provider_id].get("prompt_style", "arg") == "arg" and task.lstrip().startswith("-"):
            raise ValueError("Generic argument providers cannot accept option-like tasks; use an explicit provider adapter")
        try:
            task_size = len(task.encode("utf-8"))
        except UnicodeError as exc:
            raise ValueError("Task must be valid UTF-8 text") from exc
        if task_size > MAX_TASK_BYTES:
            raise ValueError(f"Task exceeds {MAX_TASK_BYTES} byte limit")
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or not 1 <= timeout_seconds <= 3600):
            raise ValueError("timeout_seconds must be between 1 and 3600")
        if idempotency_key is not None and (not isinstance(idempotency_key, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", idempotency_key)):
            raise ValueError("idempotency_key must contain 1 to 128 ASCII letters, numbers, or ._:-")
        async with self._mutex:
            self._require_started()
            if origin_job_id is not None:
                if not isinstance(origin_job_id, str):
                    raise ValueError("origin_job_id must be an existing job ID")
                if origin_job_id not in self._jobs:
                    raise KeyError("Unknown origin job")
                if self._jobs[origin_job_id]["project_id"] != project_id:
                    raise ValueError("Origin job must belong to the same project")
            if idempotency_key is not None:
                for existing in self._jobs.values():
                    if existing.get("idempotency_key") == idempotency_key:
                        if (existing["project_id"], existing["provider_id"], existing["task"],
                                existing["timeout_seconds"], existing.get("origin_job_id")) != (
                                project_id, provider_id, task, timeout_seconds, origin_job_id):
                            raise ValueError("idempotency_key already identifies a different request")
                        return self._snapshot(existing)
            workdir = Path(self.projects[project_id]).resolve(strict=True)
            if not workdir.is_dir():
                raise ValueError("Project must be an existing directory")
            environment_id = self.executor.validate(project_id, provider_id) if self.executor else None
            if sum(row["status"] in {"queued", "running", "uncertain"} for row in self._jobs.values()) >= MAX_OUTSTANDING:
                raise ValueError("Outstanding job limit reached")
            if len(self._jobs) >= MAX_HISTORY:
                raise ValueError("Job history limit reached; archive this state and initialize a new instance")
            job_id = "job-" + uuid.uuid4().hex
            row = {"id": job_id, "job_id": job_id, "project_id": project_id, "provider_id": provider_id,
                   "task": task, "workdir": str(workdir), "timeout_seconds": timeout_seconds,
                   "status": "queued", "created_at": time.time(), "started_at": None, "finished_at": None,
                   "stdout": "", "stderr": "", "exit_code": None, "error_code": None,
                   "last_output_at": None, "output_bytes": 0,
                   "reason": "Waiting for a worker and the selected provider.", "accepted_at": None,
                   "independently_accepted": False, "idempotency_key": idempotency_key}
            if origin_job_id is not None:
                row["origin_job_id"] = origin_job_id
            row["provider_policy_sha256"] = policy_hash(self.providers[provider_id])
            row["environment_id"] = environment_id
            await self._persist(row)
            self._wake.set()
            return self._snapshot(row)

    async def cancel(self, job_id):
        self._require_started()
        async with self._mutex:
            row = self._copy_job(job_id)
            if row["status"] == "queued":
                row.update(status="cancelled", finished_at=time.time(), reason="Cancelled before launch.")
                await self._persist(row)
            active = self._tasks.get(job_id)
            if active is not None:
                self._cancel_events[job_id].set()
        if active is not None:
            await asyncio.gather(active, return_exceptions=True)
        self._wake.set()
        return self.get(job_id)

    async def resolve(self, job_id, note):
        """Owner attests that ambiguous effects were inspected; never replays the job."""
        self._require_started()
        if not isinstance(note, str) or not 10 <= len(note.strip()) <= 2000:
            raise ValueError("Record a 10..2000 character inspection note")
        async with self._mutex:
            row = self._copy_job(job_id)
            if row["status"] != "uncertain":
                raise ValueError("Only an uncertain job can be resolved")
            row.update(status="failed", error_code="operator_resolved", resolved_at=time.time(),
                       resolution_note=note.strip(), reason="Owner inspected ambiguous effects; original job was not replayed.")
            await self._persist(row)
        self._wake.set()
        return self.get(job_id)

    async def acknowledge(self, job_id, note):
        """Record inspection of a failed result without changing its outcome."""
        self._require_started()
        if not isinstance(note, str) or not 10 <= len(note.strip()) <= 2000:
            raise ValueError("Record a 10..2000 character inspection note")
        async with self._mutex:
            self._require_started()
            row = self._copy_job(job_id)
            if row["status"] not in {"failed", "timed_out"}:
                raise ValueError("Only failed or timed-out jobs can be acknowledged")
            # A retried request must not overwrite the first inspection record.
            if row.get("attention_acknowledged_at") is None:
                row.update(attention_acknowledged_at=time.time(), attention_note=note.strip())
                await self._persist(row)
            return self._snapshot(row)

    def accept(self, job_id):
        """Record the authenticated host's explicit acceptance, never a worker claim."""
        self._require_started()
        row = self._copy_job(job_id)
        if row["status"] != "completed":
            raise ValueError("Only completed jobs can be accepted")
        row.update(status="accepted", accepted_at=time.time(), independently_accepted=True,
                   reason="Explicitly accepted by the host after independent inspection.")
        self._write(row)
        self._jobs[job_id] = row
        return self._snapshot(row)

    async def _schedule(self):
        while not self._closing:
            self._wake.clear()
            async with self._mutex:
                for row in list(self._jobs.values()):
                    if self._closing or len(self._tasks) >= self.max_running:
                        break
                    if row["status"] != "queued" or self._cooldowns.get(row["provider_id"], 0) > time.time():
                        continue
                    if any(other["project_id"] == row["project_id"] and other["status"] in {"running", "uncertain"}
                           for other in self._jobs.values()):
                        continue
                    running = dict(row, status="running", started_at=time.time(), last_output_at=None,
                                   output_bytes=0, reason="Provider process is running.")
                    # Persist launch intent before any process can be created.
                    await self._persist(running)
                    self._cancel_events[row["id"]] = asyncio.Event()
                    self._tasks[row["id"]] = asyncio.create_task(self._run(row["id"]), name=row["id"])
            delays = [until - time.time() for provider, until in self._cooldowns.items()
                      if until > time.time() and any(row["status"] == "queued" and row["provider_id"] == provider
                                                     for row in self._jobs.values())]
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=min(delays) if delays else None)
            except asyncio.TimeoutError:
                pass

    def _launch(self, row):
        cfg = self.providers[row["provider_id"]]
        if row.get("provider_policy_sha256") != policy_hash(cfg):
            raise ValueError("Provider configuration changed after submission; submit a new reviewed task")
        workdir = Path(self.projects[row["project_id"]]).resolve(strict=True)
        if str(workdir) != row["workdir"] or not workdir.is_dir():
            raise ValueError("Project directory changed after submission")
        if row.get("environment_id") and not self.executor:
            raise ValueError("VM job requires its original execution router")
        if self.executor:
            remote = self.executor.launch(row, cfg)
            if remote is not None:
                return remote
        argv = list(cfg["argv"])
        style = cfg.get("prompt_style", "arg")
        if style in {"fcc", "harness"}:
            argv.extend(["--workdir", str(workdir), "--timeout", str(row["timeout_seconds"]), "--prompt=" + row["task"]])
        elif style == "opencode":
            argv.extend(["--", row["task"]])
        elif style == "agy":
            # The fixed prefix also prevents a prompt beginning with / from
            # becoming a native slash command when accept-edits mode is active.
            argv.extend(["--add-dir", str(workdir), "--print=Complete this bounded Workbench task in the current workspace:\n\n" + row["task"]])
        elif style == "arg":
            argv.append(row["task"])
        env = {key: os.environ[key] for key in ENV_ALLOWLIST if key in os.environ}
        if style == "harness" and any(pair == ("--backend", "claude-native") for pair in zip(argv, argv[1:])):
            env.update(native_auth_environment(os.environ))
        env.update(cfg.get("env", {}))
        return argv, env, workdir, style

    async def _terminate(self, process):
        # Only the process group created by this live owner is ever signalled.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.15)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    async def _group_absent_after_reap(self, process):
        """Confirm group disappearance after a transient macOS zombie EPERM.

        Signal zero never sends another terminating signal. A known leader exit
        and ESRCH are both required; neither elapsed time nor EPERM proves that
        live descendants have exited.
        """
        if process.returncode is None:
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 0.25
        while True:
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                pass
            except OSError:
                return False
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(0.025, remaining))

    async def _run(self, job_id):
        row = self._jobs[job_id]
        process = None
        spawn = None
        streams = []
        completion = None
        overflow_wait = None
        leader_wait = None
        terminated = False
        termination_error = None
        cancellation = asyncio.create_task(self._cancel_events[job_id].wait())
        buffers = {"stdout": bytearray(), "stderr": bytearray()}
        overflow = asyncio.Event()
        status, error_code, reason = "failed", "launch_failed", "Provider process could not be launched."

        async def read_stream(name, reader):
            while True:
                chunk = await reader.read(8192)
                if not chunk:
                    return
                # These counters describe pipe receipt, not semantic progress.
                # They remain in memory until the existing final-state write.
                row["last_output_at"] = time.time()
                row["output_bytes"] += len(chunk)
                available = MAX_OUTPUT_BYTES - len(buffers[name])
                buffers[name].extend(chunk[:available])
                row[name] = _text(buffers[name])
                if len(chunk) > available:
                    overflow.set()

        async def wait_for_leader():
            # Process.wait also waits for pipe EOF, which a surviving grandchild
            # can hold open. Observe the leader separately so its group is reaped.
            while process.returncode is None:
                await asyncio.sleep(0.025)
            return process.returncode

        async def write_input(text):
            try:
                process.stdin.write(text.encode("utf-8"))
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

        async def terminate_owned_process():
            nonlocal terminated, termination_error
            if terminated:
                return
            # Record the attempt before signalling: an exception must not cause
            # the finally block to repeat it and skip the rest of cleanup.
            terminated = True
            if row.get("environment_id"):
                try:
                    confirmed = bool(self.executor) and await self.executor.cancel(row)
                except Exception:
                    confirmed = False
                if not confirmed:
                    termination_error = {"operation": "terminate_guest_group", "errno": errno.EBUSY,
                                         "code": "GUEST_TERMINATION_UNCONFIRMED"}
            try:
                await self._terminate(process)
            except OSError as error:
                termination_error = termination_error or {
                    "operation": "terminate_process_group", "errno": error.errno,
                    "code": errno.errorcode.get(error.errno, type(error).__name__),
                }
                # A group failure does not prove the leader has exited. Reap the
                # owned leader if possible, while retaining uncertainty about
                # descendants even when this narrower signal succeeds.
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    except OSError as leader_error:
                        termination_error["leader_kill_errno"] = leader_error.errno

        try:
            if self._cancel_events[job_id].is_set():
                raise asyncio.CancelledError
            argv, env, workdir, style = self._launch(row)
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *argv, cwd=workdir, env=env, start_new_session=True,
                stdin=asyncio.subprocess.PIPE if style == "stdin" else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=16384))
            # Cancellation must still collect and terminate a child whose spawn is in flight.
            process = await asyncio.shield(spawn)
            streams = [asyncio.create_task(read_stream(name, getattr(process, name))) for name in buffers]
            if style == "stdin":
                streams.append(asyncio.create_task(write_input(row["task"])))
            completion = asyncio.gather(process.wait(), *streams)
            overflow_wait = asyncio.create_task(overflow.wait())
            leader_wait = asyncio.create_task(wait_for_leader())
            done, _ = await asyncio.wait((leader_wait, overflow_wait, cancellation), timeout=row["timeout_seconds"],
                                         return_when=asyncio.FIRST_COMPLETED)
            if cancellation in done:
                raise asyncio.CancelledError
            if overflow.is_set():
                status, error_code, reason = "failed", "output_limit", "Provider exceeded the per-stream output byte limit."
            elif leader_wait not in done:
                status, error_code, reason = "timed_out", "timeout", "Provider exceeded the execution timeout."
            else:
                await terminate_owned_process()
                await asyncio.wait_for(asyncio.shield(completion), timeout=2)
                if overflow.is_set():
                    status, error_code, reason = "failed", "output_limit", "Provider exceeded the per-stream output byte limit."
                else:
                    status, error_code, reason = classify_output(_text(buffers["stdout"]), _text(buffers["stderr"]), process.returncode)
        except asyncio.CancelledError:
            status, error_code, reason = "cancelled", "cancelled", "Execution cancelled; inspect any effects already performed."
            if process is None and spawn is not None:
                try:
                    process = await spawn
                except Exception:
                    pass
        except ValueError as error:
            status, error_code, reason = "failed", "configuration_changed", str(error)
        except Exception:
            status, error_code, reason = "failed", "launch_failed", "Provider launch or output collection failed."
        finally:
            if process is not None:
                await terminate_owned_process()
                try:
                    await asyncio.wait_for(process.wait(), timeout=TERMINATION_CONFIRMATION_SECONDS)
                except asyncio.TimeoutError:
                    status, error_code, reason = "uncertain", "termination_unconfirmed", "Could not confirm provider termination; inspect effects before retrying."
                except OSError as error:
                    termination_error = termination_error or {
                        "operation": "reap_process", "errno": error.errno,
                        "code": errno.errorcode.get(error.errno, type(error).__name__),
                    }
                if (termination_error is not None
                        and termination_error["operation"] == "terminate_process_group"
                        and termination_error["errno"] == errno.EPERM
                        and await self._group_absent_after_reap(process)):
                    termination_error = None
            if termination_error is not None:
                status, error_code = "uncertain", "termination_unconfirmed"
                reason = (f"Could not confirm provider process-group termination "
                          f"({termination_error['operation']}: {termination_error['code']}, "
                          f"errno={termination_error['errno']}); descendants may remain. "
                          "Inspect effects before resolving or submitting again.")
            for future in [completion, overflow_wait, leader_wait, cancellation, *streams]:
                if future is not None and not future.done():
                    future.cancel()
            await asyncio.gather(*(future for future in [completion, overflow_wait, leader_wait, cancellation, *streams] if future is not None), return_exceptions=True)
            async with self._mutex:
                finished = dict(row, status=status, error_code=error_code, reason=reason,
                                stdout=_text(buffers["stdout"]), stderr=_text(buffers["stderr"]),
                                exit_code=process.returncode if process else None, finished_at=time.time())
                if termination_error is not None:
                    finished["termination_error"] = termination_error
                cooldown = None
                if error_code == "quota_exhausted":
                    until = time.time() + self.providers[row["provider_id"]].get("cooldown_seconds", 900)
                    until = max(until, self._cooldowns.get(row["provider_id"], 0))
                    cooldown = row["provider_id"], until
                try:
                    await self._persist(finished, cooldown)
                finally:
                    self._tasks.pop(job_id, None)
                    self._cancel_events.pop(job_id, None)
                    self._wake.set()
