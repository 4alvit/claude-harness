"""One kernel-owned background maintainer per local coordinator pool.

Each stdio client still owns its protocol connection. Only the elected client
reads job state in the background; followers perform a nonblocking flock probe.
The lock file is permanent: unlinking it would create competing lock inodes.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import stat


class MaintenanceLease:
    def __init__(self, state_dir):
        self.path = Path(state_dir) / "maintenance.lock"
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        self.owned = False
        try:
            value = os.fstat(self.fd)
            if not stat.S_ISREG(value.st_mode) or value.st_uid != os.getuid() or value.st_nlink != 1:
                raise ValueError("Maintenance lock must be an owned regular file with one link")
            self.identity = (value.st_dev, value.st_ino)
        except BaseException:
            self.close()
            raise

    def acquire(self):
        if self.fd is None:
            raise ValueError("Maintenance lease is closed")
        value = self.path.lstat()
        if not stat.S_ISREG(value.st_mode) or (value.st_dev, value.st_ino) != self.identity:
            raise ValueError("Maintenance lock identity changed; preserve the pool and reconnect")
        if not self.owned:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            self.owned = True
        return True

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self.owned = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
