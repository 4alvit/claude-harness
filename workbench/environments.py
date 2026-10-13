"""Dedicated, mount-free Lima VMs with bounded guest jobs.

All methods are synchronous and should run via asyncio.to_thread in HTTP code.
Only this manager's private LIMA_HOME is used; existing Lima/Colima VMs are never
selected or modified. A VM is an OS boundary, not a network isolation boundary.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import selectors
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid

from .config import private_dir, write_private

GUEST_HOME = '/home/workbench'
GUEST_PATH = GUEST_HOME + '/workspace'
GUEST_HELPER = '/usr/local/lib/workbench-workspace.py'
GUEST_JOBS = '/usr/local/lib/workbench-jobs.py'
MAX_ENVIRONMENTS = 2
MAX_SNAPSHOT_BYTES = 20 * 1024 * 1024
MODEL = 'opencode/mimo-v2.6-flash-free'
_ID = re.compile(r'env-[0-9a-f]{12}\Z')
_JOB = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}\Z')
_ENV = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')
_IMAGES = {
    'aarch64': ('arm64', '7df0201546f75b8bcc1044594c806c35749421ad3c9bc1be2a3ab806cfae39cc',
                'f7f2ba59ee8aa94d388f9696575a32d20e71c2ee48def9f80fc693a60fec6c72'),
    'x86_64': ('amd64', 'ffe6203da54deeb6db5d2a98a83f9ec8e55f149d3f7ba622e1abe5fa966ee3d6',
               'c8f888b451f5494a18f858fffb0e0b68f4e4baa9c241761c5f206884f0fa640d'),
}


class EnvironmentError(RuntimeError):
    pass


def guest_provider():
    """Anonymous free-only configuration, independent of all host credentials."""
    policy = {
        'share': 'disabled', 'model': MODEL, 'small_model': MODEL,
        'enabled_providers': ['opencode'],
        'provider': {'opencode': {'whitelist': ['mimo-v2.6-flash-free']}},
        'compaction': {'auto': False}, 'default_agent': 'build',
        'agent': {name: {'model': MODEL} for name in
                  ('build', 'plan', 'general', 'explore', 'title', 'summary', 'compaction')},
    }
    return {
        'name': 'VM · OpenCode MiMo free', 'cost_class': 'free', 'model': MODEL,
        'prompt_style': 'opencode', 'cooldown_seconds': 900,
        'argv': ['/usr/local/bin/opencode', 'run', '--pure', '--format', 'json',
                 '--title', 'Workbench VM task', '--model', MODEL],
        'env': {
            'HOME': GUEST_HOME, 'XDG_CONFIG_HOME': GUEST_HOME + '/.config',
            'XDG_DATA_HOME': GUEST_HOME + '/.local/share',
            'XDG_STATE_HOME': GUEST_HOME + '/.local/state',
            'XDG_CACHE_HOME': GUEST_HOME + '/.cache',
            'OPENCODE_DISABLE_AUTOUPDATE': 'true', 'OPENCODE_AUTO_SHARE': 'false',
            'OPENCODE_DISABLE_PROJECT_CONFIG': '1', 'OPENCODE_CONFIG_CONTENT': json.dumps(policy),
        },
    }


def template(arch):
    image_arch, image_digest, binary_digest = _IMAGES[arch]
    binary_arch = 'arm64' if arch == 'aarch64' else 'x64'
    install = f'''#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y --no-install-recommends ca-certificates curl git python3 tmux
if ! test -x /usr/local/bin/opencode; then
  archive=$(mktemp)
  trap 'rm -f "$archive"' EXIT
  curl --fail --location --retry 2 --max-time 180 -o "$archive" https://github.com/anomalyco/opencode/releases/download/v1.18.35/opencode-linux-{binary_arch}.tar.gz
  echo '{binary_digest}  '"$archive" | sha256sum --check -
  tar -xzf "$archive" -C /usr/local/bin opencode
  chmod 755 /usr/local/bin/opencode
fi
loginctl enable-linger workbench
'''
    return {
        'minimumLimaVersion': '2.0.0', 'vmType': 'vz', 'arch': arch,
        'cpus': 2, 'memory': '2GiB', 'disk': '10GiB',
        'images': [{
            'location': f'https://cloud-images.ubuntu.com/releases/noble/release-20260705/ubuntu-24.04-server-cloudimg-{image_arch}.img',
            'arch': arch, 'digest': 'sha256:' + image_digest,
        }],
        'mounts': [], 'mountInotify': False,
        'ssh': {'loadDotSSHPubKeys': False, 'forwardAgent': False,
                'forwardX11': False, 'forwardX11Trusted': False},
        'containerd': {'system': False, 'user': False},
        'portForwards': [{'guestIP': '0.0.0.0', 'guestIPMustBeZero': False,
                          'guestPortRange': [1, 65535], 'ignore': True}],
        'propagateProxyEnv': False, 'copyToHost': [],
        'user': {'name': 'workbench', 'uid': 1000, 'home': GUEST_HOME,
                 'shell': '/bin/bash'},
        'provision': [
            {'mode': 'data', 'path': GUEST_HELPER,
             'content': Path(__file__).with_name('guest').joinpath('workspace.py').read_text(),
             'owner': 'root:root', 'permissions': '755'},
            {'mode': 'data', 'path': GUEST_JOBS,
             'content': Path(__file__).with_name('guest').joinpath('jobs.py').read_text(),
             'owner': 'root:root', 'permissions': '755'},
            {'mode': 'system', 'script': install},
        ],
    }


def _snapshot(source, commit, target, env):
    """Stream a committed tree with strict time and byte bounds before launch."""
    process = subprocess.Popen(['git', '-C', str(source), '-c', 'core.hooksPath=/dev/null',
        'archive', '--format=tar', commit], env=env, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL)
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    deadline, count = time.monotonic() + 30, 0
    try:
        with target.open('xb') as stream:
            target.chmod(0o600)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise EnvironmentError('Git snapshot timed out')
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                count += len(chunk)
                if count > MAX_SNAPSHOT_BYTES:
                    raise ValueError('Committed snapshot exceeds 20 MiB')
                stream.write(chunk)
        if process.wait(timeout=max(.1, deadline - time.monotonic())):
            raise EnvironmentError('Git snapshot failed')
        with tarfile.open(target) as archive:
            members = archive.getmembers()
            if len(members) > 10000 or sum(m.size for m in members) > MAX_SNAPSHOT_BYTES:
                raise ValueError('Committed snapshot exceeds member or expanded-size limit')
            for member in members:
                path = Path(member.name)
                if (path.is_absolute() or '..' in path.parts or '.git' in path.parts
                        or not (member.isfile() or member.isdir())):
                    raise ValueError('Committed snapshot contains unsafe path, symlink, or special file')
    except BaseException:
        process.kill()
        process.wait(timeout=5)
        target.unlink(missing_ok=True)
        raise
    finally:
        selector.close()
        process.stdout.close()


class DisabledEnvironments:
    """A native-only installation has no VM provider or provisioning route."""

    def list(self):
        return []

    def capability(self):
        return {"available": False, "reason": "Virtual environments are disabled in a Claude-native installation"}


class EnvironmentManager:
    def __init__(self, state_dir: Path):
        self.root = private_dir(Path(state_dir))
        # Lima SSH control sockets include the full home and instance names.
        # A short sibling avoids macOS's 104-byte Unix socket path limit while
        # a stable hash keeps different registries independent.
        namespace = hashlib.sha256(str(self.root).encode()).hexdigest()[:6]
        self.lima_home = private_dir(self.root.parent / ('vm-' + namespace))
        self.records = private_dir(self.root / 'records')
        self._lock = threading.RLock()
        self.limactl = shutil.which('limactl')

    def host_environment(self):
        return {'PATH': os.environ.get('PATH', os.defpath),
                'HOME': str(Path.home()), 'USER': os.environ.get('USER', ''),
                'LANG': 'C.UTF-8', 'LIMA_HOME': str(self.lima_home)}

    def capability(self):
        if platform.system() != 'Darwin' or platform.machine() not in ('arm64', 'x86_64'):
            return {'available': False, 'reason': 'Lima VZ requires macOS on arm64 or x86_64'}
        if not self.limactl:
            return {'available': False, 'reason': 'Install Lima to create virtual environments'}
        return {'available': True, 'reason': None, 'max_environments': MAX_ENVIRONMENTS}

    @contextmanager
    def _locked(self):
        with self._lock:
            with (self.root / 'registry.lock').open('a') as lock:
                os.chmod(lock.name, 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX)
                yield

    def _record(self, env_id):
        if not isinstance(env_id, str) or not _ID.fullmatch(env_id):
            raise ValueError('Invalid environment identifier')
        path = self.records / (env_id + '.json')
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            raise ValueError('Unknown environment') from None

    def _save(self, row):
        write_private(self.records / (row['id'] + '.json'), json.dumps(row, indent=2) + '\n')

    def _change(self, env_id, **changes):
        with self._locked():
            row = self._record(env_id)
            row.update(changes)
            self._save(row)
            return row

    @contextmanager
    def _operation(self, env_id):
        self._record(env_id)
        with (self.root / env_id / 'operation.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Another operation is active for this environment') from None
            yield

    def recover_interrupted(self):
        """Called by a new server owner; never resumes an ambiguous VM operation."""
        for row in self.list():
            if row['status'] not in ('creating', 'starting'):
                continue
            try:
                with self._operation(row['id']):
                    self._change(row['id'], status='error',
                        error='Previous provisioning or start operation was interrupted; inspect the VM before recovery')
            except ValueError:
                pass  # A separate live owner still holds the operation lease.

    def _run(self, args, *, timeout=30, input=None, check=True, output_limit=1024 * 1024):
        if not self.limactl:
            raise EnvironmentError('Lima is not installed; install limactl before creating a VM')
        # Temporary files bound resident memory even when a subprocess is noisy.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                result = subprocess.run([self.limactl, '--tty=false', *args],
                    env=self.host_environment(), input=input, stdout=out, stderr=err,
                    timeout=timeout, check=False)
            except subprocess.TimeoutExpired as exc:
                raise EnvironmentError('Lima operation timed out; inspect the environment before retrying') from exc
            out.seek(0); err.seek(0)
            stdout, stderr = out.read(output_limit + 1), err.read(output_limit + 1)
        if len(stdout) > output_limit or len(stderr) > output_limit:
            raise EnvironmentError('Lima operation exceeded its output limit')
        if check and result.returncode:
            raise EnvironmentError(('Lima operation failed: ' + stderr.decode(errors='replace')[-1500:]).strip())
        return subprocess.CompletedProcess(result.args, result.returncode, stdout, stderr)

    def list(self):
        with self._locked():
            return [json.loads(path.read_text()) for path in sorted(self.records.glob('env-*.json'))]

    def project(self, env_id):
        row = self._record(env_id)
        return {'id': env_id, 'name': row['name'], 'path': row['path'],
                'environment_id': env_id, 'guest_path': GUEST_PATH}

    def reserve(self, source: Path, name: str, *, idempotency_key=None):
        if platform.system() != 'Darwin' or platform.machine() not in ('arm64', 'x86_64'):
            raise EnvironmentError('This VM backend requires macOS with Apple Virtualization.framework')
        if not self.limactl:
            raise EnvironmentError('Lima is not installed')
        if len(os.fsencode(self.lima_home / ('env-' + '0' * 12) / 'ssh.sock.1234567890123456')) >= 104:
            raise EnvironmentError('State path is too long for a Lima SSH socket; choose a shorter state directory')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('Environment name must contain 1..80 characters')
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or
                not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', idempotency_key)):
            raise ValueError('Invalid environment idempotency key')
        source = Path(source).resolve(strict=True)
        with self._locked():
            if idempotency_key is not None:
                for path in self.records.glob('env-*.json'):
                    existing = json.loads(path.read_text())
                    if existing.get('idempotency_key') == idempotency_key:
                        if existing['name'] != name.strip() or existing.get('source_path') != str(source):
                            raise ValueError('Environment idempotency key was already used for a different request')
                        return existing
            if len(list(self.records.glob('env-*.json'))) >= MAX_ENVIRONMENTS:
                raise ValueError('At most two environments may be created')
            env_id = 'env-' + uuid.uuid4().hex[:12]
            data = private_dir(self.root / env_id)
            marker = private_dir(data / 'project')
            git_env = self.host_environment()
            git_env.update({'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull})
            snapshot = data / 'snapshot.tar'
            try:
                commit = subprocess.run(['git', '-C', str(source), 'rev-parse', '--verify', 'HEAD^{commit}'],
                    env=git_env, capture_output=True, check=True, timeout=10).stdout.decode().strip()
                _snapshot(source, commit, snapshot, git_env)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                shutil.rmtree(data)
                raise ValueError('Source must have a readable committed Git HEAD') from exc
            except BaseException:
                shutil.rmtree(data)
                raise
            row = {'id': env_id, 'project_id': env_id, 'name': name.strip(),
                   'status': 'creating', 'path': str(marker), 'guest_path': GUEST_PATH,
                   'cpus': 2, 'memory_gib': 2, 'disk_gib': 10, 'source_commit': commit,
                   'source_path': str(source), 'idempotency_key': idempotency_key,
                   'snapshot_sha256': hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                   'created_at': datetime.now(timezone.utc).isoformat(), 'error': None}
            self._save(row)
            return row

    def create(self, source: Path, name: str):
        row = self.reserve(source, name)
        return self.provision(row['id'])

    def provision(self, env_id):
        with self._operation(env_id):
            return self._provision(env_id)

    def _provision(self, env_id):
        row = self._record(env_id)
        if row['status'] != 'creating':
            raise ValueError('Environment is not awaiting provisioning')
        data = self.root / env_id
        arch = 'aarch64' if platform.machine() == 'arm64' else 'x86_64'
        config = data / 'lima.yaml'
        write_private(config, json.dumps(template(arch), indent=2) + '\n')
        try:
            self._run(['create', '--name', env_id, str(config)], timeout=660)
            self._change(env_id, status='starting')
            self._run(['start', '--timeout=10m', env_id], timeout=660)
            snapshot = (data / 'snapshot.tar').read_bytes()
            if hashlib.sha256(snapshot).hexdigest() != row['snapshot_sha256']:
                raise EnvironmentError('Snapshot changed after environment reservation')
            self._run(['shell', '--workdir', GUEST_HOME, env_id,
                       'python3', GUEST_HELPER, 'import'], input=snapshot, timeout=60)
            self._run(['shell', '--workdir', GUEST_PATH, env_id,
                       'git', 'init', '-q'], timeout=20)
            self._run(['shell', '--workdir', GUEST_PATH, env_id,
                       'git', 'add', '--all', '--force'], timeout=30)
            self._run(['shell', '--workdir', GUEST_PATH, env_id, 'git',
                       '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgsign=false',
                       '-c', 'user.name=Workbench', '-c', 'user.email=workbench@localhost',
                       'commit', '--allow-empty', '-qm', 'Import committed snapshot ' + row['source_commit']], timeout=30)
            return self._change(env_id, status='running', error=None, provisioned=True)
        except Exception as exc:
            self._change(env_id, status='error', error=str(exc)[-2000:])
            raise

    def status(self, env_id):
        row = self._record(env_id)
        if row['status'] in ('creating', 'starting'):
            return row
        result = self._run(['list', '--json', env_id], check=False)
        if result.returncode or not result.stdout.strip():
            return self._change(env_id, status='missing')
        records = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        live = next((item for item in records if item.get('name') == env_id), None)
        state = {'Running': 'running', 'Stopped': 'stopped', 'Broken': 'error'}.get(
            (live or {}).get('status'), 'error')
        return self._change(env_id, status=state)

    def start(self, env_id):
        with self._operation(env_id):
            return self._start(env_id)

    def _start(self, env_id):
        row = self._record(env_id)
        if not row.get('provisioned'):
            raise ValueError('Environment provisioning did not complete; inspect the recorded error')
        if row['status'] in ('creating', 'starting'):
            raise ValueError('Environment is already starting')
        self._change(env_id, status='starting')
        try:
            self._run(['start', '--timeout=3m', env_id], timeout=210)
            return self._change(env_id, status='running', error=None)
        except Exception as exc:
            self._change(env_id, status='error', error=str(exc)[-2000:])
            raise

    def stop(self, env_id):
        with self._operation(env_id):
            return self._stop(env_id)

    def _stop(self, env_id):
        row = self._record(env_id)
        if row['status'] in ('creating', 'starting'):
            raise ValueError('Wait for the current environment operation to finish')
        try:
            self._run(['stop', env_id], timeout=90)
            return self._change(env_id, status='stopped', error=None)
        except Exception as exc:
            self._change(env_id, status='error', error=str(exc)[-2000:])
            raise

    def _ready(self, env_id):
        row = self._record(env_id)
        if row['status'] != 'running' or not row.get('provisioned'):
            raise ValueError('Environment must be running and fully provisioned')
        if not self.limactl:
            raise EnvironmentError('Lima is not installed')
        return row

    def _shell(self, env_id, *argv):
        self._ready(env_id)
        return [self.limactl, '--tty=false', 'shell', '--workdir', GUEST_PATH, env_id, *argv]

    @staticmethod
    def unit_name(job_id):
        if not isinstance(job_id, str) or not _JOB.fullmatch(job_id):
            raise ValueError('Invalid guest job identifier')
        return 'workbench-' + job_id + '.service'

    def execution_argv(self, env_id, job_id, argv, env, timeout_seconds):
        if not isinstance(argv, list) or not argv or any(not isinstance(a, str) or '\0' in a for a in argv):
            raise ValueError('Guest command requires an argv array')
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
            raise ValueError('Guest timeout must be 1..3600 seconds')
        if not isinstance(env, dict) or any(not isinstance(k, str) or not _ENV.fullmatch(k) or not isinstance(v, str) or '\0' in v for k, v in env.items()):
            raise ValueError('Invalid guest environment')
        base = {'HOME': GUEST_HOME, 'USER': 'workbench', 'LOGNAME': 'workbench',
                'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8'}
        base.update(env)
        self.unit_name(job_id)
        encoded = base64.b64encode(json.dumps({'argv': argv, 'env': base}).encode()).decode()
        return self._shell(env_id, '/usr/bin/python3', GUEST_JOBS, 'run',
                           job_id, str(timeout_seconds), encoded)

    def cancel(self, env_id, job_id):
        """Stop the guest cgroup before terminating the host SSH client.

        False means termination was not confirmed; callers must retain uncertainty.
        An absent transient unit is safe because jobs use unique immutable IDs.
        """
        self._record(env_id)
        self.unit_name(job_id)
        try:
            result = self._run(['shell', '--workdir', GUEST_HOME, env_id,
                               '/usr/bin/python3', GUEST_JOBS, 'cancel', job_id],
                              timeout=55, check=False)
            return result.returncode == 0 and json.loads(result.stdout)['confirmed'] is True
        except (EnvironmentError, ValueError, KeyError):
            return False

    def terminal_argv(self, env_id):
        self._ready(env_id)
        return [self.limactl, '--tty=true', 'shell', '--workdir', GUEST_PATH,
                env_id, '/bin/bash', '-il']

    def read_file(self, env_id, path, max_bytes=1024 * 1024):
        self._ready(env_id)
        if type(max_bytes) is not int or not 1 <= max_bytes <= 1024 * 1024:
            raise ValueError('Result limit must be 1..1048576 bytes')
        if not isinstance(path, str) or not path or len(path) > 1024 or '\0' in path:
            raise ValueError('Invalid result path')
        return self._run(['shell', '--workdir', GUEST_PATH, env_id, 'python3', GUEST_HELPER,
                          'read', path, str(max_bytes)], timeout=20, output_limit=max_bytes).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, default=Path.home() / '.local/state/harness-workbench')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('list')
    create = sub.add_parser('create'); create.add_argument('source', type=Path); create.add_argument('--name', required=True)
    for action in ('status', 'start', 'stop'):
        sub.add_parser(action).add_argument('id')
    read = sub.add_parser('read'); read.add_argument('id'); read.add_argument('path')
    args = parser.parse_args()
    manager = EnvironmentManager(args.state_dir / 'environments')
    if args.action == 'create':
        result = manager.create(args.source, args.name)
    elif args.action == 'read':
        import sys
        sys.stdout.buffer.write(manager.read_file(args.id, args.path))
        return
    elif args.action == 'list':
        result = manager.list()
    else:
        result = getattr(manager, args.action)(args.id)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
