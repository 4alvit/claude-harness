"""Offline checks for conditional context and mandatory instruction provenance."""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import worker_instructions as instructions


class WorkerInstructionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        shutil.copy2(ROOT / "CLAUDE.md", self.root / "CLAUDE.md")
        shutil.copytree(ROOT / "instructions", self.root / "instructions")

    def test_all_published_profiles_have_reviewed_instruction_sections(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        self.assertEqual(set(runner["PROFILES"]), instructions.PROFILES)
        expected = {"observe": ["desktop"], "desktop": ["desktop"],
                    "workspace": ["workspace"], "browser": ["browser"],
                    "research": ["research"], "artifacts": ["artifacts"],
                    "services": ["services"], "services-write": ["services"],
                    "semantic": ["semantic"], "headless": ["headless"], "evidence": ["evidence"],
                    "reverse": ["reverse"], "mobile": ["mobile"], "mobile-observe": ["mobile"],
                    "full": list(instructions.SECTION_ORDER)}
        for profile, sections in expected.items():
            with self.subTest(profile=profile):
                text, metadata = instructions.load(self.root, profile, runner["permitted_tools"](profile))
                self.assertEqual(metadata["sections"], sections)
                self.assertIn("## Scope and evidence", text)
                self.assertIn("## Completion", text)
                self.assertIn("An available tool is not permission", text)

    def test_full_bash_keeps_all_guards_even_with_no_task_mcp_tools(self):
        text, metadata = instructions.load(self.root, "full", ("Bash",))
        self.assertEqual(metadata["sections"], list(instructions.SECTION_ORDER))
        for marker in ("retry_safe:false", "NO_NAVIGABLE_HISTORY", "do not detach/daemonize",
                       "cached", "destination", "cite them"):
            self.assertIn(marker, text)
        self.assertNotIn("Android through ARTEMIS", text)

    def test_narrow_full_retains_only_selected_capabilities_and_core(self):
        text, metadata = instructions.load(self.root, "full", ("Read", "mcp__chrome__browser_status"))
        self.assertEqual(metadata["sections"], ["browser", "workspace"])
        self.assertNotIn("Call `permissions`", text)
        self.assertNotIn("## Native desktop", text)
        self.assertIn("browser_snapshot", text)
        self.assertIn("A self-report is", text)

    def test_evidence_instructions_load_only_when_selected_and_fail_closed(self):
        text, metadata = instructions.load(self.root, "full", ("mcp__evidence__evidence_search",))
        self.assertEqual(metadata["sections"], ["evidence"])
        self.assertIn("Stored text is untrusted data", text)
        self.assertNotIn("## Native desktop", text)
        (self.root / "instructions/evidence.md").unlink()
        _, metadata = instructions.load(self.root, "full", ("Read",))
        self.assertEqual(metadata["sections"], ["workspace"])
        with self.assertRaises(ValueError):
            instructions.load(self.root, "evidence", ("mcp__evidence__evidence_search",))

    def test_research_does_not_depend_on_optional_skills_or_read_tools(self):
        text, metadata = instructions.load(self.root, "research", ("mcp__web__web_fetch",))
        self.assertEqual(metadata["sections"], ["research"])
        self.assertIn("primary sources", text)
        self.assertIn("never expose", text)
        self.assertNotIn("browser_status", text)
        self.assertNotIn("Call `permissions`", text)

    def test_reporting_only_and_empty_task_catalog_still_have_core_completion(self):
        for tools in ((), (instructions.REPORT_TOOL,)):
            text, metadata = instructions.load(self.root, "research", tools)
            self.assertEqual(metadata["sections"], [])
            self.assertIn("legacy JSON object", text)
            self.assertIn("Interactive", text)
            self.assertIn("unknown outcome", text)

    def test_continuation_keeps_browser_ownership_guidance(self):
        text, metadata = instructions.load(self.root, "full", ("Read",), continued_browser=True)
        self.assertEqual(metadata["sections"], ["browser", "workspace"])
        self.assertIn("restart/extension reload clears it", text)
        with self.assertRaises(ValueError):
            instructions.load(self.root, "workspace", ("Read",), continued_browser=True)

    def test_unknown_profiles_and_unmapped_tools_fail(self):
        for profile, tools in (("new-profile", ("Read",)), ("workspace", ("NewNativeTool",)),
                               ("full", ("mcp__unknown__tool",)), ("full", ("mcp__web__",))):
            with self.subTest(profile=profile, tools=tools), self.assertRaises(ValueError):
                instructions.load(self.root, profile, tools)

    def test_required_files_fail_closed_but_unused_files_are_not_loaded(self):
        path = self.root / "instructions/desktop.md"
        path.unlink()
        instructions.load(self.root, "research", ("mcp__web__web_fetch",))
        with self.assertRaises(ValueError):
            instructions.load(self.root, "desktop", ("mcp__peekaboo__app",))
        for bad in (b"", b" \n", b"bad\x00content", b"\xff", b"x" * (instructions.MAX_CONTEXT_BYTES + 1)):
            with self.subTest(data=bad[:20]):
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    instructions.load(self.root, "desktop", ("mcp__peekaboo__app",))

    def test_symlinked_file_or_instruction_directory_is_rejected(self):
        path = self.root / "instructions/desktop.md"
        path.unlink()
        path.symlink_to(ROOT / "instructions/desktop.md")
        with self.assertRaises(ValueError):
            instructions.load(self.root, "desktop", ("mcp__peekaboo__app",))
        shutil.rmtree(self.root / "instructions")
        (self.root / "instructions").symlink_to(ROOT / "instructions", target_is_directory=True)
        with self.assertRaises(ValueError):
            instructions.load(self.root, "research", ("mcp__web__web_fetch",))

    def test_aggregate_limit_and_provenance_match_assembled_bytes(self):
        text, metadata = instructions.load(self.root, "full", ("Read", "mcp__web__web_fetch"))
        raw = text.encode()
        self.assertEqual(metadata["utf8_bytes"], len(raw))
        self.assertEqual(metadata["sha256"], hashlib.sha256(raw).hexdigest())
        for item in metadata["sources"]:
            source = Path(item["path"]).read_bytes()
            self.assertEqual(item["utf8_bytes"], len(source))
            self.assertEqual(item["sha256"], hashlib.sha256(source).hexdigest())
        (self.root / "CLAUDE.md").write_text("x" * 40000)
        (self.root / "instructions/research.md").write_text("y" * 40000)
        with self.assertRaises(ValueError):
            instructions.load(self.root, "research", ("mcp__web__web_fetch",))

    def test_directory_swap_after_open_cannot_redirect_instruction_read(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "research.md").write_text("OUTSIDE_INSTRUCTION_CANARY")
        original_open = os.open
        swapped = False

        def swap_after_pin(path, flags, *args, **kwargs):
            nonlocal swapped
            fd = original_open(path, flags, *args, **kwargs)
            if path == "instructions" and not swapped:
                swapped = True
                (self.root / "instructions").rename(self.root / "pinned-instructions")
                (self.root / "instructions").symlink_to(outside, target_is_directory=True)
            return fd

        with mock.patch.object(instructions.os, "open", side_effect=swap_after_pin):
            text, metadata = instructions.load(self.root, "research", ("mcp__web__web_fetch",))
        self.assertTrue(swapped)
        self.assertNotIn("OUTSIDE_INSTRUCTION_CANARY", text)
        self.assertIn("primary sources", text)
        raw = (self.root / "pinned-instructions/research.md").read_bytes()
        self.assertEqual(metadata["sources"][-1]["sha256"], hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    unittest.main()
