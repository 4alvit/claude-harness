"""Opt-in retrieval of compact, independently accepted run observations.

``record_acceptance`` is a trusted coordinator attestation API, not a verifier.
Call it only after actually performing the named checks. It is deliberately not
a worker tool. Worker reports and historical acceptance.json files are never
imported automatically. Receipts live outside historical .runs and bind the
accepted revision, run and evidence hashes. Search revalidates those bindings.

This detects stale evidence and accidental edits, not a malicious process with
the same OS user: workspace workers are not filesystem sandboxes. Retrieval is
explicit, bounded and contains observations, never new instructions.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat

try:
    from .nofollow import open_directory_component
except ImportError:  # Direct entrypoints also put lib itself on sys.path.
    from nofollow import open_directory_component

try:
    from .run_reports import RUN_ID_PATTERN
except ImportError:  # Direct entrypoints also put lib itself on sys.path.
    from run_reports import RUN_ID_PATTERN

MAX_RECORDS = 512
MAX_RECEIPT_BYTES = 32 * 1024
MAX_EVIDENCE_BYTES = 64 * 1024 * 1024
MAX_SEARCH_EVIDENCE_BYTES = 128 * 1024 * 1024
MAX_CANDIDATES = 32
MAX_SOURCES = 16
RUN_FILES = ('status.json', 'result.json', 'task.md', 'stdout.jsonl')
RECEIPT_PATTERN = r'[a-f0-9]{64}\.json'


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON field')
            result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=unique,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def _text(value, limit):
    return isinstance(value, str) and bool(value.strip()) and '\x00' not in value and len(value.encode('utf-8')) <= limit


def _directory(path):
    path = Path(path)
    if not path.is_absolute() or path != path.resolve(strict=True) or not path.is_dir():
        raise ValueError('Directory must be absolute, existing and free of symlinks')
    return path


def _open(path, *, directory=False):
    """Pin each parent directory; reject symlink replacement while opening."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Evidence paths must be absolute and canonical')
    fd = open_directory_component(path.anchor)
    try:
        for index, component in enumerate(path.parts[1:]):
            is_directory = directory or index < len(path.parts) - 2
            flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if is_directory else os.O_NONBLOCK)
            child = (open_directory_component(component, dir_fd=fd) if is_directory
                     else os.open(component, flags, dir_fd=fd))
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(path, limit):
    fd = _open(path)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('Evidence must be a bounded regular file')
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Evidence exceeds size limit')
    return raw


def _source(path, role, remaining):
    path = Path(path)
    hasher = hashlib.sha256()
    size = 0
    fd = _open(path)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > remaining:
            raise ValueError('Source is not a bounded regular file')
        while chunk := stream.read(min(65536, remaining - size + 1)):
            size += len(chunk)
            if size > remaining:
                raise ValueError('Combined evidence exceeds size limit')
            hasher.update(chunk)
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError('Evidence changed during verification')
    return {'path': str(path), 'role': role, 'sha256': hasher.hexdigest(), 'bytes': size}


def _index(root, *, create=False):
    root = _directory(root)
    path = root / '.state' / 'verified-results'
    if create:
        for part in (root / '.state', path):
            part.mkdir(mode=0o700, exist_ok=True)
            _directory(part)
    if not path.exists():
        return None
    _directory(path)
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError('Verified-results directory must be private and owned by the current user')
    return path


def _names(index):
    names = []
    visited = 0
    with os.scandir(index) as entries:
        for entry in entries:
            visited += 1
            if visited > MAX_RECORDS * 2 + 1:
                raise ValueError('Verified-results directory contains too many entries')
            if entry.name == '.lock' or entry.name.startswith('.tmp-'):
                continue
            if len(names) >= MAX_RECORDS:
                raise ValueError('Verified-results index exceeds 512 records; archive old receipts explicitly')
            names.append(entry.name)
    return names


def _run(root, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise ValueError('Invalid harness run ID')
    directory = _directory(Path(root) / '.runs' / run_id)
    status = _json(_read(directory / 'status.json', 1024 * 1024))
    result = _json(_read(directory / 'result.json', 1024 * 1024))
    if (status.get('run_id') != run_id or status.get('status') != 'completed'
            or status.get('exit_code') != 0 or status.get('task_outcome') != 'succeeded'
            or result.get('status') != 'completed' or result.get('task_outcome') != 'succeeded'):
        raise ValueError('Only completed successful runs can be independently accepted')
    # Do not infer acceptance from worker_report or independently_accepted.
    return directory


def _validate(receipt, root):
    expected = {'schema_version', 'run_id', 'repo', 'base_commit', 'summary', 'verifier', 'checks',
                'accepted_at', 'status', 'acceptance_source', 'sources'}
    if (set(receipt) != expected or type(receipt['schema_version']) is not int or receipt['schema_version'] != 1
            or receipt['status'] != 'accepted' or receipt['acceptance_source'] != 'explicit_coordinator_receipt'
            or not _text(receipt['summary'], 2000) or not _text(receipt['verifier'], 200)
            or not isinstance(receipt['base_commit'], str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', receipt['base_commit'])):
        raise ValueError('Invalid acceptance receipt')
    accepted = dt.datetime.fromisoformat(receipt['accepted_at'])
    if accepted.tzinfo is None:
        raise ValueError('Acceptance timestamp requires timezone')
    checks = receipt['checks']
    if (not isinstance(checks, dict) or not 1 <= len(checks) <= 64
            or any(not _text(name, 160) or value is not True for name, value in checks.items())):
        raise ValueError('Acceptance requires nonempty, explicitly passed independent checks')
    repo = _directory(receipt['repo'])
    directory = _run(root, receipt['run_id'])
    sources = receipt['sources']
    if not isinstance(sources, list) or not len(RUN_FILES) < len(sources) <= MAX_SOURCES:
        raise ValueError('Acceptance requires run files and at least one independent evidence file')
    if any(not isinstance(source, dict) or type(source.get('bytes')) is not int or source['bytes'] < 0
           for source in sources):
        raise ValueError('Invalid source sizes')
    # A forged small byte count cannot make repeated stale candidates consume
    # the full per-record read allowance during a bounded search.
    seen, remaining = set(), min(MAX_EVIDENCE_BYTES, sum(source['bytes'] for source in sources))
    required = {str(directory / name) for name in RUN_FILES}
    for source in sources:
        if not isinstance(source, dict) or set(source) != {'path', 'role', 'sha256', 'bytes'}:
            raise ValueError('Invalid source record')
        path = Path(source['path'])
        if (not path.is_absolute() or '..' in path.parts or str(path) in seen
                or not (path.is_relative_to(directory) or path.is_relative_to(repo))
                or source['role'] != ('run' if str(path) in required else 'acceptance')
                or type(source['bytes']) is not int or source['bytes'] < 0
                or not isinstance(source['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', source['sha256'])):
            raise ValueError('Source is outside its recorded scope or malformed')
        observed = _source(path, source['role'], remaining)
        if observed != source:
            raise ValueError('Accepted evidence is stale or changed')
        seen.add(str(path))
        remaining -= observed['bytes']
    if not required.issubset(seen):
        raise ValueError('Receipt does not bind every required run file')


def record_acceptance(root, run_id, *, repo, base_commit, summary, verifier, checks, evidence_paths):
    """Persist an explicit coordinator attestation after independent checks.

    ``base_commit`` is the full revision tested, supplied by the coordinator; it
    is provenance, not a claim that the current checkout still has that HEAD.
    Evidence must be existing files inside the repository or the selected run.
    This API never evaluates the named checks on the caller's behalf.
    """
    root, repo = _directory(root), _directory(repo)
    directory = _run(root, run_id)
    if not isinstance(evidence_paths, (list, tuple)) or not 1 <= len(evidence_paths) <= MAX_SOURCES - len(RUN_FILES):
        raise ValueError('Provide 1 to 12 independent evidence paths')
    paths = [(directory / name, 'run') for name in RUN_FILES] + [(Path(path), 'acceptance') for path in evidence_paths]
    sources, remaining = [], MAX_EVIDENCE_BYTES
    for path, role in paths:
        if not path.is_absolute() or not (path.is_relative_to(directory) or path.is_relative_to(repo)) or '..' in path.parts:
            raise ValueError('Evidence must be inside the repository or selected run')
        source = _source(path, role, remaining)
        sources.append(source)
        remaining -= source['bytes']
    receipt = {'schema_version': 1, 'run_id': run_id, 'repo': str(repo), 'base_commit': base_commit,
               'summary': summary, 'verifier': verifier, 'checks': checks,
               'accepted_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'status': 'accepted',
               'acceptance_source': 'explicit_coordinator_receipt', 'sources': sources}
    _validate(receipt, root)
    raw = _encoded(receipt)
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError('Receipt exceeds size limit')
    index = _index(root, create=True)
    fd = _open(index, directory=True)
    temporary = '.tmp-' + secrets.token_hex(12)
    lock = None
    try:
        lock = os.open('.lock', os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        fcntl.flock(lock, fcntl.LOCK_EX)
        if len(_names(index)) >= MAX_RECORDS:
            raise ValueError('Verified-results index is full; archive old receipts explicitly')
        output = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(output, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        name = hashlib.sha256(raw).hexdigest() + '.json'
        os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        os.fsync(fd)
        return {'receipt_path': str(index / name), **receipt}
    finally:
        if lock is not None:
            os.close(lock)
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass
        os.close(fd)


def search(root, *, repo, query='', limit=5):
    """Return bounded verified observations; never read or inject full logs."""
    root, repo = _directory(root), _directory(repo)
    if not isinstance(query, str) or '\x00' in query or len(query.encode('utf-8')) > 512:
        raise ValueError('Query must be at most 512 UTF-8 bytes')
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError('Limit must be from 1 to 10')
    index = _index(root)
    names = _names(index) if index else []
    matches, invalid = [], 0
    for name in names:
        try:
            if not re.fullmatch(RECEIPT_PATTERN, name):
                raise ValueError('Invalid receipt filename')
            raw = _read(index / name, MAX_RECEIPT_BYTES)
            if hashlib.sha256(raw).hexdigest() + '.json' != name:
                raise ValueError('Receipt content does not match its identity')
            receipt = _json(raw)
            if receipt.get('repo') != str(repo):
                continue
            haystack = (str(receipt.get('summary', '')) + ' ' + str(receipt.get('verifier', ''))).casefold()
            if not all(word in haystack for word in query.casefold().split()):
                continue
            matches.append((receipt, name))
        except (ValueError, TypeError, OSError, KeyError, RecursionError):
            invalid += 1
    records, examined, evidence_budget = [], 0, MAX_SEARCH_EVIDENCE_BYTES
    validation_limit_reached = False
    for receipt, name in sorted(matches, key=lambda item: str(item[0].get('accepted_at', '')), reverse=True):
        if len(records) == limit:
            break
        if examined >= MAX_CANDIDATES:
            validation_limit_reached = True
            break
        examined += 1
        try:
            declared_bytes = sum(source['bytes'] for source in receipt['sources'])
            if type(declared_bytes) is not int or declared_bytes < 0:
                raise ValueError('Invalid source sizes')
            if declared_bytes > evidence_budget:
                validation_limit_reached = True
                break
            evidence_budget -= declared_bytes
            _validate(receipt, root)
            records.append({key: receipt[key] for key in ('run_id', 'repo', 'base_commit', 'summary', 'verifier',
                                                         'accepted_at', 'status', 'acceptance_source', 'sources')}
                           | {'receipt_path': str(index / name), 'check_count': len(receipt['checks'])})
        except (ValueError, TypeError, OSError, KeyError, RecursionError):
            invalid += 1
    return {'records': records, 'scanned': len(names), 'invalid': invalid,
            'validation_limit_reached': validation_limit_reached,
            'content_kind': 'historical_observations', 'automatically_injected': False}
