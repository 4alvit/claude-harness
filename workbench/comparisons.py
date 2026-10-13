"""Private, bounded A/B presentation of existing successful Workbench results.

No jobs are launched. The owner sees frozen result text before voting; only then
does the service reveal the randomized job/provider mapping. Text is not
anonymized. Matching task/project/timeout does not establish matching repository
snapshots, tools or environments, and a preference is not task acceptance.

Async API: start, stop, create, vote. Sync API: get, list, summaries. Calls belong
to one event-loop owner. result_reader(job) must synchronously return bounded
text from trusted host-located evidence; a failed read saves no comparison.
"""
from __future__ import annotations

import asyncio
import copy
from contextlib import closing
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
import uuid

from .jobs import MAX_OUTPUT_BYTES, MAX_TASK_BYTES, classify_output, policy_hash
from .plans import result_text

MAX_COMPARISONS = 100
MAX_RESULT_BYTES = 32 * 1024
MAX_ROW_BYTES = 128 * 1024
MAX_DATABASE_BYTES = 32 * 1024 * 1024
MAX_CRITERION_BYTES = 512
MAX_NOTE_BYTES = 2048
_HASH = re.compile(r"[0-9a-f]{64}")
_CHECKS = [{"name": "Process completion", "status": "passed"},
           {"name": "Task correctness", "status": "not_assessed"}]
_LIMITS = ("Blind presentation only: text may identify its source. Matching task, project and "
           "timeout does not prove identical code, tools or environments. A vote is not acceptance.")


def _text(value, label, maximum, *, empty=False):
    if not isinstance(value, str) or "\0" in value or (not empty and not value.strip()):
        raise ValueError(f"{label} must be text without NUL")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError as error:
        raise ValueError(f"{label} must be valid UTF-8") from error
    if size > maximum:
        raise ValueError(f"{label} exceeds its byte limit")
    return value


def _number(value, label, *, maximum=None):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or (maximum is not None and value > maximum)):
        raise ValueError(f"Invalid {label}")
    return value


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate stored field")
        value[key] = item
    return value


def _key(value):
    if value is not None and (not isinstance(value, str)
            or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value)):
        raise ValueError("idempotency_key must contain 1 to 128 ASCII letters, numbers, or ._:-")
    return value


def _evidence_hash(row):
    fields = ("project_id", "workdir", "task", "timeout_seconds", "criterion", "candidates")
    return _hash(_dump({key: row[key] for key in fields}))


class ComparisonManager:
    def __init__(self, state_dir, jobs, *, result_reader=None):
        self.state_dir = Path(state_dir).expanduser().absolute()
        self.db_path = self.state_dir / "comparisons.sqlite3"
        self.jobs = jobs
        self.result_reader = result_reader or result_text
        self._rows = {}
        self._mutex = asyncio.Lock()
        self._lease = None
        self._started = False

    def _require_started(self):
        if not self._started:
            raise RuntimeError("Comparison manager is not running")

    @staticmethod
    def _private_fd(path):
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_size > MAX_DATABASE_BYTES):
            os.close(fd)
            raise ValueError("Comparison state must be bounded owned regular files")
        os.fchmod(fd, 0o600)
        return fd

    def _open_store(self):
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = self.state_dir.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("Comparison state must be an owned real directory")
        self.state_dir.chmod(0o700)
        lease = os.fdopen(self._private_fd(self.state_dir / "owner.lock"), "a+")
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for suffix in ("-wal", "-shm", "-journal"):
                path = Path(str(self.db_path) + suffix)
                if path.exists() or path.is_symlink():
                    fd = self._private_fd(path)
                    os.close(fd)
            os.close(self._private_fd(self.db_path))
            with closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS comparisons (id TEXT PRIMARY KEY, request_key TEXT UNIQUE, data TEXT NOT NULL)")
                if db.execute("SELECT COUNT(*) FROM comparisons").fetchone()[0] > MAX_COMPARISONS:
                    raise ValueError("Comparison history limit exceeded")
                rows = {}
                for key, request_key, data in db.execute("SELECT id, request_key, data FROM comparisons"):
                    if not isinstance(data, str) or len(data.encode("utf-8")) > MAX_ROW_BYTES:
                        raise ValueError("Stored comparison exceeds its byte limit")
                    row = json.loads(data, object_pairs_hook=_unique)
                    self._validate_row(row)
                    if row["id"] != key or row["idempotency_key"] != request_key:
                        raise ValueError("Stored comparison identity mismatch")
                    rows[key] = row
            return lease, rows
        except BaseException:
            lease.close()
            raise

    @staticmethod
    def _validate_row(row):
        fields = {"version", "id", "idempotency_key", "request", "project_id", "workdir", "task",
                  "timeout_seconds", "criterion", "created_at", "voted_at", "vote", "candidates", "evidence_sha256"}
        if (not isinstance(row, dict) or set(row) != fields or type(row["version"]) is not int
                or row["version"] != 1 or not isinstance(row["id"], str)
                or not re.fullmatch(r"comparison-[0-9a-f]{32}", row["id"])):
            raise ValueError("Invalid stored comparison schema")
        _key(row["idempotency_key"])
        for field, maximum in (("project_id", 128), ("workdir", 4096), ("task", MAX_TASK_BYTES),
                               ("criterion", MAX_CRITERION_BYTES)):
            _text(row[field], field, maximum)
        if _number(row["timeout_seconds"], "timeout", maximum=3600) < 1:
            raise ValueError("Invalid timeout")
        _number(row["created_at"], "creation time")
        candidates = row["candidates"]
        if not isinstance(candidates, dict) or set(candidates) != {"A", "B"}:
            raise ValueError("Invalid stored candidates")
        candidate_fields = {"job_id", "provider_id", "provider_policy_sha256", "text", "result_sha256",
                            "stdout_sha256", "stderr_sha256", "source_status", "finished_at",
                            "independently_accepted_at_capture"}
        for candidate in candidates.values():
            if not isinstance(candidate, dict) or set(candidate) != candidate_fields:
                raise ValueError("Invalid stored candidate schema")
            for name in ("job_id", "provider_id"):
                _text(candidate[name], name, 128)
            _text(candidate["text"], "Candidate text", MAX_RESULT_BYTES)
            for name in ("provider_policy_sha256", "result_sha256", "stdout_sha256", "stderr_sha256"):
                if not isinstance(candidate[name], str) or not _HASH.fullmatch(candidate[name]):
                    raise ValueError("Invalid stored evidence hash")
            if (candidate["result_sha256"] != _hash(candidate["text"])
                    or candidate["source_status"] not in {"completed", "accepted"}
                    or type(candidate["independently_accepted_at_capture"]) is not bool):
                raise ValueError("Stored result evidence changed")
            _number(candidate["finished_at"], "finish time")
        ids = sorted(candidate["job_id"] for candidate in candidates.values())
        if ids[0] == ids[1] or row["request"] != {"job_ids": ids, "criterion": row["criterion"]}:
            raise ValueError("Stored request does not match candidates")
        vote = row["vote"]
        if vote is None:
            if row["voted_at"] is not None:
                raise ValueError("Invalid stored vote time")
        else:
            if not isinstance(vote, dict) or set(vote) != {"choice", "note"}:
                raise ValueError("Invalid stored vote schema")
            if vote["choice"] not in ("A", "B", "tie"):
                raise ValueError("Invalid stored vote")
            _text(vote["note"], "Vote note", MAX_NOTE_BYTES)
            if _number(row["voted_at"], "vote time") < row["created_at"]:
                raise ValueError("Invalid stored vote time")
        if row["evidence_sha256"] != _evidence_hash(row):
            raise ValueError("Stored comparison evidence changed")

    def _write(self, row):
        self._validate_row(row)
        data = _dump(row)
        if len(data.encode("utf-8")) > MAX_ROW_BYTES:
            raise ValueError("Comparison exceeds its storage limit")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("INSERT INTO comparisons (id,request_key,data) VALUES (?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                       (row["id"], row["idempotency_key"], data))
        self._rows[row["id"]] = row

    async def start(self):
        async with self._mutex:
            if self._started:
                return
            self._lease, self._rows = self._open_store()
            self._started = True

    async def stop(self):
        async with self._mutex:
            if self._started:
                self._lease.close()
                self._lease = None
                self._started = False

    def get(self, comparison_id):
        self._require_started()
        if not isinstance(comparison_id, str) or comparison_id not in self._rows:
            raise KeyError("Unknown comparison")
        row = self._rows[comparison_id]
        public = {key: copy.deepcopy(row[key]) for key in
                  ("id", "project_id", "task", "timeout_seconds", "criterion", "created_at", "voted_at", "vote")}
        public.update(comparison_id=row["id"], status="voted" if row["vote"] else "awaiting_vote",
                      independently_accepted=False, limitations=_LIMITS,
                      candidates=[{"label": label, "text": row["candidates"][label]["text"],
                                   "checks": copy.deepcopy(_CHECKS)} for label in ("A", "B")])
        if row["vote"]:
            public["reveal"] = {label: {key: copy.deepcopy(value) for key, value in candidate.items() if key != "text"}
                                for label, candidate in row["candidates"].items()}
            public["evidence_sha256"] = row["evidence_sha256"]
        return public

    def list(self):
        self._require_started()
        return [self.get(row["id"]) for row in sorted(self._rows.values(), key=lambda item: item["created_at"], reverse=True)]

    def summaries(self):
        self._require_started()
        return [{"id": row["id"], "comparison_id": row["id"], "project_id": row["project_id"],
                 "criterion": row["criterion"], "created_at": row["created_at"], "voted_at": row["voted_at"],
                 "status": "voted" if row["vote"] else "awaiting_vote", "independently_accepted": False}
                for row in sorted(self._rows.values(), key=lambda item: item["created_at"], reverse=True)]

    def _capture(self, job_id):
        job = self.jobs.get(job_id)
        if (job.get("id") != job_id or job.get("status") not in {"completed", "accepted"}
                or type(job.get("exit_code")) is not int or job["exit_code"] != 0):
            raise ValueError("Both jobs must have completed successfully")
        _number(job.get("finished_at"), "job finish time")
        for name, maximum in (("project_id", 128), ("workdir", 4096), ("task", MAX_TASK_BYTES), ("provider_id", 128)):
            _text(job.get(name), name, maximum)
        if _number(job.get("timeout_seconds"), "job timeout", maximum=3600) < 1:
            raise ValueError("Invalid job timeout")
        provider = job["provider_id"]
        if (provider not in self.jobs.providers
                or job.get("provider_policy_sha256") != policy_hash(self.jobs.providers[provider])):
            raise ValueError("Original provider policy is unavailable or changed")
        stdout = _text(job.get("stdout"), "Job output", MAX_OUTPUT_BYTES)
        stderr = _text(job.get("stderr"), "Job error output", MAX_OUTPUT_BYTES, empty=True)
        if classify_output(stdout, stderr, 0)[0] != "completed":
            raise ValueError("Job output does not describe a successful process")
        try:
            text = self.result_reader(copy.deepcopy(job))
        except Exception as error:
            raise ValueError("Candidate result could not be read; no comparison was saved") from error
        text = _text(text, "Candidate result", MAX_RESULT_BYTES)
        candidate = {"job_id": job_id, "provider_id": provider,
                     "provider_policy_sha256": job["provider_policy_sha256"], "text": text,
                     "result_sha256": _hash(text), "stdout_sha256": _hash(stdout), "stderr_sha256": _hash(stderr),
                     "source_status": job["status"], "finished_at": job["finished_at"],
                     "independently_accepted_at_capture": job.get("independently_accepted") is True}
        return job, candidate

    async def create(self, job_ids, *, criterion, idempotency_key=None):
        self._require_started()
        if not isinstance(job_ids, list) or len(job_ids) != 2:
            raise ValueError("Select exactly two distinct jobs")
        ids = sorted(_text(value, "Job ID", 128) for value in job_ids)
        if ids[0] == ids[1]:
            raise ValueError("Select exactly two distinct jobs")
        criterion = _text(criterion, "Comparison criterion", MAX_CRITERION_BYTES).strip()
        _key(idempotency_key)
        request = {"job_ids": ids, "criterion": criterion}
        async with self._mutex:
            self._require_started()
            if idempotency_key is not None:
                for row in self._rows.values():
                    if row["idempotency_key"] == idempotency_key:
                        if row["request"] != request:
                            raise ValueError("idempotency_key already identifies a different comparison")
                        return self.get(row["id"])
            if len(self._rows) >= MAX_COMPARISONS:
                raise ValueError("Comparison history limit reached")
            pairs = [self._capture(job_id) for job_id in ids]
            first, second = pairs[0][0], pairs[1][0]
            fields = ("project_id", "workdir", "task", "timeout_seconds")
            if any(first[field] != second[field] for field in fields):
                raise ValueError("Jobs must have identical project, workdir, task and timeout")
            if secrets.randbelow(2):
                pairs.reverse()
            row = {"version": 1, "id": "comparison-" + uuid.uuid4().hex, "idempotency_key": idempotency_key,
                   "request": request, "criterion": criterion, "created_at": time.time(), "voted_at": None,
                   "vote": None, "candidates": dict(zip(("A", "B"), (pair[1] for pair in pairs))),
                   **{field: first[field] for field in fields}}
            row["evidence_sha256"] = _evidence_hash(row)
            self._write(row)
            return self.get(row["id"])

    async def vote(self, comparison_id, choice, note):
        self._require_started()
        if choice not in ("A", "B", "tie"):
            raise ValueError("Vote must be A, B or tie")
        note = _text(note, "Vote note", MAX_NOTE_BYTES).strip()
        async with self._mutex:
            self._require_started()
            if not isinstance(comparison_id, str) or comparison_id not in self._rows:
                raise KeyError("Unknown comparison")
            row = copy.deepcopy(self._rows[comparison_id])
            vote = {"choice": choice, "note": note}
            if row["vote"]:
                if row["vote"] != vote:
                    raise ValueError("A recorded vote cannot be changed")
                return self.get(comparison_id)
            row.update(vote=vote, voted_at=max(time.time(), row["created_at"]))
            self._write(row)
            return self.get(comparison_id)
