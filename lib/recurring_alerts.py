"""Compact alerts from host-collected GitHub facts, never model prose.

The caller must establish that the run belongs to its GitHub maintenance job.
This pure formatter combines attempts; it does not authorize delivery or mutate
the audit trail. Prefer host-computed notification_errors/notification_actions
deltas. Legacy outcomes without those fields use their aggregate notify flag.
"""
from __future__ import annotations

import re


MAX_TEXT_UNITS = 1500
MAX_ITEMS = 5
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
_SOCIAL = {"stars_changed", "forks_changed", "new_fork", "new_follower", "follower_removed"}
_QUIET_CONCLUSIONS = {"success", "neutral", "cancelled", "skipped"}
_PENDING = {"queued", "in_progress", "waiting", "pending", "requested"}
_FAILURES = {"failure": "failed", "timed_out": "timed out", "startup_failure": "could not start",
             "action_required": "requires approval or another action"}
_BLOCKERS = {
    "unexpected_author": "the author is outside the approved policy",
    "not_renovate_branch": "the branch is outside the dependency-update policy",
    "cross_repository_pull": "the change comes from another repository",
    "not_open_ready_pull": "the pull request is not ready",
    "exact_host_review_required": "the current revision needs a host review",
    "no_ci_evidence": "required CI evidence is missing",
    "ci_not_all_success": "required checks are not all successful",
    "unresolved_or_unbounded_review_threads": "review threads need checking",
    "changes_requested": "a reviewer requested changes",
    "not_mergeable": "the change is not mergeable",
}


def _name(value):
    return isinstance(value, str) and value not in {".", ".."} and _NAME.fullmatch(value) is not None


def _repo(value):
    if isinstance(value, str) and len(parts := value.split("/")) == 2 and all(_name(part) for part in parts):
        return value.lower()
    return None


def _number(value):
    return type(value) is int and 0 < value < 2**63


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _outcomes(run):
    for attempt in _rows(run.get("attempt_records")):
        if isinstance(attempt.get("result"), dict):
            yield attempt["result"]
    if isinstance(run.get("result"), dict):
        yield run["result"]


def _delta(outcome, field):
    name = "notification_" + field
    return _rows(outcome[name]) if name in outcome else _rows(outcome.get(field)) if outcome.get("notify") is not False else []


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def github_alert_text(run, *, notification_scope='all') -> str | None:
    """Return at most five concrete notices, with canonical GitHub links.

    Only explicit later resolution removes an earlier attempt's finding. An
    absent event is not resolution. Current errors clearing on a successful
    inventory retry are resolved; an unsuccessful retry proves no such thing.
    Unknown titles, error messages, URLs and model fields are never rendered.
    """
    if not isinstance(notification_scope, str) or notification_scope not in {'all', 'actions_only'}:
        raise ValueError('notification_scope must be all or actions_only')
    if not isinstance(run, dict):
        return None
    alerts = {}

    def put(key, text, priority=1):
        alerts[key] = (priority, text)

    def invalid(kind, repository):
        if repository:
            put(("invalid", kind, repository), f"{repository} — incomplete {kind} evidence. Inspect the local inventory report.\nhttps://github.com/{repository}/actions", 0)
        else:
            put(("invalid", kind, ""), "GitHub observation contains an invalid repository reference. Inspect the local inventory report.", 0)

    def event(row, baseline=False):
        kind, repository = row.get("kind"), _repo(row.get("repository"))
        if not isinstance(kind, str):
            return
        if kind in _SOCIAL or kind in {"pull_request_changed", "renovate_candidate", "repository_added"}:
            return
        if kind in {"workflow_changed", "failed_workflow"}:
            identifier = row.get("id")
            if not repository or not _number(identifier):
                invalid("CI", repository)
                return
            key = ("ci", repository, identifier)
            status, conclusion = row.get("status"), row.get("conclusion")
            if status == "completed" and isinstance(conclusion, str) and conclusion in _QUIET_CONCLUSIONS:
                alerts.pop(key, None)
                return
            if isinstance(status, str) and status in _PENDING and conclusion is None:
                return
            description = _FAILURES.get(conclusion, "has an unrecognized status") if status == "completed" and isinstance(conclusion, str) else "has an unrecognized status"
            attempt = f", attempt {row['run_attempt']}" if _number(row.get("run_attempt")) else ""
            label = "Existing CI run" if baseline else "CI run"
            put(key, f"{repository} — {label} #{identifier}{attempt} {description}. Inspect the run and required checks.\nhttps://github.com/{repository}/actions/runs/{identifier}")
        elif kind in {"code_scanning_opened", "code_scanning_changed", "code_scanning_open", "code_scanning_no_longer_open", "issue_changed"}:
            identifier = row.get("number")
            if not repository or not _number(identifier):
                invalid("issue" if kind == "issue_changed" else "scanning", repository)
                return
            category = "issue" if kind == "issue_changed" else "scan"
            key = (category, repository, identifier)
            if kind == "code_scanning_no_longer_open" or kind == "issue_changed" and row.get("after") == "closed":
                alerts.pop(key, None)
            elif kind == "issue_changed":
                if row.get("after") == "open":
                    put(key, f"{repository} — issue #{identifier} opened or reopened. Review and triage the issue.\nhttps://github.com/{repository}/issues/{identifier}", 3)
                else:
                    invalid("issue", repository)
            else:
                put(key, f"{repository} — code scanning alert #{identifier} needs review. Inspect the finding and decide the fix.\nhttps://github.com/{repository}/security/code-scanning/{identifier}")

    outcomes = list(_outcomes(run))
    for outcome in outcomes:
        if notification_scope == 'all':
            if outcome.get("baseline") is True:
                for row in _rows(outcome.get("notification_findings", outcome.get("findings"))):
                    event(row, baseline=True)
            for row in _rows(outcome.get("events")):
                event(row)
        # Full current actions may prove resolution even when the host's delta
        # is empty. Missing actions do not prove that an earlier blocker cleared.
        for row in _rows(outcome.get("actions")):
            cleanup = row.get("cleanup")
            cleanup_ok = cleanup is None or isinstance(cleanup, dict) and cleanup.get("state") in ("deleted", "already_absent")
            state, blockers = row.get("state"), row.get("blockers")
            waiting_only = (state in ("blocked", "approved_waiting_gates")
                            and row.get("ci_waiting_only") is True
                            and blockers == ["ci_not_all_success"])
            quiet_approval = state == "approved_waiting_gates" and blockers == []
            if ((state == "merged" and cleanup_ok or waiting_only or quiet_approval)
                    and _number(row.get("number"))):
                alerts.pop(("pr", _repo(row.get("repository")), row["number"]), None)
        for row in _delta(outcome, "actions"):
            repository, identifier, state = _repo(row.get("repository")), row.get("number"), row.get("state")
            if not repository or not _number(identifier):
                invalid("maintenance", repository)
                continue
            cleanup = row.get("cleanup")
            cleanup_ok = cleanup is None or isinstance(cleanup, dict) and cleanup.get("state") in ("deleted", "already_absent")
            if state == "merged" and cleanup_ok:
                continue
            if state == "approved_waiting_gates" and not row.get("blockers"):
                continue
            if state in ("blocked", "approved_waiting_gates"):
                reasons = row.get("blockers") if isinstance(row.get("blockers"), list) else []
                if row.get('ci_waiting_only') is True and reasons == ['ci_not_all_success']:
                    continue
                detail = next((_BLOCKERS[reason] for reason in reasons
                               if isinstance(reason, str) and reason in _BLOCKERS
                               and not (row.get('ci_waiting_only') is True and reason == 'ci_not_all_success')),
                              "the host approval policy needs review")
                text = f"PR #{identifier} is blocked: {detail}. Review its checks and discussion."
            elif state == "merge_rejected":
                text = f"PR #{identifier} could not be merged. Inspect the current revision and merge requirements."
            elif isinstance(state, str) and "uncertain" in state:
                text = f"PR #{identifier} has an unconfirmed maintenance outcome. Verify GitHub state before retrying."
            elif state == "merged":
                text = f"PR #{identifier} merged, but branch cleanup needs review. Verify the remaining branch before removal."
            else:
                text = f"PR #{identifier} has an unrecognized maintenance result. Inspect the retained evidence before acting."
            put(("pr", repository, identifier), f"{repository} — {text}\nhttps://github.com/{repository}/pull/{identifier}", 2)
        for row in _delta(outcome, "errors"):
            repository = _repo(row.get("repository"))
            section = row.get("section")
            section = section if section in ("followers", "code_scanning", "inventory") else "repository"
            if repository:
                route = "security/code-scanning" if section == "code_scanning" else "actions"
                text = f"{repository} — {'code scanning' if section == 'code_scanning' else 'GitHub observation'} could not refresh. Check access and the retained error.\nhttps://github.com/{repository}/{route}"
            else:
                label = {"followers": "Follower monitoring", "inventory": "Repository inventory", "code_scanning": "Code scanning", "repository": "GitHub observation"}[section]
                text = f"{label} could not refresh. Check GitHub access and the local inventory report."
                owner = row.get("owner")
                if not _name(owner):
                    owners = outcome.get('notification_owners', [])
                    owner = next((value for value in owners if _name(value)), None) if isinstance(owners, list) else None
                if _name(owner):
                    text += f"\nhttps://github.com/{owner.lower()}?tab=repositories"
            put(("error", repository or "", section), text, 0)
        if outcome.get("status") == "succeeded" and outcome.get("errors") == []:
            alerts = {key: value for key, value in alerts.items() if key[0] != "error"}

    final = outcomes[-1] if outcomes else {}
    state = run.get("state", final.get("status"))
    known_cause = bool(_rows(final.get("errors"))) or any(
        isinstance(row.get("state"), str) and "uncertain" in row["state"] for row in _rows(final.get("actions")))
    if state in ("failed", "uncertain") and not known_cause and final.get("notify") is not False:
        detail = ("outcome is unconfirmed. Inspect the retained run and verify external state before retrying."
                  if state == "uncertain" else "could not finish. Inspect the retained run and execution limits before retrying.")
        put(("service", "", ""), "GitHub maintenance " + detail, 0)
    if not alerts:
        return None
    ordered = [value[1] for key, value in sorted(alerts.items(), key=lambda item: (item[1][0], str(item[0])))]
    selected = []
    for item in ordered[:MAX_ITEMS]:
        remaining = len(ordered) - len(selected) - 1
        footer = f"\n\n+{remaining} more changes in the local inventory report." if remaining else ""
        candidate = "GitHub updates\n\n" + "\n\n".join([*selected, item]) + footer
        if _units(candidate) > MAX_TEXT_UNITS:
            break
        selected.append(item)
    remaining = len(ordered) - len(selected)
    footer = f"\n\n+{remaining} more changes in the local inventory report." if remaining else ""
    return "GitHub updates\n\n" + "\n\n".join(selected) + footer
