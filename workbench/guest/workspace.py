#!/usr/bin/env python3
"""Guest-side bounded snapshot import and result retrieval; no host filesystem."""
from __future__ import annotations

import errno
import io
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import tarfile

ROOT = Path('/home/workbench/workspace')
MAX_SNAPSHOT = 20 * 1024 * 1024
MAX_FILES = 10000


# This helper is deployed as one standalone file; keep the checked copy in
# sync with lib/nofollow.py (the source parity test enforces this).
def open_directory_component(path, *, dir_fd=None):
    """Open one directory and verify its nonfollowing path/descriptor identity.

    Callers still walk untrusted paths one component at a time. This adds an
    independent check to O_NOFOLLOW; it does not certify a filesystem backend
    or defend against a privileged actor controlling every observed result.
    """
    def inspect():
        try:
            return os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        except (NotImplementedError, TypeError) as exc:
            raise OSError(errno.ENOTSUP, "Nonfollowing directory stat is required") from exc

    def identity(info):
        # Directory link counts change when unrelated children are added.
        return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)

    before = inspect()
    if not stat.S_ISDIR(before.st_mode):
        raise OSError(errno.ENOTDIR, "Path component is not a real directory")
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                         dir_fd=dir_fd)
    try:
        opened = os.fstat(descriptor)
        after = inspect()
        if (not stat.S_ISDIR(opened.st_mode) or not stat.S_ISDIR(after.st_mode)
                or identity(before) != identity(opened)
                or identity(opened) != identity(after)):
            raise OSError(errno.ESTALE, "Directory changed while opening")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def import_snapshot(stream):
    data = stream.read(MAX_SNAPSHOT + 1)
    if len(data) > MAX_SNAPSHOT:
        raise ValueError('Snapshot exceeds 20 MiB')
    target = ROOT.with_name('workspace.importing')
    if target.exists() or ROOT.exists():
        raise ValueError('Workspace already exists; refusing to overwrite guest work')
    target.mkdir(mode=0o700)
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
            members = archive.getmembers()
            if len(members) > MAX_FILES or sum(m.size for m in members) > MAX_SNAPSHOT:
                raise ValueError('Snapshot exceeds member or expanded-size limit')
            for member in members:
                path = PurePosixPath(member.name)
                if (path.is_absolute() or '..' in path.parts or '.git' in path.parts
                        or not (member.isfile() or member.isdir())):
                    raise ValueError('Snapshot contains unsafe path, symlink, or special file')
            archive.extractall(target, members=members, filter='data')
        target.rename(ROOT)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


def read_file(name, limit):
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or not path.parts:
        raise ValueError('Result path must be relative to the guest workspace')
    # Walk open directory descriptors instead of resolving and reopening a path;
    # a concurrently replaced parent cannot redirect the read outside workspace.
    descriptor = open_directory_component(ROOT)
    try:
        for component in path.parts[:-1]:
            child = open_directory_component(component, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        target = os.open(path.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=descriptor)
        with os.fdopen(target, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('Result must be a regular file inside the guest workspace')
            data = stream.read(limit + 1)
    except OSError as exc:
        raise ValueError('Result path is unavailable or contains a symlink') from exc
    finally:
        os.close(descriptor)
    if len(data) > limit:
        raise ValueError('Result exceeds the requested size limit')
    sys.stdout.buffer.write(data)


if __name__ == '__main__':
    if sys.argv[1:] == ['import']:
        import_snapshot(sys.stdin.buffer)
    elif len(sys.argv) == 4 and sys.argv[1] == 'read':
        limit = int(sys.argv[3])
        if not 1 <= limit <= 1024 * 1024:
            raise ValueError('Invalid result size limit')
        read_file(sys.argv[2], limit)
    else:
        raise SystemExit('Expected import or read PATH LIMIT')
