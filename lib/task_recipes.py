"""Small opt-in task recipes. Constraints are ceilings, never permissions."""
from __future__ import annotations

import copy
import hashlib
import json

RECIPES = {
    "repository-diagnosis": {
        "description": "Trace a reported defect to source evidence without changing files.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["engineering-diagnosis"], "timeout": 180, "max_turns": 8,
        "acceptance": "Cite observed source locations, separate reproduced facts from hypotheses, and make no changes."},
    "review-code": {
        "description": "Review specified candidate files for actionable defects with exact source evidence.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["code-review"], "timeout": 240, "max_turns": 12,
        "acceptance": "Identify only supported actionable defects; cite candidate paths and lines, and state uninspected scope."},
    "simplify-code": {
        "description": "Simplify a bounded code area while preserving behavior and public contracts.",
        "profile": "workspace", "mode": "edit", "only_tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"],
        "skills": ["code-simplification"], "timeout": 600, "max_turns": 20,
        "acceptance": "Preserve observable behavior and public contracts; provide meaningful validation and the resulting diff."},
    "public-research": {
        "description": "Research a bounded question using primary public sources.",
        "profile": "research", "mode": "read", "only_tools": ["mcp__web__web_search", "mcp__web__web_fetch"],
        "skills": ["web-research"], "timeout": 240, "max_turns": 10,
        "acceptance": "Support material claims with retrieved primary sources, dates and explicit uncertainty."},
    "document-draft": {
        "description": "Create and inspect a basic office or PDF document from supplied content.",
        "profile": "artifacts", "mode": "act", "only_tools": ["mcp__artifacts__artifact_create", "mcp__artifacts__artifact_inspect"],
        "skills": ["document-delivery"], "timeout": 300, "max_turns": 12,
        "acceptance": "Create the requested file, inspect its actual contents, and distinguish structural checks from visual review."},
    "static-diagram": {
        "description": "Create a self-contained HTML or SVG diagram in an isolated code worktree.",
        "profile": "workspace", "mode": "edit", "only_tools": ["Read", "Write"],
        "skills": ["static-diagrams"], "timeout": 240, "max_turns": 10,
        "acceptance": "Create readable self-contained HTML/SVG without scripts or remote assets; inspect source and disclose visual checks performed."},
}


def get(name: str) -> dict:
    if not isinstance(name, str) or name not in RECIPES:
        raise ValueError("Unknown task recipe; discover the local recipes first")
    recipe = {"name": name, **copy.deepcopy(RECIPES[name])}
    recipe["sha256"] = hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return recipe


def discover(*, query: str = "", limit: int = 10, offset: int = 0) -> dict:
    matches = [get(name) for name in sorted(RECIPES)
               if query.casefold() in (name + " " + RECIPES[name]["description"]).casefold()]
    page = matches[offset:offset + limit]
    return {"recipes": page, "next_offset": offset + len(page) if offset + len(page) < len(matches) else None,
            "automatically_injected": False}


def resolve(name, *, profile, mode, only_tools, skills, timeout, max_turns) -> tuple[dict, dict | None]:
    """Resolve omitted values; reject every explicit widening of a recipe."""
    recipe = get(name) if name is not None else None
    if recipe:
        for key, value in (("profile", profile), ("mode", mode)):
            if value is not None and value != recipe[key]:
                raise ValueError(f"Recipe fixes {key}; submit without the recipe for a different capability")
        if only_tools is not None and (not isinstance(only_tools, (list, tuple)) or not set(only_tools).issubset(recipe["only_tools"])):
            raise ValueError("Explicit tools may narrow a recipe but cannot add capabilities")
        if skills is not None and (not isinstance(skills, (list, tuple)) or not set(skills).issubset(recipe["skills"])):
            raise ValueError("Explicit skills may narrow a recipe; choose a separate job for other workflows")
        for key, value in (("timeout", timeout), ("max_turns", max_turns)):
            if value is not None and (type(value) not in (int, float) or value > recipe[key]):
                raise ValueError(f"Explicit {key} exceeds the recipe ceiling")
    defaults = recipe or {"profile": "workspace", "mode": "read", "only_tools": None, "skills": [], "timeout": 600, "max_turns": 20}
    values = {key: defaults[key] if value is None else value for key, value in (
        ("profile", profile), ("mode", mode), ("only_tools", only_tools), ("skills", skills),
        ("timeout", timeout), ("max_turns", max_turns))}
    return values, recipe
