"""Small opt-in task recipes. Constraints are ceilings, never permissions."""
from __future__ import annotations

import copy
import hashlib
import json

RECIPES = {
    "reverse-prompts": {
        "description": "Discover or render one of the six pinned REA workflows without executing its investigation steps.",
        "profile": "reverse-extended", "mode": "read",
        "only_tools": ["mcp__rea_extended__rea_prompt", "mcp__rea_extended__rea_result"],
        "skills": [], "timeout": 180, "max_turns": 8,
        "acceptance": "Return the selected workflow and its source/version; distinguish prompt guidance from available engines and completed analysis. Do not execute suggested operations."},
    "project-onboarding": {
        "description": "Explain a scoped project workflow from source and propose a short exercise without changing files.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["project-onboarding"], "timeout": 240, "max_turns": 12,
        "acceptance": "Tie explanations to inspected source, identify prerequisites and unknowns, and provide one bounded exercise with independently checkable outcomes. Do not claim learner mastery, execute commands, change files or grant acceptance."},
    "reverse-capabilities": {
        "description": "Inspect the pinned REA catalog and selected workflow guidance without opening a target or invoking an engine.",
        "profile": "reverse-extended", "mode": "read",
        "only_tools": ["mcp__rea_extended__rea_catalog"],
        "skills": ["reverse-engineer-anything"], "timeout": 180, "max_turns": 8,
        "acceptance": "Name the installed catalog operations relevant to the supplied target and separate required dependencies from verified availability. Do not claim target analysis or run engines."},
    "reverse-engineer-anything": {
        "description": "Investigate an explicitly authorized application or artifact with on-demand REA schemas and retained evidence.",
        "profile": "reverse-extended", "mode": "act",
        "only_tools": ["mcp__rea_extended__rea_catalog", "mcp__rea_extended__rea_execute", "mcp__rea_extended__rea_result", "mcp__rea_extended__rea_prompt"],
        "skills": ["reverse-engineer-anything"], "timeout": 600, "max_turns": 20,
        "acceptance": "Stay within the declared targets and actions; cite retained hashes and evidence, distinguish observations from inferences, disclose missing engines and coverage, and leave independent acceptance to the host."},
    "acestream-protocol-study": {
        "description": "Build an evidence-backed, bounded protocol map from an authorized local AceStream build and supplied offline captures using Ghidra static analysis.",
        "profile": "acestream-study", "mode": "act",
        "only_tools": ["mcp__rea_extended__rea_catalog", "mcp__rea_extended__rea_execute", "mcp__rea_extended__rea_result", "mcp__rea_extended__rea_prompt"],
        "skills": ["acestream-protocol-study"], "timeout": 1800, "max_turns": 36,
        "acceptance": "Use only static analysis of the explicitly authorized local target and offline inspection of supplied captures; this recipe cannot execute or attach to targets, capture processes, or contact peers/services. Do not bypass authentication, encryption, DRM or access controls. Return a finite coverage matrix, target/capture hashes, retained REA result IDs and evidence pointers; separate static observations, offline capture observations, inferences and unknowns. Never claim exhaustive protocol coverage from incomplete evidence; provide a handoff suitable for independent AceProxy review, without implementing changes."},
    "reverse-javascript": {
        "description": "Investigate a captured JavaScript/Electron application with bounded REA evidence views.",
        "profile": "reverse", "mode": "read",
        "only_tools": ["mcp__rea__rea_analyze", "mcp__rea__rea_read_result", "mcp__rea__rea_trace", "mcp__rea__rea_compare"],
        "skills": ["reverse-javascript"], "timeout": 480, "max_turns": 20,
        "acceptance": "Identify retained result hashes and source locations; distinguish static observations, inferences, coverage limits and unknowns. No runtime or reconstruction acceptance without separate tests."},
    "evidence-diagnosis": {
        "description": "Find failures in a retained text snapshot without filling context with the entire log.",
        "profile": "evidence", "mode": "read",
        "only_tools": ["mcp__evidence__evidence_index", "mcp__evidence__evidence_search", "mcp__evidence__evidence_read"],
        "skills": ["engineering-diagnosis"], "timeout": 240, "max_turns": 12,
        "acceptance": "Cite source hashes and exact ranges; distinguish matched excerpts from complete inspection and hypotheses from observed failures."},
    "review-spec": {
        "description": "Check numbered requirements and supported provider behavior against an explicit candidate.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["spec-conformance"], "timeout": 240, "max_turns": 12,
        "acceptance": "Return a requirement-by-requirement coverage ledger with candidate evidence, declared provider coverage and explicit unverified items."},
    "native-presentation": {
        "description": "Create and inspect editable PowerPoint charts, tables and text from supplied data.",
        "profile": "artifacts", "mode": "act",
        "only_tools": ["mcp__artifacts__artifact_create", "mcp__artifacts__artifact_inspect"],
        "skills": ["document-delivery"], "timeout": 300, "max_turns": 12,
        "acceptance": "Verify slide text, table cells and chart series against supplied data; disclose whether independent rendering and visual review were performed."},
    "structured-diagram": {
        "description": "Create a bounded grid, sequence, deployment or before/after diagram from supplied relationships.",
        "profile": "artifacts", "mode": "act", "only_tools": ["mcp__artifacts__artifact_diagram"],
        "skills": ["static-diagrams"], "timeout": 180, "max_turns": 8,
        "acceptance": "Preserve supplied relationships and phase membership; return the saved SVG/HTML and distinguish structural validation from visual review."},
    "repository-diagnosis": {
        "description": "Trace a reported defect to source evidence without changing files.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["engineering-diagnosis"], "timeout": 180, "max_turns": 8,
        "acceptance": "Cite observed source locations, separate reproduced facts from hypotheses, and make no changes."},
    "repository-research": {
        "description": "Investigate existing code and dependencies before recommending a bounded implementation.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["repository-research"], "timeout": 240, "max_turns": 12,
        "acceptance": "Support the reuse, extend or build recommendation with source evidence, identify unsearched scope, and propose behavior checks without claiming execution or changing files."},
    "learning-review": {
        "description": "Review supplied run evidence for a reusable lesson without changing instructions or accepting results.",
        "profile": "workspace", "mode": "read", "only_tools": ["Read", "Glob", "Grep"],
        "skills": ["learning-review"], "timeout": 240, "max_turns": 12,
        "acceptance": "Trace each proposed lesson to supplied evidence, distinguish observations from hypotheses, and state applicability and limits without modifying memory, instructions or acceptance records."},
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


def discover(*, query: str = "", limit: int = 10, offset: int = 0, profiles=None) -> dict:
    matches = [get(name) for name in sorted(RECIPES)
               if (profiles is None or RECIPES[name]["profile"] in profiles)
               and query.casefold() in (name + " " + RECIPES[name]["description"]).casefold()]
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
