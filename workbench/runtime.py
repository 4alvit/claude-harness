"""One HTTP owner per state directory, independent of TCP port selection."""
import contextlib
import fcntl
import json
import os
import stat

from .config import private_dir


@contextlib.contextmanager
def instance_lock(state):
    state = private_dir(state)
    path = state / "http-owner.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("HTTP owner lock must be an owner-owned regular file")
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Workbench already owns this state directory; use its existing service") from None
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps({"pid": os.getpid()}).encode())
        os.fsync(fd)
        yield
    finally:
        os.close(fd)


def owner_info(state):
    """Inspect the advisory lock without creating files or trusting a stale PID."""
    path = state / "http-owner.lock"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"running": False, "pid": None}
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Invalid HTTP owner lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                pid = json.loads(os.read(fd, 128)).get("pid")
                if type(pid) is not int or pid <= 0:
                    raise ValueError("Invalid HTTP owner PID")
            except (ValueError, AttributeError):
                raise ValueError("Invalid HTTP owner PID") from None
            return {"running": True, "pid": pid}
        return {"running": False, "pid": None}
    finally:
        os.close(fd)


def owner_running(state):
    return owner_info(state)["running"]
