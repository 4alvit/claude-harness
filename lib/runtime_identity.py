"""Frozen coordinator identity and same-host compatibility checks.

The source fingerprint covers coordinator/runner Python sources, not mutable
skills, generated configuration or documentation. This is an upgrade guard for
cooperating processes, not a security boundary or a lock against external edits.
"""
from __future__ import annotations

from contextlib import closing
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import types
import uuid

COMPATIBILITY_VERSION = 1
_MODULE_CODE = sys._getframe().f_code


class RuntimeMismatchError(ValueError):
    """The loaded runtime must not mutate this coordinator pool."""


def _code_hash(code):
    # marshal's reference sharing can differ between a pyc-loaded and freshly
    # compiled object. Serialize code values, not object identity or filenames.
    def normalize(value):
        if isinstance(value, types.CodeType):
            attributes = ("co_argcount", "co_posonlyargcount", "co_kwonlyargcount",
                          "co_nlocals", "co_stacksize", "co_flags", "co_code", "co_consts",
                          "co_names", "co_varnames", "co_freevars", "co_cellvars", "co_name",
                          "co_qualname", "co_firstlineno", "co_linetable", "co_exceptiontable")
            return {key: normalize(getattr(value, key)) for key in attributes}
        if isinstance(value, tuple):
            return [normalize(item) for item in value]
        if isinstance(value, frozenset):
            return {"frozenset": sorted((normalize(item) for item in value), key=repr)}
        if isinstance(value, bytes):
            return {"bytes": value.hex()}
        return {"type": type(value).__name__, "value": repr(value)}
    return hashlib.sha256(json.dumps(normalize(code), sort_keys=True).encode()).hexdigest()


def _sources(root):
    paths = sorted((root / "lib").glob("*.py"))
    paths += [root / "bin/harness", root / "bin/harness-mcp"]
    manifest, contents = {}, {}
    for path in paths:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise RuntimeMismatchError("Coordinator source is missing, linked or too large; reconnect after a complete upgrade")
        raw = path.read_bytes()
        name = str(path.relative_to(root))
        contents[name] = raw
        manifest[name] = hashlib.sha256(raw).hexdigest()
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest(), contents


def _revision(root):
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    try:
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), "rev-parse", "HEAD"],
                                capture_output=True, text=True, timeout=2, env=environment)
        value = result.stdout.strip()
        return value if result.returncode == 0 and len(value) in (40, 64) and all(c in "0123456789abcdef" for c in value) else None
    except (OSError, subprocess.SubprocessError):
        return None


class RuntimeIdentity:
    """Capture once at module import; never relabel cached code on Store creation."""

    def __init__(self, root, executed=None, *, compatibility_version=COMPATIBILITY_VERSION):
        self.root = Path(root).resolve(strict=True)
        self.compatibility_version = compatibility_version
        self.instance_id = uuid.uuid4().hex
        self.pid = os.getpid()
        self.started_at = dt.datetime.now(dt.timezone.utc).isoformat()
        self.source_revision = _revision(self.root)
        self.loaded_source_sha256, contents = _sources(self.root)
        executed = dict(executed or {})
        if self.root == Path(__file__).resolve().parents[1]:
            executed["lib/runtime_identity.py"] = _MODULE_CODE
        loaded = {name: _code_hash(code) for name, code in executed.items()}
        self.loaded_code_sha256 = hashlib.sha256(json.dumps(loaded, sort_keys=True).encode()).hexdigest() if loaded else None
        self.loaded_code_scope = sorted(loaded)
        self.source_consistent_at_load = all(name in contents and _code_hash(compile(
            contents[name], code.co_filename, "exec", dont_inherit=True, optimize=sys.flags.optimize)) == loaded[name]
            for name, code in executed.items())
        self._stale = not self.source_consistent_at_load

    def status(self):
        current, reason = None, None
        try:
            current, _ = _sources(self.root)
        except (OSError, RuntimeMismatchError):
            reason = "Coordinator source is unavailable; reconnect after a complete upgrade"
        if current != self.loaded_source_sha256:
            self._stale = True
        if self._stale:
            reason = reason or "Coordinator source changed since code was loaded; reconnect every shared-pool client"
        return {"instance_id": self.instance_id, "pid": self.pid, "started_at": self.started_at,
                "start_metadata": "coordinator runtime import time", "source_root": str(self.root),
                "loaded_source_sha256": self.loaded_source_sha256, "loaded_code_sha256": self.loaded_code_sha256,
                "loaded_code_scope": self.loaded_code_scope, "source_revision": self.source_revision,
                "revision_metadata": "checkout HEAD at import; the source fingerprint includes uncommitted code",
                "compatibility_version": self.compatibility_version, "current_source_sha256": current,
                "source_matches_loaded": not self._stale, "mutation_allowed": not self._stale,
                "legacy_participants_fenced": False, "reason": reason}

    def assert_current(self):
        state = self.status()
        if not state["mutation_allowed"]:
            raise RuntimeMismatchError(state["reason"])


def capture(root, executed=None):
    return RuntimeIdentity(root, executed)


def pool_version(path):
    """Read the additive compatibility record without creating or changing files."""
    path = Path(path)
    if not path.exists():
        return None
    if path.is_symlink():
        raise RuntimeMismatchError("Coordinator database must not be a symlink")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runtime_compatibility'").fetchone()
        if not exists:
            return None  # First guarded enrollment does not fence legacy processes.
        row = db.execute("SELECT compatibility_version FROM runtime_compatibility WHERE id=1").fetchone()
        if row is None or type(row[0]) is not int or row[0] < 1:
            raise RuntimeMismatchError("Coordinator pool compatibility record is invalid")
        return row[0]


def check_pool(db, version):
    row = db.execute("SELECT compatibility_version FROM runtime_compatibility WHERE id=1").fetchone()
    if row is None or type(row[0]) is not int or row[0] != version:
        raise RuntimeMismatchError("Incompatible coordinator pool version; preserve its state and use the reviewed upgrade procedure")
