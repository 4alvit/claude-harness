"""Pairing hub and command router for the Harness Device Agent.

Standard-library only. Runs on Python 3.9+. See agent/protocol.py for the wire
contract. The hub keeps its admin token and hashed device tokens in a private
state directory; raw device tokens are returned exactly once after approval.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import pair_page
from . import protocol

PENDING_GRACE_SECONDS = 300
ONLINE_WINDOW_SECONDS = 20
RATE_WINDOW_SECONDS = 60
REGISTER_LIMIT = 10
PAIR_FAIL_LIMIT = 10
MAX_PENDING = 64
MAX_QUEUE = 64
MAX_FORM_BYTES = 16 * 1024
HASH_RE = re.compile(r"[0-9a-f]{64}")


class HubError(Exception):
    """Base class for bounded hub errors."""


class ApiError(HubError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class HubAuthError(HubError):
    def __init__(self, message="Unauthorized"):
        super().__init__(message)
        self.message = message


class HubRateLimit(ApiError):
    def __init__(self, message):
        super().__init__(429, message)


class HubClosed(HubError):
    pass


class Command:
    __slots__ = ("id", "device_id", "action", "arguments", "timeout_ms",
                 "created_at", "delivered", "event", "ok", "result", "error")

    def __init__(self, command_id, device_id, action, arguments, timeout_ms, created_at):
        self.id = command_id
        self.device_id = device_id
        self.action = action
        self.arguments = arguments
        self.timeout_ms = timeout_ms
        self.created_at = created_at
        self.delivered = False
        self.event = threading.Event()
        self.ok = False
        self.result = None
        self.error = None

    def public(self):
        return {
            "id": self.id,
            "action": self.action,
            "arguments": self.arguments,
            "timeout_ms": self.timeout_ms,
            "created_at": self.created_at,
        }


def _is_number(value):
    return (type(value) in (int, float)) and math.isfinite(value)


def _validate_public_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValueError("Public URL must be a bounded string")
    if any(ord(c) < 33 for c in value) or any(c.isspace() for c in value):
        raise ValueError("Public URL must not contain whitespace or control characters")
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Public URL must use http:// or https:// with a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Public URL must not contain credentials")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Public URL must be an origin without path, query or fragment")
    try:
        parsed.port
    except ValueError:
        raise ValueError("Public URL has an invalid port") from None
    return parsed.scheme + "://" + parsed.netloc


def _ensure_private_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("State directory must not be a symlink")
    if path.exists():
        info = path.lstat()
        if not path.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("State directory must be owned by this user with private permissions")
    else:
        path.mkdir(parents=True, mode=0o700, exist_ok=False)
        os.chmod(path, 0o700)
    return path


def _read_private(path, limit):
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("State file must be a regular file")
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("State file must be owned by this user with private permissions")
        if info.st_size > limit:
            raise ValueError("State file exceeds its size limit")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("State file exceeds its size limit")
        return data
    finally:
        os.close(fd)


def _atomic_write(path, data):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("State file must not be a symlink")
    temporary = path.with_name(path.name + "." + secrets.token_hex(6) + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def strict_json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise protocol.ProtocolError("Duplicate JSON field")
            result[key] = value
        return result

    def constant(_value):
        raise protocol.ProtocolError("Non-finite JSON number")

    try:
        return json.loads(data, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError):
        raise protocol.ProtocolError("Invalid JSON body") from None


def read_state_file(state_dir):
    """Read state.json without creating or modifying anything."""
    state_dir = Path(state_dir)
    raw = _read_private(state_dir / "state.json", 16 * 1024)
    if raw is None:
        raise ValueError("Hub state file does not exist")
    value = strict_json(raw)
    if (not isinstance(value, dict) or set(value) != {"schema_version", "admin_token", "url"}
            or value.get("schema_version") != 1
            or not isinstance(value.get("admin_token"), str)
            or not isinstance(value.get("url"), str)):
        raise ValueError("Invalid hub state file")
    _validate_public_url(value["url"])
    return value


def read_devices_file(state_dir):
    """Read devices.json without token hashes and without modifying anything."""
    raw = _read_private(Path(state_dir) / "devices.json", 4 * 1024 * 1024)
    if raw is None:
        return []
    value = strict_json(raw)
    if (not isinstance(value, dict) or set(value) != {"schema_version", "devices"}
            or value.get("schema_version") != 1 or not isinstance(value.get("devices"), list)):
        raise ValueError("Invalid devices state file")
    records = []
    for record in value["devices"]:
        if not isinstance(record, dict) or set(record) != {
                "id", "name", "platform", "version", "created_at", "last_seen", "token_hash"}:
            raise ValueError("Invalid device record")
        records.append({key: record[key] for key in
                        ("id", "name", "platform", "version", "created_at", "last_seen")})
    return records


def _validate_device_record(record):
    if not isinstance(record, dict) or set(record) != {
            "id", "name", "platform", "version", "created_at", "last_seen", "token_hash"}:
        raise ValueError("Invalid device record")
    if not isinstance(record["id"], str) or not protocol.DEVICE_ID_RE.fullmatch(record["id"]):
        raise ValueError("Invalid device id")
    if (not isinstance(record["name"], str) or not 1 <= len(record["name"]) <= protocol.MAX_NAME
            or any(ord(c) < 32 or ord(c) == 127 for c in record["name"])):
        raise ValueError("Invalid device name")
    if record["platform"] not in protocol.PLATFORMS:
        raise ValueError("Invalid device platform")
    if (not isinstance(record["version"], str) or not 1 <= len(record["version"]) <= protocol.MAX_VERSION
            or any(ord(c) < 32 or ord(c) == 127 for c in record["version"])):
        raise ValueError("Invalid device version")
    if not _is_number(record["created_at"]) or record["created_at"] < 0:
        raise ValueError("Invalid device creation time")
    if record["last_seen"] is not None and (not _is_number(record["last_seen"]) or record["last_seen"] < 0):
        raise ValueError("Invalid device last_seen")
    if not isinstance(record["token_hash"], str) or not HASH_RE.fullmatch(record["token_hash"]):
        raise ValueError("Invalid token hash")
    return record


class Hub:
    def __init__(self, state_dir, *, public_url=None, clock=time.time):
        self.state_dir = _ensure_private_dir(state_dir)
        self.clock = clock
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.pending = {}       # device_code -> pending dict
        self.codes = {}         # user_code -> device_code
        self.used_codes = {}    # user_code -> {"status", "expires_at"}
        self.devices = {}       # device_id -> record
        self.token_index = {}   # token_hash -> device_id
        self.queues = {}        # device_id -> deque[Command]
        self.requests = {}      # command_id -> Command
        self.active_polls = {}  # device_id -> count
        self.rates = {}         # key -> [timestamps]
        self.closed = False
        self.public_url_override = None
        if public_url is not None:
            self.public_url = _validate_public_url(public_url)
            self.public_url_override = self.public_url
        else:
            self.public_url = "http://127.0.0.1:18789"
        with self.condition:
            self._load_locked()
            self._write_state_locked()

    # -- private state ---------------------------------------------------
    def _load_locked(self):
        state_raw = _read_private(self.state_dir / "state.json", 16 * 1024)
        if state_raw is None:
            self.admin_token = protocol.generate_admin_token()
        else:
            state = strict_json(state_raw)
            if (not isinstance(state, dict) or set(state) != {"schema_version", "admin_token", "url"}
                    or state.get("schema_version") != 1
                    or not isinstance(state.get("admin_token"), str)
                    or not state["admin_token"].startswith("hha_")
                    or len(state["admin_token"]) < 32
                    or not isinstance(state.get("url"), str)):
                raise ValueError("Invalid hub state file")
            existing_url = _validate_public_url(state["url"])
            if self.public_url_override is None:
                self.public_url = existing_url
            self.admin_token = state["admin_token"]
        devices_raw = _read_private(self.state_dir / "devices.json", 4 * 1024 * 1024)
        if devices_raw is not None:
            value = strict_json(devices_raw)
            if (not isinstance(value, dict) or set(value) != {"schema_version", "devices"}
                    or value.get("schema_version") != 1 or not isinstance(value.get("devices"), list)):
                raise ValueError("Invalid devices state file")
            for record in value["devices"]:
                _validate_device_record(record)
                if record["id"] in self.devices or record["token_hash"] in self.token_index:
                    raise ValueError("Duplicate device identity in state file")
                self.devices[record["id"]] = record
                self.token_index[record["token_hash"]] = record["id"]
        self._write_devices_locked()

    def _write_state_locked(self):
        payload = {"schema_version": 1, "admin_token": self.admin_token, "url": self.public_url}
        _atomic_write(self.state_dir / "state.json",
                      (json.dumps(payload, indent=2) + "\n").encode("utf-8"))

    def _write_devices_locked(self):
        records = []
        for device_id in sorted(self.devices, key=lambda key: (self.devices[key]["created_at"], key)):
            record = self.devices[device_id]
            records.append({key: record[key] for key in (
                "id", "name", "platform", "version", "created_at", "last_seen", "token_hash")})
        payload = {"schema_version": 1, "devices": records}
        _atomic_write(self.state_dir / "devices.json",
                      (json.dumps(payload, indent=2) + "\n").encode("utf-8"))

    def set_url(self, url):
        value = _validate_public_url(url)
        with self.condition:
            self.public_url_override = None
            if value != self.public_url:
                self.public_url = value
                self._write_state_locked()

    # -- helpers (lock held) ---------------------------------------------
    def _prune_rate_locked(self, key, now):
        bucket = [stamp for stamp in self.rates.get(key, []) if now - stamp < RATE_WINDOW_SECONDS]
        if bucket:
            self.rates[key] = bucket
        else:
            self.rates.pop(key, None)
        return bucket

    def _mark_expired_locked(self, pending):
        pending["status"] = "expired"
        self.codes.pop(pending["user_code"], None)
        self.used_codes[pending["user_code"]] = {
            "status": "expired", "expires_at": pending["expires_at"]}

    def _cleanup_locked(self):
        now = self.clock()
        for device_code, pending in list(self.pending.items()):
            if pending["status"] == "pending" and now >= pending["expires_at"]:
                self._mark_expired_locked(pending)
            if pending["status"] != "pending" and now > pending["expires_at"] + PENDING_GRACE_SECONDS:
                del self.pending[device_code]
                self.codes.pop(pending["user_code"], None)
        for code, entry in list(self.used_codes.items()):
            if now > entry["expires_at"] + PENDING_GRACE_SECONDS:
                del self.used_codes[code]
        if len(self.rates) > 256:
            for key in list(self.rates):
                self._prune_rate_locked(key, now)

    def _is_online_locked(self, device_id):
        if self.active_polls.get(device_id, 0) > 0:
            return True
        record = self.devices.get(device_id)
        if not record or record["last_seen"] is None:
            return False
        return (self.clock() - record["last_seen"]) <= ONLINE_WINDOW_SECONDS

    def _safe_pending(self, pending):
        return {key: pending[key] for key in ("name", "platform", "version", "user_code")}

    def _new_device_id_locked(self):
        while True:
            candidate = protocol.generate_device_id()
            if candidate not in self.devices and all(
                    item["device_id"] != candidate for item in self.pending.values()):
                return candidate

    # -- pairing ---------------------------------------------------------
    def register(self, body, client_ip):
        fields = protocol.validate_register(body)
        with self.condition:
            self._cleanup_locked()
            now = self.clock()
            rate_key = "register:" + client_ip
            bucket = self._prune_rate_locked(rate_key, now)
            if len(bucket) >= REGISTER_LIMIT:
                raise HubRateLimit("Too many pairing requests from this address; wait a minute")
            pending_count = sum(1 for item in self.pending.values() if item["status"] == "pending")
            if pending_count >= MAX_PENDING:
                raise HubRateLimit("Too many pending pairing requests; try again later")
            for _ in range(100):
                user_code = protocol.generate_user_code()
                if user_code not in self.codes:
                    break
            else:
                raise ApiError(503, "No pairing code is available; try again")
            device_code = protocol.generate_device_code()
            while device_code in self.pending:
                device_code = protocol.generate_device_code()
            pending = {
                "device_code": device_code,
                "user_code": user_code,
                "name": fields["name"],
                "platform": fields["platform"],
                "version": fields["version"],
                "created_at": now,
                "expires_at": now + protocol.CODE_TTL_SECONDS,
                "status": "pending",
                "device_id": self._new_device_id_locked(),
                "client_ip": client_ip,
                "token_hash": None,
                "_token": None,
            }
            self.pending[device_code] = pending
            self.codes[user_code] = device_code
            bucket.append(now)
            self.rates[rate_key] = bucket
            return {
                "device_code": device_code,
                "user_code": user_code,
                "verification_url": self.public_url + protocol.PAIR_PATH,
                "expires_in": protocol.CODE_TTL_SECONDS,
                "poll_interval": protocol.POLL_INTERVAL_SECONDS,
            }

    def pair_lookup(self, raw_code, client_ip):
        with self.condition:
            self._cleanup_locked()
            now = self.clock()
            rate_key = "pair_fail:" + client_ip
            failures = self._prune_rate_locked(rate_key, now)
            if len(failures) >= PAIR_FAIL_LIMIT:
                raise HubRateLimit("Too many incorrect pairing codes; wait a minute")
            code = protocol.normalize_user_code(raw_code)
            device_code = self.codes.get(code) if code else None
            pending = self.pending.get(device_code) if device_code else None
            if pending is None or pending["status"] != "pending" or now >= pending["expires_at"]:
                if pending is not None and pending["status"] == "pending" and now >= pending["expires_at"]:
                    self._mark_expired_locked(pending)
                failures.append(now)
                self.rates[rate_key] = failures
                return None
            return self._safe_pending(pending)

    def pair_decide(self, raw_code, decision, client_ip):
        if decision not in ("approve", "deny"):
            raise ApiError(400, "Choose approve or deny")
        with self.condition:
            self._cleanup_locked()
            now = self.clock()
            rate_key = "pair_fail:" + client_ip
            failures = self._prune_rate_locked(rate_key, now)
            if len(failures) >= PAIR_FAIL_LIMIT:
                raise HubRateLimit("Too many incorrect pairing codes; wait a minute")
            code = protocol.normalize_user_code(raw_code)
            device_code = self.codes.get(code) if code else None
            pending = self.pending.get(device_code) if device_code else None
            if pending is None:
                used = self.used_codes.get(code) if code else None
                if used is not None:
                    if used["status"] == "expired":
                        raise ApiError(410, "This pairing code has expired; start pairing again")
                    raise ApiError(410, "This pairing code was already used")
                failures.append(now)
                self.rates[rate_key] = failures
                raise ApiError(404, "Unknown pairing code")
            if pending["status"] != "pending":
                status = pending["status"]
                if status == "expired":
                    raise ApiError(410, "This pairing code has expired; start pairing again")
                raise ApiError(410, "This pairing code was already used")
            if now >= pending["expires_at"]:
                self._mark_expired_locked(pending)
                raise ApiError(410, "This pairing code has expired; start pairing again")
            if decision == "deny":
                pending["status"] = "denied"
                self.codes.pop(code, None)
                self.used_codes[code] = {
                    "status": "denied", "expires_at": pending["expires_at"]}
                return False
            token = protocol.generate_device_token()
            token_hash = protocol.hash_token(token)
            record = {
                "id": pending["device_id"],
                "name": pending["name"],
                "platform": pending["platform"],
                "version": pending["version"],
                "created_at": now,
                "last_seen": None,
                "token_hash": token_hash,
            }
            if record["id"] in self.devices or token_hash in self.token_index:
                raise ApiError(409, "Device identity conflict; start pairing again")
            self.devices[record["id"]] = record
            self.token_index[token_hash] = record["id"]
            try:
                self._write_devices_locked()
            except Exception:
                del self.devices[record["id"]]
                self.token_index.pop(token_hash, None)
                raise
            pending["status"] = "approved"
            pending["token_hash"] = token_hash
            pending["_token"] = token
            self.codes.pop(code, None)
            self.used_codes[code] = {
                "status": "approved", "expires_at": pending["expires_at"]}
            self.queues.setdefault(record["id"], collections.deque())
            self.condition.notify_all()
            return True

    def token(self, body):
        if not isinstance(body, dict) or set(body) != {"device_code"}:
            raise ApiError(400, "Request must contain exactly device_code")
        device_code = body["device_code"]
        if not isinstance(device_code, str) or not protocol.DEVICE_CODE_RE.fullmatch(device_code):
            raise ApiError(400, "Invalid device_code")
        with self.condition:
            self._cleanup_locked()
            pending = self.pending.get(device_code)
            if pending is None:
                return 404, {"status": "unknown"}
            status = pending["status"]
            if status == "pending":
                if self.clock() >= pending["expires_at"]:
                    self._mark_expired_locked(pending)
                    return 200, {"status": "expired"}
                return 200, {"status": "pending"}
            if status == "approved":
                token = pending.get("_token")
                if not isinstance(token, str):
                    raise ApiError(500, "Approved device token is unavailable")
                pending["_token"] = None
                pending["status"] = "issued"
                return 200, {"status": "approved", "device_id": pending["device_id"],
                             "device_token": token}
            if status == "issued":
                return 410, {"status": "already_issued"}
            if status == "denied":
                return 200, {"status": "denied"}
            if status == "expired":
                return 200, {"status": "expired"}
            raise ApiError(500, "Unknown pairing state")

    # -- device auth -----------------------------------------------------
    def authenticate_device(self, token):
        if not isinstance(token, str) or not protocol.DEVICE_TOKEN_RE.fullmatch(token):
            raise HubAuthError()
        digest = protocol.hash_token(token)
        with self.condition:
            device_id = self.token_index.get(digest)
            if device_id is None or device_id not in self.devices:
                raise HubAuthError()
            return device_id

    def authenticate_admin(self, token):
        if not isinstance(token, str) or not protocol.constant_time_equal(token, self.admin_token):
            raise HubAuthError()
        return True

    # -- polling and results --------------------------------------------
    def poll(self, device_id, wait):
        deadline = time.monotonic() + max(0, min(wait, protocol.MAX_WAIT_SECONDS))
        with self.condition:
            if self.closed:
                raise HubClosed()
            record = self.devices.get(device_id)
            if record is None:
                raise HubAuthError()
            self.active_polls[device_id] = self.active_polls.get(device_id, 0) + 1
            record["last_seen"] = self.clock()
            try:
                while True:
                    if self.closed:
                        raise HubClosed()
                    record = self.devices.get(device_id)
                    if record is None:
                        raise HubAuthError()
                    queue = self.queues.get(device_id)
                    if queue:
                        command = queue.popleft()
                        command.delivered = True
                        record["last_seen"] = self.clock()
                        return command.public()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    self.condition.wait(remaining)
            finally:
                count = self.active_polls.get(device_id, 1) - 1
                if count <= 0:
                    self.active_polls.pop(device_id, None)
                else:
                    self.active_polls[device_id] = count
                if device_id in self.devices:
                    self.devices[device_id]["last_seen"] = self.clock()

    def submit_result(self, device_id, body):
        data = protocol.validate_result(body)
        with self.condition:
            if self.closed:
                raise HubClosed()
            record = self.devices.get(device_id)
            if record is None:
                raise HubAuthError()
            command = self.requests.get(data["id"])
            if command is None or command.device_id != device_id:
                raise ApiError(404, "Unknown or expired command")
            del self.requests[data["id"]]
            command.ok = data["ok"]
            command.result = data["result"]
            command.error = data["error"]
            record["last_seen"] = self.clock()
            command.event.set()
            return {}

    # -- administration --------------------------------------------------
    def devices_list(self):
        with self.condition:
            self._cleanup_locked()
            devices = []
            for device_id in sorted(self.devices, key=lambda key: (self.devices[key]["created_at"], key)):
                record = self.devices[device_id]
                devices.append({
                    "id": record["id"],
                    "name": record["name"],
                    "platform": record["platform"],
                    "version": record["version"],
                    "created_at": record["created_at"],
                    "last_seen": record["last_seen"],
                    "online": self._is_online_locked(device_id),
                })
            return {"devices": devices}

    def dispatch(self, body):
        if not isinstance(body, dict):
            raise ApiError(400, "Request must be a JSON object")
        unknown = set(body) - {"device_id", "action", "arguments", "timeout_ms"}
        if unknown:
            raise ApiError(400, "Unknown request field(s): " + ", ".join(sorted(unknown)))
        if "action" not in body:
            raise ApiError(400, "action is required")
        device_id = body.get("device_id")
        if device_id is not None and (not isinstance(device_id, str)
                                      or not protocol.DEVICE_ID_RE.fullmatch(device_id)):
            raise ApiError(400, "Invalid device_id")
        action = body["action"]
        arguments = protocol.validate_action(action, body.get("arguments", {}))
        timeout_ms = protocol.validate_command_timeout(body.get("timeout_ms"))
        with self.condition:
            if self.closed:
                raise HubClosed()
            if device_id is None:
                online = [key for key in self.devices if self._is_online_locked(key)]
                if not online:
                    return {"ok": False, "result": None,
                            "error": "No paired device is online",
                            "device_id": None, "command_id": None}
                if len(online) > 1:
                    ids = ", ".join(sorted(online))
                    return {"ok": False, "result": None,
                            "error": "Multiple paired devices are online; choose device_id: " + ids,
                            "device_id": None, "command_id": None}
                device_id = online[0]
            elif device_id not in self.devices:
                return {"ok": False, "result": None, "error": "Unknown paired device",
                        "device_id": device_id, "command_id": None}
            queue = self.queues.setdefault(device_id, collections.deque())
            if len(queue) >= MAX_QUEUE:
                return {"ok": False, "result": None, "error": "Device command queue is full",
                        "device_id": device_id, "command_id": None}
            while True:
                command_id = "cmd_" + secrets.token_hex(12)
                if command_id not in self.requests:
                    break
            command = Command(command_id, device_id, action, arguments, timeout_ms, self.clock())
            self.requests[command_id] = command
            queue.append(command)
            self.condition.notify_all()
        completed = command.event.wait(timeout_ms / 1000.0)
        if not completed:
            with self.condition:
                self.requests.pop(command.id, None)
                queue = self.queues.get(device_id)
                if queue is not None:
                    try:
                        queue.remove(command)
                    except ValueError:
                        pass
            return {"ok": False, "result": None,
                    "error": "Device did not respond before timeout",
                    "device_id": device_id, "command_id": command.id}
        return {"ok": command.ok, "result": command.result, "error": command.error,
                "device_id": device_id, "command_id": command.id}

    def revoke(self, device_id):
        if not isinstance(device_id, str) or not protocol.DEVICE_ID_RE.fullmatch(device_id):
            raise ApiError(400, "Invalid device_id")
        with self.condition:
            record = self.devices.pop(device_id, None)
            if record is None:
                return {"revoked": False}
            try:
                self._write_devices_locked()
            except Exception:
                self.devices[device_id] = record
                raise
            self.token_index.pop(record["token_hash"], None)
            self.queues.pop(device_id, None)
            for command_id, command in list(self.requests.items()):
                if command.device_id == device_id:
                    del self.requests[command_id]
                    command.ok = False
                    command.result = None
                    command.error = "Device was revoked"
                    command.event.set()
            self.condition.notify_all()
            return {"revoked": True}

    def close(self):
        with self.condition:
            self.closed = True
            for command_id, command in list(self.requests.items()):
                del self.requests[command_id]
                command.ok = False
                command.result = None
                command.error = "Hub is shutting down"
                command.event.set()
            self.queues.clear()
            self.condition.notify_all()


def create_server(hub, host="127.0.0.1", port=18789):
    server = HubServer((host, port), hub)
    bound_host, bound_port = server.server_address[0], server.server_address[1]
    if hub.public_url_override is not None:
        hub.set_url(hub.public_url_override)
    else:
        display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "::", "") else bound_host
        if ":" in display_host and not display_host.startswith("["):
            display_host = "[" + display_host + "]"
        hub.set_url("http://" + display_host + ":" + str(bound_port))
    return server


ROUTES = {
    protocol.PAIR_PATH: (("GET", "POST"), "_handle_pair", "html"),
    protocol.AGENT_REGISTER_PATH: (("POST",), "_handle_register", "json"),
    protocol.AGENT_TOKEN_PATH: (("POST",), "_handle_token", "json"),
    protocol.AGENT_POLL_PATH: (("GET",), "_handle_poll", "json"),
    protocol.AGENT_RESULT_PATH: (("POST",), "_handle_result", "json"),
    protocol.HUB_DEVICES_PATH: (("GET",), "_handle_devices", "json"),
    protocol.HUB_REQUEST_PATH: (("POST",), "_handle_request", "json"),
    protocol.HUB_REVOKE_PATH: (("POST",), "_handle_revoke", "json"),
    protocol.HUB_PAIR_DECISION_PATH: (("POST",), "_handle_hub_pair_decision", "json"),
}


class HubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, hub):
        self.hub = hub
        super().__init__(address, HubHandler)


class HubHandler(BaseHTTPRequestHandler):
    server_version = "HarnessDeviceHub"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def log_message(self, _format, *_args):
        # Never write request lines or headers into logs: they can contain codes.
        return

    # -- response helpers ------------------------------------------------
    def _send_bytes(self, status, body, content_type, extra_headers=None):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        headers.update(extra_headers or {})
        self._send_bytes(status, body, headers.pop("Content-Type"), headers)

    def _send_html(self, status, text):
        headers = {
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            "X-Frame-Options": "DENY",
            "Content-Type": "text/html; charset=utf-8",
        }
        self._send_bytes(status, text.encode("utf-8"), headers.pop("Content-Type"), headers)

    # -- request helpers -------------------------------------------------
    def _client_ip(self):
        return self.client_address[0]

    def _read_body(self, limit):
        if self.headers.get("Transfer-Encoding"):
            raise ApiError(400, "Transfer-Encoding is not supported")
        values = self.headers.get_all("Content-Length") or []
        if len(values) != 1:
            raise ApiError(411 if not values else 400, "Content-Length is required")
        try:
            length = int(values[0].strip())
        except (TypeError, ValueError):
            raise ApiError(400, "Invalid Content-Length") from None
        if length < 0:
            raise ApiError(400, "Invalid Content-Length")
        if length > limit:
            raise ApiError(413, "Request body exceeds size limit")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ApiError(400, "Incomplete request body")
        return data

    def _read_json(self, limit):
        data = self._read_body(limit)
        if not data:
            raise ApiError(400, "JSON body is required")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(400, "Body must be UTF-8") from None
        return strict_json(text)

    def _read_form(self):
        data = self._read_body(MAX_FORM_BYTES)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(400, "Form body must be UTF-8") from None
        try:
            return parse_qs(text, keep_blank_values=True, max_num_fields=16)
        except ValueError:
            raise ApiError(400, "Invalid form body") from None

    @staticmethod
    def _form_single(form, name, maximum=256):
        values = form.get(name)
        if not values or len(values) != 1:
            return None
        value = values[0]
        if len(value) > maximum:
            raise ApiError(400, "Form field is too long")
        return value

    def _device_id(self):
        authorization = self.headers.get("Authorization", "")
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            raise HubAuthError()
        token = authorization[len("Bearer "):]
        return self.server.hub.authenticate_device(token)

    def _admin(self):
        token = self.headers.get(protocol.ADMIN_HEADER, "")
        self.server.hub.authenticate_admin(token)

    def _query_wait(self, parsed):
        values = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8)
        raw = values.get("wait")
        if raw is None:
            return 0
        if len(raw) != 1 or not raw[0].isdigit() or len(raw[0]) > 3:
            raise ApiError(400, "wait must be an integer between 0 and 25")
        wait = int(raw[0])
        if not 0 <= wait <= protocol.MAX_WAIT_SECONDS:
            raise ApiError(400, "wait must be between 0 and 25")
        return wait

    # -- routing ---------------------------------------------------------
    def _dispatch(self, method):
        parsed = urlsplit(self.path)
        if len(self.path) > 2048:
            self._send_json(414, {"error": "Request target too long"})
            return
        route = ROUTES.get(parsed.path)
        if route is None:
            self._send_json(404, {"error": "Not found"})
            return
        methods, handler_name, kind = route
        if method not in methods:
            headers = {"Allow": ", ".join(methods)}
            if kind == "html":
                self._send_html(405, pair_page.render_error("Method not allowed", "Method not allowed"))
            else:
                self._send_json(405, {"error": "Method not allowed"}, headers)
            return
        try:
            getattr(self, handler_name)(parsed)
        except ApiError as exc:
            if kind == "html":
                self._send_html(exc.status, pair_page.render_error(exc.message, "Request failed"))
            else:
                self._send_json(exc.status, {"error": exc.message})
        except HubAuthError as exc:
            if kind == "html":
                self._send_html(401, pair_page.render_error(exc.message, "Unauthorized"))
            else:
                self._send_json(401, {"error": exc.message})
        except protocol.ProtocolError as exc:
            if kind == "html":
                self._send_html(400, pair_page.render_error(str(exc), "Invalid request"))
            else:
                self._send_json(400, {"error": str(exc)})
        except HubClosed:
            self._send_json(503, {"error": "Hub is shutting down"})
        except Exception as exc:
            print("hub error: " + type(exc).__name__, file=sys.stderr)
            if kind == "html":
                self._send_html(500, pair_page.render_error("Internal hub error", "Request failed"))
            else:
                self._send_json(500, {"error": "Internal hub error"})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._send_json(405, {"error": "Method not allowed"})

    def do_DELETE(self):
        self._send_json(405, {"error": "Method not allowed"})

    # -- endpoint handlers ----------------------------------------------
    def _handle_pair(self, _parsed):
        if self.command == "GET":
            self._send_html(200, pair_page.render_code_form())
            return
        form = self._read_form()
        code = self._form_single(form, "code", 32)
        pending = self.server.hub.pair_lookup(code, self._client_ip())
        if pending is None:
            self._send_html(404, pair_page.render_code_form(
                "That code is unknown or expired. Check the four letters and try again."))
            return
        self._send_html(200, pair_page.render_confirm(pending))

    def _handle_register(self, _parsed):
        body = self._read_json(protocol.MAX_REQUEST_BYTES)
        result = self.server.hub.register(body, self._client_ip())
        self._send_json(200, result)

    def _handle_token(self, _parsed):
        body = self._read_json(protocol.MAX_REQUEST_BYTES)
        status, result = self.server.hub.token(body)
        self._send_json(status, result)

    def _handle_poll(self, parsed):
        device_id = self._device_id()
        wait = self._query_wait(parsed)
        command = self.server.hub.poll(device_id, wait)
        self._send_json(200, {"command": command})

    def _handle_result(self, _parsed):
        device_id = self._device_id()
        body = self._read_json(protocol.MAX_RESULT_BYTES)
        result = self.server.hub.submit_result(device_id, body)
        self._send_json(200, result)

    def _handle_devices(self, _parsed):
        self._admin()
        self._send_json(200, self.server.hub.devices_list())

    def _handle_request(self, _parsed):
        self._admin()
        body = self._read_json(protocol.MAX_REQUEST_BYTES)
        result = self.server.hub.dispatch(body)
        self._send_json(200, result)

    def _handle_revoke(self, _parsed):
        self._admin()
        body = self._read_json(protocol.MAX_REQUEST_BYTES)
        if not isinstance(body, dict) or set(body) != {"device_id"}:
            raise ApiError(400, "Request must contain exactly device_id")
        result = self.server.hub.revoke(body["device_id"])
        self._send_json(200, result)

    def _handle_hub_pair_decision(self, _parsed):
        self._admin()
        body = self._read_json(protocol.MAX_REQUEST_BYTES)
        if not isinstance(body, dict) or set(body) != {"code", "decision"}:
            raise ApiError(400, "Request must contain exactly code and decision")
        code = body["code"]
        decision = body["decision"]
        if not isinstance(code, str) or len(code) > 32:
            raise ApiError(400, "Invalid pairing code")
        if decision not in ("approve", "deny"):
            raise ApiError(400, "Choose approve or deny")
        approved = self.server.hub.pair_decide(code, decision, self._client_ip())
        self._send_json(200, {"approved": approved})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Hub redirects are not accepted", headers, fp)


def _admin_http(url, admin_token, path, payload=None, timeout=15):
    data = None
    headers = {protocol.ADMIN_HEADER: admin_token}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url.rstrip("/") + path, data=data, headers=headers,
                                     method="POST" if payload is not None else "GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("Hub response exceeds size limit")
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read(4096)
            value = json.loads(raw.decode("utf-8"))
            if isinstance(value, dict) and isinstance(value.get("error"), str):
                detail = ": " + value["error"][:200]
        except Exception:
            pass
        finally:
            exc.close()
        raise RuntimeError(f"Hub returned HTTP {exc.code}{detail}") from None
    except urllib.error.URLError:
        raise RuntimeError("Hub is not reachable") from None


def _default_state_dir():
    return Path(__file__).resolve().parents[1] / ".state" / "device-hub"


def build_parser():
    parser = argparse.ArgumentParser(description="Harness Device Agent pairing hub")
    parser.add_argument("--state-dir", default=str(_default_state_dir()))
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve", help="run the hub HTTP server")
    serve.add_argument("--state-dir", default=argparse.SUPPRESS)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=18789)
    serve.add_argument("--public-url", default=None,
                       help="public origin used in verification URLs (default: http://HOST:PORT)")
    devices = commands.add_parser("devices", help="list paired devices as JSON")
    devices.add_argument("--state-dir", default=argparse.SUPPRESS)
    revoke = commands.add_parser("revoke", help="revoke one paired device")
    revoke.add_argument("--state-dir", default=argparse.SUPPRESS)
    revoke.add_argument("--device-id", required=True)
    approve = commands.add_parser("approve", help="approve a pending pairing request")
    approve.add_argument("--state-dir", default=argparse.SUPPRESS)
    approve.add_argument("--code", required=True)
    deny = commands.add_parser("deny", help="deny a pending pairing request")
    deny.add_argument("--state-dir", default=argparse.SUPPRESS)
    deny.add_argument("--code", required=True)
    url = commands.add_parser("url", help="print the pairing page URL")
    url.add_argument("--state-dir", default=argparse.SUPPRESS)
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["serve"]
    parser = build_parser()
    args = parser.parse_args(argv)
    state_dir = Path(args.state_dir).expanduser()
    command = args.command or "serve"
    try:
        if command == "serve":
            if not 1 <= args.port <= 65535:
                parser.error("port must be between 1 and 65535")
            hub = Hub(state_dir, public_url=args.public_url)
            server = create_server(hub, args.host, args.port)
            print(json.dumps({"url": hub.public_url, "state_dir": str(state_dir)}), flush=True)
            try:
                server.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
            finally:
                hub.close()
                server.server_close()
            return 0
        state = read_state_file(state_dir)
        if command == "devices":
            try:
                devices = _admin_http(state["url"], state["admin_token"], protocol.HUB_DEVICES_PATH)
                print(json.dumps(devices, ensure_ascii=False, indent=2))
            except RuntimeError:
                records = read_devices_file(state_dir)
                print(json.dumps({"devices": [{**record, "online": False} for record in records]},
                                 ensure_ascii=False, indent=2))
            return 0
        if command == "revoke":
            result = _admin_http(state["url"], state["admin_token"], protocol.HUB_REVOKE_PATH,
                                 {"device_id": args.device_id})
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if command in ("approve", "deny"):
            code = protocol.normalize_user_code(args.code)
            if code is None:
                raise ValueError("Pairing code must be four letters")
            result = _admin_http(state["url"], state["admin_token"],
                                 protocol.HUB_PAIR_DECISION_PATH,
                                 {"code": code, "decision": command})
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if command == "url":
            print(state["url"] + protocol.PAIR_PATH)
            return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"harness-device-hub: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
