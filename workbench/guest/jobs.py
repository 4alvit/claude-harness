#!/usr/bin/env python3
"""Guest job bridge with durable launch/cancel ordering and cgroup lifetimes."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import time

ROOT = Path('/home/workbench/.local/state/workbench-jobs')
LIMIT = 256 * 1024
SYSTEMD_ENV = dict(os.environ, XDG_RUNTIME_DIR='/run/user/1000',
                  DBUS_SESSION_BUS_ADDRESS='unix:path=/run/user/1000/bus')
ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}\Z')


def folder(job):
    if not ID.fullmatch(job):
        raise ValueError('Invalid job identifier')
    path = ROOT / job
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


@contextmanager
def locked(path):
    with (path / 'lock').open('a') as lock:
        deadline = time.monotonic() + 20
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError('Guest launch lock did not clear')
                time.sleep(.05)
        yield


def job_name(job):
    """The job identifier this guest accepted, with the request string rebuilt from its validated form."""
    match = ID.fullmatch(job)
    if match is None:
        raise ValueError('Invalid job identifier')
    return match.group(0)


def unit(job):
    return 'workbench-' + job_name(job) + '.service'


def systemctl(job, action):
    return subprocess.run(['systemctl', '--user', action, unit(job),
                           *(['--property=LoadState,ActiveState,SubState'] if action == 'show' else [])],
                          env=SYSTEMD_ENV, capture_output=True, timeout=15)


def inactive(job):
    result = systemctl(job, 'show')
    fields = dict(line.split('=', 1) for line in result.stdout.decode().splitlines() if '=' in line)
    return (fields.get('LoadState') == 'not-found' or
            (fields.get('ActiveState') in ('inactive', 'failed') and
             fields.get('SubState') in ('dead', 'failed')))


def cancel(job):
    path = folder(job)
    with locked(path):
        # The marker is created even if launch has not arrived. A delayed SSH
        # request subsequently acquires this lock and refuses to start.
        marker = path / 'cancelled'
        with marker.open('a') as stream:
            stream.flush(); os.fsync(stream.fileno())
        systemctl(job, 'stop')
        confirmed = inactive(job)
    print(json.dumps({'confirmed': confirmed}))
    return 0 if confirmed else 1


def run(job, timeout, encoded):
    path = folder(job)
    with locked(path):
        if (path / 'cancelled').exists():
            print('Guest launch was cancelled before execution.', file=sys.stderr)
            return 143
        if (path / 'intent.json').exists():
            print('Guest job already launched; refusing replay.', file=sys.stderr)
            return 125
        value = json.loads(base64.b64decode(encoded, validate=True))
        if (not isinstance(value, dict) or not isinstance(value.get('argv'), list)
                or not value['argv'] or not isinstance(value.get('env'), dict)
                or type(timeout) is not int or not 1 <= timeout <= 3600):
            raise ValueError('Invalid job payload')
        with (path / 'intent.json').open('x') as stream:
            json.dump(value, stream); stream.flush(); os.fsync(stream.fileno())
        command = ['systemd-run', '--user', '--quiet', '--collect',
                   '--unit=' + unit(job), '--property=KillMode=control-group',
                   '--property=NoNewPrivileges=true',
                   '--property=TimeoutStopSec=5', '--property=RuntimeMaxSec=' + str(timeout),
                   '--property=Type=exec', '--', '/usr/bin/python3', __file__, 'execute', job_name(job)]
        result = subprocess.run(command, env=SYSTEMD_ENV, capture_output=True, timeout=15)
        if result.returncode:
            sys.stderr.buffer.write(result.stderr[:4096]); sys.stderr.flush()
            return result.returncode
        # The unit creation request has returned before cancellation can acquire
        # the lock. No child SSH process is responsible for keeping the job alive.
    offsets = {'stdout': 0, 'stderr': 0}
    deadline = time.monotonic() + timeout + 30
    def forward_output():
        for name, output in (('stdout', sys.stdout.buffer), ('stderr', sys.stderr.buffer)):
            target = path / name
            if target.exists():
                with target.open('rb') as stream:
                    stream.seek(offsets[name]); data = stream.read(LIMIT + 4096 - offsets[name])
                offsets[name] += len(data); output.write(data); output.flush()
    while True:
        forward_output()
        final = path / 'result.json'
        if inactive(job):
            forward_output()
            if final.exists():
                return json.loads(final.read_text())['exit_code']
            if (path / 'cancelled').exists():
                return 143
            print('Guest service ended without a result (deadline or service failure).', file=sys.stderr)
            return 124
        if time.monotonic() > deadline:
            print('Guest status deadline expired; inspect before retrying.', file=sys.stderr)
            return 125
        time.sleep(.1)


def execute(job):
    """Runs inside a service cgroup; systemd owns all descendant termination."""
    path = folder(job)
    with locked(path):
        # A timed-out systemd-run client may have queued a unit request whose
        # execution arrives after cancellation already observed a missing unit.
        # The service itself therefore shares the lock and checks the tombstone
        # immediately before spawning, as well as the original launch client.
        if (path / 'cancelled').exists():
            return 143
        value = json.loads((path / 'intent.json').read_text())
        process = subprocess.Popen(value['argv'], env=value['env'],
                                   cwd='/home/workbench/workspace', stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    selector = selectors.DefaultSelector()
    outputs = {name: (path / name).open('wb') for name in ('stdout', 'stderr')}
    counts = {'stdout': 0, 'stderr': 0}
    for name in outputs:
        stream = getattr(process, name)
        os.set_blocking(stream.fileno(), False)
        selector.register(stream, selectors.EVENT_READ, name)
    overflow = False
    try:
        while selector.get_map() or process.poll() is None:
            if not selector.get_map():
                # Programs may deliberately close both output descriptors and
                # keep computing. Their lifetime is the configured cgroup
                # deadline, not an arbitrary timeout after output EOF.
                time.sleep(.05)
                continue
            for key, _ in selector.select(.1):
                chunk = os.read(key.fd, 8192)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                name = key.data
                remaining = LIMIT - counts[name]
                outputs[name].write(chunk[:remaining]); outputs[name].flush()
                counts[name] += min(len(chunk), remaining)
                if len(chunk) > remaining:
                    overflow = True
            if overflow:
                break
            # Descendants retaining output descriptors must not keep a completed
            # leader alive. Exiting the wrapper makes systemd reap the cgroup.
            if process.poll() is not None and not selector.select(0):
                break
        code = process.wait(timeout=1) if not overflow else 125
        if overflow:
            outputs['stderr'].write(b'\nGuest output exceeded 256 KiB.\n')
        temporary = path / 'result.tmp'
        temporary.write_text(json.dumps({'exit_code': code}))
        temporary.rename(path / 'result.json')
        return code
    finally:
        selector.close()
        process.stdout.close()
        process.stderr.close()
        for output in outputs.values():
            output.close()


if __name__ == '__main__':
    os.umask(0o077)
    if len(sys.argv) == 5 and sys.argv[1] == 'run':
        raise SystemExit(run(sys.argv[2], int(sys.argv[3]), sys.argv[4]))
    if len(sys.argv) == 3 and sys.argv[1] == 'cancel':
        raise SystemExit(cancel(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == 'execute':
        raise SystemExit(execute(sys.argv[2]))
    raise SystemExit('Invalid guest job command')
