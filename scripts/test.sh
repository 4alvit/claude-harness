#!/usr/bin/env bash
# Run fixtures with non-loopback Python connections disabled before FCC imports.
set -euo pipefail
test_root="$(cd "$(dirname "$0")/.." && pwd)"
test_python="${FCC_PYTHON:-$HOME/.local/share/uv/tools/free-claude-code/bin/python}"
if [[ ! -x "$test_python" ]]; then
  echo "Set FCC_PYTHON to the reviewed FCC environment interpreter." >&2
  exit 2
fi
export FCC_PYTHON="$test_python"
export PYTHONPATH="$test_root/tests/offline_network${PYTHONPATH:+:$PYTHONPATH}"
cd "$test_root"
exec "$test_python" "$test_root/scripts/run-unittest-timed.py" discover -s tests -p 'test_*.py' "$@"
