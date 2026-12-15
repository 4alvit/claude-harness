"""Bounded owner sessions and short-lived, single-use browser handoffs."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import time

from .config import write_private

SESSION_SECONDS = 12 * 60 * 60
REMEMBER_SECONDS = 30 * 24 * 60 * 60
TICKET_SECONDS = 60
MAX_SESSIONS = 16


def fingerprint(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def browser_label(user_agent):
    """Keep only coarse browser/platform names, never the raw user agent."""
    agent = user_agent[:4096].lower()
    browser = next((name for markers, name in (
        (("edg/", "edgios/", "edga/"), "Edge"),
        (("opr/", "opera/"), "Opera"),
        (("firefox/", "fxios/"), "Firefox"),
        (("chrome/", "crios/", "chromium/"), "Chrome"),
        (("safari/",), "Safari"),
    ) if any(marker in agent for marker in markers)), "Browser")
    platform = next((name for markers, name in (
        (("iphone", "ipad", "ipod"), "iOS"),
        (("android",), "Android"),
        (("windows",), "Windows"),
        (("macintosh", "mac os x"), "macOS"),
        (("cros",), "ChromeOS"),
        (("linux",), "Linux"),
    ) if any(marker in agent for marker in markers)), None)
    return f"{browser} on {platform}" if platform else browser


def finite_number(value):
    try:
        return type(value) in {int, float} and math.isfinite(value)
    except OverflowError:
        return False


class OwnerAuth:
    def __init__(self, state, token):
        self.path = state / "browser-sessions.json"
        self.token = token
        self.sessions = {}
        self.tickets = {}
        if self.path.exists() or self.path.is_symlink():
            try:
                self._load()
            except (KeyError, TypeError, ValueError, UnicodeError, RecursionError) as error:
                # Preserve the original file and avoid leaking its private contents.
                raise ValueError("Invalid browser session store; restore a valid backup or move the file aside before restarting") from error

    def _load(self):
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 32768:
            raise ValueError("Invalid browser session store")
        self.path.chmod(0o600)
        envelope = json.loads(self.path.read_text())
        if (not isinstance(envelope, dict) or not isinstance(envelope.get("payload"), str)
                or not isinstance(envelope.get("signature"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", envelope["signature"])):
            raise ValueError("Invalid browser session envelope")
        payload = envelope["payload"]
        # Rotating the owner token also invalidates all remembered browsers.
        if not hmac.compare_digest(envelope["signature"], self.signature(payload)):
            return
        rows = json.loads(payload)
        if not isinstance(rows, dict) or len(rows) > MAX_SESSIONS:
            raise ValueError("Invalid remembered browser count")
        now = time.time()
        migrated = False
        ids = set()
        sessions = {}
        for key, row in rows.items():
            if (not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
                    or not isinstance(row, dict) or row.get("remember") is not True
                    or not isinstance(row.get("csrf"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", row["csrf"])
                    or not finite_number(row.get("expires"))
                    or not isinstance(row.get("audience"), str) or not 1 <= len(row["audience"]) <= 2048):
                raise ValueError("Invalid remembered browser session")
            metadata = {"id", "label", "created_at"}
            if not metadata.intersection(row):
                # Legacy cookie hashes and CSRF values remain untouched. Persist
                # generated IDs once so they stay stable across future restarts.
                row = {**row, "id": "s_" + secrets.token_urlsafe(16),
                       "label": "Remembered browser", "created_at": row["expires"] - REMEMBER_SECONDS}
                migrated = True
            if (not isinstance(row.get("id"), str) or not re.fullmatch(r"s_[A-Za-z0-9_-]{22}", row["id"])
                    or row["id"] in ids or not isinstance(row.get("label"), str)
                    or not 1 <= len(row["label"]) <= 80 or any(ord(char) < 32 or char in "<>" for char in row["label"])
                    or not finite_number(row.get("created_at")) or row["created_at"] > row["expires"]):
                raise ValueError("Invalid remembered browser metadata")
            ids.add(row["id"])
            if now < row["expires"] <= now + REMEMBER_SECONDS:
                sessions[key] = row
        if migrated:
            self._persist(sessions)
        self.sessions.update(sessions)

    def signature(self, payload):
        return hmac.new(self.token.encode(), payload.encode(), hashlib.sha256).hexdigest()

    def _persist(self, sessions):
        payload = json.dumps({key: row for key, row in sessions.items()
                              if row["remember"] and row["expires"] > time.time()}, sort_keys=True)
        try:
            write_private(self.path, json.dumps({"payload": payload, "signature": self.signature(payload)}) + "\n")
        except OSError as error:
            raise RuntimeError("Could not save browser sessions; no access changes were applied") from error

    def save(self):
        self._persist(self.sessions)

    def _commit(self, sessions):
        # The server keeps references to this dictionary and to active rows.
        # Persist first, then mutate in place without replacing surviving rows.
        self._persist(sessions)
        self.sessions.clear()
        self.sessions.update(sessions)

    def create_session(self, remember, audience, *, user_agent="", replace_cookie=""):
        if type(remember) is not bool:
            raise ValueError("remember must be a boolean")
        now = time.time()
        sessions = {key: row for key, row in self.sessions.items() if row["expires"] > now}
        previous = fingerprint(replace_cookie)
        if previous in sessions and sessions[previous]["audience"] == audience:
            sessions.pop(previous)
        while len(sessions) >= MAX_SESSIONS:
            sessions.pop(min(sessions, key=lambda key: sessions[key]["expires"]))
        cookie = secrets.token_urlsafe(32)
        seconds = REMEMBER_SECONDS if remember else SESSION_SECONDS
        row = {"csrf": secrets.token_urlsafe(32), "expires": now + seconds,
               "remember": remember, "audience": audience,
               "id": "s_" + secrets.token_urlsafe(16), "label": browser_label(user_agent), "created_at": now}
        sessions[fingerprint(cookie)] = row
        self._commit(sessions)
        return cookie, seconds

    def revoke(self, cookie):
        key = fingerprint(cookie)
        self._commit({other: row for other, row in self.sessions.items() if other != key})

    def revoke_id(self, session_id):
        sessions = {key: row for key, row in self.sessions.items() if row["id"] != session_id}
        if len(sessions) == len(self.sessions):
            return False
        self._commit(sessions)
        return True

    def revoke_others(self, current_id):
        sessions = {key: row for key, row in self.sessions.items() if row["id"] == current_id}
        count = sum(row["id"] != current_id and row["expires"] > time.time() for row in self.sessions.values())
        self._commit(sessions)
        return count

    def list_sessions(self, current_id, public_origin=None):
        return [{"id": row["id"], "label": row["label"], "current": row["id"] == current_id,
                 "remember": row["remember"], "created_at": row["created_at"], "expires_at": row["expires"],
                 "transport": "local" if row["audience"] == "local" else "public" if row["audience"] == public_origin else "lan"}
                for row in sorted(self.sessions.values(), key=lambda row: row["created_at"], reverse=True)
                if row["expires"] > time.time()]

    def issue_ticket(self, audience):
        now = time.time()
        self.tickets = {key: row for key, row in self.tickets.items() if row["expires"] > now}
        while len(self.tickets) >= MAX_SESSIONS:
            self.tickets.pop(next(iter(self.tickets)))
        ticket = secrets.token_urlsafe(32)
        self.tickets[fingerprint(ticket)] = {"expires": now + TICKET_SECONDS, "audience": audience}
        return ticket

    def consume_ticket(self, ticket, audience):
        if not isinstance(ticket, str) or len(ticket) != 43:
            return False
        row = self.tickets.get(fingerprint(ticket))
        if not row or row["audience"] != audience or row["expires"] <= time.time():
            return False
        self.tickets.pop(fingerprint(ticket))
        return True
