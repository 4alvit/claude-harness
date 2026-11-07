"""Current Actions evidence for live-policy PRs, separate from required rules.

PR runs prove a current head/target association. Push and non-Actions checks
are explicitly head-only. Catalogue absence is not proof of workflow triggers.
All reads share the controller client's existing deadline and request budget.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from urllib.parse import urlencode

from github_maintenance import GitHubError, SHA

APP_ID = 15368
ROUTINE = {"success", "neutral", "skipped"}
FAILED = {"failure", "timed_out", "startup_failure", "action_required", "stale"}


def _need(value, message):
    if not value:
        raise GitHubError("Live Actions evidence: " + message)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def _run(row, repository):
    _need(isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0
          and type(row.get("workflow_id")) is int and row["workflow_id"] > 0
          and type(row.get("run_attempt")) is int and row["run_attempt"] > 0
          and isinstance(row.get("head_sha"), str) and SHA.fullmatch(row["head_sha"])
          and isinstance(row.get("path"), str) and len(row["path"]) <= 500
          and isinstance(row.get("event"), str) and isinstance(row.get("status"), str)
          and "conclusion" in row and (row["conclusion"] is None or isinstance(row["conclusion"], str)),
          "incomplete run identity")
    _need(isinstance(row.get("repository"), dict)
          and row["repository"].get("full_name") == repository
          and isinstance(row.get("head_repository"), dict)
          and row["head_repository"].get("full_name") == repository, "run repository differs")


def _pr_source(run, number, head, target, branch):
    rows = run.get("pull_requests")
    _need(isinstance(rows, list) and 1 <= len(rows) <= 1000, "missing PR run association")
    for row in rows:
        _need(isinstance(row, dict) and type(row.get("number")) is int
              and isinstance(row.get("head"), dict) and isinstance(row.get("base"), dict)
              and isinstance(row["head"].get("sha"), str) and SHA.fullmatch(row["head"]["sha"])
              and isinstance(row["base"].get("sha"), str) and SHA.fullmatch(row["base"]["sha"])
              and isinstance(row["base"].get("ref"), str), "incomplete PR run source")
    relevant = [r for r in rows if r["number"] == number and r["head"]["sha"] == head]
    _need(len(relevant) <= 1, "ambiguous PR run source")
    source = relevant[0]["base"] if relevant else None
    return bool(relevant), bool(source and source["sha"] == target and source["ref"] == branch), source


def live_actions_evidence(client, repository, number, head, target, branch,
                          head_ref, revisions, trusted, checks, downstream):
    """Return qualifying checks and a fresh evidence fingerprint, never rules.

    Unknown positive Actions checks cannot satisfy a required context. Raw
    failed/pending checks remain controller blockers; unbound failures cannot
    authorize a worker. Third-party contexts retain their head/App semantics.
    """
    prefix = f"repos/{repository}"
    trusted_path = lambda p: isinstance(p, str) and any(fnmatch.fnmatchcase(p, pattern) for pattern in trusted)
    provider_workflows, catalogue = {}, {}

    def workflow(run):
        wid = run["workflow_id"]
        if wid not in provider_workflows:
            row = client.request(prefix + f"/actions/workflows/{wid}")
            _need(isinstance(row, dict) and row.get("id") == wid
                  and isinstance(row.get("path"), str) and row.get("state") == "active",
                  "workflow provider unavailable")
            provider_workflows[wid] = row["path"]
        _need(provider_workflows[wid] == run["path"], "workflow path/ID differs")

    if trusted:
        queries = [("pull_request", rev) for rev in revisions] + [("push", head)]
        for event, revision in queries:
            params = {"event": event, "head_sha": revision}
            if event == "push":
                params["branch"] = head_ref
            rows = client.pages(prefix + "/actions/runs?" + urlencode(params),
                                field="workflow_runs", max_pages=5)
            _need(isinstance(rows, list) and len(rows) <= 500, "incomplete run catalogue")
            for row in rows:
                _need(isinstance(row, dict) and row.get("event") == event
                      and row.get("head_sha") == revision and isinstance(row.get("path"), str),
                      "run catalogue filter differs")
                if not trusted_path(row["path"]):
                    continue
                _run(row, repository)
                workflow(row)
                current_target = False
                pr_source = None
                if event == "pull_request":
                    relevant, current_target, pr_source = _pr_source(row, number, head, target, branch)
                    if not relevant:
                        continue
                else:
                    _need(row.get("head_branch") == head_ref, "push branch differs")
                _need(row["id"] not in catalogue, "duplicate run catalogue identity")
                catalogue[row["id"]] = dict(row, current_target=current_target,
                    pr_base_sha=pr_source["sha"] if pr_source else None,
                    pr_base_ref=pr_source["ref"] if pr_source else None)

    groups = {}
    for row in catalogue.values():
        groups.setdefault(row["workflow_id"], []).append(row)
    selected, pending, reasons = {}, False, []
    for wid, rows in groups.items():
        prs = [r for r in rows if r["event"] == "pull_request"]
        candidates = prs or rows
        latest = max(candidates, key=lambda r: (r["id"], r["run_attempt"]))
        selected[wid] = latest
        # PR obligations dominate push, even when they are stale/queued. An
        # older run ID retried now is also pending current work, not old green.
        if any(r["status"] != "completed" for r in rows):
            pending = True
        if latest["event"] == "pull_request" and not latest["current_target"]:
            reasons.append("stale_pr_run_target")
        if latest["status"] == "completed" and latest["conclusion"] not in ROUTINE | FAILED:
            reasons.append("unqualified_run_conclusion")

    jobs, runs, qualified, evidence, excluded, diagnostics = {}, {}, [], [], [], []
    downstream_by_id = {r["id"]: r for r in downstream}
    bound_failure_runs = set()
    for check in checks:
        is_actions = check["kind"] == "check" and check["app_id"] == APP_ID
        is_downstream = check["kind"] == "workflow_job"
        if not is_actions and not is_downstream:
            # These providers have no Actions event/attempt identity to invent.
            qualified.append(check)
            evidence.append({"kind": "provider_head_only", "check": check})
            continue
        scope = None
        match = re.fullmatch(r"https://github\.com/" + re.escape(repository)
                             + r"/actions/runs/(\d+)/job/(\d+)(?:\?.*)?", check["url"])
        if match:
            run_id, job_id = map(int, match.groups())
            if run_id not in runs:
                runs[run_id] = client.request(prefix + f"/actions/runs/{run_id}")
            run = runs[run_id]
            _run(run, repository)
            _need(run["id"] == run_id, "run response ID differs")
            if trusted_path(run["path"]):
                workflow(run)
                if job_id not in jobs:
                    jobs[job_id] = client.request(prefix + f"/actions/jobs/{job_id}")
                job = jobs[job_id]
                _need(isinstance(job, dict), "missing job identity")
                exact = (job.get("id") == job_id and job.get("run_id") == run_id
                         and job.get("run_attempt") == run["run_attempt"]
                         and job.get("head_sha") == check["head_sha"] and check["head_sha"] in revisions
                         and job.get("name") == check["name"] and job.get("status") == check["status"]
                         and job.get("conclusion") == check["conclusion"])
                if is_actions:
                    exact = exact and job.get("check_run_url") == f"https://api.github.com/{prefix}/check-runs/{check['id']}"
                else:
                    exact = exact and check["id"] == job_id and check["run_id"] == run_id and check["run_attempt"] == run["run_attempt"]
                if run["status"] != "completed":
                    pending = True
                if exact and run["status"] == "completed":
                    if run["event"] in {"pull_request", "push"}:
                        latest = selected.get(run["workflow_id"])
                        if run_id not in catalogue:
                            reasons.append("actions_run_missing_from_catalogue")
                        if (latest is not None and latest["id"] == run_id
                                and latest["run_attempt"] == run["run_attempt"]
                                and latest["head_sha"] == run["head_sha"]
                                and run["head_sha"] == check["head_sha"]
                                and latest["event"] == run["event"]
                                and latest["status"] == run["status"]
                                and latest["conclusion"] == run["conclusion"]):
                            if run["event"] == "pull_request":
                                relevant, current_target, source = _pr_source(run, number, head, target, branch)
                                same_source = (relevant and source["sha"] == latest["pr_base_sha"]
                                               and source["ref"] == latest["pr_base_ref"])
                                if same_source and current_target and latest["current_target"]:
                                    scope = "pull_request_head_and_target"
                                elif (same_source and source["ref"] == branch and source["sha"] != target
                                      and run["head_sha"] == head and check["head_sha"] == head
                                      and check["status"] == "completed" and check["conclusion"] in FAILED
                                      and run["conclusion"] in FAILED):
                                    # Historical integration evidence can inform
                                    # a proposal, never positive qualification.
                                    # HEAD metadata is not a checkout guarantee.
                                    scope = "historical_pr_failure_only"
                                    diagnostics.append({"run_id": run_id, "run_attempt": run["run_attempt"],
                                        "job_id": job_id, "head_sha": head, "historical_base_sha": source["sha"],
                                        "target_branch": branch, "current_target_sha": target})
                            elif run["head_sha"] == head and run.get("head_branch") == head_ref:
                                scope = "push_head_only"
                    elif run["event"] == "workflow_run":
                        admitted = downstream_by_id.get(run_id)
                        if (admitted and admitted["run_attempt"] == run["run_attempt"]
                                and admitted["head_sha"] == run["head_sha"] and admitted["path"] == run["path"]):
                            scope = "trusted_workflow_run_jobs"
                if scope is not None:
                    qualified.append(check)
                    evidence.append({"kind": scope, "check": check, "run_id": run_id,
                                     "run_attempt": run["run_attempt"], "workflow_id": run["workflow_id"],
                                     "workflow_path": run["path"], "job_id": job_id})
                    if check["conclusion"] in FAILED:
                        bound_failure_runs.add(run_id)
        if scope is None:
            excluded.append({"kind": check["kind"], "id": check["id"], "name": check["name"]})
            if check["status"] != "completed":
                pending = True
            elif check["conclusion"] in FAILED:
                reasons.append("unbound_actions_failure")
    for run in selected.values():
        if run["status"] == "completed" and run["conclusion"] in FAILED and run["id"] not in bound_failure_runs:
            reasons.append("failed_run_without_current_job_evidence")
    relevant_ids = {r["id"] for r in selected.values()} | {
        r["id"] for r in catalogue.values() if r["status"] != "completed"}
    source_runs = [{k: r[k] for k in ("id", "workflow_id", "path", "event", "head_sha", "run_attempt", "status", "conclusion", "current_target", "pr_base_sha", "pr_base_ref")}
                   for r in sorted(catalogue.values(), key=lambda r: r["id"]) if r["id"] in relevant_ids]
    evidence.sort(key=lambda e: (e["kind"], e["check"]["kind"], str(e["check"]["id"])))
    excluded.sort(key=lambda e: (e["kind"], str(e["id"])))
    diagnostics.sort(key=lambda d: (d["run_id"], d["job_id"]))
    raw_pending = any(c["status"] != "completed" or c["conclusion"] not in ROUTINE | FAILED for c in checks)
    diagnostic_admission = bool(diagnostics) and not pending and not raw_pending and set(reasons) <= {"stale_pr_run_target"}
    result = {"known": not reasons, "pending": pending, "checks": qualified,
              "reasons": sorted(set(reasons)), "excluded": excluded, "runs": source_runs,
              "scopes": sorted({e["kind"] for e in evidence}),
              "diagnostic_failure_admissible": diagnostic_admission, "diagnostics": diagnostics}
    result["fingerprint"] = _digest({"repository": repository, "pr": number, "head": head,
                                     "target": target, "branch": branch, "head_ref": head_ref,
                                     "runs": source_runs, "evidence": evidence,
                                     "excluded": excluded, "reasons": result["reasons"], "pending": pending,
                                     "diagnostics": diagnostics, "diagnostic_failure_admissible": diagnostic_admission})
    return result
