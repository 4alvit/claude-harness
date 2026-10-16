#!/usr/bin/env bash
# Run the optional OmniRoute build from a terminal with direct npm access.
set -euo pipefail
umask 077

task_mode=install
case "${1:-}" in
  '') ;;
  --check-only) task_mode=check ;;
  --install-only) task_mode=build ;;
  -h|--help)
    printf 'Usage: %s [--check-only | --install-only]\n' "$0"
    printf 'Install the pinned OmniRoute pilot, then run its synthetic checks.\n'
    printf 'Use --check-only to retest an existing build without npm or rebuilding.\n'
    printf 'Use --install-only to build without starting the synthetic gateway.\n'
    exit 0 ;;
  *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
esac
if (( $# > 1 )); then
  printf 'Expected at most one argument.\n' >&2
  exit 2
fi

task_root="$(cd "$(dirname "$0")/.." && pwd -P)"
task_python="${HARNESS_PYTHON:-python3}"
for task_command in "$task_python" node git; do
  command -v "$task_command" >/dev/null || {
    printf 'Required command not found: %s\n' "$task_command" >&2
    exit 2
  }
done
if [[ "$task_mode" != check ]]; then
  command -v npm >/dev/null || { printf 'Required command not found: npm\n' >&2; exit 2; }
fi

task_run="$("$task_python" - "$task_root" <<'PY'
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(sys.argv[1]) / "lib"))
import gateway_pilot as pilot
parent = pilot._private_dir(pilot.state_dir(Path(sys.argv[1])) / "terminal-runs")
print(tempfile.mkdtemp(prefix="run-", dir=parent))
PY
)"
exec > >(tee -a "$task_run/terminal.log") 2>&1
task_stage=preflight
task_finish() {
  task_exit=$?
  if ! printf '%s\n' "$task_exit" > "$task_run/exit-code"; then
    printf 'Cannot preserve the terminal exit code; this run is not accepted.\n' >&2
    task_exit=2
  fi
  if ! "$task_python" - "$task_run" "$task_mode" "$task_stage" "$task_exit" <<'PY'
from pathlib import Path
import json
import sys
import time
directory, mode, stage, code = sys.argv[1:]
receipt = {"mode": mode, "last_stage": stage, "exit_code": int(code),
           "finished_at": time.time(), "npm_network": "direct",
           "synthetic_checks_passed": int(code) == 0 and stage == "complete" and mode != "build",
           "live_model_accepted": False}
(Path(directory) / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
PY
  then
    printf 'Cannot preserve %s/result.json; this run is not accepted.\n' "$task_run" >&2
    task_exit=2
    printf '%s\n' "$task_exit" > "$task_run/exit-code" || true
  fi
  if [[ "$task_exit" == 0 ]]; then
    if [[ "$task_mode" == build ]]; then
      printf '\nBuild passed. Synthetic checks and live model acceptance remain separate.\n'
    else
      printf '\nSynthetic checks passed. Live model acceptance is still separate.\n'
    fi
  else
    printf '\nStopped with exit code %s. The pilot has NOT been accepted.\n' "$task_exit"
    case "$task_stage" in
      install) task_step_output="$task_run/install.json" ;;
      synthetic_check) task_step_output="$task_run/check.json" ;;
      *) task_step_output='' ;;
    esac
    if [[ -n "$task_step_output" && -s "$task_step_output" ]]; then
      printf 'Failed step output: %s\n' "$task_step_output"
      cat "$task_step_output" || true
    fi
  fi
  printf 'Terminal log: %s/terminal.log\n' "$task_run"
  printf 'Build log: %s/.state/gateway-pilot/install.log\n' "$task_root"
  exit "$task_exit"
}
trap task_finish EXIT

unset GO_PROXY HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export NO_PROXY='*' no_proxy='*'
printf 'Harness: %s\nNetwork mode: DIRECT\nLogs: %s\n' "$task_root" "$task_run"

if [[ "$task_mode" != check ]]; then
  task_stage=npm_preflight
  printf '\n[1/3] Checking npm registry access with isolated configuration...\n'
  "$task_python" - "$task_root" "$task_run" <<'PY'
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, str(Path(sys.argv[1]) / "lib"))
import gateway_pilot as pilot
directory = Path(sys.argv[2])
for name in ("npmrc", "npmrc-global"):
    path = directory / name
    path.write_text("registry=https://registry.npmjs.org/\nproxy=null\nhttps-proxy=null\n", encoding="utf-8")
    path.chmod(0o600)
env = pilot.direct_environment(directory)
print("Node:", pilot._validate_node(env), flush=True)
try:
    result = subprocess.run(
        ["npm", "view", "zwitch@2.0.4", "version",
         "--fetch-retries=0", "--fetch-timeout=15000"],
        cwd=directory, env=env, text=True, stdout=subprocess.PIPE, timeout=25,
    )
except subprocess.TimeoutExpired:
    print("npm registry check timed out; installation was not started.", file=sys.stderr)
    raise SystemExit(2)
print(result.stdout, end="", flush=True)
if result.returncode or result.stdout.strip() != "2.0.4":
    print("npm registry check failed; installation was not started.", file=sys.stderr)
    raise SystemExit(result.returncode if result.returncode > 0 else 2)
PY
  printf '\n[2/3] Building the pinned OmniRoute revision. This can take several minutes.\n'
  task_stage=install
  printf 'To watch build progress in another terminal:\n  tail -f "%s/.state/gateway-pilot/install.log"\n' "$task_root"
  "$task_python" "$task_root/bin/gateway-pilot" install > "$task_run/install.json"
  cat "$task_run/install.json"
fi

if [[ "$task_mode" != build ]]; then
  task_stage=synthetic_check
  printf '\n[3/3] Running isolated synthetic checks (no provider account required)...\n'
  "$task_python" "$task_root/bin/gateway-pilot" check > "$task_run/check.json"
  cat "$task_run/check.json"
fi
task_stage=complete
printf '\nThe normal FCC services and local model were not reconfigured.\n'
printf 'No live provider key was imported and no persistent gateway service was started.\n'
