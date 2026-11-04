"""Run the reviewed CLI with config-free YouTube subprocess arguments.

Executed with the installed package's Python and -I. Installed files are never
changed. The narrowly scoped compatibility shim is pinned to its upstream source.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

VERSION = "1.6.1"
YOUTUBE_SHA256 = "173681f5df7bac08519ab23a2eeaaaca1b28f4212c4b08d07f725f6674805b56"
OPERATIONS = {("web", "search"), ("web", "read"), ("github", "search"),
              ("github", "read"), ("youtube", "search"), ("youtube", "subtitle")}


def config_free_argv(original, *arguments):
    argv = original(*arguments)
    if len(argv) < 3 or argv[1:3] != ["-m", "yt_dlp"]:
        raise RuntimeError("Unexpected YouTube subprocess entry point")
    return [*argv[:3], "--ignore-config", "--no-plugin-dirs", *argv[3:]]


def install_youtube_shims(youtube):
    scratch = Path(os.environ["HARNESS_REACH_SCRATCH"])
    info = scratch.lstat()
    if (not scratch.is_absolute() or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise RuntimeError("Missing parent-owned private scratch directory")
    original = youtube._ytdlp_argv
    youtube._ytdlp_argv = lambda *arguments: config_free_argv(original, *arguments)
    # Only the pinned caption helper is replaced. Do not relocate HOME or the
    # upstream cooldown ledger; the adapter removes scratch after killing the
    # owned process group, even if this context's cleanup never gets to run.
    youtube.private_temporary_directory = lambda *, prefix: tempfile.TemporaryDirectory(prefix=prefix, dir=scratch)


def main(argv):
    if argv != ["version"] and (len(argv) < 2 or tuple(argv[:2]) not in OPERATIONS):
        raise RuntimeError("Only reviewed read-only operations are supported")
    spec = importlib.util.find_spec("agent_reach")
    if spec is None or spec.origin is None:
        raise RuntimeError("Agent Reach is missing from its console-script environment")
    source = Path(spec.origin).parent / "channels/youtube.py"
    if hashlib.sha256(source.read_bytes()).hexdigest() != YOUTUBE_SHA256:
        raise RuntimeError("The YouTube backend source differs from the reviewed release")
    import agent_reach
    if agent_reach.__version__ != VERSION:
        raise RuntimeError("Agent Reach version differs from the reviewed release")
    if argv == ["version"]:
        print(json.dumps({"schema_version": 1, "ok": True, "action": "version", "error": None,
                          "result": {"version": VERSION, "youtube_source_attested": True}}))
        return 0
    from agent_reach.channels import youtube
    from agent_reach.cli import _configure_logging
    from agent_reach.runtime import cli
    install_youtube_shims(youtube)
    _configure_logging(False)
    return cli.main(argv)


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception:
        print(json.dumps({"schema_version": 1, "ok": False, "action": "compatibility",
                          "result": None, "error": {"code": "INCOMPATIBLE_RUNTIME",
                          "message": "Installed research runtime failed its pinned compatibility check"}}))
        raise SystemExit(1)
