#!/usr/bin/env python3
"""Verify the optional helper patch and run its Java fixtures; never build or install an APK."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


PACKAGE = Path(__file__).resolve().parents[1] / "mobile/helper-patches/targeted-input"
UPSTREAM = "https://github.com/google/artemis.git"
COMMIT = "351ca8422f7b5b54e80a9c1ce03a222e02415b6b"


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise RuntimeError("Source integrity check failed: " + path.name)


def run_command(argv, *, env, deadline, limit=30, capture=False):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Helper fixture preparation exceeded four minutes")
    # Popen's context manager waits without a timeout on exit, including after a
    # failed kill or reap. Keep process and pipe ownership explicit instead.
    process = subprocess.Popen(argv, env=env, start_new_session=True,
                               stdout=subprocess.PIPE if capture else None, text=True)
    try:
        try:
            stdout, _ = process.communicate(timeout=min(limit, remaining))
        except BaseException:
            # An asynchronous interruption can arrive after communicate reaped
            # the child. Its numeric PID may then be reused: do not signal it.
            if process.returncode is not None:
                raise
            group_failure = None
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as exc:
                group_failure = exc
                # Some hosts deny group signalling even for an owned child.
                # Still stop and reap that child, without claiming its whole
                # descendant tree was stopped.
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                except OSError:
                    pass
            try:
                # Do not drain inherited pipes: surviving descendants could
                # keep them open after the direct child has exited.
                process.wait(timeout=5)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Helper fixture child cleanup exceeded five seconds; termination is unconfirmed") from exc
            if group_failure is not None:
                raise RuntimeError("Helper fixture child was reaped, but process-group termination is unconfirmed") from group_failure
            raise
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, argv)
        return stdout
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-repository", type=Path,
                        help="Use an existing local Git repository instead of fetching the public upstream")
    args = parser.parse_args()
    upstream = UPSTREAM
    if args.upstream_repository is not None:
        upstream = str(args.upstream_repository.resolve(strict=True))
        if not Path(upstream).is_dir():
            parser.error("The local upstream repository must be a directory")
    provenance = json.loads((PACKAGE / "provenance.json").read_text())
    if provenance["commit"] != COMMIT or provenance["upstream"] != UPSTREAM.removesuffix(".git"):
        raise RuntimeError("Unexpected helper upstream identity")
    verify(PACKAGE / "targeted-input.patch", provenance["patch_sha256"])
    verify(PACKAGE / "tests/run_regression.py", provenance["portable_runner_sha256"])
    deadline = time.monotonic() + 240
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}

    def run(argv, *, limit=30, capture=False):
        return run_command(argv, env=env, deadline=deadline, limit=limit, capture=capture)

    with tempfile.TemporaryDirectory(prefix="harness-artemis-java-", dir=os.environ.get("RUNNER_TEMP")) as work:
        source = Path(work) / "source"

        def git(*args, **kwargs):
            return run(["git", "-c", "core.hooksPath=/dev/null", "-C", str(source), *args], **kwargs)

        run(["git", "init", "--quiet", str(source)])
        git("fetch", "--quiet", "--depth=1", upstream, COMMIT, limit=90)
        git("checkout", "--quiet", "--detach", "FETCH_HEAD")
        if git("rev-parse", "HEAD", capture=True).strip() != COMMIT:
            raise RuntimeError("Fetched source does not match the pinned commit")
        verify(source / "LICENSE", provenance["upstream_license_sha256"])
        java = source / "packages/artemis-accessibility-helper/app/src/main/java/com/artemis/helper"
        if {path.name for path in java.glob("*.java")} != set(provenance["upstream_java_sha256"]):
            raise RuntimeError("Unexpected upstream Java file set")
        for name, digest in provenance["upstream_java_sha256"].items():
            verify(java / name, digest)
        git("apply", "--check", str(PACKAGE / "targeted-input.patch"))
        git("apply", str(PACKAGE / "targeted-input.patch"))
        # The portable runner verifies every patched Java file and vendored fixture
        # before compiling actual production classes against offline Android doubles.
        run([sys.executable, str(PACKAGE / "tests/run_regression.py"), "--source", str(source)], limit=100)


def interrupted(signum, _frame):
    # Let run() kill/reap its process group and TemporaryDirectory clean up.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    main()
