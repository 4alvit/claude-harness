"""Read-only diagnostics that never echo configuration or authentication data."""
import json
import os
from pathlib import Path
import re
import stat

from .access import server_health
from .config import read_config, validate_installation
from .network import lan_status
from .runtime import owner_info


def _ui_assets_ready(directory):
    """Check the complete split build without opening executable UI content."""
    try:
        # Match the HTTP server's manifest size/name limits. A nonblocking,
        # no-follow open also keeps damaged local builds from hanging doctor.
        fd = os.open(directory / "asset-manifest.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size >= 32768:
                return False
            data = stream.read(32768)
        if len(data) >= 32768:
            return False
        manifest = json.loads(data)
        if not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] != 1:
            return False
        assets = manifest.get("assets")
        if (manifest.get("entry") != "app.js" or not isinstance(assets, list) or not 1 <= len(assets) <= 64
                or not all(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_-]+\.(js|css)", name) for name in assets)):
            return False
        if (len(set(assets)) != len(assets) or not {"app.js", "app.css", "job-detail.css"}.issubset(assets)
                or not any(re.fullmatch(r"job-detail-[a-zA-Z0-9_-]+\.js", name) for name in assets)):
            return False
        # lstat rejects symlinks just as the public asset handler does; special
        # files and empty/incomplete outputs are not usable build artifacts.
        for name in ["index.html", *assets]:
            info = (directory / name).lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
                return False
        return True
    except (OSError, ValueError, RecursionError):
        return False


def diagnose(state, port=18787, *, root=None, config=None):
    state = Path(state).expanduser().absolute()
    root = Path(root) if root else Path(__file__).resolve().parents[1]
    report = {"healthy": False, "state_dir": str(state), "local_url": f"http://127.0.0.1:{port}",
              "config_valid": False, "ui_built": False, "owner_running": False, "server": None,
              "errors": [], "warnings": []}
    try:
        config_path = Path(config) if config else state / "config.json"
        if not stat.S_ISREG(config_path.lstat().st_mode):
            raise ValueError("Configuration must be a regular file")
        value = read_config(config_path)
        validate_installation(value, root)
        report["config_valid"] = True
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        report["errors"].append("Configuration is missing, invalid, or incompatible with the installed backend. Inspect config.json or initialize a separate --state-dir with bin/workbench init.")
    report["ui_built"] = _ui_assets_ready(root / "workbench/ui/dist")
    if not report["ui_built"]:
        report["errors"].append("UI assets or the build manifest are missing, invalid or incomplete. Run npm ci and npm run build in workbench/ui.")
    try:
        owner = owner_info(state)
        report["owner_running"] = owner["running"]
    except (OSError, ValueError):
        report["errors"].append("HTTP owner lock is invalid. Inspect http-owner.lock while the service is stopped.")
        owner = {"running": False, "pid": None}
    report["server"] = server_health(port)
    if not report["server"]:
        report["errors"].append("Workbench health endpoint is unavailable. Start or upgrade the configured service.")
    if report["server"] and (not report["owner_running"] or owner["pid"] != report["server"].get("pid")):
        report["errors"].append("The responding service does not hold this state's owner lock. Check --state-dir and --port.")
    report["lan"] = lan_status(state)
    if not report["lan"].get("healthy"):
        report["errors"].append("LAN configuration or certificate needs attention; see the LAN diagnostics.")
    report["warnings"].append("Provider account readiness and remaining quota are not probed.")
    report["healthy"] = not report["errors"]
    return report


def summary(report):
    lines = ["Workbench ready" if report["healthy"] else "Workbench needs attention",
             f"Local URL: {report['local_url']}", f"State: {report['state_dir']}"]
    if report["server"]:
        lines.append(f"Running version: {report['server']['version']}")
    lan = report["lan"]
    lines.append("LAN: " + (str(lan.get("origin", "configured")) if lan.get("enabled") else "disabled"))
    lines += ["Error: " + message for message in report["errors"]]
    lines += ["LAN: " + message for message in lan.get("errors", []) + lan.get("warnings", [])]
    lines += ["Note: " + message for message in report["warnings"]]
    return "\n".join(lines)
