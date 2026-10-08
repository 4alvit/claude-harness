"""Bounded owner sessions and short-lived, single-use browser handoffs."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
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


class OwnerAuth:
    def __init__(self, state, token):
        self.path = state / "browser-sessions.json"
        self.token = token
        self.sessions = {}
        self.tickets = {}
        if self.path.exists() or self.path.is_symlink():
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 32768:
                raise ValueError("Invalid browser session store")
            self.path.chmod(0o600)
            envelope = json.loads(self.path.read_text())
            payload = envelope["payload"]
            # Rotating the owner token also invalidates all remembered browsers.
            if hmac.compare_digest(envelope["signature"], self.signature(payload)):
                rows = json.loads(payload)
                if not isinstance(rows, dict) or len(rows) > MAX_SESSIONS:
                    raise ValueError("Invalid remembered browser count")
                for key, row in rows.items():
                    if (not isinstance(key, str) or len(key) != 64
                            or not isinstance(row, dict) or row.get("remember") is not True
                            or not isinstance(row.get("csrf"), str) or len(row["csrf"]) != 43
                            or not isinstance(row.get("expires"), (int, float))
                            or not math.isfinite(row["expires"])
                            or not isinstance(row.get("audience"), str)):
                        raise ValueError("Invalid remembered browser session")
                    if time.time() < row["expires"] <= time.time() + REMEMBER_SECONDS:
                        self.sessions[key] = row

    def signature(self, payload):
        return hmac.new(self.token.encode(), payload.encode(), hashlib.sha256).hexdigest()

    def save(self):
        payload = json.dumps({key: row for key, row in self.sessions.items()
                              if row["remember"] and row["expires"] > time.time()}, sort_keys=True)
        write_private(self.path, json.dumps({"payload": payload, "signature": self.signature(payload)}) + "\n")

    def create_session(self, remember, audience):
        if type(remember) is not bool:
            raise ValueError("remember must be a boolean")
        for key in list(self.sessions):
            if self.sessions[key]["expires"] <= time.time():
                self.sessions.pop(key)
        while len(self.sessions) >= MAX_SESSIONS:
            self.sessions.pop(min(self.sessions, key=lambda key: self.sessions[key]["expires"]))
        cookie = secrets.token_urlsafe(32)
        seconds = REMEMBER_SECONDS if remember else SESSION_SECONDS
        row = {"csrf": secrets.token_urlsafe(32), "expires": time.time() + seconds,
               "remember": remember, "audience": audience}
        self.sessions[fingerprint(cookie)] = row
        self.save()
        return cookie, seconds

    def revoke(self, cookie):
        self.sessions.pop(fingerprint(cookie), None)
        self.save()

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
