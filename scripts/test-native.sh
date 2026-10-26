#!/usr/bin/env bash
# Core native fixtures: stdlib only, no FCC or other provider CLI required.
set -euo pipefail
task_root="$(cd "$(dirname "$0")/.." && pwd)"
task_python="${HARNESS_PYTHON:-python3}"
export PYTHONPATH="$task_root/tests/offline_network:$task_root/tests:$task_root/lib${PYTHONPATH:+:$PYTHONPATH}"
cd "$task_root"
exec "$task_python" -m unittest "$@" \
  test_native_install test_native_runner test_native_coordinator test_native_coordinator_runtime \
  test_native_catalog test_native_recovery test_worker_config \
  test_repository_research test_learning_review test_skills test_coordinator_campaigns \
  test_local_model_policy test_local_model_runtime test_local_model_lifecycle test_local_fcc_registration \
  test_rea_extended_integration test_rea_extended test_rea_transport \
  test_architecture_checks test_context_observation test_project_onboarding
