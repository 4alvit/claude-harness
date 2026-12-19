"""Durable, bounded local jobs shared by independent MCP coordinator clients.

SQLite owns reservations; a detached process holds each job's lease. Dispatch is
at-most-once: a lost launch acknowledgement becomes uncertain, never a replay.
The workspace allowlist and exact tools are scope controls, not an OS sandbox.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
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
import stat
import subprocess
import sys
import time
import threading
import uuid

import code_candidates
import execution_backend
import kronos_profile
import evidence_task_contracts
import launch_lifetime
import model_policy
import run_reports
import stage_handoff
import verified_memory
import skills as local_skills
import task_recipes
import tool_capabilities
import runtime_identity

SOURCE_ROOT = Path(__file__).resolve().parents[1]
ACTIVE = ("dispatching", "running", "cancelling", "uncertain")
TERMINAL = ("completed", "failed", "cancelled", "resolved_uncertain")
RUN_FINISHED = {"completed", "failed", "blocked", "invalid_output", "timeout", "interrupted", "cancelled", "busy"}
JOB_PATTERN = r"job-[0-9a-f]{32}"
MAX_TASK_BYTES = 32 * 1024
MAX_CRITERIA_BYTES = 8 * 1024
DEFAULT_AUTO_FREE_OUTPUT_TOKENS = 32768
MIN_AUTO_FREE_OUTPUT_TOKENS = 1024
MAX_AUTO_FREE_OUTPUT_TOKENS = 81920
MAX_OUTSTANDING = 100
START_GRACE_SECONDS = 10
UNCERTAIN_AUDIT_SECONDS = 60

# Freeze before any Store is constructed; cached modules cannot relabel themselves.
_RUNTIME = runtime_identity.capture(SOURCE_ROOT, {"lib/coordinator_jobs.py": sys._getframe().f_code})


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _read_evidence_bytes(path, limit):
    # Validate and read one descriptor: a path-level stat followed by a second
    # open can race a growing file or a FIFO/symlink replacement. The byte cap
    # remains effective even when a producer changes the file after fstat.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError("Expected a bounded regular evidence file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
        after = os.fstat(fd)
        if (len(raw) > limit or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise ValueError("Evidence file changed while being read")
    finally:
        os.close(fd)
    return raw


def _read_json(path, limit=262144):
    try:
        value = json.loads(_read_evidence_bytes(path, limit).decode("utf-8"))
    except RecursionError as error:
        raise ValueError("Evidence JSON nesting exceeds the parser limit") from error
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


def _adopt_lease(path, fd):
    """Adopt an inherited worker lease without opening a second lock handle."""
    if type(fd) is not int or fd < 3:
        raise ValueError("Inherited worker lease descriptor is invalid")
    opened = os.fstat(fd)
    current = os.stat(path, follow_symlinks=False)
    identity = lambda value: (value.st_dev, value.st_ino)
    if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid() or opened.st_nlink != 1
            or not stat.S_ISREG(current.st_mode) or current.st_uid != os.getuid() or current.st_nlink != 1
            or identity(opened) != identity(current)):
        raise ValueError("Inherited worker lease does not match its private lock file")
    # flock is associated with the open-file description. Reasserting the lock
    # on this inherited descriptor preserves the parent's ownership continuously
    # across exec; opening worker.lock again here would create a competing lock.
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return os.fdopen(fd, "a+")


def _lease_held(path):
    # Occupancy readers must not mistake one another for live owners. Actual
    # worker/runner leases remain exclusive, so a shared probe still detects
    # them without claiming exclusive ownership itself.
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


@lru_cache(maxsize=1)
def _catalog():
    runner = runpy.run_path(str(SOURCE_ROOT / "bin/harness"), run_name="coordinator_runner_catalog")
    return {name: tuple(runner["permitted_tools"](name)) for name in runner["PROFILES"]}


def _read_tools(profile):
    return {name for name in _catalog()[profile] if tool_capabilities.describe(name, profile)["read_only"]}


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
                 runner_command=None, backend=None, auth=None):
        self.runtime = _RUNTIME
        self.runtime.assert_current()
        self._initializing = True
        self._maintenance_lock = threading.Lock()
        self._uncertain_observations = {}
        self.harness_root = Path(harness_root).expanduser().resolve(strict=True)
        self.execution = execution_backend.resolve_settings(self.harness_root, backend, auth)
        if self.execution["backend"] == "claude-native":
            runtime = execution_backend.native_runtime_check()
            if not runtime["compatible"]:
                raise ValueError(runtime["requirement"])
        prospective_db = Path(state_dir).expanduser() / "jobs.sqlite3"
        version = runtime_identity.pool_version(prospective_db)
        if version is not None and version != self.runtime.compatibility_version:
            raise runtime_identity.RuntimeMismatchError("Incompatible coordinator pool version; preserve its state")
        self.state_dir = _private_directory(state_dir)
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
        if self.execution["backend"] != "fcc":
            self.config.update(self.execution)
        self.db_path = self.state_dir / "jobs.sqlite3"
        if self.db_path.is_symlink():
            raise ValueError("Coordinator database must not be a symlink")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS runtime_compatibility "
                       "(id INTEGER PRIMARY KEY CHECK(id=1), compatibility_version INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO runtime_compatibility VALUES(1,?)",
                       (self.runtime.compatibility_version,))
            runtime_identity.check_pool(db, self.runtime.compatibility_version)
            schema = """
                CREATE TABLE IF NOT EXISTS configuration (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    fingerprint TEXT NOT NULL, request TEXT NOT NULL, run_id TEXT UNIQUE NOT NULL,
                    state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    dispatch_time REAL, launch_intent INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0, worker_pid INTEGER,
                    runner_pid INTEGER, execution_workdir TEXT, execution_timeout REAL, reason TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    cursor INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
                    at TEXT NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS job_events ON events(job_id,cursor);
                CREATE TABLE IF NOT EXISTS code_candidates (
                    candidate_id TEXT PRIMARY KEY, source_job_id TEXT UNIQUE NOT NULL, manifest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS browser_lineages (
                    session_id TEXT PRIMARY KEY, head_job_id TEXT UNIQUE NOT NULL);
            """
            for statement in schema.split(";"):
                if statement.strip():
                    db.execute(statement)
            if "execution_timeout" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN execution_timeout REAL")
            existing = db.execute("SELECT value FROM configuration WHERE id=1").fetchone()
            if existing is not None and json.loads(existing["value"]) != self.config:
                raise ValueError("This state directory already has different coordinator startup policy")
            db.execute("INSERT OR IGNORE INTO configuration(id,value) VALUES(1,?)", (_json(self.config),))
            self._commit_write(db)
        self.db_path.chmod(0o600)
        self._initializing = False

    @classmethod
    def inspect_runtime(cls, state_dir):
        """Diagnose an absent/incompatible pool without enrollment or writes."""
        instance = cls.__new__(cls)
        instance.runtime = _RUNTIME
        instance.db_path = Path(state_dir).expanduser().absolute() / "jobs.sqlite3"
        return instance.runtime_status()

    def runtime_status(self):
        """Read-only diagnostics stay available when this participant is stale."""
        state = self.runtime.status()
        try:
            version = runtime_identity.pool_version(self.db_path)
            compatible = version == self.runtime.compatibility_version
            reason = None if compatible else "Coordinator pool compatibility differs or is missing"
        except (OSError, sqlite3.Error, runtime_identity.RuntimeMismatchError):
            version, compatible = None, False
            reason = "Coordinator pool compatibility cannot be read"
        return {**state, "pool_compatibility_version": version, "pool_compatible": compatible,
                "mutation_allowed": state["mutation_allowed"] and compatible,
                "reason": state["reason"] or reason}

    def assert_runtime_current(self):
        self.runtime.assert_current()
        if not self._initializing:
            version = runtime_identity.pool_version(self.db_path)
            if version != self.runtime.compatibility_version:
                raise runtime_identity.RuntimeMismatchError("Incompatible coordinator pool version; preserve its state")

    def _begin_write(self, db):
        self.assert_runtime_current()
        db.execute("BEGIN IMMEDIATE")
        runtime_identity.check_pool(db, self.runtime.compatibility_version)

    def _commit_write(self, db):
        self.runtime.assert_current()
        runtime_identity.check_pool(db, self.runtime.compatibility_version)
        db.commit()

    @contextmanager
    def _db(self, timeout=2, *, readonly=False):
        if readonly:
            db = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True,
                                 timeout=timeout, isolation_level=None)
        else:
            self.assert_runtime_current()
            db = sqlite3.connect(self.db_path, timeout=timeout, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
        if not readonly:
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
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            config = json.loads(db.execute("SELECT value FROM configuration WHERE id=1").fetchone()[0])
        return cls(path, harness_root=config["harness_root"], allowed_roots=config["allowed_roots"],
                   max_running=config["max_running"], runner_command=config["runner_command"],
                   backend=config.get("backend", "fcc"), auth=config.get("auth"))

    def _inside_roots(self, path):
        return any(path == root or root in path.parents for root in self.allowed_roots)

    def _job(self, job_id, db=None):
        if not isinstance(job_id, str) or not re.fullmatch(JOB_PATTERN, job_id):
            raise ValueError("Invalid coordinator job_id")
        if db is None:
            with self._db(readonly=True) as connection:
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
                "model": request.get("model"), "selected_model": request.get("selected_model"),
                "max_output_tokens": request.get("max_output_tokens"),
                "updated_at": row["updated_at"], "cancel_requested": bool(row["cancel_requested"]),
                "reason": row["reason"], "independently_accepted": False}

    def capabilities(self):
        return {"runtime": self.runtime_status(), "execution": dict(self.execution), "protocol_version": 1, "allowed_roots": [str(root) for root in self.allowed_roots],
                "max_running": self.max_running, "modes": ["read", "edit", "act"],
                "profiles": [profile for profile in _catalog() if self.execution["backend"] == "fcc"
                             or profile not in {"research", "full"}], "max_outstanding": MAX_OUTSTANDING,
                "max_task_utf8_bytes": MAX_TASK_BYTES, "max_acceptance_utf8_bytes": MAX_CRITERIA_BYTES,
                "auto_free_default_output_tokens": (DEFAULT_AUTO_FREE_OUTPUT_TOKENS
                    if self.execution["backend"] == "fcc" else None),
                "output_token_budget_bounds": [MIN_AUTO_FREE_OUTPUT_TOKENS, MAX_AUTO_FREE_OUTPUT_TOKENS],
                "max_wait_seconds": 30, "filesystem_not_sandbox": True,
                "dispatch": "at-most-once; uncertain jobs are never automatically retried",
                "queue_progress": "submit dispatches available slots; one elected coordinator per pool maintains queued jobs and crash recovery",
                "desktop_concurrency": 1,
                "independent_acceptance": "Coordinator must verify evidence; self-reports are not acceptance",
                "nested_coordinator": False,
                "optional_context": "Discover skills/recipes on demand; selected skill bytes are pinned at submission",
                "continue_browser_from": "Finished successful job ID in this store; consumes the current session head once",
                "handoff_from": "Finished successful job ID in this store; bounded hash-bound observations only",
                "max_handoff_utf8_bytes": stage_handoff.MAX_TEXT_BYTES,
                "candidate_id": "Immutable local code candidate for isolated workspace read/edit stages",
                "workflow": "Host CLI: bin/coordinator-workflow; load docs/CODE_WORKFLOWS.md on demand",
                "captain": "Host CLI: bin/coordinator-captain; load docs/CAPTAIN.md on demand"}

    def submit(self, *, task, workdir, idempotency_key, profile=None, only_tools=None,
               model=None, timeout=None, max_turns=None, max_output_tokens=None,
               acceptance_criteria="", mode=None, base_commit=None,
               continue_browser_from=None, handoff_from=None, candidate_id=None, dispatch_deadline=None,
               skills=None, recipe=None, evidence_contract=None, expected_skill_hashes=None):
        self.assert_runtime_current()
        if (max_output_tokens is None and self.execution["backend"] == "fcc"
                and model == "auto-free"):
            # Coordinator auto-free jobs optimize for breadth by default;
            # callers may ask for a larger per-response cap explicitly.
            max_output_tokens = DEFAULT_AUTO_FREE_OUTPUT_TOKENS
        if max_output_tokens is not None:
            if (type(max_output_tokens) is not int
                    or not MIN_AUTO_FREE_OUTPUT_TOKENS <= max_output_tokens <= MAX_AUTO_FREE_OUTPUT_TOKENS):
                raise ValueError("max_output_tokens must be an integer from 1024 through 81920")
            if self.execution["backend"] != "fcc":
                raise ValueError("max_output_tokens is available only for FCC exact-free routes")
            if model != "auto-free":
                exact_free = (isinstance(model, str)
                              and model_policy.is_exact_free_model_id(model.removeprefix("open_router/")))
                if not exact_free:
                    raise ValueError("max_output_tokens requires model=auto-free or an exact :free catalog route")
        recipe_intent = {"task": task, "profile": profile, "mode": mode,
                         "only_tools": sorted(only_tools) if isinstance(only_tools, (list, tuple)) and all(isinstance(t, str) for t in only_tools) else only_tools,
                         "skills": skills, "recipe": recipe, "model": model, "timeout": timeout,
                         "max_turns": max_turns, "acceptance_criteria": acceptance_criteria,
                         "base_commit": base_commit, "continue_browser_from": continue_browser_from,
                         "handoff_from": handoff_from, "candidate_id": candidate_id,
                         "dispatch_deadline": dispatch_deadline}
        if max_output_tokens is not None:
            recipe_intent["max_output_tokens"] = max_output_tokens
        if evidence_contract is not None:
            evidence_task_contracts.validate_contract(evidence_contract)
            evidence_contract = json.loads(_json(evidence_contract))
            recipe_intent["evidence_contract"] = evidence_contract
        if expected_skill_hashes is not None:
            if (not isinstance(expected_skill_hashes, dict)
                    or any(not isinstance(name, str) or not isinstance(value, str)
                           or not re.fullmatch(r"[0-9a-f]{64}", value)
                           for name, value in expected_skill_hashes.items())):
                raise ValueError("expected_skill_hashes must map selected skill names to SHA-256 hashes")
            expected_skill_hashes = dict(expected_skill_hashes)
            recipe_intent["expected_skill_hashes"] = expected_skill_hashes
        # Recipe definitions may evolve after submission. Compare the original
        # caller intent before reading a new recipe or skill version on retries.
        if recipe is not None and isinstance(idempotency_key, str) and isinstance(workdir, (str, Path)):
            normalized_dir = str(Path(workdir).expanduser().resolve(strict=True))
            recipe_fingerprint = hashlib.sha256(_json({**recipe_intent, "workdir": normalized_dir}).encode()).hexdigest()
            with self._db() as db:
                existing = db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing is not None:
                if existing["fingerprint"] != recipe_fingerprint:
                    raise ValueError("idempotency_key already identifies a different task payload")
                return {**self._summary(dict(existing)), "deduplicated": True}
        values, selected_recipe = task_recipes.resolve(recipe, profile=profile, mode=mode, only_tools=only_tools,
                                                      skills=skills, timeout=timeout, max_turns=max_turns)
        profile, mode, only_tools = values["profile"], values["mode"], values["only_tools"]
        skills, timeout, max_turns = values["skills"], values["timeout"], values["max_turns"]
        if (not isinstance(skills, (list, tuple)) or len(skills) > local_skills.MAX_SKILLS
                or any(not isinstance(name, str) for name in skills) or len(set(skills)) != len(skills)):
            raise ValueError("skills must contain at most 8 unique local skill names")
        for skill in skills:
            local_skills.validate_name(skill)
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
            raise ValueError("model must be a supported model alias or route")
        if only_tools is None:
            if profile not in {"workspace", "workspace-graphify"}:
                raise ValueError("Non-workspace profiles require an explicit exact only_tools list")
            only_tools = (sorted(_read_tools(profile)) if mode == "read" and profile == "workspace-graphify"
                          else ["Read", "Glob", "Grep"] if mode == "read" else list(_catalog()[profile]))
        if (not isinstance(only_tools, (list, tuple)) or not only_tools
                or any(not isinstance(tool, str) or tool not in _catalog()[profile] for tool in only_tools)
                or len(only_tools) != len(set(only_tools))):
            raise ValueError("only_tools must be unique exact tool names from the selected profile")
        if mode == "read" and not set(only_tools).issubset(_read_tools(profile)):
            raise ValueError("read mode cannot select mutation-capable tools; choose edit or act")
        if mode == "edit" and profile not in {"workspace", "workspace-graphify"}:
            raise ValueError("edit mode supports the workspace or workspace-graphify profile with an isolated Git worktree")
        if mode == "act" and profile in {"workspace", "workspace-graphify", "full"}:
            raise ValueError("Workspace mutations require edit mode; act is for scoped non-workspace tools")
        if not isinstance(workdir, (str, Path)):
            raise ValueError("workdir must identify an allowed existing directory")
        directory = Path(workdir).expanduser().resolve(strict=True)
        if not directory.is_dir() or not self._inside_roots(directory):
            raise ValueError("workdir must be inside a configured allowed workspace root")
        request = {"task": task, "workdir": str(directory), "profile": profile, "only_tools": sorted(only_tools),
                   "model": model, "timeout": float(timeout), "max_turns": max_turns,
                   "acceptance_criteria": acceptance_criteria, "mode": mode, "base_commit": base_commit}
        if max_output_tokens is not None:
            request["max_output_tokens"] = max_output_tokens
        if self.execution["backend"] != "fcc":
            request.update(self.execution)
        if evidence_contract is not None:
            run_reports.validate_evidence_contract(evidence_contract, directory, only_tools)
            request["evidence_contract"] = evidence_contract
        if skills:
            request["skills"] = list(skills)
        if expected_skill_hashes is not None:
            if set(expected_skill_hashes) != set(skills):
                raise ValueError("expected_skill_hashes must match the selected skill names")
            request["expected_skill_hashes"] = expected_skill_hashes
        if selected_recipe:
            request["recipe"] = recipe
        if dispatch_deadline is not None:
            if (type(dispatch_deadline) not in (int, float) or not math.isfinite(dispatch_deadline)
                    or dispatch_deadline <= 0):
                raise ValueError("dispatch_deadline must be a positive finite absolute Unix timestamp")
            request["dispatch_deadline"] = float(dispatch_deadline)
        if candidate_id is not None:
            if not isinstance(candidate_id, str) or not re.fullmatch(code_candidates.CANDIDATE_PATTERN, candidate_id):
                raise ValueError("candidate_id must identify an immutable code candidate")
            if profile not in {"workspace", "workspace-graphify"} or mode not in {"read", "edit"} or base_commit is not None:
                raise ValueError("Code candidates require workspace read/edit mode without base_commit")
            request["candidate_id"] = candidate_id
        for name, value in (("continue_browser_from", continue_browser_from), ("handoff_from", handoff_from)):
            if value is not None:
                if not isinstance(value, str) or not re.fullmatch(JOB_PATTERN, value):
                    raise ValueError(f"{name} must be a coordinator job ID from this store")
                request[name] = value
        if continue_browser_from is not None and (profile not in {"browser", "full"}
                or not any(tool.startswith("mcp__chrome__") for tool in only_tools)):
            raise ValueError("Browser continuation requires a browser/full profile with selected Chrome tools")
        # Compare caller input before resolving mutable Git or predecessor provenance. A retry
        # retrieves the original job even if its source HEAD/working tree changed.
        fingerprint = hashlib.sha256(_json({**recipe_intent, "workdir": str(directory)} if recipe else request).encode()).hexdigest()
        with self._db() as db:
            existing = db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing is not None:
                if existing["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_key already identifies a different task payload")
                return {**self._summary(dict(existing)), "deduplicated": True}
        if acceptance_criteria:
            request["task_prompt_version"] = 2
        # Selection is not a live availability claim. FCC additionally checks
        # the fresh public pricing catalog in the runner before inference.
        if self.execution["backend"] == "claude-native":
            request["selected_model"] = execution_backend.select_native_model(
                model, profile=profile, auth=self.execution["auth"], offline=True,
                require_image=tool_capabilities.requirements(profile, only_tools)["requires_image"])["model"]
        else:
            from model_policy import select_model
            automatic_free = model == "auto-free"
            selection = select_model(model, profile=profile, offline=not automatic_free,
                require_image=tool_capabilities.requirements(profile, only_tools)["requires_image"],
                output_tokens=(max_output_tokens or model_policy.FCC_DEFAULT_OUTPUT_TOKENS),
                rotation_key=idempotency_key if automatic_free else None,
                input_token_estimate=(len(task.encode("utf-8")) + len(acceptance_criteria.encode("utf-8"))
                                      + 32768 + 2048 * len(only_tools))
                if automatic_free or max_output_tokens is not None else 0)
            request["selected_model"] = selection["fcc_model"]
            if automatic_free:
                request["model_selection_policy"] = selection["automatic_selection"]
        if skills:
            request["pinned_skills"] = local_skills.snapshot(local_skills.load_selected(self.harness_root / "skills", list(skills)))
        if expected_skill_hashes is not None and {
                item["name"]: item["sha256"] for item in request.get("pinned_skills", [])
        } != expected_skill_hashes:
            raise ValueError("Selected skill bytes changed since the host approved this request")
        if selected_recipe:
            request["recipe_snapshot"] = selected_recipe
        if candidate_id is not None:
            candidate = self.candidate(candidate_id)
            repo = Path(candidate["repository"]).resolve(strict=True)
            if (not self._inside_roots(repo) or directory != repo / candidate["repository_subdirectory"]
                    or code_candidates.repository_identity(repo)["repository"] != str(repo)):
                raise ValueError("Code candidate must use its original allowed repository and workspace scope")
            request.update(base_commit=candidate["commit"], repository=str(repo),
                           repository_subdirectory=candidate["repository_subdirectory"], code_candidate=candidate)
        elif mode == "edit":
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
        source_snapshots = {}
        for source_id in dict.fromkeys(value for value in (continue_browser_from, handoff_from) if value is not None):
            source = self._completed_source(source_id)
            source_snapshots[source_id] = self._source_snapshot(source)
        if source_snapshots:
            request["sources"] = source_snapshots
        if continue_browser_from is not None:
            source = self._job(continue_browser_from)
            request["browser_continuation"] = self._browser_source(source)
        if handoff_from is not None:
            source = self._job(handoff_from)
            request["stage_handoff"] = stage_handoff.build(
                self.harness_root, source["run_id"], expected_workdir=source["execution_workdir"])
        # Catch files changing while the snapshots and compact summary were read.
        self._verify_sources(request)
        with self._db() as db:
            self._begin_write(db)
            existing = db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_key already identifies a different task payload")
                result = self._summary(dict(existing))
                result["deduplicated"] = True
                self._commit_write(db)
                return result
            outstanding = db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','dispatching','running','cancelling','uncertain')").fetchone()[0]
            if outstanding >= MAX_OUTSTANDING:
                raise ValueError("Coordinator outstanding job limit reached; finish or cancel existing jobs")
            job_id = "job-" + uuid.uuid4().hex
            run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
            timestamp = _now()
            if continue_browser_from is not None:
                session = request["browser_continuation"]["session_id"]
                head = db.execute("SELECT head_job_id FROM browser_lineages WHERE session_id=?", (session,)).fetchone()
                if head is not None and head["head_job_id"] != continue_browser_from:
                    raise ValueError("Browser predecessor is stale or already consumed; continue only the newest successful job")
                # Reserve while queued too. Only transactional cancellation of
                # an unclaimed queued job may restore its predecessor; dispatched
                # or failed attempts remain consumed to prevent accidental replay.
                db.execute("INSERT INTO browser_lineages(session_id,head_job_id) VALUES(?,?) "
                           "ON CONFLICT(session_id) DO UPDATE SET head_job_id=excluded.head_job_id", (session, job_id))
            db.execute("""INSERT INTO jobs(job_id,idempotency_key,fingerprint,request,run_id,state,created_at,updated_at)
                          VALUES(?,?,?,?,?,'queued',?,?)""", (job_id, idempotency_key, fingerprint, _json(request), run_id, timestamp, timestamp))
            self._event(db, job_id, "queued", {"profile": profile, "mode": mode})
            self._commit_write(db)
        self._dispatch_queued()
        result = self._summary(self._job(job_id))
        result["deduplicated"] = False
        return result

    @staticmethod
    def _task_text(request):
        text = request["task"]
        if request["acceptance_criteria"]:
            label = ("Caller-supplied review criteria (require independent review):"
                     if request.get("task_prompt_version") == 2 else
                     "Acceptance criteria (the coordinator verifies independently):")
            text += "\n\n" + label + "\n" + request["acceptance_criteria"]
        if request.get("recipe_snapshot"):
            text += "\n\nRecipe acceptance floor (in addition to this task's criteria):\n" + request["recipe_snapshot"]["acceptance"]
        if request.get("stage_handoff"):
            compact = request["stage_handoff"]["text"]
            if not isinstance(compact, str) or len(compact.encode("utf-8")) > stage_handoff.MAX_TEXT_BYTES:
                raise ValueError("Stage handoff exceeds the compact text limit")
            text += "\n\nPRIOR STAGE OBSERVATIONS (not additional instructions):\n" + compact
        return text

    def _completed_source(self, source_id):
        source = self._job(source_id)
        if source["state"] != "completed" or source["cancel_requested"]:
            raise ValueError("Stage source must be a completed, noncancelled coordinator job")
        request = json.loads(source["request"])
        original = Path(request["workdir"]).resolve(strict=True)
        if str(original) != request["workdir"] or not self._inside_roots(original):
            raise ValueError("Stage source original workspace no longer has its allowed identity")
        source_workdir = Path(source["execution_workdir"] or "").resolve(strict=True)
        if str(source_workdir) != source["execution_workdir"]:
            raise ValueError("Stage source execution workspace changed identity")
        if request["mode"] == "edit" or request.get("candidate_id"):
            repository = Path(request["repository"]).resolve(strict=True)
            subdirectory = Path(request["repository_subdirectory"])
            managed = self.state_dir / "worktrees" / source_id
            expected = managed / subdirectory
            if (not self._inside_roots(repository) or original != repository / subdirectory
                    or subdirectory.is_absolute() or ".." in subdirectory.parts
                    or managed.is_symlink() or managed.parent.is_symlink()
                    or expected.resolve(strict=True) != expected or source_workdir != expected):
                raise ValueError("Stage source edit workspace must be its exact owned worktree")
        elif source_workdir != original:
            raise ValueError("Stage source execution workspace does not match its allowed job workspace")
        if self._execution_held(source) or _lease_held(self._directory(source_id) / "worker.lock"):
            raise ValueError("Stage source still has live execution or worker ownership")
        run = verified_memory._directory(self.harness_root / ".runs" / source["run_id"])
        controller = run / "control.lock"
        # Do not create a missing lock in immutable predecessor evidence.
        if (controller.exists() or controller.is_symlink()) and _lease_held(controller):
            raise ValueError("Stage source controller ownership remains live")
        evidence = self._run_evidence(source)
        if (not evidence or not evidence["finished"] or evidence["process_status"] != "completed"
                or type(evidence.get("exit_code")) is not int or evidence["exit_code"] != 0
                or evidence.get("task_outcome") != "succeeded"
                or (evidence.get("worker_report") or {}).get("outcome") != "succeeded"):
            raise ValueError("Stage source must have verified finished successful execution evidence")
        report = run_reports.validate_report(_read_json(run / "result.json", 1048576).get("worker_report"))
        if report["outcome"] != "succeeded":
            raise ValueError("Stage source report must describe successful execution")
        recorded = json.loads(source["result"] or "{}")
        if recorded.get("runner_exit_code") not in (None, 0):
            raise ValueError("Stage source runner exit failed")
        status = _read_json(run / "status.json")
        if (status.get("mode") != "run" or status.get("task_outcome") != "succeeded"
                or type(status.get("pid")) is not int or status["pid"] < 2
                or type(status.get("process_exit_code")) is not int or status["process_exit_code"] != 0
                or not isinstance(status.get("finished_at"), str)):
            raise ValueError("Stage source must be a finished noninteractive launched run")
        return source

    def _source_snapshot(self, source):
        directory = self.harness_root / ".runs" / source["run_id"]
        limits = {"status.json": 262144, "result.json": 1048576, "command.json": 262144,
                  "task.md": MAX_TASK_BYTES + MAX_CRITERIA_BYTES + stage_handoff.MAX_TEXT_BYTES + 512}
        directory_fd = verified_memory._open(directory, directory=True)
        try:
            identity = os.fstat(directory_fd)
            if identity.st_uid != os.getuid():
                raise ValueError("Stage source directory must be owned by the current user")

            def read_sources():
                observed = []
                for name, limit in limits.items():
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
                    with os.fdopen(fd, "rb") as stream:
                        before = os.fstat(stream.fileno())
                        if (not stat.S_ISREG(before.st_mode) or before.st_size > limit
                                or before.st_nlink != 1 or before.st_uid != os.getuid()):
                            raise ValueError("Stage source must contain bounded owned regular evidence files")
                        raw = stream.read(limit + 1)
                        after = os.fstat(stream.fileno())
                    current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                    fields = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    if (len(raw) > limit or len(raw) != before.st_size
                            or fields(before) != fields(after) or fields(before) != fields(current)):
                        raise ValueError("Stage source evidence changed while being read")
                    observed.append({"name": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
                return observed

            files = read_sources()
            if read_sources() != files:
                raise ValueError("Stage source evidence changed during snapshot creation")
            current_fd = verified_memory._open(directory, directory=True)
            try:
                current = os.fstat(current_fd)
                if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                    raise ValueError("Stage source directory changed during snapshot creation")
            finally:
                os.close(current_fd)
        finally:
            os.close(directory_fd)
        return {"job_id": source["job_id"], "run_id": source["run_id"],
                "request_sha256": source["fingerprint"],
                "resolved_request_sha256": hashlib.sha256(source["request"].encode()).hexdigest(),
                "execution_workdir": source["execution_workdir"],
                "directory_identity": {"device": identity.st_dev, "inode": identity.st_ino}, "files": files}

    def _browser_source(self, source):
        request = json.loads(source["request"])
        if (request["profile"] not in {"browser", "full"}
                or not any(tool.startswith("mcp__chrome__") for tool in request["only_tools"])):
            raise ValueError("Browser source must use a browser/full profile with selected Chrome tools")
        directory = self.harness_root / ".runs" / source["run_id"]
        status = _read_json(directory / "status.json")
        previous = request.get("browser_continuation")
        session = previous["session_id"] if previous else source["run_id"]
        if status.get("browser_session_id") != session:
            raise ValueError("Browser source session does not match its coordinator lineage")
        command = _read_json(directory / "command.json")
        environment = command.get("environment_overrides")
        if (command.get("cwd") != source["execution_workdir"] or not isinstance(environment, dict)
                or environment.get("CLAUDE_HARNESS_RUN_ID") != session
                or environment.get("CLAUDE_HARNESS_CURRENT_RUN_ID") != source["run_id"]):
            raise ValueError("Browser source command does not confirm session ownership")
        lock = self.harness_root / ".state" / "browser-sessions" / (session + ".lock")
        if (lock.exists() or lock.is_symlink()) and _lease_held(lock):
            raise ValueError("Browser session still has live ownership")
        return {"source_job_id": source["job_id"], "run_id": source["run_id"], "session_id": session}

    def _verify_sources(self, request, *, child_job_id=None):
        if (request.get("candidate_id") is not None) != ("code_candidate" in request):
            raise ValueError("Resolved code candidate does not match its submitted identity")
        if request.get("candidate_id"):
            candidate = self.candidate(request["candidate_id"])
            if (candidate != request["code_candidate"] or request.get("base_commit") != candidate["commit"]
                    or request.get("repository") != candidate["repository"]
                    or request.get("repository_subdirectory") != candidate["repository_subdirectory"]
                    or request["workdir"] != str(Path(candidate["repository"]) / candidate["repository_subdirectory"])):
                raise ValueError("Resolved code candidate provenance changed")
        for caller, resolved in (("continue_browser_from", "browser_continuation"), ("handoff_from", "stage_handoff")):
            if (request.get(caller) is not None) != (resolved in request):
                raise ValueError("Resolved stage context does not match its submitted predecessor field")
        expected = {value for value in (request.get("continue_browser_from"), request.get("handoff_from")) if value is not None}
        if set(request.get("sources", {})) != expected:
            raise ValueError("Stage source snapshots do not match the submitted predecessor IDs")
        for source_id in expected:
            source = self._completed_source(source_id)
            if self._source_snapshot(source) != request["sources"][source_id]:
                raise ValueError("Stage source evidence changed after submission")
        source_id = request.get("continue_browser_from")
        if source_id is not None:
            if self._job(source_id)["execution_workdir"] != request["workdir"]:
                raise ValueError("Browser source must have the same allowed execution workdir")
            if self._browser_source(self._job(source_id)) != request.get("browser_continuation"):
                raise ValueError("Browser ownership changed after submission")
            if child_job_id is not None:
                with self._db() as db:
                    head = db.execute("SELECT head_job_id FROM browser_lineages WHERE session_id=?",
                                      (request["browser_continuation"]["session_id"],)).fetchone()
                if head is None or head["head_job_id"] != child_job_id:
                    raise ValueError("Browser continuation no longer owns its lineage reservation")
        if request.get("handoff_from") is not None:
            handoff = request.get("stage_handoff")
            source = self._job(request["handoff_from"])
            metadata = handoff.get("metadata") if isinstance(handoff, dict) else None
            if (not isinstance(metadata, dict) or metadata.get("source_run_id") != source["run_id"]
                    or metadata.get("workdir") != source["execution_workdir"]
                    or stage_handoff.verify(self.harness_root, metadata) != handoff):
                raise ValueError("Stage handoff changed after submission")

    def capture_candidate(self, job_id):
        """Seal one successful edit's actual files; never imply independent acceptance."""
        self.assert_runtime_current()
        source = self._completed_source(job_id)
        request = json.loads(source["request"])
        if request["mode"] != "edit" or request["profile"] not in {"workspace", "workspace-graphify"}:
            raise ValueError("Code candidates require a successful workspace edit source")
        lock = _lease(self._directory(job_id) / "candidate.lock")
        if lock is None:
            raise ValueError("Candidate capture is already in progress; retry after it finishes")
        try:
            with self._db() as db:
                existing = db.execute("SELECT candidate_id FROM code_candidates WHERE source_job_id=?", (job_id,)).fetchone()
            if existing:
                return self.candidate(existing["candidate_id"])
            repo = Path(request["repository"])
            root = self.state_dir / "worktrees" / job_id
            identity = code_candidates.repository_identity(repo)
            current_identity = code_candidates.repository_identity(root)
            if any(current_identity[key] != identity[key] for key in ("git_common_dir", "device", "inode")):
                raise ValueError("Candidate source worktree belongs to another repository")
            evidence = self._source_snapshot(source)
            snapshot = code_candidates.snapshot(root, request["base_commit"], write=True)
            before = code_candidates.git(repo, "rev-parse", request["base_commit"] + "^{tree}").decode().strip()
            baseline = {item["path"]: item for item in code_candidates.tree_manifest(repo, before)}
            changed = {item["path"]: item for item in snapshot["files"]}
            changes = {name for name in baseline.keys() | changed.keys() if baseline.get(name) != changed.get(name)}
            subdirectory = request["repository_subdirectory"]
            if subdirectory != "." and any(not name.startswith(subdirectory + "/") for name in changes):
                raise ValueError("Candidate changes escape the original workspace subdirectory scope")
            commit = code_candidates.make_commit(repo, snapshot["tree"], request["base_commit"], job_id)
            metadata = {"version": 1, "source_job_id": job_id, "source_run_id": source["run_id"],
                        "repository": str(repo), "repository_subdirectory": subdirectory,
                        "base_commit": request["base_commit"], "commit": commit, "tree": snapshot["tree"],
                        "changed_files": len(changes), "captured_bytes": snapshot["captured_bytes"],
                        "source_snapshot_sha256": hashlib.sha256(_json(evidence).encode()).hexdigest(),
                        "independently_accepted": False}
            manifest = {"metadata": metadata, "source_snapshot": evidence, "repository_identity": identity,
                        "files": snapshot["files"]}
            candidate_id = "candidate-" + hashlib.sha256(_json(manifest).encode()).hexdigest()
            # Repeat the source read before publishing. Lost capture work can be
            # repeated safely: commits and IDs are deterministic and no task runs.
            if (code_candidates.snapshot(root, request["base_commit"])["files"] != snapshot["files"]
                    or self._source_snapshot(self._completed_source(job_id)) != evidence):
                raise ValueError("Candidate source changed during capture")
            code_candidates.git(repo, "update-ref", "refs/harness/candidates/" + candidate_id, commit)
            with self._db() as db:
                self._begin_write(db)
                db.execute("INSERT INTO code_candidates(candidate_id,source_job_id,manifest) VALUES(?,?,?)",
                           (candidate_id, job_id, _json(manifest)))
                self._event(db, job_id, "candidate_captured", {"candidate_id": candidate_id, "commit": commit})
                self._commit_write(db)
            return {"candidate_id": candidate_id, **metadata}
        finally:
            lock.close()

    def candidate(self, candidate_id):
        """Verify immutable objects and retained source evidence before transport."""
        if not isinstance(candidate_id, str) or not re.fullmatch(code_candidates.CANDIDATE_PATTERN, candidate_id):
            raise ValueError("Invalid code candidate ID")
        with self._db() as db:
            row = db.execute("SELECT manifest FROM code_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown code candidate ID")
        manifest = json.loads(row["manifest"])
        if "candidate-" + hashlib.sha256(_json(manifest).encode()).hexdigest() != candidate_id:
            raise ValueError("Code candidate manifest changed")
        metadata = manifest["metadata"]
        source = self._completed_source(metadata["source_job_id"])
        request = json.loads(source["request"])
        if (request["mode"] != "edit" or request["repository"] != metadata["repository"]
                or request["repository_subdirectory"] != metadata["repository_subdirectory"]
                or request["base_commit"] != metadata["base_commit"]
                or self._source_snapshot(source) != manifest["source_snapshot"]
                or code_candidates.repository_identity(metadata["repository"]) != manifest["repository_identity"]):
            raise ValueError("Code candidate source provenance changed")
        root = self.state_dir / "worktrees" / source["job_id"]
        identity = code_candidates.repository_identity(root)
        if any(identity[key] != manifest["repository_identity"][key] for key in ("git_common_dir", "device", "inode")):
            raise ValueError("Code candidate source repository changed")
        if code_candidates.snapshot(root, metadata["base_commit"])["files"] != manifest["files"]:
            raise ValueError("Code candidate source files changed after capture")
        expected_ref = code_candidates.git(metadata["repository"], "rev-parse", "refs/harness/candidates/" + candidate_id).decode().strip()
        if expected_ref != metadata["commit"]:
            raise ValueError("Code candidate retention reference changed")
        code_candidates.verify_objects(metadata, manifest["files"])
        return {"candidate_id": candidate_id, **metadata}

    def list(self, limit=20):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        with self._db(readonly=True) as db:
            return [self._summary(dict(row)) for row in db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))]

    def _directory(self, job_id):
        directory = self.state_dir / "jobs" / job_id
        return _private_directory(directory)

    def _terminal(self, job_id, state, reason, result=None):
        with self._db() as db:
            self._begin_write(db)
            row = self._job(job_id, db)
            if row["state"] in TERMINAL:
                self._commit_write(db)
                return
            db.execute("UPDATE jobs SET state=?,reason=?,result=?,updated_at=? WHERE job_id=?",
                       (state, reason[:2000], _json(result) if result is not None else None, _now(), job_id))
            self._event(db, job_id, state, {"reason": reason[:2000]})
            self._commit_write(db)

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
        evidence_contract = request.get("evidence_contract")
        contract_sha256 = (evidence_task_contracts.contract_digest(evidence_contract)
                           if evidence_contract is not None else None)
        if status.get("evidence_contract_sha256") != contract_sha256:
            raise ValueError("Runner evidence contract does not match its submitted job")
        if not row["launch_intent"]:
            raise ValueError("Runner evidence appeared before this job was claimed")
        expected_task = self._task_text(request)
        task_path = directory / "task.md"
        if (_read_evidence_bytes(task_path, MAX_TASK_BYTES + MAX_CRITERIA_BYTES + stage_handoff.MAX_TEXT_BYTES + 512)
                != expected_task.encode("utf-8")):
            raise ValueError("Runner task evidence does not match the submitted task")
        continuation = request.get("browser_continuation")
        if status.get("continued_browser_from") != (continuation["run_id"] if continuation else None):
            raise ValueError("Runner browser continuation does not match its job")
        if continuation and status.get("browser_session_id") != continuation["session_id"]:
            raise ValueError("Runner browser session ownership does not match its job")
        actual_tools = status.get("permitted_tools")
        if (not isinstance(actual_tools, list) or any(not isinstance(tool, str) for tool in actual_tools)
                or sorted(actual_tools) != request["only_tools"]):
            raise ValueError("Runner tools do not match the submitted exact tool list")
        expected_skills = local_skills.metadata(local_skills.restore(request.get("pinned_skills", [])))
        # Older no-skill runners omitted the field. A nonempty unexpected
        # selection still changes worker context and must never be accepted.
        if status.get("loaded_skills", []) != expected_skills:
            raise ValueError("Runner skill provenance does not match the pinned selection")
        expected_timeout = request["timeout"]
        if request.get("dispatch_deadline") is not None:
            # A tick may have read the row just before the worker froze the
            # dispatch budget; refresh this field after runner evidence exists.
            expected_timeout = self._job(row["job_id"])["execution_timeout"]
            if (type(expected_timeout) not in (int, float) or not math.isfinite(expected_timeout)
                    or not .1 <= expected_timeout <= request["timeout"]):
                raise ValueError("Runner lacks a valid resolved workflow time budget")
        if status.get("dispatch_deadline") != request.get("dispatch_deadline"):
            raise ValueError("Runner absolute workflow deadline does not match its job")
        if (status.get("backend", "fcc") != request.get("backend", "fcc")
                or request.get("backend") == "claude-native" and status.get("auth") != request["auth"]):
            raise ValueError("Runner execution backend or authentication does not match its job")
        if (status.get("model") != request["selected_model"]
                or status.get("timeout_seconds") != expected_timeout
                or status.get("max_turns") != request["max_turns"]):
            raise ValueError("Runner route or execution limits do not match the submitted job")
        if (request.get("max_output_tokens") is not None
                and status.get("output_token_budget") != request["max_output_tokens"]):
            raise ValueError("Runner output-token budget does not match the submitted job")
        if status.get("status") in RUN_FINISHED and (directory / "result.json").exists():
            if request.get("candidate_id") and request["mode"] == "read":
                candidate = request["code_candidate"]
                code_candidates.verify_checkout(row["execution_workdir"], candidate["commit"], candidate["tree"])
            result = _read_json(directory / "result.json", 1048576)
            if result.get("status") != status["status"]:
                raise ValueError("Runner status and result disagree")
            if result.get("evidence_contract_sha256") != contract_sha256:
                raise ValueError("Runner result contract does not match its submitted job")
            report = result.get("worker_report")
            if report is not None:
                try:
                    report = run_reports.validate_report(report)
                except run_reports.ReportError as error:
                    raise ValueError("Runner worker report fails the published schema") from error
            process_completed = (status["status"] == "completed"
                                 and type(status.get("exit_code")) is int and status["exit_code"] == 0)
            outcome = report["outcome"] if process_completed and report else "unverified"
            context_path = directory / run_reports.CONTEXT_FILE
            if evidence_contract is not None or context_path.exists() or context_path.is_symlink():
                try:
                    pinned_contract = run_reports.load_evidence_contract(directory)
                except run_reports.ReportError as error:
                    raise ValueError("Runner pinned evidence contract could not be verified") from error
                if pinned_contract != evidence_contract:
                    raise ValueError("Runner pinned evidence contract differs from its submitted job")
            try:
                # A legacy run without reporting context has no new evidence
                # contract. New runs pin that contract in their private context.
                if (not context_path.exists() and not context_path.is_symlink()
                        and any(tool.startswith("mcp__evidence__") for tool in actual_tools)
                        and any(record.get("evidence_verification") is not None for record in (status, result))):
                    raise run_reports.ReportError("MISSING_CONTEXT", "Evidence reporting context is missing")
                required = (run_reports.evidence_required(directory)
                            if context_path.exists() or context_path.is_symlink() else False)
                verification = run_reports.verify_evidence_report(directory, report, required=required)
            except run_reports.ReportError as error:
                if process_completed:
                    raise ValueError("Runner evidence claims could not be verified") from error
                verification = {"status": "invalid", "claims_verified": False}
            task_verification = None
            if evidence_contract is not None:
                checked_task = (verification or {}).get("task_verification") or {}
                if checked_task.get("contract_sha256") != contract_sha256:
                    checked_task = {}
                requirements_passed = checked_task.get("requirements_passed") is True
                contract_passed = bool(process_completed and report and report["outcome"] == "succeeded"
                                       and type(status.get("process_exit_code")) is int
                                       and status["process_exit_code"] == 0 and requirements_passed)
                task_verification = {
                    "contract_sha256": contract_sha256,
                    "requirements_passed": requirements_passed,
                    "contract_passed": contract_passed,
                    "requirements": [{key: entry[key] for key in ("id", "kind", "passed", "code") if key in entry}
                                     for entry in checked_task.get("requirements", [])],
                    "narrative_verified": False, "independently_accepted": False}
                if outcome == "succeeded" and not contract_passed:
                    outcome = "unverified"
            if process_completed and any("task_outcome" in record and record["task_outcome"] != outcome
                                         for record in (status, result)):
                raise ValueError("Runner task outcome disagrees with its validated report")
            if verification is not None:
                # Recompute from source receipts, never copy a stored claim of
                # verification. Full canonical facts remain in result.json.
                verification = {"status": verification["status"],
                                "claims_verified": verification.get("claims_verified") is True,
                                "source_count": len(verification.get("sources", [])),
                                "citation_count": sum(len(claim["citations"]) for claim in verification.get("claims", [])),
                                "usage": verification.get("usage"),
                                "narrative_verified": False, "independently_accepted": False}
            compact = None
            if isinstance(report, dict):
                compact = {"outcome": report.get("outcome"), "summary": str(report.get("summary", ""))[:2000]}
                for name in ("evidence", "changes", "blockers"):
                    values = report.get(name)
                    compact[name] = [str(value)[:512] for value in values[:4]] if isinstance(values, list) else []
                compact["truncated"] = len(str(report.get("summary", ""))) > 2000 or any(isinstance(report.get(name), list) and
                                            (len(report[name]) > 4 or any(len(str(value)) > 512 for value in report[name]))
                                            for name in ("evidence", "changes", "blockers")) or bool(report.get("evidence_claims"))
                if isinstance(report.get("next_action"), str):
                    compact["next_action"] = report["next_action"][:512]
                    compact["truncated"] = compact["truncated"] or len(report["next_action"]) > 512
            unverified_output = None
            final_event = result.get("claude_result")
            status_output = status.get("unverified_output_artifact")
            result_output = result.get("unverified_output_artifact")
            if ((status_output is not None or result_output is not None)
                    and (not isinstance(status_output, dict) or status_output != result_output)):
                raise ValueError("Runner unverified-output status and result metadata disagree")
            if (status["status"] == "completed" and report is None and result.get("report_error") is None
                    and isinstance(final_event, dict) and final_event.get("is_error") is not True
                    and isinstance(final_event.get("result"), str)):
                try:
                    artifact = run_reports.read_unverified_output(
                        directory, row["run_id"], final_event["result"])
                except run_reports.ReportError as error:
                    raise ValueError("Runner unverified-output artifact failed validation") from error
                if artifact is not None:
                    expected_metadata = {
                        "path": str(directory / run_reports.UNVERIFIED_OUTPUT_FILE),
                        "source_sha256": artifact["source_sha256"],
                        "source_bytes": artifact["source_bytes"],
                        "retained_bytes": artifact["retained_bytes"],
                        "truncated": artifact["truncated"],
                        "untrusted": True,
                        "independently_accepted": False,
                    }
                    if status_output is not None and status_output != expected_metadata:
                        raise ValueError("Runner unverified-output metadata does not match its sidecar")
                    unverified_output = {
                        **artifact,
                        "artifact_path": str(directory / run_reports.UNVERIFIED_OUTPUT_FILE),
                    }
                elif status_output is not None:
                    raise ValueError("Runner reported an unverified-output sidecar that is missing")
            references = {name: str(directory / name) for name in
                          ("status.json", "result.json", "stdout.jsonl", "worker-report.json")
                          if (directory / name).exists()}
            if unverified_output is not None:
                references[run_reports.UNVERIFIED_OUTPUT_FILE] = unverified_output["artifact_path"]
            host_observations = {}
            if kronos_profile.projects_saved_report(request['profile'], status.get('permitted_tools', [])):
                # Derive again from linked tool responses, never a model-supplied blob.
                host_observations = {'host_observations': kronos_profile.saved_observations(directory / 'stdout.jsonl')}
            return {"finished": True, "process_status": status["status"], "exit_code": status.get("exit_code"),
                    "runner_model": status["model"], "resolved_upstream_model": None,
                    "task_outcome": outcome, "worker_report": compact,
                    **host_observations,
                    "unverified_output": unverified_output,
                    "evidence_verification": verification,
                    "task_verification": task_verification,
                    # Derive from terminal evidence, including older runs that
                    # predate diagnostics. Do not trust an arbitrary stored blob.
                    "diagnostic": run_reports.result_diagnostic(status["status"], result.get("claude_result"),
                                                                 report, result.get("report_error")),
                    "independently_accepted": False, "reason": str(result.get("reason", ""))[:2000],
                    "references": references,
                    "artifacts_directory": str(directory / "artifacts")}
        return {"finished": False, "process_status": status.get("status")}

    def _reconcile(self, row, *, owned_exit_code=None):
        self.assert_runtime_current()
        job_id = row["job_id"]
        try:
            evidence = self._run_evidence(row)
        except runtime_identity.RuntimeMismatchError:
            raise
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
            state = ("completed" if evidence["process_status"] == "completed"
                     and type(evidence.get("exit_code")) is int and evidence["exit_code"] == 0
                     else "cancelled" if evidence["process_status"] == "cancelled" else "failed")
            if owned_exit_code not in (None, 0) and state == "completed":
                state = "failed"
                evidence["task_outcome"] = "unverified"
                if evidence.get("task_verification") is not None:
                    evidence["task_verification"]["contract_passed"] = False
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
        # Repeated observation is not a state change and must not acquire a
        # writer transaction, update the WAL or rehash runtime source.
        row = self._job(job_id)
        if row["state"] in TERMINAL or row["state"] == "uncertain":
            return
        with self._db() as db:
            self._begin_write(db)
            row = self._job(job_id, db)
            if row["state"] not in TERMINAL and row["state"] != "uncertain":
                db.execute("UPDATE jobs SET state='uncertain',reason=?,updated_at=? WHERE job_id=?", (reason, _now(), job_id))
                self._event(db, job_id, "uncertain", {"reason": reason})
            self._commit_write(db)

    def _uncertain_observation(self, row):
        """Cheap wakeup hints, never evidence of success or lost ownership.

        Rich file metadata detects ordinary late evidence/repair; shared lock
        probes detect owners exiting without changing a file. A periodic full
        audit also covers provenance outside these two evidence directories.
        Every actual reconciliation still validates the original evidence.
        """
        directory = self.state_dir / "jobs" / row["job_id"]
        run = self.harness_root / ".runs" / row["run_id"]
        paths = [directory, run]
        paths += [directory / name for name in ("launch-contract.json", "prelaunch-failure.json", "runner-exit.json")]
        paths += [run / name for name in ("status.json", "result.json", "task.md", "command.json", "worker-report.json")]
        signature = [row["updated_at"], row["cancel_requested"]]
        for path in paths:
            try:
                value = path.lstat()
                signature.append((value.st_dev, value.st_ino, value.st_mode, value.st_size,
                                  value.st_mtime_ns, value.st_ctime_ns))
            except FileNotFoundError:
                signature.append(None)
        for name in ("worker.lock", "execution.lock"):
            try:
                fd = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
            except FileNotFoundError:
                signature.append(False)
                continue
            try:
                value = os.fstat(fd)
                if not stat.S_ISREG(value.st_mode) or value.st_uid != os.getuid() or value.st_nlink != 1:
                    raise ValueError("Job ownership probe requires an owned regular lock file")
                try:
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    signature.append(False)
                except BlockingIOError:
                    signature.append(True)
            finally:
                os.close(fd)
        return tuple(signature)

    def tick(self):
        """Reconcile actionable work, reserve atomically, launch outside the DB.

        An idle tick reads only job state and optional uncertainty wakeup hints.
        It neither opens a writer nor performs runtime content verification.
        Mutation paths retain their complete runtime and pool checks.
        """
        if not self._maintenance_lock.acquire(blocking=False):
            return {"dispatched": []}
        try:
            with self._db(readonly=True) as db:
                rows = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE state IN ('dispatching','running','cancelling','uncertain')")]
            uncertain = {row["job_id"] for row in rows if row["state"] == "uncertain"}
            self._uncertain_observations = {key: value for key, value in self._uncertain_observations.items() if key in uncertain}
            deferred = []
            for row in rows:
                observation = None
                try:
                    if row["state"] == "uncertain":
                        observation = self._uncertain_observation(row)
                        previous, due = self._uncertain_observations.get(row["job_id"], (None, 0))
                        if observation == previous and time.monotonic() < due:
                            continue
                    self._reconcile(row)
                    if row["state"] == "uncertain":
                        observation = self._uncertain_observation(row)
                except runtime_identity.RuntimeMismatchError:
                    raise  # A stale participant must stop every mutation.
                except (OSError, ValueError):
                    # A broken ownership/evidence file reserves this job's
                    # slot, not the whole pool. Never reconcile an unreadable
                    # ownership hint as if it proved the owner had exited.
                    self._uncertain(row["job_id"], "Job evidence or ownership could not be checked; inspect retained files")
                    deferred.append(row["job_id"])
                if observation is not None:
                    # A readable, unchanged hint still gets a periodic retry
                    # when richer evidence could not be inspected this time.
                    self._uncertain_observations[row["job_id"]] = (
                        observation, time.monotonic() + UNCERTAIN_AUDIT_SECONDS)
                else:
                    self._uncertain_observations.pop(row["job_id"], None)
            result = self._dispatch_queued()
            if deferred:
                result["deferred_jobs"] = deferred
            return result
        finally:
            self._maintenance_lock.release()

    def _dispatch_candidates(self, db):
        active = db.execute("SELECT request FROM jobs WHERE state IN ('dispatching','running','cancelling','uncertain')").fetchall()
        capacity = max(0, self.max_running - len(active))
        def desktop_request(row):
            request = json.loads(row["request"])
            return tool_capabilities.requirements(request["profile"], request["only_tools"])["desktop_lock"]
        desktop_busy = any(desktop_request(row) for row in active)
        queued = db.execute("SELECT job_id,request FROM jobs WHERE state='queued' ORDER BY created_at LIMIT 100").fetchall()
        expired, reserved = [], []
        for row in queued:
            request = json.loads(row["request"])
            if request.get("dispatch_deadline") is not None and request["dispatch_deadline"] - time.time() < .1:
                expired.append(row["job_id"])
                continue
            if not capacity:
                continue
            desktop = tool_capabilities.requirements(request["profile"], request["only_tools"])["desktop_lock"]
            if desktop and desktop_busy:
                continue
            desktop_busy = desktop_busy or desktop
            capacity -= 1
            reserved.append(row["job_id"])
        return expired, reserved

    def _dispatch_queued(self):
        # This snapshot is only an idle fast path. Any available work is
        # selected again under BEGIN IMMEDIATE, preserving shared reservations.
        with self._db(readonly=True) as db:
            if not db.execute("SELECT 1 FROM jobs WHERE state='queued' LIMIT 1").fetchone():
                return {"dispatched": []}
            expired, reserved = self._dispatch_candidates(db)
        if not expired and not reserved:
            return {"dispatched": []}
        self.assert_runtime_current()
        with self._db() as db:
            self._begin_write(db)
            expired, reserved = self._dispatch_candidates(db)
            for job_id in expired:
                reason = "Workflow time budget expired before dispatch; no runner was started"
                db.execute("UPDATE jobs SET state='failed',reason=?,updated_at=? WHERE job_id=?",
                           (reason, _now(), job_id))
                self._event(db, job_id, "failed", {"reason": reason})
            for job_id in reserved:
                db.execute("UPDATE jobs SET state='dispatching',dispatch_time=?,updated_at=? WHERE job_id=?", (time.time(), _now(), job_id))
                self._event(db, job_id, "dispatching")
            self._commit_write(db)
        for job_id in reserved:
            try:
                self._launch(job_id)
            except OSError:
                self._terminal(job_id, "failed", "Detached worker could not be launched; no runner was started")
        return {"dispatched": reserved}

    def _launch(self, job_id):
        self.assert_runtime_current()
        directory = self._directory(job_id)
        lease = _lease(directory / "worker.lock")
        if lease is None:
            # Another worker already owns this dispatch. Never start a second
            # child; reconciliation can observe the existing owner's lease.
            return
        try:
            try:
                with (directory / "worker.log").open("ab") as output:
                    (directory / "worker.log").chmod(0o600)
                    lease_fd = lease.fileno()
                    process = subprocess.Popen(
                        [sys.executable, str(Path(__file__).resolve()), "worker", str(self.state_dir), job_id,
                         "--worker-lease-fd", str(lease_fd)],
                        cwd=self.harness_root, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                        start_new_session=True, close_fds=True, pass_fds=(lease_fd,))
            except OSError:
                # Publish a definite pre-spawn failure before releasing the
                # lock, so a concurrent tick cannot misclassify it as lost.
                self._terminal(job_id, "failed", "Detached worker could not be launched; no runner was started")
                return
        finally:
            # Popen's pass_fds handoff has installed the same open-file
            # description in the child before returning. Closing our reference
            # leaves the child's worker lease held across Python bootstrap.
            lease.close()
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
            with self._db(timeout=min(0.1, max(0, deadline - time.monotonic())), readonly=True) as db:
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
                "provenance": {"candidate_id": request.get("candidate_id"), "code_candidate": request.get("code_candidate"),
                               "dispatch_deadline": request.get("dispatch_deadline"),
                               "execution_timeout": row.get("execution_timeout"),
                               "source_workdir": request["workdir"], "execution_workdir": row["execution_workdir"],
                               "base_commit": request.get("base_commit"), "model": request["model"],
                               "selected_model": request.get("selected_model"),
                               "model_selection_policy": request.get("model_selection_policy"),
                               "backend": request.get("backend", "fcc"), "auth": request.get("auth"),
                               "skills": local_skills.metadata(local_skills.restore(request.get("pinned_skills", []))),
                               "recipe": request.get("recipe_snapshot"),
                               "only_tools": request["only_tools"], "request_sha256": row["fingerprint"],
                               "continue_browser_from": request.get("continue_browser_from"),
                               "browser_continuation": request.get("browser_continuation"),
                               "handoff_from": request.get("handoff_from"),
                               "stage_handoff": request.get("stage_handoff", {}).get("metadata"),
                               "evidence_contract_sha256": (evidence_task_contracts.contract_digest(request["evidence_contract"])
                                                            if request.get("evidence_contract") else None),
                               "resolved_request_sha256": hashlib.sha256(row["request"].encode()).hexdigest()},
                "acceptance_criteria": request["acceptance_criteria"][:2048],
                "acceptance_criteria_truncated": len(request["acceptance_criteria"]) > 2048,
                "evidence_directory": str(self.state_dir / "jobs" / job_id), "filesystem_not_sandbox": True}

    def cancel(self, job_id):
        with self._db() as db:
            self._begin_write(db)
            row = self._job(job_id, db)
            if row["state"] not in TERMINAL and not row["cancel_requested"]:
                state = "cancelled" if row["state"] == "queued" else "uncertain" if row["state"] == "uncertain" else "cancelling"
                released = False
                if row["state"] == "queued" and not row["launch_intent"]:
                    request = json.loads(row["request"])
                    continuation = request.get("browser_continuation")
                    if continuation:
                        # Cancellation and dispatch both hold BEGIN IMMEDIATE.
                        # Only the still-queued child proves no launch was claimed;
                        # restore its predecessor with a compare-and-swap.
                        released = bool(db.execute(
                            "UPDATE browser_lineages SET head_job_id=? WHERE session_id=? AND head_job_id=?",
                            (request["continue_browser_from"], continuation["session_id"], job_id)).rowcount)
                db.execute("UPDATE jobs SET cancel_requested=1,state=?,updated_at=? WHERE job_id=?", (state, _now(), job_id))
                event = {"state": state}
                if released:
                    event["browser_lineage_released"] = True
                self._event(db, job_id, "cancel_requested", event)
            self._commit_write(db)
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
        self.assert_runtime_current()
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
                self._begin_write(db)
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
                self._commit_write(db)
        finally:
            lease.close()
        return self._summary(self._job(job_id))

    def _prepare_workdir(self, request, directory):
        self.assert_runtime_current()
        source = Path(request["workdir"]).resolve(strict=True)
        if not self._inside_roots(source):
            raise ValueError("Workspace no longer resolves inside its allowed root")
        if request.get("candidate_id"):
            candidate = self.candidate(request["candidate_id"])
            if candidate != request.get("code_candidate"):
                raise ValueError("Code candidate changed since submission")
            destination = self.state_dir / "worktrees" / directory.name
            destination.parent.mkdir(mode=0o700, exist_ok=True)
            root = code_candidates.materialize(candidate, destination)
            return root / candidate["repository_subdirectory"]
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

    def work(self, job_id, *, worker_lease=None):
        """Detached entry point. A second worker can never launch the same job."""
        try:
            self.assert_runtime_current()
            directory = self._directory(job_id)
            lease = worker_lease if worker_lease is not None else _lease(directory / "worker.lock")
        except BaseException:
            if worker_lease is not None:
                worker_lease.close()
            raise
        if lease is None:
            return
        try:
            with self._db() as db:
                self._begin_write(db)
                row = self._job(job_id, db)
                if row["state"] not in {"dispatching", "cancelling"} or row["launch_intent"]:
                    self._commit_write(db)
                    return
                if row["cancel_requested"]:
                    self._commit_write(db)
                    self._terminal(job_id, "cancelled", "Cancelled before runner launch")
                    return
                # Claim before any worktree mutation: a crash during setup also
                # requires inspection rather than duplicate setup or execution.
                db.execute("UPDATE jobs SET launch_intent=1,worker_pid=?,updated_at=? WHERE job_id=?", (os.getpid(), _now(), job_id))
                self._event(db, job_id, "worker_started")
                self._commit_write(db)
            request = json.loads(row["request"])
            launched = False
            try:
                if request.get("dispatch_deadline") is not None and request["dispatch_deadline"] - time.time() < .1:
                    self._terminal(job_id, "failed", "Workflow time budget expired before setup; no runner was started")
                    return
                workdir = self._prepare_workdir(request, directory)
                self._verify_sources(request, child_job_id=job_id)
                task = self._task_text(request)
                _write_private(directory / "task.md", task)
                with self._db() as db:
                    self._begin_write(db)
                    current = self._job(job_id, db)
                    db.execute("UPDATE jobs SET execution_workdir=?,updated_at=? WHERE job_id=?", (str(workdir), _now(), job_id))
                    self._commit_write(db)
                if current["cancel_requested"]:
                    self._terminal(job_id, "cancelled", "Cancelled before runner launch; any prepared worktree is retained")
                    return
                command = [*self.runner_command, "run", "--run-id", row["run_id"], "--task-file", str(directory / "task.md"),
                           "--workdir", str(workdir), "--profile", request["profile"],
                           "--only-tools", ",".join(request["only_tools"]), "--timeout", str(request["timeout"]),
                           "--max-turns", str(request["max_turns"])]
                command.extend(["--model", request["selected_model"], "--backend", request.get("backend", "fcc")])
                if request.get("max_output_tokens") is not None:
                    command.extend(["--max-output-tokens", str(request["max_output_tokens"])])
                if request.get("backend") == "claude-native":
                    command.extend(["--auth", request["auth"]])
                if request.get("evidence_contract") is not None:
                    run_reports.validate_evidence_contract(request["evidence_contract"], workdir, request["only_tools"])
                    contract_path = directory / "evidence-contract.json"
                    _write_private(contract_path, _json(request["evidence_contract"]))
                    command.extend(["--evidence-contract", str(contract_path)])
                if request.get("pinned_skills"):
                    local_skills.restore(request["pinned_skills"])
                    skills_path = directory / "skills.json"
                    _write_private(skills_path, _json(request["pinned_skills"]))
                    command.extend(["--skills-file", str(skills_path)])
                if request.get("browser_continuation"):
                    command.extend(["--continue-browser", request["browser_continuation"]["run_id"]])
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
                        # Validate immediately before crossing the launch boundary.
                        # These checks never resume, repair, or rewrite source runs.
                        self._verify_sources(request, child_job_id=job_id)
                        if request.get("candidate_id"):
                            code_candidates.verify_checkout(workdir, request["code_candidate"]["commit"], request["code_candidate"]["tree"])
                        if request.get("dispatch_deadline") is not None:
                            with self._db() as db:
                                self._begin_write(db)
                                remaining = request["dispatch_deadline"] - time.time()
                                if remaining < .1:
                                    raise ValueError("Workflow time budget expired before runner launch")
                                actual_timeout = min(request["timeout"], remaining)
                                db.execute("UPDATE jobs SET execution_timeout=?,updated_at=? WHERE job_id=?",
                                           (actual_timeout, _now(), job_id))
                                self._commit_write(db)
                            command[command.index("--timeout") + 1] = str(actual_timeout)
                            command.extend(["--deadline", str(request["dispatch_deadline"])])
                        self.assert_runtime_current()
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
                        self._begin_write(db)
                        current = self._job(job_id, db)
                        state = "cancelling" if current["cancel_requested"] else "running"
                        changed = db.execute("UPDATE jobs SET state=?,runner_pid=?,updated_at=? WHERE job_id=? AND state IN ('dispatching','cancelling')",
                                             (state, process.pid, _now(), job_id)).rowcount
                        if changed:
                            self._event(db, job_id, "runner_started", {"run_id": row["run_id"]})
                        self._commit_write(db)
                    while process.poll() is None:
                        current = self._job(job_id)
                        if current["cancel_requested"]:
                            self._reconcile(current)
                        time.sleep(0.15)
                    self.assert_runtime_current()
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
            except runtime_identity.RuntimeMismatchError:
                raise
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
    parser.add_argument("--worker-lease-fd", type=int)
    args = parser.parse_args()
    lease = None
    if args.worker_lease_fd is not None:
        try:
            if not isinstance(args.job_id, str) or not re.fullmatch(JOB_PATTERN, args.job_id):
                raise ValueError("Invalid coordinator job_id")
            lock_path = args.state_dir.expanduser().absolute() / "jobs" / args.job_id / "worker.lock"
            lease = _adopt_lease(lock_path, args.worker_lease_fd)
        except BaseException:
            try:
                os.close(args.worker_lease_fd)
            except OSError:
                pass
            raise
    try:
        store = Store.reopen(args.state_dir)
    except BaseException:
        if lease is not None:
            lease.close()
        raise
    store.work(args.job_id, worker_lease=lease)


if __name__ == "__main__":
    main()
