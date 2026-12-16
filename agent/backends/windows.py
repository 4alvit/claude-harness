"""Windows backend for the Harness Device Agent.

The backend starts a persistent PowerShell helper (``HarnessAgentHelper.ps1``)
and speaks bounded line-delimited JSON-RPC with it. The helper uses UI
Automation patterns and ``PostMessage`` so background windows can often be
observed and controlled without taking focus. It never activates a window
unless the caller explicitly passes ``activate: true``.

This module imports cleanly on every platform; the helper itself is only
available on Windows. Tests can inject ``helper_command`` to exercise the
transport with a fake helper.
"""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time

from .. import protocol
from .base import Backend, BackendError, BackendUnavailable

OBSERVE_TIMEOUT = 60.0
CONTROL_TIMEOUT = 30.0
MAX_HELPER_LINE = 2 * protocol.MAX_RESULT_BYTES
STDERR_LIMIT = 64 * 1024


def _repo_root():
    return Path(__file__).resolve().parents[2]


def default_helper_path():
    override = os.environ.get("HARNESS_AGENT_WINDOWS_HELPER")
    if override:
        return Path(override).expanduser()
    root = _repo_root()
    installed = root / ".vendor" / "harness-device-agent" / "windows" / "HarnessAgentHelper.ps1"
    if installed.is_file():
        return installed
    return root / "agent" / "windows" / "HarnessAgentHelper.ps1"


def default_helper_command(helper_path=None):
    """Return the helper command line for this machine or raise."""
    if sys.platform != "win32":
        raise BackendUnavailable("The Windows backend is available only on Windows")
    path = Path(helper_path) if helper_path is not None else default_helper_path()
    if not path.is_file():
        raise BackendUnavailable(
            "Windows helper script is missing; run agent/windows/install.ps1 or set "
            "HARNESS_AGENT_WINDOWS_HELPER")
    base = ["-NoProfile", "-NonInteractive", "-STA"]
    shell = shutil.which("powershell.exe") or shutil.which("powershell")
    if shell:
        return [shell, *base, "-ExecutionPolicy", "Bypass", "-File", str(path)]
    pwsh = shutil.which("pwsh")
    if pwsh:
        return [pwsh, *base, "-File", str(path)]
    raise BackendUnavailable("Windows PowerShell or PowerShell 7 is required")


class HelperProcess:
    """Line-delimited JSON-RPC client for a persistent helper subprocess."""

    def __init__(self, command):
        if not isinstance(command, (list, tuple)) or not command or not all(
                isinstance(part, str) and part for part in command):
            raise BackendUnavailable("Helper command must be a non-empty list of strings")
        self.command = list(command)
        self._lock = threading.Lock()
        self._next_id = 0
        self._responses = queue.Queue()
        self._stderr = deque(maxlen=64)
        self._stderr_bytes = 0
        self._closed = False
        self._dead = False
        self._dead_reason = "helper has not started"
        try:
            self._process = subprocess.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", bufsize=1)
        except OSError as exc:
            raise BackendUnavailable("Cannot start the Windows helper") from exc
        self._reader = threading.Thread(target=self._read_stdout, name="agent-helper-stdout", daemon=True)
        self._drainer = threading.Thread(target=self._read_stderr, name="agent-helper-stderr", daemon=True)
        self._reader.start()
        self._drainer.start()

    # -- background readers ---------------------------------------------
    def _read_stdout(self):
        stream = self._process.stdout
        try:
            while True:
                line = stream.readline(MAX_HELPER_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_HELPER_LINE:
                    self._dead_reason = "helper response exceeded the line limit"
                    try:
                        self._process.kill()
                    except OSError:
                        pass
                    break
                self._responses.put(line)
        except (OSError, ValueError):
            pass
        finally:
            code = self._process.poll()
            if code is None:
                try:
                    code = self._process.wait(timeout=0.2)
                except Exception:
                    code = None
            self._dead = True
            if self._dead_reason == "helper has not started":
                self._dead_reason = "helper process exited" + (
                    f" with status {code}" if code is not None else "")
            self._responses.put(None)

    def _read_stderr(self):
        stream = self._process.stderr
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                text = chunk.replace("\x00", "")
                self._stderr.append(text)
                self._stderr_bytes += len(text)
                while self._stderr_bytes > STDERR_LIMIT and len(self._stderr) > 1:
                    self._stderr_bytes -= len(self._stderr.popleft())
        except (OSError, ValueError):
            pass

    # -- lifecycle -------------------------------------------------------
    def alive(self):
        return not self._closed and not self._dead and self._process.poll() is None

    def dead_reason(self):
        return self._dead_reason

    def close(self):
        if self._closed:
            return
        self._closed = True
        process = self._process
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        for stream in (process.stdout, process.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass

    # -- RPC -------------------------------------------------------------
    def request(self, action, arguments, timeout):
        if not self.alive():
            raise BackendUnavailable("Windows helper is not running; " + self._dead_reason)
        with self._lock:
            if not self.alive():
                raise BackendUnavailable("Windows helper is not running; " + self._dead_reason)
            self._next_id += 1
            identifier = self._next_id
            message = json.dumps(
                {"id": identifier, "action": action, "arguments": arguments},
                ensure_ascii=False, separators=(",", ":")) + "\n"
            try:
                self._process.stdin.write(message)
                self._process.stdin.flush()
            except (OSError, ValueError) as exc:
                raise BackendUnavailable("Cannot write to the Windows helper") from exc
            deadline = time.monotonic() + max(0.01, float(timeout))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BackendError(
                        "Windows helper did not respond before the deadline; "
                        "observe the target before retrying")
                try:
                    raw = self._responses.get(timeout=remaining)
                except queue.Empty:
                    raise BackendError(
                        "Windows helper did not respond before the deadline; "
                        "observe the target before retrying") from None
                if raw is None:
                    raise BackendUnavailable("Windows helper stopped; " + self._dead_reason)
                try:
                    reply = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(reply, dict):
                    continue
                if reply.get("id") != identifier:
                    continue  # late reply from an earlier timed-out request
                if reply.get("ok") is True:
                    result = reply.get("result")
                    if result is None:
                        return {}
                    if not isinstance(result, dict):
                        raise BackendError("Windows helper returned an invalid result")
                    return result
                error = reply.get("error")
                if not isinstance(error, str) or not error:
                    error = "Windows helper reported an unspecified error"
                raise BackendError(error[:2048])


class WindowsBackend(Backend):
    """Harness Device Agent backend for Windows via PowerShell + UI Automation."""

    name = "windows"
    platform = "windows"

    def __init__(self, helper_command=None, helper_path=None,
                 observe_timeout=OBSERVE_TIMEOUT, control_timeout=CONTROL_TIMEOUT):
        self._helper_path = helper_path
        self._helper_command = list(helper_command) if helper_command is not None else None
        self._observe_timeout = observe_timeout
        self._control_timeout = control_timeout
        self._helper = None
        self._helper_lock = threading.Lock()
        self._closed = False

    def _connection(self):
        with self._helper_lock:
            if self._closed:
                raise BackendUnavailable("Windows backend is closed")
            if self._helper is None:
                command = (self._helper_command if self._helper_command is not None
                           else default_helper_command(self._helper_path))
                self._helper = HelperProcess(command)
            elif not self._helper.alive():
                raise BackendUnavailable(
                    "Windows helper is not running; " + self._helper.dead_reason())
            return self._helper

    def _call(self, action, arguments):
        timeout = self._observe_timeout if action in protocol.OBSERVE_ACTIONS else self._control_timeout
        helper = self._connection()
        return helper.request(action, arguments, timeout)

    def close(self):
        with self._helper_lock:
            self._closed = True
            if self._helper is not None:
                self._helper.close()
                self._helper = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    # -- observation -----------------------------------------------------
    def info(self):
        return self._call("info", {})

    def list_apps(self):
        return self._call("list_apps", {})

    def list_windows(self, app=None, pid=None):
        arguments = {}
        if app is not None:
            arguments["app"] = app
        if pid is not None:
            arguments["pid"] = pid
        return self._call("list_windows", arguments)

    def screenshot(self, window_id=None, app=None):
        arguments = {}
        if window_id is not None:
            arguments["window_id"] = window_id
        if app is not None:
            arguments["app"] = app
        return self._call("screenshot", arguments)

    def ui_tree(self, window_id=None, app=None, max_nodes=300, max_depth=8):
        arguments = {"max_nodes": max_nodes, "max_depth": max_depth}
        if window_id is not None:
            arguments["window_id"] = window_id
        if app is not None:
            arguments["app"] = app
        return self._call("ui_tree", arguments)

    # -- control ---------------------------------------------------------
    def click(self, **arguments):
        return self._call("click", dict(arguments))

    def move(self, **arguments):
        return self._call("move", dict(arguments))

    def type_text(self, **arguments):
        return self._call("type", dict(arguments))

    def key(self, **arguments):
        return self._call("key", dict(arguments))

    def scroll(self, **arguments):
        return self._call("scroll", dict(arguments))

    def drag(self, **arguments):
        return self._call("drag", dict(arguments))

    def set_value(self, **arguments):
        return self._call("set_value", dict(arguments))

    def launch_app(self, **arguments):
        return self._call("launch_app", dict(arguments))

    def open_url(self, **arguments):
        return self._call("open_url", dict(arguments))

    def cursor(self, **arguments):
        return self._call("cursor", dict(arguments))
