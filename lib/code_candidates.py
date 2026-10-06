"""Bounded Git snapshots for durable code stages, without source-index changes.

Snapshots are local transport artifacts, never acceptance or publish commits.
Only regular files are supported; symlinks, submodules and private run data fail
closed. Git filters and checkout hooks are not executed while materializing.
"""
from __future__ import annotations

import contextvars
from functools import wraps
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import stat
import subprocess
import tempfile
import time

CANDIDATE_PATTERN = r"candidate-[0-9a-f]{64}"
MAX_FILES = 10000
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_LIST_BYTES = 8 * 1024 * 1024
MAX_SNAPSHOT_SECONDS = 90
_DEADLINE = contextvars.ContextVar("candidate_deadline", default=None)


def _bounded(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        deadline = time.monotonic() + MAX_SNAPSHOT_SECONDS
        previous = _DEADLINE.get()
        token = _DEADLINE.set(min(previous, deadline) if previous is not None else deadline)
        try:
            return function(*args, **kwargs)
        finally:
            _DEADLINE.reset(token)
    return wrapped


PRIVATE_PARTS = {".runs", ".state", ".vendor", ".venv", "venv", "runs"}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def git(directory, *args, data=None, environment=None, limit=MAX_LIST_BYTES, allowed_codes=(0,)):
    """Keep Git output bounded and scrub inherited repository selectors."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1"})
    env.update(environment or {})
    deadline = min(_DEADLINE.get() or float("inf"), time.monotonic() + 30)
    with tempfile.TemporaryFile() as input_stream:
        if data is not None:
            input_stream.write(data)
            input_stream.seek(0)
        process = subprocess.Popen(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                                    "-c", "core.untrackedCache=false", "-C", str(directory), *args],
                                   stdin=input_stream if data is not None else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        chunks, size = [], 0
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise ValueError("Candidate Git operation exceeded its time bound")
                    chunk = os.read(process.stdout.fileno(), min(65536, limit + 1 - size))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("Candidate Git output exceeded its byte bound")
            if process.wait(timeout=max(.001, deadline - time.monotonic())) not in allowed_codes:
                raise ValueError("Bounded candidate Git operation failed")
            return b"".join(chunks)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()


def repository_identity(directory):
    root = Path(git(directory, "rev-parse", "--show-toplevel").decode().strip()).resolve(strict=True)
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    if common.resolve(strict=True) != common or not common.is_dir():
        raise ValueError("Candidate repository metadata changed identity")
    info = common.stat()
    return {"repository": str(root), "git_common_dir": str(common), "device": info.st_dev, "inode": info.st_ino}


def _name(raw):
    try:
        name = raw.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("Candidate paths must be UTF-8") from error
    parts = PurePosixPath(name).parts
    if (not name or len(raw) > 1024 or name.startswith("/") or not parts or ".." in parts
            or any(part.lower() == ".git" for part in parts) or str(PurePosixPath(name)) != name):
        raise ValueError("Candidate has an unsafe path")
    return name


def _private(name):
    parts = PurePosixPath(name).parts
    leaf = parts[-1]
    return (any(part in PRIVATE_PARTS for part in parts)
            or (leaf == ".env" or (leaf.startswith(".env.") and leaf not in {".env.example", ".env.sample"}))
            or (len(parts) == 1 and re.fullmatch(r"mcp(?:[-.].*)?\.json", leaf) is not None))


def _names(directory):
    if git(directory, "ls-files", "--unmerged", "-z"):
        raise ValueError("Candidate contains unresolved index conflicts")
    tracked = set(filter(None, git(directory, "ls-files", "--cached", "-z").split(b"\0")))
    extras = set(filter(None, git(directory, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0")))
    if len(tracked | extras) > MAX_FILES:
        raise ValueError("Candidate file count exceeds its bound")
    names = []
    for raw in sorted(tracked | extras):
        name = _name(raw)
        if _private(name):
            if raw in tracked:
                raise ValueError("Candidate tracks private runtime or account data")
            continue
        names.append(name)
    return names


def _read_file(root, name):
    path = root / name
    # Check ancestors before opening, and recheck identity after reading. This is
    # drift detection within a same-user trust boundary, not an OS sandbox.
    parent = path.parent
    if not parent.exists():
        return None
    if parent.resolve(strict=True) != parent:
        raise ValueError("Candidate path traverses a symlink")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    before = os.fstat(fd)
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != os.getuid()
            or before.st_size > MAX_FILE_BYTES):
        os.close(fd)
        raise ValueError("Candidate requires bounded owned regular files without hard links")
    with os.fdopen(fd, "rb") as stream:
        value = stream.read(MAX_FILE_BYTES + 1)
        after = os.fstat(stream.fileno())
    current = path.lstat()
    identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)
    if (len(value) != before.st_size or identity(before) != identity(after) or identity(before) != identity(current)
            or parent.resolve(strict=True) != parent):
        raise ValueError("Candidate file changed during capture")
    return value, "100755" if before.st_mode & 0o111 else "100644"


@_bounded
def snapshot(directory, expected_head, *, write=False):
    """Hash the actual working tree, including staged/unstaged additions/deletions."""
    root = Path(git(directory, "rev-parse", "--show-toplevel").decode().strip())
    if root.resolve(strict=True) != root:
        raise ValueError("Candidate working tree changed identity")
    if git(root, "rev-parse", "HEAD").decode().strip() != expected_head:
        raise ValueError("Candidate worktree HEAD changed")
    names = _names(root)
    files, total = [], 0
    deadline = time.monotonic() + MAX_SNAPSHOT_SECONDS
    # A private alternate index avoids modifying the worker's staged state.
    with tempfile.TemporaryDirectory(prefix="harness-candidate-") as temporary:
        environment = {"GIT_INDEX_FILE": str(Path(temporary) / "index")}
        git(root, "read-tree", "--empty", environment=environment)
        records = []
        for name in names:
            if time.monotonic() > deadline:
                raise ValueError("Candidate snapshot exceeded its time bound")
            observed = _read_file(root, name)
            if observed is None:
                continue
            raw, mode = observed
            total += len(raw)
            if total > MAX_TOTAL_BYTES:
                raise ValueError("Candidate bytes exceed their total bound")
            args = ["hash-object", "--no-filters"] + (["-w"] if write else []) + ["--stdin"]
            blob = git(root, *args, data=raw).decode().strip()
            files.append({"path": name, "mode": mode, "blob": blob, "bytes": len(raw)})
            records.append(f"{mode} {blob}\t{name}".encode() + b"\0")
        # write-tree needs the newly hashed blobs to exist. Verification never
        # writes objects: compare the canonical file manifest instead of a tree.
        tree = None
        if write:
            git(root, "update-index", "-z", "--index-info", data=b"".join(records), environment=environment)
            tree = git(root, "write-tree", environment=environment).decode().strip()
    if _names(root) != names or git(root, "rev-parse", "HEAD").decode().strip() != expected_head:
        raise ValueError("Candidate working tree changed during capture")
    return {"tree": tree, "files": files, "captured_bytes": total}


def _object(repository, oid, kind, *, limit):
    raw = git(repository, "cat-file", kind, oid, limit=limit)
    observed = git(repository, "hash-object", "-t", kind, "--stdin", data=raw).decode().strip()
    if observed != oid:
        raise ValueError("Candidate Git object failed integrity verification")
    return raw


@_bounded
def tree_manifest(repository, tree):
    _object(repository, tree, "tree", limit=MAX_LIST_BYTES)
    records = git(repository, "ls-tree", "--full-tree", "-r", "-t", "-z", tree).split(b"\0")
    if len(records) - 1 > MAX_FILES * 2:
        raise ValueError("Candidate file count exceeds its bound")
    files, total = [], 0
    for record in filter(None, records):
        header, raw_name = record.split(b"\t", 1)
        mode, kind, oid = header.decode().split()
        name = _name(raw_name)
        if mode == "040000" and kind == "tree":
            _object(repository, oid, "tree", limit=MAX_LIST_BYTES)
            continue
        if len(files) >= MAX_FILES:
            raise ValueError("Candidate file count exceeds its bound")
        if mode not in {"100644", "100755"} or kind != "blob" or _private(name):
            raise ValueError("Candidate tree contains unsupported or private entries")
        raw = _object(repository, oid, "blob", limit=MAX_FILE_BYTES)
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise ValueError("Candidate bytes exceed their total bound")
        files.append({"path": name, "mode": mode, "blob": oid, "bytes": len(raw)})
    return sorted(files, key=lambda value: value["path"].encode("utf-8"))


def make_commit(repository, tree, base_commit, source_job_id):
    # Fixed metadata makes retries deterministic. This private transport commit
    # is intentionally unsigned and must not be published as a delivery commit.
    raw = (f"tree {tree}\nparent {base_commit}\n"
           "author Harness snapshot <snapshot@localhost> 0 +0000\n"
           "committer Harness snapshot <snapshot@localhost> 0 +0000\n\n"
           f"Private code candidate from {source_job_id}\n").encode()
    return git(repository, "hash-object", "-t", "commit", "-w", "--stdin", data=raw).decode().strip()


@_bounded
def verify_objects(candidate, files=None):
    repository, commit, tree = (candidate[key] for key in ("repository", "commit", "tree"))
    raw = _object(repository, commit, "commit", limit=8192)
    lines = raw.split(b"\n")
    if lines[:2] != [f"tree {tree}".encode(), f"parent {candidate['base_commit']}".encode()]:
        raise ValueError("Candidate commit provenance does not match its manifest")
    observed = tree_manifest(repository, tree)
    if files is not None and observed != files:
        raise ValueError("Candidate tree does not match its immutable manifest")
    return observed


@_bounded
def materialize(candidate, destination):
    """Create a fresh detached worktree by writing verified blobs, without filters."""
    files = verify_objects(candidate)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink() or destination.parent.resolve(strict=True) != destination.parent:
        raise ValueError("Candidate destination must be a new path under a real directory")
    git(candidate["repository"], "worktree", "add", "--detach", "--no-checkout", str(destination), candidate["commit"])
    for entry in files:
        path = destination / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = _object(candidate["repository"], entry["blob"], "blob", limit=MAX_FILE_BYTES)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o755 if entry["mode"] == "100755" else 0o644)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
    git(destination, "read-tree", candidate["commit"])
    verify_checkout(destination, candidate["commit"], candidate["tree"])
    return destination


@_bounded
def verify_checkout(directory, commit, tree):
    observed = snapshot(directory, commit)
    expected = tree_manifest(directory, tree)
    if observed["files"] != expected:
        raise ValueError("Candidate checkout changed from its immutable revision")
    return {**observed, "tree": tree}
