"""Local observations must not become invented readiness or retry guarantees."""
from copy import deepcopy
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import gateway_policy
import context_budget
import fcc_vision_server
import model_health as health
import model_policy
import temporary_model_policy

NOW = 1792000000.0
SECRET = "SECRET_PROMPT_KEY_AND_ERROR_BODY"


def iso(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat()


def event(**changes):
    result = {
        "recorded_at": iso(NOW - 10), "run_id": "run-a", "kind": "proxy_request",
        "request_kind": "inference", "alias": "north",
        "catalog_id": model_policy.REGISTRY["north"]["id"],
        "fcc_model": "open_router/" + model_policy.REGISTRY["north"]["id"],
        "status": "http_response", "http_status": 200,
        "response_state": "complete", "response_terminal_observed": True,
        "response_body_complete": True, "response_model_matches_requested": True,
        "response_observation_limited": False,
    }
    result.update(changes)
    return result


def gateway_event(**changes):
    return event(alias="gateway:nemotron", fcc_model=gateway_policy.gateway_ref("nemotron"),
                 catalog_id=gateway_policy.REVIEWED_MODELS["nemotron"], **changes)


class ModelHealthTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "health.jsonl"

    def test_health_journal_rejects_unrecognized_provider_request_ids(self):
        model_policy.record_health({
            "kind": "proxy_request", "run_id": "run-a", "alias": "north",
            "temporary_provider_request_id": "SECRET_PROMPT_KEY_AND_ERROR_BODY",
        }, path=self.path)
        record = json.loads(self.path.read_text().splitlines()[-1])
        self.assertNotIn("temporary_provider_request_id", record)

    def write(self, *events):
        self.path.write_text("".join(json.dumps(value) + "\n" for value in events))
        self.path.chmod(0o600)

    def summary(self, **kwargs):
        return health.summarize_health(self.path, now=NOW, **kwargs)

    def test_missing_and_empty_logs_are_unknown_not_healthy(self):
        missing = self.summary()
        self.assertEqual(missing["source"]["status"], "missing")
        self.assertEqual(missing["observations"], [])
        self.assertFalse(missing["live_check_performed"])
        self.write()
        empty = self.summary()
        self.assertEqual(empty["source"]["status"], "available")
        self.assertEqual(empty["routes"], [])

    def test_local_model_history_keeps_its_recorded_identity_after_replacement(self):
        from local_model_runtime import MODEL, IMPORTED_MODEL
        self.write(*(event(alias="local", catalog_id=model, fcc_model="ollama/" + model)
                     for model in (MODEL, IMPORTED_MODEL)))
        summary = self.summary(model="local")
        self.assertEqual({row["requested_model"] for row in summary["observations"]}, {MODEL, IMPORTED_MODEL})
        self.assertIsNone(summary["routes"][0]["requested_model"])

    def test_complete_transport_remains_distinct_from_task_acceptance(self):
        self.write(event())
        result = self.summary()
        route = result["routes"][0]
        self.assertEqual(route["current_status_inference"], "recent_protocol_response_complete")
        self.assertIsNone(route["inference_ready"])
        self.assertFalse(route["task_success_verified"])
        self.assertFalse(result["live_check_performed"])
        self.assertIsNone(result["observations"][0]["resolved_upstream_model"])

    def test_exact_free_failover_attempts_are_exposed_as_bounded_diagnostics(self):
        primary = "qwen/qwen3.8-27b:free"
        alternate = "dots-studio/dots-3-note-preview:free"
        self.write(event(alias="qwen", catalog_id=primary, fcc_model="open_router/" + primary,
                         free_failover_policy="exact_free_pre_response_v1",
                         free_failover_primary_model=primary,
                         free_failover_eligible_count=11,
                         free_failover_candidate_count=3,
                         free_failover_attempt_count=2,
                         free_failover_cooldown_skipped_count=0,
                         free_failover_attempted_models=primary + "," + alternate,
                         free_failover_selected_model=alternate,
                         free_failover_last_http_status=503,
                         free_failover_outcome="alternate_success",
                         free_failover_catalog_sha256="a" * 64))
        item = self.summary(run_id="run-a")["observations"][0]
        self.assertEqual(item["free_failover_attempt_count"], 2)
        self.assertEqual(item["free_failover_attempted_models"], [primary, alternate])
        self.assertEqual(item["free_failover_selected_model"], alternate)
        self.assertEqual(item["free_failover_outcome"], "alternate_success")
        self.assertEqual(item["free_failover_last_http_status"], 503)

    def test_provider_failover_and_alternate_key_labels_are_bounded_diagnostics(self):
        primary = "nvidia/nemotron-3.5-super-vl:free"
        alternate_key = primary + "@key2"
        nim = "nvidia_nim/nvidia/nemotron-3.5-super-vl-120b-a12b"
        self.write(event(alias="auto-free", catalog_id=primary,
                         fcc_model="open_router/" + primary,
                         free_failover_policy="exact_free_pre_response_v1",
                         free_failover_primary_model=primary,
                         free_failover_eligible_count=3,
                         free_failover_candidate_count=2,
                         free_failover_attempt_count=3,
                         free_failover_cooldown_skipped_count=0,
                         free_failover_attempted_models=",".join((primary, alternate_key, nim)),
                         free_failover_selected_model=nim,
                         free_failover_selected_provider="nvidia_nim",
                         free_failover_last_http_status=429,
                         free_failover_outcome="provider_failover_success"))
        item = self.summary(run_id="run-a")["observations"][0]
        self.assertEqual(item["free_failover_attempted_models"], [primary, alternate_key, nim])
        self.assertEqual(item["free_failover_selected_model"], nim)
        self.assertEqual(item["free_failover_selected_provider"], "nvidia_nim")
        self.assertEqual(item["free_failover_outcome"], "provider_failover_success")

    def test_dynamic_exact_free_routes_can_be_filtered_without_registry_membership(self):
        model = "example-org/example-model:free"
        self.write(event(alias="auto-free", catalog_id=model,
                         fcc_model="open_router/" + model,
                         free_failover_policy="exact_free_pre_response_v1",
                         free_failover_primary_model=model,
                         free_failover_eligible_count=1,
                         free_failover_candidate_count=0,
                         free_failover_attempt_count=1,
                         free_failover_attempted_models=model,
                         free_failover_selected_model=model,
                         free_failover_outcome="primary_success"))
        result = self.summary(model=model)
        self.assertEqual(result["observations"][0]["route"], "catalog:" + model)
        self.assertEqual(result["observations"][0]["requested_model"], model)

    def test_malformed_failover_identifiers_are_not_echoed_into_diagnostics(self):
        self.write(event(free_failover_policy="exact_free_pre_response_v1",
                         free_failover_primary_model=SECRET,
                         free_failover_attempted_models=SECRET,
                         free_failover_selected_model=SECRET,
                         free_failover_outcome=SECRET))
        result = self.summary()
        self.assertNotIn(SECRET, json.dumps(result))

    def test_failover_primary_must_match_the_recorded_requested_model(self):
        self.write(event(free_failover_policy="exact_free_pre_response_v1",
                         free_failover_primary_model="example-org/example-model:free",
                         free_failover_attempt_count=1,
                         free_failover_attempted_models="example-org/example-model:free"))
        item = self.summary()["observations"][0]
        self.assertIsNone(item["free_failover_policy"])
        self.assertEqual(item["free_failover_attempted_models"], [])

    def test_temporary_fallback_diagnostics_are_bounded_and_sanitized(self):
        lease_id = "a" * 32
        route = "temporary:" + lease_id
        fcc_model = "custom_" + lease_id + "/" + temporary_model_policy.ZENMUX_MODEL
        first = "cohere/north-mini-code:free"
        second = "qwen/qwen3.8-27b:free"
        selectors = {route: route, fcc_model: route}
        models = {route: temporary_model_policy.ZENMUX_MODEL}
        with patch.object(health, "_routes", return_value=(selectors, models)):
            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_attempt_count=3,
                             temporary_http_status=403,
                             temporary_error_body_status="parsed",
                             temporary_error_code="403",
                             temporary_error_type="access_denied",
                             temporary_provider_request_id="0123456789abcdef0123456789abcdef",
                             temporary_fallback_policy="zenmux_to_exact_free_openrouter_pre_response_v1",
                             temporary_fallback_candidate_count=2,
                             temporary_fallback_attempt_count=2,
                             temporary_fallback_attempted_models=first + "," + second,
                             temporary_fallback_selected_model=second,
                             temporary_fallback_last_http_status=200,
                             temporary_fallback_outcome="exact_free_route_selected"))
            item = self.summary(run_id="run-a")["observations"][0]
            self.assertEqual(item["temporary_attempt_count"], 3)
            self.assertEqual(item["temporary_fallback_candidate_count"], 2)
            self.assertEqual(item["temporary_fallback_attempt_count"], 2)
            self.assertEqual(item["temporary_fallback_attempted_models"], [first, second])
            self.assertEqual(item["temporary_fallback_selected_model"], second)
            self.assertEqual(item["temporary_fallback_last_http_status"], 200)
            self.assertEqual(item["temporary_fallback_outcome"], "exact_free_route_selected")
            self.assertEqual(item["temporary_http_status"], 403)
            self.assertEqual(item["temporary_error_body_status"], "parsed")
            self.assertIsNone(item.get("temporary_error_code"))
            self.assertEqual(item["temporary_error_type"], "access_denied")
            self.assertEqual(item["temporary_provider_request_id"], "0123456789abcdef0123456789abcdef")

            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_attempt_count=4,
                             temporary_fallback_policy="zenmux_to_exact_free_openrouter_pre_response_v1",
                             temporary_fallback_candidate_count=3,
                             temporary_fallback_attempt_count=3,
                             temporary_fallback_attempted_models=SECRET,
                             temporary_fallback_selected_model=SECRET,
                             temporary_fallback_last_http_status=True,
                             temporary_fallback_outcome=SECRET,
                             temporary_http_status=403,
                             temporary_error_body_status=SECRET,
                             temporary_error_code=SECRET,
                             temporary_error_type=SECRET,
                             temporary_error_param=SECRET,
                             temporary_provider_request_id=SECRET))
            bad = self.summary(run_id="run-a")["observations"][0]
            self.assertIsNone(bad["temporary_attempt_count"])
            self.assertIsNone(bad["temporary_fallback_candidate_count"])
            self.assertIsNone(bad["temporary_fallback_attempt_count"])
            self.assertEqual(bad["temporary_fallback_attempted_models"], [])
            self.assertIsNone(bad["temporary_fallback_selected_model"])
            self.assertIsNone(bad["temporary_fallback_last_http_status"])
            self.assertIsNone(bad["temporary_fallback_outcome"])
            self.assertEqual(bad["temporary_http_status"], 403)
            self.assertIsNone(bad.get("temporary_error_body_status"))
            self.assertIsNone(bad.get("temporary_error_code"))
            self.assertIsNone(bad.get("temporary_error_type"))
            self.assertIsNone(bad.get("temporary_error_param"))
            self.assertIsNone(bad["temporary_provider_request_id"])
            self.assertNotIn(SECRET, json.dumps(bad))

            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_attempt_count=1,
                             temporary_fallback_policy="zenmux_to_exact_free_openrouter_pre_response_v1",
                             temporary_fallback_candidate_count=2,
                             temporary_fallback_attempt_count=0,
                             temporary_fallback_attempted_models="",
                             temporary_fallback_outcome="primary_response_headers"))
            primary = self.summary(run_id="run-a")["observations"][0]
            self.assertEqual(primary["temporary_fallback_attempt_count"], 0)
            self.assertEqual(primary["temporary_fallback_outcome"], "primary_response_headers")

            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_attempt_count=3,
                             temporary_fallback_policy="zenmux_to_exact_free_openrouter_pre_response_v1",
                             temporary_fallback_candidate_count=1,
                             temporary_fallback_attempt_count=2,
                             temporary_fallback_attempted_models=first + "," + second,
                             temporary_fallback_outcome="retrying_after_connect_error"))
            inconsistent = self.summary(run_id="run-a")["observations"][0]
            self.assertEqual(inconsistent["temporary_fallback_candidate_count"], 1)
            self.assertIsNone(inconsistent["temporary_fallback_attempt_count"])
            self.assertEqual(inconsistent["temporary_fallback_attempted_models"], [])

        with patch.object(health, "_routes", return_value=(selectors, models)):
            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_attempt_count=2))
            non_zenmux = self.summary(run_id="run-a")["observations"][0]
            self.assertIsNone(non_zenmux["temporary_attempt_count"])

    def test_temporary_stream_diagnostics_accept_only_bounded_counts_and_terminal_states(self):
        lease_id = "c" * 32
        route = "temporary:" + lease_id
        fcc_model = "custom_" + lease_id + "/" + temporary_model_policy.ZENMUX_MODEL
        selectors = {route: route, fcc_model: route}
        models = {route: temporary_model_policy.ZENMUX_MODEL}
        with patch.object(health, "_routes", return_value=(selectors, models)):
            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_primary_stream_bytes_yielded=17,
                             temporary_primary_stream_end="eof",
                             temporary_fallback_stream_bytes_yielded=0,
                             temporary_fallback_stream_end="eof"))
            item = self.summary(run_id="run-a")["observations"][0]
            self.assertEqual(item["temporary_primary_stream_bytes_yielded"], 17)
            self.assertEqual(item["temporary_primary_stream_end"], "eof")
            self.assertEqual(item["temporary_fallback_stream_bytes_yielded"], 0)
            self.assertEqual(item["temporary_fallback_stream_end"], "eof")

            self.write(event(alias=route, fcc_model=fcc_model,
                             catalog_id=temporary_model_policy.ZENMUX_MODEL,
                             temporary_primary_stream_bytes_yielded=True,
                             temporary_primary_stream_end=SECRET,
                             temporary_fallback_stream_bytes_yielded=1 << 70,
                             temporary_fallback_stream_end="body:" + SECRET))
            bad = self.summary(run_id="run-a")["observations"][0]
            self.assertIsNone(bad["temporary_primary_stream_bytes_yielded"])
            self.assertIsNone(bad["temporary_primary_stream_end"])
            self.assertIsNone(bad["temporary_fallback_stream_bytes_yielded"])
            self.assertIsNone(bad["temporary_fallback_stream_end"])
            self.assertNotIn(SECRET, json.dumps(bad))

    def test_http_200_without_terminal_is_not_complete(self):
        for change in ({"response_state": "headers_only", "response_terminal_observed": False},
                       {"response_body_complete": False}, {"response_terminal_observed": False},
                       {"response_observation_limited": True}):
            self.write(event(**change))
            with self.subTest(change=change):
                self.assertEqual(self.summary()["routes"][0]["current_status_inference"], "http_response_no_terminal_observed")

    def test_dispatch_only_is_not_asserted_still_running(self):
        self.write(event(status="dispatching", http_status=None, response_state=None,
                         response_body_complete=None, response_terminal_observed=None))
        route = self.summary()["routes"][0]
        self.assertEqual(route["current_status_inference"], "request_started_no_terminal_observed")

    def test_context_pressure_mode_is_bounded_diagnostic_metadata(self):
        self.write(event(context_pressure_mode="report_only"))
        self.assertEqual(self.summary()["observations"][0]["context_pressure_mode"], "report_only")
        self.write(event(context_pressure_mode="SECRET_PROMPT_KEY_AND_ERROR_BODY"))
        self.assertIsNone(self.summary()["observations"][0]["context_pressure_mode"])

    def test_context_admission_aggregates_survive_the_run_receipt_roundtrip(self):
        selection = {"context_limits": {"context_length": 10000, "max_completion_tokens": 2000}}
        with patch.object(context_budget, "tokenizer_diagnostics", return_value={}):
            admitted = context_budget.admit_request(
                {"messages": [{"role": "user", "content": "small request"}], "max_tokens": 1000}, selection)
            with self.assertRaises(context_budget.ContextBudgetError) as caught:
                context_budget.admit_request(
                    {"messages": [{"role": "assistant", "content": "prior response"},
                                  {"role": "user", "content": "x" * 7000}], "max_tokens": 1000}, selection)
        rejected = caught.exception.details
        self.assertLess(rejected["estimated_remaining_tokens"], 0)
        success_fields = fcc_vision_server.context_health(admitted)
        rejected_fields = fcc_vision_server.context_health(rejected)
        with patch.object(model_policy, "utc_now", return_value=iso(NOW - 20)):
            model_policy.record_health(event(**success_fields), path=self.path)
        with patch.object(model_policy, "utc_now", return_value=iso(NOW - 10)):
            model_policy.record_health(event(kind="context_admission", request_kind=None,
                                            status="rejected", http_status=None, response_state=None,
                                            response_terminal_observed=None, response_body_complete=None,
                                            **rejected_fields), path=self.path)
        journal = [json.loads(line) for line in self.path.read_text().splitlines()]
        receipt = health.run_health_receipt(self.path, "run-a", now=NOW)
        observations = receipt["transport_observations"]["observations"]
        for actual, original, recorded in zip(observations, (rejected_fields, success_fields), reversed(journal)):
            for key, value in original.items():
                if value is not None:
                    self.assertEqual(recorded[key], value)
                    self.assertEqual(actual[key], value)
        latest = receipt["transport_observations"]["routes"][0]
        self.assertEqual(latest["current_status_inference"], "recent_admission_rejection")
        self.assertEqual(latest["latest_inference_observation"]["context_stage"], "continued")
        self.assertIsNone(latest["inference_ready"])
        self.assertFalse(latest["task_success_verified"])
        self.assertFalse(receipt["task_acceptance_changed"])

        capsule = health.context_failure_summary({
            "run_id": "run-a", "diagnostic": {"code": "context_budget_exceeded", "message": SECRET},
            "transport_observations": receipt, "prompt": SECRET, "argv": [SECRET]})
        self.assertTrue(capsule["matching_rejection_observed"])
        self.assertTrue(capsule["context_metrics_present"])
        self.assertEqual(capsule["context"]["estimated_remaining_tokens"], rejected["estimated_remaining_tokens"])
        self.assertEqual(capsule["context"]["context_stage"], "continued")
        self.assertNotIn(SECRET, json.dumps(capsule))

    def test_context_failure_summary_is_pure_bounded_and_matches_the_current_run(self):
        metadata = {"run_id": "run-a", "diagnostic": {"code": "context_budget_exceeded"},
                    "transport_observations": {"run_id": "run-a", "transport_observations": {
                        "observed_at": iso(NOW), "observations": [
                            event(kind="context_admission", status="rejected", input_token_estimate=50,
                                  context_stage="continued", prompt=SECRET, url=SECRET,
                                  input_token_allowance=True, output_token_reserve=-1),
                            event(kind="context_admission", status="rejected", recorded_at=iso(NOW - 20),
                                  input_token_estimate=20),
                            event(kind="context_admission", status="rejected", run_id="foreign",
                                  recorded_at=iso(NOW), input_token_estimate=999),
                            event(recorded_at=iso(NOW), input_token_estimate=999)]}}}
        with patch.object(health, "_routes", side_effect=AssertionError("no configuration IO")):
            capsule = health.context_failure_summary(metadata)
        self.assertEqual(capsule["context"], {"input_token_estimate": 50, "context_stage": "continued"})
        self.assertNotIn(SECRET, json.dumps(capsule))
        for bad in (None, [], {}, {"run_id": "run-a", "diagnostic": {"code": "other"}},
                    {"run_id": SECRET + "/bad", "diagnostic": {"code": "context_budget_exceeded"}}):
            self.assertIsNone(health.context_failure_summary(bad))
        for mutate in (
                lambda m: m["transport_observations"].update(run_id="foreign"),
                lambda m: m["transport_observations"].update(transport_observations=[]),
                lambda m: m["transport_observations"]["transport_observations"].update(observed_at="bad"),
                lambda m: m["transport_observations"]["transport_observations"].update(observations=[{}] * 21),
                lambda m: m["transport_observations"]["transport_observations"].update(observations=[None]),
                lambda m: m["transport_observations"]["transport_observations"]["observations"][0].update(
                    recorded_at=iso(NOW + 61))):
            malformed = deepcopy(metadata)
            mutate(malformed)
            self.assertIsNone(health.context_failure_summary(malformed))

    def test_context_failure_summary_reports_missing_metrics_without_inventing_them(self):
        metadata = {"run_id": "run-a", "diagnostic": {"code": "context_budget_exceeded"}}
        capsule = health.context_failure_summary(metadata)
        self.assertFalse(capsule["matching_rejection_observed"])
        self.assertFalse(capsule["context_metrics_present"])
        self.assertEqual(capsule["context"], {})
        metadata["transport_observations"] = {"run_id": "run-a", "transport_observations": {
            "observed_at": iso(NOW), "observations": [event(kind="context_admission", status="rejected",
                input_token_estimate=True, context_stage=SECRET, prompt=SECRET)]}}
        capsule = health.context_failure_summary(metadata)
        self.assertTrue(capsule["matching_rejection_observed"])
        self.assertFalse(capsule["context_metrics_present"])
        self.assertEqual(capsule["context"], {})

    def test_context_receipt_strips_malformed_and_private_metadata(self):
        with patch.object(model_policy, "utc_now", return_value=iso(NOW - 10)):
            model_policy.record_health(event(
                context_length=True, input_token_estimate=1.5, output_token_reserve=-1,
                uncertainty_token_reserve=10 ** 100, input_token_allowance=False,
                estimated_remaining_tokens=True, image_count=-1, image_token_reserve=-1,
                text_json_bytes=SECRET, converted_text_json_bytes=1 << 40,
                context_stage=SECRET, context_policy_version=True, context_estimator=SECRET,
                tokenizer_anthropic_json_tokens=False, tokenizer_converted_json_tokens=-1,
                prompt=SECRET, url=SECRET, env=SECRET, exception_text=SECRET,
                arbitrary_context_metric=SECRET), path=self.path)
        journal = json.loads(self.path.read_text())
        for key in ("prompt", "url", "env", "exception_text", "arbitrary_context_metric"):
            self.assertNotIn(key, journal)
        receipt = health.run_health_receipt(self.path, "run-a", now=NOW)
        item = receipt["transport_observations"]["observations"][0]
        for key in ("context_length", "input_token_estimate", "output_token_reserve",
                    "uncertainty_token_reserve", "input_token_allowance", "estimated_remaining_tokens",
                    "image_count", "image_token_reserve", "text_json_bytes", "converted_text_json_bytes",
                    "context_stage", "context_policy_version", "context_estimator",
                    "tokenizer_anthropic_json_tokens", "tokenizer_converted_json_tokens"):
            self.assertNotIn(key, item)
        self.assertNotIn(SECRET, json.dumps(receipt))
        self.assertFalse(receipt["task_acceptance_changed"])

    def test_context_counts_are_bounded_integers_and_only_remaining_can_be_negative(self):
        keys = ("context_length", "input_token_estimate", "output_token_reserve",
                "uncertainty_token_reserve", "input_token_allowance", "estimated_remaining_tokens",
                "image_count", "image_token_reserve", "text_json_bytes", "converted_text_json_bytes",
                "tokenizer_anthropic_json_tokens", "tokenizer_converted_json_tokens")
        selectors, models = health._routes()
        for key in keys:
            for bad in (True, False, 1.0, float("nan"), float("inf"), float("-inf"),
                        10 ** 1000, SECRET, {}, []):
                with self.subTest(key=key, bad_type=type(bad).__name__):
                    item = health._safe_record(event(**{key: bad}), now=NOW, selectors=selectors, models=models)
                    self.assertIsNotNone(item)
                    self.assertNotIn(key, item)
            item = health._safe_record(event(**{key: -1}), now=NOW, selectors=selectors, models=models)
            if key == "estimated_remaining_tokens":
                self.assertEqual(item[key], -1)
            else:
                self.assertNotIn(key, item)
        for stage in (SECRET, True, {}, []):
            item = health._safe_record(event(context_stage=stage), now=NOW, selectors=selectors, models=models)
            self.assertNotIn("context_stage", item)

    def test_terminal_error_after_http_200_overrides_success(self):
        self.write(event(response_state="stream_error"))
        self.assertEqual(self.summary()["routes"][0]["current_status_inference"], "recent_response_failed_or_incomplete")

    def test_token_count_never_establishes_inference_readiness(self):
        self.write(event(request_kind="token_count"))
        route = self.summary()["routes"][0]
        self.assertEqual(route["current_status_inference"], "unknown_no_inference_observation")
        self.assertEqual(route["token_count_observations"], 1)
        self.assertEqual(route["inference_observations"], 0)
        self.write(event(response_state="stream_error"), event(request_kind="token_count"))
        self.assertEqual(self.summary()["routes"][0]["current_status_inference"], "recent_response_failed_or_incomplete")

    def test_stale_success_is_historical_only(self):
        self.write(event(recorded_at=iso(NOW - health.RECENT_SECONDS - 1)))
        self.assertEqual(self.summary()["routes"][0]["current_status_inference"], "unknown_stale_observation")

    def test_rate_limit_without_retry_after_does_not_invent_quota_or_reset(self):
        self.write(event(status="rate_limited", http_status=429, response_state="http_error"))
        result = self.summary()
        self.assertEqual(result["routes"][0]["current_status_inference"], "recent_rate_limit_quota_unknown")
        item = result["observations"][0]
        self.assertIsNone(item["retry_after_until"])
        self.assertIsNone(item["quota_remaining"])
        self.assertIsNone(item["quota_limit"])
        self.assertEqual(item["quota_scope"], "unknown")

    def test_retry_after_deadline_uses_header_time_not_completion(self):
        self.write(event(recorded_at=iso(NOW - 10), http_status=429,
                         retry_after_seconds=120, retry_after_observed_at=NOW - 100))
        result = self.summary()
        self.assertEqual(result["observations"][0]["retry_after_until"], iso(NOW + 20))
        self.assertEqual(result["routes"][0]["current_status_inference"], "backoff_advised_by_observed_header")
        self.write(event(recorded_at=iso(NOW - 10), http_status=429,
                         retry_after_seconds=120, retry_after_observed_at=NOW - 200))
        result = self.summary()
        self.assertEqual(result["observations"][0]["retry_after_state"], "elapsed_unverified")
        self.assertEqual(result["routes"][0]["current_status_inference"], "backoff_elapsed_availability_unverified")

    def test_historical_header_delay_without_timestamp_cannot_establish_cooldown(self):
        self.write(event(http_status=429, retry_after_seconds=120))
        item = self.summary()["observations"][0]
        self.assertEqual(item["retry_after_state"], "timing_unknown")
        self.assertIsNone(item["retry_after_until"])

    def test_gateway_header_time_and_delay_are_kept_as_one_pair(self):
        self.write(gateway_event(gateway_retry_after_seconds=60, gateway_retry_after_observed_at=NOW - 30,
                                 retry_after_seconds=200, retry_after_observed_at=NOW - 10))
        item = self.summary()["observations"][0]
        self.assertEqual(item["retry_after_until"], iso(NOW + 30))
        self.assertEqual(item["retry_after_source"], "gateway_response_header")
        self.write(gateway_event(gateway_retry_after_seconds=60, retry_after_seconds=200,
                                 retry_after_observed_at=NOW - 10))
        self.assertEqual(self.summary()["observations"][0]["retry_after_state"], "timing_unknown")

    def test_invalid_retry_after_values_never_create_active_backoff(self):
        for value in (True, -1, 86401, float("inf"), float("nan"), "120", {}, [1]):
            self.write(event(retry_after_seconds=value, retry_after_observed_at=NOW - 1))
            result = self.summary()
            with self.subTest(value=value):
                if result["observations"]:
                    self.assertEqual(result["observations"][0]["retry_after_state"], "unknown")

    def test_run_and_model_filters_are_exact_and_gateway_routes_stay_separate(self):
        self.write(event(), gateway_event(), gateway_event(run_id="run-b"))
        self.assertEqual(len(self.summary(model="north")["observations"]), 1)
        filtered = self.summary(run_id="run-a", model=gateway_policy.gateway_ref("nemotron"))
        self.assertEqual(len(filtered["observations"]), 1)
        self.assertEqual(filtered["observations"][0]["route"], "gateway:nemotron")
        self.assertEqual(self.summary(run_id="not-present")["observations"], [])

    def test_request_id_collapses_dispatch_and_final_without_counting_twice(self):
        self.write(event(request_observation_id="a" * 16, status="dispatching", response_state=None),
                   event(request_observation_id="a" * 16))
        result = self.summary()
        self.assertEqual(result["source"]["matching_records"], 2)
        self.assertEqual(result["linked_request_observations"], 1)
        self.assertEqual(len(result["observations"]), 1)
        self.assertEqual(result["observations"][0]["status"], "http_response")

    def test_unidentified_historical_records_are_not_claimed_unique_requests(self):
        self.write(event(), event())
        result = self.summary()
        self.assertEqual(result["linked_request_observations"], 0)
        self.assertEqual(result["legacy_record_observations"], 2)

    def test_privacy_unknown_identifiers_and_unverified_gateway_claims(self):
        self.write(event(alias=SECRET, fcc_model=SECRET, catalog_id=SECRET, error=SECRET,
                         prompt=SECRET, authorization=SECRET, resolved_upstream_model=SECRET),
                   gateway_event(gateway_metadata_status="accepted", gateway_reported_model=SECRET,
                                 gateway_reported_provider=SECRET, gateway_metadata_provenance=SECRET))
        result = self.summary()
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(result["observations"][1]["route"], "unrecognized")
        self.assertIsNone(result["observations"][0]["gateway_reported_model"])

    def test_allowlisted_gateway_report_is_not_upstream_attestation(self):
        self.write(gateway_event(gateway_metadata_status="accepted", gateway_reported_model=gateway_policy.REVIEWED_MODELS["nemotron"],
                                 gateway_reported_provider="openrouter", gateway_metadata_provenance="configured_gateway_response_header"))
        item = self.summary()["observations"][0]
        self.assertEqual(item["gateway_reported_model"], gateway_policy.REVIEWED_MODELS["nemotron"])
        self.assertIsNone(item["resolved_upstream_model"])

    def test_gateway_policy_and_retry_rejections_override_complete_shape(self):
        for changes, expected in (({"gateway_retry_blocked": True}, "recent_gateway_retry_blocked"),
                                  ({"gateway_transport_status": "route_rejected"}, "recent_gateway_policy_rejection")):
            self.write(gateway_event(**changes))
            with self.subTest(changes=changes):
                self.assertEqual(self.summary()["routes"][0]["current_status_inference"], expected)
        self.write(gateway_event(gateway_route_metadata="missing_or_mismatch", gateway_transport_status=SECRET))
        item = self.summary()["observations"][0]
        self.assertEqual(item["gateway_route_metadata"], "missing_or_mismatch")
        self.assertIsNone(item["gateway_transport_status"])

    def test_invalid_truncated_duplicate_or_future_rows_are_skipped(self):
        self.write(event())
        with self.path.open("ab") as stream:
            stream.write(b'{"kind":"proxy_request","kind":"protocol_probe"}\n')
            stream.write(b"not json\n\xff\n")
            stream.write((json.dumps(event(recorded_at=iso(NOW + 100))) + "\n").encode())
            stream.write(b'{"truncated":"SECRET')
        result = self.summary()
        self.assertEqual(len(result["observations"]), 1)
        self.assertEqual(result["source"]["invalid_records"], 4)
        self.assertTrue(result["source"]["trailing_partial_discarded"])
        self.assertNotIn("SECRET", json.dumps(result))

    def test_invalid_field_types_do_not_crash_or_echo_data(self):
        for key in ("kind", "request_kind", "status", "run_id", "recorded_at", "gateway_metadata_provenance"):
            self.write(event(**{key: {"secret": SECRET}}))
            self.assertNotIn(SECRET, json.dumps(self.summary()))
        self.write(event(alias="north", fcc_model=gateway_policy.gateway_ref("omni")))
        self.assertEqual(self.summary()["observations"], [])

    def test_byte_and_record_scanning_are_bounded_even_when_filter_has_no_match(self):
        self.write(*(event(run_id="old-match" if index == 0 else "other") for index in range(100)))
        with patch.object(health, "MAX_TAIL_BYTES", 4096), patch.object(health, "MAX_SCAN_RECORDS", 3):
            result = self.summary(run_id="old-match")
        self.assertEqual(result["observations"], [])
        self.assertLessEqual(result["source"]["bytes_read"], 4096)
        self.assertLessEqual(result["source"]["records_scanned"], 3)
        self.assertTrue(result["source"]["byte_limit_reached"])
        self.assertTrue(result["source"]["record_limit_reached"])

    def test_output_limit_and_oversized_line_do_not_expand_result(self):
        self.write(*(event(run_id=f"run-{index}") for index in range(30)))
        with self.path.open("a") as stream:
            stream.write(json.dumps({"body": SECRET * health.MAX_RECORD_BYTES}) + "\n")
        with patch.object(health, "MAX_TAIL_BYTES", 2 * 1024 * 1024):
            result = self.summary(limit=2)
        self.assertEqual(len(result["observations"]), 2)
        self.assertTrue(result["source"]["result_limit_reached"])
        self.assertEqual(result["source"]["invalid_records"], 1)
        self.assertNotIn(SECRET, json.dumps(result))

    def test_symlink_and_nonregular_sources_are_not_followed(self):
        self.write(event())
        link = self.path.with_suffix(".link")
        link.symlink_to(self.path)
        self.assertEqual(health.summarize_health(link, now=NOW)["source"]["status"], "unavailable")
        self.path.unlink()
        os.mkfifo(self.path, 0o600)
        self.assertEqual(self.summary()["source"]["status"], "unavailable")

    def test_bad_arguments_fail_with_fixed_errors(self):
        for kwargs in ({"limit": True}, {"limit": 0}, {"limit": 101}, {"run_id": "bad\nSECRET"},
                       {"model": SECRET}, {"now": float("nan")}, {"now": 10 ** 1000}, {"now": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(health.ModelHealthError) as caught:
                health.summarize_health(self.path, **kwargs)
            self.assertNotIn(SECRET, str(caught.exception))

    def test_run_receipt_separates_owned_attempts_and_avoids_duplicate_or_legacy_sums(self):
        self.write(gateway_event(request_observation_id="a" * 16, status="dispatching", gateway_attempt_count=1),
                   gateway_event(request_observation_id="a" * 16, gateway_attempt_count=1, gateway_dispatch_observed=True),
                   gateway_event(request_observation_id="b" * 16, gateway_attempt_count=2, gateway_dispatch_observed=True),
                   gateway_event(gateway_attempt_count=99, gateway_dispatch_observed=True),
                   gateway_event(request_kind="token_count", request_observation_id="c" * 16, gateway_attempt_count=10))
        receipt = health.run_health_receipt(self.path, "run-a", now=NOW)
        metrics = receipt["gateway_attempt_metrics"]
        self.assertEqual(metrics["linked_request_attempt_total"], 3)
        self.assertEqual(len(metrics["observations"]), 3)
        self.assertIsNone(metrics["gateway_inner_attempts"])
        self.assertFalse(metrics["upstream_execution_verified"])
        self.assertFalse(receipt["task_acceptance_changed"])


if __name__ == "__main__":
    unittest.main()
