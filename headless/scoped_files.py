#!/usr/bin/env python3
"""Private file transport: pin roots/components and never follow caller symlinks."""
import base64
import json
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.nofollow import open_directory_component

MAX = 5 * 1024 * 1024


def root_fd(root):
    path = Path(root)
    if not path.is_absolute():
        raise ValueError("Root must be absolute")
    descriptor = open_directory_component("/")
    try:
        for component in path.parts[1:]:
            following = open_directory_component(component, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def read_file(root, filename):
    path = Path(os.path.abspath(os.path.join(root, filename)))
    relative = path.relative_to(root)
    if not relative.parts:
        raise ValueError("A file is required")
    directory = root_fd(root)
    descriptor = None
    try:
        for component in relative.parts[:-1]:
            following = open_directory_component(component, dir_fd=directory)
            os.close(directory)
            directory = following
        descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX:
            raise ValueError("Upload must be a regular file of at most 5 MiB")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = None
            content = stream.read(MAX + 1)
        if len(content) > MAX:
            raise ValueError("Upload exceeds 5 MiB")
        return {"name": relative.name, "data": base64.b64encode(content).decode("ascii")}
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory)


def write_file(root, filename, encoded):
    if not filename or Path(filename).name != filename:
        raise ValueError("Output needs a leaf filename")
    content = base64.b64decode(encoded, validate=True)
    if len(content) > MAX:
        raise ValueError("Output exceeds 5 MiB")
    directory = root_fd(root)
    try:
        descriptor = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        return {"path": str(Path(root) / filename)}
    finally:
        os.close(directory)


def main():
    try:
        raw = sys.stdin.buffer.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Request too large")
        args = json.loads(raw)
        if args["operation"] == "read":
            result = read_file(args["root"], args["filename"])
        elif args["operation"] == "write":
            result = write_file(args["root"], args["filename"], args["data"])
        else:
            raise ValueError("Unknown operation")
        print(json.dumps(result))
    except (ValueError, OSError, KeyError, TypeError):
        print(json.dumps({"error": "File must stay below the pinned root, contain no symlinks, and satisfy size/type limits."}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
