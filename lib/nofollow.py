"""Descriptor-based directory reads shared by bounded local readers."""
from __future__ import annotations

import errno
import os
import stat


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
    # This opener is the guard the module exists to provide: callers pass one component of a directory they
    # walk deliberately, and the identity checks below reject a component that changed under them.
    # headless/scoped_files.py, evidence/evidence_mcp.py and lib/liveness_store.py are those callers: each
    # keeps its own root descriptor and never hands this function a whole path.
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,  # NOSONAR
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
