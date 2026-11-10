"""Read current required status-check policy; never infer mergeability.

Effective rulesets and the matching classic rule are separate API sources.
An unavailable source is not an empty policy and never falls back to a saved
operator snapshot. The caller must recheck the fingerprint before green.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import quote

from github_maintenance import GitHubError

MAX_RULE_PAGES = 5
MAX_CHECKS = 1000
MAX_UNIQUE_CHECKS = 100
CLASSIC_QUERY = """query($owner:String!,$name:String!,$ref:String!){
  viewer{login}
  repository(owner:$owner,name:$name){
    nameWithOwner isPrivate viewerPermission
    ref(qualifiedName:$ref){
      name prefix target{__typename oid}
      branchProtectionRule{
        id requiresStatusChecks requiresStrictStatusChecks
        requiredStatusChecks{context app{databaseId}}
      }
    }
  }
}"""


class RequiredPolicyEvidenceError(GitHubError):
    """Deterministic evidence validation, not a failed transport read."""


def _need(condition, message):
    if not condition:
        raise RequiredPolicyEvidenceError("Live required policy: " + message)


def _text(value, maximum=256):
    return (isinstance(value, str) and 0 < len(value) <= maximum
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _check(context, app_id):
    _need(_text(context), "invalid check context")
    _need(app_id is None or type(app_id) is int and 0 < app_id < 2**53,
          "invalid check provider")
    return (context, app_id)


def live_required_checks(client, repository, branch, expected_target):
    """Return checks, fingerprint and unevaluated rule types for an exact ref.

    This deployment requires the authenticated 4alvit administrator. A complete
    GraphQL response's explicit null classic rule means no matching classic
    rule; missing fields, permission errors and partial data remain failures.
    The client owns request/time/byte budgets and bounded pagination. Reads are
    not an atomic snapshot; callers retain their final PR and target checks.
    """
    _need(isinstance(repository, str) and re.fullmatch(
        r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repository),
        "invalid repository")
    _need(isinstance(branch, str) and re.fullmatch(r"[A-Za-z0-9_./-]{1,250}", branch)
          and ".." not in branch and not branch.startswith(("/", "-"))
          and not branch.endswith(("/", ".lock")), "invalid branch")
    _need(isinstance(expected_target, str)
          and re.fullmatch(r"[a-f0-9]{40}", expected_target), "invalid target")

    rules = client.pages(
        f"repos/{repository}/rules/branches/{quote(branch, safe='')}",
        max_pages=MAX_RULE_PAGES)
    _need(isinstance(rules, list) and len(rules) <= 100 * MAX_RULE_PAGES,
          "incomplete or oversized rules")
    required = []
    strict = False
    not_evaluated = set()
    for rule in rules:
        _need(isinstance(rule, dict) and isinstance(rule.get("type"), str)
              and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", rule["type"]),
              "invalid rule")
        kind = rule["type"]
        _need(kind not in {"workflows", "required_workflows"},
              "required workflow identity is unsupported")
        if kind != "required_status_checks":
            not_evaluated.add(kind)
            continue
        parameters = rule.get("parameters")
        _need(isinstance(parameters, dict), "missing status rule parameters")
        rows = parameters.get("required_status_checks")
        flag = parameters.get("strict_required_status_checks_policy")
        _need(isinstance(rows, list) and type(flag) is bool,
              "invalid status rule parameters")
        _need(len(required) + len(rows) <= MAX_CHECKS, "too many required checks")
        strict = strict or flag
        for row in rows:
            _need(isinstance(row, dict), "invalid status check")
            required.append(_check(row.get("context"), row.get("integration_id")))

    owner, name = repository.split("/")
    response = client.request("graphql", method="POST", body={
        "query": CLASSIC_QUERY,
        "variables": {"owner": owner, "name": name, "ref": "refs/heads/" + branch},
    })
    _need(isinstance(response, dict) and
          ("errors" not in response or response["errors"] == []),
          "GraphQL errors or incomplete response")
    data = response.get("data")
    _need(isinstance(data, dict), "missing GraphQL data")
    viewer, repo = data.get("viewer"), data.get("repository")
    _need(isinstance(viewer, dict) and viewer.get("login") == "4alvit",
          "authenticated viewer differs")
    _need(isinstance(repo, dict) and repo.get("nameWithOwner") == repository
          and repo.get("viewerPermission") == "ADMIN"
          and type(repo.get("isPrivate")) is bool, "repository authority differs")
    ref = repo.get("ref")
    _need(isinstance(ref, dict) and ref.get("name") == branch
          and ref.get("prefix") == "refs/heads/", "branch identity differs")
    target = ref.get("target")
    _need(isinstance(target, dict) and target.get("__typename") == "Commit"
          and target.get("oid") == expected_target, "target identity differs")
    _need("branchProtectionRule" in ref, "classic rule field is missing")
    classic = ref["branchProtectionRule"]
    if classic is not None:
        _need(isinstance(classic, dict) and _text(classic.get("id")),
              "invalid classic rule")
        enabled = classic.get("requiresStatusChecks")
        flag = classic.get("requiresStrictStatusChecks")
        _need(type(enabled) is bool and type(flag) is bool
              and "requiredStatusChecks" in classic, "incomplete classic rule")
        rows = classic["requiredStatusChecks"]
        _need(isinstance(rows, list) or not enabled and rows is None,
              "invalid classic status checks")
        strict = strict or (enabled and flag)
        if rows is not None:
            _need(len(required) + len(rows) <= MAX_CHECKS, "too many required checks")
            for row in rows:
                _need(isinstance(row, dict) and "app" in row, "invalid classic check")
                app = row["app"]
                _need(app is None or isinstance(app, dict) and
                      type(app.get("databaseId")) is int,
                      "incomplete classic provider")
                check = _check(row.get("context"),
                               None if app is None else app["databaseId"])
                if enabled:
                    required.append(check)

    checks = [{"context": context, "app_id": app_id} for context, app_id in
              sorted(set(required), key=lambda row: (row[0], row[1] or 0))]
    _need(len(checks) <= MAX_UNIQUE_CHECKS, "too many distinct required checks")
    types = sorted(not_evaluated)
    canonical = {"repository": repository, "branch": branch,
                 "target_sha": expected_target, "checks": checks,
                 "strict_required_status_checks": strict,
                 "not_evaluated_types": types}
    fingerprint = hashlib.sha256(json.dumps(
        canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()).hexdigest()
    return {"checks": checks, "fingerprint": fingerprint,
            "not_evaluated_types": types}
