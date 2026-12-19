"""Reviewed exact-tool requirements shared by runner and coordinator.

This describes capabilities; it never grants tools. Catalog membership is still
validated by the selected profile. Native Read is treated as text retrieval;
image tasks must select an image-capable route explicitly or an image tool.
"""
from __future__ import annotations

import copy
import kronos_profile

NATIVE = frozenset({"Read", "Edit", "Write", "Glob", "Grep", "Bash"})
READ_NATIVE = frozenset({"Read", "Glob", "Grep"})
GRAPHIFY_READ_TOOLS = ("list_workspaces", "list_repositories", "graph_stats", "graphify_find", "graphify_node",
                       "graphify_callers", "graphify_callees", "graphify_references", "graphify_trace",
                       "graphify_file_neighbors", "graphify_impact", "graphify_tests_for", "review_status")
READ_NAMES = {
    "kronos": set(kronos_profile.READ_TOOLS),
    "graphify": set(GRAPHIFY_READ_TOOLS),
    "chrome": {"browser_status", "browser_tabs", "browser_snapshot"},
    "browsentic": {"browsentic_status", "page_getPageInfo", "page_extractText"},
    "artifacts": {"artifact_inspect", "artifact_sheet_read"},
    "web": {"web_fetch", "web_search"},
    "reach": {"web_search", "web_fetch", "github_search", "github_read", "youtube_search", "youtube_subtitle"},
    "semantic": {"semantic_outline", "semantic_definition", "semantic_references"},
    "rea": {"rea_analyze", "rea_read_result", "rea_trace", "rea_compare"},
    "rea_extended": {"rea_catalog", "rea_result", "rea_prompt"},
    "evidence": {"evidence_index", "evidence_search", "evidence_read"},
    "headless": {"headless_snapshot"},
    "artemis": {"take_screenshot", "get_ui_hierarchy"},
    "device": {"list_devices", "info", "list_apps", "list_windows", "screenshot", "ui_tree"},
}
IMAGE_NAMES = {"peekaboo": {"see", "image"}, "artifacts": {"artifact_render_pdf"},
               "headless": {"headless_screenshot"}, "artemis": {"take_screenshot"},
               "device": {"screenshot"}}
SERVERS = frozenset({"kronos", "graphify", "peekaboo", "chrome", "browsentic", "artifacts", "web", "reach", "services", "semantic", "headless", "evidence", "rea", "rea_extended", "reporting", "artemis", "device"})


def describe(name: str, profile: str) -> dict:
    if name in NATIVE:
        server = None
        read = name in READ_NATIVE
        image = False
    else:
        parts = name.split("__")
        if len(parts) != 3 or parts[0] != "mcp" or parts[1] not in SERVERS or not parts[2]:
            raise ValueError("Tool has no reviewed capability metadata")
        _, server, operation = parts
        if server == "services":
            from service_profiles import READ_TOOLS
            read = name in READ_TOOLS
        elif server == "peekaboo":
            # The observe server enforces a read-only argument policy. Desktop
            # exposes the same names with broader arguments, so names alone do
            # not make its app/window/menu operations read-only.
            read = profile == "observe"
        else:
            read = operation in READ_NAMES.get(server, set())
        image = operation in IMAGE_NAMES.get(server, set())
    modes = (["read"] if read else [])
    if profile in {"workspace", "workspace-graphify"}:
        modes.append("edit")
    elif profile != "full":
        modes.append("act")
    return {"name": name, "server": server, "requires_image": image,
            "read_only": read, "coordinator_modes": modes}


def requirements(profile: str, selected) -> dict:
    details = [describe(name, profile) for name in selected]
    servers = sorted({item["server"] for item in details if item["server"]})
    # Full-profile Bash and broad REA execution can touch the GUI. Discovery
    # and retained-result reads do not acquire desktop authority or its lock.
    desktop = (bool({"peekaboo", "chrome", "browsentic"}.intersection(servers))
               or (profile == "full" and "Bash" in selected)
               or "mcp__rea_extended__rea_execute" in selected)
    return {"requires_image": any(item["requires_image"] for item in details),
            "mcp_servers": servers, "desktop_lock": desktop,
            "native_cli_mode": "standard" if "graphify" in servers or {"Write", "Glob", "Grep"}.intersection(selected) else "bare"}


def allowed_modes(profile: str, selected) -> list[str]:
    details = [describe(name, profile) for name in selected]
    return [mode for mode in ("read", "edit", "act")
            if all(mode in item["coordinator_modes"] for item in details)]


def filter_config(configuration: dict, profile: str, selected) -> dict:
    needed = requirements(profile, selected)["mcp_servers"]
    servers = configuration.get("mcpServers", {})
    if any(name not in servers for name in needed):
        raise ValueError("Selected tool server is missing from the profile configuration")
    # Never preserve unrelated top-level configuration or injected servers.
    return {"mcpServers": {name: copy.deepcopy(servers[name]) for name in needed}}


def headless_origins(raw: str | None) -> list[str] | None:
    """Normalize only a declared origin allowlist; never serialize URL secrets."""
    import json
    from urllib.parse import urlsplit
    if raw is None:
        return None  # Discovery can work before runtime scope is configured.
    try:
        values = json.loads(raw)
        if not isinstance(values, list) or not 1 <= len(values) <= 8:
            raise ValueError()
        result = []
        for value in values:
            if (not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 for c in value)
                    or '*' in value or '\\' in value):
                raise ValueError()
            url = urlsplit(value)
            if (url.scheme not in {'http', 'https'} or not url.hostname or url.username is not None
                    or url.password is not None or url.path not in {'', '/'} or url.query or url.fragment):
                raise ValueError()
            port = url.port
            host = url.hostname.lower()
            if ':' in host:
                host = '[' + host + ']'
            origin = url.scheme + '://' + host
            if port is not None and port != (443 if url.scheme == 'https' else 80):
                origin += ':' + str(port)
            if origin not in result:
                result.append(origin)
        return result
    except (ValueError, TypeError):
        raise ValueError('Headless origins must be 1–8 exact HTTP(S) origins without credentials, paths, queries or fragments') from None
