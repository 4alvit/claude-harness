#!/usr/bin/env python3
"""Bounded build smoke for the Workbench Harness image; no model calls."""
import json
import os
import subprocess
import sys
import aiohttp


def output(argv):
    return subprocess.check_output(argv, text=True, timeout=30).strip()


def main():
    assert os.getuid() == 1000 and os.getgid() == 1000
    assert sys.version_info >= (3, 11)
    assert aiohttp.__version__ == "3.14.5"
    assert output(["claude", "--version"]).startswith("2.1.267 ")
    assert output(["tmux", "-V"]).startswith("tmux ")
    assert output(["git", "--version"]).startswith("git version ")
    profiles = json.loads(subprocess.check_output(
        [sys.executable, "/opt/harness/bin/harness", "profiles", "--backend", "claude-native"],
        text=True, timeout=60))
    assert isinstance(profiles, dict) and "workspace" in profiles
    print(json.dumps({"runtime": "workbench_image_smoke", "live_model_verified": False}))


if __name__ == "__main__":
    main()
