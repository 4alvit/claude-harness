"""Current effective and classic requirements cannot fall back to stale policy."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from github_maintenance import GitHubClient, GitHubError
from pr_repair_requirements import CLASSIC_QUERY, live_required_checks

REPOSITORY = "owner/repository"
BRANCH = "release/current"
TARGET = "a" * 40


def classic(checks=None, strict=False, enabled=True):
    return {"id": "classic-node", "requiresStatusChecks": enabled,
            "requiresStrictStatusChecks": strict,
            "requiredStatusChecks": [] if checks is None else checks}


def rules(checks=None, strict=False):
    return {"type": "required_status_checks", "parameters": {
        "required_status_checks": [] if checks is None else checks,
        "strict_required_status_checks_policy": strict}}


def response(rule=None):
    return {"data": {"viewer": {"login": "4alvit"}, "repository": {
        "nameWithOwner": REPOSITORY, "isPrivate": False,
        "viewerPermission": "ADMIN", "ref": {"name": BRANCH,
        "prefix": "refs/heads/", "target": {"__typename": "Commit", "oid": TARGET},
        "branchProtectionRule": rule}}}}


class RequiredPolicyTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.pages.return_value = []
        self.client.request.return_value = response()

    def read(self):
        return live_required_checks(self.client, REPOSITORY, BRANCH, TARGET)

    def test_explicit_null_classic_with_exact_admin_ref_accepts_rules_only(self):
        self.client.pages.return_value = [rules([{"context": "CI", "integration_id": 15368}])]
        actual = self.read()
        self.assertEqual(actual["checks"], [{"context": "CI", "app_id": 15368}])
        self.assertEqual(actual["not_evaluated_types"], [])
        self.assertRegex(actual["fingerprint"], r"^[0-9a-f]{64}$")
        self.client.pages.assert_called_once_with(
            "repos/owner/repository/rules/branches/release%2Fcurrent", max_pages=5)
        self.client.request.assert_called_once_with("graphql", method="POST", body={
            "query": CLASSIC_QUERY, "variables": {"owner": "owner", "name": "repository",
            "ref": "refs/heads/release/current"}})
        self.assertTrue(CLASSIC_QUERY.startswith("query("))

    def test_classic_and_inherited_rules_union_preserves_provider_restrictions(self):
        self.client.pages.return_value = [
            rules([{"context": "unit", "integration_id": 10}, {"context": "lint"}]),
            rules([{"context": "unit", "integration_id": 10},
                   {"context": "unit", "integration_id": 20}])]
        self.client.request.return_value = response(classic([
            {"context": "unit", "app": None},
            {"context": "package", "app": {"databaseId": 30}}]))
        self.assertEqual(self.read()["checks"], [
            {"context": "lint", "app_id": None}, {"context": "package", "app_id": 30},
            {"context": "unit", "app_id": None}, {"context": "unit", "app_id": 10},
            {"context": "unit", "app_id": 20}])

    def test_fingerprint_is_canonical_but_changes_with_checks_provider_or_strict_policy(self):
        first = rules([{"context": "B"}, {"context": "A", "integration_id": 10}])
        self.client.pages.return_value = [first]
        baseline = self.read()["fingerprint"]
        reversed_rule = rules(list(reversed(first["parameters"]["required_status_checks"])))
        self.client.pages.return_value = [reversed_rule, copy.deepcopy(first)]
        self.assertEqual(self.read()["fingerprint"], baseline)
        for changed in [rules([{"context": "new"}]),
                        rules([{"context": "B"}, {"context": "A", "integration_id": 20}]),
                        rules(first["parameters"]["required_status_checks"], strict=True)]:
            with self.subTest(changed=changed):
                self.client.pages.return_value = [changed]
                self.assertNotEqual(self.read()["fingerprint"], baseline)
        self.client.pages.return_value = [first]
        self.client.request.return_value = response(classic(strict=True))
        self.assertNotEqual(self.read()["fingerprint"], baseline)

    def test_other_rules_are_explicitly_not_evaluated_and_never_become_checks(self):
        self.client.pages.return_value = [
            {"type": "required_signatures"}, {"type": "pull_request"},
            {"type": "code_scanning"}, {"type": "pull_request"}]
        result = self.read()
        self.assertEqual(result["checks"], [])
        self.assertEqual(result["not_evaluated_types"],
                         ["code_scanning", "pull_request", "required_signatures"])

    def test_required_workflow_identity_is_not_synthesized_into_context(self):
        for kind in ("workflows", "required_workflows"):
            with self.subTest(kind=kind):
                self.client.pages.return_value = [{"type": kind, "parameters": {
                    "workflows": [{"path": ".github/workflows/required.yml", "repository_id": 1}]}}]
                with self.assertRaisesRegex(GitHubError, "workflow identity is unsupported"):
                    self.read()
        self.client.request.assert_not_called()

    def test_wrong_viewer_or_nonadmin_never_accepts_explicit_null(self):
        for field, values in [("viewer", [None, {}, {"login": "other"}]),
                              ("permission", [None, "WRITE", "MAINTAIN", True])]:
            for value in values:
                with self.subTest(field=field, value=value):
                    payload = response()
                    if field == "viewer":
                        payload["data"]["viewer"] = value
                    else:
                        payload["data"]["repository"]["viewerPermission"] = value
                    self.client.request.return_value = payload
                    with self.assertRaises(GitHubError): self.read()

    def test_graphql_partial_errors_and_absent_fields_are_not_absence(self):
        cases = [None, [], {}, {"data": None}, {"data": {}},
                 dict(response(), errors=[{"message": "forbidden", "path": ["repository", "ref"]}]),
                 dict(response(), errors=None), dict(response(), errors={})]
        for key in ("repository", "viewer"):
            payload = response(); del payload["data"][key]; cases.append(payload)
        for key in ("ref", "nameWithOwner", "isPrivate", "viewerPermission"):
            payload = response(); del payload["data"]["repository"][key]; cases.append(payload)
        payload = response(); del payload["data"]["repository"]["ref"]["branchProtectionRule"]
        cases.append(payload)
        for payload in cases:
            with self.subTest(payload=payload):
                self.client.request.return_value = payload
                with self.assertRaises(GitHubError): self.read()

    def test_wrong_repository_ref_target_or_null_ref_is_rejected(self):
        cases = []
        for key, value in [("nameWithOwner", "other/repository"), ("ref", None),
                           ("isPrivate", "false")]:
            payload = response(); payload["data"]["repository"][key] = value; cases.append(payload)
        for key, value in [("name", "main"), ("prefix", "refs/tags/"), ("target", None),
                           ("target", {"__typename": "Tag", "oid": TARGET}),
                           ("target", {"__typename": "Commit", "oid": "b" * 40})]:
            payload = response(); payload["data"]["repository"]["ref"][key] = value; cases.append(payload)
        for payload in cases:
            with self.subTest(payload=payload):
                self.client.request.return_value = payload
                with self.assertRaises(GitHubError): self.read()

    def test_404_403_and_other_read_failures_propagate_without_fallback(self):
        for method in ("pages", "request"):
            for status in (403, 404, 429, 500, None):
                with self.subTest(method=method, status=status):
                    client = Mock(); client.pages.return_value = []; client.request.return_value = response()
                    failure = GitHubError("synthetic unavailable", status=status)
                    getattr(client, method).side_effect = failure
                    with self.assertRaises(GitHubError) as caught:
                        live_required_checks(client, REPOSITORY, BRANCH, TARGET)
                    self.assertIs(caught.exception, failure)
                    if method == "pages": client.request.assert_not_called()

    def test_actual_pagination_cap_rejects_full_fifth_page_without_graphql(self):
        client = GitHubClient(max_requests=10)
        client.request = Mock(return_value=[{"type": "deletion"}] * 100)
        with self.assertRaisesRegex(GitHubError, "pagination limit"):
            live_required_checks(client, REPOSITORY, BRANCH, TARGET)
        self.assertEqual(client.request.call_count, 5)
        self.assertTrue(all(call.args[0].startswith("repos/") for call in client.request.call_args_list))

    def test_actual_pagination_retains_requirements_from_second_page(self):
        client = GitHubClient(max_requests=10)
        client.request = Mock(side_effect=[
            [{"type": "deletion"}] * 100,
            [rules([{"context": "last-page", "integration_id": 5}])], response()])
        result = live_required_checks(client, REPOSITORY, BRANCH, TARGET)
        self.assertEqual(result["checks"], [{"context": "last-page", "app_id": 5}])
        self.assertEqual(client.request.call_count, 3)

    def test_invalid_rules_and_limits_fail_closed(self):
        cases = [None, {}, [None], [{}], [{"type": ""}], [{"type": "bad\n"}],
                 [{"type": "required_status_checks"}],
                 [rules(strict=1)], [rules(checks=None) | {"parameters": None}],
                 [rules([{}])], [rules([None])], [{"type": "deletion"}] * 501,
                 [rules([{"context": "same"}] * 1001)]]
        for value in (True, 0, -1, "1", 2**53, {}, []):
            cases.append([rules([{"context": "test", "integration_id": value}])])
        for value in (None, "", "a\n", "a\x7f", "x" * 257, 1):
            cases.append([rules([{"context": value}])])
        for payload in cases:
            with self.subTest(payload=str(payload)[:150]):
                self.client.pages.return_value = payload
                with self.assertRaises(GitHubError): self.read()

    def test_classic_incomplete_disabled_conflicting_and_bad_app_fields_reject(self):
        cases = [False, {}, classic(enabled=1), classic(strict=None),
                 classic([{"context": "test"}]), classic([None]),
                 classic([{"context": "test", "app": {}}])]
        for value in (None, 0, -1, True, "1", 2**53):
            cases.append(classic([{"context": "test", "app": {"databaseId": value}}]))
        for key in ("requiredStatusChecks", "requiresStatusChecks", "requiresStrictStatusChecks", "id"):
            value = classic(); del value[key]; cases.append(value)
        value = classic(); value["requiredStatusChecks"] = None; cases.append(value)
        cases.append(classic([{"context": "same", "app": None}] * 1001))
        for rule in cases:
            with self.subTest(rule=str(rule)[:150]):
                self.client.request.return_value = response(rule)
                with self.assertRaises(GitHubError): self.read()

    def test_disabled_classic_allows_null_or_empty_checks(self):
        for rows in (None, []):
            rule = classic(enabled=False); rule["requiredStatusChecks"] = rows
            self.client.request.return_value = response(rule)
            self.assertEqual(self.read()["checks"], [])

    def test_disabled_classic_retained_checks_and_strict_flag_are_not_enforced(self):
        baseline = self.read()
        self.client.request.return_value = response(classic([
            {"context": "previously-required", "app": {"databaseId": 15368}}],
            enabled=False, strict=True))
        self.assertEqual(self.read(), baseline)
        invalid = classic([{"context": "previously-required", "app": {}}], enabled=False)
        self.client.request.return_value = response(invalid)
        with self.assertRaisesRegex(GitHubError, "classic provider"):
            self.read()

    def test_normalized_check_limit_preserves_duplicates_but_rejects_101_identities(self):
        self.client.pages.return_value = [rules([{"context": "same"}] * 1000)]
        self.assertEqual(self.read()["checks"], [{"context": "same", "app_id": None}])
        checks = [{"context": "check-" + str(n)} for n in range(100)]
        self.client.pages.return_value = [rules(checks)]
        self.assertEqual(len(self.read()["checks"]), 100)
        self.client.request.return_value = response(classic([
            {"context": "check-100", "app": None}]))
        with self.assertRaisesRegex(GitHubError, "distinct required checks"):
            self.read()

    def test_invalid_inputs_admit_no_remote_read(self):
        for args in [("owner/../repo", BRANCH, TARGET), (REPOSITORY, "bad?query", TARGET),
                     (REPOSITORY, "../main", TARGET), (REPOSITORY, "main.lock", TARGET),
                     (REPOSITORY, BRANCH, "not-a-sha")]:
            with self.subTest(args=args):
                with self.assertRaises(GitHubError): live_required_checks(self.client, *args)
        self.client.pages.assert_not_called(); self.client.request.assert_not_called()

    def test_parser_error_message_contains_no_remote_payload(self):
        secret_text = "synthetic-sensitive-remote-text"
        self.client.request.return_value = dict(response(), errors=[{"message": secret_text}])
        with self.assertRaises(GitHubError) as caught: self.read()
        self.assertNotIn(secret_text, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
