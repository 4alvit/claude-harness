#!/usr/bin/env python3
"""Prepare a synthetic native strategy comparison; this never calls a model."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

FIXTURE = '''"""Hours are integers from 0 through 23; intervals are half-open."""


def in_window(hour, start, end):
    """Return whether hour is inside the daily tariff window; equal endpoints are empty."""
    return start <= hour < end
'''

VERIFIER = '''"""Host-owned exhaustive check, kept outside the worker's source repository."""
from pathlib import Path
import runpy

module = runpy.run_path(str(Path.cwd() / "tariff.py"))
in_window = module["in_window"]
for start in range(24):
    for end in range(24):
        duration = (end - start) % 24
        for hour in range(24):
            expected = (hour - start) % 24 < duration
            actual = in_window(hour, start, end)
            assert type(actual) is bool and actual == expected, (hour, start, end, actual, expected)
print("PASS: 13,824 hourly boundary cases")
'''


def prepare(output, *, model="sonnet", repetitions=2):
    if type(repetitions) is not int or not 1 <= repetitions <= 3:
        raise ValueError("Repetitions must be 1..3")
    if not isinstance(model, str) or model not in {"sonnet", "opus", "haiku"}:
        raise ValueError("Select a native model alias: sonnet, opus or haiku")
    output = Path(output).expanduser().absolute()
    output.mkdir(mode=0o700)  # Never overwrite a prior cohort or its evidence.
    output = output.resolve()
    repo = output / "repo"
    repo.mkdir(mode=0o700)
    (repo / "tariff.py").write_text(FIXTURE, encoding="utf-8")
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    verifier = output / "verify.py"
    verifier.write_text(VERIFIER, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="")
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args],
            env=env, stderr=subprocess.PIPE, text=True, timeout=15).strip()
    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Synthetic fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic overnight-window fixture")
    commit = git("rev-parse", "HEAD")
    spec = {
        "workflow": {
            "task": (
                "Correct in_window in tariff.py for daily windows that may cross midnight. "
                "The hour, start and end inputs are integers 0..23. Windows include start and "
                "exclude end; equal endpoints mean empty. Preserve the API and keep the change "
                "small. Add a concise explanation of overnight handling in the function docstring. "
                "Edit only this repository; do not modify host checks or call other agents."
            ),
            "workdir": str(repo),
            "acceptance_criteria": (
                "Correct Boolean answers for all 24^3 valid inputs, unchanged public API, "
                "concise documentation and no unrelated edits. An independent reviewer "
                "inspects the exact candidate and host-check receipts."
            ),
            "base_commit": commit,
            "implement_model": model,
            "review_model": model,
            "implement_tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"],
            "review_tools": ["Read", "Glob", "Grep"],
            "max_jobs": 2, "max_rounds": 1, "max_turns": 16,
            "per_job_timeout": 180, "total_timeout": 420,
            "checks": [{"id": "all-hourly-inputs", "argv": [sys.executable, "-I", str(verifier)],
                        "timeout_seconds": 20, "required": True}],
        },
        "variants": [{
            "id": "boundary-first",
            "instructions": (
                "Before editing, distinguish ordinary, overnight and empty windows. "
                "Check both endpoints explicitly. Prefer the smallest readable Boolean "
                "expression; retain the original public function name."
            ),
        }],
        "repetitions": repetitions,
        "max_jobs": 4 * repetitions,
        "total_timeout": min(86400, 900 * repetitions),
    }
    spec_path = output / "experiment.json"
    spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return {"output": str(output), "repository": str(repo), "base_commit": commit,
            "spec": str(spec_path), "state_dir": str(output / "pool"),
            "workflow_trials": 2 * repetitions, "reserved_worker_jobs": 4 * repetitions,
            "model_calls": 0, "fixture_only": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory with an existing parent")
    parser.add_argument("--model", choices=("sonnet", "opus", "haiku"), default="sonnet")
    parser.add_argument("--repetitions", type=int, choices=range(1, 4), default=2)
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.output, model=args.model, repetitions=args.repetitions), indent=2))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Could not prepare a fresh cohort ({type(error).__name__}); inspect its directory.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
