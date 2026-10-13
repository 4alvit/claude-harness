"""Shared read-only contracts for Workbench HTTP and the trusted host CLI."""
from contextlib import closing
from pathlib import Path
import sqlite3

from lib.operation_contracts import Operation, Registry, parse_json
from .artifacts import artifact_view, result_view


def job_view(job, detail=False):
    value = {k: v for k, v in job.items() if k not in {"stdout", "stderr", "output"}}
    value["error"] = (job.get("reason") or job.get("error_code")) if job.get("status") in {"failed", "timed_out", "uncertain"} else None
    if detail:
        value["output"] = job.get("stdout", "") + ("\n" + job["stderr"] if job.get("stderr") else "")
    elif isinstance(value.get("task"), str) and len(value["task"].encode("utf-8")) > 400:
        value["task"] = value["task"].encode("utf-8")[:400].decode("utf-8", "ignore") + "…"
        value["task_truncated"] = True
    return value


def obj(properties, required=None):
    return {"type": "object", "properties": properties, "required": list(properties) if required is None else required,
            "additionalProperties": False}


def string(limit, **extra):
    return {"type": "string", "maxLength": limit, **extra}


ID = string(64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
HASH = string(64, pattern=r"^[a-f0-9]{64}$")
DESCRIPTOR = {"id": HASH, "name": string(256), "media_type": string(64),
              "bytes": {"type": "integer", "minimum": 0, "maximum": 2 * 1024 * 1024},
              "preview_kind": {"enum": ["text", "image", "download"]}, "sha256": HASH}
REPORT = obj({"outcome": {"enum": ["succeeded", "partial", "blocked", "needs_input"]}, "summary": string(4000),
              **{key: {"type": "array", "items": string(1024), "maxItems": 16} for key in ("evidence", "changes", "blockers")}})
RESULT = obj({"job_id": ID, "status": string(64), "report": {"anyOf": [REPORT, {"type": "null"}]},
              "report_source": {"enum": ["report_result", None]}, "notices": {"type": "array", "maxItems": 4, "items": string(300)},
              "artifacts": {"type": "array", "maxItems": 32, "items": obj(DESCRIPTOR)},
              "artifacts_truncated": {"type": "boolean"}, "independently_accepted": {"type": "boolean"}})


def build_registry(jobs=None, providers=None):
    """Discovery needs no configuration, database, worker or service process."""
    return Registry([
        Operation("workbench.job.inspect", "Inspect one job and its bounded raw output.", obj({"job_id": ID}),
                  {"type": "object", "properties": {"id": ID, "status": string(64), "output": string(600000)},
                   "required": ["id", "status", "output"], "additionalProperties": True},
                  (lambda job_id: job_view(jobs.get(job_id), True)) if jobs else None, read_only=True, idempotent=True),
        Operation("workbench.job.result", "Read a verified harness report and bounded artifact manifest.", obj({"job_id": ID}), RESULT,
                  (lambda job_id: result_view(jobs.get(job_id), providers or {})) if jobs else None, read_only=True, idempotent=True),
        Operation("workbench.artifact.read", "Read one content-bound artifact as base64; HTML and SVG remain downloads.",
                  obj({"job_id": ID, "artifact_id": HASH}), obj({**DESCRIPTOR, "encoding": {"const": "base64"}, "data": string(2796204)}),
                  (lambda job_id, artifact_id: artifact_view(jobs.get(job_id), providers or {}, artifact_id)) if jobs else None,
                  read_only=True, idempotent=True),
    ], max_response_bytes=4 * 1024 * 1024)


class ReadOnlyJobs:
    """Open an existing job database without recovering or dispatching its queue."""
    def __init__(self, state):
        self.path = Path(state).expanduser().absolute() / "jobs" / "jobs.sqlite3"
        if self.path != self.path.resolve(strict=True) or not self.path.is_file():
            raise ValueError("Expected an existing job database without symlinks")

    def get(self, job_id):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT CASE WHEN length(CAST(data AS BLOB)) <= 4194304 THEN data END FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row or row[0] is None:
            raise ValueError("Job is absent or exceeds the stored record limit")
        value = parse_json(row[0])
        if not isinstance(value, dict) or value.get("id") != job_id:
            raise ValueError("Invalid stored job identity")
        return value
