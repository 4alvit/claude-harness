"""Common backend contract and bounded action dispatch.

A backend receives validated protocol arguments and returns a JSON-serializable
result object. Mutating actions must return the standard dispatch receipt;
a successful receipt proves dispatch only, not that the application reached the
intended state. The agent never retries a dispatched action automatically.
"""
from __future__ import annotations

from .. import protocol


class BackendError(Exception):
    """A bounded, safe-to-report backend failure."""


class BackendUnavailable(BackendError):
    """The platform backend or a required permission is unavailable."""


class Backend:
    """Base class. Subclasses implement each primitive method."""

    name = "base"
    platform = "unknown"

    # -- observation -----------------------------------------------------
    def info(self):
        raise NotImplementedError

    def list_apps(self):
        raise NotImplementedError

    def list_windows(self, app=None, pid=None):
        raise NotImplementedError

    def screenshot(self, window_id=None, app=None):
        raise NotImplementedError

    def ui_tree(self, window_id=None, app=None, max_nodes=300, max_depth=8):
        raise NotImplementedError

    # -- control ---------------------------------------------------------
    def click(self, **arguments):
        raise NotImplementedError

    def move(self, **arguments):
        raise NotImplementedError

    def type_text(self, **arguments):
        raise NotImplementedError

    def key(self, **arguments):
        raise NotImplementedError

    def scroll(self, **arguments):
        raise NotImplementedError

    def drag(self, **arguments):
        raise NotImplementedError

    def set_value(self, **arguments):
        raise NotImplementedError

    def launch_app(self, **arguments):
        raise NotImplementedError

    def open_url(self, **arguments):
        raise NotImplementedError

    def cursor(self, **arguments):
        raise NotImplementedError

    # -- dispatch --------------------------------------------------------
    def execute(self, action, arguments):
        """Validate and dispatch one action; return a result dict."""
        validated = protocol.validate_action(action, arguments)
        handlers = {
            "info": lambda a: self.info(),
            "list_apps": lambda a: self.list_apps(),
            "list_windows": lambda a: self.list_windows(**a),
            "screenshot": lambda a: self.screenshot(**a),
            "ui_tree": lambda a: self.ui_tree(**a),
            "click": lambda a: self.click(**a),
            "move": lambda a: self.move(**a),
            "type": lambda a: self.type_text(**a),
            "key": lambda a: self.key(**a),
            "scroll": lambda a: self.scroll(**a),
            "drag": lambda a: self.drag(**a),
            "set_value": lambda a: self.set_value(**a),
            "launch_app": lambda a: self.launch_app(**a),
            "open_url": lambda a: self.open_url(**a),
            "cursor": lambda a: self.cursor(**a),
        }
        try:
            value = handlers[action](validated)
        except BackendError:
            raise
        except Exception as exc:  # never leak untrusted payloads or paths
            raise BackendError("Backend operation failed") from exc
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise BackendError("Backend returned an invalid result")
        if action in protocol.CONTROL_ACTIONS_SET:
            receipt = protocol.control_receipt()
            receipt.update(value)
            # A backend may mark dispatch as unknown/not_dispatched; never
            # upgrade such a state back to dispatched.
            if value.get("dispatch_state") in ("not_dispatched", "unknown"):
                receipt["dispatch_state"] = value["dispatch_state"]
            else:
                receipt["dispatch_state"] = "dispatched"
            return receipt
        return value


class FakeBackend(Backend):
    """Deterministic in-memory backend for unit tests and local protocol checks."""

    name = "fake"
    platform = "fake"

    def __init__(self):
        self.calls = []
        self.cursor_visible = False
        self.cursor_position = (0, 0)
        self.windows = [
            {"window_id": 101, "app": "Demo", "pid": 4242, "title": "Demo Window",
             "x": 100, "y": 80, "width": 800, "height": 600, "on_screen": True},
        ]
        self.apps = [{"name": "Demo", "pid": 4242, "active": False}]

    def info(self):
        return {
            "platform": self.platform, "backend": self.name,
            "display": {"width": 1440, "height": 900, "scale": 2},
            "permissions": {"accessibility": True, "screen_recording": True,
                            "overlay": True},
            "capabilities": {"background_input": True, "virtual_cursor": True,
                             "ui_tree": True, "screenshot": True},
            "virtual_cursor": self.cursor_visible,
        }

    def list_apps(self):
        return {"apps": list(self.apps)}

    def list_windows(self, app=None, pid=None):
        rows = [row for row in self.windows
                if (app is None or row["app"] == app) and (pid is None or row["pid"] == pid)]
        return {"windows": [dict(row) for row in rows]}

    def screenshot(self, window_id=None, app=None):
        self.calls.append(("screenshot", {"window_id": window_id, "app": app}))
        # 1x1 transparent PNG; real backends return a bounded window capture.
        return {
            "png_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=",
            "width": 1, "height": 1, "window_id": window_id, "coordinate_space": "window_pixels",
            "untrusted_content": True,
        }

    def ui_tree(self, window_id=None, app=None, max_nodes=300, max_depth=8):
        self.calls.append(("ui_tree", {"window_id": window_id, "app": app,
                                       "max_nodes": max_nodes, "max_depth": max_depth}))
        return {
            "window_id": window_id or 101, "app": app or "Demo", "pid": 4242,
            "untrusted_content": True, "truncated": False,
            "nodes": [
                {"ref": "w101", "role": "AXWindow", "subrole": "AXStandardWindow",
                 "title": "Demo Window", "value": None, "enabled": True, "focused": False,
                 "bounds": {"x": 100, "y": 80, "width": 800, "height": 600},
                 "actions": []},
                {"ref": "w101/0", "parent_ref": "w101", "role": "AXButton", "title": "OK",
                 "value": None, "enabled": True, "focused": False,
                 "bounds": {"x": 120, "y": 110, "width": 60, "height": 24},
                 "actions": ["AXPress"]},
            ],
        }

    def click(self, **arguments):
        self.calls.append(("click", dict(arguments)))
        return {}

    def move(self, **arguments):
        self.calls.append(("move", dict(arguments)))
        self.cursor_position = (arguments["x"], arguments["y"])
        self.cursor_visible = True
        return {"cursor": {"x": arguments["x"], "y": arguments["y"], "visible": True}}

    def type_text(self, **arguments):
        self.calls.append(("type", dict(arguments)))
        return {}

    def key(self, **arguments):
        self.calls.append(("key", dict(arguments)))
        return {}

    def scroll(self, **arguments):
        self.calls.append(("scroll", dict(arguments)))
        return {}

    def drag(self, **arguments):
        self.calls.append(("drag", dict(arguments)))
        return {}

    def set_value(self, **arguments):
        self.calls.append(("set_value", dict(arguments)))
        return {}

    def launch_app(self, **arguments):
        self.calls.append(("launch_app", dict(arguments)))
        return {}

    def open_url(self, **arguments):
        self.calls.append(("open_url", dict(arguments)))
        return {}

    def cursor(self, **arguments):
        self.calls.append(("cursor", dict(arguments)))
        self.cursor_visible = arguments["visible"]
        return {"cursor": {"visible": self.cursor_visible}}
