"""Offline release rerun watcher policy, state and reconciliation tests."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from github_maintenance import GitHubError
import release_rerun
from release_rerun import (ReleaseRerunError, ReleaseRerunWatcher, evaluate_jobs,
                           load_config, load_state, validate_config)

REPO = "open-ott-play/ottplay-foss"
WORKFLOW = ".github/workflows/release-pipeline.yml"
RUN_ID = 100
HEAD = "a" * 40
CREATED = "2026-12-23T14:21:33Z"
NOW = datetime.fromisoformat(CREATED.replace("Z", "+00:00")).timestamp() + 900
WORKFLOW_ENDPOINT = f"repos/{REPO}/actions/workflows/release-pipeline.yml"
RUNS_ENDPOINT = f"repos/{REPO}/actions/workflows/42/runs?per_page=10"
JOBS_ENDPOINT = f"repos/{REPO}/actions/runs/{RUN_ID}/jobs?filter=latest&per_page=100"
RUN_ENDPOINT = f"repos/{REPO}/actions/runs/{RUN_ID}"
POST_ENDPOINT = f"repos/{REPO}/actions/runs/{RUN_ID}/rerun-failed-jobs"
FLAKE_JOB = "checks / check-0 / Unix multiview fixtures / ubuntu-26.04"
SWIFT_JOB = "checks / check-1 / Analyze (swift)"
FLAKE = {
    "job": FLAKE_JOB,
    "conclusion": "failure",
    "log_markers": [
        "pre-replacement HLS playlist snapshot:",
        "seed_evaluation=snapshot_unavailable",
    ],
}


def example_config(**overrides):
    # The checked-in example ships no log-marker flake; these tests own their own
    # fixture so the flake policy stays covered without arming one in production.
    value = json.loads((ROOT / "deployments/pr-repair/release-rerun.example.json").read_text())
    value["known_flakes"] = [copy.deepcopy(FLAKE)]
    value.update(overrides)
    return validate_config(value)


def run_record(**overrides):
    value = {
        "id": RUN_ID,
        "path": WORKFLOW,
        "repository": {"full_name": REPO},
        "event": "workflow_dispatch",
        "display_title": "Release rc \u00b7 " + HEAD,
        "head_sha": HEAD,
        "run_attempt": 2,
        "created_at": CREATED,
        "status": "completed",
        "conclusion": "failure",
    }
    value.update(overrides)
    return value


def job(job_id, name, conclusion="success", *, labels=None, runner="runner-1",
        steps=None, status="completed"):
    return {
        "id": job_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "labels": labels or ["ubuntu-24.04"],
        "runner_name": runner,
        "steps": [{"name": "checkout", "conclusion": "success"}] if steps is None else steps,
    }


def cancelled_mac(job_id=201, name=SWIFT_JOB):
    return job(job_id, name, "cancelled", labels=["macos-latest"], runner="", steps=[])


def gate(job_id, name, conclusion="failure"):
    return job(job_id, name, conclusion, labels=["ubuntu-24.04"])


def flake_job(job_id=203):
    return job(job_id, FLAKE_JOB, "failure", labels=["ubuntu-24.04"])


class FakeClient:
    def __init__(self):
        self.responses = {}
        self.logs = {}
        self.calls = []
        self.log_calls = []

    def request(self, endpoint, *, method="GET", body=None):
        self.calls.append((endpoint, method, body))
        value = self.responses.get((endpoint, method))
        if value is None:
            value = self.responses.get(endpoint)
        if value is None:
            raise AssertionError("Unexpected request: " + method + " " + endpoint)
        if callable(value):
            return value(endpoint, method, body)
        if isinstance(value, Exception):
            raise value
        return copy.deepcopy(value)

    def job_log_markers(self, repository, job_id, markers, *, max_bytes=None, timeout=None):
        self.log_calls.append((repository, job_id, tuple(markers)))
        value = self.logs.get(job_id)
        if isinstance(value, Exception):
            raise value
        if value is None:
            return False
        return all(marker in value for marker in markers)

    def posts(self):
        return [call for call in self.calls if call[1] == "POST"]


def base_client(run=None, jobs=None):
    client = FakeClient()
    client.responses[WORKFLOW_ENDPOINT] = {"id": 42, "path": WORKFLOW, "state": "active"}
    client.responses[RUNS_ENDPOINT] = {"workflow_runs": [run or run_record()]}
    client.responses[JOBS_ENDPOINT] = {"jobs": jobs if jobs is not None else [
        cancelled_mac(), gate(202, "checks / CI gate"), gate(204, "Release gate")]}
    client.responses[POST_ENDPOINT] = {}
    return client


class ConfigTests(unittest.TestCase):
    def test_checked_in_example_is_valid_and_disarmed(self):
        config = load_config(ROOT / "deployments/pr-repair/release-rerun.example.json")
        self.assertIs(config["apply"], False)
        self.assertEqual(config["repository"], REPO)
        self.assertEqual(config["workflow_path"], WORKFLOW)
        self.assertEqual(config["runner_unavailable"]["label_prefixes"], ["macos-"])

    def test_checked_in_example_admits_no_log_marker_flake(self):
        # A whitelist that admits nothing reads like one that protects you; the
        # example therefore ships none, and a verified signature must arrive with
        # an edited expectation here rather than by quietly reappearing.
        config = load_config(ROOT / "deployments/pr-repair/release-rerun.example.json")
        self.assertEqual(config["known_flakes"], [])

    def test_rejects_unknown_wildcard_bounds_and_ambiguous_policy(self):
        good = json.loads((ROOT / "deployments/pr-repair/release-rerun.example.json").read_text())
        good["known_flakes"] = [copy.deepcopy(FLAKE)]
        mutations = [
            lambda value: value.update(extra=True),
            lambda value: value.update(apply="false"),
            lambda value: value.update(repository="owner/*"),
            lambda value: value.update(repository="owner/repo/extra"),
            lambda value: value.update(workflow_path="../release.yml"),
            lambda value: value.update(workflow_path="release-pipeline.yml"),
            lambda value: value.update(allowed_events=[]),
            lambda value: value.update(run_title_prefixes=[]),
            lambda value: value.update(max_run_age_hours=0),
            lambda value: value.update(max_reruns_per_run=0),
            lambda value: value.update(min_seconds_between_reruns=-1),
            lambda value: value.update(max_requests_per_tick=1),
            lambda value: value.update(aggregate_gate_jobs=[]),
            lambda value: value["runner_unavailable"].update(conclusion="failure"),
            lambda value: value["runner_unavailable"].update(label_prefixes=[]),
            lambda value: value["known_flakes"][0].update(conclusion="cancelled"),
            lambda value: value["known_flakes"][0].update(log_markers=[]),
            lambda value: value["known_flakes"].append(copy.deepcopy(value["known_flakes"][0])),
        ]
        for mutate in mutations:
            value = copy.deepcopy(good)
            mutate(value)
            with self.assertRaises(ReleaseRerunError):
                validate_config(value)


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state_path = Path(self.temp.name) / "release-rerun.json"
        self.config = example_config(apply=True)

    def watcher(self, client, *, apply=True, config=None):
        return ReleaseRerunWatcher(client, config or self.config, load_state(self.state_path),
                                   self.state_path, apply=apply)

    def test_cancelled_mac_jobs_and_gates_trigger_one_intent_bound_rerun(self):
        client = base_client(jobs=[
            job(205, "checks / check-0 / Frontend Tests"),
            job(206, "checks / check-0 / native-windows / Shared guide", "skipped"),
            cancelled_mac(), gate(202, "checks / CI gate"), gate(204, "Release gate"),
        ])
        state_at_post = {}

        def post(endpoint, method, body):
            state_at_post.update(json.loads(self.state_path.read_text()))
            return {}

        client.responses[POST_ENDPOINT] = post
        watcher = self.watcher(client)
        result = watcher.tick(NOW)
        self.assertEqual(result["action"], "rerun_requested")
        self.assertEqual(result["reruns_requested"], 1)
        self.assertEqual([item["kind"] for item in result["eligible"]], ["runner_unavailable"])
        self.assertEqual(client.posts(), [(POST_ENDPOINT, "POST", {"enable_debug_logging": False})])
        pending = state_at_post["runs"][str(RUN_ID)]["pending_intent"]
        self.assertEqual((pending["run_id"], pending["attempt"], pending["head_sha"]),
                         (RUN_ID, 2, HEAD))
        self.assertEqual(state_at_post["runs"][str(RUN_ID)]["attempts"]["2"]["decision"],
                         "rerun_intent")
        persisted = json.loads(self.state_path.read_text())
        saved = persisted["runs"][str(RUN_ID)]
        self.assertEqual(saved["reruns_requested"], 1)
        self.assertNotIn("pending_intent", saved)
        self.assertEqual(saved["attempts"]["2"]["decision"], "rerun_requested")
        again = watcher.tick(NOW + 10)
        self.assertEqual(again["action"], "noop")
        self.assertEqual(again["reason"], "attempt_already_decided")
        self.assertEqual(len(client.posts()), 1)

    def test_next_attempt_can_rerun_again_until_persistent_cap(self):
        self.config = example_config(apply=True, max_reruns_per_run=2,
                                     min_seconds_between_reruns=0)
        client = base_client()
        posts = []

        def post(endpoint, method, body):
            posts.append(endpoint)
            return {}

        client.responses[POST_ENDPOINT] = post
        watcher = self.watcher(client)
        self.assertEqual(watcher.tick(NOW)["action"], "rerun_requested")
        client.responses[RUNS_ENDPOINT] = {"workflow_runs": [run_record(run_attempt=3)]}
        result = watcher.tick(NOW + 10)
        self.assertEqual(result["action"], "rerun_requested")
        self.assertEqual(len(posts), 2)
        client.responses[RUNS_ENDPOINT] = {"workflow_runs": [run_record(run_attempt=4)]}
        blocked = watcher.tick(NOW + 20)
        self.assertEqual(blocked["action"], "blocked")
        self.assertEqual(blocked["reason"], "max_reruns_reached")
        self.assertEqual(len(posts), 2)
        persisted = json.loads(self.state_path.read_text())["runs"][str(RUN_ID)]
        self.assertEqual(persisted["reruns_requested"], 2)

    def test_new_attempt_evaluated_after_previous_decision(self):
        self.config = example_config(apply=True, min_seconds_between_reruns=0)
        client = base_client()
        watcher = self.watcher(client)
        self.assertEqual(watcher.tick(NOW)["action"], "rerun_requested")
        client.responses[RUNS_ENDPOINT] = {"workflow_runs": [run_record(run_attempt=3)]}
        client.responses[JOBS_ENDPOINT] = {"jobs": [cancelled_mac(), gate(202, "checks / CI gate")]}
        self.assertEqual(watcher.tick(NOW + 10)["action"], "rerun_requested")
        self.assertEqual(len(client.posts()), 2)

    def test_real_failure_blocks_without_log_read_or_post(self):
        client = base_client(jobs=[
            job(207, "checks / check-0 / portable", "failure"),
            gate(202, "checks / CI gate"),
        ])
        watcher = self.watcher(client)
        result = watcher.tick(NOW)
        self.assertEqual(result["action"], "blocked")
        self.assertEqual(result["reason"], "ineligible_jobs")
        self.assertEqual(result["ineligible"][0]["job"], "checks / check-0 / portable")
        self.assertEqual(client.log_calls, [])
        self.assertEqual(client.posts(), [])
        persisted = json.loads(self.state_path.read_text())["runs"][str(RUN_ID)]
        self.assertEqual(persisted["attempts"]["2"]["decision"], "blocked")

    def test_known_flake_requires_exact_job_and_all_log_markers(self):
        client = base_client(jobs=[flake_job(), gate(202, "checks / CI gate")])
        client.logs[203] = "panic: pre-replacement HLS playlist snapshot: stage=x seed_evaluation=snapshot_unavailable"
        result = self.watcher(client).tick(NOW)
        self.assertEqual(result["action"], "rerun_requested")
        self.assertEqual(result["eligible"][0]["kind"], "known_flake")
        self.assertEqual(client.log_calls, [(REPO, 203, (
            "pre-replacement HLS playlist snapshot:", "seed_evaluation=snapshot_unavailable"))])

    def test_known_flake_without_markers_blocks(self):
        client = base_client(jobs=[flake_job(), gate(202, "checks / CI gate")])
        client.logs[203] = "pre-replacement HLS playlist snapshot: stage=x seed_evaluation=other"
        result = self.watcher(client).tick(NOW)
        self.assertEqual(result["action"], "blocked")
        self.assertEqual(result["ineligible"][0]["reason"], "flake_markers_not_found")
        self.assertEqual(client.posts(), [])

    def test_unavailable_log_defers_and_can_retry_next_tick(self):
        client = base_client(jobs=[flake_job(), gate(202, "checks / CI gate")])
        client.logs[203] = GitHubError("Job log unavailable", status=503)
        watcher = self.watcher(client)
        first = watcher.tick(NOW)
        self.assertEqual(first["action"], "deferred")
        self.assertFalse(self.state_path.exists())
        client.logs[203] = "pre-replacement HLS playlist snapshot: seed_evaluation=snapshot_unavailable"
        second = watcher.tick(NOW + 10)
        self.assertEqual(second["action"], "rerun_requested")

    def test_aggregate_gates_alone_never_reason_for_rerun(self):
        client = base_client(jobs=[
            job(205, "checks / check-0 / Frontend Tests"),
            gate(202, "checks / CI gate"), gate(204, "Release gate"),
        ])
        result = self.watcher(client).tick(NOW)
        self.assertEqual(result["action"], "blocked")
        self.assertEqual(result["reason"], "only_aggregate_gates_failed")
        self.assertEqual(client.posts(), [])

    def test_runner_cancellation_shape_is_strict(self):
        cases = {
            "steps_present": job(201, SWIFT_JOB, "cancelled", labels=["macos-latest"], runner="",
                                 steps=[{"name": "Set up job", "conclusion": "cancelled"}]),
            "runner_present": job(201, SWIFT_JOB, "cancelled", labels=["macos-latest"], runner="runner-1",
                                  steps=[]),
            "linux_label": job(201, SWIFT_JOB, "cancelled", labels=["ubuntu-24.04"], runner="", steps=[]),
            "failed_not_cancelled": job(201, SWIFT_JOB, "failure", labels=["macos-latest"], runner="",
                                        steps=[]),
        }
        for name, failed in cases.items():
            with self.subTest(name=name):
                config = example_config(apply=True)
                decision = evaluate_jobs([failed, gate(202, "checks / CI gate")], config,
                                         lambda *_: self.fail("log should not be read"))
                self.assertEqual(decision["decision"], "blocked")
                self.assertEqual(decision["ineligible"][0]["reason"], "ineligible_job")

    def test_observe_mode_never_posts_and_does_not_consume_attempt(self):
        client = base_client()
        observed = self.watcher(client, apply=False, config=example_config(apply=True)).tick(NOW)
        self.assertEqual(observed["action"], "would_rerun")
        self.assertEqual(client.posts(), [])
        self.assertFalse(self.state_path.exists())
        disarmed = self.watcher(client, apply=True, config=example_config(apply=False)).tick(NOW)
        self.assertEqual(disarmed["action"], "would_rerun")
        self.assertEqual(client.posts(), [])
        armed = self.watcher(client, apply=True, config=example_config(apply=True)).tick(NOW)
        self.assertEqual(armed["action"], "rerun_requested")
        self.assertEqual(len(client.posts()), 1)

    def test_pending_intent_reconciles_advanced_attempt_without_replay(self):
        client = base_client(run_record(run_attempt=3, status="completed", conclusion="success"))
        client.responses[RUN_ENDPOINT] = run_record(run_attempt=3, status="completed", conclusion="success")
        state = {"version": 1, "runs": {str(RUN_ID): {
            "head_sha": HEAD, "first_seen_at": NOW - 60, "last_seen_at": NOW - 60,
            "reruns_requested": 0, "last_rerun_at": None,
            "attempts": {"2": {"decision": "rerun_intent", "at": NOW - 1, "eligible": []}},
            "pending_intent": {"run_id": RUN_ID, "attempt": 2, "head_sha": HEAD,
                               "requested_at": NOW - 1, "eligible": []}}}}
        watcher = ReleaseRerunWatcher(client, self.config, state, self.state_path, apply=True)
        result = watcher.tick(NOW)
        self.assertEqual(result["action"], "noop")
        self.assertEqual(result["reconciled"][0]["decision"], "rerun_requested")
        saved = json.loads(self.state_path.read_text())["runs"][str(RUN_ID)]
        self.assertEqual(saved["reruns_requested"], 1)
        self.assertNotIn("pending_intent", saved)
        self.assertEqual(saved["attempts"]["2"]["decision"], "rerun_requested")
        self.assertEqual(client.posts(), [])

    def test_pending_intent_on_unchanged_attempt_becomes_uncertain(self):
        client = base_client()
        client.responses[RUN_ENDPOINT] = run_record()
        state = {"version": 1, "runs": {str(RUN_ID): {
            "head_sha": HEAD, "first_seen_at": NOW - 60, "last_seen_at": NOW - 60,
            "reruns_requested": 0, "last_rerun_at": None,
            "attempts": {"2": {"decision": "rerun_intent", "at": NOW - 1, "eligible": []}},
            "pending_intent": {"run_id": RUN_ID, "attempt": 2, "head_sha": HEAD,
                               "requested_at": NOW - 1, "eligible": []}}}}
        watcher = ReleaseRerunWatcher(client, self.config, state, self.state_path, apply=True)
        result = watcher.tick(NOW)
        self.assertEqual(result["reconciled"][0]["decision"], "rerun_uncertain")
        self.assertEqual(result["action"], "noop")
        self.assertEqual(result["reason"], "attempt_already_decided")
        saved = json.loads(self.state_path.read_text())["runs"][str(RUN_ID)]
        self.assertEqual(saved["attempts"]["2"]["decision"], "rerun_uncertain")
        self.assertNotIn("pending_intent", saved)
        self.assertEqual(client.posts(), [])

    def test_http_client_error_is_rejected_without_replay(self):
        client = base_client()
        client.responses[POST_ENDPOINT] = GitHubError("GitHub request failed (HTTP 403)", status=403)
        watcher = self.watcher(client)
        result = watcher.tick(NOW)
        self.assertEqual(result["action"], "rerun_rejected")
        self.assertEqual(result["status"], 403)
        saved = json.loads(self.state_path.read_text())["runs"][str(RUN_ID)]
        self.assertEqual(saved["attempts"]["2"]["decision"], "rerun_rejected")
        self.assertNotIn("pending_intent", saved)
        self.assertEqual(watcher.tick(NOW + 10)["reason"], "attempt_already_decided")
        self.assertEqual(len(client.posts()), 1)

    def test_uncertain_post_keeps_intent_until_reconciled(self):
        client = base_client()
        client.responses[POST_ENDPOINT] = GitHubError("GitHub request timed out", status=None)
        client.responses[RUN_ENDPOINT] = run_record()
        watcher = self.watcher(client)
        self.assertEqual(watcher.tick(NOW)["action"], "rerun_uncertain")
        saved = json.loads(self.state_path.read_text())["runs"][str(RUN_ID)]
        self.assertIn("pending_intent", saved)
        result = watcher.tick(NOW + 10)
        self.assertEqual(result["reconciled"][0]["decision"], "rerun_uncertain")
        self.assertEqual(len(client.posts()), 1)

    def test_truncated_job_inventory_blocks_without_post(self):
        client = base_client(jobs=[cancelled_mac(), gate(202, "checks / CI gate")])
        client.responses[JOBS_ENDPOINT]["total_count"] = 120
        result = self.watcher(client).tick(NOW)
        self.assertEqual(result["action"], "blocked")
        self.assertEqual(result["reason"], "job_inventory_truncated")
        self.assertEqual((result["total_count"], result["reported"]), (120, 2))
        self.assertEqual(client.posts(), [])
        self.assertEqual(self.watcher(client).tick(NOW + 10)["action"], "noop")

    def test_complete_job_inventory_still_admits_rerun(self):
        client = base_client(jobs=[cancelled_mac(), gate(202, "checks / CI gate")])
        client.responses[JOBS_ENDPOINT]["total_count"] = 2
        result = self.watcher(client).tick(NOW)
        self.assertEqual(result["action"], "rerun_requested")
        self.assertEqual(len(client.posts()), 1)

    def test_latest_run_filters_and_identity_checks_prevent_stale_reruns(self):
        cases = [
            (run_record(id=101, status="in_progress", conclusion=None), run_record(),
             "latest_run_not_completed"),
            (run_record(display_title="Release push \u00b7 " + HEAD), None, "latest_run_title_not_selected"),
            (run_record(event="push"), None, "latest_run_event_not_allowed"),
            (run_record(conclusion="success"), None, "latest_run_not_failed"),
            (run_record(conclusion="cancelled"), None, "latest_run_not_failed"),
            (run_record(created_at="2026-12-20T00:00:00Z"), None, "latest_run_too_old"),
            (run_record(path=".github/workflows/other.yml"), None, "latest_run_identity_mismatch"),
            (run_record(repository={"full_name": "other/repo"}), None, "latest_run_identity_mismatch"),
        ]
        for latest, newer, reason in cases:
            with self.subTest(reason=reason):
                client = base_client(latest)
                if newer is not None:
                    client.responses[RUNS_ENDPOINT] = {"workflow_runs": [newer, latest]}
                result = self.watcher(client).tick(NOW)
                self.assertEqual(result["action"], "noop")
                self.assertEqual(result["reason"], reason)
                self.assertEqual(client.posts(), [])


if __name__ == "__main__":
    unittest.main()
