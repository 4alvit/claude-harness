"""Assemble trusted worker instructions for the capabilities available this run."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat

try:
    from .nofollow import open_directory_component
except ImportError:  # Direct entrypoints also put lib itself on sys.path.
    from nofollow import open_directory_component


PROFILES = frozenset({"kronos", "kronos-forecast", "observe", "desktop", "workspace", "workspace-graphify", "browser", "browsentic", "research", "research-public",
                      "artifacts", "services", "services-write", "graphify", "semantic", "headless", "evidence", "reverse", "reverse-extended", "acestream-study", "full", "mobile", "mobile-observe", "device", "device-observe"})
NATIVE_TOOLS = frozenset({"Read", "Edit", "Write", "Glob", "Grep", "Bash"})
SERVER_SECTIONS = {"kronos": "kronos", "peekaboo": "desktop", "chrome": "browser", "browsentic": "browsentic", "web": "research", "reach": "public-research",
                   "artifacts": "artifacts", "services": "services", "graphify": "graphify", "semantic": "semantic", "headless": "headless", "evidence": "evidence", "rea": "reverse", "rea_extended": "reverse-extended", "artemis": "mobile", "device": "device"}
SECTION_ORDER = ("desktop", "browser", "workspace", "research", "artifacts", "services", "semantic", "headless", "evidence")
MAX_CONTEXT_BYTES = 64 * 1024
REPORT_TOOL = "mcp__reporting__report_result"


def required_sections(profile: str, selected: tuple[str, ...], *, continued_browser: bool = False) -> tuple[str, ...]:
    """Bash in full retains all workflow guards, even with every MCP tool omitted."""
    if profile not in PROFILES:
        raise ValueError("Unknown worker instruction profile")
    sections = set()
    for tool in selected:
        if tool in NATIVE_TOOLS:
            sections.add("workspace")
        elif tool == REPORT_TOOL:
            continue
        else:
            parts = tool.split("__")
            if len(parts) != 3 or parts[0] != "mcp" or not parts[2] or parts[1] not in SERVER_SECTIONS:
                raise ValueError("Tool has no reviewed worker instruction mapping")
            sections.add(SERVER_SECTIONS[parts[1]])
    if profile == "full" and "Bash" in selected:
        sections.update(SECTION_ORDER)
    if profile == "acestream-study":
        sections.add("acestream-study")
    if continued_browser:
        if profile not in {"browser", "full"}:
            raise ValueError("Browser continuation needs a browser-capable profile")
        sections.add("browser")
    return tuple(section for section in (*SECTION_ORDER, "reverse", "reverse-extended", "acestream-study", "mobile", "device", "browsentic", "public-research", "graphify", "kronos") if section in sections)


def _read_source(root: Path, root_fd: int, relative: str) -> tuple[str, dict]:
    path = root / relative
    # Pin every directory: checking resolve() before open would allow a parent
    # symlink swap between the check and the read. Hash exactly the bytes read.
    parent_fd = os.dup(root_fd)
    try:
        parts = Path(relative).parts
        for part in parts[:-1]:
            child_fd = open_directory_component(part, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child_fd
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Worker instructions must be regular files")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                raw = stream.read(MAX_CONTEXT_BYTES + 1)
        finally:
            os.close(fd)
        if not raw.strip() or len(raw) > MAX_CONTEXT_BYTES:
            raise ValueError("Worker instruction file is empty or exceeds 64 KiB")
        content = raw.decode("utf-8")
        if "\x00" in content:
            raise ValueError("Worker instruction file contains a NUL character")
    except (OSError, UnicodeError) as error:
        raise ValueError(f"Cannot load required worker instructions: {relative}") from error
    finally:
        os.close(parent_fd)
    return content, {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                     "utf8_bytes": len(raw)}


def load(root: Path, profile: str, selected: tuple[str, ...], *, continued_browser: bool = False) -> tuple[str, dict]:
    """Return static context and provenance; perform no model, service or tool calls."""
    root = root.resolve(strict=True)
    sections = required_sections(profile, selected, continued_browser=continued_browser)
    sources = ["CLAUDE.md", *(f"instructions/{name}.md" for name in sections)]
    contents, metadata = [], []
    root_fd = open_directory_component(root)
    try:
        for source in sources:
            content, record = _read_source(root, root_fd, source)
            contents.append(content.rstrip())
            metadata.append(record)
    finally:
        os.close(root_fd)
    text = "\n\n".join(contents) + "\n"
    raw = text.encode("utf-8")
    if len(raw) > MAX_CONTEXT_BYTES:
        raise ValueError("Combined worker instructions exceed 64 KiB")
    return text, {"sections": list(sections), "sources": metadata,
                  "utf8_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
