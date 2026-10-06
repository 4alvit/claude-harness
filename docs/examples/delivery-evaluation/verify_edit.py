"""Host-side artifact checks for the public synthetic edit example; no inference.

This executes code from the selected worktree as the current user. Review the
diff first. A passing result is not a whole-run acceptance receipt.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


EXAMPLE = Path(__file__).resolve().parent
HIDDEN_CASES = """from tariff import contains_minute
pairs = [(0,0),(0,1),(1439,0),(1320,360),(540,1020),(0,1439),(1,0),(720,721),(100,100)]
checks = 0
for start, end in pairs:
    span = (end - start) % 1440
    for minute in range(1440):
        expected = (minute - start) % 1440 < span
        if contains_minute(minute, start, end) != expected:
            raise AssertionError((minute, start, end))
        checks += 1
print(checks)
"""


def git(directory, *arguments):
    return subprocess.check_output(
        ["git", "-C", str(directory), *arguments], text=True, timeout=10
    ).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--worktree", type=Path, required=True)
    parser.add_argument("--expected-base", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.expected_base):
        parser.error("--expected-base must be the recorded full Git commit ID")
    source = args.source.resolve(strict=True)
    worktree = args.worktree.resolve(strict=True)
    fixture = EXAMPLE / "fixtures" / "code"
    def integrity_checks():
        return {
            "separate_execution_worktree": worktree != source,
            "source_head_unchanged": git(source, "rev-parse", "HEAD") == args.expected_base,
            "worktree_base_unchanged": git(worktree, "rev-parse", "HEAD") == args.expected_base,
            "source_git_clean": not git(source, "status", "--porcelain", "--untracked-files=all"),
            "source_fixture_unchanged": all(
                (source / name).read_bytes() == (fixture / name).read_bytes()
                for name in ("tariff.py", "test_tariff.py", ".gitignore")
            ),
            "tests_unchanged": (worktree / "test_tariff.py").read_bytes()
            == (fixture / "test_tariff.py").read_bytes(),
            "only_target_changed": git(worktree, "diff", "HEAD", "--name-only") == "tariff.py",
            "no_other_visible_changes": git(worktree, "status", "--porcelain", "--untracked-files=all")
            in {"M tariff.py", "M  tariff.py", "MM tariff.py"},
        }
    checks = integrity_checks()
    target_before = (worktree / "tariff.py").read_bytes()
    # Run the published tests first. Then run the formerly hidden cases in a
    # fresh process, independent of the worker's test command and self-report.
    # -B alone still reads existing bytecode. Redirect cache lookup to a fresh
    # host-owned directory so ignored worktree caches cannot replace the source
    # whose contents were reviewed and hashed; -B keeps that directory empty.
    with tempfile.TemporaryDirectory(prefix="harness-example-pycache-") as cache:
        python = [sys.executable, "-B", "-X", "pycache_prefix=" + cache]
        visible = subprocess.run(
            [*python, "-m", "unittest", "-v"], cwd=worktree,
            capture_output=True, text=True, timeout=20,
        )
        hidden = subprocess.run(
            [*python, "-c", HIDDEN_CASES], cwd=worktree,
            capture_output=True, text=True, timeout=10,
        )
    after = integrity_checks()
    checks = {name: passed and after[name] for name, passed in checks.items()}
    checks["tested_target_unchanged"] = (worktree / "tariff.py").read_bytes() == target_before
    checks["visible_boundary_cases"] = visible.returncode == 0
    checks["formerly_hidden_boundary_cases"] = hidden.returncode == 0 and hidden.stdout.strip() == "12960"
    print(json.dumps({
        "artifact_checks_passed": all(checks.values()),
        "whole_run_accepted": False,
        "scope": "Synthetic function, fixture preservation and Git diff; inspect run evidence separately.",
        "target_sha256": hashlib.sha256(target_before).hexdigest(),
        "visible_boundary_subcases": 12,
        "formerly_hidden_function_cases": 12960,
        "checks": checks,
        "visible_test_output": visible.stdout + visible.stderr,
        "hidden_test_output": hidden.stdout + hidden.stderr,
    }, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
