#!/usr/bin/env bash
# Install the round-trip YAML library the pinned toolkit generator needs, at the
# version and hashes that commit declares, into the given interpreter.
set -euo pipefail
python="${1:?usage: install-pinned-generator.sh PYTHON}"
toolkit="${CI_TOOLKIT_REPOSITORY:?CI_TOOLKIT_REPOSITORY must name the pinned toolkit checkout}"
requirement="$(sed -n '/^ruamel\.yaml==/,/[^\\]$/p' "$toolkit"/.github/requirements*.txt)"
[[ -n "$requirement" ]] || { echo "the pinned commit does not declare ruamel.yaml" >&2; exit 2; }
# A named file keeps pip away from platform-specific /dev/fd support.
requirement_file="$(mktemp "${TMPDIR:-/tmp}/pinned-generator.XXXXXX")"
trap 'rm -f "$requirement_file"' EXIT
printf '%s\n' "$requirement" > "$requirement_file"
"$python" -m pip install -q --disable-pip-version-check --require-hashes \
  --requirement "$requirement_file"
