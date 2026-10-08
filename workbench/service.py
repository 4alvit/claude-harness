"""Manage the current user's macOS Workbench service without root privileges."""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

from .config import private_dir

LABEL = "local.claude-harness.workbench"
ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "start", "stop", "status", "uninstall", "install-app", "launch"])
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".local/state/harness-workbench")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This helper manages macOS launchd; see docs/WORKBENCH.md for Linux systemd")
    if args.command == "install-app":
        from .launcher import install_application
        try:
            print(install_application(ROOT, args.state_dir))
        except (OSError, ValueError) as error:
            parser.error(str(error))
        return
    if args.command == "launch":
        from .launcher import launch, show_launch_error
        try:
            launch(ROOT, args.state_dir)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            show_launch_error(args.state_dir, error)
            raise SystemExit(1)
        return
    domain = f"gui/{os.getuid()}"
    target = domain + "/" + LABEL
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    if args.command == "install":
        state = private_dir(args.state_dir)
        if not (state / "config.json").is_file():
            parser.error("Run bin/workbench init first")
        config = {"Label": LABEL, "ProgramArguments": [sys.executable, "-m", "workbench.server", "serve", "--state-dir", str(state)],
                  "WorkingDirectory": str(ROOT), "RunAtLoad": True, "KeepAlive": True,
                  "ThrottleInterval": 10, "Umask": 0o077,
                  "EnvironmentVariables": {"PATH": os.environ.get("PATH", os.defpath)},
                  "StandardOutPath": str(state / "service.stdout.log"), "StandardErrorPath": str(state / "service.stderr.log")}
        plist.parent.mkdir(parents=True, exist_ok=True)
        if plist.is_symlink():
            parser.error("Refusing a symlink at the service plist path")
        if plist.exists() and plistlib.loads(plist.read_bytes()) != config:
            parser.error("Existing service differs; uninstall it before installing another checkout")
        plist.write_bytes(plistlib.dumps(config))
        plist.chmod(0o600)
        result = subprocess.run(["launchctl", "print", target], capture_output=True)
        if result.returncode:
            subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
        print("Workbench service installed. Open http://127.0.0.1:18787")
    elif args.command == "start":
        if subprocess.run(["launchctl", "print", target], capture_output=True).returncode:
            subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
        subprocess.run(["launchctl", "kickstart", target], check=True)
    elif args.command in {"stop", "uninstall"}:
        # bootout, rather than SIGTERM, disables KeepAlive until reinstalled.
        result = subprocess.run(["launchctl", "bootout", target], capture_output=True)
        if result.returncode and subprocess.run(["launchctl", "print", target], capture_output=True).returncode == 0:
            raise RuntimeError("Could not stop the Workbench service")
        if args.command == "uninstall":
            plist.unlink(missing_ok=True)
        print("Workbench service stopped; state and tmux sessions are preserved")
    else:
        result = subprocess.run(["launchctl", "print", target], capture_output=True, text=True)
        if result.returncode:
            print("Workbench service is not loaded")
            raise SystemExit(1)
        for key in ("state =", "pid =", "last exit code ="):
            line = next((line.strip() for line in result.stdout.splitlines() if line.strip().startswith(key)), None)
            if line:
                print(line)


if __name__ == "__main__":
    main()
