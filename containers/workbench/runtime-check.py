#!/usr/bin/env python3
"""Bounded build smoke for the Workbench Harness image; no model calls."""
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, "/opt/harness")
import free_claude_code  # noqa: F401 - verifies the pinned FCC package
import workbench.server  # noqa: F401 - verifies copied package and runtime dependencies


def output(argv):
    return subprocess.check_output(argv, text=True, timeout=30).strip()


def main():
    assert os.getuid() == 1000 and os.getgid() == 1000
    assert Path("/opt/harness/workbench/ui/dist/asset-manifest.json").is_file()
    assert output(["claude", "--version"]).startswith("2.1.346 ")
    kubectl_version = json.loads(output(["kubectl", "version", "--client", "-o", "json"]))
    assert kubectl_version["clientVersion"]["gitVersion"] == "v1.37.2"
    assert output(["tmux", "-V"]).startswith("tmux ")
    assert output(["git", "--version"]).startswith("git version ")
    assert output(["/opt/runtime/bin/fcc-server", "--version"]) == "free-claude-code 6.19.72"
    fcc_claude = Path("/opt/runtime/bin/fcc-claude")
    assert fcc_claude.is_file() and os.access(fcc_claude, os.X_OK)
    profiles = json.loads(subprocess.check_output(
        [sys.executable, "/opt/harness/bin/harness", "profiles", "--backend", "fcc"],
        text=True, timeout=60))
    assert isinstance(profiles, dict) and "workspace" in profiles
    reporting = json.loads(output(["/opt/harness/reporting/reporting-mcp", "--check"]))
    assert reporting["compatible"] is True and reporting["tool_names"] == ["report_result"]
    print(json.dumps({"runtime": "workbench_image_smoke", "live_model_verified": False}))


if __name__ == "__main__":
    main()
