"""Bounded, inert presentation of evidence belonging to a completed FCC job."""
from contextlib import contextmanager
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from lib.run_reports import RUN_ID_PATTERN, _open_directory, _read_json, read_report
from .jobs import policy_hash

MAX_FILE = 2 * 1024 * 1024
MAX_SCAN = 16 * 1024 * 1024
MAX_FILES = 32
MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".webp": "image/webp", ".txt": "text/plain",
         ".md": "text/plain", ".json": "application/json", ".csv": "text/plain",
         ".log": "text/plain", ".pdf": "application/pdf"}


def _read(fd, name, limit):
    child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        before = os.fstat(child)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or before.st_uid != os.getuid() or before.st_size > limit):
            raise ValueError("Artifact is not a bounded, owned regular file")
        with os.fdopen(child, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        after = os.fstat(child)
        if (len(data) > limit or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise ValueError("Artifact changed during the read")
        return data
    finally:
        os.close(child)


@contextmanager
def _run(job, providers):
    config = providers.get(job.get("provider_id"), {})
    if config.get("prompt_style") != "fcc":
        raise ValueError("Structured artifacts are available for FCC jobs only")
    if job.get("status") not in {"completed", "accepted"}:
        raise ValueError("Structured artifacts become available after completion")
    if job.get("provider_policy_sha256") != policy_hash(config):
        raise ValueError("Provider configuration changed; use the original run evidence")
    envelope = json.loads(job.get("stdout", ""))
    run_id = envelope.get("run_id") if isinstance(envelope, dict) else None
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise ValueError("Job output has no valid FCC run identity")
    executable = Path(config["argv"][0])
    if not executable.is_absolute() or executable.name != "harness" or executable.parent.name != "bin":
        raise ValueError("FCC artifacts require the configured absolute bin/harness executable")
    directory, fd = _open_directory(executable.resolve().parents[1] / ".runs" / run_id)
    try:
        status = _read_json(fd, "status.json", 256 * 1024)
        if (status.get("run_id") != run_id or status.get("status") != "completed"
                or envelope.get("status") != "completed" or status.get("workdir") != job.get("workdir")
                or envelope.get("workdir") != job.get("workdir")
                or _read(fd, "task.md", 12000).decode("utf-8") != job.get("task")):
            raise ValueError("Run evidence does not match the completed job")
        yield directory, fd, run_id, status
    finally:
        os.close(fd)


def _scan(fd, run_id):
    found, budget = [], {"bytes": 0, "entries": 0, "truncated": False}

    def walk(parent, prefix="", depth=0):
        # scandir is consumed incrementally; huge directories cannot allocate an
        # unbounded list before the entry limit is checked.
        with os.scandir(parent) as entries:
            for entry in entries:
                budget["entries"] += 1
                if budget["entries"] > 128 or len(found) >= MAX_FILES:
                    budget["truncated"] = True
                    break
                name = prefix + entry.name
                if len(name) > 256 or any(ord(c) < 32 for c in name):
                    budget["truncated"] = True
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if depth >= 3:
                            budget["truncated"] = True
                            continue
                        child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                        try:
                            walk(child, name + "/", depth + 1)
                        finally:
                            os.close(child)
                        continue
                    remaining = MAX_SCAN - budget["bytes"]
                    data = _read(parent, entry.name, min(MAX_FILE, remaining))
                    budget["bytes"] += len(data)
                    sha = hashlib.sha256(data).hexdigest()
                    identity = hashlib.sha256((run_id + "\0" + name + "\0" + sha).encode()).hexdigest()
                    media = MEDIA.get(Path(name).suffix.lower(), "application/octet-stream")
                    kind = "image" if media.startswith("image/") else "text" if media in {"text/plain", "application/json"} else "download"
                    found.append(({"id": identity, "name": name, "media_type": media,
                                   "bytes": len(data), "preview_kind": kind, "sha256": sha}, data))
                except (OSError, ValueError, UnicodeError):
                    budget["truncated"] = True

    try:
        child = os.open("artifacts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    except FileNotFoundError:
        return [], False
    try:
        walk(child)
    finally:
        os.close(child)
    return sorted(found, key=lambda item: item[0]["name"]), budget["truncated"]


def result_view(job, providers):
    value = {"job_id": job["id"], "status": job["status"], "report": None,
             "report_source": None, "notices": [], "artifacts": [], "artifacts_truncated": False,
             "independently_accepted": job.get("independently_accepted") is True}
    try:
        with _run(job, providers) as (directory, fd, run_id, status):
            try:
                report = read_report(directory, run_id, None)
                current = os.stat(directory, follow_symlinks=False)
                pinned = os.fstat(fd)
                if (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
                    raise ValueError("Run directory changed during the read")
                if report and status.get("report_source") == "report_result":
                    value["report"] = {"outcome": report["outcome"], "summary": report["summary"],
                        **{key: [item[:1024] for item in report[key][:16]] for key in ("evidence", "changes", "blockers")}}
                    value["report_source"] = "report_result"
                    if any(len(report[k]) > 16 or any(len(x) > 1024 for x in report[k]) for k in ("evidence", "changes", "blockers")):
                        value["notices"].append("Report preview truncated; inspect the original run for full evidence")
                else:
                    value["notices"].append("No verified structured report; inspect raw output")
            except (OSError, ValueError):
                value["notices"].append("Structured report could not be verified; inspect the original run")
            artifacts, truncated = _scan(fd, run_id)
            value["artifacts"] = [item for item, _ in artifacts]
            value["artifacts_truncated"] = truncated
    except (OSError, ValueError, KeyError, UnicodeError) as error:
        value["notices"].append(str(error)[:300])
    return value


def artifact_view(job, providers, artifact_id):
    with _run(job, providers) as (_, fd, run_id, _):
        artifacts, _ = _scan(fd, run_id)
        for descriptor, data in artifacts:
            if descriptor["id"] == artifact_id:
                return {**descriptor, "encoding": "base64", "data": base64.b64encode(data).decode("ascii")}
    raise ValueError("Artifact is absent, changed, or outside the bounded result list; refresh the result")
