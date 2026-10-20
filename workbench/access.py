"""Open the local owner's browser without exposing the persistent login token."""
import json
from http.client import HTTPException
import stat
import os
import urllib.error
import urllib.request
import webbrowser
from .network import read_lan


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def server_health(port):
    try:
        with local_opener().open(f"http://127.0.0.1:{port}/healthz", timeout=2) as response:
            raw = response.read(4097)
            if len(raw) > 4096:
                return None
            result = json.loads(raw)
            if isinstance(result, dict) and result.get("service") == "harness-workbench" and result.get("status") == "ready":
                return {"service": result["service"], "status": result["status"],
                        "version": str(result.get("version", "unknown"))[:32], "pid": result.get("pid")}
    except (OSError, ValueError, HTTPException, RecursionError):
        pass
    return None


def connection_url(state, port, *, lan=False):
    network = read_lan(state) if lan else None
    if lan and not network:
        raise ValueError("LAN access is not configured. See docs/WORKBENCH_ACCESS.md.")
    token_path = state / "login-token"
    fd = os.open(token_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r") as token_file:
        info = os.fstat(token_file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 257 or info.st_nlink != 1):
            raise ValueError("Login token must be an owner-only regular file")
        token = token_file.read(258).strip()
        if not 32 <= len(token) <= 256:
            raise ValueError("Invalid owner token length")
    origin = f"http://127.0.0.1:{port}"
    request = urllib.request.Request(origin + "/api/open-ticket",
        data=json.dumps({"token": token, "target": "lan" if lan else "local"}).encode(),
        headers={"Content-Type": "application/json", "Origin": origin}, method="POST")
    # Never send the owner token through HTTP_PROXY or follow a redirect.
    opener = local_opener()
    try:
        with opener.open(request, timeout=5) as response:
            raw = response.read(4097)
            if len(raw) > 4096:
                raise ValueError("Oversized Workbench connection response")
            payload = json.loads(raw)
    except urllib.error.HTTPError as error:
        messages = {401: "The running Workbench uses a different owner token; check --state-dir and --port.",
                    429: "Too many connection attempts; wait one minute and try again.",
                    400: "Workbench rejected the connection request. Check the state directory and restart after configuration changes."}
        raise RuntimeError(messages.get(error.code, f"Workbench refused the connection exchange (HTTP {error.code}).")) from None
    except urllib.error.URLError:
        raise RuntimeError("Cannot connect to Workbench. Start it with bin/workbench-service start.") from None
    except (OSError, HTTPException, ValueError, RecursionError):
        raise RuntimeError("Workbench returned an incomplete or invalid connection response. Run bin/workbench doctor.") from None
    ticket = payload.get("ticket") if isinstance(payload, dict) else None
    if not isinstance(ticket, str) or len(ticket) != 43 or not all(c.isalnum() or c in "-_" for c in ticket):
        raise ValueError("Invalid Workbench connection response")
    return (network.origin if network else origin) + "/#connect=" + ticket


def open_browser(state, port, *, lan=False, print_url=False):
    url = connection_url(state, port, lan=lan)
    if print_url:
        print(url)
        return
    if not webbrowser.open(url):
        raise RuntimeError("No browser could be opened. Open Workbench and use bin/workbench token.")
    print("Opened Workbench. This browser will stay connected for 30 days unless you sign out.")
