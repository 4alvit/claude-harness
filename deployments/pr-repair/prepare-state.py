#!/usr/bin/env python3
"""Create private, nonroot-owned children of the controller's mounted PVC."""
import argparse
import os
import stat


def private_child(parent, name):
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
    except FileExistsError:
        pass
    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        info = os.fstat(child)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("Existing state directory has a different owner")
        os.fchmod(child, 0o700)
        return child
    except BaseException:
        os.close(child)
        raise


def prepare(root):
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for owner in ("controller", "release-rerun"):
            child = private_child(parent, owner)
            try:
                home = private_child(child, "home")
                os.close(home)
            finally:
                os.close(child)
    finally:
        os.close(parent)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    prepare(parser.parse_args().root)
