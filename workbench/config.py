"""Owner-managed configuration. Browser requests never supply commands or paths."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess

IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def private_dir(path):
    path = Path(path).expanduser().absolute()
    if path.is_symlink():
        raise ValueError("State directory must not be a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_uid != os.getuid():
        raise ValueError("State directory must belong to the current user")
    path.chmod(0o700)
    return path.resolve()


def write_private(path, data):
    temporary = path.with_name(path.name + "." + secrets.token_hex(6) + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            temporary.chmod(0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def planner_provider(harness_root):
    """Explicit free planner route with no file-writing or shell tool catalog."""
    return {"name": "FCC planner · Nemotron free (read-only)",
            "argv": [str(Path(harness_root).resolve() / "bin/harness"), "run", "--profile", "workspace",
                     "--model", "nemotron", "--max-turns", "6", "--only-tools", "Read"],
            "prompt_style": "fcc", "cost_class": "free",
            "model": "nvidia/nemotron-3-super-120b-a12b:free", "cooldown_seconds": 900}


def read_config(path):
    path = Path(path).expanduser().resolve(strict=True)
    if path.stat().st_size > 128 * 1024:
        raise ValueError("Configuration exceeds 128 KiB")
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("Expected workbench configuration version 1")
    projects = value.get("projects")
    if not isinstance(projects, dict) or not 1 <= len(projects) <= 32:
        raise ValueError("Configure 1..32 projects")
    for key, project in projects.items():
        identifier(key)
        root = Path(project["path"]).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Project path must be a directory")
        project["path"] = str(root)
    for group in ("providers", "commands"):
        if not isinstance(value.get(group), dict):
            raise ValueError(f"Missing {group} mapping")
        for key, item in value[group].items():
            identifier(key)
            argv = item.get("argv")
            if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) and "\0" not in arg for arg in argv):
                raise ValueError("Command argv must be a nonempty array of strings")
            if group == "providers" and item.get("cost_class") not in {"free", "subscription"}:
                raise ValueError("Only explicitly free or existing subscription providers are supported")
    if type(value.get("max_running", 2)) is not int or not 1 <= value.get("max_running", 2) <= 4:
        raise ValueError("max_running must be 1..4")
    return value


def initialize(state_dir, harness_root):
    """Create a safe demonstration project and editable owner configuration once."""
    state = private_dir(state_dir)
    config_path = state / "config.json"
    if config_path.exists():
        return config_path
    demo = state / "demo"
    demo.mkdir(mode=0o700, exist_ok=False)
    (demo / "README.md").write_text("# Workbench sandbox project\n\nThis is a demonstration Git repository, not an OS sandbox.\n")
    for args in (["init", "-q"], ["add", "README.md"],
                 ["-c", "commit.gpgsign=false", "-c", "user.name=Workbench", "-c", "user.email=workbench@localhost", "commit", "-qm", "Initialize demonstration workspace"]):
        subprocess.run(["git", "-C", str(demo), *args], check=True, capture_output=True, timeout=20)
    executable = lambda name: shutil.which(name) or name
    harness = str(Path(harness_root).expanduser().resolve() / "bin" / "harness")
    model = "opencode/mimo-v2.6-flash-free"
    opencode_policy = json.dumps({
        "share": "disabled", "model": model, "small_model": model,
        "enabled_providers": ["opencode"],
        "provider": {"opencode": {"whitelist": ["mimo-v2.6-flash-free"]}},
        "compaction": {"auto": False}, "default_agent": "build",
        "agent": {name: {"model": model} for name in
                  ("build", "plan", "general", "explore", "title", "summary", "compaction")},
    })
    # Keep this anonymous free profile separate from the owner's native OpenCode
    # configuration and credentials. These are child-process paths, not an OS
    # sandbox; system-managed settings and workspace instructions still apply.
    provider_root = private_dir(private_dir(state / "providers") / "opencode")
    opencode_env = {
        key: str(private_dir(provider_root / name))
        for key, name in {
            "HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
            "XDG_CACHE_HOME": "cache", "XDG_STATE_HOME": "state",
        }.items()
    }
    opencode_env.update({
        "OPENCODE_AUTO_SHARE": "false", "OPENCODE_DISABLE_AUTOUPDATE": "true",
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1", "OPENCODE_CONFIG_CONTENT": opencode_policy,
    })
    providers = {
        "fcc": {"name": "Free Claude · North", "argv": [harness, "run", "--profile", "workspace", "--model", "north", "--max-turns", "12"], "prompt_style": "fcc", "cost_class": "free", "model": "cohere/north-mini-code:free", "cooldown_seconds": 900},
        "fcc-planner": planner_provider(harness_root),
        "opencode": {"name": "OpenCode · MiMo free", "argv": [executable("opencode"), "run", "--pure", "--format", "json", "--title", "Workbench task", "--model", "opencode/mimo-v2.6-flash-free"], "prompt_style": "opencode", "cost_class": "free", "model": "opencode/mimo-v2.6-flash-free", "cooldown_seconds": 900,
                     "env": opencode_env},
        "agy": {"name": "agy · existing account", "argv": [executable("agy"), "--model", "gemini-3.8-flash-low", "--mode", "accept-edits", "--output-format", "json", "--print-timeout", "600s"], "prompt_style": "agy", "cost_class": "subscription", "model": "gemini-3.8-flash-low", "cooldown_seconds": 900, "env": {"AGY_CLI_DISABLE_AUTO_UPDATE": "true"}},
    }
    commands = {
        "shell": {"name": "Shell", "argv": ["/bin/bash"]},
        "fcc": {"name": "Free Claude", "argv": [harness, "interactive", "--profile", "workspace", "--model", "north"]},
        "opencode": {"name": "OpenCode", "argv": ["/usr/bin/env", *[f"{key}={value}" for key, value in opencode_env.items()], executable("opencode"), "--pure", "--model", "opencode/mimo-v2.6-flash-free"]},
        "agy": {"name": "agy", "argv": [executable("agy"), "--model", "gemini-3.8-flash-low"]},
    }
    value = {"version": 1, "max_running": 2, "projects": {"demo": {"name": "Welcome workspace", "path": str(demo)}}, "providers": providers, "commands": commands}
    write_private(config_path, json.dumps(value, indent=2) + "\n")
    return config_path
