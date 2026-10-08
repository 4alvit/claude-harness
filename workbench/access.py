"""Open the local owner's browser without exposing the persistent login token."""
import json
import stat
import os
import urllib.error
import urllib.request
import webbrowser
from .network import read_lan


def connection_url(state, port, *, lan=False):
    network = read_lan(state) if lan else None
    if lan and not network:
        raise ValueError("LAN access is not configured. See docs/WORKBENCH_ACCESS.md.")
    token_path = state / "login-token"
    info = token_path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_size > 257):
        raise ValueError("Login token must be an owner-only regular file")
    origin = f"http://127.0.0.1:{port}"
    request = urllib.request.Request(origin + "/api/open-ticket",
        data=json.dumps({"token": token_path.read_text().strip(), "target": "lan" if lan else "local"}).encode(),
        headers={"Content-Type": "application/json", "Origin": origin}, method="POST")
    # Never send the owner token through HTTP_PROXY or follow a redirect.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=5) as response:
            payload = json.loads(response.read(4096))
    except urllib.error.URLError:
        raise RuntimeError("Cannot connect to Workbench. Start it with bin/workbench-service start.") from None
    ticket = payload["ticket"]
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
