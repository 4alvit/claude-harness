"""Read-only diagnostics that never echo configuration or authentication data."""
from pathlib import Path
import stat

from .access import server_health
from .config import read_config
from .network import lan_status
from .runtime import owner_info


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
        read_config(config_path)
        report["config_valid"] = True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        report["errors"].append("Configuration is missing or invalid. Inspect config.json or run bin/workbench init for a new installation.")
    report["ui_built"] = all((root / "workbench/ui/dist" / name).is_file() for name in ("index.html", "app.js", "app.css"))
    if not report["ui_built"]:
        report["errors"].append("UI assets are missing. Run npm ci and npm run build in workbench/ui.")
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
