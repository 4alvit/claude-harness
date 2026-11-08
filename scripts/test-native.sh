#!/usr/bin/env bash
# Core native fixtures: stdlib only, no FCC or other provider CLI required.
set -euo pipefail
task_root="$(cd "$(dirname "$0")/.." && pwd)"
task_python="${HARNESS_PYTHON:-python3}"
export PYTHONPATH="$task_root/tests/offline_network:$task_root/tests:$task_root/lib${PYTHONPATH:+:$PYTHONPATH}"
cd "$task_root"
exec "$task_python" -m unittest "$@" \
  test_native_install test_native_runner test_native_coordinator test_native_coordinator_runtime \
  test_native_catalog test_native_recovery test_worker_config test_artifact_runtime \
  test_coordinator_maintenance test_coordinator_legacy_result test_runtime_identity test_mcp_client \
  test_github_pr_repair test_pr_repair_requirements test_pr_repair_conditional test_pr_repair_actions test_pr_repair_worker test_pr_repair_preflight test_pr_repair_integration test_pr_repair_transport test_pr_repair_kubernetes test_pr_repair_cli test_pr_repair_nuc_runtime test_pr_repair_deployment \
  test_repository_research test_learning_review test_skills test_coordinator_campaigns \
  test_coordinator_experiments test_experiment_boundaries test_coordinator_experiment_cli test_strategy_fixture test_strategy_evaluation test_reach_mcp \
  test_local_model_policy test_local_model_runtime test_local_model_lifecycle test_local_model_import test_local_fcc_registration \
  test_scrcpy_runtime test_browsentic_adapter test_browsentic_profile test_browsentic_install \
  test_recurring_tasks test_recurring_completion_cursor test_recurring_analysis test_recurring_analysis_review test_recurring_triage test_recurring_service test_recurring_review test_telegram_delivery test_github_maintenance test_github_maintenance_review \
  test_recurring_retry_diagnostics test_recurring_review_notices test_recurring_review_alerts test_recurring_notifications \
  test_recurring_source_freshness test_recurring_source_health test_recurring_source_dedupe test_recurring_github_reconciliation test_github_observation_context \
  test_recurring_notification_scope \
  test_backup_plan test_source_audit test_graph_context \
  test_unorouter_pilot test_provider_discovery test_temporary_model_policy test_temporary_model_cli \
  test_liveness_store test_run_liveness test_harness_retry test_runner_liveness test_runner_cleanup_diagnostics test_harness_console \
  test_report_completion test_report_completion_review \
  test_rea_extended_integration test_rea_extended test_rea_transport test_rea_prompts \
  test_artemis_mcp test_artemis_lifecycle test_artemis_protocol test_artemis_targeted test_artemis_helper_runner \
  test_delivery_evaluation test_evidence_receipts test_evidence_usage test_evidence_output_benchmark \
  test_release_source \
  test_visual_assets test_higgsfield_jobs \
  test_architecture_checks test_context_observation test_project_onboarding
