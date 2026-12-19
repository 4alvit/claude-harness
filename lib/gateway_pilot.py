"""Isolated source-pinned OmniRoute pilot; never modifies a user's CLI settings.

The lifecycle is experimental. A successful build/health response is not model
acceptance. No provider credential is imported and no inference is automatic.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REVISION = "ab1abecf261594deda56ce40089e4055c40728e7"
REPOSITORY = "https://github.com/diegosouzapw/OmniRoute.git"
REGISTRY = "https://registry.npmjs.org"
PORT = 20138
SERVER_PATH = Path(".build/next/standalone/server-ws.mjs")
MODELS = {"north": "cohere/north-mini-code:free", "nemotron": "nvidia/nemotron-3-super-120b-a12b:free",
          "omni": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"}
SAFE_SETTINGS = {"requestRetry": 0, "cloudEnabled": False, "proxyEnabled": False,
    "promptCacheAffinityEnabled": False, "autoRefreshProviderQuota": False,
    "customSystemPromptEnabled": False, "hideAutoCombos": True, "hidePaidModels": True,
    "freeAccessPolicy": "strict", "excludeTosAvoid": True, "mcpEnabled": False,
    "a2aEnabled": False, "claudeClassifierCompat": "off",
    "modelVisibilityAllowlist": ["openrouter/" + model for model in MODELS.values()]}
CACHE_SETTINGS = {"semanticCacheEnabled": False, "promptCacheEnabled": False,
                  "semanticCacheVectorEnabled": False, "alwaysPreserveClientCache": "never"}
MEMORY_SETTINGS = {"enabled": False, "skillsEnabled": False, "transformersEnabled": False,
                   "staticEnabled": False, "rerankEnabled": False}
RESILIENCE_SETTINGS = {"streamRecovery": {"enabled": False, "continueMidStream": False},
                       "waitForCooldown": {"enabled": False}, "comboCooldownWait": {"enabled": False}}


class PilotError(ValueError):
    """The optional pilot could not be safely managed."""


class PilotInterrupted(KeyboardInterrupt):
    """A termination signal that must unwind owned subprocesses before exit."""
    def __init__(self, signum):
        self.signum = signum


def state_dir(root=ROOT):
    return Path(root) / ".state" / "gateway-pilot"


def _private_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise PilotError("Pilot directories must not be symlinks")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    metadata = path.stat()
    if metadata.st_uid != os.getuid() or not stat.S_ISDIR(metadata.st_mode):
        raise PilotError("Pilot directory is not owned by this user")
    path.chmod(0o700)
    return path


def _write(path, value):
    _private_dir(path.parent)
    temporary = path.with_name(path.name + "." + secrets.token_hex(6))
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read(path, optional=False):
    if optional and not path.exists():
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            metadata = os.fstat(stream.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                    or stat.S_IMODE(metadata.st_mode) & 0o077 or metadata.st_size > 32768):
                raise PilotError("Pilot state must be a private regular file")
            return json.load(stream)
    except (OSError, ValueError) as error:
        if isinstance(error, PilotError):
            raise
        raise PilotError("Pilot state is missing or invalid") from None


@contextmanager
def _lock(root):
    directory = _private_dir(state_dir(root))
    fd = os.open(directory / "lifecycle.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    except BlockingIOError:
        raise PilotError("Another gateway pilot lifecycle operation is running") from None
    finally:
        os.close(fd)


def direct_environment(directory, inherited=None):
    """No proxy or provider credential inheritance; HOME remains unchanged."""
    inherited = os.environ if inherited is None else inherited
    env = {key: inherited[key] for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL") if key in inherited}
    env.update({
        "NO_PROXY": "*", "no_proxy": "*", "npm_config_registry": REGISTRY,
        "npm_config_userconfig": str(directory / "npmrc"),
        "npm_config_globalconfig": str(directory / "npmrc-global"),
        "npm_config_cache": str(directory / "npm-cache"),
        "npm_package_config_node_gyp_devdir": str(directory / "node-gyp"),
        "npm_config_fetch_retries": "0", "npm_config_fetch_timeout": "20000",
        "npm_config_audit": "false", "npm_config_fund": "false",
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1", "onnxruntime_node_install": "skip",
        "NEXT_TELEMETRY_DISABLED": "1", "OMNIROUTE_SKIP_POSTINSTALL": "1",
    })
    return env


def plan(root=ROOT):
    return {"experimental": True, "repository": REPOSITORY, "revision": REVISION,
            "source_version": "3.8.52 (unreleased reviewed commit)",
            "directory": str(state_dir(root)), "base_url": f"http://127.0.0.1:{PORT}/v1",
            "npm_network": "direct", "build": "backend-only",
            "imports_credentials": False, "changes_client_configuration": False,
            "automatic_inference": False, "model_acceptance": False}


def _stop_command(child):
    """Reap the command and terminate descendants in its owned process group."""
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    finally:
        # The leader may have exited while a descendant ignored SIGTERM.
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()


def _run(command, directory, env, log, timeout):
    if command[0] == "git":
        env = {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    # Every caller passes a literal argv list. The one element that ever carries caller data is the --source
    # path, which install() now passes after a "--" terminator, so git reads it as an operand and never as an
    # option; pythonsecurity:S8705 does not model the terminator.
    with log.open("ab") as output:
        log.chmod(0o600)
        output.write((f"\n[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] "
                      f"{shlex.join(command)}\n").encode())  # NOSONAR
        output.flush()
        try:
            child = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,  # NOSONAR
                                     stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as error:
            raise PilotError(f"Cannot start pilot command ({error.strerror}); inspect {log}") from None
        try:
            code = child.wait(timeout=timeout)
        except BaseException as error:
            _stop_command(child)
            if isinstance(error, subprocess.TimeoutExpired):
                output.write(b"[command timed out; process group stopped]\n")
                raise PilotError(f"Pilot command timed out; inspect {log}") from None
            output.write(f"[command interrupted: {type(error).__name__}; process group stopped]\n".encode())
            raise
        output.write(f"[command exited {code}]\n".encode())
    if code:
        raise PilotError(f"Pilot command failed ({code}); inspect {log}")


def _git_environment():
    """Keep repository reads independent of a caller's Git repository override."""
    env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL") if key in os.environ}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
    return env


def _git_read(source, *arguments):
    return subprocess.check_output(["git", "-C", str(source), *arguments],
        env=_git_environment(), stderr=subprocess.DEVNULL, text=True, timeout=30).strip()


def _revision(source):
    try:
        return _git_read(source, "rev-parse", "--verify", "HEAD^{commit}")
    except (OSError, subprocess.SubprocessError):
        raise PilotError("Pilot source checkout is invalid") from None


def _resume_fetched_checkout(checkout, env, log):
    """Only adopt the empty, owned init/fetch state left by our old installer."""
    message = "Refusing to resume an unrecognized pilot checkout; preserve it for inspection"
    try:
        # No worktree files, redirects, linked worktrees, foreign ownership, or
        # alternate object stores may be overwritten/adopted by this recovery.
        if checkout.is_symlink() or {entry.name for entry in checkout.iterdir()} != {".git"}:
            raise PilotError(message)
        git_dir = checkout / ".git"
        if not git_dir.is_dir():
            raise PilotError(message)
        for entry in (checkout, git_dir, *git_dir.rglob("*")):
            metadata = entry.lstat()
            if (metadata.st_uid != os.getuid() or stat.S_ISLNK(metadata.st_mode)
                    or not (stat.S_ISDIR(metadata.st_mode) or stat.S_ISREG(metadata.st_mode))
                    or (stat.S_ISREG(metadata.st_mode) and metadata.st_nlink != 1)):
                raise PilotError(message)
        if any((git_dir / name).exists() for name in (
                "commondir", "gitdir", "objects/info/alternates", "objects/info/http-alternates", "index")):
            raise PilotError(message)
        common_dir = Path(_git_read(checkout, "rev-parse", "--git-common-dir"))
        if not common_dir.is_absolute():
            common_dir = checkout / common_dir
        if common_dir.resolve() != git_dir.resolve():
            raise PilotError(message)
        # Reject config capable of redirecting the worktree or running filters.
        allowed = {"core.repositoryformatversion", "core.filemode", "core.bare",
                   "core.logallrefupdates", "core.ignorecase", "core.precomposeunicode",
                   "remote.origin.url", "remote.origin.fetch"}
        keys = _git_read(checkout, "config", "--local", "--name-only", "--list").splitlines()
        if set(keys) - allowed or len(keys) != len(set(keys)):
            raise PilotError(message)
        if (_git_read(checkout, "config", "--local", "--get", "remote.origin.url") != REPOSITORY
                or _git_read(checkout, "rev-parse", "--is-bare-repository") != "false"
                or _git_read(checkout, "rev-parse", "--show-toplevel") != str(checkout.resolve())
                or _git_read(checkout, "for-each-ref", "--format=%(refname)")
                or not _git_read(checkout, "symbolic-ref", "HEAD").startswith("refs/heads/")):
            raise PilotError(message)
        fetched = (git_dir / "FETCH_HEAD").read_text(encoding="utf-8").splitlines()
        if (len(fetched) != 1 or fetched[0].split("\t")[0] != REVISION
                or _git_read(checkout, "rev-parse", "--verify", "FETCH_HEAD^{commit}") != REVISION):
            raise PilotError(message)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise PilotError(message) from None
    _run(["git", "-c", "core.hooksPath=" + os.devnull, "checkout", "--detach", REVISION],
         checkout, env, log, 60)


def _validate_node(env):
    try:
        version = subprocess.check_output(["node", "--version"], env=env, text=True,
                                          stderr=subprocess.DEVNULL, timeout=10).strip()
    except (OSError, subprocess.SubprocessError):
        raise PilotError("Cannot determine the Node version for the optional gateway") from None
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", version)
    parts = tuple(map(int, match.groups())) if match else (0, 0, 0)
    if not ((parts[0] == 22 and parts >= (22, 22, 2)) or 24 <= parts[0] < 27):
        raise PilotError("The reviewed gateway requires Node >=22.22.2 <23 or >=24 <27")
    return version


def _recorded_node(value):
    """The interpreter recorded at install time, as an existing absolute executable."""
    if not isinstance(value, str) or not os.path.isabs(value):
        raise PilotError("Recorded Node executable is not an absolute path; reinstall the reviewed pilot")
    try:
        node = Path(value).resolve(strict=True)
    except (OSError, RuntimeError):
        raise PilotError("Recorded Node executable is missing; reinstall the reviewed pilot") from None
    if not node.is_file() or not os.access(node, os.X_OK):
        raise PilotError("Recorded Node executable is missing or not executable; reinstall the reviewed pilot")
    return str(node)


def install(root=ROOT, source=None):
    """Explicitly build the reviewed source in a private, separate installation."""
    directory = _private_dir(state_dir(root))
    checkout = directory / "source"
    env = direct_environment(directory)
    log = directory / "install.log"
    for name in ("npmrc", "npmrc-global"):
        path = directory / name
        if path.is_symlink():
            raise PilotError("Pilot npm configuration must not be a symlink")
        path.write_text("registry=https://registry.npmjs.org/\nproxy=null\nhttps-proxy=null\nlegacy-peer-deps=true\n", encoding="utf-8")
        path.chmod(0o600)
    if not shutil.which("node") or not shutil.which("npm") or not shutil.which("git"):
        raise PilotError("The optional build requires Node 22.22.2 or 24–26, npm, and git")
    node_version = _validate_node(env)
    if source is not None:
        source = Path(source).resolve()
        if _revision(source) != REVISION:
            raise PilotError("Provided source is not the reviewed OmniRoute revision")
    _write(directory / "installation.json", {**plan(root), "status": "building"})
    stage = "source_checkout"
    try:
        if checkout.is_symlink():
            raise PilotError("Refusing to change an unrecognized pilot checkout")
        if not checkout.exists():
            if source:
                _run(["git", "clone", "--no-checkout", "--no-hardlinks", "--", str(source), str(checkout)], directory, env, log, 600)
            else:
                _run(["git", "init", str(checkout)], directory, env, log, 30)
                _run(["git", "remote", "add", "origin", REPOSITORY], checkout, env, log, 30)
                _run(["git", "fetch", "--depth=1", "origin", REVISION], checkout, env, log, 600)
            _run(["git", "-c", "core.hooksPath=" + os.devnull, "checkout", "--detach", REVISION], checkout, env, log, 60)
        try:
            revision = _revision(checkout)
        except PilotError:
            _resume_fetched_checkout(checkout, env, log)
            revision = _revision(checkout)
        if revision != REVISION:
            raise PilotError("Refusing to change an unrecognized pilot checkout")
        _run(["git", "diff", "--exit-code", "HEAD", "--"], checkout, env, log, 30)
        stage = "npm_ci"
        _run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], checkout, env, log, 1200)
        # Only these reviewed native build hooks are enabled. Running the full
        # dependency lifecycle would also install optional browser/ML runtimes.
        stage = "native_dependencies"
        _run(["npm", "rebuild", "--foreground-scripts", "better-sqlite3", "esbuild"], checkout, env, log, 600)
        _run(["node", "scripts/check/check-native-deps.mjs"], checkout, env, log, 30)
        _run(["node", "-e", "const DB=require('better-sqlite3'); const db=new DB(':memory:'); "
              "if(db.prepare('SELECT 1 AS ready').get().ready!==1)process.exit(1); db.close(); "
              "require('esbuild').transformSync('const ready = true;');"], checkout, env, log, 30)
        stage = "backend_build"
        env["OMNIROUTE_BUILD_BACKEND_ONLY"] = "1"
        _run(["node", "scripts/build/build-next-isolated.mjs"], checkout, env, log, 1800)
        server = checkout / SERVER_PATH
        if not server.is_file():
            raise PilotError("Build did not produce the reviewed standalone server entrypoint")
    except BaseException as error:
        _write(directory / "installation.json", {**plan(root), "status": "failed", "stage": stage,
            "error": str(error) if isinstance(error, PilotError) else type(error).__name__,
            "interrupted": isinstance(error, (KeyboardInterrupt, SystemExit)), "log": str(log)})
        raise
    manifest = {**plan(root), "status": "installed", "server": str(server),
                "node": shutil.which("node"), "node_version": node_version, "installed_at": time.time(),
                "entrypoint_sha256": hashlib.sha256(server.read_bytes()).hexdigest()}
    _write(directory / "installation.json", manifest)
    return {**manifest, "log": str(log)}


def _owned(state):
    if not isinstance(state, dict) or type(state.get("pid")) is not int or state["pid"] <= 0:
        return False
    try:
        # _owned() has already refused anything that is not a positive int, so this operand cannot begin with
        # "-" and cannot be parsed as a ps option; pythonsecurity:S6350 cannot model the integer bound.
        command = subprocess.check_output(["ps", "-p", str(state["pid"]), "-o", "command="],
                                          text=True, stderr=subprocess.DEVNULL).strip()  # NOSONAR
        return (os.getpgid(state["pid"]) == state["pid"] and state["server"] in command
                and ("--harness-pilot=" + state["nonce"]) in command)
    except (KeyError, OSError, subprocess.CalledProcessError):
        return False


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Pilot redirects are forbidden", headers, fp)


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirect())


def _exact_response_url(request, response):
    if response.geturl() != request.full_url:
        raise PilotError("Pilot response URL changed unexpectedly")


def _request(port, path, token=None, body=None, method=None, *, connection_id=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if connection_id:
        headers["x-omniroute-connection"] = connection_id
    request = urllib.request.Request(f"http://127.0.0.1:{port}" + path,
        data=None if body is None else json.dumps(body).encode(), headers=headers, method=method)
    opener = _opener()
    try:
        with opener.open(request, timeout=5) as response:
            _exact_response_url(request, response)
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise PilotError("Pilot response exceeded its size limit")
            return json.loads(raw)
    except urllib.error.HTTPError as error:
        error.close()
        raise PilotError("Pilot API request failed; inspect the private server log") from None
    except (OSError, ValueError):
        raise PilotError("Pilot API request failed; inspect the private server log") from None


def start(root=ROOT, *, port=PORT, fixture=False):
    directory = state_dir(root)
    existing = _read(directory / "server.json", optional=True)
    if _owned(existing):
        return {"status": "running", "pid": existing["pid"], "model_acceptance": False}
    manifest = _read(directory / "installation.json")
    if manifest.get("status") != "installed" or manifest.get("revision") != REVISION:
        raise PilotError("Install the reviewed pilot before starting it")
    server = directory / "source" / SERVER_PATH
    if manifest.get("server") != str(server) or _revision(directory / "source") != REVISION:
        raise PilotError("Pilot source identity changed")
    if not server.is_file() or manifest.get("entrypoint_sha256") != hashlib.sha256(server.read_bytes()).hexdigest():
        raise PilotError("Pilot server entrypoint changed; rebuild the reviewed source")
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            raise PilotError(f"Pilot port {port} is already occupied; no process was changed") from None
    keys = _read(directory / "secrets.json", optional=True)
    if keys is None:
        keys = {name: secrets.token_hex(32) for name in ("JWT_SECRET", "API_KEY_SECRET", "STORAGE_ENCRYPTION_KEY", "INITIAL_PASSWORD", "OMNIROUTE_API_KEY")}
        _write(directory / "secrets.json", keys)
    data = _private_dir(directory / "data")
    env = direct_environment(directory)
    env.update(keys)
    env.update({"DATA_DIR": str(data), "PORT": str(port), "HOSTNAME": "127.0.0.1",
        "API_PORT": str(port), "DASHBOARD_PORT": str(port), "API_HOST": "127.0.0.1",
        "SHUTDOWN_TIMEOUT_MS": "3000",
        "OMNIROUTE_EMERGENCY_FALLBACK": "false",
        "OMNIROUTE_SERVER_HOST": "127.0.0.1", "OMNIROUTE_HEADLESS": "1",
        "OMNIROUTE_DISABLE_BACKGROUND_SERVICES": "true", "NODE_ENV": "production",
        "REQUIRE_API_KEY": "true", "DISABLE_SQLITE_AUTO_BACKUP": "true",
        "OMNIROUTE_DISABLE_CREDENTIAL_HEALTH_CHECK": "true", "OMNIROUTE_DISABLE_CONNECTION_RECOVERY": "true"})
    if fixture:
        env["OMNIROUTE_ALLOW_PRIVATE_PROVIDER_URLS"] = "true"
    node = _recorded_node(manifest.get("node"))
    nonce = secrets.token_hex(16)
    with (directory / "server.log").open("ab") as log:
        (directory / "server.log").chmod(0o600)
        child = subprocess.Popen([node, str(server), "--harness-pilot=" + nonce],
            cwd=server.parent, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True, close_fds=True)
    state = {"pid": child.pid, "server": str(server), "nonce": nonce, "port": port}
    try:
        _write(directory / "server.json", state)
    except BaseException:
        _stop_command(child)
        raise
    try:
        for _ in range(60):
            if child.poll() is not None:
                raise PilotError("Pilot exited during startup; inspect its private server.log")
            try:
                _request(port, "/api/monitoring/health", keys["OMNIROUTE_API_KEY"])
                return {"status": "running", "pid": child.pid, "base_url": f"http://127.0.0.1:{port}/v1", "model_acceptance": False}
            except PilotError:
                time.sleep(0.5)
    except BaseException:
        _stop_command(child)
        raise
    raise PilotError("Pilot is still starting; inspect status and server.log; no duplicate was started")


def stop(root=ROOT):
    directory = state_dir(root)
    state = _read(directory / "server.json", optional=True)
    if not _owned(state):
        return {"status": "not_running", "model_acceptance": False}
    os.killpg(state["pid"], signal.SIGTERM)
    for _ in range(40):
        if not _owned(state):
            (directory / "server.json").unlink(missing_ok=True)
            return {"status": "stopped", "model_acceptance": False}
        time.sleep(0.25)
    raise PilotError("Pilot did not stop within ten seconds; no unrelated process was signalled")


def status(root=ROOT):
    state = _read(state_dir(root) / "server.json", optional=True)
    manifest = _read(state_dir(root) / "installation.json", optional=True)
    return {**plan(root), "installation": manifest.get("status") if manifest else "absent",
            "status": "running" if _owned(state) else "stopped", "pid": state.get("pid") if _owned(state) else None}


def _api(root):
    directory = state_dir(root)
    state = _read(directory / "server.json")
    if not _owned(state):
        raise PilotError("Start this managed pilot first")
    token = _read(directory / "secrets.json")["OMNIROUTE_API_KEY"]
    return lambda path, body=None, method=None: _request(state["port"], path, token, body, method)


def _assert_subset(value, expected, label):
    if not isinstance(value, dict) or any(value.get(key) != item for key, item in expected.items()):
        raise PilotError(label + " did not retain the required settings")


def configure(root=ROOT, *, key_file=None, fixture_url=None):
    """Configure one fresh OpenRouter connection; never adopt existing accounts."""
    directory = state_dir(root)
    api = _api(root)
    connections = api("/api/providers").get("connections")
    if connections != []:
        raise PilotError("Configuration requires a fresh pilot with no existing provider connections")
    if fixture_url is None:
        if key_file is None:
            raise PilotError("Pass an explicit private --upstream-key-file; credentials are never imported")
        try:
            from gateway_policy import _private_bytes
            upstream_key = _private_bytes(Path(key_file).absolute(), 8192).decode().strip()
        except (ValueError, UnicodeError):
            raise PilotError("Cannot read the explicit private upstream key file") from None
        if not upstream_key or "\n" in upstream_key or "\r" in upstream_key:
            raise PilotError("Upstream key must be a nonempty single line")
        upstream_url = "https://openrouter.ai/api/v1"
    else:
        try:
            parsed = urllib.parse.urlsplit(fixture_url)
            valid = (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
                     and parsed.port is not None and 0 < parsed.port < 65536 and parsed.path == "/v1"
                     and not (parsed.username or parsed.password or parsed.query or parsed.fragment))
        except ValueError:
            valid = False
        if not valid:
            raise PilotError("Synthetic upstream must use literal loopback")
        upstream_key = "synthetic-pilot-" + secrets.token_hex(16)
        upstream_url = fixture_url
    api("/api/settings", SAFE_SETTINGS, "PATCH")
    api("/api/settings/feature-flags", {"key": "OMNIROUTE_EMERGENCY_FALLBACK", "value": "false"}, "PUT")
    api("/api/settings/compression", {"enabled": False, "defaultMode": "off"}, "PUT")
    api("/api/settings/cache-config", CACHE_SETTINGS, "PUT")
    api("/api/settings/memory", MEMORY_SETTINGS, "PUT")
    api("/api/resilience", RESILIENCE_SETTINGS, "PATCH")
    provider_data = {"baseUrl": upstream_url, "validationModelId": MODELS["north"], "autoFetchModels": False}
    if fixture_url is not None:
        # The built-in registry has an absolute live credential-test URL. A
        # fixture MUST override that as well as the inference base URL.
        provider_data["modelsUrl"] = fixture_url + "/models"
    connection = api("/api/providers", {"provider": "openrouter", "name": "harness-fixed-openrouter",
        "apiKey": upstream_key, "providerSpecificData": provider_data}, "POST").get("connection", {})
    connection_id = connection.get("id")
    if not isinstance(connection_id, str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", connection_id):
        raise PilotError("Gateway did not return a provider connection id")
    for _ in range(40):
        current = api("/api/providers").get("connections", [])
        if len(current) == 1 and current[0].get("id") == connection_id and current[0].get("isActive") is True:
            break
        time.sleep(0.25)
    else:
        raise PilotError("Gateway credential validation did not activate the new connection")
    routes = {key: "openrouter/" + value for key, value in MODELS.items()}
    key = api("/api/keys", {"name": "harness-fixed-models", "modelAccessMode": "restricted",
        "allowedModels": list(routes.values()), "allowedCombos": [], "allowedConnections": [connection_id],
        "scopes": [], "noLog": True, "chaosModeEnabled": False}, "POST")
    if not isinstance(key.get("key"), str) or not key["key"]:
        raise PilotError("Gateway did not return an inference credential")
    api("/api/keys/" + key["id"], {"autoResolve": False, "allowAutoCombos": False,
        "compressionEnabled": False, "cacheDefaultMode": "bypass", "chaosModeEnabled": False,
        "connectionAccessMode": "restricted", "allowedConnections": [connection_id],
        "noLog": True, "scopes": []}, "PATCH")
    auth_file = directory / "inference-key"
    fd = os.open(auth_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(key["key"] + "\n")
    port = _read(directory / "server.json")["port"]
    config = {"schema_version": 1, "provider": "omniroute", "connection_id": connection_id,
              "base_url": f"http://127.0.0.1:{port}/v1",
              "routes": routes, "auth": {"file": str(auth_file)}}
    _write(directory / "connection.json", config)
    _write(directory / "binding.json", {"connection_id": connection_id, "key_id": key["id"],
        "upstream_url": upstream_url, "synthetic": fixture_url is not None})
    return audit_configuration(root)


def audit_configuration(root=ROOT):
    """Read back settings; a saved configuration is not a live model result."""
    api = _api(root)
    _assert_subset(api("/api/settings"), SAFE_SETTINGS, "Gateway policy")
    _assert_subset(api("/api/settings/compression"), {"enabled": False, "defaultMode": "off"}, "Compression")
    _assert_subset(api("/api/settings/cache-config"), CACHE_SETTINGS, "Cache")
    _assert_subset(api("/api/settings/memory"), MEMORY_SETTINGS, "Memory")
    resilience = api("/api/resilience")
    for group, expected in RESILIENCE_SETTINGS.items():
        _assert_subset(resilience.get(group), expected, "Resilience " + group)
    flags = api("/api/settings/feature-flags").get("flags", [])
    fallback = next((flag for flag in flags if flag.get("key") == "OMNIROUTE_EMERGENCY_FALLBACK"), {})
    if fallback.get("effectiveValue") != "false":
        raise PilotError("Emergency fallback is not explicitly disabled")
    if api("/api/combos").get("combos") != [] or api("/api/models/alias").get("aliases") != {}:
        raise PilotError("Pilot has unreviewed combos or model aliases")
    if api("/api/settings/model-aliases").get("custom") != {}:
        raise PilotError("Pilot has custom model remapping")
    binding = _read(state_dir(root) / "binding.json")
    config = _read(state_dir(root) / "connection.json")
    port = _read(state_dir(root) / "server.json")["port"]
    expected_config = {"schema_version": 1, "provider": "omniroute", "connection_id": binding["connection_id"],
        "base_url": f"http://127.0.0.1:{port}/v1", "routes": {key: "openrouter/" + value for key, value in MODELS.items()},
        "auth": {"file": str(state_dir(root) / "inference-key")}}
    if config != expected_config:
        raise PilotError("Client configuration changed its fixed provider binding")
    connections = api("/api/providers").get("connections")
    if not isinstance(connections, list) or len(connections) != 1:
        raise PilotError("Pilot must have exactly one provider connection")
    _assert_subset(connections[0], {"id": binding["connection_id"], "provider": "openrouter", "isActive": True}, "Provider binding")
    if connections[0].get("providerSpecificData", {}).get("baseUrl") != binding["upstream_url"]:
        raise PilotError("Pilot upstream endpoint changed")
    keys = api("/api/keys").get("keys", [])
    inference = next((key for key in keys if key.get("id") == binding["key_id"]), None)
    _assert_subset(inference, {"modelAccessMode": "restricted", "allowedModels": ["openrouter/" + value for value in MODELS.values()],
        "allowedCombos": [], "allowedConnections": [binding["connection_id"]], "autoResolve": False,
        "allowAutoCombos": False, "compressionEnabled": False, "cacheDefaultMode": "bypass",
        "chaosModeEnabled": False, "noLog": True, "scopes": []}, "Inference credential policy")
    return {"status": "configuration_verified", "config_path": str(state_dir(root) / "connection.json"),
            "synthetic": binding["synthetic"], "model_acceptance": False, "revision": REVISION}


def synthetic_check(root=ROOT):
    """Exercise the built server with a local provider; no real account or model."""
    installed = _read(state_dir(root) / "installation.json")
    if installed.get("status") != "installed" or installed.get("revision") != REVISION:
        raise PilotError("Install the reviewed gateway before running the synthetic check")
    run = _private_dir(state_dir(root) / "checks" / secrets.token_hex(8))
    test_root = run / "isolated"
    directory = _private_dir(state_dir(test_root))
    (directory / "source").symlink_to(state_dir(root) / "source", target_is_directory=True)
    _write(directory / "installation.json", {**installed, "server": str(directory / "source" / SERVER_PATH)})
    observed = []
    scenario = {"name": "tool"}
    synthetic_models = frozenset(MODELS.values())

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"data":[]}')

        def do_POST(self):
            raw = self.rfile.read(min(int(self.headers.get("Content-Length", "0")), 1024 * 1024))
            body = json.loads(raw)
            observed.append({"scenario": scenario["name"], "path": self.path, "body": body,
                             "sha256": hashlib.sha256(raw).hexdigest()})
            model = body.get("model")
            if model not in synthetic_models:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"unsupported synthetic model"}}')
                return
            if scenario["name"] in {"rate_limit", "transport_error"}:
                self.send_response(429 if scenario["name"] == "rate_limit" else 503)
                self.send_header("Retry-After", "3")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                body = {"error": {"message": "synthetic quota exhausted" if scenario["name"] == "rate_limit" else "synthetic connection reset",
                                  "type": "rate_limit" if scenario["name"] == "rate_limit" else "transport_error"}}
                self.wfile.write(json.dumps(body).encode())
                return
            self.send_response(200)
            if body.get("stream"):
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunk = {"id": "fixture-stream", "object": "chat.completion.chunk", "model": model,
                         "choices": [{"index": 0, "delta": {"content": "fixture-stream-ok"}, "finish_reason": None}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                if scenario["name"] != "truncated":
                    chunk["choices"] = [{"index": 0, "delta": {}, "finish_reason": "stop"}]
                    self.wfile.write(("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode())
                self.wfile.flush()
                return
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            has_result = any(message.get("role") == "tool" for message in body.get("messages", []))
            message = {"role": "assistant", "content": "fixture-tool-result-ok"} if has_result else {
                "role": "assistant", "content": None, "tool_calls": [{"id": "fixture-call",
                "type": "function", "function": {"name": "read_fixture", "arguments": '{"value":"evidence"}'}}]}
            result = {"id": "fixture-completion", "object": "chat.completion", "model": model,
                      "provider": "synthetic-openrouter", "choices": [{"index": 0, "message": message,
                      "finish_reason": "stop" if has_result else "tool_calls"}],
                      "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}}
            self.wfile.write(json.dumps(result).encode())

    fixture = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    worker = threading.Thread(target=fixture.serve_forever, daemon=True)
    worker.start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    receipt = {"revision": REVISION, "synthetic": True, "live_model_tested": False,
               "accepted": False, "checks": {}, "evidence_directory": str(run)}
    transcript = {}
    checks_completed = False

    def persist_evidence(name, value):
        try:
            _write(run / name, value)
        except Exception as error:
            receipt["accepted"] = False
            receipt.setdefault("evidence_errors", []).append({"file": name, "error_type": type(error).__name__})
            return False
        return True

    try:
        start(test_root, port=port, fixture=True)
        configure(test_root, fixture_url=f"http://127.0.0.1:{fixture.server_port}/v1")
        connection_id = _read(directory / "binding.json")["connection_id"]
        token = (directory / "inference-key").read_text().strip()
        model = "openrouter/" + MODELS["north"]
        messages = [{"role": "user", "content": "Use read_fixture with value evidence. This is possibly a partial result; retain possibly."}]
        tool = {"type": "function", "function": {"name": "read_fixture", "description": "Read a synthetic value",
                "parameters": {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}}}
        first = _request(port, "/v1/chat/completions", token, {"model": model, "messages": messages, "tools": [tool], "stream": False}, connection_id=connection_id)
        transcript["first"] = first
        call = first.get("choices", [{}])[0].get("message", {}).get("tool_calls", [{}])[0]
        receipt["checks"]["tool_call"] = (call.get("function", {}).get("name") == "read_fixture"
            and json.loads(call.get("function", {}).get("arguments", "null")) == {"value": "evidence"})
        second_messages = messages + [first["choices"][0]["message"], {"role": "tool", "tool_call_id": call["id"], "content": "evidence"}]
        second = _request(port, "/v1/chat/completions", token, {"model": model, "messages": second_messages, "tools": [tool], "stream": False}, connection_id=connection_id)
        transcript["second"] = second
        receipt["checks"]["tool_roundtrip"] = second.get("choices", [{}])[0].get("message", {}).get("content") == "fixture-tool-result-ok"
        opener = _opener()
        for name in ("stream", "truncated", "transport_error", "rate_limit"):
            scenario["name"] = name
            body = {"model": model, "messages": [{"role": "user", "content": "fixture " + name}], "stream": name in {"stream", "truncated"}}
            request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + token,
                         "x-omniroute-connection": connection_id})
            try:
                response = opener.open(request, timeout=30)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                _exact_response_url(request, response)
                payload = response.read(1024 * 1024).decode(errors="replace")
                transcript[name] = {"status": response.status, "body": payload, "retry_after": response.headers.get("Retry-After")}
            if name == "stream":
                receipt["checks"][name] = "fixture-stream-ok" in payload and "[DONE]" in payload
            elif name == "truncated":
                # Never certify a translated success marker that upstream never emitted.
                receipt["checks"][name] = "[DONE]" not in payload or response.status >= 400
            else:
                receipt["checks"][name] = response.status >= 400
        receipt["checks"]["fixed_upstream_model"] = bool(observed) and all(row["body"].get("model") == MODELS["north"] for row in observed)
        receipt["checks"]["no_compression"] = observed[0]["body"].get("messages") == messages
        receipt["checks"]["one_attempt_per_scenario"] = all(sum(row["scenario"] == name for row in observed) == 1 for name in ("stream", "truncated", "transport_error", "rate_limit"))
        checks_completed = True
    except Exception as error:
        receipt["accepted"] = False
        receipt["error"] = type(error).__name__ + (": " + str(error) if isinstance(error, PilotError) else " (inspect retained local evidence)")
    finally:
        cleanup_errors = []
        for cleanup in (fixture.shutdown, fixture.server_close, lambda: stop(test_root)):
            try:
                cleanup()
            except Exception as error:
                cleanup_errors.append(type(error).__name__ + (": " + str(error) if isinstance(error, PilotError) else ""))
        if cleanup_errors:
            receipt["accepted"] = False
            receipt["cleanup_errors"] = cleanup_errors
        persist_evidence("transcript.json", transcript)
        persist_evidence("upstream-observed.json", observed)
        receipt["accepted"] = (checks_completed and bool(receipt["checks"])
            and all(receipt["checks"].values()) and not cleanup_errors
            and not receipt.get("error") and not receipt.get("evidence_errors"))
        # A failed final receipt write is also a failure in the returned CLI
        # report, even when no on-disk receipt could be retained.
        persist_evidence("receipt.json", receipt)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "install", "start", "stop", "status", "configure", "audit", "check"))
    parser.add_argument("--source", type=Path, help="Existing checkout at the reviewed revision; copied, never changed")
    parser.add_argument("--upstream-key-file", type=Path, help="Explicit private OpenRouter key file, read only during configure")
    args = parser.parse_args(argv)
    previous_handlers = {}
    manage_signals = threading.current_thread() is threading.main_thread()

    def interrupt(signum, _frame):
        raise PilotInterrupted(signum)

    try:
        if manage_signals:
            # Background launchers may pass down SIGINT=SIG_IGN. Own both CLI
            # cancellation signals instead of relying on Python's default.
            for signum in (signal.SIGINT, signal.SIGTERM):
                previous_handlers[signum] = signal.signal(signum, interrupt)
        if args.command in {"plan", "status"}:
            result = globals()[args.command]()
        else:
            with _lock(ROOT):
                if args.command == "install":
                    result = install(source=args.source)
                elif args.command == "configure":
                    result = configure(key_file=args.upstream_key_file)
                elif args.command == "audit":
                    result = audit_configuration()
                elif args.command == "check":
                    result = synthetic_check()
                else:
                    result = globals()[args.command]()
        print(json.dumps(result, indent=2))
        return 2 if result.get("accepted") is False else 0
    except PilotError as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt as error:
        signum = getattr(error, "signum", signal.SIGINT)
        print(f"Pilot interrupted by {signal.Signals(signum).name}; inspect retained installation and command logs", file=sys.stderr)
        return 128 + signum
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(main())
