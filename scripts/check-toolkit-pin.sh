#!/usr/bin/env bash
# Check the pinned toolkit commits without waiting for a CI runner: clone every
# commit the workflow lock pins and run tests/test_toolkit_pin against the generator
# one. That module also makes the generator from that commit render the bundles this
# repository ships, reading any older pinned sources from the same checkout.
set -euo pipefail
task_root="$(cd "$(dirname "$0")/.." && pwd)"
task_python="${HARNESS_PYTHON:-python3}"
lock="$task_root/.github/ci-toolkit-workflows.lock.json"

pinned="$("$task_python" -c '
import json, sys
lock = json.load(open(sys.argv[1]))
pins = sorted({source.rsplit("@", 1)[1] for calls in lock["calls"].values() for source in calls.values()})
if not pins:
    raise SystemExit("the lock pins no toolkit commit")
generator = lock["calls"][".github/workflows/tests.yml"]["browser-compatibility"].rsplit("@", 1)[1]
print(lock["upstream"], generator, *[pin for pin in pins if pin != generator])
' "$lock")"
read -r upstream generator others <<<"$pinned"

work="$(mktemp -d "${TMPDIR:-/tmp}/toolkit-pin.XXXXXX")"
trap 'rm -rf "$work"' EXIT
git init -q "$work"
for pin in $generator $others; do
  GIT_TERMINAL_PROMPT=0 git -C "$work" fetch -q --depth 1 --no-tags "https://github.com/$upstream" "$pin"
done
git -C "$work" checkout -q "$generator"
# A server that cannot serve the SHA answers with a branch tip instead.
[[ "$(git -C "$work" rev-parse HEAD)" == "$generator" ]] ||
  { echo "the clone is $(git -C "$work" rev-parse HEAD), not the pinned $generator" >&2; exit 2; }

printf 'pinned %s at %s%s\n' "$upstream" "$generator" "${others:+ (also $others)}"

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
