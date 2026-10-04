"""No-network contract and scope tests for the workplace service adapters."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

DIRECTORY = Path(__file__).resolve().parents[1] / "integrations"
sys.path.insert(0, str(DIRECTORY))
import work_services as services
import common

CREDENTIAL = {"kind": "env", "name": "HARNESS_TEST_TOKEN"}
CONFIG = {
    "slack": {"base_url": "https://slack.com/api", "auth_type": "bearer", "credential": CREDENTIAL, "channel_ids": ["C123"]},
    "confluence": {"base_url": "https://example.atlassian.net/wiki", "deployment": "cloud", "auth_type": "bearer", "credential": CREDENTIAL, "space_keys": ["DOCS"]},
    "terraform": {"base_url": "https://app.terraform.io/api/v2", "auth_type": "bearer", "credential": CREDENTIAL, "organizations": ["example"]},
}
WORKSPACE = {"id": "ws-123", "type": "workspaces", "attributes": {"name": "demo", "locked": False, "terraform-version": "1.9.0", "sensitive": "OMIT_ME"}, "relationships": {"current-state-version": {"data": {"id": "sv-secret"}}}}
RUN = {"id": "run-123", "type": "runs", "attributes": {"status": "planned", "created-at": "2026-10-02T00:00:00Z", "variables": [{"key": "PASSWORD", "value": "OMIT_ME"}], "message": "OMIT_ME", "plan-json": "OMIT_ME"}, "relationships": {"workspace": {"data": {"id": "ws-123"}}, "plan": {"links": {"related": "https://example.invalid/OMIT_ME"}}}}


class WorkServiceTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(CONFIG)
        self.network = mock.patch.object(common, "request_json")
        self.request = self.network.start()
        self.auth = mock.patch.object(common, "credential_status", return_value={"configured": True, "credential_available": True, "source": "env"})
        self.credential_status = self.auth.start()

    def tearDown(self):
        self.auth.stop()
        self.network.stop()

    def call(self, name, args, config=None):
        return services.call(name, args, self.config if config is None else config)

    def assert_error(self, code, name, args, config=None):
        with self.assertRaises(common.IntegrationError) as caught:
            self.call(name, args, config)
        self.assertEqual(caught.exception.code, code)

    def test_catalog_separates_reads_and_writes(self):
        self.assertEqual(set(services.TOOLS), {"slack_status", "slack_read", "confluence_status", "confluence_read", "terraform_status", "terraform_read"})
        self.assertEqual(set(services.WRITE_TOOLS), {"slack_send", "confluence_update_page"})
        for name, tool in {**services.TOOLS, **services.WRITE_TOOLS}.items():
            self.assertEqual(tool["name"], name)
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assert_error("UNKNOWN_TOOL", "terraform_apply", {})
        self.assert_error("INVALID_ARGUMENTS", "terraform_read", {"operation": "state", "organization": "example"})
        self.assert_error("INVALID_ARGUMENTS", "slack_read", {"operation": "history", "channel": "C123", "path": "/chat.postMessage"})
        self.request.assert_not_called()

    def test_status_distinguishes_unconfigured_missing_and_unverified(self):
        result = self.call("slack_status", {}, {})
        self.assertEqual(result["state"], "unconfigured")
        self.assertFalse(result["ready"])
        self.credential_status.return_value = {"configured": False, "credential_available": False, "source": None}
        self.assertEqual(self.call("slack_status", {})["state"], "credential_unconfigured")
        self.credential_status.return_value = {"configured": True, "credential_available": False, "source": "env"}
        self.assertEqual(self.call("slack_status", {"probe": True})["state"], "credential_missing")
        self.credential_status.return_value = {"configured": True, "credential_available": True, "source": "env"}
        result = self.call("slack_status", {})
        self.assertEqual(result["state"], "not_verified")
        self.assertFalse(result["ready"])
        self.request.assert_not_called()

    def test_keychain_status_requires_probe_but_null_does_not_block_probe(self):
        self.credential_status.return_value = {"configured": True, "credential_available": None, "source": "keychain", "probe_required": True}
        self.assertEqual(self.call("slack_status", {})["state"], "not_verified")
        self.request.assert_not_called()
        self.request.return_value = {"ok": True, "team_id": "T123", "user_id": "U123", "access_token": "OMIT_ME"}
        result = self.call("slack_status", {"probe": True})
        self.assertTrue(result["ready"])
        self.assertFalse(result["read_scope_verified"])
        self.assertNotIn("OMIT_ME", json.dumps(result))
        self.assertEqual(self.request.call_args.kwargs, {"method": "POST", "path": "/auth.test", "params": None, "body": {}})

    def test_status_identity_only_and_error_redaction(self):
        self.request.return_value = {"type": "known", "accountId": "id123", "displayName": "Fixture", "secret": "OMIT_ME"}
        self.assertTrue(self.call("confluence_status", {"probe": True})["ready"])
        self.assertEqual(self.request.call_args.kwargs["path"], "/rest/api/user/current")
        self.request.return_value = {"data": {"id": "user123", "attributes": {"username": "fixture", "email": "private@example.invalid", "token": "OMIT_ME"}}}
        result = self.call("terraform_status", {"probe": True})
        self.assertEqual(result["identity"], {"id": "user123", "username": "fixture"})
        self.assertEqual(self.request.call_args.kwargs["path"], "/account/details")
        self.request.side_effect = common.IntegrationError("HTTP_401", "OMIT_ME")
        result = self.call("terraform_status", {"probe": True})
        self.assertFalse(result["ready"])
        self.assertEqual(result["code"], "HTTP_401")
        self.assertNotIn("OMIT_ME", json.dumps(result))

    def test_service_urls_cannot_be_supplied_or_redirected_by_tool_arguments(self):
        for base in ("http://slack.com/api", "https://evil.invalid/api", "https://user:password@slack.com/api", "https://slack.com/api?token=x"):
            self.config["slack"]["base_url"] = base
            self.assert_error("INVALID_CONFIG", "slack_read", {"operation": "history", "channel": "C123"})
        self.config["confluence"]["deployment"] = "auto"
        self.assert_error("INVALID_CONFIG", "confluence_read", {"operation": "page", "page_id": "12"})
        self.request.assert_not_called()

    def test_slack_channel_history_is_bounded_and_whitelisted(self):
        messages = [{"type": "message", "user": "U123", "ts": str(i) + ".000001", "text": "x" * 5000, "files": [{"url_private": "OMIT_ME"}], "token": "OMIT_ME"} for i in range(60)]
        self.request.return_value = {"ok": True, "messages": messages, "has_more": True, "response_metadata": {"next_cursor": "cursor=="}}
        result = self.call("slack_read", {"operation": "history", "channel": "C123", "limit": 50})
        self.assertEqual(len(result["messages"]), 50)
        self.assertEqual(sum(len(x["text"]) for x in result["messages"]), 24000)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["next_cursor"], "cursor==")
        self.assertNotIn("OMIT_ME", json.dumps(result))
        self.assertEqual(self.request.call_args.kwargs["path"], "/conversations.history")
        self.assertEqual(self.request.call_args.kwargs["method"], "GET")

    def test_slack_channel_info_thread_and_scopes(self):
        self.request.return_value = {"ok": True, "channel": {"id": "C123", "name": "fixture", "topic": {"value": "Topic"}, "purpose": {"value": "Purpose"}, "token": "OMIT_ME"}}
        self.assertEqual(self.call("slack_read", {"operation": "channel_info", "channel": "C123"})["channel"]["topic"], "Topic")
        self.assert_error("SCOPE_DENIED", "slack_read", {"operation": "history", "channel": "C999"})
        self.request.return_value = {"ok": True, "messages": []}
        self.call("slack_read", {"operation": "thread", "channel": "C123", "thread_ts": "123.000001", "cursor": "abc=="})
        self.assertEqual(self.request.call_args.kwargs["path"], "/conversations.replies")
        self.assertEqual(self.request.call_args.kwargs["params"]["ts"], "123.000001")
        self.config["slack"]["team_id"] = "T999"
        self.request.return_value = {"ok": True, "team_id": "T123"}
        self.assert_error("SCOPE_DENIED", "slack_read", {"operation": "history", "channel": "C123"})
        self.assertEqual(self.request.call_args.kwargs["path"], "/auth.test")

    def test_slack_api_error_is_not_success_and_does_not_echo_body(self):
        self.request.return_value = {"ok": False, "error": "invalid_auth", "access_token": "OMIT_ME"}
        self.assert_error("SLACK_INVALID_AUTH", "slack_read", {"operation": "history", "channel": "C123"})
        self.request.return_value = {"ok": False, "error": "OMIT_ME"}
        self.assert_error("SLACK_API_ERROR", "slack_read", {"operation": "history", "channel": "C123"})

    def test_confluence_cloud_verifies_space_before_body_and_extracts_inert_text(self):
        self.request.side_effect = [{"id": "12", "spaceId": "34", "version": {"number": 2}}, {"id": "34", "key": "DOCS"}, {"id": "12", "spaceId": "34", "title": "Fixture", "version": {"number": 2}, "body": {"storage": {"value": "<p>Hello<script>OMIT_ME</script><b> world</b></p><img src='https://evil.invalid/' />"}}}]
        result = self.call("confluence_read", {"operation": "page", "page_id": "12", "space_key": "DOCS", "max_chars": 20})
        self.assertEqual(result["page"]["text"], "Hello world")
        self.assertEqual([c.kwargs["path"] for c in self.request.call_args_list], ["/api/v2/pages/12", "/api/v2/spaces/34", "/api/v2/pages/12"])
        self.assertEqual(self.request.call_args_list[-1].kwargs["params"], {"body-format": "storage"})
        self.request.reset_mock()
        self.request.side_effect = [{"id": "12", "spaceId": "34"}, {"id": "34", "key": "OTHER"}]
        self.assert_error("SCOPE_DENIED", "confluence_read", {"operation": "page", "page_id": "12", "space_key": "DOCS"})
        self.assertEqual(self.request.call_count, 2)

    def test_confluence_moved_page_body_is_not_returned(self):
        self.request.side_effect = [{"id": "12", "spaceId": "34"}, {"id": "34", "key": "DOCS"}, {"id": "12", "spaceId": "99", "body": {"storage": {"value": "OUTSIDE"}}}]
        self.assert_error("SCOPE_DENIED", "confluence_read", {"operation": "page", "page_id": "12", "space_key": "DOCS"})
        self.assertEqual(self.request.call_count, 3)

    def test_confluence_data_center_page_uses_explicit_deployment(self):
        self.config["confluence"].update(deployment="data_center", base_url="https://docs.example.invalid/confluence")
        self.request.side_effect = [{"id": "12", "space": {"key": "DOCS"}}, {"id": "12", "space": {"key": "DOCS"}, "body": {"storage": {"value": "<p>Fixture</p>"}}}]
        result = self.call("confluence_read", {"operation": "page", "page_id": "12", "space_key": "DOCS"})
        self.assertEqual(result["page"]["text"], "Fixture")
        self.assertTrue(all(c.kwargs["path"] == "/rest/api/content/12" for c in self.request.call_args_list))

    def test_confluence_search_builds_fixed_cql_and_never_follows_next_url(self):
        self.request.return_value = {"results": [{"content": {"id": "12", "title": "Fixture"}, "excerpt": "<b>match</b>"}] * 60, "_links": {"next": "https://evil.invalid/steal?cursor=abc%3D%3D"}}
        phrase = 'query" OR space="OTHER'
        result = self.call("confluence_read", {"operation": "search", "space_key": "DOCS", "query": phrase, "limit": 3, "max_chars": 7})
        self.assertEqual(len(result["results"]), 3)
        self.assertLessEqual(sum(len(r["excerpt"]) for r in result["results"]), 7)
        self.assertEqual(self.request.call_count, 1)
        self.assertEqual(self.request.call_args.kwargs["params"]["cql"], 'type = page AND space = "DOCS" AND text ~ ' + json.dumps(phrase))
        self.assertEqual(result["next_cursor"], "abc==")
        self.assertNotIn("evil.invalid", json.dumps(result))

    def test_terraform_workspace_metadata_strips_sensitive_relationships(self):
        self.request.return_value = {"data": WORKSPACE}
        result = self.call("terraform_read", {"operation": "workspace", "organization": "example", "workspace": "demo"})
        self.assertEqual(result["workspace"]["id"], "ws-123")
        self.assertNotIn("OMIT_ME", json.dumps(result))
        self.assertNotIn("state", json.dumps(result))
        self.assertEqual(self.request.call_args.kwargs["path"], "/organizations/example/workspaces/demo")
        self.assert_error("SCOPE_DENIED", "terraform_read", {"operation": "workspace", "organization": "other", "workspace": "demo"})
        self.assert_error("INVALID_ARGUMENTS", "terraform_read", {"operation": "workspace", "organization": "example", "workspace": "../vars"})

    def test_terraform_cli_host_binding_and_workspace_list_allowlist(self):
        self.config["terraform"]["credential"] = {"kind": "terraform_cli", "host": "other.example.invalid"}
        self.assert_error("INVALID_CONFIG", "terraform_read", {"operation": "workspaces", "organization": "example"})
        self.request.assert_not_called()
        self.config["terraform"]["credential"]["host"] = "app.terraform.io"
        self.config["terraform"]["workspace_names"] = ["example/demo"]
        outside = copy.deepcopy(WORKSPACE)
        outside["id"] = "ws-456"
        outside["attributes"]["name"] = "outside"
        self.request.return_value = {"data": [WORKSPACE, outside]}
        result = self.call("terraform_read", {"operation": "workspaces", "organization": "example", "limit": 2})
        self.assertEqual([entry["name"] for entry in result["workspaces"]], ["demo"])

    def test_terraform_runs_never_return_variables_plan_or_log_fields(self):
        self.request.side_effect = [{"data": WORKSPACE}, {"data": [RUN], "links": {"next": "https://evil.invalid/OMIT_ME"}, "meta": {"pagination": {"current-page": 1, "next-page": 2}}}]
        result = self.call("terraform_read", {"operation": "runs", "organization": "example", "workspace": "demo", "limit": 3})
        self.assertEqual(result["runs"][0]["status"], "planned")
        self.assertNotIn("OMIT_ME", json.dumps(result))
        self.assertEqual([c.kwargs["path"] for c in self.request.call_args_list], ["/organizations/example/workspaces/demo", "/workspaces/ws-123/runs"])
        self.assertTrue(all(c.kwargs["method"] == "GET" for c in self.request.call_args_list))

    def test_terraform_exact_run_must_belong_to_selected_workspace(self):
        self.request.side_effect = [{"data": WORKSPACE}, {"data": RUN}]
        result = self.call("terraform_read", {"operation": "run", "organization": "example", "workspace": "demo", "run_id": "run-123"})
        self.assertEqual(result["run"]["id"], "run-123")
        wrong = copy.deepcopy(RUN)
        wrong["relationships"]["workspace"]["data"]["id"] = "ws-999"
        self.request.side_effect = [{"data": WORKSPACE}, {"data": wrong}]
        self.assert_error("SCOPE_DENIED", "terraform_read", {"operation": "run", "organization": "example", "workspace": "demo", "run_id": "run-123"})

    def test_numeric_limits_unsupported_fields_and_paths_are_rejected(self):
        for limit in (0, 51, True, 2.5):
            self.assert_error("INVALID_ARGUMENTS", "slack_read", {"operation": "history", "channel": "C123", "limit": limit})
        for operation in ("apply", "state", "variables", "plan_json", "cancel"):
            self.assert_error("INVALID_ARGUMENTS", "terraform_read", {"operation": operation, "organization": "example"})
        self.assert_error("INVALID_ARGUMENTS", "slack_read", {"operation": "history", "channel": "C123/../../admin"})
        self.assert_error("INVALID_ARGUMENTS", "confluence_read", {"operation": "page", "page_id": "12/attachments"})
        self.assert_error("INVALID_ARGUMENTS", "confluence_read", {"operation": "search", "space_key": "DOCS", "query": "x", "cql": "type=page"})
        self.request.assert_not_called()

    def test_each_status_call_rechecks_dynamic_credential_source(self):
        self.credential_status.side_effect = [{"configured": True, "credential_available": False, "source": "env"}, {"configured": True, "credential_available": True, "source": "env"}]
        self.assertEqual(self.call("slack_status", {})["state"], "credential_missing")
        self.assertEqual(self.call("slack_status", {})["state"], "not_verified")
        self.assertEqual(self.credential_status.call_count, 2)

    def test_slack_write_requires_allowlist_and_exact_receipt(self):
        del self.config["slack"]["channel_ids"]
        self.assert_error("SCOPE_DENIED", "slack_send", {"channel": "C123", "text": "Fixture"})
        self.request.assert_not_called()
        self.config["slack"]["channel_ids"] = ["C123"]
        self.request.return_value = {"ok": True, "channel": "C123", "ts": "123.000001", "message": {"text": "OMIT_ME"}}
        result = self.call("slack_send", {"channel": "C123", "text": "Fixture", "thread_ts": "100.000001"})
        self.assertTrue(result["delivery_receipt_received"])
        self.assertEqual(self.request.call_args.kwargs["path"], "/chat.postMessage")
        body = self.request.call_args.kwargs["body"]
        self.assertFalse(body["unfurl_links"])
        self.assertFalse(body["mrkdwn"])
        self.assertEqual(body["thread_ts"], "100.000001")
        self.assertNotIn("OMIT_ME", json.dumps(result))

    def test_confluence_write_checks_version_and_escapes_plain_text(self):
        args = {"page_id": "12", "space_key": "DOCS", "expected_version": 2, "title": "Fixture", "body": "Text <script>not executable</script>\nSecond line"}
        metadata = {"id": "12", "spaceId": "34", "version": {"number": 2}, "status": "current"}
        self.request.side_effect = [metadata, {"id": "34", "key": "DOCS"}, {"id": "12", "version": {"number": 3}, "title": "Fixture"}]
        result = self.call("confluence_update_page", args)
        self.assertEqual(result["version"], 3)
        request = self.request.call_args.kwargs
        self.assertEqual(request["method"], "PUT")
        self.assertEqual(request["body"]["version"]["number"], 3)
        self.assertEqual(request["body"]["body"]["value"], "<p>Text &lt;script&gt;not executable&lt;/script&gt;</p><p>Second line</p>")
        self.request.reset_mock()
        self.request.side_effect = [metadata, {"id": "34", "key": "DOCS"}]
        args["expected_version"] = 1
        self.assert_error("VERSION_CONFLICT", "confluence_update_page", args)
        self.assertEqual(self.request.call_count, 2)
        self.assertTrue(all(c.kwargs["method"] == "GET" for c in self.request.call_args_list))

    def test_confluence_write_preserves_remote_conflict_without_retry(self):
        metadata = {"id": "12", "spaceId": "34", "version": {"number": 2}, "status": "current"}
        self.request.side_effect = [metadata, {"id": "34", "key": "DOCS"}, common.IntegrationError("HTTP_409", "Version changed")]
        self.assert_error("HTTP_409", "confluence_update_page", {"page_id": "12", "space_key": "DOCS", "expected_version": 2, "title": "Fixture", "body": "Fixture"})
        self.assertEqual(self.request.call_count, 3)


if __name__ == "__main__":
    unittest.main()
