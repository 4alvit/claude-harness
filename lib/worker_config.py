"""Bounded worker MCP configuration loading with explicit transport policy.

Validation describes transport and process inputs, not trust in an executable.
Callers must preserve the returned snapshot through filtering and launch.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat

GRAPHIFY_ENDPOINT = "https://api.graphify.com/mcp"
GRAPHIFY_SERVER = {"type": "http", "url": GRAPHIFY_ENDPOINT}

MAX_CONFIG_BYTES = 64 * 1024
_SERVER_FIELDS = {"command", "args", "env", "type"}
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Worker MCP configuration must not contain duplicate JSON keys")
        result[key] = value
    return result


def _constant(value):
    raise ValueError("Worker MCP configuration must contain standard JSON values")


def _process_string(value):
    if not isinstance(value, str) or "\0" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def load(path: Path, expected_servers) -> dict:
    """Return one validated snapshot; failures never include configuration data."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Worker MCP configuration must be a regular non-symlink file")
            if info.st_size > MAX_CONFIG_BYTES:
                raise ValueError("Worker MCP configuration exceeds 64 KiB")
            raw = source.read(MAX_CONFIG_BYTES + 1)
    except OSError:
        raise ValueError("Worker MCP configuration must be a readable regular non-symlink file") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError("Worker MCP configuration exceeds 64 KiB")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Worker MCP configuration must contain valid UTF-8 JSON") from None
    if not isinstance(value, dict) or set(value) != {"mcpServers"}:
        raise ValueError("Worker MCP configuration must contain only an mcpServers object")
    servers = value["mcpServers"]
    if not isinstance(servers, dict):
        raise ValueError("Worker MCP configuration mcpServers must be an object")
    if set(servers) != set(expected_servers):
        raise ValueError("Worker MCP configuration must contain exactly the reviewed servers")
    for name, server in servers.items():
        if name == "graphify":
            if server != GRAPHIFY_SERVER:
                raise ValueError("Graphify must use the reviewed HTTPS MCP endpoint without inline credentials or transport overrides")
            continue
        if not isinstance(server, dict) or set(server) - _SERVER_FIELDS:
            raise ValueError("Worker MCP server accepts only command, args, env and type fields")
        if server.get("type", "stdio") != "stdio":
            raise ValueError("Worker MCP server transport must be local stdio")
        command = server.get("command")
        if not _process_string(command) or not command.strip():
            raise ValueError("Worker MCP server must specify a nonempty local command")
        arguments = server.get("args", [])
        if not isinstance(arguments, list) or any(not _process_string(item) for item in arguments):
            raise ValueError("Worker MCP arguments must be an array of UTF-8 strings without NUL")
        environment = server.get("env", {})
        if (not isinstance(environment, dict)
                or any(not _ENV_NAME.fullmatch(key) or not _process_string(item)
                       for key, item in environment.items())):
            raise ValueError("Worker MCP environment must contain valid names and UTF-8 string values without NUL")
    return value
