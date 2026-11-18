"""Concrete Telegram-facing GitHub notices use only bounded host facts."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from recurring_alerts import github_alert_text


class GitHubAlertTests(unittest.TestCase):
    def workflow(self, identifier=1, **changes):
        return {"kind": "workflow_changed", "repository": "owner/repo", "id": identifier,
                "status": "completed", "conclusion": "failure", "run_attempt": 1, **changes}

    def run_data(self, events=(), **changes):
        return {"state": "succeeded", "result": {"status": "succeeded", "events": list(events), **changes}}

    def test_clean_social_ordinary_pr_and_resolved_events_do_not_create_aggregate(self):
        events = [{"kind": kind, "repository": "owner/repo", "number": 1, "after": "closed"}
                  for kind in ("stars_changed", "forks_changed", "new_fork", "new_follower", "follower_removed",
                               "pull_request_changed", "repository_added", "code_scanning_no_longer_open", "issue_changed")]
        events += [self.workflow(conclusion=value) for value in ("success", "neutral", "cancelled", "skipped")]
        events += [self.workflow(status=value, conclusion=None) for value in ("queued", "in_progress", "waiting", "pending", "requested")]
        self.assertIsNone(github_alert_text(self.run_data(events, summary="model says alert!", notification_text="secret")))
        self.assertIsNone(github_alert_text(self.run_data()))

    def test_failed_workflow_has_exact_canonical_link_without_arbitrary_remote_text(self):
        row = self.workflow(42, html_url="https://evil.invalid/secret", name="secret", head_branch="secret")
        text = github_alert_text(self.run_data([row], report={"summary": "secret"}))
        self.assertIn("owner/repo — CI run #42, attempt 1 failed.", text)
        self.assertIn("Inspect the run and required checks.", text)
        self.assertIn("https://github.com/owner/repo/actions/runs/42", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("succeeded", text)
        self.assertNotIn("Failed 0", text)

    def test_earlier_attempt_facts_survive_empty_final_events_and_dedupe(self):
        row = self.workflow()
        run = self.run_data()
        run["attempt_records"] = [{"result": {"events": [row]}}, {"result": {"events": [dict(row, html_url="other")]}}]
        self.assertEqual(github_alert_text(run), github_alert_text(self.run_data([row])))
        original = deepcopy(run)
        github_alert_text(run)
        self.assertEqual(run, original)

    def test_explicit_resolution_removes_earlier_actionable_items_but_pending_does_not(self):
        earlier = [self.workflow(), {"kind": "code_scanning_opened", "repository": "owner/repo", "number": 2},
                   {"kind": "issue_changed", "repository": "owner/repo", "number": 3, "after": "open"}]
        resolved = [self.workflow(conclusion="success"),
                    {"kind": "code_scanning_no_longer_open", "repository": "owner/repo", "number": 2},
                    {"kind": "issue_changed", "repository": "owner/repo", "number": 3, "after": "closed"}]
        run = self.run_data(resolved, actions=[{"repository": "owner/repo", "number": 4, "state": "merged"}])
        run["attempt_records"] = [{"result": {"events": earlier, "actions": [
            {"repository": "owner/repo", "number": 4, "state": "blocked", "blockers": ["changes_requested"]}]}}]
        self.assertIsNone(github_alert_text(run))
        pending = self.run_data([self.workflow(status="in_progress", conclusion=None)])
        pending["attempt_records"] = [{"result": {"events": [self.workflow()]}}]
        self.assertIn("failed", github_alert_text(pending))

    def test_existing_findings_are_not_repeated_except_actionable_initial_baseline(self):
        findings = [dict(self.workflow(), kind="failed_workflow"),
                    {"kind": "code_scanning_open", "repository": "owner/repo", "number": 2},
                    {"kind": "renovate_candidate", "repository": "owner/repo", "number": 3}]
        self.assertIsNone(github_alert_text(self.run_data(findings=findings)))
        text = github_alert_text(self.run_data(findings=findings, baseline=True))
        self.assertIn("Existing CI run #1", text)
        self.assertIn("https://github.com/owner/repo/security/code-scanning/2", text)
        self.assertNotIn("/pull/3", text)

    def test_current_quiet_action_clears_prior_blocker_even_without_notification_delta(self):
        earlier = {"repository": "owner/repo", "number": 7, "state": "blocked",
                   "blockers": ["changes_requested"]}
        for state, blockers, waiting in (("blocked", ["ci_not_all_success"], True),
                                         ("approved_waiting_gates", ["ci_not_all_success"], True),
                                         ("approved_waiting_gates", [], False)):
            for delta in (False, True):
                with self.subTest(state=state, blockers=blockers, delta=delta):
                    current = {**earlier, "state": state, "blockers": blockers,
                               "ci_waiting_only": waiting}
                    run = self.run_data(actions=[current], notification_actions=[current] if delta else [])
                    run["attempt_records"] = [{"result": {"actions": [earlier]}}]
                    self.assertIsNone(github_alert_text(run))

    def test_incomplete_or_unrelated_actions_do_not_clear_prior_blocker(self):
        earlier = {"repository": "owner/repo", "number": 7, "state": "blocked",
                   "blockers": ["changes_requested"]}
        waiting = {**earlier, "blockers": ["ci_not_all_success"], "ci_waiting_only": True}
        for current in (None, {**waiting, "number": 8}, {**waiting, "repository": "other/repo"},
                        {**waiting, "blockers": ["ci_not_all_success", "changes_requested"]},
                        {**waiting, "blockers": []},
                        {**earlier, "state": "approved_waiting_gates", "blockers": None},
                        {**earlier, "state": "approval_uncertain"}):
            with self.subTest(current=current):
                run = self.run_data(actions=[current] if current else [], notification_actions=[])
                run["attempt_records"] = [{"result": {"actions": [earlier]}}]
                text = github_alert_text(run)
                self.assertIn("a reviewer requested changes", text)
                self.assertIn("https://github.com/owner/repo/pull/7", text)

    def test_only_open_issues_and_real_action_blockers_create_review_notices(self):
        run = self.run_data([{"kind": "issue_changed", "repository": "owner/repo", "number": 5, "after": "open"}],
            notification_actions=[{"repository": "owner/repo", "number": 6, "state": "blocked", "blockers": ["changes_requested", "SECRET"]}],
            actions=[{"repository": "owner/repo", "number": 7, "state": "blocked", "blockers": ["exact_host_review_required"]}])
        text = github_alert_text(run)
        self.assertIn("https://github.com/owner/repo/issues/5", text)
        self.assertIn("https://github.com/owner/repo/pull/6", text)
        self.assertIn("a reviewer requested changes", text)
        self.assertNotIn("/pull/7", text)
        self.assertNotIn("SECRET", text)
        run["result"]["notification_actions"][0].update(
            ci_waiting_only=True, blockers=["ci_not_all_success", "changes_requested"])
        text = github_alert_text(run)
        self.assertIn("a reviewer requested changes", text)
        self.assertNotIn("required checks are not all successful", text)

    def test_explicit_empty_deltas_suppress_old_errors_and_actions_even_with_social_change(self):
        run = self.run_data([{"kind": "stars_changed", "repository": "owner/repo", "before": 1, "after": 2}],
            notify=True, notification_errors=[], notification_actions=[],
            errors=[{"repository": "owner/repo", "error": "SECRET"}],
            actions=[{"repository": "owner/repo", "number": 1, "state": "blocked"}])
        self.assertIsNone(github_alert_text(run))
        run["state"] = "failed"
        self.assertIsNone(github_alert_text(run))

    def test_changed_errors_have_fixed_explanation_and_safe_links(self):
        errors = [{"repository": "owner/repo", "section": "code_scanning", "error": "SECRET", "url": "https://evil.invalid"},
                  {"owner": "Owner", "section": "inventory", "error": "SECRET"}]
        text = github_alert_text(self.run_data(notification_errors=errors, errors=errors))
        self.assertIn("https://github.com/owner/repo/security/code-scanning", text)
        self.assertIn("https://github.com/owner?tab=repositories", text)
        self.assertIn("Check access", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("evil", text)

    def test_legacy_error_fallback_and_successful_retry_resolution(self):
        error = {"repository": "owner/repo", "error": "SECRET"}
        self.assertIn("could not refresh", github_alert_text(self.run_data(errors=[error], notify=True)))
        self.assertIsNone(github_alert_text(self.run_data(errors=[error], notify=False)))
        run = self.run_data(errors=[])
        run["attempt_records"] = [{"result": {"status": "retryable_failure", "errors": [error], "notify": True}}]
        self.assertIsNone(github_alert_text(run))

    def test_unconfirmed_execution_uses_operator_action_without_worker_prose(self):
        run = {"state": "uncertain", "result": {"reason": "SECRET", "summary": "SECRET"}}
        text = github_alert_text(run)
        self.assertIn("verify external state before retrying", text)
        self.assertNotIn("SECRET", text)

    def test_unknown_workflows_are_not_called_failed_and_bad_ids_never_form_links(self):
        text = github_alert_text(self.run_data([self.workflow(status="in_progress", conclusion="failure")]))
        self.assertIn("unrecognized status", text)
        self.assertNotIn("attempt 1 failed", text)
        for identifier in (True, -1, 0, "1", [], {}):
            with self.subTest(identifier=identifier):
                text = github_alert_text(self.run_data([self.workflow(identifier)]))
                self.assertIn("https://github.com/owner/repo/actions", text)
                self.assertNotIn("/actions/runs/", text)
        for repository in ("owner/../evil", "../repo", "owner/repo?token=SECRET", "owner/evil\nSECRET"):
            with self.subTest(repository=repository):
                text = github_alert_text(self.run_data([self.workflow(repository=repository)]))
                self.assertNotIn(repository, text)
                self.assertNotIn("https://", text)

    def test_large_batches_preserve_complete_links_and_report_omitted_items(self):
        events = [self.workflow(i, repository=("o" * 100) + "/" + ("r" * 100)) for i in range(1, 21)]
        text = github_alert_text(self.run_data(events))
        self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 1500)
        shown = text.count("https://github.com/")
        self.assertGreater(shown, 0)
        self.assertLessEqual(shown, 5)
        self.assertIn(f"+{20 - shown} more changes in the local inventory report.", text)
        for line in text.splitlines():
            if line.startswith("https://"):
                self.assertRegex(line, r"/actions/runs/[1-9][0-9]*$")


if __name__ == "__main__":
    unittest.main()
