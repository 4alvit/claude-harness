"""Opt-in ARTEMIS installation; only explicit probe contacts the target."""
from __future__ import annotations

import argparse
import configparser
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

REVISION = "351ca8422f7b5b54e80a9c1ce03a222e02415b6b"
REPOSITORY = "https://github.com/google/artemis.git"
OWNER = "claude-harness-artemis-v1"
DEPENDENCIES = {"adbutils": "2.12.0", "mcp": "1.29.0", "pillow": "13.0.0"}
ROOT = Path(__file__).resolve().parents[1]
OVERLAY_DIR = Path(__file__).resolve().parent / "pillow-overlay"
PILLOW_OVERLAY = json.loads((OVERLAY_DIR / "manifest.json").read_text())
CHILDREN = {"runtime", "python", "cache", "installation.json", "runtime.lock"}
MAX_COMMAND_OUTPUT_BYTES = 16 * 1024 * 1024


class LifecycleError(ValueError):
    """An actionable error without command output, tokens or device identity."""


class _Interrupted(BaseException):
    def __init__(self, signum: int):
        self.signum = signum


@contextmanager
def _interrupt_cleanup(*, defer: bool = False):
    previous = {}
    requested = None

    def stop(signum, _frame):
        nonlocal requested
        if not defer:
            raise _Interrupted(signum)
        requested = requested or signum

    def checkpoint():
        if requested is not None:
            raise _Interrupted(requested)

    try:
        if threading.current_thread() is threading.main_thread():
            for signum in (signal.SIGINT, signal.SIGTERM):
                previous[signum] = signal.signal(signum, stop)
        yield checkpoint
        checkpoint()
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _directory(path: Path, *, create: bool = False, private: bool = True) -> None:
    if path.is_symlink():
        raise LifecycleError("A managed directory must not be a symlink")
    if create and not path.exists():
        # Managed directories are ROOT plus fixed names inside this module, never a flag; the symlink
        # refusal above and the ownership check below are the guard.
        path.mkdir(mode=0o700)  # NOSONAR
        path.chmod(0o700)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise LifecycleError("A managed directory must be owned by the current user")
    if private and stat.S_IMODE(info.st_mode) & 0o077:
        raise LifecycleError("A managed directory must have private permissions (0700)")


def _regular(path: Path, *, private: bool = True) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or (private and stat.S_IMODE(info.st_mode) & 0o077)):
        raise LifecycleError("A managed file must be private, owned and not linked")


def _atomic_json(path: Path, data: dict) -> None:
    _directory(path.parent)
    if path.exists() or path.is_symlink():
        _regular(path)
    fd, name = tempfile.mkstemp(prefix=".artemis-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(data, stream, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _state(root: Path, *, create: bool = False) -> Path:
    _directory(root, private=False)
    _directory(root / ".state", create=create)
    managed = root / ".state" / "artemis"
    _directory(managed, create=create)
    return managed


@contextmanager
def _lease(managed: Path, *, shared: bool = False):
    """A stable, retained lock prevents deletion while a stdio session runs."""
    path = managed / "runtime.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        _regular(path)
        if os.fstat(fd).st_ino != path.stat().st_ino:
            raise LifecycleError("Installation lock changed while opening it")
        try:
            fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LifecycleError("ARTEMIS is in use; close its sessions before changing installation") from exc
        yield fd
    finally:
        os.close(fd)


def _receipt(managed: Path) -> dict | None:
    path = managed / "installation.json"
    if not path.exists() and not path.is_symlink():
        if set(p.name for p in managed.iterdir()) - {"runtime.lock"}:
            raise LifecycleError("Refusing an ARTEMIS directory without an ownership receipt")
        return None
    _regular(path)
    if path.stat().st_size > 8192:
        raise LifecycleError("Invalid ARTEMIS installation receipt")
    data = json.loads(path.read_text())
    if (not isinstance(data, dict) or data.get("owner") != OWNER
            or data.get("schema_version") != 1 or data.get("revision") != REVISION
            or data.get("repository") != REPOSITORY
            or data.get("state") not in {"installing", "failed", "installed"}):
        raise LifecycleError("ARTEMIS installation has no matching ownership receipt")
    if set(p.name for p in managed.iterdir()) - CHILDREN:
        raise LifecycleError("Unrecognized files in ARTEMIS installation; preserve them before proceeding")
    for name in ("runtime", "python", "cache"):
        child = managed / name
        if child.exists() or child.is_symlink():
            _directory(child)
    return data


def _environment(managed: Path | None = None) -> dict[str, str]:
    # Do not pass provider keys, Python import overrides or caller Git/UV config.
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR",
        "SSL_CERT_FILE", "SSL_CERT_DIR") if key in os.environ}
    env.update({"PYTHONNOUSERSITE": "1", "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "https", "UV_NO_PROGRESS": "1", "UV_NO_CONFIG": "1",
        "ARTEMIS_KEEP_DEVICE_AWAKE": "false", "ARTEMIS_HELPER_AUTO_INSTALL": "false",
        "ARTEMIS_HIERARCHY_BACKEND": "helper", "DO_NOT_TRACK": "1"})
    if managed is not None:
        env.update({"UV_PYTHON_INSTALL_DIR": str(managed / "python"),
                    "UV_CACHE_DIR": str(managed / "cache"), "UV_LINK_MODE": "copy"})
    return env


def _require_process_controls() -> None:
    if (not callable(getattr(os, "waitid", None))
            or any(not hasattr(os, name) for name in ("P_PID", "WEXITED", "WNOHANG", "WNOWAIT"))):
        raise LifecycleError(
            "ARTEMIS setup requires waitid/WNOWAIT process controls "
            "(Python 3.13+ on macOS; Python 3.11+ on Linux)")


def _stop_command(process) -> None:
    """Signal only a still-owned group, before its leader can be reaped."""
    if process.returncode is not None:
        return
    try:
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except OSError as exc:
        raise LifecycleError("ARTEMIS setup child ownership is unconfirmed; no process was signalled") from exc
    group_failure = None
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError as exc:
        group_failure = exc
        try:
            os.kill(process.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired as exc:
        raise LifecycleError("ARTEMIS setup child cleanup exceeded three seconds; termination is unconfirmed") from exc
    if group_failure is not None:
        raise LifecycleError("ARTEMIS setup child was reaped, but process-group termination is unconfirmed") from group_failure


def _command(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: float = 900) -> str:
    """Bound local command time/output and retain ownership through cleanup."""
    _require_process_controls()
    # A signal during Popen must not prevent its returned child from being owned.
    # Repeated signals also cannot abandon cleanup. Threaded hosts own signals.
    with _interrupt_cleanup(defer=True) as checkpoint:
        checkpoint()
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        output = bytearray()
        deadline = time.monotonic() + timeout
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while selector.get_map():
                    checkpoint()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(argv[0], timeout)
                    for key, _ in selector.select(min(remaining, 0.1)):
                        chunk = os.read(key.fileobj.fileno(), 65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                        else:
                            output.extend(chunk)
                            if len(output) > MAX_COMMAND_OUTPUT_BYTES:
                                raise LifecycleError("ARTEMIS setup command exceeded its output limit")
            # Preserve the leader's PID/PGID until the final group signal.
            while os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
                checkpoint()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv[0], timeout)
                time.sleep(min(remaining, 0.05))
        finally:
            try:
                _stop_command(process)
            finally:
                process.stdout.close()
        checkpoint()
        if process.returncode:
            raise LifecycleError("ARTEMIS setup command failed; check Git/uv availability and direct network access")
        return output.decode("utf-8", errors="replace").strip()


def _validate_git_config(runtime: Path) -> None:
    """A resumed checkout must not redirect Git or execute local extensions."""
    for name in ("gitdir", "commondir"):
        if (runtime / ".git" / name).exists():
            raise LifecycleError("Refusing a linked ARTEMIS checkout")
    path = runtime / ".git" / "config"
    _regular(path, private=False)
    config = configparser.ConfigParser(interpolation=None)
    try:
        config.read_string(path.read_text())
    except configparser.Error as exc:
        raise LifecycleError("ARTEMIS Git configuration is invalid") from exc
    allowed = {"repositoryformatversion", "filemode", "bare", "logallrefupdates",
               "ignorecase", "precomposeunicode"}
    if config.sections() != ["core"] or set(config["core"]) - allowed:
        raise LifecycleError("ARTEMIS Git configuration has unrecognized settings")
    if config["core"].get("bare", "false") != "false":
        raise LifecycleError("ARTEMIS checkout must not be bare")


def _host_platform() -> dict:
    system, machine = platform.system(), platform.machine().lower()
    architecture = {"aarch64": "arm64", "amd64": "x86_64"}.get(machine, machine)
    runtime, version = ("macos", platform.mac_ver()[0]) if system == "Darwin" else platform.libc_ver()
    return {"system": system, "architecture": architecture, "runtime": runtime, "version": version}


def _compatible_wheel(wheel: dict) -> bool:
    host, target = _host_platform(), wheel["platform"]
    try:
        version = tuple(int(part) for part in host["version"].split(".")[:2])
        minimum = tuple(int(part) for part in target["minimum_version"].split("."))
    except (ValueError, AttributeError):
        return False
    return (len(version) == 2 and version >= minimum
            and all(host[key] == target[key] for key in ("system", "architecture", "runtime")))


def _pillow_wheel(path: Path | None) -> tuple[dict, bytes]:
    """Snapshot one explicitly supplied, reviewed wheel before installation writes."""
    if path is None or not path.is_absolute():
        raise LifecycleError("Supply --pillow-wheel with an absolute path to a reviewed Pillow 13.0.0 wheel")
    wheel = next((item for item in PILLOW_OVERLAY["wheels"] if item["filename"] == path.name), None)
    if wheel is None:
        raise LifecycleError("Pillow wheel filename is not in mobile/pillow-overlay/manifest.json")
    if not _compatible_wheel(wheel):
        raise LifecycleError("Pillow wheel is incompatible with this host, or its OS/libc version could not be confirmed")
    # --pillow-wheel must name the exact reviewed wheel from mobile/pillow-overlay/manifest.json (checked
    # above), and the bytes must match that entry's size before use.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NOSONAR
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_size != wheel["size"]
                or info.st_size > 8 * 1024 * 1024):
            raise LifecycleError("Pillow wheel must be an owned, unlinked regular file of the reviewed size")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(wheel["size"] + 1)
        if len(data) != wheel["size"] or hashlib.sha256(data).hexdigest() != wheel["sha256"]:
            raise LifecycleError("Pillow wheel does not match its reviewed SHA256")
        return wheel, data
    finally:
        os.close(fd)


def _overlay_identity(wheel: dict) -> dict:
    return {"schema_version": 1, "version": DEPENDENCIES["pillow"],
            "filename": wheel["filename"], "sha256": wheel["sha256"],
            "upstream_lock_sha256": PILLOW_OVERLAY["upstream_lock_sha256"]}


def _reviewed_receipt(receipt: dict | None) -> bool:
    return bool(receipt and receipt.get("dependencies") == DEPENDENCIES
                and any(receipt.get("pillow_overlay") == _overlay_identity(wheel)
                        for wheel in PILLOW_OVERLAY["wheels"]))


def _check_upstream_lock(runtime: Path) -> None:
    path = runtime / "uv.lock"
    _regular(path, private=False)
    if (path.stat().st_size > MAX_COMMAND_OUTPUT_BYTES
            or hashlib.sha256(path.read_bytes()).hexdigest() != PILLOW_OVERLAY["upstream_lock_sha256"]):
        raise LifecycleError("ARTEMIS upstream lockfile does not match the reviewed revision")


def _runtime_dependencies(python: Path, runtime: Path, env: dict[str, str]) -> dict:
    probe = "import sys,json,importlib.metadata as m; import adbutils,PIL,mcp; " \
            "assert sys.version_info[:2] == (3,12); " \
            "assert PIL.__version__ == m.version('pillow'); " \
            "print(json.dumps({n:m.version(n) for n in ['adbutils','mcp','pillow']}))"
    versions = json.loads(_command([str(python), "-I", "-c", probe], cwd=runtime, env=env, timeout=30))
    if versions != DEPENDENCIES:
        raise LifecycleError("ARTEMIS dependencies do not match the reviewed lockfile plus Pillow overlay")
    return versions


def install(root: Path = ROOT, *, pillow_wheel: Path | None = None) -> dict:
    _require_process_controls()
    wheel, wheel_data = _pillow_wheel(pillow_wheel)
    managed = _state(root, create=True)
    with _lease(managed):
        receipt = _receipt(managed)
        if not shutil.which("git") or not shutil.which("uv"):
            raise LifecycleError("Install Git and uv first; setup-artemis does not install global tools")
        receipt = receipt or {"schema_version": 1, "owner": OWNER,
                              "repository": REPOSITORY, "revision": REVISION}
        receipt["state"] = "installing"
        _atomic_json(managed / "installation.json", receipt)
        runtime = managed / "runtime"
        env = _environment(managed)
        git = ["git", "-c", "core.hooksPath=" + os.devnull]
        try:
            for name in ("runtime", "python", "cache"):
                _directory(managed / name, create=True)
            if (runtime / ".git").exists() or (runtime / ".git").is_symlink():
                _directory(runtime / ".git", private=False)
                _validate_git_config(runtime)
                dirty = _command(git + ["status", "--porcelain", "--untracked-files=no"], cwd=runtime, env=env)
                if dirty:
                    raise LifecycleError("ARTEMIS tracked files changed; refusing to overwrite them")
            else:
                if any(runtime.iterdir()):
                    raise LifecycleError("Refusing to initialize a nonempty ARTEMIS runtime")
                _command(git + ["init", "--quiet"], cwd=runtime, env=env)
            _command(git + ["fetch", "--quiet", "--depth", "1", REPOSITORY, REVISION], cwd=runtime, env=env)
            _command(git + ["checkout", "--quiet", "--detach", REVISION], cwd=runtime, env=env)
            if _command(git + ["rev-parse", "HEAD"], cwd=runtime, env=env) != REVISION:
                raise LifecycleError("ARTEMIS checkout does not match the pinned revision")
            _check_upstream_lock(runtime)
            _command(["uv", "sync", "--frozen", "--no-dev", "--no-default-groups",
                      "--managed-python", "--python", "3.12"], cwd=runtime, env=env)
            python = runtime / ".venv" / "bin" / "python"
            with tempfile.TemporaryDirectory(prefix="pillow-overlay-", dir=managed / "cache") as directory:
                snapshot = Path(directory) / wheel["filename"]
                snapshot.write_bytes(wheel_data)
                snapshot.chmod(0o600)
                _command(["uv", "pip", "install", "--python", str(python), "--offline",
                          "--no-index", "--no-deps", "--require-hashes", "--only-binary", ":all:",
                          "--find-links", directory, "-r", str(OVERLAY_DIR / "requirements.txt")],
                         cwd=runtime, env=env)
            _check_upstream_lock(runtime)
            versions = _runtime_dependencies(python, runtime, env)
            receipt.update(state="installed", dependencies=versions, pillow_overlay=_overlay_identity(wheel))
            _atomic_json(managed / "installation.json", receipt)
        except BaseException:
            receipt["state"] = "failed"
            _atomic_json(managed / "installation.json", receipt)
            raise
    return {"installed": True, "revision": REVISION, "device_verified": False}


def status(root: Path = ROOT) -> dict:
    if not (root / ".state").exists() and not (root / ".state").is_symlink():
        return {"installed": False, "device_verified": False}
    if not (root / ".state" / "artemis").exists() and not (root / ".state" / "artemis").is_symlink():
        _directory(root / ".state")
        return {"installed": False, "device_verified": False}
    managed = _state(root)
    with _lease(managed, shared=True):
        receipt = _receipt(managed)
        installed = bool(receipt and receipt["state"] == "installed" and _reviewed_receipt(receipt)
                         and (managed / "runtime" / ".venv" / "bin" / "python").is_file())
    return {"installed": installed, "revision": REVISION if receipt else None,
            "requires_update": bool(receipt and not _reviewed_receipt(receipt)),
            "device_verified": False}


def uninstall(root: Path = ROOT) -> dict:
    if not status(root)["installed"] and not (root / ".state" / "artemis").exists():
        return {"uninstalled": True, "configuration_preserved": True}
    managed = _state(root)
    with _lease(managed):
        receipt = _receipt(managed)
        if receipt:
            for name in ("runtime", "python", "cache"):
                path = managed / name
                if path.exists():
                    shutil.rmtree(path)
            (managed / "installation.json").unlink()
    # Retain runtime.lock and its parent: removing an active lock inode allows races.
    return {"uninstalled": True, "configuration_preserved": True}


def configure(args: argparse.Namespace, root: Path = ROOT) -> dict:
    from artemis_mcp import load_config

    _directory(root, private=False)
    _directory(root / ".state", create=True)
    path = Path(args.config) if args.config else root / ".state" / "artemis-target.json"
    if not path.is_absolute():
        raise LifecycleError("The target configuration path must be absolute")
    _directory(path.parent)
    if path.exists() or path.is_symlink():
        _regular(path)
    data = {"schema_version": 1, "adb": {"host": args.adb_host, "port": args.adb_port},
            "target": {"serial": args.serial, "model": args.model,
                       "android_id": args.android_id, "min_api": args.min_api},
            "packages": args.package, "origins": args.origin,
            "credential_file": args.credential_file}
    if args.keycode is not None:
        data["allowed_keycodes"] = args.keycode
    fd, name = tempfile.mkstemp(prefix=".artemis-config-", dir=path.parent)
    os.close(fd)
    candidate = Path(name)
    try:
        _atomic_json(candidate, data)
        load_config(candidate)
        # Check the destination again after validation; failures preserve its content.
        if path.exists() or path.is_symlink():
            _regular(path)
        os.replace(candidate, path)  # NOSONAR
    finally:
        candidate.unlink(missing_ok=True)
    return {"configured": True, "device_verified": False}


def launch(argv: list[str], root: Path = ROOT) -> None:
    managed = _state(root)
    with _lease(managed, shared=True) as fd:
        receipt = _receipt(managed)
        if not receipt or receipt["state"] != "installed" or not _reviewed_receipt(receipt):
            raise LifecycleError("Run bin/setup-artemis install --pillow-wheel /absolute/reviewed.whl before starting ARTEMIS")
        python = managed / "runtime" / ".venv" / "bin" / "python"
        if not python.is_file():
            raise LifecycleError("ARTEMIS interpreter is missing; rerun bin/setup-artemis install")
        env = _environment(managed)
        _runtime_dependencies(python, managed / "runtime", env)
        os.set_inheritable(fd, True)
        # Only this validated, held lease may be carried into bounded worker children.
        env["ARTEMIS_RUNTIME_LOCK_FD"] = str(fd)
        # execve with an argv list and no shell: python is the validated Artemis interpreter, the script is
        # this module's own path under ROOT, and *argv is the subcommand the user asked for.
        os.execve(python, [str(python), "-I", str(root / "mobile" / "artemis_mcp.py"), *argv],  # NOSONAR
                  env)


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("install").add_argument("--pillow-wheel", type=Path,
        help="Absolute path to a reviewed CPython 3.12 Pillow 13.0.0 wheel")
    for command in ("status", "uninstall"):
        sub.add_parser(command)
    for command in ("check", "probe"):
        sub.add_parser(command, help="Check local prerequisites" if command == "check" else
                       "Explicitly verify the configured device and helper without actions").add_argument("--config")
    config = sub.add_parser("configure", help="Save one explicit target; no device contact")
    config.add_argument("--config")
    config.add_argument("--adb-host", required=True)
    config.add_argument("--adb-port", required=True, type=int)
    config.add_argument("--serial", required=True)
    config.add_argument("--model", required=True)
    config.add_argument("--android-id", required=True)
    config.add_argument("--min-api", type=int, default=24)
    config.add_argument("--package", action="append", required=True)
    config.add_argument("--origin", action="append", default=[])
    config.add_argument("--keycode", action="append")
    config.add_argument("--credential-file", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command in ("check", "probe"):
            path = Path(args.config) if args.config else root / ".state" / "artemis-target.json"
            if not path.is_absolute():
                raise LifecycleError("The target configuration path must be absolute")
            launch(["--config", str(path), args.command], root)
            return 0
        with _interrupt_cleanup():
            if args.command == "install":
                result = install(root, pillow_wheel=args.pillow_wheel)
            else:
                result = configure(args, root) if args.command == "configure" else globals()[args.command](root)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        # A third-party validation error may include user data; only ours are public.
        detail = str(exc) if isinstance(exc, LifecycleError) else "ARTEMIS setup failed; check private paths, configuration and direct network access"
        print(json.dumps({"ok": False, "error": detail}), file=sys.stderr)
        return 1
    except _Interrupted as exc:
        print(json.dumps({"ok": False, "error": "ARTEMIS setup interrupted"}), file=sys.stderr)
        return 128 + exc.signum
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "error": "ARTEMIS setup interrupted"}), file=sys.stderr)
        return 130
