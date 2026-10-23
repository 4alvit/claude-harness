"""Explicit operator-only scrcpy installation and bounded Android mirroring."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import sys
import subprocess
import tarfile
import tempfile
import time
import urllib.request

from lifecycle import _Interrupted, _interrupt_cleanup, _require_process_controls, _stop_command

VERSION = "5.0.1"
ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = {
    ("Darwin", "arm64"): ("macos-aarch64", "33611e51977a8289e2e124b220f727895181ef2eb9060e0987a4dc2db9cf0d6b", 12565912),
    ("Darwin", "x86_64"): ("macos-x86_64", "31a5467a9e907f162b093267cbbab1276b15c6e709c2ea8159566a8d165beb50", 13478118),
    ("Linux", "x86_64"): ("linux-x86_64", "9f969d30cc574816077edecda65719c1c70b0aee1df1ba5fa00779ac07b8fd6e", 17883742),
}
OWNER = "claude-harness-scrcpy-v1"


class MirrorError(ValueError):
    pass


def selection():
    try:
        return ARCHIVES[(platform.system(), platform.machine())]
    except KeyError as exc:
        raise MirrorError("No reviewed scrcpy archive for this platform; use a supported native terminal") from exc


def directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise MirrorError("Installation directory must be owned, not linked or writable by other users")


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o022:
        raise MirrorError("Installation file must be owned, regular and not writable by other users")
    return info


def digest(path):
    regular(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def location(root):
    return root / ".vendor" / f"scrcpy-{VERSION}"


def verify(root):
    target = location(root)
    if not target.exists() and not target.is_symlink():
        return {"installed": False, "version": VERSION, "device_verified": False}
    directory(root / ".vendor")
    directory(target)
    receipt_path = target / "installation.json"
    if regular(receipt_path).st_size > 32768:
        raise MirrorError("Oversized installation receipt")
    receipt = json.loads(receipt_path.read_text())
    variant, checksum, _ = selection()
    if (not isinstance(receipt, dict) or receipt.get("owner") != OWNER or receipt.get("version") != VERSION or
            receipt.get("archive_sha256") != checksum or receipt.get("variant") != variant):
        raise MirrorError("Installation receipt does not match the reviewed runtime")
    files = receipt.get("files")
    if not isinstance(files, dict) or not {"scrcpy", "adb", "scrcpy-server"} <= files.keys() or len(files) > 64:
        raise MirrorError("Invalid installation file manifest")
    if set(p.name for p in target.iterdir()) != set(files) | {"installation.json"}:
        raise MirrorError("Unrecognized files in scrcpy installation")
    for name, expected in files.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in {".", ".."} or digest(target / name) != expected:
            raise MirrorError("Installed scrcpy file changed; preserve it before reinstalling")
    return {"installed": True, "version": VERSION, "variant": variant,
            "executable": str(target / "scrcpy"), "device_verified": False}


def extract(archive, target, variant):
    prefix = f"scrcpy-{variant}-v{VERSION}/"
    total = 0
    names = set()
    with tarfile.open(archive, "r:gz") as source:
        for index, member in enumerate(source):
            if index >= 64:
                raise MirrorError("Too many archive members")
            if member.name.rstrip("/") == prefix.rstrip("/") and member.isdir():
                continue
            name = member.name.removeprefix(prefix)
            if (not member.name.startswith(prefix) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
                    or name in {".", "..", "installation.json"} or name in names or not member.isfile()):
                raise MirrorError("Unsupported archive path or member")
            total += member.size
            if member.size < 0 or total > 128 * 1024 * 1024:
                raise MirrorError("Archive exceeds its extraction limit")
            names.add(name)
            with source.extractfile(member) as src, (target / name).open("xb") as dest:
                shutil.copyfileobj(src, dest)
            (target / name).chmod(0o700 if name in {"scrcpy", "adb"} else 0o600)
    if not {"scrcpy", "adb", "scrcpy-server"} <= names:
        raise MirrorError("Required runtime files are missing")


def inspect_architecture(path, variant):
    description = subprocess.run(["file", "-b", str(path)], check=True, capture_output=True, text=True, timeout=5).stdout
    expected = "arm64" if variant == "macos-aarch64" else "x86_64" if variant == "macos-x86_64" else "x86-64"
    if expected not in description:
        raise MirrorError("Runtime architecture does not match the selected native archive")


def install(root, archive=None):
    variant, checksum, size = selection()
    vendor = root / ".vendor"
    directory(vendor, create=True)
    fd = os.open(vendor / "scrcpy.install.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        regular(vendor / "scrcpy.install.lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise MirrorError("Another scrcpy installation is running") from exc
        current = verify(root)
        if current["installed"]:
            return {**current, "changed": False}
        with tempfile.TemporaryDirectory(prefix=".scrcpy-", dir=vendor) as temporary:
            stage = Path(temporary)
            source = Path(archive).expanduser().absolute() if archive else stage / "release.tar.gz"
            if archive is None:
                url = f"https://github.com/Genymobile/scrcpy/releases/download/v{VERSION}/scrcpy-{variant}-v{VERSION}.tar.gz"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                print(f"Downloading reviewed scrcpy {VERSION} ({variant}) using direct transport", flush=True)
                with opener.open(url, timeout=30) as response, source.open("xb") as output:
                    remaining = size + 1
                    deadline = time.monotonic() + 120
                    while remaining:
                        if time.monotonic() >= deadline:
                            raise MirrorError("Archive download exceeded its two-minute deadline")
                        data = response.read1(min(1024 * 1024, remaining))
                        if not data:
                            break
                        output.write(data)
                        remaining -= len(data)
            if regular(source).st_size != size or digest(source) != checksum:
                raise MirrorError("Archive size or SHA-256 differs from the reviewed release")
            payload = stage / "runtime"
            payload.mkdir(mode=0o700)
            extract(source, payload, variant)
            for name in ("scrcpy", "adb"):
                inspect_architecture(payload / name, variant)
            receipt = {"owner": OWNER, "version": VERSION, "variant": variant, "archive_sha256": checksum,
                       "files": {p.name: digest(p) for p in payload.iterdir()}}
            (payload / "installation.json").write_text(json.dumps(receipt, indent=2) + "\n")
            (payload / "installation.json").chmod(0o600)
            payload.rename(location(root))
        return {**verify(root), "changed": True}
    finally:
        os.close(fd)


def arguments(mode, serial, seconds, port):
    if not isinstance(serial, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:\[\]-]{0,127}", serial):
        raise MirrorError("Provide the exact existing ADB serial, without whitespace or shell options")
    if type(seconds) is not int or not 1 <= seconds <= 3600 or type(port) is not int or not 1 <= port <= 65535:
        raise MirrorError("Duration must be 1..3600 seconds and the loopback ADB port must be 1..65535")
    if mode not in {"view", "control"}:
        raise MirrorError("Unknown mirroring mode")
    args = [f"--serial={serial}", f"--time-limit={seconds}", "--no-audio", "--no-clipboard-autosync",
            "--no-power-on", "--max-size=1920", "--max-fps=30"]
    if mode == "view":
        args.append("--no-control")
    return args


def launch(root, mode, serial, seconds, port):
    args = arguments(mode, serial, seconds, port)
    runtime = verify(root)
    if not runtime["installed"]:
        raise MirrorError("Run android-mirror install before opening a device")
    target = location(root)
    env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR", "LANG", "LC_ALL", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR") if key in os.environ}
    env.update({"ADB": str(target / "adb"), "ADB_SERVER_SOCKET": f"tcp:127.0.0.1:{port}",
                "SCRCPY_SERVER_PATH": str(target / "scrcpy-server")})
    print(f"Opening {mode} for at most {seconds}s; close the window or press Ctrl-C to stop.", flush=True)
    _require_process_controls()
    process = None
    result = None
    try:
        # Do not lose a newly started child if a signal lands during Popen.
        with _interrupt_cleanup(defer=True):
            process = subprocess.Popen([str(target / "scrcpy"), *args], cwd=target, env=env, start_new_session=True)
        with _interrupt_cleanup():
            deadline = time.monotonic() + seconds + 15
            # Keep the group leader unreaped until owned-group cleanup, even
            # if scrcpy exits early while one of its children is still alive.
            while os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired("scrcpy", seconds + 15)
                time.sleep(min(remaining, 0.05))
    except _Interrupted as exc:
        result = 128 + exc.signum
    except subprocess.TimeoutExpired:
        result = 124
    finally:
        if process is not None:
            try:
                with _interrupt_cleanup(defer=True):
                    _stop_command(process)
            except _Interrupted as exc:
                result = 128 + exc.signum
    return process.returncode if result is None else result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Harness installation directory")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install", help="Download and verify the pinned optional runtime")
    setup.add_argument("--archive", type=Path, help="Reuse an already downloaded official archive")
    commands.add_parser("check", help="Verify local files without contacting any Android device")
    for name in ("view", "control"):
        child = commands.add_parser(name)
        child.add_argument("--serial", required=True, help="Exact existing ADB serial; no automatic target selection")
        child.add_argument("--seconds", type=int, default=300)
        child.add_argument("--adb-port", type=int, default=5037, help="Existing local ADB server port")
    options = parser.parse_args(argv)
    try:
        root = options.root.expanduser().resolve(strict=True)
        if options.command == "install":
            result = install(root, options.archive)
        elif options.command == "check":
            result = verify(root)
        else:
            return launch(root, options.command, options.serial, options.seconds, options.adb_port)
        print(json.dumps(result, indent=2))
        return 0 if result.get("installed") else 1
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print(f"android-mirror: {exc}", file=sys.stderr)
        return 2
