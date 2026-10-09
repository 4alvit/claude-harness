"""Deterministic candidate diff bundles and structural review coverage checks."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

import code_candidates

MAX_FILES = 128
MAX_FILE_DIFF = 64 * 1024
MAX_DIFF_BYTES = 1024 * 1024
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _publish(path, raw):
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.stat().st_size != len(raw) or path.read_bytes() != raw:
            raise ValueError("Review bundle evidence changed")
    else:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())


@code_candidates._bounded
def build(candidate, directory):
    """Write reproducible bounded bundles without injecting their bodies into startup."""
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.resolve() != directory:
        raise ValueError("Review directory must not traverse symlinks")
    repo, base, commit = (candidate[key] for key in ("repository", "base_commit", "commit"))
    common = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", "--inter-hunk-context=0",
              "--diff-algorithm=myers", "--no-indent-heuristic")
    names = code_candidates.git(repo, *common, "--name-only", "-z", base, commit, "--", limit=128 * 1024)
    paths = sorted({code_candidates._name(raw) for raw in names.split(b"\0") if raw}, key=lambda p: p.encode())
    if len(paths) > MAX_FILES:
        raise ValueError("Review exceeds 128 changed files; split the candidate")
    files, total = [], 0
    for index, path in enumerate(paths):
        raw = code_candidates.git(repo, *common, "--unified=0", "--binary", base, commit, "--", ":(literal)" + path, limit=MAX_FILE_DIFF)
        total += len(raw)
        if total > MAX_DIFF_BYTES:
            raise ValueError("Review exceeds 1 MiB of diff evidence; split the candidate")
        text = raw.decode("utf-8", errors="replace")
        hunks = [{"old_start": int(m[1]), "old_count": int(m[2]) if m[2] is not None else 1,
                  "new_start": int(m[3]), "new_count": int(m[4]) if m[4] is not None else 1}
                 for m in _HUNK.finditer(text)]
        name = f"file-{index:03d}.diff"
        _publish(directory / name, raw)
        files.append({"id": index, "path": path, "bundle": name,
                      "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "hunks": hunks})
    manifest = {"schema_version": 1, "candidate_id": candidate["candidate_id"], "base_commit": base,
                "commit": commit, "files": files, "total_diff_bytes": total}
    raw = _canonical(manifest)
    if len(raw) > 128 * 1024:
        raise ValueError("Review hunk manifest exceeds 128 KiB; split the candidate")
    _publish(directory / "manifest.json", raw)
    return {"path": str(directory / "manifest.json"), "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw), "file_count": len(files), "manifest": manifest}


def validate(review, evidence):
    """Check coverage claims and diff locations, not whether human-quality review occurred."""
    coverage = review.get("coverage")
    files = evidence["manifest"]["files"]
    if (not isinstance(coverage, dict) or set(coverage) != {"manifest_sha256", "reviewed_file_ids"}
            or coverage["manifest_sha256"] != evidence["sha256"]
            or not isinstance(coverage["reviewed_file_ids"], list)
            or any(type(value) is not int for value in coverage["reviewed_file_ids"])
            or sorted(coverage["reviewed_file_ids"]) != list(range(len(files)))):
        raise ValueError("Review must cover every changed file exactly once in the bound manifest")
    by_path = {item["path"]: item for item in files}
    for finding in review["findings"]:
        location = finding.get("location")
        if (not isinstance(location, dict) or set(location) != {"path", "side", "line"}
                or location["path"] not in by_path or location["side"] not in {"old", "new", "file"}
                or type(location["line"]) is not int):
            raise ValueError("Finding requires an exact changed path and diff location")
        entry = by_path[location["path"]]
        side, line = location["side"], location["line"]
        if side == "file":
            valid = not entry["hunks"] and line == 0
        else:
            valid = any(h[side + "_count"] > 0 and h[side + "_start"] <= line < h[side + "_start"] + h[side + "_count"]
                        for h in entry["hunks"])
        if not valid:
            raise ValueError("Finding line must fall within a changed hunk; file:0 is only for nontext changes")
