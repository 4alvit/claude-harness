"""Owner-managed captains over the existing ``bin/coordinator-captain`` CLI.

Workbench never reimplements captain policy. It validates the form bounds,
saves one private specification file, calls the host CLI for ``create``,
``status``, ``list``, ``cancel`` and ``run``, and keeps a small local index so
captains it created can be grouped by workspace. The CLI remains the single
source of truth for plans, steps, budgets and decisions.

The CLI ``run`` loop drives durable transitions and calls the coordinator
store's normal dispatch path; closing the browser does not stop it, but
stopping the Workbench service terminates its child driver. A later ``run``
resumes from the saved checkpoint under the same captain lease. This module
never records acceptance, publishes, or resolves uncertain execution.
"""
from __future__ import annotations

import asyncio
from contextlib import closing, suppress
import copy
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import uuid

from workbench.config import private_dir, write_private

CAPTAIN_PATTERN = re.compile(r"captain-[0-9a-f]{32}\Z")
KEY_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
SPEC_FILE_PATTERN = re.compile(r"[0-9a-f]{32}\.json\Z")
TERMINAL = frozenset({"ready_for_review", "needs_host", "halted", "uncertain", "cancelled"})
MAX_GOAL_BYTES = 8192
MAX_CRITERIA_BYTES = 2048
MAX_MODEL_BYTES = 128
MAX_SPEC_BYTES = 65536
MAX_INDEX = 100
MAX_INDEX_BYTES = 262144
POOL_LIMITS = {"max_steps": (1, 8), "max_jobs": (3, 40), "max_retries_per_step": (0, 2),
               "max_replans": (0, 2), "max_turns": (1, 100)}
DEFAULTS = {"max_steps": 5, "max_jobs": 12, "max_retries_per_step": 1, "max_replans": 1,
            "max_turns": 20, "per_job_timeout": 600.0, "total_timeout": 7200.0}
ALLOWED_FIELDS = {"project_id", "goal", "acceptance_criteria", "model", "idempotency_key",
                  *DEFAULTS}


def _text(value, message, limit):
    if (not isinstance(value, str) or "\0" in value or not value.strip()
            or len(value.encode("utf-8")) > limit):
        raise ValueError(message)
    return value.strip()


def _number(value, minimum, maximum, *, integer=False):
    if (type(value) not in ((int,) if integer else (int, float))
            or not math.isfinite(value) or not minimum <= value <= maximum):
        raise ValueError("Value must be between {0} and {1}".format(minimum, maximum))
    return value


def _preview(value, limit=200):
    raw = value.encode("utf-8")
    if len(raw) <= limit:
        return value
    return raw[:limit].decode("utf-8", "ignore") + "…"


def _log_error(path):
    """Return one bounded CLI error line from the private driver log."""
    try:
        with Path(path).open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 4096))
            raw = stream.read(4096)
    except OSError:
        return None
    lines = [line.strip() for line in raw.decode("utf-8", "replace").splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("ok") is False and isinstance(value.get("error"), str):
            return value["error"][:300]
    return None


def _open_log(path):
    """Open the captain's log off the event loop; the caller closes it through the context manager."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "wb")

class CaptainManager:
    def __init__(self, state_dir, *, pool=None, harness_root, cli=None, python=None):
        self.state_dir = Path(state_dir).expanduser().absolute()
        self.pool = Path(pool).expanduser() if pool else None
        self.harness_root = Path(harness_root).expanduser().resolve(strict=True)
        self.cli = Path(cli) if cli else self.harness_root / "bin/coordinator-captain"
        self.python = python or sys.executable
        self._lock = threading.Lock()
        self._index = None
        self._pool_cache = None
        self._drivers = {}
        self._processes = {}
        self._driver_errors = {}

    # ------------------------------------------------------------------- pool

    def _pool_status(self):
        if self.pool is None:
            return {"available": False, "pool": None, "allowed_roots": [],
                    "reason": "not_configured", "backend": "fcc"}
        if self._pool_cache is not None and self._pool_cache["pool"] == str(self.pool):
            return copy.deepcopy(self._pool_cache)
        database = self.pool / "jobs.sqlite3"
        if database.is_symlink() or not database.is_file():
            return {"available": False, "pool": str(self.pool), "allowed_roots": [],
                    "reason": "missing_pool", "backend": "fcc"}
        try:
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                row = db.execute("SELECT value FROM configuration WHERE id=1").fetchone()
            config = json.loads(row[0]) if row else None
            if not isinstance(config, dict):
                raise ValueError
            roots, backend = config.get("allowed_roots"), config.get("backend", "fcc")
            if (not isinstance(roots, list) or not roots
                    or not all(isinstance(item, str) and item for item in roots)
                    or backend not in {"fcc", "claude-native"}):
                raise ValueError
        except (sqlite3.Error, ValueError, TypeError, OSError):
            return {"available": False, "pool": str(self.pool), "allowed_roots": [],
                    "reason": "unreadable_pool", "backend": "fcc"}
        status = {"available": True, "pool": str(self.pool), "allowed_roots": list(roots),
                  "reason": None, "backend": backend}
        self._pool_cache = status
        return copy.deepcopy(status)

    def capability(self):
        status = self._pool_status()
        return {key: status[key] for key in ("available", "pool", "allowed_roots", "reason")}

    def _require_available(self):
        status = self._pool_status()
        if not status["available"]:
            raise ValueError({
                "not_configured": "Coordinator pool is not configured for this Workbench instance.",
                "missing_pool": "Coordinator pool database is missing at the configured path.",
                "unreadable_pool": "Coordinator pool configuration could not be read.",
            }.get(status["reason"], "Coordinator pool is unavailable."))
        return status

    # ------------------------------------------------------------------ index

    def _load_locked(self):
        if self._index is not None:
            return self._index
        path = self.state_dir / "index.json"
        if not path.exists() and not path.is_symlink():
            self._index = []
            return self._index
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_INDEX_BYTES:
            raise ValueError("Invalid captain index")
        value = json.loads(path.read_text(encoding="utf-8"))
        rows = value.get("captains") if isinstance(value, dict) and value.get("version") == 1 else None
        if not isinstance(rows, list):
            raise ValueError("Invalid captain index")
        clean = []
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("captain_id"), str)
                    or not CAPTAIN_PATTERN.fullmatch(row["captain_id"])
                    or not isinstance(row.get("project_id"), str)
                    or not isinstance(row.get("spec_file"), str)
                    or not SPEC_FILE_PATTERN.fullmatch(row["spec_file"])):
                continue
            clean.append({key: row.get(key) for key in
                          ("captain_id", "project_id", "idempotency_key", "spec_file",
                           "created_at", "goal_preview", "max_jobs")})
        self._index = clean
        return self._index

    def _save_locked(self, rows):
        directory = private_dir(self.state_dir)
        write_private(directory / "index.json",
                      json.dumps({"version": 1, "captains": rows}, ensure_ascii=True) + "\n")
        self._index = rows

    def _entries(self):
        with self._lock:
            return copy.deepcopy(self._load_locked())

    def _entry(self, captain_id):
        with self._lock:
            row = next((item for item in self._load_locked() if item["captain_id"] == captain_id), None)
            return copy.deepcopy(row) if row else None

    def _spec_for(self, entry):
        if not isinstance(entry, dict):
            return {}
        name = entry.get("spec_file")
        if not isinstance(name, str) or not SPEC_FILE_PATTERN.fullmatch(name):
            return {}
        path = self.state_dir / "specs" / name
        try:
            if path.is_symlink() or not path.is_file():
                return {}
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_size > MAX_SPEC_BYTES):
                    return {}
                value = json.loads(stream.read(MAX_SPEC_BYTES + 1).decode("utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError, UnicodeError):
            return {}

    # -------------------------------------------------------------------- CLI

    def _invoke(self, *arguments, timeout=60):
        status = self._require_available()
        env = {key: value for key, value in os.environ.items()
               if key not in {"HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"}}
        argv = [self.python, str(self.cli), "--state-dir", status["pool"], *arguments]
        try:
            result = subprocess.run(argv, cwd=str(self.harness_root), env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("Captain CLI did not finish in time; refresh before trying again.") from error
        except OSError as error:
            raise RuntimeError("Captain CLI could not be started.") from error
        lines = [line for line in result.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        try:
            value = json.loads(lines[-1]) if lines else None
        except ValueError:
            value = None
        if isinstance(value, dict) and value.get("ok") is False:
            message = value.get("error") if isinstance(value.get("error"), str) else None
            raise ValueError(message[:300] if message else "Captain operation failed.")
        if result.returncode != 0 or not isinstance(value, dict):
            raise RuntimeError("Captain CLI returned an unexpected result.")
        return value

    def _validate_id(self, captain_id):
        if not isinstance(captain_id, str) or not CAPTAIN_PATTERN.fullmatch(captain_id):
            raise ValueError("Unknown captain")

    # ----------------------------------------------------------------- actions

    def _validate_model(self, model, backend):
        try:
            if backend == "claude-native":
                from lib.execution_backend import native_model
                native_model(model)
            else:
                from lib.model_policy import resolve_alias
                resolve_alias(model)
        except Exception as error:
            raise ValueError("Model route is not available in the reviewed pool policy.") from error

    def create(self, project_id, workdir, data):
        status = self._require_available()
        if (not isinstance(project_id, str) or not project_id or not isinstance(data, dict)
                or not {"goal", "acceptance_criteria", "idempotency_key"} <= set(data)):
            raise ValueError("Captain needs project_id, goal, acceptance_criteria and idempotency_key")
        if set(data) - ALLOWED_FIELDS:
            raise ValueError("Unknown captain fields")
        goal = _text(data["goal"], "Goal must be nonempty UTF-8 text of at most 8,192 bytes", MAX_GOAL_BYTES)
        criteria = _text(data["acceptance_criteria"],
                         "Acceptance criteria must be nonempty UTF-8 text of at most 2,048 bytes",
                         MAX_CRITERIA_BYTES)
        key = data["idempotency_key"]
        if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
            raise ValueError("Captain key must contain 1 to 128 ASCII identifier characters")
        limits = {}
        for name, (low, high) in POOL_LIMITS.items():
            value = data.get(name, DEFAULTS[name])
            _number(value, low, high, integer=True)
            limits[name] = value
        per_job = data.get("per_job_timeout", DEFAULTS["per_job_timeout"])
        _number(per_job, 0.1, 7200)
        total = data.get("total_timeout", DEFAULTS["total_timeout"])
        _number(total, 1, 86400)
        limits.update(per_job_timeout=per_job, total_timeout=total)
        target = Path(workdir).expanduser().resolve(strict=True)
        if not target.is_dir():
            raise ValueError("Captain workspace must be an existing directory")
        roots = [Path(root).expanduser().resolve() for root in status["allowed_roots"]]
        if not any(target == root or root in target.parents for root in roots):
            raise ValueError("Workspace is outside the coordinator pool's allowed roots.")
        model = data.get("model")
        if model is not None:
            if (not isinstance(model, str) or "\0" in model or not model.strip()
                    or len(model.encode("utf-8")) > MAX_MODEL_BYTES):
                raise ValueError("Model route must be nonempty text of at most 128 bytes")
            model = model.strip()
            self._validate_model(model, status["backend"])
        spec = {"goal": goal, "workdir": str(target), "acceptance_criteria": criteria,
                "allow_code": False, **limits}
        if model:
            for field in ("planner_model", "worker_model", "review_model", "decider_model"):
                spec[field] = model
        specs = private_dir(self.state_dir / "specs")
        spec_name = uuid.uuid4().hex + ".json"
        spec_path = specs / spec_name
        write_private(spec_path, json.dumps(spec, ensure_ascii=True) + "\n")
        try:
            created = self._invoke("create", "--spec", str(spec_path), "--key", key)
        except Exception:
            with suppress(OSError):
                spec_path.unlink()
            raise
        captain_id = created.get("captain_id")
        if not isinstance(captain_id, str) or not CAPTAIN_PATTERN.fullmatch(captain_id):
            with suppress(OSError):
                spec_path.unlink()
            raise RuntimeError("Captain CLI returned an invalid captain ID.")
        entry = {"captain_id": captain_id, "project_id": project_id, "idempotency_key": key,
                 "spec_file": spec_name, "created_at": created.get("created_at"),
                 "goal_preview": _preview(goal), "max_jobs": limits["max_jobs"]}
        with self._lock:
            rows = self._load_locked()
            existing = next((row for row in rows if row["captain_id"] == captain_id), None)
            if existing is not None:
                entry = copy.deepcopy(existing)
                with suppress(OSError):
                    spec_path.unlink()
            else:
                rows = [entry, *rows][:MAX_INDEX]
                self._save_locked(rows)
        return self._compose(created, captain_id)

    def _compose(self, status, captain_id):
        entry = self._entry(captain_id)
        spec = self._spec_for(entry)
        result = dict(status)
        result["captain_id"] = captain_id
        result["project_id"] = entry.get("project_id") if entry else None
        for key in ("goal", "acceptance_criteria", "workdir"):
            if key in spec:
                result[key] = spec[key]
        result["driver_running"] = self._driver_running(captain_id)
        error = self._driver_errors.get(captain_id)
        if error:
            result["driver_error"] = error
        return result

    def detail(self, captain_id):
        self._require_available()
        self._validate_id(captain_id)
        return self._compose(self._invoke("status", captain_id), captain_id)

    def cancel(self, captain_id):
        self._require_available()
        self._validate_id(captain_id)
        return self._compose(self._invoke("cancel", captain_id), captain_id)

    def summaries(self):
        if not self._pool_status()["available"]:
            return []
        try:
            entries = {row["captain_id"]: row for row in self._entries()}
        except ValueError:
            return []
        if not entries:
            return []
        try:
            listing = self._invoke("list", "--limit", "20")
        except (OSError, ValueError, RuntimeError):
            return []
        rows = listing.get("captains")
        if not isinstance(rows, list):
            return []
        result = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            entry = entries.get(item.get("captain_id"))
            if not entry:
                continue
            row = dict(item)
            row["project_id"] = entry["project_id"]
            row["created_at"] = entry.get("created_at")
            row["goal_preview"] = entry.get("goal_preview")
            row["max_jobs"] = entry.get("max_jobs")
            result.append(row)
        return result

    # ------------------------------------------------------------------ driver

    def _driver_running(self, captain_id):
        task = self._drivers.get(captain_id)
        return task is not None and not task.done()

    async def run(self, captain_id):
        await asyncio.to_thread(self._require_available)
        self._validate_id(captain_id)
        status = await asyncio.to_thread(self._invoke, "status", captain_id)
        if status.get("state") in TERMINAL:
            return self._compose(status, captain_id)
        if not self._driver_running(captain_id):
            try:
                remaining = float(status.get("remaining_seconds") or 0)
            except (TypeError, ValueError):
                remaining = 0.0
            wait = min(86400.0, max(30.0, remaining + 30.0))
            self._driver_errors.pop(captain_id, None)
            self._drivers[captain_id] = asyncio.create_task(
                self._drive(captain_id, wait), name="workbench-captain-" + captain_id)
        return await asyncio.to_thread(self._compose, status, captain_id)

    async def _drive(self, captain_id, wait_timeout):
        try:
            log_dir = private_dir(self.state_dir / "logs")
            log_path = log_dir / (captain_id + ".log")
            with await asyncio.to_thread(_open_log, log_path) as log:
                env = {key: value for key, value in os.environ.items()
                       if key not in {"HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"}}
                argv = [self.python, str(self.cli), "--state-dir", str(self.pool), "run",
                        captain_id, "--wait-timeout", f"{wait_timeout:g}", "--poll-interval", "2"]
                process = await asyncio.create_subprocess_exec(
                    *argv, cwd=str(self.harness_root), env=env, stdin=asyncio.subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT)
                self._processes[captain_id] = process
                try:
                    await process.wait()
                except asyncio.CancelledError:
                    if process.returncode is None:
                        process.terminate()
                        try:
                            await asyncio.wait_for(process.wait(), 5)
                        except asyncio.TimeoutError:
                            process.kill()
                            await process.wait()
                    raise
                finally:
                    self._processes.pop(captain_id, None)
            if process.returncode not in (0, 2):
                self._driver_errors[captain_id] = (
                    "Captain driver stopped unexpectedly; refresh the captain and try again.")
            else:
                error = _log_error(log_path)
                if error:
                    self._driver_errors[captain_id] = error
        except asyncio.CancelledError:
            raise
        except Exception:
            self._driver_errors[captain_id] = (
                "Captain driver could not be started. Check the coordinator pool and try again.")

    async def stop(self):
        tasks = list(self._drivers.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._drivers.clear()
