"""Native environment with the installed Claude CLI and a synthetic loopback API."""
import os
import unittest

from claude_catalog_fixture import check_catalog


@unittest.skipUnless(os.environ.get("HARNESS_TEST_CLAUDE_CLI"), "set HARNESS_TEST_CLAUDE_CLI for installed native CLI checks")
class NativeCatalogTests(unittest.TestCase):
    def test_standard_native_mode_preserves_catalog_and_blocks_ambient_context(self):
        selected = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"]
        value = check_catalog(os.environ["HARNESS_TEST_CLAUDE_CLI"], selected, bare=False,
                              native_backend=True, isolated_context=True, nested_read=True)
        self.assertEqual(value["returncode"], 0, value)
        self.assertEqual(value["final_result"], "success", value)
        self.assertEqual(set(value["init_tools"]), set(selected))
        self.assertTrue(value["provider_calls"])
        self.assertFalse(value["hook_executed"])
        self.assertFalse(value["unexpected_mcp_started"])
        self.assertTrue(value["write_created"])
        for call in value["provider_calls"]:
            self.assertEqual(set(call["tools"]), set(selected))
            self.assertFalse(any(call["instruction_canaries"].values()), call)

    def test_native_reporting_schema_works_without_fcc(self):
        value = check_catalog(os.environ["HARNESS_TEST_CLAUDE_CLI"], [], bare=False,
                              native_backend=True, isolated_context=True, reporting_evidence=False)
        self.assertEqual(value["returncode"], 0, value)
        self.assertEqual(value["init_tools"], ["mcp__reporting__report_result"])
        self.assertFalse(value["hook_executed"])
        self.assertFalse(value["unexpected_mcp_started"])
        self.assertTrue(value["provider_calls"])
