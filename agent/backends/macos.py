"""macOS backend: persistent Swift helper over line-delimited JSON RPC.

The helper uses Accessibility (AX) for background observation and control and
targeted CoreGraphics events to the target PID when AX has no action. The
agent's own cursor is an overlay panel drawn by the helper; it never moves the
system pointer.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

from .. import protocol
from .base import Backend, BackendError, BackendUnavailable

ROOT = Path(__file__).resolve().parents[2]
HELPER_NAME = "HarnessAgentHelper"
READ_TIMEOUT = 60.0
CONTROL_TIMEOUT = 45.0
MAX_HELPER_LINE = protocol.MAX_RESULT_BYTES + 1_000_000

# Actions exposed by the Swift helper.
_ACTIONS = {
    "info": "info",
    "list_apps": "list_apps",
    "list_windows": "list_windows",
    "screenshot": "screenshot",
    "ui_tree": "ui_tree",
    "click": "click",
    "move": "move",
    "type": "type",
    "key": "key",
    "scroll": "scroll",
    "drag": "drag",
    "set_value": "set_value",
    "launch_app": "launch_app",
    "open_url": "open_url",
    "cursor": "cursor",
    # Internal, client-only permission prompt; never accepted from the hub.
    "request_permissions": "request_permissions",
}


def default_helper_paths(home=None):
    """Candidate helper locations in search order."""
    home = Path(home) if home is not None else Path.home()
    candidates = []
    override = os.environ.get("HARNESS_AGENT_MACOS_HELPER")
    if override:
        candidates.append(Path(override).expanduser())
    candidates.append(home / "Library" / "Application Support" / "HarnessAgent" / "bin" / HELPER_NAME)
    candidates.append(ROOT / ".vendor" / "harness-device-agent" / "macos" / HELPER_NAME)
    return candidates


def resolve_helper_path(home=None, override=None):
    if override is not None:
        path = Path(override).expanduser()
        if not path.is_file() or not os.access(path, os.X_OK):
            raise BackendUnavailable("Configured macOS helper is missing or not executable")
        return path
    for candidate in default_helper_paths(home):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise BackendUnavailable(
        "macOS helper is not installed; run `bin/harness-agent install` to build it"
    )


class MacBackend(Backend):
    """Forward validated actions to the persistent Swift helper process."""

    name = "macos-helper"
    platform = "macos"

    def __init__(self, helper_path=None, *, home=None, start_timeout=10.0):
        self._explicit_helper = helper_path
        self._home = home
        self._start_timeout = start_timeout
        self._process = None
        self._stderr_thread = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._dead_reason = None

    # -- process lifecycle ----------------------------------------------
    def _helper_path(self):
        return resolve_helper_path(self._home, self._explicit_helper)

    def _start(self):
        if self._process is not None and self._process.poll() is None:
            return
        if self._dead_reason is not None:
            raise BackendUnavailable(self._dead_reason)
        path = self._helper_path()
        try:
            self._process = subprocess.Popen(
                [str(path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            raise BackendUnavailable("Cannot start the macOS helper") from exc
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, args=(self._process.stderr,),
            name="harness-macos-helper-stderr", daemon=True
        )
        self._stderr_thread.start()

    @staticmethod
    def _drain_stderr(stream):
        try:
            for _line in stream:
                pass
        except (OSError, ValueError):
            pass

    def _stop(self):
        process = self._process
        self._process = None
        if process is None:
            return
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        for stream in (process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    def close(self):
        with self._lock:
            self._stop()
        self._dead_reason = "macOS helper was closed"

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.close()

    # -- RPC --------------------------------------------------------------
    def _request(self, action, arguments, timeout):
        if action not in _ACTIONS:
            raise BackendError("Unknown macOS backend action")
        if action == "request_permissions":
            validated = {}
        else:
            validated = protocol.validate_action(action, arguments)
        with self._lock:
            self._start()
            process = self._process
            if process is None or process.stdin is None or process.stdout is None:
                raise BackendError("macOS helper is not running")
            self._next_id += 1
            request_id = self._next_id
            message = json.dumps(
                {"id": request_id, "action": _ACTIONS[action], "arguments": validated},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            try:
                process.stdin.write(message + "\n")
                process.stdin.flush()
            except (OSError, ValueError) as exc:
                self._dead_reason = "macOS helper connection was lost"
                self._stop()
                raise BackendError("macOS helper connection was lost") from exc
            lines = queue.Queue(maxsize=1)

            def read_line():
                try:
                    if process.stdout is None:
                        raise ValueError
                    line = process.stdout.readline(MAX_HELPER_LINE)
                    lines.put(line)
                except (OSError, ValueError):
                    lines.put(None)

            reader = threading.Thread(target=read_line, daemon=True)
            reader.start()
            try:
                line = lines.get(timeout=timeout)
            except queue.Empty:
                self._dead_reason = "macOS helper timed out; inspect the target before retrying"
                self._stop()
                raise BackendError("macOS helper timed out; inspect the target before retrying")
            if not line:
                code = process.poll()
                self._stop()
                self._dead_reason = "macOS helper exited unexpectedly"
                raise BackendError(
                    "macOS helper exited unexpectedly" + (f" (status {code})" if code is not None else "")
                )
            if len(line) > MAX_HELPER_LINE or not line.endswith("\n"):
                self._dead_reason = "macOS helper returned an oversized or truncated response"
                self._stop()
                raise BackendError("macOS helper returned an oversized or truncated response")
            try:
                response = json.loads(line)
            except json.JSONDecodeError as exc:
                self._dead_reason = "macOS helper returned invalid JSON"
                self._stop()
                raise BackendError("macOS helper returned invalid JSON") from exc
            if not isinstance(response, dict) or response.get("id") != request_id:
                self._dead_reason = "macOS helper returned an unexpected response"
                self._stop()
                raise BackendError("macOS helper returned an unexpected response")
            if response.get("ok") is True:
                result = response.get("result")
                if result is None:
                    result = {}
                if not isinstance(result, dict):
                    raise BackendError("macOS helper returned an invalid result")
                return result
            error = response.get("error")
            if not isinstance(error, str) or not error:
                error = "macOS helper rejected the operation"
            raise BackendError(error[:512])

    def _call(self, action, arguments):
        timeout = READ_TIMEOUT if action in ("screenshot", "ui_tree") else CONTROL_TIMEOUT
        return self._request(action, arguments, timeout)

    # -- backend interface ------------------------------------------------
    def info(self):
        return self._call("info", {})

    def request_permissions(self):
        """Ask macOS for Accessibility and Screen Recording consent prompts."""
        return self._request("request_permissions", {}, 15.0)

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

    # -- dispatch ---------------------------------------------------------
    def execute(self, action, arguments):
        """Validate once here, then let the base class wrap the receipt."""
        validated = protocol.validate_action(action, arguments)
        if action in protocol.OBSERVE_ACTIONS:
            return self._call(action, validated)
        return super().execute(action, validated)
