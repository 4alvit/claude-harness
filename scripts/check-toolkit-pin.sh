#!/usr/bin/env bash
# Check the pinned toolkit commit without waiting for a CI runner: clone the commit
# the workflow lock pins and run tests/test_toolkit_pin against it. That module also
# makes the generator from the same commit render the bundles this repository ships.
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
# A server that cannot serve the SHA answers with a branch tip instead.
[[ "$(git -C "$work" rev-parse HEAD)" == "$pin" ]] ||
  { echo "the clone is $(git -C "$work" rev-parse HEAD), not the pinned $pin" >&2; exit 2; }

printf 'pinned %s at %s\n' "$upstream" "$pin"

# The pinned generator needs ruamel.yaml; a throwaway environment gets the version
# and hashes that same commit declares.
generator_python="${HARNESS_GENERATOR_PYTHON:-$task_python}"
if ! "$generator_python" -c 'import ruamel.yaml' 2>/dev/null; then
  [[ -z "${HARNESS_GENERATOR_PYTHON:-}" ]] ||
    { echo "HARNESS_GENERATOR_PYTHON cannot import ruamel.yaml" >&2; exit 2; }
  generator_python="$work/generator/bin/python"
  "$task_python" -m venv "$work/generator"
  CI_TOOLKIT_REPOSITORY="$work" bash "$task_root/scripts/install-pinned-generator.sh" "$generator_python"
fi

# GITHUB_ACTIONS=true keeps CI's guard: a clone that cannot answer fails instead of skipping.
CI_TOOLKIT_REPOSITORY="$work" CI_TOOLKIT_GENERATOR_PYTHON="$generator_python" GITHUB_ACTIONS=true \
  "$task_python" "$task_root/tests/test_toolkit_pin.py" -v
