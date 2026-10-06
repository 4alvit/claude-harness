"""Durable, bounded local jobs shared by independent MCP coordinator clients.

SQLite owns reservations; a detached process holds each job's lease. Dispatch is
at-most-once: a lost launch acknowledgement becomes uncertain, never a replay.
The workspace allowlist and exact tools are scope controls, not an OS sandbox.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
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
import secrets
import sqlite3
import subprocess
import sys
import time
import threading
import uuid

import launch_lifetime

SOURCE_ROOT = Path(__file__).resolve().parents[1]
ACTIVE = ("dispatching", "running", "cancelling", "uncertain")
TERMINAL = ("completed", "failed", "cancelled", "resolved_uncertain")
RUN_FINISHED = {"completed", "failed", "blocked", "invalid_output", "timeout", "interrupted", "cancelled", "busy"}
JOB_PATTERN = r"job-[0-9a-f]{32}"
MAX_TASK_BYTES = 32 * 1024
MAX_CRITERIA_BYTES = 8 * 1024
MAX_OUTSTANDING = 100
START_GRACE_SECONDS = 10


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _read_json(path, limit=262144):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Expected a bounded regular JSON evidence file")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Evidence must be a JSON object")
    return value


def _private_directory(path):
    path = Path(path).expanduser()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise ValueError("Coordinator state must be an owned real directory")
    path.chmod(0o700)
    return path.resolve(strict=True)


def _write_private(path, text):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def _lease(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    stream = os.fdopen(fd, "a+")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        return None
    return stream


def _lease_held(path):
    lease = _lease(path)
    if lease is None:
        return True
    lease.close()
    return False


@lru_cache(maxsize=1)
def _catalog():
    runner = runpy.run_path(str(SOURCE_ROOT / "bin/harness"), run_name="coordinator_runner_catalog")
    return {name: tuple(runner["permitted_tools"](name)) for name in runner["PROFILES"]}


def _read_tools(profile):
    catalog = _catalog()
    if profile == "observe":
        # The observe server's policy also restricts arguments to read operations.
        return set(catalog[profile])
    return ({"Read", "Glob", "Grep", "mcp__chrome__browser_status", "mcp__chrome__browser_tabs",
             "mcp__chrome__browser_snapshot", "mcp__artifacts__artifact_inspect",
             "mcp__artifacts__artifact_sheet_read"} | set(catalog["research"]) | set(catalog["services"]))


def _git(directory, *args):
    result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                             "-C", str(directory), *args], capture_output=True, text=True, timeout=30)
    if result.returncode:
        # Do not forward arbitrary repository configuration/output into a client.
        raise ValueError("Git validation or isolated worktree operation failed")
    return result.stdout.strip()


class Store:
    """Shared local store. Constructor options are trusted server startup policy."""

    def __init__(self, state_dir, *, harness_root=SOURCE_ROOT, allowed_roots, max_running=2,
                 runner_command=None):
        self.state_dir = _private_directory(state_dir)
        self.harness_root = Path(harness_root).expanduser().resolve(strict=True)
        roots = sorted({str(Path(root).expanduser().resolve(strict=True)) for root in allowed_roots})
        if not roots or any(not Path(root).is_dir() for root in roots):
            raise ValueError("At least one existing allowed workspace root is required")
        if type(max_running) is not int or not 1 <= max_running <= 8:
            raise ValueError("max_running must be an integer between 1 and 8")
        self.allowed_roots = tuple(Path(root) for root in roots)
        self.max_running = max_running
        self.runner_command = tuple(runner_command or [sys.executable, str(self.harness_root / "bin/harness")])
        self.config = {"version": 1, "harness_root": str(self.harness_root), "allowed_roots": roots,
                       "max_running": max_running, "runner_command": list(self.runner_command)}
        self.db_path = self.state_dir / "jobs.sqlite3"
        if self.db_path.is_symlink():
            raise ValueError("Coordinator database must not be a symlink")
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS configuration (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    fingerprint TEXT NOT NULL, request TEXT NOT NULL, run_id TEXT UNIQUE NOT NULL,
                    state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    dispatch_time REAL, launch_intent INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0, worker_pid INTEGER,
                    runner_pid INTEGER, execution_workdir TEXT, reason TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    cursor INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
                    at TEXT NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS job_events ON events(job_id,cursor);
            """)
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT value FROM configuration WHERE id=1").fetchone()
            if existing is not None and json.loads(existing["value"]) != self.config:
                raise ValueError("This state directory already has different coordinator startup policy")
            db.execute("INSERT OR IGNORE INTO configuration(id,value) VALUES(1,?)", (_json(self.config),))
            db.commit()
        self.db_path.chmod(0o600)

    @contextmanager
    def _db(self, timeout=2):
        db = sqlite3.connect(self.db_path, timeout=timeout, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        try:
            yield db
        finally:
            db.close()

    @classmethod
    def reopen(cls, state_dir):
        path = Path(state_dir).resolve(strict=True)
        db_path = path / "jobs.sqlite3"
        if db_path.is_symlink():
            raise ValueError("Coordinator database must not be a symlink")
        with sqlite3.connect(db_path) as db:
            config = json.loads(db.execute("SELECT value FROM configuration WHERE id=1").fetchone()[0])
        return cls(path, harness_root=config["harness_root"], allowed_roots=config["allowed_roots"],
                   max_running=config["max_running"], runner_command=config["runner_command"])

    def _inside_roots(self, path):
        return any(path == root or root in path.parents for root in self.allowed_roots)

    def _job(self, job_id, db=None):
        if not isinstance(job_id, str) or not re.fullmatch(JOB_PATTERN, job_id):
            raise ValueError("Invalid coordinator job_id")
        if db is None:
            with self._db() as connection:
                return self._job(job_id, connection)
        row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown coordinator job_id")
        return dict(row)

    def _event(self, db, job_id, kind, data=None):
        db.execute("INSERT INTO events(job_id,at,type,data) VALUES(?,?,?,?)", (job_id, _now(), kind, _json(data or {})))

    def _summary(self, row):
        request = json.loads(row["request"])
        return {"job_id": row["job_id"], "run_id": row["run_id"], "state": row["state"],
                "profile": request["profile"], "mode": request["mode"], "created_at": row["created_at"],
                "updated_at": row["updated_at"], "cancel_requested": bool(row["cancel_requested"]),
                "reason": row["reason"], "independently_accepted": False}

    def capabilities(self):
        return {"protocol_version": 1, "allowed_roots": [str(root) for root in self.allowed_roots],
                "max_running": self.max_running, "modes": ["read", "edit", "act"],
                "profiles": list(_catalog()), "max_outstanding": MAX_OUTSTANDING,
                "max_task_utf8_bytes": MAX_TASK_BYTES, "max_acceptance_utf8_bytes": MAX_CRITERIA_BYTES,
                "max_wait_seconds": 30, "filesystem_not_sandbox": True,
                "dispatch": "at-most-once; uncertain jobs are never automatically retried",
                "queue_progress": "submit dispatches available slots; a coordinator background tick services queued jobs and crash recovery",
                "desktop_concurrency": 1,
                "independent_acceptance": "Coordinator must verify evidence; self-reports are not acceptance",
                "nested_coordinator": False}

    def submit(self, *, task, workdir, idempotency_key, profile="workspace", only_tools=None,
               model=None, timeout=600, max_turns=20, acceptance_criteria="", mode="read", base_commit=None):
        if not isinstance(idempotency_key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", idempotency_key):
            raise ValueError("idempotency_key must be 1..128 simple ASCII identifier characters")
        for name, value, limit in (("task", task, MAX_TASK_BYTES),
                                   ("acceptance_criteria", acceptance_criteria, MAX_CRITERIA_BYTES)):
            if not isinstance(value, str) or "\0" in value or len(value.encode("utf-8")) > limit:
                raise ValueError(f"{name} must be UTF-8 text within its byte limit")
        if not task.strip():
            raise ValueError("task must be nonempty")
        if profile not in _catalog() or mode not in {"read", "edit", "act"}:
            raise ValueError("Unsupported profile or mode")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0.1 <= timeout <= 7200:
            raise ValueError("timeout must be between 0.1 and 7200 seconds")
        if type(max_turns) is not int or not 1 <= max_turns <= 100:
            raise ValueError("max_turns must be between 1 and 100")
        if model is not None and (not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_./:-]{1,200}", model)):
            raise ValueError("model must be a reviewed model alias or route")
        if only_tools is None:
            if profile != "workspace":
                raise ValueError("Non-workspace profiles require an explicit exact only_tools list")
            only_tools = ["Read", "Glob", "Grep"] if mode == "read" else list(_catalog()[profile])
        if (not isinstance(only_tools, (list, tuple)) or not only_tools
                or any(not isinstance(tool, str) or tool not in _catalog()[profile] for tool in only_tools)
                or len(only_tools) != len(set(only_tools))):
            raise ValueError("only_tools must be unique exact tool names from the selected profile")
        if mode == "read" and not set(only_tools).issubset(_read_tools(profile)):
            raise ValueError("read mode cannot select mutation-capable tools; choose edit or act")
        if mode == "edit" and profile != "workspace":
            raise ValueError("edit mode supports the workspace profile with an isolated Git worktree")
        if mode == "act" and profile in {"workspace", "full"}:
            raise ValueError("Workspace mutations require edit mode; act is for scoped non-workspace tools")
        if not isinstance(workdir, (str, Path)):
            raise ValueError("workdir must identify an allowed existing directory")
        directory = Path(workdir).expanduser().resolve(strict=True)
        if not directory.is_dir() or not self._inside_roots(directory):
            raise ValueError("workdir must be inside a configured allowed workspace root")
        request = {"task": task, "workdir": str(directory), "profile": profile, "only_tools": sorted(only_tools),
                   "model": model, "timeout": float(timeout), "max_turns": max_turns,
                   "acceptance_criteria": acceptance_criteria, "mode": mode, "base_commit": base_commit}
        # Compare caller input before resolving mutable Git provenance. A retry
        # retrieves the original job even if its source HEAD/working tree changed.
        fingerprint = hashlib.sha256(_json(request).encode()).hexdigest()
        with self._db() as db:
            existing = db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing is not None:
                if existing["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_key already identifies a different task payload")
                return {**self._summary(dict(existing)), "deduplicated": True}
        # This is a reviewed route plan, not a live availability/pricing claim.
        # The runner still validates the fresh public catalog before inference.
        from model_policy import select_model
        request["selected_model"] = select_model(model, profile=profile, offline=True)["fcc_model"]
        if mode == "edit":
            repo = Path(_git(directory, "rev-parse", "--show-toplevel")).resolve(strict=True)
            if not self._inside_roots(repo):
                raise ValueError("The entire Git repository must be inside an allowed workspace root")
            if _git(repo, "status", "--porcelain", "--untracked-files=all"):
                raise ValueError("Edit source checkout is dirty; commit or select a clean checkout first")
            if base_commit is not None and (not isinstance(base_commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", base_commit)):
                raise ValueError("base_commit must be an exact 40-character Git commit ID")
            head = _git(repo, "rev-parse", "HEAD")
            selected = head if base_commit is None else base_commit.lower()
            if _git(repo, "rev-parse", selected + "^{commit}") != selected:
                raise ValueError("base_commit must resolve exactly to a local Git commit")
            request.update(base_commit=selected, source_head=head, repository=str(repo),
                           repository_subdirectory=str(directory.relative_to(repo)))
        elif base_commit is not None:
            raise ValueError("base_commit applies only to edit mode")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_key already identifies a different task payload")
                result = self._summary(dict(existing))
                result["deduplicated"] = True
                db.commit()
                return result
            outstanding = db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','dispatching','running','cancelling','uncertain')").fetchone()[0]
            if outstanding >= MAX_OUTSTANDING:
                raise ValueError("Coordinator outstanding job limit reached; finish or cancel existing jobs")
            job_id = "job-" + uuid.uuid4().hex
            run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
            timestamp = _now()
            db.execute("""INSERT INTO jobs(job_id,idempotency_key,fingerprint,request,run_id,state,created_at,updated_at)
                          VALUES(?,?,?,?,?,'queued',?,?)""", (job_id, idempotency_key, fingerprint, _json(request), run_id, timestamp, timestamp))
            self._event(db, job_id, "queued", {"profile": profile, "mode": mode})
            db.commit()
        self._dispatch_queued()
        result = self._summary(self._job(job_id))
        result["deduplicated"] = False
        return result

    def list(self, limit=20):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        with self._db() as db:
            return [self._summary(dict(row)) for row in db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))]

    def _directory(self, job_id):
        directory = self.state_dir / "jobs" / job_id
        return _private_directory(directory)

    def _terminal(self, job_id, state, reason, result=None):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._job(job_id, db)
            if row["state"] in TERMINAL:
                db.commit()
                return
            db.execute("UPDATE jobs SET state=?,reason=?,result=?,updated_at=? WHERE job_id=?",
                       (state, reason[:2000], _json(result) if result is not None else None, _now(), job_id))
            self._event(db, job_id, state, {"reason": reason[:2000]})
            db.commit()

    def _prelaunch_failure(self, row):
        """Only an identity-bound runner attestation proves no task was attempted."""
        directory = self._directory(row["job_id"])
        receipt_path = directory / "prelaunch-failure.json"
        if not receipt_path.exists() or not receipt_path.stat().st_size:
            return None
        contract = _read_json(directory / "launch-contract.json", 4096)
        if (not launch_lifetime.valid_contract(contract) or contract["run_id"] != row["run_id"]
                or contract["request_sha256"] != row["fingerprint"]
                or contract["resolved_request_sha256"] != hashlib.sha256(row["request"].encode()).hexdigest()):
            raise ValueError("Prelaunch contract does not match the job")
        receipt = _read_json(receipt_path, 4096)
        if (set(receipt) != set(contract) | {"status", "worker_launch_attempted", "error_type"}
                or any(receipt.get(key) != value for key, value in contract.items())
                or receipt["status"] != "prelaunch_failed" or receipt["worker_launch_attempted"] is not False
                or not isinstance(receipt["error_type"], str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", receipt["error_type"])):
            raise ValueError("Prelaunch failure receipt is invalid")
        return {"process_status": "prelaunch_failed", "task_outcome": "unverified",
                "worker_launch_attempted": False, "independently_accepted": False,
                "prelaunch_receipt": str(receipt_path), "error_type": receipt["error_type"]}

    def _execution_held(self, row):
        # The supervisor closes its own duplicate immediately after spawning.
        # Unlike worker.lock, this lease then represents workload ownership only.
        return _lease_held(self._directory(row["job_id"]) / "execution.lock")

    def _run_evidence(self, row):
        directory = self.harness_root / ".runs" / row["run_id"]
        if not directory.exists():
            return None
        if directory.is_symlink() or directory.resolve().parent != (self.harness_root / ".runs").resolve():
            raise ValueError("Runner evidence directory is invalid")
        try:
            status = _read_json(directory / "status.json")
        except FileNotFoundError:
            return None
        except ValueError:
            if not (directory / "status.json").exists():
                return None
            raise
        if row["execution_workdir"] is None:
            row = self._job(row["job_id"])
        if status.get("run_id") != row["run_id"] or status.get("workdir") != row["execution_workdir"]:
            raise ValueError("Runner evidence identity or workspace does not match its job")
        request = json.loads(row["request"])
        if status.get("profile") != request["profile"]:
            raise ValueError("Runner evidence profile does not match its job")
        if not row["launch_intent"]:
            raise ValueError("Runner evidence appeared before this job was claimed")
        expected_task = request["task"]
        if request["acceptance_criteria"]:
            expected_task += "\n\nAcceptance criteria (the coordinator verifies independently):\n" + request["acceptance_criteria"]
        task_path = directory / "task.md"
        if (task_path.is_symlink() or not task_path.is_file()
                or task_path.stat().st_size > MAX_TASK_BYTES + MAX_CRITERIA_BYTES + 256
                or task_path.read_bytes() != expected_task.encode("utf-8")):
            raise ValueError("Runner task evidence does not match the submitted task")
        actual_tools = status.get("permitted_tools")
        if (not isinstance(actual_tools, list) or any(not isinstance(tool, str) for tool in actual_tools)
                or sorted(actual_tools) != request["only_tools"]):
            raise ValueError("Runner tools do not match the submitted exact tool list")
        if (status.get("model") != request["selected_model"]
                or status.get("timeout_seconds") != request["timeout"]
                or status.get("max_turns") != request["max_turns"]):
            raise ValueError("Runner route or execution limits do not match the submitted job")
        if status.get("status") in RUN_FINISHED and (directory / "result.json").exists():
            result = _read_json(directory / "result.json", 1048576)
            if result.get("status") != status["status"]:
                raise ValueError("Runner status and result disagree")
            report = result.get("worker_report")
            compact = None
            if isinstance(report, dict):
                compact = {"outcome": report.get("outcome"), "summary": str(report.get("summary", ""))[:2000]}
                for name in ("evidence", "changes", "blockers"):
                    values = report.get(name)
                    compact[name] = [str(value)[:512] for value in values[:4]] if isinstance(values, list) else []
                compact["truncated"] = len(str(report.get("summary", ""))) > 2000 or any(isinstance(report.get(name), list) and
                                            (len(report[name]) > 4 or any(len(str(value)) > 512 for value in report[name]))
                                            for name in ("evidence", "changes", "blockers"))
                if isinstance(report.get("next_action"), str):
                    compact["next_action"] = report["next_action"][:512]
                    compact["truncated"] = compact["truncated"] or len(report["next_action"]) > 512
            return {"finished": True, "process_status": status["status"], "exit_code": status.get("exit_code"),
                    "runner_model": status["model"], "resolved_upstream_model": None,
                    "task_outcome": result.get("task_outcome", "unverified"), "worker_report": compact,
                    "independently_accepted": False, "reason": str(result.get("reason", ""))[:2000],
                    "references": {name: str(directory / name) for name in
                                   ("status.json", "result.json", "stdout.jsonl", "worker-report.json") if (directory / name).exists()},
                    "artifacts_directory": str(directory / "artifacts")}
        return {"finished": False, "process_status": status.get("status")}

    def _reconcile(self, row, *, owned_exit_code=None):
        job_id = row["job_id"]
        try:
            evidence = self._run_evidence(row)
        except (ValueError, OSError, json.JSONDecodeError):
            self._uncertain(job_id, "Runner evidence could not be verified; inspect retained files before any retry")
            return
        if evidence and evidence["finished"]:
            if self._execution_held(row):
                if owned_exit_code is not None:
                    self._uncertain(job_id, "Runner exited while task ownership remains live; inspect descendants before recovery")
                return
            # A runner publishes files before its interpreter exits. Its live
            # lease fences background readers until the supervisor observes exit
            # or crash recovery proves both processes released their ownership.
            if owned_exit_code is None and _lease_held(self._directory(job_id) / "worker.lock"):
                return
            if owned_exit_code is None:
                receipt_path = self._directory(job_id) / "runner-exit.json"
                if receipt_path.exists():
                    try:
                        receipt = _read_json(receipt_path, 4096)
                    except (ValueError, OSError):
                        self._uncertain(job_id, "Runner exit receipt is invalid; inspect retained evidence")
                        return
                    if receipt.get("run_id") != row["run_id"] or type(receipt.get("exit_code")) is not int:
                        self._uncertain(job_id, "Runner exit receipt is invalid; inspect retained evidence")
                        return
                    owned_exit_code = receipt["exit_code"]
            evidence["runner_exit_observed"] = owned_exit_code is not None
            evidence["runner_exit_code"] = owned_exit_code
            state = ("completed" if evidence["process_status"] == "completed" and evidence.get("exit_code") == 0
                     else "cancelled" if evidence["process_status"] == "cancelled" else "failed")
            if owned_exit_code not in (None, 0) and state == "completed":
                state = "failed"
                evidence["reason"] = "Runner process exited unsuccessfully despite published completion evidence"
            self._terminal(job_id, state, evidence["reason"], evidence)
            return
        if row["cancel_requested"] and evidence:
            # The runner alone authenticates its live controller and owns signals.
            try:
                subprocess.run([*self.runner_command, "stop", row["run_id"], "--wait", "0"],
                               cwd=self.harness_root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        if _lease_held(self._directory(job_id) / "worker.lock"):
            return
        if self._execution_held(row):
            return
        try:
            prelaunch = self._prelaunch_failure(row)
        except (ValueError, OSError):
            self._uncertain(job_id, "Prelaunch failure evidence could not be verified; inspect retained files")
            return
        if prelaunch is not None:
            exit_path = self._directory(job_id) / "runner-exit.json"
            try:
                receipt = _read_json(exit_path, 4096)
                exit_code = receipt.get("exit_code")
                valid_exit = receipt.get("run_id") == row["run_id"] and type(exit_code) is int and exit_code != 0
            except (OSError, ValueError):
                valid_exit = False
            if valid_exit:
                prelaunch.update(runner_exit_observed=True, runner_exit_code=exit_code)
                self._terminal(job_id, "failed", "Runner rejected configuration before any task launch", prelaunch)
                return
        if row["dispatch_time"] is not None and time.time() - row["dispatch_time"] < START_GRACE_SECONDS:
            return
        if evidence:
            # A detached runner may outlive its supervisor. Its own timeout and
            # authenticated stop controller remain authoritative; never replay.
            try:
                observed = subprocess.run([*self.runner_command, "status", row["run_id"]],
                                          cwd=self.harness_root, capture_output=True, text=True, timeout=5)
                live = json.loads(observed.stdout).get("controller_live") is True
            except (OSError, ValueError, subprocess.SubprocessError):
                live = False
            if live:
                return
        self._uncertain(job_id, "Dispatch ownership was lost; execution may have started. No automatic replay; inspect the run and worktree")

    def _uncertain(self, job_id, reason):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._job(job_id, db)
            if row["state"] not in TERMINAL and row["state"] != "uncertain":
                db.execute("UPDATE jobs SET state='uncertain',reason=?,updated_at=? WHERE job_id=?", (reason, _now(), job_id))
                self._event(db, job_id, "uncertain", {"reason": reason})
            db.commit()

    def tick(self):
        """Reconcile and reserve capacity atomically, then launch outside the DB."""
        with self._db() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE state IN ('dispatching','running','cancelling','uncertain')")]
        for row in rows:
            self._reconcile(row)
        return self._dispatch_queued()

    def _dispatch_queued(self):
        reserved = []
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("SELECT request FROM jobs WHERE state IN ('dispatching','running','cancelling','uncertain')").fetchall()
            capacity = max(0, self.max_running - len(active))
            desktop_profiles = {"observe", "desktop", "browser", "full"}
            desktop_busy = any(json.loads(row["request"])["profile"] in desktop_profiles for row in active)
            queued = db.execute("SELECT job_id,request FROM jobs WHERE state='queued' ORDER BY created_at LIMIT 100").fetchall()
            for row in queued:
                if not capacity:
                    break
                desktop = json.loads(row["request"])["profile"] in desktop_profiles
                if desktop and desktop_busy:
                    continue
                desktop_busy = desktop_busy or desktop
                capacity -= 1
                job_id = row["job_id"]
                db.execute("UPDATE jobs SET state='dispatching',dispatch_time=?,updated_at=? WHERE job_id=?", (time.time(), _now(), job_id))
                self._event(db, job_id, "dispatching")
                reserved.append(job_id)
            db.commit()
        for job_id in reserved:
            try:
                self._launch(job_id)
            except OSError:
                self._terminal(job_id, "failed", "Detached worker could not be launched; no runner was started")
        return {"dispatched": reserved}

    def _launch(self, job_id):
        directory = self._directory(job_id)
        with (directory / "worker.log").open("ab") as output:
            (directory / "worker.log").chmod(0o600)
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "worker", str(self.state_dir), job_id],
                                       cwd=self.harness_root, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                       start_new_session=True, close_fds=True)
        # Reap only our direct child; no PID-based signals or central daemon.
        threading.Thread(target=process.wait, daemon=True).start()

    def wait(self, job_id, cursor=0, timeout=0):
        if type(cursor) is not int or cursor < 0:
            raise ValueError("cursor must be a nonnegative integer")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 <= timeout <= 30:
            raise ValueError("wait timeout must be between 0 and 30 seconds")
        deadline = time.monotonic() + timeout
        while True:
            # Waiting never performs subprocess work or reconciles other jobs.
            # SQLite contention is bounded by this same caller deadline.
            with self._db(timeout=min(0.1, max(0, deadline - time.monotonic()))) as db:
                row = self._job(job_id, db)
                events = [dict(value) for value in db.execute("SELECT cursor,at,type,data FROM events WHERE job_id=? AND cursor>? ORDER BY cursor LIMIT 51", (job_id, cursor))]
            more = len(events) > 50
            events = events[:50]
            for event in events:
                event["data"] = json.loads(event["data"])
            if events or row["state"] in TERMINAL or row["state"] == "uncertain" or time.monotonic() >= deadline:
                return {**self._summary(row), "events": events, "cursor": events[-1]["cursor"] if events else cursor, "has_more": more}
            time.sleep(min(0.2, max(0, deadline - time.monotonic())))

    def result(self, job_id):
        row = self._job(job_id)
        request = json.loads(row["request"])
        result = json.loads(row["result"]) if row["result"] else None
        return {**self._summary(row), "result": result,
                "provenance": {"source_workdir": request["workdir"], "execution_workdir": row["execution_workdir"],
                               "base_commit": request.get("base_commit"), "model": request["model"],
                               "selected_model": request["selected_model"],
                               "only_tools": request["only_tools"], "request_sha256": row["fingerprint"],
                               "resolved_request_sha256": hashlib.sha256(row["request"].encode()).hexdigest()},
                "acceptance_criteria": request["acceptance_criteria"][:2048],
                "acceptance_criteria_truncated": len(request["acceptance_criteria"]) > 2048,
                "evidence_directory": str(self._directory(job_id)), "filesystem_not_sandbox": True}

    def cancel(self, job_id):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._job(job_id, db)
            if row["state"] not in TERMINAL and not row["cancel_requested"]:
                state = "cancelled" if row["state"] == "queued" else "uncertain" if row["state"] == "uncertain" else "cancelling"
                db.execute("UPDATE jobs SET cancel_requested=1,state=?,updated_at=? WHERE job_id=?", (state, _now(), job_id))
                self._event(db, job_id, "cancel_requested", {"state": state})
            db.commit()
        return self._summary(self._job(job_id))

    def resolve_uncertain(self, job_id, *, reason, evidence_paths):
        """Host-operator attestation releases a slot; never available as MCP tool.

        This records manual inspection, not independent task success, and never
        resumes/replays a job. A new job requires a new idempotency key.
        """
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000 or "\0" in reason:
            raise ValueError("Resolution requires a nonempty explanation of at most 2000 characters")
        if not isinstance(evidence_paths, (list, tuple)) or not 1 <= len(evidence_paths) <= 8:
            raise ValueError("Resolution requires 1..8 existing evidence files within this job or run")
        row = self._job(job_id)
        if row["state"] != "uncertain":
            raise ValueError("Only uncertain jobs can be resolved by the host operator")
        directory = self._directory(job_id)
        roots = (directory, self.harness_root / ".runs" / row["run_id"])
        evidence = []
        for value in evidence_paths:
            path = Path(value).expanduser()
            canonical = path.resolve(strict=True)
            if (path.is_symlink() or not canonical.is_file() or canonical.stat().st_size > 1048576
                    or not any(root == canonical or root in canonical.parents for root in roots)):
                raise ValueError("Resolution evidence must be bounded regular files within this job or run")
            evidence.append({"path": str(canonical), "sha256": hashlib.sha256(canonical.read_bytes()).hexdigest()})
        lease = _lease(directory / "worker.lock")
        if lease is None:
            raise ValueError("Cannot resolve while a job worker or runner still owns its lease")
        try:
            if self._execution_held(row):
                raise ValueError("Cannot resolve while task descendants still hold execution ownership")
            status_path = self.harness_root / ".runs" / row["run_id"] / "status.json"
            if status_path.exists():
                try:
                    observed = subprocess.run([*self.runner_command, "status", row["run_id"]], cwd=self.harness_root,
                                              capture_output=True, text=True, timeout=5)
                    status = json.loads(observed.stdout)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    raise ValueError("Cannot establish runner status; repair/inspect its evidence first") from error
                if observed.returncode != 0 or not isinstance(status, dict) or "controller_live" not in status:
                    raise ValueError("Cannot establish runner status; repair/inspect its evidence first")
                if status["controller_live"] is not False:
                    raise ValueError("Cannot resolve while the runner controller remains live")
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                current = self._job(job_id, db)
                if current["state"] != "uncertain":
                    raise ValueError("Job state changed during resolution; inspect its current state")
                result = {"process_status": "uncertain", "task_outcome": "unverified",
                          "independently_accepted": False, "uncertainty_retained": True,
                          "operator_resolution": {"reason": reason, "evidence": evidence, "at": _now()},
                          "replayed": False}
                db.execute("UPDATE jobs SET state='resolved_uncertain',reason=?,result=?,updated_at=? WHERE job_id=?",
                           (reason, _json(result), _now(), job_id))
                self._event(db, job_id, "resolved_uncertain", {"uncertainty_retained": True, "reason": reason})
                db.commit()
        finally:
            lease.close()
        return self._summary(self._job(job_id))

    def _prepare_workdir(self, request, directory):
        source = Path(request["workdir"]).resolve(strict=True)
        if not self._inside_roots(source):
            raise ValueError("Workspace no longer resolves inside its allowed root")
        if request["mode"] != "edit":
            return source
        repo = Path(request["repository"]).resolve(strict=True)
        if not self._inside_roots(repo) or _git(repo, "rev-parse", "HEAD") != request["source_head"]:
            raise ValueError("Source repository changed since submission")
        if _git(repo, "status", "--porcelain", "--untracked-files=all"):
            raise ValueError("Source repository became dirty before dispatch")
        destination = self.state_dir / "worktrees" / directory.name
        destination.parent.mkdir(mode=0o700, exist_ok=True)
        _git(repo, "worktree", "add", "--detach", str(destination), request["base_commit"])
        return destination / request["repository_subdirectory"]

    def work(self, job_id):
        """Detached entry point. A second worker can never launch the same job."""
        directory = self._directory(job_id)
        lease = _lease(directory / "worker.lock")
        if lease is None:
            return
        try:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = self._job(job_id, db)
                if row["state"] not in {"dispatching", "cancelling"} or row["launch_intent"]:
                    db.commit()
                    return
                if row["cancel_requested"]:
                    db.commit()
                    self._terminal(job_id, "cancelled", "Cancelled before runner launch")
                    return
                # Claim before any worktree mutation: a crash during setup also
                # requires inspection rather than duplicate setup or execution.
                db.execute("UPDATE jobs SET launch_intent=1,worker_pid=?,updated_at=? WHERE job_id=?", (os.getpid(), _now(), job_id))
                self._event(db, job_id, "worker_started")
                db.commit()
            request = json.loads(row["request"])
            launched = False
            try:
                workdir = self._prepare_workdir(request, directory)
                task = request["task"]
                if request["acceptance_criteria"]:
                    task += "\n\nAcceptance criteria (the coordinator verifies independently):\n" + request["acceptance_criteria"]
                _write_private(directory / "task.md", task)
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    current = self._job(job_id, db)
                    db.execute("UPDATE jobs SET execution_workdir=?,updated_at=? WHERE job_id=?", (str(workdir), _now(), job_id))
                    db.commit()
                if current["cancel_requested"]:
                    self._terminal(job_id, "cancelled", "Cancelled before runner launch; any prepared worktree is retained")
                    return
                command = [*self.runner_command, "run", "--run-id", row["run_id"], "--task-file", str(directory / "task.md"),
                           "--workdir", str(workdir), "--profile", request["profile"],
                           "--only-tools", ",".join(request["only_tools"]), "--timeout", str(request["timeout"]),
                           "--max-turns", str(request["max_turns"])]
                command.extend(["--model", request["selected_model"]])
                with (directory / "runner.stdout").open("wb") as output, (directory / "runner.stderr").open("wb") as errors:
                    (directory / "runner.stdout").chmod(0o600)
                    (directory / "runner.stderr").chmod(0o600)
                    # The runner inherits the same flock description. If this
                    # supervisor dies during Popen/identity publication, its live
                    # child still reserves the lease without trusting a PID.
                    execution = _lease(directory / "execution.lock")
                    if execution is None:
                        raise ValueError("Execution ownership is already held")
                    receipt_fd = None
                    try:
                        contract = {"schema_version": 1, "run_id": row["run_id"], "request_sha256": row["fingerprint"],
                                    "resolved_request_sha256": hashlib.sha256(row["request"].encode()).hexdigest(),
                                    "nonce": secrets.token_hex(32)}
                        _write_private(directory / "launch-contract.json", _json(contract))
                        receipt_fd = os.open(directory / "prelaunch-failure.json",
                                             os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(directory_fd)
                        finally:
                            os.close(directory_fd)
                        environment = os.environ.copy()
                        environment[launch_lifetime.LEASE_ENV] = launch_lifetime.lease_manifest(
                            row["run_id"], (lease.fileno(), execution.fileno()))
                        environment[launch_lifetime.RECEIPT_ENV] = launch_lifetime.receipt_manifest(receipt_fd, contract)
                        process = subprocess.Popen(command, cwd=self.harness_root, stdin=subprocess.DEVNULL,
                                                   stdout=output, stderr=errors, start_new_session=True, env=environment,
                                                   close_fds=True, pass_fds=(lease.fileno(), execution.fileno(), receipt_fd))
                        launched = True
                    finally:
                        # Close-only: unlocking a shared flock would release a
                        # surviving descendant's ownership after a runner crash.
                        execution.close()
                        if receipt_fd is not None:
                            os.close(receipt_fd)
                    with self._db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        current = self._job(job_id, db)
                        state = "cancelling" if current["cancel_requested"] else "running"
                        changed = db.execute("UPDATE jobs SET state=?,runner_pid=?,updated_at=? WHERE job_id=? AND state IN ('dispatching','cancelling')",
                                             (state, process.pid, _now(), job_id)).rowcount
                        if changed:
                            self._event(db, job_id, "runner_started", {"run_id": row["run_id"]})
                        db.commit()
                    while process.poll() is None:
                        current = self._job(job_id)
                        if current["cancel_requested"]:
                            self._reconcile(current)
                        time.sleep(0.15)
                    _write_private(directory / "runner-exit.json", _json({"run_id": row["run_id"], "exit_code": process.returncode}))
                    current = self._job(job_id)
                    evidence = self._run_evidence(current)
                    if evidence and evidence["finished"]:
                        self._reconcile(current, owned_exit_code=process.returncode)
                    else:
                        prelaunch = self._prelaunch_failure(current)
                        if prelaunch is not None and process.returncode != 0 and not self._execution_held(current):
                            prelaunch.update(runner_exit_observed=True, runner_exit_code=process.returncode)
                            self._terminal(job_id, "failed", "Runner rejected configuration before any task launch", prelaunch)
                        else:
                            self._uncertain(job_id, "Runner exited without verified final evidence; descendants or partial actions may remain")
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                current = self._job(job_id)
                if launched or current["runner_pid"] is not None:
                    self._uncertain(job_id, "Worker supervision failed after runner launch; inspect retained run before retrying")
                else:
                    self._terminal(job_id, "failed", "Job setup failed before runner launch: " + type(error).__name__)
        finally:
            lease.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["worker"])
    parser.add_argument("state_dir", type=Path)
    parser.add_argument("job_id")
    args = parser.parse_args()
    Store.reopen(args.state_dir).work(args.job_id)


if __name__ == "__main__":
    main()
