"""Harness Device Agent client: pairing, config and command loop.

Standard-library only; compatible with Python 3.9+. The device token is stored
only in a private config file and is never printed, logged or passed to proxies.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import platform as platform_module
import secrets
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
import webbrowser

from . import protocol

AGENT_VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parents[1]
MOBILE_SOURCE_HINT = "This platform uses a dedicated app in agent/android or agent/ios."
POLL_WAIT_SECONDS = protocol.MAX_WAIT_SECONDS
MAX_JSON_RESPONSE = 512 * 1024


class HubError(Exception):
    """A safe, bounded hub or transport failure (never contains credentials)."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "Device hub redirects are not accepted", headers, fp
        )


# ---------------------------------------------------------------------------
# Config storage
#
# Every path in this section comes from the operator's own --config argument, or from default_config_path()
# when none was given. No path crosses the hub protocol: the agent posts JSON that protocol validates on
# receipt, never a filename, so a hub peer cannot choose what is opened, created or unlinked here. Each sink
# below also refuses a symlink, requires a regular file owned by this user and a private mode, so it can only
# reach the file the operator already named. pythonsecurity:S8707 models argv as an HTTP request body and
# cannot see any of that.

def default_config_path():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
        return root / "HarnessAgent" / "config.json"
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / "harness-agent" / "config.json"


def validate_hub_url(value):
    if not isinstance(value, str):
        raise ValueError("Hub URL must be a string")
    if not value or len(value) > 2048 or any(ord(c) < 33 for c in value):
        raise ValueError("Hub URL contains invalid characters")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Hub URL must use http:// or https://")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Hub URL must contain only a host, optional port and no credentials")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Hub URL must not contain a path, query or fragment")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("Hub URL has an invalid port") from exc
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", "")).rstrip("/")


def hub_url_is_loopback(hub_url):
    host = urllib.parse.urlsplit(hub_url).hostname or ""
    if host.lower() in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def warn_if_insecure(hub_url, stream=None):
    parsed = urllib.parse.urlsplit(hub_url)
    if parsed.scheme == "http" and not hub_url_is_loopback(hub_url):
        print(
            "Warning: using unencrypted HTTP to a non-loopback hub; "
            "prefer HTTPS or a trusted private network.",
            file=stream or sys.stderr,
        )


def _private_dir(directory):
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("Config directory must not be a symlink")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)  # NOSONAR
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Config directory is unsafe")
    try:
        os.chmod(directory, 0o700)  # NOSONAR
    except OSError:
        pass


def save_config(path, config):
    path = Path(path)
    _private_dir(path.parent)
    if path.is_symlink():
        raise ValueError("Config file must not be a symlink")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Config file must be a regular file")
    payload = json.dumps(config, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(path.name + ".tmp-" + secrets.token_hex(6))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)  # NOSONAR
    except BaseException:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)  # NOSONAR
    except OSError:
        pass
    return path


def load_config(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Config file must not be a symlink")
    if not path.is_file():
        raise ValueError(f"Device is not paired; no config at {path}. Run register first.")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
        raise ValueError("Config file must be a bounded regular file")
    if os.name != "nt" and info.st_mode & 0o077:
        raise ValueError("Config file must be private (chmod 600)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))  # NOSONAR
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Config file is unreadable or invalid") from exc
    if not isinstance(data, dict) or set(data) != {
        "schema_version", "hub_url", "device_id", "device_token", "name", "platform"
    }:
        raise ValueError("Config file has invalid fields")
    if type(data["schema_version"]) is not int or data["schema_version"] != protocol.SCHEMA_VERSION:
        raise ValueError("Unsupported config schema version")
    hub_url = validate_hub_url(data["hub_url"])
    if not isinstance(data["device_id"], str) or not protocol.DEVICE_ID_RE.fullmatch(data["device_id"]):
        raise ValueError("Config has an invalid device ID")
    if not isinstance(data["device_token"], str) or not protocol.DEVICE_TOKEN_RE.fullmatch(data["device_token"]):
        raise ValueError("Config has an invalid device token")
    if not isinstance(data["name"], str) or not 1 <= len(data["name"]) <= protocol.MAX_NAME:
        raise ValueError("Config has an invalid device name")
    if data["platform"] not in protocol.PLATFORMS:
        raise ValueError("Config has an invalid platform")
    return {
        "schema_version": protocol.SCHEMA_VERSION,
        "hub_url": hub_url,
        "device_id": data["device_id"],
        "device_token": data["device_token"],
        "name": data["name"],
        "platform": data["platform"],
    }


# ---------------------------------------------------------------------------
# HTTP

def _strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=pairs)


def _read_bounded(response, limit):
    data = response.read(limit + 1)
    if len(data) > limit:
        raise HubError("Hub response exceeds the size limit")
    return data


def hub_json(hub_url, path, *, method="GET", payload=None, token=None, timeout=30.0,
             max_response=MAX_JSON_RESPONSE, max_request=protocol.MAX_REQUEST_BYTES):
    """Call one hub JSON endpoint without proxies or redirects."""
    base = validate_hub_url(hub_url)
    url = base + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > max_request:
            raise HubError("Request exceeds the size limit")
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
            raw = _read_bounded(response, max_response)
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            raw = _read_bounded(exc, 65536)
        except Exception:
            raw = b""
        finally:
            try:
                exc.close()
            except Exception:
                pass
        if status >= 500:
            raise HubError(f"Hub returned HTTP {status}") from None
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError):
        raise HubError("Cannot reach the device hub") from None
    if not raw:
        return status, {}
    try:
        decoded = _strict_json(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        if status >= 400:
            raise HubError(f"Hub returned HTTP {status}") from None
        raise HubError("Hub returned invalid JSON") from None
    if not isinstance(decoded, dict):
        if status >= 400:
            raise HubError(f"Hub returned HTTP {status}") from None
        raise HubError("Hub returned an invalid response")
    return status, decoded


# ---------------------------------------------------------------------------
# Backend selection

def _backend_name(explicit=None):
    chosen = explicit or os.environ.get("HARNESS_AGENT_BACKEND") or "auto"
    if chosen in ("auto", "fake", "macos", "linux", "windows"):
        return chosen
    raise ValueError("Unknown backend; use auto, fake, macos, linux or windows")


def make_backend(name):
    from .backends.base import BackendUnavailable, FakeBackend

    selected = _backend_name(name)
    if selected == "auto":
        if sys.platform == "darwin":
            selected = "macos"
        elif sys.platform.startswith("linux"):
            selected = "linux"
        elif sys.platform == "win32":
            selected = "windows"
        else:
            raise BackendUnavailable("No device backend is available for this platform")
    if selected == "fake":
        return FakeBackend()
    if selected == "macos":
        from .backends.macos import MacBackend
        return MacBackend()
    if selected == "linux":
        try:
            from .backends.linux import LinuxBackend
        except ImportError as exc:
            raise BackendUnavailable("Linux backend is not available in this checkout") from exc
        return LinuxBackend()
    if selected == "windows":
        try:
            from .backends.windows import WindowsBackend
        except ImportError as exc:
            raise BackendUnavailable("Windows backend is not available in this checkout") from exc
        return WindowsBackend()
    raise BackendUnavailable("No device backend is available for this platform")


def backend_availability():
    """Local, offline backend status for `status` (starts no helper)."""
    selected = _backend_name()
    if selected == "fake":
        return {"selected": "fake", "available": True}
    if selected == "auto":
        if sys.platform == "darwin":
            selected = "macos"
        elif sys.platform.startswith("linux"):
            selected = "linux"
        elif sys.platform == "win32":
            selected = "windows"
        else:
            return {"selected": "auto", "available": False, "reason": "Unsupported platform"}
    if selected == "macos":
        from .backends.macos import default_helper_paths
        for candidate in default_helper_paths():
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return {"selected": "macos", "available": True, "helper": str(candidate)}
        return {
            "selected": "macos", "available": False,
            "reason": "macOS helper is not installed; run `bin/harness-agent install`",
        }
    module = "agent.backends." + selected
    try:
        __import__(module)
    except ImportError:
        return {"selected": selected, "available": False,
                "reason": f"{selected.title()} backend is not available in this checkout"}
    return {"selected": selected, "available": True}


# ---------------------------------------------------------------------------
# Commands: register

def _device_platform():
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "win32":
        return "windows"
    raise ValueError("This client runs on macOS, Linux or Windows; use the Android or iOS app")


def _default_name():
    raw = socket.gethostname() or platform_module.node() or "Device"
    cleaned = "".join(c for c in raw if ord(c) >= 32 and ord(c) != 127).strip()
    return (cleaned or "Device")[:protocol.MAX_NAME]


def register(hub, *, name=None, config_path=None, no_browser=False, timeout=600.0,
             on_prompt=None, stream=None):
    """Pair this device with a four-letter code; save the token on approval."""
    stream = stream if stream is not None else sys.stdout
    hub_url = validate_hub_url(hub)
    warn_if_insecure(hub_url)
    platform_name = _device_platform()
    device_name = (name or _default_name()).strip()
    request = protocol.validate_register(
        {"name": device_name, "platform": platform_name, "version": AGENT_VERSION}
    )
    status, registered = hub_json(hub_url, protocol.AGENT_REGISTER_PATH, method="POST",
                                  payload=request, timeout=20.0)
    if status != 200:
        raise HubError(f"Device registration was rejected (HTTP {status})")
    device_code = registered.get("device_code")
    user_code = registered.get("user_code")
    verification_url = registered.get("verification_url")
    expires_in = registered.get("expires_in")
    interval = registered.get("poll_interval", protocol.POLL_INTERVAL_SECONDS)
    if not (isinstance(device_code, str) and protocol.DEVICE_CODE_RE.fullmatch(device_code)):
        raise HubError("Hub returned an invalid device code")
    normalized = protocol.normalize_user_code(user_code) if isinstance(user_code, str) else None
    if normalized is None:
        raise HubError("Hub returned an invalid user code")
    if not isinstance(verification_url, str) or len(verification_url) > 2048:
        raise HubError("Hub returned an invalid verification URL")
    parsed = urllib.parse.urlsplit(verification_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password
            or any(ord(c) < 33 for c in verification_url)):
        raise HubError("Hub returned an invalid verification URL")
    if type(expires_in) is not int or not 1 <= expires_in <= 3600:
        expires_in = protocol.CODE_TTL_SECONDS
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not 0.1 <= interval <= 30:
        interval = float(protocol.POLL_INTERVAL_SECONDS)
    interval = float(interval)
    print("Open this page and enter the code:", file=stream)
    print("  " + verification_url, file=stream)
    print("  Code: " + normalized, file=stream)
    print("Waiting for approval...", file=stream)
    try:
        stream.flush()
    except Exception:
        pass
    if on_prompt is not None:
        try:
            on_prompt(verification_url, normalized)
        except Exception:
            pass
    if not no_browser:
        try:
            webbrowser.open(verification_url, new=2)
        except Exception:
            pass
    deadline = time.monotonic() + timeout
    device_code_value = device_code
    current_interval = interval
    while time.monotonic() < deadline:
        sleep_for = min(current_interval, max(0.0, deadline - time.monotonic()))
        if sleep_for > 0:
            time.sleep(sleep_for)
        try:
            status, response = hub_json(hub_url, protocol.AGENT_TOKEN_PATH, method="POST",
                                        payload={"device_code": device_code_value}, timeout=20.0)
        except HubError:
            current_interval = min(max(interval, current_interval * 1.5), 5.0)
            continue
        if status == 404:
            print("Pairing request expired or was not found; run register again.", file=sys.stderr)
            return 2
        if status != 200:
            print(f"Pairing check failed (HTTP {status}).", file=sys.stderr)
            return 2
        state = response.get("status")
        if state == "pending":
            current_interval = interval
            continue
        if state == "denied":
            print("Pairing was denied on the hub.", file=sys.stderr)
            return 2
        if state == "expired":
            print("Pairing code expired; run register again.", file=sys.stderr)
            return 2
        if state == "approved":
            device_id = response.get("device_id")
            device_token = response.get("device_token")
            if not (isinstance(device_id, str) and protocol.DEVICE_ID_RE.fullmatch(device_id)):
                raise HubError("Hub returned an invalid device ID")
            if not (isinstance(device_token, str)
                    and protocol.DEVICE_TOKEN_RE.fullmatch(device_token)):
                raise HubError("Hub returned an invalid device token")
            path = Path(config_path) if config_path else default_config_path()
            config = {
                "schema_version": protocol.SCHEMA_VERSION,
                "hub_url": hub_url,
                "device_id": device_id,
                "device_token": device_token,
                "name": request["name"],
                "platform": platform_name,
            }
            save_config(path, config)
            print("Paired successfully.", file=stream)
            print(json.dumps({
                "paired": True,
                "device_id": device_id,
                "hub_url": hub_url,
                "platform": platform_name,
                "name": request["name"],
                "config_path": str(path),
            }, ensure_ascii=False), file=stream)
            return 0
        raise HubError("Hub returned an unknown pairing status")
    print("Timed out waiting for pairing approval.", file=sys.stderr)
    return 2


# ---------------------------------------------------------------------------
# Commands: run

def _safe_error(exc):
    from .backends.base import BackendError
    if isinstance(exc, (protocol.ProtocolError, BackendError)):
        text = str(exc) or "Operation failed"
    else:
        text = "Device operation failed"
    return text[:2048]


def handle_command(backend, command):
    """Validate and execute one command; return the result body to post."""
    if not isinstance(command, dict):
        return None
    command_id = command.get("id")
    if not isinstance(command_id, str) or not 1 <= len(command_id) <= 64:
        return None
    action = command.get("action")
    arguments = command.get("arguments", {})
    if not isinstance(arguments, dict):
        arguments = {}
    try:
        if not isinstance(action, str):
            raise protocol.ProtocolError("Unknown device action")
        validated = protocol.validate_action(action, arguments)
        result = backend.execute(action, validated)
        if not isinstance(result, dict):
            raise protocol.ProtocolError("Backend returned an invalid result")
        body = {"id": command_id, "ok": True, "result": result, "error": None}
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > protocol.MAX_RESULT_BYTES:
            raise protocol.ProtocolError("Result exceeds the wire size limit")
    except Exception as exc:
        body = {"id": command_id, "ok": False, "result": None, "error": _safe_error(exc)}
    return protocol.validate_result(body)


def _parse_command(payload):
    command = payload.get("command")
    if command is None:
        return None
    if not isinstance(command, dict):
        raise HubError("Hub returned an invalid command")
    if not isinstance(command.get("id"), str) or not 1 <= len(command["id"]) <= 64:
        raise HubError("Hub returned an invalid command id")
    if not isinstance(command.get("action"), str):
        raise HubError("Hub returned an invalid command action")
    if "arguments" in command and not isinstance(command["arguments"], dict):
        raise HubError("Hub returned invalid command arguments")
    return command


def poll_once(hub_url, token, backend, *, wait=POLL_WAIT_SECONDS, poll_timeout=35.0):
    """Run one poll cycle. Returns ('command', status) / ('idle', 0) / ('unauthorized', 0)."""
    path = protocol.AGENT_POLL_PATH + "?wait=" + str(int(wait))
    status, payload = hub_json(hub_url, path, method="GET", token=token, timeout=poll_timeout)
    if status in (401, 403):
        return "unauthorized", 0
    if status != 200:
        raise HubError(f"Hub poll failed (HTTP {status})")
    command = _parse_command(payload)
    if command is None:
        return "idle", 0
    body = handle_command(backend, command)
    if body is None:
        return "idle", 0
    try:
        result_status, _ = hub_json(
            hub_url, protocol.AGENT_RESULT_PATH, method="POST", payload=body,
            token=token, timeout=30.0, max_response=65536,
            max_request=protocol.MAX_RESULT_BYTES,
        )
        if result_status in (401, 403):
            return "unauthorized", 0
        if result_status != 200:
            print(f"Warning: hub rejected the result (HTTP {result_status}).", file=sys.stderr)
    except HubError as exc:
        print(f"Warning: could not deliver the result: {exc}", file=sys.stderr)
    return "command", 0


def run_agent(config_path=None, *, backend_name=None, once=False, stream=None):
    stream = stream if stream is not None else sys.stderr
    path = Path(config_path) if config_path else default_config_path()
    config = load_config(path)
    warn_if_insecure(config["hub_url"], stream)
    from .backends.base import BackendError

    try:
        backend = make_backend(backend_name)
    except (BackendError, ValueError) as exc:
        print(str(exc), file=stream)
        return 2
    stop = threading.Event()
    previous_handlers = {}
    if threading.current_thread() is threading.main_thread():
        def request_stop(_signum, _frame):
            stop.set()
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                previous_handlers[signum] = signal.signal(signum, request_stop)
            except (ValueError, OSError):
                pass
    backoff = 1.0
    try:
        while not stop.is_set():
            try:
                if once:
                    outcome, code = poll_once(config["hub_url"], config["device_token"], backend,
                                              wait=0, poll_timeout=15.0)
                else:
                    outcome, code = poll_once(config["hub_url"], config["device_token"], backend)
            except HubError as exc:
                if once:
                    print(str(exc), file=stream)
                    return 2
                print(f"Hub connection problem: {exc}; retrying.", file=stream)
                if stop.wait(backoff):
                    break
                backoff = min(backoff * 2.0, 10.0)
                continue
            except (BackendError, ValueError, OSError):
                print("Device backend is unavailable; stopping.", file=stream)
                return 2
            backoff = 1.0
            if outcome == "unauthorized":
                print("Device token was rejected; run register again on this device.", file=stream)
                return 2
            if once:
                return code
            if stop.is_set():
                break
            if outcome == "idle":
                continue
        return 0
    finally:
        for signum, handler in previous_handlers.items():
            try:
                signal.signal(signum, handler)
            except (ValueError, OSError):
                pass
        close = getattr(backend, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Commands: status, logout, permissions, install

def status(config_path=None, *, stream=None):
    stream = stream if stream is not None else sys.stdout
    path = Path(config_path) if config_path else default_config_path()
    summary = {
        "configured": False,
        "config_path": str(path),
        "backend": backend_availability(),
    }
    try:
        config = load_config(path)
    except ValueError as exc:
        summary["error"] = str(exc)
        print(json.dumps(summary, ensure_ascii=False), file=stream)
        return 1
    summary.update({
        "configured": True,
        "hub_url": config["hub_url"],
        "device_id": config["device_id"],
        "name": config["name"],
        "platform": config["platform"],
    })
    print(json.dumps(summary, ensure_ascii=False), file=stream)
    return 0


def logout(config_path=None, *, stream=None):
    stream = stream if stream is not None else sys.stdout
    path = Path(config_path) if config_path else default_config_path()
    if path.is_symlink():
        raise ValueError("Config file must not be a symlink")
    # The same operator-supplied --config as the config-storage section above, after the same symlink refusal.
    if path.exists():
        path.unlink()  # NOSONAR
        removed = True
    else:
        removed = False
    print(json.dumps({"logged_out": removed, "config_path": str(path)}), file=stream)
    return 0


def permissions(open_panes=True, *, stream=None):
    stream = stream if stream is not None else sys.stdout
    if sys.platform != "darwin":
        print(json.dumps({
            "platform": sys.platform,
            "instructions": "On Linux grant X11/AT-SPI access to the user session; on Windows UI Automation needs no prompt.",
        }), file=stream)
        return 0
    result = {
        "platform": "macos",
        "instructions": (
            "Grant Accessibility and Screen Recording to Harness Device Agent in "
            "System Settings > Privacy & Security, then restart the agent."
        ),
        "panes": [
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
        ],
    }
    try:
        from .backends.macos import MacBackend
        backend = MacBackend()
        try:
            result["helper_info"] = backend.info()
            if open_panes:
                try:
                    result["permission_request"] = backend.request_permissions()
                except Exception as exc:
                    result["permission_request_error"] = str(exc)[:300]
        finally:
            backend.close()
    except Exception as exc:
        result["helper_info_error"] = str(exc)[:300]
    if open_panes:
        for url in result["panes"]:
            try:
                subprocess.run(["/usr/bin/open", url], check=False, timeout=5,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
    print(json.dumps(result, ensure_ascii=False), file=stream)
    return 0


def install(service=False, app=True, load_service=True, *, stream=None):
    stream = stream if stream is not None else sys.stdout
    from . import install as install_module
    result = install_module.install(app=app, service=service, load_service=load_service)
    print(json.dumps(result, ensure_ascii=False), file=stream)
    return 0


# ---------------------------------------------------------------------------
# CLI

def build_parser():
    parser = argparse.ArgumentParser(
        prog="harness-agent",
        description="Harness Device Agent: pair this device and execute bounded control actions.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    pair = sub.add_parser("register", help="pair this device with a four-letter code")
    pair.add_argument("--hub", required=True, help="hub URL, for example https://hub.example or http://127.0.0.1:18789")
    pair.add_argument("--name", help="device name shown on the approval page")
    pair.add_argument("--config", help="private config file path")
    pair.add_argument("--no-browser", action="store_true", help="do not open the verification page")
    pair.add_argument("--timeout", type=float, default=600.0, help="pairing timeout in seconds")

    run = sub.add_parser("run", help="poll the hub and execute device actions")
    run.add_argument("--config", help="private config file path")
    run.add_argument("--once", action="store_true", help="handle one poll cycle and exit")
    run.add_argument("--backend", choices=("auto", "fake", "macos", "linux", "windows"),
                     help="override platform backend")

    stat = sub.add_parser("status", help="show local pairing and backend status (no network)")
    stat.add_argument("--config", help="private config file path")

    out = sub.add_parser("logout", help="remove the local device token")
    out.add_argument("--config", help="private config file path")

    perms = sub.add_parser("permissions", help="check helper permissions and open System Settings panes")
    perms.add_argument("--no-open", action="store_true", help="only print status")

    inst = sub.add_parser("install", help="build the macOS helper and install the app bundle")
    inst.add_argument("--no-app", action="store_true", help="skip the application bundle")
    inst.add_argument("--service", action="store_true", help="install and load the launchd agent")
    inst.add_argument("--no-load", action="store_true", help="write the launchd plist without loading it")

    build = sub.add_parser("build-helper", help="compile the macOS helper only")
    build.add_argument("--output", help="output executable path")

    sub.add_parser("ui", help="open a small pairing and status window (macOS/Linux/Windows)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "register":
            if not 1 <= args.timeout <= 3600:
                parser.error("--timeout must be between 1 and 3600 seconds")
            return register(
                args.hub, name=args.name, config_path=args.config,
                no_browser=args.no_browser, timeout=args.timeout,
            )
        if args.command == "run":
            return run_agent(args.config, backend_name=args.backend, once=args.once)
        if args.command == "status":
            return status(args.config)
        if args.command == "logout":
            return logout(args.config)
        if args.command == "permissions":
            return permissions(open_panes=not args.no_open)
        if args.command == "install":
            return install(service=args.service, app=not args.no_app,
                           load_service=not args.no_load)
        if args.command == "build-helper":
            from . import install as install_module
            destination = Path(args.output).expanduser() if args.output else None
            result = install_module.build_helper(destination=destination)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "ui":
            from . import ui as ui_module
            return ui_module.main()
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except (HubError, ValueError, OSError) as exc:
        print(str(exc)[:500], file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
