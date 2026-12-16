"""Shared wire protocol for the Harness Device Agent and its pairing hub.

The hub, the device client, the MCP bridge and every platform app use these
definitions. Keep this module standard-library only and Python 3.9 compatible.

Pairing (device authorization flow with a four-letter user code):

1. Device: POST /api/agent/register
   {"name": str, "platform": "macos"|"linux"|"windows"|"android"|"ios",
    "version": str}
   -> {"device_code": 64 hex chars, "user_code": "ABCD",
       "verification_url": "https://hub.example/pair", "expires_in": 600,
       "poll_interval": 2}
2. Owner opens verification_url, enters user_code, sees device name/platform,
   confirms or denies.
3. Device: POST /api/agent/token {"device_code": str}
   -> {"status": "pending"}
   -> {"status": "approved", "device_id": "dev_...", "device_token": str}
   -> {"status": "denied"|"expired"} (HTTP 200), 404 for unknown code.

Authenticated agent endpoints (Authorization: Bearer <device_token>):

- GET  /api/agent/poll?wait=25   -> {"command": null} or
       {"command": {"id": str, "action": str, "arguments": {...},
                    "timeout_ms": int, "created_at": float}}
- POST /api/agent/result
       {"id": str, "ok": bool, "result": object|null, "error": str|null}

Hub operator endpoints (header X-Harness-Hub-Token: <admin_token>):

- GET  /api/hub/devices -> {"devices": [device record, ...]}
- POST /api/hub/request {"device_id": str|null, "action": str,
       "arguments": {...}, "timeout_ms": int}
       -> {"ok": bool, "result": object|null, "error": str|null,
           "device_id": str, "command_id": str}
- POST /api/hub/revoke {"device_id": str} -> {"revoked": bool}

The admin token is created by the hub in its private state directory and is
read by the MCP bridge. Device tokens are stored only as SHA-256 hashes.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import time

SCHEMA_VERSION = 1
PLATFORMS = ("macos", "linux", "windows", "android", "ios")
USER_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # 24 letters, no I/L/O/U ambiguity
USER_CODE_LENGTH = 4
CODE_TTL_SECONDS = 600
POLL_INTERVAL_SECONDS = 2
MAX_WAIT_SECONDS = 25
MAX_COMMAND_TIMEOUT_MS = 120000
DEFAULT_COMMAND_TIMEOUT_MS = 30000
MAX_REQUEST_BYTES = 1_000_000
MAX_RESULT_BYTES = 12_000_000
MAX_SCREENSHOT_BYTES = 6_000_000
MAX_TEXT = 4096
MAX_VALUE = 10000
MAX_NAME = 64
MAX_VERSION = 32
MAX_NODES = 600
MAX_DEPTH = 16

HUB_DEVICES_PATH = "/api/hub/devices"
HUB_REQUEST_PATH = "/api/hub/request"
HUB_REVOKE_PATH = "/api/hub/revoke"
AGENT_REGISTER_PATH = "/api/agent/register"
AGENT_TOKEN_PATH = "/api/agent/token"
AGENT_POLL_PATH = "/api/agent/poll"
AGENT_RESULT_PATH = "/api/agent/result"
PAIR_PATH = "/pair"
PAIR_DECISION_PATH = "/pair/decision"
ADMIN_HEADER = "X-Harness-Hub-Token"
TOKEN_PREFIX = "hda_"
DEVICE_ID_PREFIX = "dev_"

DEVICE_CODE_RE = re.compile(r"[0-9a-f]{64}")
DEVICE_ID_RE = re.compile(r"dev_[0-9a-f]{16}")
DEVICE_TOKEN_RE = re.compile(r"hda_[A-Za-z0-9_-]{32,128}")
REF_RE = re.compile(r"w[0-9]{1,6}(?:/[0-9]{1,4}){0,16}")
APP_NAME_RE = re.compile(r"[^\x00-\x1f\x7f]{1,128}")

OBSERVE_ACTIONS = (
    "info", "list_apps", "list_windows", "screenshot", "ui_tree",
)
CONTROL_ACTIONS = (
    "click", "move", "type", "key", "scroll", "drag", "set_value",
    "launch_app", "open_url", "cursor",
)
ACTIONS = OBSERVE_ACTIONS + CONTROL_ACTIONS
READ_ACTIONS = frozenset(OBSERVE_ACTIONS)
CONTROL_ACTIONS_SET = frozenset(CONTROL_ACTIONS)


class ProtocolError(ValueError):
    """A request or result violated the bounded device protocol."""


def _fail(message):
    raise ProtocolError(message)


def _is_int(value):
    return type(value) is int


def _string(value, field, maximum, *, allow_empty=False, pattern=None):
    if not isinstance(value, str):
        _fail(f"{field} must be a string")
    if not allow_empty and not value:
        _fail(f"{field} must not be empty")
    if len(value) > maximum:
        _fail(f"{field} exceeds {maximum} characters")
    if "\x00" in value or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        _fail(f"{field} contains invalid characters")
    if pattern is not None and not pattern.fullmatch(value):
        _fail(f"{field} has an invalid format")
    return value


def _integer(value, field, minimum, maximum):
    if not _is_int(value):
        _fail(f"{field} must be an integer")
    if not minimum <= value <= maximum:
        _fail(f"{field} must be between {minimum} and {maximum}")
    return value


def _boolean(value, field):
    if type(value) is not bool:
        _fail(f"{field} must be a boolean")
    return value


def _point(value, field, *, max_coordinate=32768):
    if (not isinstance(value, list) or len(value) != 2
            or not all(_is_int(item) and 0 <= item <= max_coordinate for item in value)):
        _fail(f"{field} must be two coordinates [x, y] within the display bounds")
    return list(value)


def _target_window(arguments, required=False):
    has_window = "window_id" in arguments
    has_app = "app" in arguments
    if has_window and has_app:
        _fail("Specify window_id or app, not both")
    if required and not (has_window or has_app):
        _fail("window_id or app is required")
    if has_window:
        _integer(arguments["window_id"], "window_id", 1, 2_147_483_647)
    if has_app:
        _string(arguments["app"], "app", 128, pattern=APP_NAME_RE)


def _allow(arguments, keys):
    if not isinstance(arguments, dict):
        _fail("arguments must be an object")
    unknown = set(arguments) - set(keys)
    if unknown:
        _fail("Unknown argument field(s): " + ", ".join(sorted(unknown)))


def _require(arguments, keys):
    missing = [key for key in keys if key not in arguments]
    if missing:
        _fail("Missing argument field(s): " + ", ".join(sorted(missing)))


def _spec_info(arguments):
    _allow(arguments, ())


def _spec_list_apps(arguments):
    _allow(arguments, ())


def _spec_list_windows(arguments):
    _allow(arguments, ("app", "pid"))
    if "app" in arguments:
        _string(arguments["app"], "app", 128, pattern=APP_NAME_RE)
    if "pid" in arguments:
        _integer(arguments["pid"], "pid", 1, 2_147_483_647)


def _spec_screenshot(arguments):
    _allow(arguments, ("window_id", "app"))
    _target_window(arguments)


def _spec_ui_tree(arguments):
    _allow(arguments, ("window_id", "app", "max_nodes", "max_depth"))
    _target_window(arguments)
    if "max_nodes" in arguments:
        _integer(arguments["max_nodes"], "max_nodes", 1, MAX_NODES)
    if "max_depth" in arguments:
        _integer(arguments["max_depth"], "max_depth", 0, MAX_DEPTH)


def _spec_click(arguments):
    _allow(arguments, ("x", "y", "window_id", "app", "ref", "button", "count",
                       "activate"))
    _target_window(arguments)
    if "ref" in arguments:
        if "x" in arguments or "y" in arguments:
            _fail("Specify ref or x/y coordinates, not both")
        _string(arguments["ref"], "ref", 128, pattern=REF_RE)
        if not REF_RE.fullmatch(arguments["ref"]):
            _fail("ref has an invalid format")
    else:
        _require(arguments, ("x", "y"))
        _integer(arguments["x"], "x", 0, 32768)
        _integer(arguments["y"], "y", 0, 32768)
    if "button" in arguments and arguments["button"] not in ("left", "right", "middle"):
        _fail("button must be left, right or middle")
    if "count" in arguments:
        _integer(arguments["count"], "count", 1, 3)
    if "activate" in arguments:
        _boolean(arguments["activate"], "activate")


def _spec_move(arguments):
    _allow(arguments, ("x", "y", "window_id", "app"))
    _require(arguments, ("x", "y"))
    _integer(arguments["x"], "x", 0, 32768)
    _integer(arguments["y"], "y", 0, 32768)
    _target_window(arguments)


def _spec_type(arguments):
    _allow(arguments, ("text", "window_id", "app", "ref", "replace"))
    _require(arguments, ("text",))
    _string(arguments["text"], "text", MAX_TEXT, allow_empty=True)
    _target_window(arguments)
    if "ref" in arguments:
        _string(arguments["ref"], "ref", 128, pattern=REF_RE)
        if not REF_RE.fullmatch(arguments["ref"]):
            _fail("ref has an invalid format")
    if "replace" in arguments:
        _boolean(arguments["replace"], "replace")


def _spec_key(arguments):
    _allow(arguments, ("keys", "window_id", "app"))
    _require(arguments, ("keys",))
    _string(arguments["keys"], "keys", 128)
    _target_window(arguments)


def _spec_scroll(arguments):
    _allow(arguments, ("x", "y", "window_id", "app", "delta_x", "delta_y"))
    _require(arguments, ("x", "y"))
    _integer(arguments["x"], "x", 0, 32768)
    _integer(arguments["y"], "y", 0, 32768)
    _target_window(arguments)
    dx = arguments.get("delta_x", 0)
    dy = arguments.get("delta_y", 0)
    _integer(dx, "delta_x", -5000, 5000)
    _integer(dy, "delta_y", -5000, 5000)
    if dx == 0 and dy == 0:
        _fail("delta_x or delta_y must be nonzero")


def _spec_drag(arguments):
    _allow(arguments, ("from", "to", "window_id", "app", "duration_ms"))
    _require(arguments, ("from", "to"))
    _point(arguments["from"], "from")
    _point(arguments["to"], "to")
    _target_window(arguments)
    if "duration_ms" in arguments:
        _integer(arguments["duration_ms"], "duration_ms", 100, 5000)


def _spec_set_value(arguments):
    _allow(arguments, ("ref", "value", "window_id", "app"))
    _require(arguments, ("ref", "value"))
    _string(arguments["ref"], "ref", 128, pattern=REF_RE)
    if not REF_RE.fullmatch(arguments["ref"]):
        _fail("ref has an invalid format")
    _string(arguments["value"], "value", MAX_VALUE, allow_empty=True)
    _target_window(arguments)


def _spec_launch_app(arguments):
    _allow(arguments, ("target",))
    _require(arguments, ("target",))
    _string(arguments["target"], "target", 512, pattern=re.compile(r"[^\x00-\x1f\x7f]+"))


def _spec_open_url(arguments):
    _allow(arguments, ("url", "app"))
    _require(arguments, ("url",))
    url = _string(arguments["url"], "url", 4096)
    if not (url.startswith("https://") or url.startswith("http://")) or any(
            ord(c) < 33 for c in url):
        _fail("url must be an explicit http:// or https:// URL without control characters")
    if "app" in arguments:
        _string(arguments["app"], "app", 128, pattern=APP_NAME_RE)


def _spec_cursor(arguments):
    _allow(arguments, ("visible",))
    _require(arguments, ("visible",))
    _boolean(arguments["visible"], "visible")


SPECS = {
    "info": _spec_info,
    "list_apps": _spec_list_apps,
    "list_windows": _spec_list_windows,
    "screenshot": _spec_screenshot,
    "ui_tree": _spec_ui_tree,
    "click": _spec_click,
    "move": _spec_move,
    "type": _spec_type,
    "key": _spec_key,
    "scroll": _spec_scroll,
    "drag": _spec_drag,
    "set_value": _spec_set_value,
    "launch_app": _spec_launch_app,
    "open_url": _spec_open_url,
    "cursor": _spec_cursor,
}


def validate_action(action, arguments):
    """Return a bounded copy of validated arguments, or raise ProtocolError."""
    if not isinstance(action, str) or action not in SPECS:
        _fail("Unknown device action")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        _fail("arguments must be an object")
    SPECS[action](arguments)
    return dict(arguments)


def validate_register(body):
    _allow(body, ("name", "platform", "version"))
    _require(body, ("name", "platform", "version"))
    _string(body["name"], "name", MAX_NAME)
    name = body["name"].strip()
    if not name or len(name) > MAX_NAME:
        _fail("name must be 1..64 visible characters")
    if body["platform"] not in PLATFORMS:
        _fail("platform must be one of: " + ", ".join(PLATFORMS))
    _string(body["version"], "version", MAX_VERSION)
    return {"name": name, "platform": body["platform"], "version": body["version"]}


def validate_result(body):
    _allow(body, ("id", "ok", "result", "error"))
    _require(body, ("id", "ok"))
    _string(body["id"], "id", 64)
    _boolean(body["ok"], "ok")
    result = body.get("result")
    error = body.get("error")
    if body["ok"]:
        if error is not None:
            _fail("error must be null for a successful result")
        if result is not None and not isinstance(result, dict):
            _fail("result must be an object or null")
    else:
        if result is not None:
            _fail("result must be null for a failed result")
        _string(error, "error", 2048)
    return {"id": body["id"], "ok": body["ok"], "result": result, "error": error}


def validate_command_timeout(value):
    if value is None:
        return DEFAULT_COMMAND_TIMEOUT_MS
    return _integer(value, "timeout_ms", 100, MAX_COMMAND_TIMEOUT_MS)


def generate_user_code():
    return "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))


def normalize_user_code(value):
    """Accept lowercase, spaces or dashes; return the canonical code or None."""
    if not isinstance(value, str):
        return None
    cleaned = "".join(value.upper().split()).replace("-", "")
    if len(cleaned) != USER_CODE_LENGTH or any(c not in USER_CODE_ALPHABET for c in cleaned):
        return None
    return cleaned


def generate_device_code():
    return secrets.token_hex(32)


def generate_device_token():
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def generate_device_id():
    return DEVICE_ID_PREFIX + secrets.token_hex(8)


def generate_admin_token():
    return "hha_" + secrets.token_urlsafe(32)


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equal(left, right):
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def action_is_read_only(action):
    return action in READ_ACTIONS


def control_receipt(**extra):
    """Standard receipt for an action that may have changed device state."""
    receipt = {
        "dispatch_state": "dispatched",
        "outcome_verified": False,
        "requires_fresh_observation": True,
    }
    receipt.update(extra)
    return receipt


def encode_result_bytes(result):
    """Validate the serialized JSON result stays within the wire bound."""
    import json
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_RESULT_BYTES:
        _fail("Result exceeds the wire size limit")
    return raw


def now():
    return time.time()
