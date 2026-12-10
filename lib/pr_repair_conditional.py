"""Opt-in, operator-reviewed PR path contracts; not GitHub branch protection.

No YAML or expression evaluator runs here. Exact reviewed Git blobs authorize a
small literal/path matcher and explicit leaf job names. Missing coverage and
ambiguous provider data are unknown, never an empty successful requirement set.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
import re
from urllib.parse import quote

from github_maintenance import GitHubError, MaintenanceError

APP_ID = 15368
MAX_FILES = 300
MAX_WORKFLOWS = 30
SHA = re.compile(r"[a-f0-9]{40}")
WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml")


class ConditionalEvidenceError(GitHubError):
    """Deterministic evidence validation, not a failed transport read."""


def _need(value, message, error=ConditionalEvidenceError):
    if not value:
        raise error("Conditional required policy: " + message)


def _text(value, maximum=256):
    return (isinstance(value, str) and 0 < len(value) <= maximum
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _path(value):
    return (_text(value, 1024) and "\\" not in value and not value.startswith("/")
            and bool(PurePosixPath(value).parts)
            and str(PurePosixPath(value)) == value
            and all(p.casefold() not in {".", "..", ".git"}
                    for p in PurePosixPath(value).parts))


def _pattern(value):
    if not _path(value) or any(c in value for c in "!?[]{}+"):
        return False
    if value.endswith("/**"):
        return "*" not in value[:-3]
    return "**" not in value and "*" not in str(PurePosixPath(value).parent)


def path_matches(path, pattern):
    """Reviewed subset only: literal, final-component *, or terminal /**."""
    _need(_path(path) and _pattern(pattern), "unsupported path or pattern")
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return re.fullmatch(re.escape(pattern).replace(r"\*", "[^/]*"), path) is not None


def validate_contract(contract):
    """Validate operator data, without inferring anything from workflow names."""
    def need(value, message):
        _need(value, message, MaintenanceError)
    need(isinstance(contract, dict) and set(contract) == {
        "reviewed_target", "branch", "private_only", "workflows", "controls"},
        "invalid contract fields")
    need(isinstance(contract["reviewed_target"], str) and
         SHA.fullmatch(contract["reviewed_target"]), "invalid reviewed target")
    need(_path(contract["branch"]) and not any(c in contract["branch"] for c in "*?[]"),
         "invalid target branch")
    need(type(contract["private_only"]) is bool, "invalid private scope")
    workflows = contract["workflows"]
    need(isinstance(workflows, list) and 1 <= len(workflows) <= MAX_WORKFLOWS,
         "invalid workflow catalogue")
    paths, contexts = set(), set()
    for row in workflows:
        need(isinstance(row, dict), "invalid workflow")
        common = {"path", "blob", "disposition"}
        conditional = row.get("disposition") == "conditional"
        need(set(row) == common | ({"branches", "paths", "leaves"} if conditional else {"reason"}),
             "invalid workflow disposition fields")
        need(isinstance(row["path"], str) and WORKFLOW.fullmatch(row["path"])
             and row["path"] not in paths, "invalid or duplicate workflow path")
        paths.add(row["path"])
        need(isinstance(row["blob"], str) and SHA.fullmatch(row["blob"]), "invalid workflow blob")
        if not conditional:
            need(row["disposition"] == "excluded" and _text(row["reason"], 500),
                 "exclusion requires reviewed reason")
            continue
        branches = row["branches"]
        need(branches is None or isinstance(branches, list) and 1 <= len(branches) <= 20
             and all(_path(b) and not any(c in b for c in "*?[]") for b in branches)
             and len(set(branches)) == len(branches),
             "unsupported branch filter")
        patterns = row["paths"]
        need(isinstance(patterns, list) and 1 <= len(patterns) <= 300
             and all(_pattern(p) for p in patterns) and len(set(patterns)) == len(patterns),
             "unsupported path filter")
        leaves = row["leaves"]
        need(isinstance(leaves, list) and 1 <= len(leaves) <= 100, "missing leaf requirements")
        for leaf in leaves:
            need(isinstance(leaf, dict) and set(leaf) == {"job_id", "context", "app_id"},
                 "invalid leaf fields")
            need(isinstance(leaf["job_id"], str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,99}", leaf["job_id"])
                 and _text(leaf["context"]) and type(leaf["app_id"]) is int
                 and leaf["app_id"] == APP_ID, "invalid leaf identity")
            key = (row["path"], leaf["context"])
            need(key not in contexts, "duplicate leaf")
            contexts.add(key)
    need(1 <= len(contexts) <= 100, "invalid leaf count")
    controls = contract["controls"]
    need(isinstance(controls, dict) and len(controls) <= 20, "invalid control pins")
    need(all(_path(p) and p not in paths and isinstance(s, str) and SHA.fullmatch(s)
             for p, s in controls.items()), "invalid control blob")
    return contract


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def candidate_within_contract(contract, paths):
    """A worker cannot expand uncovered scope or edit its own contract pins."""
    controls = set(contract["controls"]) | {w["path"] for w in contract["workflows"]}
    workflows = [w for w in contract["workflows"] if w["disposition"] == "conditional"
                 and (w["branches"] is None or contract["branch"] in w["branches"])]
    return all(path not in controls and not path.startswith(".github/workflows/")
               and any(path_matches(path, p)
               for w in workflows for p in w["paths"]) for path in paths)


def conditional_required_checks(client, repository, pull, target, contract):
    """Snapshot exact source and complete PR files, using at most four pages.

    Transport/incomplete data raises GitHubError for the controller's bounded
    read backoff. Complete but unsupported scope returns unknown. The caller
    rechecks PR identity/target/count after observation and before publication.
    """
    validate_contract(contract)
    head, base = pull["head"], pull["base"]
    number, head_sha = pull["number"], head["sha"]
    unknown = lambda reason: {"known": False, "reason": reason, "requirements": [],
                              "fingerprint": None, "scope": "operator_reviewed_path_contract"}
    if base["ref"] != contract["branch"]:
        return unknown("target_branch_outside_contract")
    if contract["private_only"] and (base.get("repo", {}).get("private") is not True
                                     or head.get("repo", {}).get("private") is not True):
        return unknown("repository_visibility_outside_contract")
    count = pull.get("changed_files")
    _need(type(count) is int and count >= 0, "missing changed-file count")
    if not 1 <= count <= MAX_FILES:
        return unknown("changed_file_count_outside_contract")
    prefix = f"repos/{repository}"
    expected = {w["path"]: w["blob"] for w in contract["workflows"]}
    for revision in dict.fromkeys([target, head_sha]):
        catalogue = client.request(prefix + f"/contents/.github/workflows?ref={revision}")
        _need(isinstance(catalogue, list) and 1 <= len(catalogue) <= MAX_WORKFLOWS,
              "incomplete workflow catalogue")
        actual = {}
        for row in catalogue:
            _need(isinstance(row, dict) and row.get("type") == "file"
                  and isinstance(row.get("path"), str) and WORKFLOW.fullmatch(row["path"])
                  and row["path"] not in actual and isinstance(row.get("sha"), str)
                  and SHA.fullmatch(row["sha"]), "unsupported workflow catalogue entry")
            actual[row["path"]] = row["sha"]
        if actual != expected:
            return unknown("workflow_catalogue_changed")
        for path, blob in contract["controls"].items():
            row = client.request(prefix + f"/contents/{quote(path, safe='/')}?ref={revision}")
            _need(isinstance(row, dict) and row.get("path") == path
                  and row.get("type") == "file" and isinstance(row.get("sha"), str)
                  and SHA.fullmatch(row["sha"]), "incomplete control identity")
            if row["sha"] != blob:
                return unknown("control_blob_changed")
    rows = client.pages(prefix + f"/pulls/{number}/files", max_pages=4)
    _need(isinstance(rows, list) and len(rows) == count, "incomplete changed-file inventory")
    files, seen = [], set()
    for row in rows:
        _need(isinstance(row, dict) and _path(row.get("filename")), "invalid changed path")
        path, status = row["filename"], row.get("status")
        _need(path not in seen, "duplicate changed path")
        _need(isinstance(status, str), "missing changed-file status")
        seen.add(path)
        if status not in {"added", "modified", "removed"} or row.get("previous_filename") is not None:
            return unknown("ambiguous_changed_file_status")
        files.append({"path": path, "status": status})
    applicable, covered = [], set()
    for row in contract["workflows"]:
        if row["disposition"] != "conditional" or row["branches"] is not None and base["ref"] not in row["branches"]:
            continue
        matches = {f["path"] for f in files if any(path_matches(f["path"], p) for p in row["paths"])}
        if matches:
            covered |= matches
            applicable.extend(dict(leaf, workflow_path=row["path"]) for leaf in row["leaves"])
    if not applicable:
        return unknown("no_applicable_pr_workflow")
    if covered != seen:
        return unknown("uncovered_changed_paths")
    files.sort(key=lambda x: x["path"])
    applicable.sort(key=lambda x: (x["workflow_path"], x["context"]))
    fingerprint = _digest({"repository": repository, "pull_request": number,
                           "head": head_sha, "target": target, "contract": contract,
                           "files": files, "requirements": applicable})
    return {"known": True, "reason": None, "requirements": applicable,
            "fingerprint": fingerprint, "scope": "operator_reviewed_path_contract"}


def _run_link(run, repository, number, head, target, branch):
    pulls = run.get("pull_requests")
    _need(isinstance(pulls, list) and len(pulls) <= 1000
          and all(isinstance(p, dict) and isinstance(p.get("head"), dict)
                  and isinstance(p.get("base"), dict) for p in pulls)
          and isinstance(run.get("repository"), dict)
          and isinstance(run.get("head_repository"), dict), "incomplete run association")
    _need(run["repository"].get("full_name") == repository
          and run["head_repository"].get("full_name") == repository, "run repository differs")
    _need(bool(pulls), "missing PR run association")
    _need(all(type(p.get("number")) is int and p["number"] > 0
              and isinstance(p["head"].get("sha"), str) and SHA.fullmatch(p["head"]["sha"])
              and isinstance(p["base"].get("sha"), str) and SHA.fullmatch(p["base"]["sha"])
              and _path(p["base"].get("ref")) for p in pulls), "incomplete PR run source")
    return any(type(p.get("number")) is int and p["number"] == number
               and p["head"].get("sha") == head and p["base"].get("sha") == target
               and p["base"].get("ref") == branch for p in pulls)


def bind_conditional_checks(client, repository, number, head, target, branch, revisions,
                            requirements, checks):
    """Resolve each named check to its reviewed workflow and current attempt.

    Name/App alone is insufficient. Unbound or absent leaves cannot authorize a
    repair, even if an unrelated check is red. A genuine bound failed leaf can.
    No success is inherited from a previous head or a default-branch run.
    """
    prefix = f"repos/{repository}"
    workflows, latest_runs, inflight, jobs, runs = {}, {}, {}, {}, {}
    identities, missing = {}, []
    for requirement in requirements:
        path = requirement["workflow_path"]
        if path not in workflows:
            workflow = client.request(prefix + "/actions/workflows/" + quote(PurePosixPath(path).name, safe=""))
            _need(isinstance(workflow, dict) and workflow.get("path") == path
                  and type(workflow.get("id")) is int and workflow["id"] > 0
                  and workflow.get("state") == "active", "workflow provider identity unavailable")
            workflows[path] = workflow["id"]
            catalogue = {}
            for revision in revisions:
                rows = client.pages(prefix + f"/actions/workflows/{workflow['id']}/runs?event=pull_request&head_sha={revision}",
                                    field="workflow_runs", max_pages=5)
                _need(isinstance(rows, list) and len(rows) <= 500, "incomplete PR run catalogue")
                for row in rows:
                    _need(isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0
                          and type(row.get("run_attempt")) is int and row["run_attempt"] > 0
                          and row.get("workflow_id") == workflow["id"] and row.get("path") == path
                          and row.get("head_sha") == revision and row.get("event") == "pull_request"
                          and isinstance(row.get("status"), str), "PR run catalogue identity differs")
                    _need(row["id"] not in catalogue, "duplicate PR run identity")
                    catalogue[row["id"]] = row
            linked = [r for r in catalogue.values()
                      if _run_link(r, repository, number, head, target, branch)]
            latest_runs[path] = max(linked, key=lambda r: (r["id"], r["run_attempt"]), default=None)
            # Rerunning an older run does not allocate a newer run ID. Its
            # current pending attempt must also fence an otherwise green run.
            inflight[path] = any(r["status"] != "completed" for r in linked)
        latest = latest_runs[path]
        # A newer queued run may have no check/job yet. Select the run before
        # inspecting leaves; never combine matrix jobs from separate runs.
        if latest is None or inflight[path]:
            missing.append({"workflow_path": path, "context": requirement["context"]})
            continue
        found = []
        candidates = [c for c in checks if c["kind"] == "check" and c["name"] == requirement["context"]
                      and c["app_id"] == APP_ID]
        _need(len(candidates) <= 10, "ambiguous check inventory")
        for check in candidates:
            match = re.fullmatch(r"https://github\.com/" + re.escape(repository)
                                 + r"/actions/runs/(\d+)/job/(\d+)(?:\?.*)?", check["url"])
            if not match:
                continue
            run_id, job_id = map(int, match.groups())
            if run_id != latest["id"]:
                continue
            if job_id not in jobs:
                jobs[job_id] = client.request(prefix + f"/actions/jobs/{job_id}")
            if run_id not in runs:
                runs[run_id] = client.request(prefix + f"/actions/runs/{run_id}")
            job, run = jobs[job_id], runs[run_id]
            _need(isinstance(job, dict) and isinstance(run, dict), "incomplete job/run identity")
            linked = _run_link(run, repository, number, head, target, branch)
            if not (job.get("id") == job_id and job.get("run_id") == run_id
                    and job.get("head_sha") == check["head_sha"] and check["head_sha"] in revisions
                    and job.get("name") == requirement["context"]
                    and job.get("status") == check["status"] and job.get("conclusion") == check["conclusion"]
                    and job.get("check_run_url") == f"https://api.github.com/{prefix}/check-runs/{check['id']}"
                    and run.get("id") == run_id and type(run.get("run_attempt")) is int
                    and run["run_attempt"] == latest["run_attempt"]
                    and job.get("run_attempt") == run["run_attempt"]
                    and run.get("head_sha") == latest["head_sha"] and run.get("head_sha") in revisions
                    and run.get("event") == "pull_request"
                    and run.get("status") == "completed"
                    and run.get("path") == path and run.get("workflow_id") == workflows[path]
                    and (run.get("repository") or {}).get("full_name") == repository
                    and (run.get("head_repository") or {}).get("full_name") == repository and linked):
                continue
            found.append((check, run_id, run["run_attempt"]))
        if not found:
            missing.append({"workflow_path": path, "context": requirement["context"]})
            continue
        chosen = [c for c, _, _ in found]
        _need(len(chosen) == 1, "ambiguous current leaf job")
        key = (path, requirement["context"])
        identities[key] = chosen[0]
    return {"known": not missing, "missing": missing,
            "successful": all(c["status"] == "completed" and c["conclusion"] == "success"
                              for c in identities.values()) and not missing,
            "checks": list(identities.values()),
            "runs": [{"workflow_path": p, "id": r["id"], "run_attempt": r["run_attempt"]}
                     for p, r in sorted(latest_runs.items()) if r is not None]}
