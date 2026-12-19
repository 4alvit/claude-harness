"""Install the Harness Device Agent on macOS (helper build, app bundle, launchd)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HELPER_SOURCE = ROOT / "agent" / "macos" / "HarnessAgentHelper.swift"
HELPER_NAME = "HarnessAgentHelper"
APP_BUNDLE_NAME = "Harness Device Agent.app"
BUNDLE_ID = "xyz.harness.device-agent"


def default_install_root(home=None):
    home = Path(home) if home is not None else Path.home()
    return home / "Library" / "Application Support" / "HarnessAgent"


def default_helper_destination(home=None):
    return default_install_root(home) / "bin" / HELPER_NAME


def build_helper(destination=None, *, source=None, home=None, force=False):
    """Compile the Swift helper atomically. Returns a summary dict."""
    if sys.platform != "darwin":
        raise ValueError("The Swift helper builds only on macOS")
    source = Path(source) if source is not None else HELPER_SOURCE
    if not source.is_file():
        raise ValueError(f"Helper source is missing: {source}")
    destination = Path(destination) if destination is not None else default_helper_destination(home)
    if not force and destination.is_file() and os.access(destination, os.X_OK):
        try:
            if destination.stat().st_mtime >= source.stat().st_mtime:
                return {
                    "built": False,
                    "helper": str(destination),
                    "reason": "already up to date",
                }
        except OSError:
            pass
    compiler = shutil.which("swiftc")
    if not compiler:
        raise ValueError("swiftc is missing; install Xcode Command Line Tools first")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    temporary_fd, temporary_name = tempfile.mkstemp(
        prefix="HarnessAgentHelper.", suffix=".tmp", dir=str(destination.parent)
    )
    os.close(temporary_fd)
    try:
        command = [
            compiler, "-O",
            "-framework", "AppKit",
            "-framework", "ApplicationServices",
            "-framework", "CoreGraphics",
            "-framework", "ImageIO",
            "-o", temporary_name, str(source),
        ]
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=180
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "swiftc failed").strip()
            raise ValueError("Swift helper build failed: " + detail[-500:])
        # The compiled helper must be executable for the user session; 0755 grants no group or other write.
        os.chmod(temporary_name, 0o755)  # NOSONAR
        os.replace(temporary_name, destination)
    finally:
        try:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
        except OSError:
            pass
    return {"built": True, "helper": str(destination), "compiler": compiler}


def create_app_bundle(*, home=None, root=ROOT):
    """Create a minimal macOS .app bundle that opens the agent UI."""
    home = Path(home) if home is not None else Path.home()
    applications = home / "Applications"
    app_path = applications / APP_BUNDLE_NAME
    contents = app_path / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    launcher = macos / "HarnessDeviceAgent"
    agent_bin = Path(root) / "bin" / "harness-agent"
    launcher.write_text(
        "#!/bin/sh\n"
        "if [ -x /usr/bin/python3 ]; then\n"
        f'  exec /usr/bin/python3 "{agent_bin}" ui "$@"\n'
        "fi\n"
        f'exec "{agent_bin}" ui "$@"\n',
        encoding="utf-8",
    )
    # The app-bundle launcher is exec'd by LaunchServices, so it must be executable; 0755 grants no write.
    os.chmod(launcher, 0o755)  # NOSONAR
    info = {
        "CFBundleName": "Harness Device Agent",
        "CFBundleDisplayName": "Harness Device Agent",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "HarnessDeviceAgent",
        "LSUIElement": True,
        "LSMinimumSystemVersion": "13.0",
        "NSAppleEventsUsageDescription": (
            "Harness Device Agent controls applications you authorize."
        ),
    }
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(info, stream)
    return {"app": str(app_path), "launcher": str(launcher)}


def install_service(*, home=None, root=ROOT, load=True):
    """Write a user LaunchAgent that keeps the agent running after login."""
    if sys.platform != "darwin":
        raise ValueError("The launchd service installs only on macOS")
    home = Path(home) if home is not None else Path.home()
    agents = home / "Library" / "LaunchAgents"
    logs = home / "Library" / "Logs" / "HarnessAgent"
    agents.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    plist_path = agents / (BUNDLE_ID + ".plist")
    agent_bin = Path(root) / "bin" / "harness-agent"
    document = {
        "Label": BUNDLE_ID,
        "ProgramArguments": [str(agent_bin), "run"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(logs / "agent.stdout.log"),
        "StandardErrorPath": str(logs / "agent.stderr.log"),
        "ProcessType": "Interactive",
    }
    with plist_path.open("wb") as stream:
        plistlib.dump(document, stream)
    os.chmod(plist_path, 0o600)
    loaded = False
    detail = "not loaded"
    if load and shutil.which("launchctl"):
        domain = f"gui/{os.getuid()}"
        completed = subprocess.run(
            ["launchctl", "bootstrap", domain, str(plist_path)],
            capture_output=True, text=True, timeout=15,
        )
        if completed.returncode == 0:
            loaded = True
            detail = "loaded"
        else:
            # A second install may find the job already bootstrapped.
            existing = subprocess.run(
                ["launchctl", "print", f"{domain}/{BUNDLE_ID}"],
                capture_output=True, text=True, timeout=15,
            )
            if existing.returncode == 0:
                subprocess.run(
                    ["launchctl", "bootout", f"{domain}/{BUNDLE_ID}"],
                    capture_output=True, text=True, timeout=15,
                )
                again = subprocess.run(
                    ["launchctl", "bootstrap", domain, str(plist_path)],
                    capture_output=True, text=True, timeout=15,
                )
                loaded = True
                detail = "reloaded" if again.returncode == 0 else "already loaded"
            else:
                detail = (completed.stderr or completed.stdout or "launchctl failed").strip()[-300:]
    return {"plist": str(plist_path), "loaded": loaded, "detail": detail}


def install(*, home=None, app=True, service=False, load_service=True, build=True, force=False):
    """Install helper, app bundle and optionally the launchd agent."""
    home = Path(home) if home is not None else Path.home()
    result = {"platform": "macos", "install_root": str(default_install_root(home))}
    result["helper"] = build_helper(home=home, force=force) if build else {"built": False}
    if app:
        result["bundle"] = create_app_bundle(home=home)
    if service:
        result["service"] = install_service(home=home, load=load_service)
    result["next"] = (
        "Run `bin/harness-agent register --hub <URL>` then grant Accessibility and "
        "Screen Recording to Harness Device Agent in System Settings."
    )
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-app", action="store_true")
    parser.add_argument("--service", action="store_true")
    parser.add_argument("--no-load", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(install(app=not args.no_app, service=args.service,
                             load_service=not args.no_load, force=args.force),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
