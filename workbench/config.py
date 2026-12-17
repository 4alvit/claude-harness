"""Owner-managed configuration. Browser requests never supply commands or paths."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

from lib.execution_backend import native_model, native_runtime_check, resolve_settings, validate_native_profile

IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")
PUBLIC_HOSTNAME = re.compile(
    r"(?=.{1,253}\Z)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)*"
    r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\Z")


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def validate_public_origin(value):
    """Return a canonical https origin for an HTTPS reverse proxy, or None."""
    if value is None:
        return None
    message = "public_origin must be an exact https origin without credentials, path, query or fragment"
    if (not isinstance(value, str) or not value or any(char in value for char in "?#@")
            or any(ord(char) <= 32 or ord(char) == 127 for char in value) or value.endswith(":")):
        raise ValueError(message)
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError(message) from None
    host = parsed.hostname
    if (parsed.scheme != "https" or not host or parsed.path or not PUBLIC_HOSTNAME.fullmatch(host)
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError(message)
    netloc = host.lower() if port in (None, 443) else f"{host.lower()}:{port}"
    return "https://" + netloc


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


def harness_script(config):
    """Locate the fixed harness entry point, including a pinned Python prefix."""
    argv = config["argv"]
    executable = Path(argv[0])
    if (len(argv) > 1 and executable.is_absolute()
            and re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", executable.name)):
        executable = Path(argv[1])
    if not executable.is_absolute() or executable.name != "harness" or executable.parent.name != "bin":
        raise ValueError("Harness evidence requires the configured absolute bin/harness executable")
    return executable


def native_providers(harness_root):
    """Bounded jobs and planning share the native harness execution boundary."""
    argv = [sys.executable, str(Path(harness_root).resolve() / "bin/harness"), "run",
            "--backend", "claude-native", "--auth", "subscription",
            "--profile", "workspace", "--model", "sonnet"]
    base = {"prompt_style": "harness", "cost_class": "subscription", "model": "sonnet",
            "cooldown_seconds": 900, "required_executable": "claude"}
    return {
        "claude-native": {**base, "name": "Claude · existing subscription", "role": "worker",
                          "argv": [*argv, "--max-turns", "12"]},
        "claude-native-planner": {**base, "name": "Claude planner · read-only", "role": "planner",
                                  "argv": [*argv, "--max-turns", "6", "--only-tools", "Read"]},
    }


def require_native_runtime():
    runtime = native_runtime_check()
    if not runtime["compatible"]:
        missing = ", ".join(runtime["missing_process_controls"])
        raise ValueError(runtime["requirement"] + ("; missing: " + missing if missing else ""))


def validate_installation(config, harness_root):
    """Never silently reuse FCC routes after a native-only installation."""
    settings = resolve_settings(Path(harness_root))
    if settings["backend"] != "claude-native":
        return
    require_native_runtime()
    if settings["auth"] != "subscription":
        raise ValueError("Native API authentication is supported by the CLI/MCP runner; "
                         "Workbench currently requires a Claude subscription installation")
    if config.get("backend") != "claude-native":
        raise ValueError("This Workbench configuration belongs to another backend. "
                         "Run bin/workbench init --state-dir /new/private/path for a native instance; "
                         "the existing configuration is preserved")
    for provider in config["providers"].values():
        if provider.get("prompt_style") != "harness" or provider.get("cost_class") != "subscription":
            raise ValueError("Native Workbench providers require explicit harness subscription routing")
        validate_native_argv(provider["argv"], harness_root, "run")
    for name, command in config["commands"].items():
        if name == "shell":
            argv = command["argv"]
            if argv[0] not in {"/bin/bash", "/bin/zsh"} or any(arg not in {"-l", "-i", "-il", "-li"} for arg in argv[1:]):
                raise ValueError("Native Workbench shell command must be a local interactive shell")
        else:
            validate_native_argv(command["argv"], harness_root, "interactive")


def validate_native_argv(argv, harness_root, command):
    """Reject backend relabeling and executable/flag overrides in native routes."""
    expected = str(Path(harness_root).resolve() / "bin/harness")
    if (len(argv) < 3 or not Path(argv[0]).is_absolute()
            or not re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", Path(argv[0]).name)
            or argv[1:3] != [expected, command]):
        raise ValueError("Native Workbench routes require explicit Python and this installation's bin/harness")
    allowed = {"--backend", "--auth", "--profile", "--model", "--only-tools", "--skill"}
    if command == "run":
        allowed.add("--max-turns")
    if len(argv[3:]) % 2:
        raise ValueError("Native Workbench route flags must have explicit values")
    flags = {}
    for flag, value in zip(argv[3::2], argv[4::2]):
        if flag not in allowed or (flag in flags and flag != "--skill"):
            raise ValueError("Native Workbench routes cannot override executables or repeat flags")
        flags[flag] = value
    if flags.get("--backend") != "claude-native" or flags.get("--auth") != "subscription":
        raise ValueError("Native Workbench routes require explicit --backend claude-native --auth subscription")
    if argv[3::2].count("--skill") > 8:
        raise ValueError("Native Workbench routes allow at most eight explicit skills")
    turns = flags.get("--max-turns")
    if turns is not None and (not re.fullmatch(r"[0-9]{1,3}", turns) or not 1 <= int(turns) <= 100):
        raise ValueError("Native Workbench max-turns must be between 1 and 100")
    native_model(flags.get("--model"))
    validate_native_profile(flags.get("--profile", "workspace"))


NATIVE_ENV_KEYS = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                   "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")


def native_auth_environment(environment):
    """Forward runtime credentials/transport transiently, never into config or jobs."""
    return {key: environment[key] for key in NATIVE_ENV_KEYS if key in environment}


def planner_provider(harness_root):
    """Explicit free planner route with no file-writing or shell tool catalog."""
    return {"name": "FCC planner · Nemotron free (read-only)",
            "argv": [str(Path(harness_root).resolve() / "bin/harness"), "run", "--profile", "workspace",
                     "--model", "nemotron", "--max-turns", "6", "--only-tools", "Read"],
            "prompt_style": "fcc", "cost_class": "free", "role": "planner",
            "model": "nvidia/nemotron-3-super-120b-a12b:free", "cooldown_seconds": 900}


def read_config(path):
    path = Path(path).expanduser().resolve(strict=True)
    if path.stat().st_size > 128 * 1024:
        raise ValueError("Configuration exceeds 128 KiB")
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("Expected workbench configuration version 1")
    if value.get("backend", "fcc") not in {"fcc", "claude-native"}:
        raise ValueError("Workbench backend must be fcc or claude-native")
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
    pool = value.get("coordinator_state_dir")
    if pool is not None:
        if not isinstance(pool, str) or "\0" in pool or not pool.strip():
            raise ValueError("coordinator_state_dir must be a nonempty text path")
        path = Path(pool).expanduser()
        if not path.is_absolute():
            raise ValueError("coordinator_state_dir must be an absolute path")
        value["coordinator_state_dir"] = str(path)
    if "public_origin" in value:
        value["public_origin"] = validate_public_origin(value["public_origin"])
    if "pr_repair" in value:
        from .pr_repair import validate_pr_repair
        value["pr_repair"] = validate_pr_repair(value["pr_repair"])
    return value


def initialize(state_dir, harness_root):
    """Create a safe demonstration project and editable owner configuration once."""
    settings = resolve_settings(Path(harness_root))
    if settings["backend"] == "claude-native":
        require_native_runtime()
    state = private_dir(state_dir)
    config_path = state / "config.json"
    if config_path.exists():
        return config_path
    if settings["backend"] == "claude-native" and settings["auth"] != "subscription":
        raise ValueError("Native API authentication is supported by the CLI/MCP runner; "
                         "Workbench currently requires a Claude subscription installation")
    demo = state / "demo"
    demo.mkdir(mode=0o700, exist_ok=False)
    (demo / "README.md").write_text("# Workbench sandbox project\n\nThis is a demonstration Git repository, not an OS sandbox.\n")
    for args in (["init", "-q"], ["add", "README.md"],
                 ["-c", "commit.gpgsign=false", "-c", "user.name=Workbench", "-c", "user.email=workbench@localhost", "commit", "-qm", "Initialize demonstration workspace"]):
        subprocess.run(["git", "-C", str(demo), *args], check=True, capture_output=True, timeout=20)
    executable = lambda name: shutil.which(name) or name
    harness = str(Path(harness_root).expanduser().resolve() / "bin" / "harness")
    if settings["backend"] == "claude-native":
        value = {"version": 1, "backend": "claude-native", "max_running": 2,
                 "coordinator_state_dir": str(Path(harness_root).expanduser().resolve() / ".state/coordinator"),
                 "projects": {"demo": {"name": "Welcome workspace", "path": str(demo)}},
                 "providers": native_providers(harness_root),
                 "commands": {
                     "shell": {"name": "Shell", "argv": ["/bin/bash"]},
                     "claude-native": {"name": "Claude · native harness", "argv": [sys.executable, harness, "interactive",
                         "--backend", "claude-native", "--auth", "subscription", "--profile", "workspace",
                         "--model", "sonnet"]},
                 }}
        write_private(config_path, json.dumps(value, indent=2) + "\n")
        return config_path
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
        "fcc": {"role": "worker", "name": "Free Claude · North", "argv": [harness, "run", "--profile", "workspace", "--model", "north", "--max-turns", "12"], "prompt_style": "fcc", "cost_class": "free", "model": "cohere/north-mini-code:free", "cooldown_seconds": 900},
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
    value = {"version": 1, "max_running": 2,
             "coordinator_state_dir": str(Path(harness_root).expanduser().resolve() / ".state/coordinator"),
             "projects": {"demo": {"name": "Welcome workspace", "path": str(demo)}}, "providers": providers, "commands": commands}
    write_private(config_path, json.dumps(value, indent=2) + "\n")
    return config_path
