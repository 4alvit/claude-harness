"""Bounded Git worktree creation for trusted, owner-selected repositories."""

from __future__ import annotations

import asyncio
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time


MAX_STDERR_BYTES = 8192
_ENVIRONMENT = ("PATH", "HOME", "USER", "LANG", "TMPDIR")


async def _join(task):
    """Collect an owned operation even if the caller is cancelled repeatedly."""
    cancelled = False
    while True:
        try:
            return await asyncio.shield(task), cancelled
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True


def _read_stderr(process, tail):
    # Limit work per event-loop turn as well as retained memory. Never wait for
    # EOF: a descendant can keep the pipe open after the Git leader has exited.
    for _ in range(8):
        try:
            chunk = os.read(process.stderr.fileno(), 8192)
        except BlockingIOError:
            break
        if not chunk:
            break
        tail.extend(chunk)
        del tail[:-MAX_STDERR_BYTES]


async def _dispose(process):
    try:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        else:
            await asyncio.sleep(.15)
            # Reap the leader before probing/signalling its former group. macOS
            # can report EPERM for a process group containing only its zombie.
            process.poll()
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            await asyncio.to_thread(process.wait, timeout=1)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Could not confirm Git termination; inspect its worktree and processes") from exc
    finally:
        process.stderr.close()


async def create_worktree(source: Path, target: Path, timeout=30) -> None:
    """Create a detached worktree, cleaning its owned process group on every exit.

    Source and target are trusted paths validated by the caller. Checkout hooks
    are disabled; configured Git filters still run with the owner's privileges.
    A failure can leave a partial worktree, which is preserved for inspection.
    """
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or not 0 < timeout <= 3600):
        raise ValueError("Worktree timeout must be greater than zero and at most 3600 seconds")
    git = shutil.which("git")
    if not git:
        raise RuntimeError("Git is required to create a worktree")
    env = {key: os.environ[key] for key in _ENVIRONMENT if key in os.environ}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/usr/bin/false",
                "SSH_ASKPASS": "/usr/bin/false", "GCM_INTERACTIVE": "never"})
    argv = [git, "-c", "core.hooksPath=/dev/null", "-C", str(source),
            "worktree", "add", "--detach", "--", str(target), "HEAD"]
    process = None
    tail = bytearray()
    deadline = time.monotonic() + timeout
    spawn = asyncio.create_task(asyncio.to_thread(
        subprocess.Popen, argv, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, bufsize=0,
        start_new_session=True, close_fds=True,
    ))
    try:
        try:
            process, cancelled = await _join(spawn)
        except OSError as exc:
            raise RuntimeError("Could not launch Git for worktree creation") from exc
        if cancelled:
            raise asyncio.CancelledError
        os.set_blocking(process.stderr.fileno(), False)
        while True:
            _read_stderr(process, tail)
            code = process.poll()
            if code is not None:
                _read_stderr(process, tail)
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Workspace creation timed out; inspect Git worktree list before retrying")
            await asyncio.sleep(.01)
        if code:
            # Replacement characters must not expand the response beyond the cap.
            detail = bytes(tail).decode("utf-8", "replace").encode("utf-8")[-MAX_STDERR_BYTES:].decode("utf-8", "ignore").strip()
            raise RuntimeError("Could not create Git worktree" + (": " + detail if detail else ""))
    finally:
        if process is not None:
            _, cancelled = await _join(asyncio.create_task(_dispose(process)))
            if cancelled:
                raise asyncio.CancelledError
