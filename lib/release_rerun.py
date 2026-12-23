"""Bounded rerun watcher for explicitly identified transient release failures.

Only a completed failed run of one configured workflow can be retried. A retry
is admitted only when every non-success job is a runner-unavailable macOS
cancellation, an aggregate terminal gate, or an exact configured flake whose
bounded log markers match. Everything else stays visible and untouched.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import time

from github_maintenance import GitHubBudgetError, GitHubClient, GitHubError, MaintenanceError, _repo
from pr_repair_kubernetes import atomic_json

VERSION = 1
NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
WORKFLOW_PATH = re.compile(r"\.github/workflows/[A-Za-z0-9._-]{1,100}\.(?:yml|yaml)\Z")
MAX_CONFIG_BYTES = 256 * 1024
MAX_STATE_BYTES = 4 * 1024 * 1024
MAX_LOG_BYTES = 4 * 1024 * 1024
MAX_STATE_RUNS = 100
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SUCCESS_CONCLUSIONS = {"success", "skipped"}
GATE_CONCLUSIONS = {"failure", "cancelled"}


class ReleaseRerunError(ValueError):
    """A required watcher observation or configuration is unavailable."""


def _need(condition, message):
    if not condition:
        raise ReleaseRerunError(message)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ReleaseRerunError("Duplicate configuration field")
        value[key] = item
    return value


def _bounded_read(path, limit):
    path = Path(path)
    with path.open("rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit:
            raise ReleaseRerunError("Configuration must be a bounded regular file")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ReleaseRerunError("Configuration exceeds limit")
    return raw


def load_config(path):
    try:
        value = json.loads(_bounded_read(path, MAX_CONFIG_BYTES).decode("utf-8"),
                           object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ReleaseRerunError("Invalid release rerun configuration") from error
    return validate_config(value)


def validate_config(value):
    _need(isinstance(value, dict), "Release rerun configuration must be an object")
    expected = {
        "version", "apply", "repository", "workflow_path", "allowed_events",
        "run_title_prefixes", "max_run_age_hours", "max_reruns_per_run",
        "min_seconds_between_reruns", "max_requests_per_tick",
        "request_deadline_seconds", "aggregate_gate_jobs",
        "runner_unavailable", "known_flakes",
    }
    _need(set(value) == expected, "Release rerun configuration has unknown or missing fields")
    _need(value["version"] == VERSION and type(value["version"]) is int, "Unsupported release rerun config version")
    _need(type(value["apply"]) is bool, "apply must be a boolean")
    repository = value["repository"]
    try:
        valid_repository = isinstance(repository, str) and _repo(repository) == repository
    except MaintenanceError:
        valid_repository = False
    _need(valid_repository, "Invalid repository")
    workflow_path = value["workflow_path"]
    _need(isinstance(workflow_path, str) and WORKFLOW_PATH.fullmatch(workflow_path)
          and ".." not in workflow_path, "Invalid workflow_path")
    events = value["allowed_events"]
    _need(isinstance(events, list) and 1 <= len(events) <= 10
          and all(isinstance(item, str) and NAME.fullmatch(item) for item in events)
          and len(set(events)) == len(events), "Invalid allowed_events")
    prefixes = value["run_title_prefixes"]
    _need(isinstance(prefixes, list) and 1 <= len(prefixes) <= 20
          and all(isinstance(item, str) and 1 <= len(item) <= 200 for item in prefixes)
          and len(set(prefixes)) == len(prefixes), "Invalid run_title_prefixes")
    for key, low, high in (("max_run_age_hours", 1, 168), ("max_reruns_per_run", 1, 20),
                           ("min_seconds_between_reruns", 0, 86400),
                           ("max_requests_per_tick", 5, 1000),
                           ("request_deadline_seconds", 10, 900)):
        item = value[key]
        _need(type(item) is int and low <= item <= high, "Invalid " + key)
    gates = value["aggregate_gate_jobs"]
    _need(isinstance(gates, list) and 1 <= len(gates) <= 20
          and all(isinstance(item, str) and 1 <= len(item) <= 200 for item in gates)
          and len(set(gates)) == len(gates), "Invalid aggregate_gate_jobs")
    runner = value["runner_unavailable"]
    _need(isinstance(runner, dict) and set(runner) == {"conclusion", "label_prefixes"},
          "Invalid runner_unavailable policy")
    _need(runner["conclusion"] == "cancelled", "runner_unavailable conclusion must be cancelled")
    prefixes = runner["label_prefixes"]
    _need(isinstance(prefixes, list) and 1 <= len(prefixes) <= 20
          and all(isinstance(item, str) and 1 <= len(item) <= 100 for item in prefixes)
          and len(set(prefixes)) == len(prefixes), "Invalid runner label prefixes")
    flakes = value["known_flakes"]
    _need(isinstance(flakes, list) and len(flakes) <= 50, "Invalid known_flakes")
    seen = set()
    for flake in flakes:
        _need(isinstance(flake, dict) and set(flake) == {"job", "conclusion", "log_markers"},
              "Invalid known flake entry")
        _need(isinstance(flake["job"], str) and 1 <= len(flake["job"]) <= 200, "Invalid known flake job")
        _need(flake["conclusion"] == "failure", "Known flake conclusion must be failure")
        markers = flake["log_markers"]
        _need(isinstance(markers, list) and 1 <= len(markers) <= 10
              and all(isinstance(item, str) and 1 <= len(item) <= 500 for item in markers)
              and len(set(markers)) == len(markers), "Invalid known flake log markers")
        key = (flake["job"], flake["conclusion"])
        _need(key not in seen, "Duplicate known flake entry")
        seen.add(key)
    return value


def load_state(path):
    path = Path(path)
    try:
        raw = _bounded_read(path, MAX_STATE_BYTES)
    except FileNotFoundError:
        return {"version": VERSION, "runs": {}}
    except OSError as error:
        raise ReleaseRerunError("Release rerun state is unavailable") from error
    try:
        state = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ReleaseRerunError("Release rerun state is corrupt") from error
    _need(isinstance(state, dict) and state.get("version") == VERSION
          and isinstance(state.get("runs"), dict), "Invalid release rerun state")
    for key, record in state["runs"].items():
        _need(isinstance(key, str) and key.isdigit() and isinstance(record, dict)
              and isinstance(record.get("attempts", {}), dict), "Invalid release rerun run state")
    return state


def _save_state(path, state):
    if path is None:
        return
    runs = state["runs"]
    if len(runs) > MAX_STATE_RUNS:
        keep = {key for key, record in runs.items() if record.get("pending_intent")}
        remaining = sorted((key for key in runs if key not in keep),
                           key=lambda key: runs[key].get("last_seen_at", 0), reverse=True)
        keep.update(remaining[:max(0, MAX_STATE_RUNS - len(keep))])
        state["runs"] = {key: runs[key] for key in runs if key in keep}
    atomic_json(Path(path), state)


def _parse_time(value):
    _need(isinstance(value, str) and value, "Missing GitHub timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ReleaseRerunError("Invalid GitHub timestamp") from error
    _need(parsed.tzinfo is not None, "GitHub timestamp lacks timezone")
    return parsed.astimezone(timezone.utc).timestamp()


class ReleaseRerunClient(GitHubClient):
    """Bounded GitHub reads plus a marker check over one bounded job log."""

    def job_log_markers(self, repository, job_id, markers, *, max_bytes=MAX_LOG_BYTES, timeout=20):
        _repo(repository)
        _need(type(job_id) is int and job_id > 0, "Invalid failed job identity")
        if self.requests >= self.max_requests or time.time() >= self.deadline:
            raise GitHubBudgetError("GitHub request budget exhausted")
        self.requests += 1
        end = time.monotonic() + min(timeout, max(0.01, self.deadline - time.time()))
        argv = ["gh", "api", "--hostname", "github.com", "--allow-escape-sequences",
                f"repos/{repository}/actions/jobs/{job_id}/logs"]
        environment = dict(os.environ, GH_PROMPT_DISABLED="1", GH_PAGER="cat")
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=environment, start_new_session=True)
        selector = selectors.DefaultSelector()
        raw = bytearray()
        try:
            os.set_blocking(child.stdout.fileno(), False)
            selector.register(child.stdout, selectors.EVENT_READ)
            while selector.get_map():
                if time.monotonic() >= end:
                    raise GitHubError("Job log read deadline")
                for key, _ in selector.select(min(0.2, max(0.0, end - time.monotonic()))):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        break
                    raw.extend(chunk)
                    if len(raw) > max_bytes:
                        raise GitHubError("Job log exceeds evidence limit")
            if child.wait(timeout=max(0.01, end - time.monotonic())) != 0:
                raise GitHubError("Job log unavailable")
            if time.monotonic() >= end:
                raise GitHubError("Job log read deadline")
        finally:
            if child.returncode is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=4)
            selector.close()
            child.stdout.close()
        text = ANSI.sub("", raw.decode("utf-8", errors="replace"))
        return all(marker in text for marker in markers)


def _is_runner_unavailable(job, config):
    policy = config["runner_unavailable"]
    if job.get("conclusion") != policy["conclusion"] or job.get("status") != "completed":
        return False
    # A real job always has a runner identity and at least the checkout/setup
    # steps. Empty runner identity plus zero steps is a queued job GitHub never
    # placed, not a failed build or test.
    if job.get("runner_name") or job.get("steps") != []:
        return False
    labels = job.get("labels")
    if not isinstance(labels, list) or not labels or not all(isinstance(item, str) for item in labels):
        return False
    return any(label.startswith(prefix) for label in labels for prefix in policy["label_prefixes"])


def _job_name(job):
    name = job.get("name")
    _need(isinstance(name, str) and 1 <= len(name) <= 500, "Malformed job name")
    return name


def evaluate_jobs(jobs, config, log_check):
    """Return a deterministic, bounded rerun decision for one completed attempt."""
    _need(isinstance(jobs, list), "Malformed job list")
    aggregate = set(config["aggregate_gate_jobs"])
    flakes = {(item["job"], item["conclusion"]): item for item in config["known_flakes"]}
    eligible, ineligible = [], []
    gates_failed = False
    for job in jobs:
        _need(isinstance(job, dict), "Malformed job entry")
        name = _job_name(job)
        status, conclusion = job.get("status"), job.get("conclusion")
        if status == "completed" and conclusion in SUCCESS_CONCLUSIONS:
            continue
        if name in aggregate:
            if status == "completed" and conclusion in GATE_CONCLUSIONS:
                gates_failed = True
                continue
            ineligible.append({"job": name, "conclusion": conclusion, "status": status,
                               "reason": "aggregate_gate_not_eligible", "transient": False})
            continue
        if status != "completed":
            ineligible.append({"job": name, "conclusion": conclusion, "status": status,
                               "reason": "job_not_completed", "transient": False})
            continue
        if _is_runner_unavailable(job, config):
            eligible.append({"job": name, "kind": "runner_unavailable", "conclusion": conclusion})
            continue
        flake = flakes.get((name, conclusion))
        if flake is not None:
            job_id = job.get("id")
            _need(type(job_id) is int and job_id > 0, "Failed job lacks identity")
            try:
                markers_match = log_check(job_id, flake["log_markers"])
            except GitHubError:
                ineligible.append({"job": name, "conclusion": conclusion, "status": status,
                                   "reason": "log_unavailable", "transient": True})
                continue
            if markers_match:
                eligible.append({"job": name, "kind": "known_flake", "conclusion": conclusion})
                continue
            ineligible.append({"job": name, "conclusion": conclusion, "status": status,
                               "reason": "flake_markers_not_found", "transient": False})
            continue
        ineligible.append({"job": name, "conclusion": conclusion, "status": status,
                           "reason": "ineligible_job", "transient": False})
    if ineligible:
        transient_only = all(item.get("transient") for item in ineligible)
        return {"eligible": eligible, "ineligible": ineligible, "gates_failed": gates_failed,
                "decision": "deferred" if transient_only else "blocked",
                "reason": "log_unavailable" if transient_only else "ineligible_jobs"}
    if not eligible:
        return {"eligible": [], "ineligible": [], "gates_failed": gates_failed,
                "decision": "blocked",
                "reason": "only_aggregate_gates_failed" if gates_failed else "no_eligible_failed_jobs"}
    return {"eligible": eligible, "ineligible": [], "gates_failed": gates_failed,
            "decision": "eligible", "reason": "all_non_success_jobs_eligible"}


class ReleaseRerunWatcher:
    """Observe one workflow; persist intent before any retry POST."""

    def __init__(self, client, config, state, state_path=None, *, apply=False):
        self.client = client
        self.config = config
        self.state = state
        self.state_path = state_path
        self.apply = bool(apply)
        self.log_cache = {}

    @property
    def armed(self):
        return self.apply and bool(self.config["apply"])

    def _save(self):
        _save_state(self.state_path, self.state)

    def _log_check(self, job_id, markers):
        if job_id not in self.log_cache:
            self.log_cache[job_id] = self.client.job_log_markers(
                self.config["repository"], job_id, markers)
        return self.log_cache[job_id]

    def _workflow_runs(self):
        repository = self.config["repository"]
        workflow_path = self.config["workflow_path"]
        filename = Path(workflow_path).name
        workflow = self.client.request(f"repos/{repository}/actions/workflows/{filename}")
        _need(isinstance(workflow, dict) and workflow.get("path") == workflow_path
              and workflow.get("state") == "active"
              and type(workflow.get("id")) is int and workflow["id"] > 0,
              "Workflow identity changed or is inactive")
        response = self.client.request(
            f"repos/{repository}/actions/workflows/{workflow['id']}/runs?per_page=10")
        _need(isinstance(response, dict) and isinstance(response.get("workflow_runs"), list),
              "Malformed workflow run list")
        runs = [run for run in response["workflow_runs"] if isinstance(run, dict)]
        _need(len(runs) == len(response["workflow_runs"]), "Malformed workflow run entry")
        return runs

    def _reconcile_pending(self, now):
        """Finish a previously journaled POST without ever replaying it."""
        repository = self.config["repository"]
        events = []
        for run_id in list(self.state["runs"]):
            record = self.state["runs"][run_id]
            intent = record.get("pending_intent")
            if not intent:
                continue
            attempt = intent.get("attempt")
            attempt_key = str(attempt)
            try:
                run = self.client.request(f"repos/{repository}/actions/runs/{run_id}")
            except GitHubError as error:
                if error.status in (404, 410):
                    record.setdefault("attempts", {})[attempt_key] = {
                        "decision": "rerun_uncertain", "at": now,
                        "reasons": ["pending run disappeared; refusing to replay POST"]}
                    record.pop("pending_intent", None)
                    self._save()
                    events.append({"run_id": int(run_id), "attempt": attempt,
                                   "decision": "rerun_uncertain", "reason": "pending_run_missing"})
                    continue
                raise
            _need(isinstance(run, dict) and run.get("id") == int(run_id),
                  "Pending run identity changed")
            current_attempt = run.get("run_attempt")
            if type(current_attempt) is int and current_attempt > attempt:
                record["reruns_requested"] = int(record.get("reruns_requested", 0)) + 1
                record["last_rerun_at"] = record.get("last_rerun_at") or intent.get("requested_at", now)
                record.setdefault("attempts", {})[attempt_key] = {
                    "decision": "rerun_requested", "at": now, "reconciled": True,
                    "eligible": intent.get("eligible", [])}
                record.pop("pending_intent", None)
                self._save()
                events.append({"run_id": int(run_id), "attempt": attempt,
                               "decision": "rerun_requested", "reason": "attempt_advanced"})
            else:
                record.setdefault("attempts", {})[attempt_key] = {
                    "decision": "rerun_uncertain", "at": now,
                    "reasons": ["request outcome uncertain; refusing to replay POST"]}
                record.pop("pending_intent", None)
                self._save()
                events.append({"run_id": int(run_id), "attempt": attempt,
                               "decision": "rerun_uncertain", "reason": "attempt_unchanged"})
        return events

    def tick(self, now):
        now = float(now)
        reconciled = self._reconcile_pending(now)
        runs = self._workflow_runs()
        base = {"at": now, "apply": self.armed, "reconciled": reconciled}
        if not runs:
            return dict(base, action="noop", reason="no_runs")
        latest = max(runs, key=lambda run: (_parse_time(run.get("created_at")), run.get("id", 0)))
        repository = self.config["repository"]
        workflow_path = self.config["workflow_path"]
        if (latest.get("path") != workflow_path
                or latest.get("repository", {}).get("full_name") != repository):
            return dict(base, action="noop", reason="latest_run_identity_mismatch",
                        run_id=latest.get("id"))
        if latest.get("event") not in self.config["allowed_events"]:
            return dict(base, action="noop", reason="latest_run_event_not_allowed",
                        run_id=latest.get("id"), event=latest.get("event"))
        title = latest.get("display_title")
        if not isinstance(title, str) or not any(title.startswith(prefix)
                                                  for prefix in self.config["run_title_prefixes"]):
            return dict(base, action="noop", reason="latest_run_title_not_selected",
                        run_id=latest.get("id"))
        run_id, attempt, head_sha = latest.get("id"), latest.get("run_attempt"), latest.get("head_sha")
        _need(type(run_id) is int and run_id > 0 and type(attempt) is int and 1 <= attempt <= 1000
              and isinstance(head_sha, str) and SHA.fullmatch(head_sha), "Malformed workflow run identity")
        created = _parse_time(latest.get("created_at"))
        if now - created > self.config["max_run_age_hours"] * 3600:
            return dict(base, action="noop", reason="latest_run_too_old", run_id=run_id)
        base.update(run_id=run_id, run_attempt=attempt, head_sha=head_sha)
        if latest.get("status") != "completed":
            return dict(base, action="noop", reason="latest_run_not_completed",
                        status=latest.get("status"))
        if latest.get("conclusion") != "failure":
            return dict(base, action="noop", reason="latest_run_not_failed",
                        conclusion=latest.get("conclusion"))

        runs_state = self.state["runs"]
        record = runs_state.setdefault(str(run_id), {
            "head_sha": head_sha, "created_at": latest.get("created_at"),
            "first_seen_at": now, "last_seen_at": now,
            "reruns_requested": 0, "last_rerun_at": None, "attempts": {}})
        _need(record.get("head_sha") in (None, head_sha), "Stored run head differs")
        record["last_seen_at"] = now
        attempts = record.setdefault("attempts", {})
        attempt_key = str(attempt)
        if attempt_key in attempts:
            decision = attempts[attempt_key].get("decision")
            return dict(base, action="noop", reason="attempt_already_decided",
                        decision=decision, detail=attempts[attempt_key])
        if int(record.get("reruns_requested", 0)) >= self.config["max_reruns_per_run"]:
            decision = {"decision": "blocked", "at": now, "reason": "max_reruns_reached"}
            if self.armed:
                attempts[attempt_key] = decision
                self._save()
            return dict(base, action="blocked", reason="max_reruns_reached")
        last_rerun = record.get("last_rerun_at")
        if last_rerun is not None and now - float(last_rerun) < self.config["min_seconds_between_reruns"]:
            return dict(base, action="noop", reason="cooldown")

        jobs = self.client.request(
            f"repos/{repository}/actions/runs/{run_id}/jobs?filter=latest&per_page=100")
        _need(isinstance(jobs, dict) and isinstance(jobs.get("jobs"), list),
              "Malformed workflow job list")
        total = jobs.get("total_count")
        if total is not None:
            _need(type(total) is int and total >= 0, "Malformed workflow job count")
            if total > len(jobs["jobs"]):
                # An admission decision is only as good as the inventory it read.
                # A run with more jobs than one page would have its tail silently
                # uninspected, so an ineligible failure could be missed and the
                # remaining jobs called eligible.
                decision = {"decision": "blocked", "at": now, "reason": "job_inventory_truncated",
                            "total_count": total, "reported": len(jobs["jobs"])}
                if self.armed:
                    attempts[attempt_key] = decision
                    self._save()
                return dict(base, action="blocked", reason="job_inventory_truncated",
                            total_count=total, reported=len(jobs["jobs"]))
        evaluated = evaluate_jobs(jobs["jobs"], self.config, self._log_check)
        summary = {
            "eligible": evaluated["eligible"],
            "ineligible": [{key: item[key] for key in ("job", "conclusion", "reason")}
                           for item in evaluated["ineligible"]],
        }
        if evaluated["decision"] == "deferred":
            return dict(base, action="deferred", reason=evaluated["reason"], **summary)
        if evaluated["decision"] != "eligible":
            decision = {"decision": "blocked", "at": now, "reason": evaluated["reason"], **summary}
            if self.armed:
                attempts[attempt_key] = decision
                self._save()
            return dict(base, action="blocked", reason=evaluated["reason"], **summary)
        if not self.armed:
            return dict(base, action="would_rerun", reason=evaluated["reason"],
                        reruns_requested=record.get("reruns_requested", 0), **summary)

        intent = {"run_id": run_id, "attempt": attempt, "head_sha": head_sha,
                  "requested_at": now, "eligible": evaluated["eligible"]}
        record["pending_intent"] = intent
        attempts[attempt_key] = {"decision": "rerun_intent", "at": now,
                                 "eligible": evaluated["eligible"]}
        self._save()
        endpoint = f"repos/{repository}/actions/runs/{run_id}/rerun-failed-jobs"
        try:
            self.client.request(endpoint, method="POST", body={"enable_debug_logging": False})
        except GitHubError as error:
            if error.status is not None and 400 <= error.status < 500:
                attempts[attempt_key] = {"decision": "rerun_rejected", "at": now,
                                         "reason": f"HTTP {error.status}",
                                         "eligible": evaluated["eligible"]}
                record.pop("pending_intent", None)
                self._save()
                return dict(base, action="rerun_rejected", reason="request_rejected",
                            status=error.status, **summary)
            # Timeout, network or 5xx: the write may or may not have happened.
            # Keep the durable intent for read-only reconciliation next tick.
            return dict(base, action="rerun_uncertain", reason="request_outcome_uncertain", **summary)
        record["reruns_requested"] = int(record.get("reruns_requested", 0)) + 1
        record["last_rerun_at"] = now
        attempts[attempt_key] = {"decision": "rerun_requested", "at": now,
                                 "eligible": evaluated["eligible"]}
        record.pop("pending_intent", None)
        self._save()
        return dict(base, action="rerun_requested", reason=evaluated["reason"],
                    reruns_requested=record["reruns_requested"], **summary)
