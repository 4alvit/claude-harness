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
from urllib.parse import urlencode, quote
from datetime import datetime, timezone

from github_maintenance import GitHubError, SHA

APP_ID = 15368
ROUTINE = {"success", "neutral", "skipped"}
FAILED = {"failure", "timed_out", "startup_failure", "action_required", "stale"}



class ActionsEvidenceError(GitHubError):
    """Deterministic validation failure, distinct from an unavailable read."""


def _need(value, message):
    if not value:
        raise ActionsEvidenceError("Live Actions evidence: " + message)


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
    # A terminal cancellation is never positive CI. It can accompany a repair
    # proposal only when every cancelled check is an exact current-target PR
    # job in the same latest trusted FAILED run as a verified failed sibling.
    # This does not claim fail-fast caused the cancellation, or make it optional.
    cancelled = sorted((c for c in checks if c["status"] == "completed"
                        and c["conclusion"] == "cancelled"),
                       key=lambda c: (c["kind"], str(c["id"]), c["head_sha"]))
    cancelled_keys = [(c["kind"], c["id"], c["head_sha"]) for c in cancelled]
    all_keys = [(c["kind"], c["id"], c["head_sha"]) for c in checks]
    bindings, failed_siblings = [], {}
    exact_cancelled = (bool(cancelled) and len(set(cancelled_keys)) == len(cancelled_keys)
                       and len(set(all_keys)) == len(all_keys))
    for check in cancelled:
        matches = [e for e in evidence if e["kind"] == "pull_request_head_and_target"
                   and e["check"] == check and check["kind"] == "check"
                   and check["app_id"] == APP_ID and check["head_sha"] in revisions
                   and type(check["id"]) is int and check["id"] > 0]
        if len(matches) != 1:
            exact_cancelled = False
            continue
        bound = matches[0]
        run = catalogue[bound["run_id"]]
        siblings = [e for e in evidence if e["kind"] == "pull_request_head_and_target"
                    and e.get("run_id") == bound["run_id"]
                    and e.get("run_attempt") == bound["run_attempt"]
                    and e["check"]["kind"] == "check" and e["check"]["app_id"] == APP_ID
                    and e["check"]["head_sha"] == check["head_sha"] and e["check"]["conclusion"] in FAILED
                    and type(e["check"]["id"]) is int and e["check"]["id"] > 0]
        if (run["status"] != "completed" or run["conclusion"] != "failure"
                or run["event"] != "pull_request" or not run["current_target"]
                or run["id"] not in bound_failure_runs or not siblings):
            exact_cancelled = False
            continue
        bindings.append({k: bound[k] for k in ("run_id", "run_attempt", "workflow_id", "workflow_path", "job_id")}
                        | {"check_id": check["id"], "check_head_sha": check["head_sha"]})
        failed_siblings[run["id"]] = sorted([
            {"job_id": e["job_id"], "check_id": e["check"]["id"]} for e in siblings],
            key=lambda e: (e["job_id"], e["check_id"]))
    cancelled_diagnostic = {"schema": "current-target-failed-run-cancelled-siblings-v1",
        "admissible": exact_cancelled and not pending and not reasons
            and not any(c["status"] != "completed" or c["conclusion"] not in ROUTINE | FAILED | {"cancelled"} for c in checks),
        "repository": repository, "pull_request": number, "head_sha": head,
        "target_sha": target, "target_branch": branch,
        "bindings": bindings,
        "failed_siblings": [{"run_id": run_id, "jobs": failed_siblings[run_id]}
                            for run_id in sorted(failed_siblings)]}
    cancelled_diagnostic["fingerprint"] = _digest(cancelled_diagnostic)
    result = {"known": not reasons, "pending": pending, "checks": qualified,
              "reasons": sorted(set(reasons)), "excluded": excluded, "runs": source_runs,
              "scopes": sorted({e["kind"] for e in evidence}),
              "diagnostic_failure_admissible": diagnostic_admission, "diagnostics": diagnostics}
    result["fingerprint"] = _digest({"repository": repository, "pr": number, "head": head,
                                     "target": target, "branch": branch, "head_ref": head_ref,
                                     "runs": source_runs, "evidence": evidence,
                                     "excluded": excluded, "reasons": result["reasons"], "pending": pending,
                                     "diagnostics": diagnostics, "diagnostic_failure_admissible": diagnostic_admission})
    result["cancelled_failed_run_diagnostic"] = cancelled_diagnostic
    return result


def validate_optional_metadata_contract(entries, trusted):
    """Reviewed metadata authority must be disjoint from product workflows."""
    _need(isinstance(entries, list) and 1 <= len(entries) <= 16, 'invalid optional metadata list')
    seen, paths = set(), {}
    for row in entries:
        _need(isinstance(row, dict) and set(row) == {'version','workflow_id','path','event','app_id','context','workflow_blob_sha'}, 'invalid optional metadata identity')
        _need(type(row['version']) is int and row['version']==1
            and type(row['workflow_id']) is int and 0<row['workflow_id']<2**53
            and type(row['app_id']) is int and row['app_id']==APP_ID
            and isinstance(row['path'],str) and re.fullmatch(r'\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml',row['path'])
            and isinstance(row['event'],str) and row['event'] in {'pull_request','push'}
            and isinstance(row['context'],str) and 0<len(row['context'])<=256
            and not any(ord(c)<32 or ord(c)==127 for c in row['context'])
            and isinstance(row['workflow_blob_sha'],str) and SHA.fullmatch(row['workflow_blob_sha']), 'invalid optional metadata fields')
        _need(not any(fnmatch.fnmatchcase(row['path'],p) for p in trusted), 'optional metadata overlaps product workflows')
        key=(row['context'],row['app_id'])
        _need(key not in seen and paths.get(row['workflow_id'],(row['path'],row['workflow_blob_sha']))==(row['path'],row['workflow_blob_sha']), 'ambiguous optional metadata contract')
        seen.add(key);paths[row['workflow_id']]=(row['path'],row['workflow_blob_sha'])


def _metadata_created(run):
    value=run.get('created_at')
    _need(isinstance(value,str), 'optional catalogue creation time missing')
    try: parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    except ValueError: raise ActionsEvidenceError('Live Actions evidence: invalid optional creation time') from None
    _need(parsed.tzinfo is not None and parsed.utcoffset()==timezone.utc.utcoffset(parsed), 'optional creation timezone differs')
    return parsed.timestamp()


def bind_optional_cancelled_checks(client, repository, number, head, target, branch,
        head_ref, revisions, entries, trusted, required, policy_known, checks, policy_fingerprints=None):
    """Classify exact optional cancellation as terminal, never successful.

    The entire metadata catalogue remains authoritative for pending work. A
    superseded cancellation also needs a concrete latest successful check/job.
    This does not reconcile any automation or controller publication intent.
    """
    validate_optional_metadata_contract(entries,trusted)
    prefix='repos/'+repository
    catalogue, latest, run_cache, job_cache, blobs = {}, {}, {}, {}, {}
    admitted, reasons, pending = [], [], False
    def source(run):
        if run['event']=='pull_request':
            relevant,current,_=_pr_source(run,number,head,target,branch);return relevant and current and run.get('head_branch')==head_ref
        return run['event']=='push' and run['head_sha']==head and run.get('head_branch')==head_ref
    def facts(run):
        return {k:run.get(k) for k in ['id','workflow_id','path','event','head_sha','head_branch','run_attempt','status','conclusion','created_at','pull_requests']}
    def read_run(run_id,attempt=None):
        key=(run_id,attempt)
        if key not in run_cache:
            suffix=f'/attempts/{attempt}' if attempt is not None else ''
            run_cache[key]=client.request(prefix+f'/actions/runs/{run_id}'+suffix)
            _run(run_cache[key],repository)
            _need(run_cache[key]['id']==run_id and (attempt is None or run_cache[key]['run_attempt']==attempt), 'optional run response differs')
        return run_cache[key]
    def read_job(job_id):
        if job_id not in job_cache:job_cache[job_id]=client.request(prefix+f'/actions/jobs/{job_id}')
        _need(isinstance(job_cache[job_id],dict), 'optional job missing')
        return job_cache[job_id]
    def check_key(check):return (check['kind'],check['id'])
    duplicate_checks=len({check_key(c) for c in checks})!=len(checks)
    # Exact reviewed workflow blob at both PR source and target. A path/name
    # that remains the same after a workflow edit cannot demote product work.
    for contract in entries:
        wid,event=contract['workflow_id'],contract['event'];key=(wid,event)
        if key in catalogue:continue
        provider=client.request(prefix+f'/actions/workflows/{wid}')
        _need(isinstance(provider,dict) and provider.get('id')==wid and provider.get('path')==contract['path'] and provider.get('state')=='active', 'optional workflow provider differs')
        for revision in sorted(set(revisions+([target] if event=='pull_request' else []))):
            blob_key=(contract['path'],revision)
            if blob_key not in blobs:
                row=client.request(prefix+'/contents/'+quote(contract['path'],safe='/')+'?ref='+revision)
                _need(isinstance(row,dict) and row.get('type')=='file' and isinstance(row.get('sha'),str) and SHA.fullmatch(row['sha']), 'optional workflow blob unknown')
                blobs[blob_key]=row['sha']
            if blobs[blob_key]!=contract['workflow_blob_sha']:reasons.append('optional_metadata_workflow_changed')
        rows,seen=[],set()
        for revision in (revisions if event=='pull_request' else [head]):
            params={'event':event,'head_sha':revision}
            if event=='push':params['branch']=head_ref
            found=client.pages(prefix+f'/actions/workflows/{wid}/runs?'+urlencode(params),field='workflow_runs',max_pages=5)
            _need(isinstance(found,list) and len(found)<=500,'optional catalogue incomplete')
            for run in found:
                _run(run,repository);_metadata_created(run)
                _need(run['workflow_id']==wid and run['path']==contract['path'] and run['event']==event and run['head_sha']==revision and run['id'] not in seen,'optional catalogue identity differs')
                seen.add(run['id'])
                if not source(run): reasons.append('optional_metadata_catalogue_source_unbound')
                if run['status']!='completed':pending=True
                rows.append(run)
        catalogue[key]=sorted(rows,key=lambda r:(_metadata_created(r),r['id'],r['run_attempt']))
        if rows:latest[key]=max(rows,key=lambda r:(_metadata_created(r),r['id'],r['run_attempt']))
        # Catalogue snapshots can lag retries even when no cancelled raw check
        # remains. Re-read every bounded current run, not just the selected one.
        # The client's deadline/request budget still bounds the total work.
        for row in catalogue[key]:
            current=read_run(row['id'])
            if current['status']!='completed':pending=True
            if facts(current)!=facts(row) or not source(current):
                reasons.append('optional_metadata_catalogue_changed')
    def bind(check,contract,run,want):
        jobmatch=re.fullmatch(r'https://github\.com/'+re.escape(repository)+r'/actions/runs/(\d+)/job/(\d+)(?:\?.*)?',check['url'])
        if not jobmatch:return None
        run_id,job_id=map(int,jobmatch.groups());job=read_job(job_id)
        exact=(check['kind']=='check' and check['app_id']==contract['app_id'] and check['name']==contract['context']
            and run['id']==run_id and run['workflow_id']==contract['workflow_id'] and run['path']==contract['path'] and run['event']==contract['event']
            and source(run) and run['head_sha']==check['head_sha'] and check['head_sha'] in revisions
            and check['status']=='completed' and check['conclusion']==want
            and job.get('id')==job_id and job.get('run_id')==run_id and job.get('run_attempt')==run['run_attempt']
            and job.get('head_sha')==check['head_sha'] and job.get('name')==check['name'] and job.get('status')=='completed' and job.get('conclusion')==want
            and job.get('check_run_url')==f'https://api.github.com/{prefix}/check-runs/{check["id"]}')
        return {'kind':check['kind'],'id':check['id'],'head_sha':check['head_sha'],'context':check['name'],'app_id':check['app_id'],
                'run_id':run_id,'run_attempt':run['run_attempt'],'workflow_id':run['workflow_id'],'workflow_path':run['path'],'event':run['event'],'job_id':job_id} if exact else None
    cancelled=[c for c in checks if c['status']=='completed' and c['conclusion']=='cancelled']
    for check in cancelled:
        matches=[c for c in entries if c['context']==check['name'] and c['app_id']==check['app_id']]
        veto=any(r['context']==check['name'] and (r['app_id'] is None or r['app_id']==check['app_id']) for r in required)
        reason=None;proof=None
        if veto:reason='optional_cancelled_required_veto'
        elif not policy_known:reason='optional_cancelled_required_policy_unknown'
        elif duplicate_checks or len(matches)!=1 or check['kind']!='check':reason='optional_cancelled_identity_unbound'
        elif pending:reason='optional_metadata_active'
        elif reasons:reason='optional_cancelled_evidence_unbound'
        else:
            contract=matches[0];match=re.fullmatch(r'https://github\.com/'+re.escape(repository)+r'/actions/runs/(\d+)/job/(\d+)(?:\?.*)?',check['url'])
            if match:
                run_id,job_id=map(int,match.groups());job=read_job(job_id);current=read_run(run_id)
                attempt=job.get('run_attempt')
                old=(read_run(run_id,attempt) if type(attempt) is int and 0<attempt<current['run_attempt'] else current)
                prior_catalogue=[r for r in catalogue.get((contract['workflow_id'],contract['event']),[]) if r['id']==current['id']]
                current_bound=len(prior_catalogue)==1 and facts(current)==facts(prior_catalogue[0])
                oldproof=bind(check,contract,old,'cancelled') if current_bound else None;selected=latest.get((contract['workflow_id'],contract['event']))
                if oldproof and old['status']=='completed' and old['conclusion']=='cancelled' and selected:
                    now=read_run(selected['id'])
                    same=facts(now)==facts(selected) and source(now)
                    if same and selected['id']==old['id'] and selected['run_attempt']==old['run_attempt']:
                        proof=dict(oldproof,disposition='terminal_optional_cancelled')
                    elif same and now['status']=='completed' and now['conclusion']=='success' and (_metadata_created(now),now['id'],now['run_attempt'])>(_metadata_created(old),old['id'],old['run_attempt']):
                        positives=[c for c in checks if c['kind']=='check' and c['app_id']==contract['app_id'] and c['name']==contract['context'] and c['status']=='completed' and c['conclusion']=='success' and re.fullmatch(r'https://github\.com/'+re.escape(repository)+f'/actions/runs/{now["id"]}/job/[0-9]+(?:\\?.*)?',c['url'])]
                        if len(positives)==1:
                            newer=bind(positives[0],contract,now,'success')
                            if newer:proof=dict(oldproof,disposition='superseded',superseded_by=newer)
            if proof:admitted.append(proof)
            else:reason='optional_cancelled_identity_unbound'
        if reason:reasons.append(reason)
    packet={'contracts':entries,'required':required,'policy_known':policy_known,'required_policy_fingerprints':policy_fingerprints,
        'catalogue':[{'workflow_id':k[0],'event':k[1],'runs':[facts(r) for r in v]} for k,v in sorted(catalogue.items())],
        'direct':[{'request_id':k[0],'request_attempt':k[1],'run':facts(v)} for k,v in sorted(run_cache.items(),key=lambda x:(x[0][0],x[0][1] or 0))],
        'jobs':[{k:v.get(k) for k in ['id','run_id','run_attempt','head_sha','name','status','conclusion','check_run_url']} for _,v in sorted(job_cache.items())],
        'blobs':[{'path':k[0],'revision':k[1],'sha':v} for k,v in sorted(blobs.items())],
        'cancelled_checks':cancelled,'admitted':admitted,'reasons':sorted(set(reasons)),'pending':pending}
    return {'admitted':admitted,'pending':pending,'known':not reasons,'reasons':sorted(set(reasons)),
            'fingerprint':_digest(packet),'catalogue':packet['catalogue'],'workflow_blobs':packet['blobs']}
