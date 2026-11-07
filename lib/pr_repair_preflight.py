"""Bounded syntax checks for exact candidate changes, never functional/CI acceptance.

The trusted worker supplies HARNESS_REPAIR_MANIFEST as an absolute protected
file path outside the candidate. Repository files cannot choose commands.
Checks read no unrelated source and run no candidate code. Filesystem calls are
cooperatively checked; the enclosing worker/Job remains the outer OS bound.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

MAX_BYTES = 2 * 1024 * 1024
MAX_MANIFEST = 3 * 1024 * 1024
MAX_FILES = 100
MAX_OUTPUT = 16384
TOTAL_SECONDS = 20
CLEANUP_SECONDS = 4
TRUSTED_PATH = '/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin'
ENVIRONMENT = 'HARNESS_REPAIR_MANIFEST'
PARSERS = {
    'python': 'import ast,sys; ast.parse(sys.stdin.buffer.read(), filename="candidate.py")',
    'json': 'import json,sys; json.loads(sys.stdin.buffer.read(), parse_constant=lambda s: (_ for _ in ()).throw(ValueError("nonfinite JSON")))',
    # Expat's handlers reject DTD/entity declarations before expansion, including
    # UTF-16/32 input. No external entity resolver or filesystem parser is used.
    'xml': 'import sys,xml.parsers.expat as e\nclass UnsupportedXML(Exception): pass\np=e.ParserCreate()\ndef reject(*a): raise UnsupportedXML()\np.StartDoctypeDeclHandler=reject\np.EntityDeclHandler=reject\np.ExternalEntityRefHandler=reject\ntry: p.Parse(sys.stdin.buffer.read(),True)\nexcept UnsupportedXML: sys.exit(3)',
}


class PreflightCancelled(Exception):
    pass


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _time(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError('preflight_deadline')


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _path(value):
    _need(isinstance(value, str) and 0 < len(value.encode()) <= 1024
          and '\\' not in value and not any(ord(c) < 32 for c in value), 'invalid_changed_path')
    path = PurePosixPath(value)
    _need(value != '.' and not value.startswith('/') and str(path) == value
          and all(p.casefold() not in {'.', '..', '.git'} for p in path.parts), 'unsafe_changed_path')
    return value


def normalize_changes(changes):
    """Mirror the narrow canonical wire contract, tested against the controller."""
    _need(isinstance(changes, dict) and set(changes) == {'additions', 'deletions'}, 'invalid_changes')
    _need(all(isinstance(v, list) for v in changes.values()), 'invalid_file_lists')
    _need(1 <= sum(map(len, changes.values())) <= MAX_FILES, 'empty_or_excessive_candidate')
    output = {'additions': [], 'deletions': []}
    seen, size = set(), 0
    for kind in output:
        for entry in changes[kind]:
            _need(isinstance(entry, dict) and set(entry) == ({'path', 'contents'} if kind == 'additions' else {'path'}), 'invalid_file_entry')
            name = _path(entry['path'])
            _need(name not in seen, 'duplicate_changed_path')
            seen.add(name)
            if kind == 'additions':
                encoded = entry['contents']
                _need(isinstance(encoded, str) and len(encoded) <= 4 * ((MAX_BYTES + 2) // 3), 'file_byte_limit')
                raw = base64.b64decode(encoded, validate=True)
                _need(base64.b64encode(raw).decode() == encoded, 'noncanonical_base64')
                size += len(raw)
            output[kind].append(dict(entry))
        output[kind].sort(key=lambda row: row['path'])
    _need(size <= MAX_BYTES, 'candidate_byte_limit')
    _need(not any(a != b and b.startswith(a + '/') for a in seen for b in seen), 'ancestor_collision')
    return output


def candidate_digest(changes):
    raw = json.dumps(normalize_changes(changes), sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def _directory(path, deadline):
    """Open a canonical absolute directory chain without following any link."""
    path = str(path)
    _need(path.startswith('/') and str(PurePosixPath(path)) == path
          and '..' not in PurePosixPath(path).parts, 'noncanonical_absolute_path')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    chain = []
    try:
        for part in PurePosixPath(path).parts[1:]:
            _time(deadline)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            s = os.fstat(fd)
            chain.append((s.st_dev, s.st_ino, s.st_mode))
        return fd, chain
    except BaseException:
        os.close(fd)
        raise


def _file(root, name, deadline, *, limit=MAX_BYTES, absent=False, protected=False):
    fd, root_chain = _directory(root, deadline)
    chain = []
    try:
        parts = PurePosixPath(name).parts
        for part in parts[:-1]:
            _time(deadline)
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if absent:
                    return None, (root_chain, chain, 'absent')
                raise
            os.close(fd)
            fd = child
            s = os.fstat(fd)
            chain.append((s.st_dev, s.st_ino, s.st_mode))
        _time(deadline)
        if absent:
            try:
                os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return None, (root_chain, chain, 'absent')
            raise ValueError('deleted_path_still_present')
        child = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(child, 'rb') as stream:
            before = os.fstat(stream.fileno())
            _need(stat.S_ISREG(before.st_mode) and before.st_size <= limit, 'nonregular_or_oversized_file')
            if protected:
                _need(before.st_uid == os.getuid() and not (before.st_mode & 0o022), 'unprotected_manifest')
            chunks, count = [], 0
            while True:
                _time(deadline)
                chunk = stream.read(min(65536, limit + 1 - count))
                if not chunk:
                    break
                chunks.append(chunk)
                count += len(chunk)
                _need(count <= limit, 'file_byte_limit')
            after = os.fstat(stream.fileno())
            _need(_identity(before) == _identity(after) and count == before.st_size, 'file_changed_during_read')
            _need(_identity(after) == _identity(os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)), 'file_replaced_during_read')
        return b''.join(chunks), (root_chain, chain, _identity(after))
    finally:
        os.close(fd)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _need(key not in result, 'duplicate_manifest_key')
        result[key] = value
    return result


def load_manifest(path, deadline):
    path = Path(path)
    _need(path.is_absolute(), 'manifest_must_be_absolute')
    raw, identity = _file(str(path.parent), path.name, deadline, limit=MAX_MANIFEST, protected=True)
    value = json.loads(raw, object_pairs_hook=_pairs)
    _need(isinstance(value, dict) and set(value) == {'schema_version', 'candidate_sha256', 'source_root', 'file_changes'}, 'invalid_manifest_fields')
    _need(type(value['schema_version']) is int and value['schema_version'] == 1, 'invalid_manifest_schema')
    _need(isinstance(value['candidate_sha256'], str) and re.fullmatch('[0-9a-f]{64}', value['candidate_sha256']), 'invalid_candidate_digest')
    _need(isinstance(value['source_root'], str), 'invalid_source_root')
    changes = normalize_changes(value['file_changes'])
    _need(candidate_digest(changes) == value['candidate_sha256'], 'candidate_digest_mismatch')
    root = PurePosixPath(value['source_root'])
    _need(root.is_absolute() and str(root) == value['source_root'] and '..' not in root.parts, 'invalid_source_root')
    _need(path != Path(root) and Path(root) not in path.parents, 'manifest_inside_candidate')
    value['file_changes'] = changes
    return value, raw, identity


def _capture(manifest, deadline):
    captured, identities = {}, {}
    for kind, rows in manifest['file_changes'].items():
        for row in rows:
            name = row['path']
            raw, identity = _file(manifest['source_root'], name, deadline, absent=kind == 'deletions')
            identities[name] = identity
            if kind == 'additions':
                expected = base64.b64decode(row['contents'], validate=True)
                _need(raw == expected, 'candidate_file_bytes_mismatch:' + name)
                captured[name] = raw
    return captured, identities


def language(name, raw):
    path = PurePosixPath(name)
    suffix = path.suffix.lower()
    if (suffix == '.json' and (path.name.lower().startswith(('tsconfig', 'jsconfig'))
            or ('.vscode' in path.parts and path.name in {'settings.json', 'launch.json', 'tasks.json', 'extensions.json'}))):
        return 'jsonc'
    known = {'.py': 'python', '.pyi': 'python', '.json': 'json', '.xml': 'xml',
             '.svg': 'xml', '.xsd': 'xml', '.xsl': 'xml', '.sh': 'bash', '.bash': 'bash',
             '.js': 'javascript', '.mjs': 'javascript_module', '.cjs': 'javascript_commonjs'}
    if suffix in known:
        return known[suffix]
    # Only an exact bash/sh shebang adds a shell file with no known extension.
    if raw.split(b'\n', 1)[0].rstrip(b'\r') in (b'#!/bin/bash', b'#!/usr/bin/bash', b'#!/usr/bin/env bash', b'#!/bin/sh'):
        return 'bash'
    return None


def _command(argv, raw, deadline):
    """No shell/repository env; owned process is never reaped before last signal."""
    _time(deadline - CLEANUP_SECONDS)
    output = bytearray()
    reason, process, cleanup = 'completed', None, None
    with tempfile.TemporaryDirectory(prefix='pr-preflight-') as tmp, tempfile.TemporaryFile() as data:
        data.write(raw)
        data.seek(0)
        env = {'PATH': TRUSTED_PATH, 'HOME': tmp, 'TMPDIR': tmp, 'LANG': 'C.UTF-8', 'PYTHONNOUSERSITE': '1'}
        try:
            _time(deadline - CLEANUP_SECONDS)
            process = subprocess.Popen(argv, stdin=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       cwd=tmp, env=env, start_new_session=True)
            os.set_blocking(process.stdout.fileno(), False)
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                eof = False
                while True:
                    if time.monotonic() >= deadline - CLEANUP_SECONDS:
                        reason = 'timeout'; break
                    for _key, _mask in selector.select(min(.02, max(0, deadline - CLEANUP_SECONDS - time.monotonic()))):
                        chunk = os.read(process.stdout.fileno(), 4096)
                        if chunk:
                            output.extend(chunk[:MAX_OUTPUT + 1 - len(output)])
                        else:
                            eof = True
                    if len(output) > MAX_OUTPUT:
                        reason = 'output_limit'; break
                    if eof and os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                        break
        finally:
            if process is not None:
                errors, signal_observations = [], []
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError as error:
                    # Darwin may deny a signal to an already-exited zombie.
                    # Only the later reaped + absent observation can resolve it.
                    signal_observations.append(type(error).__name__)
                try:
                    process.wait(timeout=max(.001, min(CLEANUP_SECONDS, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    errors.append('reap_timeout')
                absent = False
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    absent = True
                except OSError as error:
                    errors.append(type(error).__name__)
                cleanup = {'leader_reaped': process.returncode is not None, 'group_absent': absent,
                           'errors': errors, 'signal_observations': signal_observations}
                process.stdout.close()
    _need(cleanup['leader_reaped'] and cleanup['group_absent'] and not cleanup['errors'], 'preflight_child_cleanup_unverified')
    _time(deadline)
    return {'exit_code': process.returncode, 'reason': reason, 'cleanup': cleanup,
            'output': output[-256:].decode('utf-8', errors='replace'),
            'output_sha256': hashlib.sha256(output).hexdigest(), 'output_bytes': len(output),
            'output_truncated': len(output) > 256}


def check_syntax(kind, raw, deadline):
    if kind == 'jsonc':
        return {'status': 'unsupported', 'reason': 'jsonc_parser_unavailable'}
    if kind in PARSERS:
        commands = [[sys.executable, '-I', '-c', PARSERS[kind]]]
    elif kind == 'bash':
        executable = shutil.which('bash', path=TRUSTED_PATH)
        if not executable:
            return {'status': 'unsupported', 'reason': 'bash_unavailable'}
        commands = [[executable, '--noprofile', '--norc', '-n']]
    else:
        executable = shutil.which('node', path=TRUSTED_PATH)
        if not executable:
            return {'status': 'unsupported', 'reason': 'node_unavailable'}
        modes = ['commonjs', 'module'] if kind == 'javascript' else ['module' if kind == 'javascript_module' else 'commonjs']
        commands = [[executable, '--check', '--input-type=' + mode] for mode in modes]
    attempts = []
    for command in commands:
        result = _command(command, raw, deadline)
        attempts.append(result)
        if result['reason'] != 'completed':
            return {'status': 'failed', 'reason': result['reason'], 'attempts': attempts}
        if kind == 'xml' and result['exit_code'] == 3:
            return {'status': 'unsupported', 'reason': 'xml_dtd_entities_unsupported', 'attempts': attempts}
        if result['exit_code'] < 0:
            return {'status': 'failed', 'reason': 'parser_terminated', 'attempts': attempts}
        if result['exit_code'] == 0:
            return {'status': 'passed', 'grammar': kind, 'attempts': attempts}
    return {'status': 'failed', 'reason': 'syntax_error', 'attempts': attempts}


def run(path, *, timeout=TOTAL_SECONDS):
    _need(type(timeout) in (int, float) and 4 < timeout <= TOTAL_SECONDS, 'invalid_preflight_budget')
    deadline = time.monotonic() + timeout
    manifest, raw_manifest, manifest_identity = load_manifest(path, deadline - CLEANUP_SECONDS)
    captured, identities = _capture(manifest, deadline - CLEANUP_SECONDS)
    report = {'schema_version': 1, 'candidate_sha256': manifest['candidate_sha256'], 'scope': 'changed_files_syntax_only',
              'functional_acceptance': False, 'supported': [], 'unsupported': [],
              'deletions': [row['path'] for row in manifest['file_changes']['deletions']],
              'whole_phase_seconds': timeout, 'cleanup_reserve_seconds': CLEANUP_SECONDS,
              'limitations': ['No functional tests, dependency resolution or project compilation.',
                              'Unsupported files and no syntax inputs are not locally validated.',
                              '.js accepts CommonJS or module syntax without repository package/config inspection.',
                              'Current exact-head GitHub CI remains the final integration oracle.']}
    for name, raw in captured.items():
        _time(deadline - CLEANUP_SECONDS)
        kind = language(name, raw)
        row = {'path': name, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
        result = check_syntax(kind, raw, deadline) if kind else {'status': 'unsupported', 'reason': 'language_not_supported'}
        row.update(result)
        report['unsupported' if result['status'] == 'unsupported' else 'supported'].append(row)
    after, after_identities = _capture(manifest, deadline - CLEANUP_SECONDS)
    _need(after == captured and after_identities == identities, 'candidate_changed_during_preflight')
    p = Path(path)
    final_raw, final_identity = _file(str(p.parent), p.name, deadline - CLEANUP_SECONDS, limit=MAX_MANIFEST, protected=True)
    _need(final_raw == raw_manifest and final_identity == manifest_identity, 'manifest_changed_during_preflight')
    report['status'] = ('failed' if any(row['status'] == 'failed' for row in report['supported']) else
                        'syntax_passed' if report['supported'] else 'not_locally_validated')
    return report


def main():
    def interrupted(signum, frame):
        raise PreflightCancelled('preflight_cancelled')
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in previous:
        signal.signal(sig, interrupted)
    try:
        path = os.environ.get(ENVIRONMENT, '')
        _need(bool(path), 'missing_protected_manifest')
        report = run(path)
    except (PreflightCancelled, ValueError, OSError, TimeoutError, RecursionError, subprocess.SubprocessError) as error:
        report = {'schema_version': 1, 'status': 'failed', 'scope': 'changed_files_syntax_only',
                  'functional_acceptance': False, 'error': str(error)[:1024]}
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    encoded = json.dumps(report, sort_keys=True, ensure_ascii=False)
    if len(encoded.encode()) > 192 * 1024:
        report = {'schema_version': 1, 'status': 'failed', 'scope': 'changed_files_syntax_only',
                  'functional_acceptance': False, 'error': 'preflight_report_size_limit'}
        encoded = json.dumps(report, sort_keys=True)
    print(encoded)
    return 1 if report['status'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())
