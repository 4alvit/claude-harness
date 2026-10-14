"""Own only the isolated vision proxy, never the global FCC service."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runs" / "vision-server"
STATE = RUNTIME / "proxy.json"
CONSOLE = RUNTIME / "console.log"
SERVER_SCRIPT = str(ROOT / "lib" / "fcc_vision_server.py")


def process_identity(pid):
    if not isinstance(pid, int) or pid < 2:
        return None
    try:
        command = subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", "command="], text=True, stderr=subprocess.DEVNULL).strip()
        started = subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", "lstart="], text=True, stderr=subprocess.DEVNULL).strip()
        return {"command": command, "started": started} if command and started else None
    except subprocess.CalledProcessError:
        return None


def endpoint(port):
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        return None
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(f"http://127.0.0.1:{port}/_harness/status", timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise OSError("Proxy health redirects are not allowed")


def read_state():
    if not STATE.exists():
        return None
    value = json.loads(STATE.read_text())
    if not isinstance(value, dict):
        raise RuntimeError("Invalid proxy state; inspect the local state file before retrying.")
    return value


def same_process(state):
    observed = process_identity(state.get("pid"))
    return observed is not None and observed == state.get("identity") and SERVER_SCRIPT in observed["command"]


def marker_matches(state, marker):
    return isinstance(marker, dict) and marker.get("harness") == "victron-claude" and marker.get("vision_adapter") is True and marker.get("pid") == state.get("pid") and marker.get("port") == state.get("port") and isinstance(state.get("nonce"), str) and bool(state["nonce"]) and secrets.compare_digest(str(marker.get("control_nonce", "")), state["nonce"])


def running(state):
    return bool(state and same_process(state) and marker_matches(state, endpoint(state.get("port"))))


def write_state(state):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(STATE)


def start(port, *, local_only=False, gateway_only=False):
    if local_only and gateway_only:
        raise ValueError("Choose either the offline proxy or the gateway proxy")
    existing = read_state()
    if running(existing):
        if (existing["port"] != port or bool(existing.get("local_only")) != local_only
                or bool(existing.get("gateway_only")) != gateway_only):
            raise RuntimeError(f"Proxy already runs on port {existing['port']}; stop it before changing ports.")
        print(f"running pid={existing['pid']} http://127.0.0.1:{port} (vision adapter enabled)")
        return 0
    if existing and same_process(existing):
        raise RuntimeError("Recorded proxy is alive but its HTTP identity is unavailable. Refusing a duplicate; inspect console.log.")
    occupied = endpoint(port)
    if occupied:
        raise RuntimeError("The requested port already has a harness process that this controller does not own. Refusing to adopt or terminate it.")
    check = subprocess.run([str(ROOT / "bin" / "fcc-vision-server"), "check"], capture_output=True, text=True)
    if check.returncode:
        raise RuntimeError("Vision compatibility check failed. Run bin/fcc-vision-server check for details.")
    nonce = secrets.token_hex(32)
    env = dict(os.environ, HARNESS_PROXY_NONCE=nonce)
    with CONSOLE.open("ab") as log:
        CONSOLE.chmod(0o600)
        child = subprocess.Popen([str(ROOT / "bin" / "fcc-vision-server"), "run", "--port", str(port)]
            + (["--local-only"] if local_only else ["--gateway-only"] if gateway_only else []), stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, start_new_session=True, close_fds=True)
    identity = None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and child.poll() is None:
        identity = process_identity(child.pid)
        if identity and SERVER_SCRIPT in identity["command"]:
            break
        time.sleep(0.05)
    if not identity or SERVER_SCRIPT not in identity["command"]:
        raise RuntimeError(f"Proxy failed before its identity was established; inspect {CONSOLE}.")
    state = {"pid": child.pid, "port": port, "nonce": nonce, "identity": identity,
             "local_only": local_only, "gateway_only": gateway_only}
    write_state(state)
    while time.monotonic() < deadline and child.poll() is None:
        if running(state):
            print(f"started pid={child.pid} http://127.0.0.1:{port} (vision adapter enabled)")
            return 0
        time.sleep(0.2)
    if child.poll() is not None:
        STATE.unlink(missing_ok=True)
        raise RuntimeError(f"Proxy exited with code {child.returncode}; inspect {CONSOLE}.")
    raise RuntimeError(f"Proxy is starting but did not become ready within 30 seconds; pid={child.pid}. No duplicate started. Inspect {CONSOLE} and retry status.")


def stop():
    state = read_state()
    if not state:
        print("stopped (no owned proxy)")
        return 0
    if not same_process(state):
        STATE.unlink(missing_ok=True)
        print("stopped (removed stale record; no process signalled)")
        return 0
    marker = endpoint(state.get("port"))
    if not marker_matches(state, marker) or not same_process(state):
        raise RuntimeError("Proxy identity could not be proved by nonce + PID + process start + exact command. No signal sent.")
    try:
        os.kill(state["pid"], signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not same_process(state):
            STATE.unlink(missing_ok=True)
            print("stopped isolated vision proxy")
            return 0
        time.sleep(0.1)
    raise RuntimeError("SIGTERM sent, but proxy has not exited after 15 seconds. No SIGKILL sent; inspect its log.")


def main():
    global RUNTIME, STATE, CONSOLE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop", "status", "check"])
    parser.add_argument("--port", type=int, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--local-only", action="store_true", help="manage the separate offline-only FCC proxy (default port 18083)")
    mode.add_argument("--gateway-only", action="store_true", help="manage the separate OmniRoute FCC proxy (default port 18084)")
    args = parser.parse_args()
    args.port = args.port if args.port is not None else 18083 if args.local_only else 18084 if args.gateway_only else 18082
    if args.local_only or args.gateway_only:
        RUNTIME = ROOT / "runs" / ("local-vision-server" if args.local_only else "gateway-vision-server")
        STATE, CONSOLE = RUNTIME / "proxy.json", RUNTIME / "console.log"
    if not 1024 <= args.port <= 65535:
        parser.error("port must be in 1024..65535")
    os.umask(0o077)
    RUNTIME.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.action == "check":
        return subprocess.call([str(ROOT / "bin" / "fcc-vision-server"), "check"])
    with (RUNTIME / "control.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another proxy lifecycle operation is in progress; retry after it finishes.")
        if args.action == "start":
            return start(args.port, local_only=args.local_only, gateway_only=args.gateway_only)
        if args.action == "stop":
            return stop()
        state = read_state()
        if running(state):
            print(f"running pid={state['pid']} http://127.0.0.1:{state['port']} (vision adapter enabled)")
            return 0
        if state and same_process(state):
            print(f"unready pid={state['pid']}; inspect {CONSOLE}")
            return 2
        print("stopped")
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError) as error:
        print(f"proxy: {error}", file=sys.stderr)
        sys.exit(2)
