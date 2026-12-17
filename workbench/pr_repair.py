"""Owner-authenticated read-only client for the private PR-repair controller feed."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit
import urllib.error
import urllib.request

MAX_RESPONSE = 4 * 1024 * 1024
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
TASK_ID = re.compile(r"[0-9a-f]{32}\Z")


class PrRepairUnavailable(RuntimeError):
    """The private controller feed could not be read safely."""


def validate_pr_repair(value):
    if not isinstance(value, dict) or set(value) != {"url", "token_file"}:
        raise ValueError("pr_repair must contain exactly url and token_file")
    url = value["url"]
    message = "pr_repair.url must be an exact http or https origin without credentials, path, query or fragment"
    if not isinstance(url, str) or not url or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise ValueError(message)
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ValueError(message) from None
    host = parsed.hostname
    if (parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError(message)
    if ":" in host:
        host = "[" + host + "]"
    netloc = host.lower() + ("" if port in (None, 80 if parsed.scheme == "http" else 443) else f":{port}")
    token_file = value["token_file"]
    if (not isinstance(token_file, str) or not token_file or "\0" in token_file
            or not Path(token_file).expanduser().is_absolute()):
        raise ValueError("pr_repair.token_file must be an absolute path")
    return {"url": f"{parsed.scheme}://{netloc}", "token_file": str(Path(token_file).expanduser())}


class PrRepairClient:
    def __init__(self, config, *, timeout=10):
        self.config = validate_pr_repair(config)
        self.base_url = self.config["url"]
        self.token_file = Path(self.config["token_file"])
        self.timeout = timeout

    def _token(self):
        try:
            with self.token_file.open("rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 1024:
                    raise PrRepairUnavailable("Invalid PR repair dashboard token file")
                raw = stream.read(1025)
        except OSError as error:
            raise PrRepairUnavailable("PR repair dashboard token is unavailable") from error
        try:
            token = raw.decode("utf-8").strip()
        except UnicodeError as error:
            raise PrRepairUnavailable("Invalid PR repair dashboard token") from error
        if not TOKEN.fullmatch(token):
            raise PrRepairUnavailable("Invalid PR repair dashboard token")
        return token

    def _get(self, path):
        token = self._token()
        request = urllib.request.Request(self.base_url + path, method="GET",
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise PrRepairUnavailable("PR repair controller returned an unexpected status")
                if response.headers.get_content_type() != "application/json":
                    raise PrRepairUnavailable("PR repair controller returned an invalid content type")
                raw = response.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as error:
            error.close()
            raise PrRepairUnavailable("PR repair controller rejected the request") from error
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException) as error:
            raise PrRepairUnavailable("PR repair controller is unavailable") from error
        if len(raw) > MAX_RESPONSE:
            raise PrRepairUnavailable("PR repair response exceeds the size limit")
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise PrRepairUnavailable("Invalid PR repair response") from error
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("untrusted") is not True or value.get("private") is not True
                or value.get("acceptance_evidence") is not False):
            raise PrRepairUnavailable("Invalid PR repair response schema")
        return value

    @staticmethod
    def _trusted_marking(value):
        return (isinstance(value, dict) and value.get("untrusted") is True
                and value.get("private") is True and value.get("acceptance_evidence") is False)

    def attempts(self):
        value = self._get("/dashboard/v1/attempts")
        attempts = value.get("attempts")
        if not isinstance(attempts, list) or len(attempts) > 100:
            raise PrRepairUnavailable("Invalid PR repair attempt list")
        for attempt in attempts:
            if (not self._trusted_marking(attempt)
                    or not isinstance(attempt.get("task_id"), str)
                    or not TASK_ID.fullmatch(attempt["task_id"])):
                raise PrRepairUnavailable("Invalid PR repair attempt list")
        return value

    def session(self, task_id):
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise ValueError("Invalid PR repair task identity")
        value = self._get("/dashboard/v1/attempts/" + task_id + "/session")
        attempt, session = value.get("attempt"), value.get("session")
        if (not self._trusted_marking(attempt) or not self._trusted_marking(session)
                or attempt.get("task_id") != task_id or session.get("task_id") != task_id):
            raise PrRepairUnavailable("Invalid PR repair session response")
        return value
