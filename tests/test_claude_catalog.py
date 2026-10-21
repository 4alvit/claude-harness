"""Optional installed-CLI compatibility checks against a local synthetic server.

Set HARNESS_TEST_CLAUDE_CLI to the reviewed Claude executable to enable. These
checks consume no model quota and use only temporary synthetic local content.
"""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest import mock

from claude_catalog_fixture import check_catalog


CLI = os.environ.get("HARNESS_TEST_CLAUDE_CLI")


@unittest.skipUnless(CLI, "set HARNESS_TEST_CLAUDE_CLI for installed-CLI loopback checks")
class InstalledClaudeCatalogTests(unittest.TestCase):
    def check(self, selected, **kwargs):
        self.assertTrue(Path(CLI).is_file(), "HARNESS_TEST_CLAUDE_CLI must name a reviewed executable")
        result = check_catalog(CLI, selected, **kwargs)
        self.assertEqual(result["returncode"], 0, result)
        self.assertEqual(result["final_result"], "success", result)
        self.assertTrue(result["provider_calls"], result)
        self.assertFalse(result["hook_executed"], result)
        self.assertFalse(result["unexpected_mcp_started"], result)
        for call in result["provider_calls"]:
            self.assertEqual(set(call["tools"]), set(result["init_tools"]), result)
        return result

    def assert_canaries(self, result, expected):
        self.assertEqual(set(result["provider_calls"][0]["instruction_canaries"]), set(expected))
        for call in result["provider_calls"]:
            self.assertEqual(call["instruction_canaries"], expected, result)

    def test_empty_native_catalog_rejects_forced_task_actions(self):
        result = self.check([], bare=True, isolated_context=True)
        self.assertEqual(result["init_tools"], [])
        self.assertFalse(result["write_created"])
        self.assertTrue(result["tool_results"][0]["is_error"])

    def test_selected_evidence_instructions_reach_each_provider_request(self):
        import worker_instructions
        root = Path(__file__).resolve().parents[1]
        instructions, metadata = worker_instructions.load(root, "evidence", (
            "mcp__evidence__evidence_index", "mcp__evidence__evidence_search", "mcp__evidence__evidence_read"))
        self.assertEqual(metadata["sections"], ["evidence"])
        sentinel = "HARNESS_EXPLICIT_COVERAGE_SENTINEL_87c41"
        prompt = instructions + "\n" + sentinel
        for bare in (True, False):
            with self.subTest(bare=bare):
                result = self.check([], bare=bare, isolated_context=True, append_system_prompt=prompt)
                self.assertGreaterEqual(len(result["provider_calls"]), 2, result)
                for call in result["provider_calls"]:
                    self.assertTrue(call["appended_system_prompt_present"], result)

    def test_evidence_report_schema_is_delivered_only_for_selected_context(self):
        for required in (False, True):
            with self.subTest(evidence_required=required):
                result = self.check([], bare=True, isolated_context=True, reporting_evidence=required)
                self.assertEqual(result["init_tools"], ["mcp__reporting__report_result"])
                self.assertGreaterEqual(len(result["provider_calls"]), 2)
                for call in result["provider_calls"]:
                    self.assertEqual(len(call["reporting_schemas"]), 1)
                    schema = call["reporting_schemas"][0]
                    self.assertEqual("evidence_claims" in schema["required"], required)
                    self.assertEqual("evidence_claims" in schema["properties"], required)

    def test_opt_in_evidence_contract_reaches_initial_and_continued_requests(self):
        import evidence_task_contracts
        contract = {"version": 1, "requirements": [{"id": "whole-line", "kind": "complete_line",
            "source_path": "/fixture/log.txt", "source_sha256": "0" * 64, "contains": "EXACT_LINE_CANARY"}]}
        result = self.check([], bare=True, isolated_context=True, reporting_evidence=True,
                            append_system_prompt=evidence_task_contracts.contract_instructions(contract))
        self.assertGreaterEqual(len(result["provider_calls"]), 2)
        self.assertEqual(result["init_tools"], ["mcp__reporting__report_result"])
        for call in result["provider_calls"]:
            self.assertTrue(call["appended_system_prompt_present"], result)
            self.assertNotIn("evidence_contract", call["reporting_schemas"][0]["properties"])

    def test_report_completion_uses_only_reporting_then_acknowledgement(self):
        payload = {"outcome": "partial", "summary": "Synthetic frozen source review; no new actions.",
                   "evidence": ['{"source_id":"source-fixture","byte_start":0,"byte_end":8}'],
                   "changes": [], "blockers": ["Original task timed out; review remains independent."]}
        result = self.check([], bare=True, isolated_context=True,
                            reporting_evidence=False, reporting_payload=payload)
        self.assertEqual(result["init_tools"], ["mcp__reporting__report_result"])
        self.assertEqual(len(result["provider_calls"]), 2, result)
        self.assertEqual(len(result["tool_results"]), 1, result)
        self.assertFalse(result["tool_results"][0]["is_error"], result)
        self.assertFalse(result["write_created"], result)
        self.assertIsNotNone(result["stored_report"], result)
        self.assertEqual(result["stored_report"]["report"]["summary"], payload["summary"])

    def test_reviewed_bare_mode_omits_write_even_when_explicitly_selected(self):
        # This detects the installed release's behavior that originally escaped
        # mocked runner checks. A future CLI fix requires reviewing this contract.
        result = self.check(["Read", "Edit", "Write"], bare=True)
        self.assertEqual(set(result["init_tools"]), {"Read", "Edit"}, result)
        self.assertFalse(result["write_created"], result)
        self.assertTrue(result["tool_results"][0]["is_error"], result)

    def test_bare_catalog_also_omits_glob_and_grep(self):
        result = self.check(["Read", "Edit", "Write", "Glob", "Grep", "Bash"], bare=True)
        self.assertEqual(set(result["init_tools"]), {"Read", "Edit", "Bash"}, result)

    def test_native_read_bounds_large_results_and_preserves_explicit_ranges(self):
        import fcc_harness_client as client
        legacy = {key: value for key, value in client.ISOLATION_ENVIRONMENT.items()
                  if key != "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS"}
        # Positive control: without the override, the identical fixture admits
        # a much larger result. This check detects an ineffective environment cap.
        with mock.patch.object(client, "ISOLATION_ENVIRONMENT", legacy):
            control = self.check(["Read"], bare=False, isolated_context=True, bounded_read=True)
        self.assertGreater(len(control["tool_results"][0]["content"]), 40000)
        for bare in (True, False):
            for explicit in (True, False):
                with self.subTest(bare=bare, explicit_limit=explicit):
                    result = self.check(["Read"], bare=bare, isolated_context=True,
                                        bounded_read=True, explicit_read_limit=explicit)
                    self.assertEqual(result["init_tools"], ["Read"])
                    self.assertEqual(len(result["tool_results"]), 2, result)
                    oversized, bounded = result["tool_results"]
                    # Installed CLI may return a bounded prefix or a size error;
                    # neither may transport the full 600-line input to the model.
                    self.assertLess(len(oversized["content"]), 20000)
                    self.assertNotIn("row_0599", oversized["content"])
                    self.assertFalse(bounded["is_error"], result)
                    self.assertIn("row_0020", bounded["content"])
                    self.assertIn("row_0024", bounded["content"])
                    self.assertNotIn("row_0025", bounded["content"])
                    self.assertLess(len(bounded["content"]), 2500)

    def test_standard_mode_exposes_and_executes_exact_glob_and_grep_subsets(self):
        for selected in ("Glob", "Grep"):
            with self.subTest(selected=selected):
                result = self.check([selected], bare=False, isolated_context=True, forced_tool=selected)
                self.assertEqual(result["init_tools"], [selected], result)
                self.assertEqual(len(result["tool_results"]), 1, result)
                self.assertFalse(result["tool_results"][0]["is_error"], result)
                expected = "nested/input.txt" if selected == "Glob" else "Synthetic nested Read fixture."
                self.assertIn(expected, result["tool_results"][0]["content"], result)

    def test_standard_mode_supports_exact_write_subsets_without_edit(self):
        for selected in (["Write"], ["Read", "Write"]):
            with self.subTest(selected=selected):
                result = self.check(selected, bare=False, isolated_context=True)
                self.assertEqual(set(result["init_tools"]), set(selected), result)
                self.assertTrue(result["write_created"], result)
                self.assertEqual(result["write_content"], '{"synthetic":true}\n')
                self.assertFalse(result["tool_results"][0]["is_error"], result)

    def test_catalog_narrowing_rejects_forced_omitted_write(self):
        for bare in (True, False):
            with self.subTest(bare=bare):
                result = self.check(["Read"], bare=bare, isolated_context=True)
                self.assertEqual(result["init_tools"], ["Read"], result)
                self.assertFalse(result["write_created"], result)
                self.assertTrue(result["tool_results"][0]["is_error"], result)

    def test_explicit_edit_denial_does_not_explain_missing_write(self):
        # The actual root cause is bare mode, not an Edit/Write permission alias.
        result = self.check(["Read", "Write"], bare=False, isolated_context=True,
                            deny=["Edit", "Glob", "Grep", "Bash"])
        self.assertEqual(set(result["init_tools"]), {"Read", "Write"}, result)
        self.assertTrue(result["write_created"], result)

    def test_positive_control_observes_personal_project_nested_and_memory(self):
        result = self.check(["Read", "Write"], bare=False, setting_sources=None, nested_read=True)
        self.assertEqual(result["provider_calls"][0]["instruction_canaries"],
                         {"personal": True, "project": True, "nested": False, "memory": True}, result)
        for call in result["provider_calls"][1:]:
            self.assertTrue(all(call["instruction_canaries"].values()), result)
        self.assertTrue(result["write_created"], result)

    def test_empty_setting_sources_suppresses_instructions_but_not_enabled_memory(self):
        result = self.check(["Read", "Write"], bare=False, nested_read=True)
        self.assert_canaries(result, {"personal": False, "project": False, "nested": False, "memory": True})

    def test_standard_mode_guards_suppress_all_context_and_keep_read_write(self):
        result = self.check(["Read", "Write"], bare=False, isolated_context=True, nested_read=True)
        self.assertEqual(set(result["init_tools"]), {"Read", "Write"}, result)
        self.assert_canaries(result, {"personal": False, "project": False, "nested": False, "memory": False})
        self.assertEqual(len(result["tool_results"]), 2, result)
        self.assertTrue(all(not item["is_error"] for item in result["tool_results"]), result)
        self.assertTrue(result["write_created"], result)


if __name__ == "__main__":
    unittest.main()
