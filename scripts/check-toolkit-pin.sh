#!/usr/bin/env bash
# Check the pinned toolkit commit without waiting for a CI runner: clone the commit
# the workflow lock pins and run tests/test_toolkit_pin against it.
set -euo pipefail
task_root="$(cd "$(dirname "$0")/.." && pwd)"
task_python="${HARNESS_PYTHON:-python3}"
lock="$task_root/.github/ci-toolkit-workflows.lock.json"

pinned="$("$task_python" -c '
import json, sys
lock = json.load(open(sys.argv[1]))
pins = {source.rsplit("@", 1)[1] for calls in lock["calls"].values() for source in calls.values()}
if len(pins) != 1:
    raise SystemExit(f"the lock pins {sorted(pins)}; expected exactly one commit")
print(lock["upstream"], pins.pop())
' "$lock")"
read -r upstream pin <<<"$pinned"

work="$(mktemp -d "${TMPDIR:-/tmp}/toolkit-pin.XXXXXX")"
trap 'rm -rf "$work"' EXIT
git init -q "$work"
GIT_TERMINAL_PROMPT=0 git -C "$work" fetch -q --depth 1 --no-tags "https://github.com/$upstream" "$pin"
git -C "$work" checkout -q FETCH_HEAD

printf 'pinned %s at %s\n' "$upstream" "$pin"
# GITHUB_ACTIONS=true keeps CI's guard: a clone that cannot answer fails instead of skipping.
CI_TOOLKIT_REPOSITORY="$work" GITHUB_ACTIONS=true "$task_python" "$task_root/tests/test_toolkit_pin.py" -v
