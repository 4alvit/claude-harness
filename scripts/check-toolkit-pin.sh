#!/usr/bin/env bash
# Check the pinned toolkit commit without waiting for a CI runner: clone the commit
# the workflow lock pins, run tests/test_toolkit_pin against it, and make the pinned
# generator reproduce the bundles this repository commits.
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

# The pinned generator needs ruamel.yaml. Reuse an interpreter that has it, or
# install the version the pinned commit declares into a throwaway environment.
generator_python="${HARNESS_GENERATOR_PYTHON:-}"
if [[ -z "$generator_python" ]] && "$task_python" -c 'import ruamel.yaml' 2>/dev/null; then
  generator_python="$task_python"
fi
if [[ -z "$generator_python" ]]; then
  requirement="$(grep -hoE '^ruamel\.yaml==[0-9.]+' "$work"/.github/requirements*.txt 2>/dev/null | head -n 1 || true)"
  [[ -n "$requirement" ]] || { echo "the pinned commit does not declare its generator requirement" >&2; exit 2; }
  "$task_python" -m venv "$work/generator"
  "$work/generator/bin/python" -m pip install -q --disable-pip-version-check "$requirement"
  generator_python="$work/generator/bin/python"
fi
"$generator_python" -c 'import ruamel.yaml' ||
  { echo "the generator interpreter $generator_python cannot import ruamel.yaml" >&2; exit 2; }

# GITHUB_ACTIONS=true keeps CI's guard: a clone that cannot answer fails instead of skipping.
CI_TOOLKIT_REPOSITORY="$work" CI_TOOLKIT_GENERATOR_PYTHON="$generator_python" GITHUB_ACTIONS=true \
  "$task_python" "$task_root/tests/test_toolkit_pin.py" -v

# The pinned generator must render the bundles and the lock this repository commits.
"$generator_python" "$work/scripts/vendor_workflows.py" "$task_root" --toolkit-repository "$work" --check
