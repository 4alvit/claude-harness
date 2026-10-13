# Shared interpreter selection for Workbench entry points. Source from bin/.
# Native installations must never depend on the optional FCC Python environment.
workbench_bootstrap="${HARNESS_PYTHON:-}"
if [[ -z "$workbench_bootstrap" && -x "$workbench_root/.venv/bin/python" ]]; then
  workbench_bootstrap="$workbench_root/.venv/bin/python"
fi
if [[ -z "$workbench_bootstrap" ]]; then
  workbench_bootstrap="$(command -v python3 || true)"
fi
if [[ ! -x "$workbench_bootstrap" ]]; then
  echo "Set HARNESS_PYTHON to an executable Python environment containing aiohttp." >&2
  exit 2
fi
workbench_backend="$("$workbench_bootstrap" - "$workbench_root" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from lib.execution_backend import resolve_settings
try:
    print(resolve_settings(Path(sys.argv[1]))['backend'])
except (OSError, ValueError) as error:
    print('Invalid installation policy: ' + str(error), file=sys.stderr)
    raise SystemExit(2)
PY
)"
workbench_python="$workbench_bootstrap"
if [[ "$workbench_backend" == "fcc" && -z "${HARNESS_PYTHON:-}" ]]; then
  if [[ -n "${FCC_PYTHON:-}" ]]; then
    workbench_python="$FCC_PYTHON"
  elif [[ ! -x "$workbench_root/.venv/bin/python" && -x "$HOME/.local/share/uv/tools/free-claude-code/bin/python" ]]; then
    workbench_python="$HOME/.local/share/uv/tools/free-claude-code/bin/python"
  fi
fi
if [[ ! -x "$workbench_python" ]]; then
  echo "Set HARNESS_PYTHON to an executable Python environment containing aiohttp." >&2
  exit 2
fi
