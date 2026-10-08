"""A local macOS application bundle for the existing owner-managed service."""
import html
import os
from pathlib import Path
import plistlib
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import webbrowser
from xml.parsers.expat import ExpatError

from .access import open_browser, server_health
from .config import private_dir, write_private
from .runtime import owner_info

APP_ID = "local.claude-harness.workbench.launcher"
SERVICE_ID = "local.claude-harness.workbench"


def _plist_mapping(data):
    try:
        value = plistlib.loads(data)
    except (ValueError, ExpatError) as error:
        raise ValueError("Invalid Workbench plist metadata") from error
    if not isinstance(value, dict):
        raise ValueError("Invalid Workbench plist metadata")
    return value


def service_configuration(root, state, home=None):
    home = Path(home) if home else Path.home()
    path = home / "Library/LaunchAgents" / (SERVICE_ID + ".plist")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 32768:
            raise ValueError("Invalid Workbench service configuration")
        config = _plist_mapping(stream.read(32769))
    expected = ["-m", "workbench.server", "serve", "--state-dir", str(state.resolve())]
    argv = config.get("ProgramArguments", [])
    if (config.get("Label") != SERVICE_ID or config.get("WorkingDirectory") != str(root.resolve())
            or not isinstance(argv, list) or len(argv) != 6 or argv[1:] != expected):
        raise ValueError("The installed service belongs to another checkout or state directory. Inspect it before reinstalling.")
    return path


def install_application(root, state, *, home=None, python=None):
    root, state = Path(root).resolve(), Path(state).expanduser().resolve()
    home = Path(home) if home else Path.home()
    service_configuration(root, state, home)
    app = home / "Applications/Harness Workbench.app"
    info_path = app / "Contents/Info.plist"
    if app.exists():
        if app.is_symlink() or not info_path.is_file() or info_path.is_symlink():
            raise ValueError("An unrelated Harness Workbench.app already exists")
        if info_path.stat().st_size > 32768:
            raise ValueError("Invalid Workbench application metadata")
        existing = _plist_mapping(info_path.read_bytes())
        if not isinstance(existing, dict) or existing.get("CFBundleIdentifier") != APP_ID or existing.get("HarnessWorkbenchManaged") is not True:
            raise ValueError("An unrelated Harness Workbench.app already exists")
    for path in (home / "Applications", app, app / "Contents", app / "Contents/MacOS"):
        if path.is_symlink():
            raise ValueError("Application directories must not be symlinks")
        path.mkdir(exist_ok=True)
    info = {"CFBundleIdentifier": APP_ID, "CFBundleName": "Harness Workbench", "CFBundleDisplayName": "Harness Workbench",
            "CFBundleExecutable": "launcher", "CFBundlePackageType": "APPL", "CFBundleVersion": "1",
            "CFBundleShortVersionString": "0.4", "LSUIElement": True, "HarnessWorkbenchManaged": True}
    write_private(info_path, plistlib.dumps(info).decode())
    executable = app / "Contents/MacOS/launcher"
    command = [str(python or sys.executable), "-m", "workbench.service", "launch", "--state-dir", str(state)]
    write_private(executable, "#!/bin/sh\nset -eu\ncd " + shlex.quote(str(root)) + "\nexec " + shlex.join(command) + "\n")
    executable.chmod(0o700)
    return app


def launch(root, state):
    root, state = Path(root).resolve(), Path(state).expanduser().resolve()
    plist = service_configuration(root, state)
    domain = f"gui/{os.getuid()}"
    target = domain + "/" + SERVICE_ID
    if subprocess.run(["launchctl", "print", target], capture_output=True, timeout=5).returncode:
        subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True, capture_output=True, timeout=10)
    # Without -k this starts a stopped service and does not interrupt an active one.
    subprocess.run(["launchctl", "kickstart", target], check=True, capture_output=True, timeout=10)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        health = server_health(18787)
        owner = owner_info(state)
        if health and owner["running"] and health.get("pid") == owner["pid"]:
            open_browser(state, 18787)
            return
        time.sleep(.25)
    raise RuntimeError("Workbench did not become ready. Run bin/workbench doctor and inspect the service log.")


def show_launch_error(state, error):
    """Surface a native-launch failure without requiring a hidden terminal."""
    state = Path(state).expanduser()
    message = str(error)
    content = "<!doctype html><html lang='en'><meta charset='utf-8'><title>Workbench needs attention</title>"
    content += (
                  "<body style='font:18px system-ui;max-width:760px;margin:10vh auto;padding:24px'>"
                  "<h1>Workbench needs attention</h1><p>" + html.escape(message) + "</p>"
                  "<p>Run <code>bin/workbench doctor</code> from your Workbench checkout for diagnostics.</p></body></html>")
    try:
        private_dir(state)
        report = state / "launcher-error.html"
        write_private(report, content)
    except (OSError, ValueError):
        report = Path(tempfile.mkdtemp(prefix="harness-workbench-error-")) / "launcher-error.html"
        write_private(report, content)
    if not webbrowser.open(report.absolute().as_uri()):
        print("Workbench needs attention: " + message + "\nDetails: " + str(report), file=sys.stderr)
