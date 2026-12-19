#!/usr/bin/env python3
"""Prepare Claude Code state, skill links and workspace instructions in the Pod."""
import json
import os
import sys
from pathlib import Path

ONBOARDING_VERSION = "2.1.346"
WORKSPACE = "/var/lib/harness-workbench/workspace"


def prepare(home: Path, workspace: Path, skills_root: Path, agents_source: Path) -> dict:
    claude = home / ".claude"
    claude.mkdir(mode=0o700, parents=True, exist_ok=True)
    claude.chmod(0o700)
    run = claude / "run"
    run.mkdir(mode=0o700, exist_ok=True)
    run.chmod(0o700)
    settings = claude / "settings.json"
    if not settings.exists():
        settings.write_text(json.dumps({"theme": "dark"}))
        settings.chmod(0o600)
    path = home / ".claude.json"
    try:
        config = json.loads(path.read_text())
    except FileNotFoundError:
        config = {}
    if not isinstance(config, dict):
        raise SystemExit("existing .claude.json is not a JSON object")
    config.setdefault("hasCompletedOnboarding", True)
    config.setdefault("lastOnboardingVersion", ONBOARDING_VERSION)
    config.setdefault("hasSeenAutoModeEntryWarning", True)
    config.setdefault("hasSeenAutoDefaultNotice", True)
    projects = config.setdefault("projects", {})
    if not isinstance(projects, dict):
        raise SystemExit("existing .claude.json projects is not a JSON object")
    project = projects.setdefault(WORKSPACE, {})
    if isinstance(project, dict):
        project.setdefault("hasTrustDialogAccepted", True)
    temporary = path.with_name(".claude.json.prepare")
    temporary.write_text(json.dumps(config, indent=2))
    temporary.chmod(0o600)
    temporary.replace(path)

    skills = claude / "skills"
    skills.mkdir(mode=0o700, exist_ok=True)
    skills.chmod(0o700)
    linked = []
    for skill in sorted(skills_root.iterdir()):
        if not (skill.is_dir() and (skill / "SKILL.md").is_file()):
            continue
        target = os.path.realpath(skill)
        link = skills / skill.name
        if link.is_symlink():
            if os.readlink(link) == target:
                linked.append(skill.name)
                continue
            link.unlink()
        elif link.exists():
            # Keep an owner-provided skill with the same name.
            continue
        os.symlink(target, link)
        linked.append(skill.name)

    # agents_source is the image's own baked instruction file under the workspace root, not a request value:
    # this init script has no network input at all.
    content = agents_source.read_text(encoding="utf-8")  # NOSONAR
    destination = workspace / "AGENTS.md"
    unchanged = (not destination.is_symlink() and destination.is_file()
                 and destination.read_text(encoding="utf-8") == content)
    if not unchanged:
        temporary = destination.with_name(".AGENTS.md.prepare")
        temporary.write_text(content, encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(destination)
    return {"skills": len(linked), "agents": str(destination)}


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit("usage: prepare-claude.py HOME WORKSPACE SKILLS AGENTS.md")
    result = prepare(*(Path(argument) for argument in sys.argv[1:]))
    print(json.dumps(result))
