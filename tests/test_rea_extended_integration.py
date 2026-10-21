"""On-demand REA integration contracts; fixtures never execute a target or model."""
from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))
import coordinator_jobs
import skills
import task_recipes
import tool_capabilities
import worker_instructions
import test_native_install
import test_native_runner

PROFILE = "reverse-extended"
SERVER = "rea_extended"
CATALOG = "mcp__rea_extended__rea_catalog"
EXECUTE = "mcp__rea_extended__rea_execute"
RESULT = "mcp__rea_extended__rea_result"
PROMPT = "mcp__rea_extended__rea_prompt"
TOOLS = (CATALOG, EXECUTE, RESULT, PROMPT)
SKILL = "reverse-engineer-anything"


class ExtendedCapabilityTests(unittest.TestCase):
    def test_extended_capabilities_are_opt_in_and_preserve_static_reverse(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        self.assertEqual(set(runner["permitted_tools"](PROFILE)), set(TOOLS))
        self.assertEqual(set(runner["permitted_tools"]("reverse")), {
            "mcp__rea__rea_analyze", "mcp__rea__rea_read_result",
            "mcp__rea__rea_trace", "mcp__rea__rea_compare"})
        for profile in runner["PROFILES"]:
            if profile != PROFILE:
                self.assertFalse(set(TOOLS).intersection(runner["permitted_tools"](profile)), profile)

    def test_execution_requires_act_and_desktop_lock_but_discovery_does_not(self):
        for selected in ((CATALOG,), (RESULT,), (PROMPT,), (CATALOG, RESULT, PROMPT)):
            with self.subTest(selected=selected):
                requirements = tool_capabilities.requirements(PROFILE, selected)
                self.assertEqual(requirements["mcp_servers"], [SERVER])
                self.assertFalse(requirements["desktop_lock"])
                self.assertFalse(requirements["requires_image"])
                self.assertIn("read", tool_capabilities.allowed_modes(PROFILE, selected))
        requirements = tool_capabilities.requirements(PROFILE, TOOLS)
        self.assertTrue(requirements["desktop_lock"])
        self.assertEqual(tool_capabilities.allowed_modes(PROFILE, TOOLS), ["act"])
        self.assertFalse(tool_capabilities.describe(EXECUTE, PROFILE)["read_only"])
        original = {"mcpServers": {SERVER: {"command": "/rea"}, "rea": {"command": "/static"}}}
        self.assertEqual(tool_capabilities.filter_config(original, PROFILE, (CATALOG,)),
                         {"mcpServers": {SERVER: {"command": "/rea"}}})

    def test_skill_is_compact_explicit_and_discovery_does_not_expose_its_body(self):
        loaded = skills.load_selected(ROOT / "skills", [SKILL])
        self.assertLess(loaded[0]["bytes"], 8192)
        page = skills.discover(ROOT / "skills", query=SKILL)
        self.assertEqual([item["name"] for item in page["skills"]], [SKILL])
        self.assertFalse(page["automatically_injected"])
        self.assertNotIn("body", page["skills"][0])
        self.assertNotIn(loaded[0]["body"], json.dumps(page))
        self.assertEqual(skills.context([]), "")
        self.assertEqual(skills.restore(skills.snapshot(loaded)), loaded)

    def test_extended_instructions_are_required_only_for_selected_tools(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copy2(ROOT / "CLAUDE.md", root / "CLAUDE.md")
            shutil.copytree(ROOT / "instructions", root / "instructions")
            runner = runpy.run_path(str(ROOT / "bin/harness"))
            baseline = {}
            for profile in runner["PROFILES"]:
                if profile != PROFILE:
                    baseline[profile] = worker_instructions.load(root, profile, runner["permitted_tools"](profile))
                    self.assertNotIn(PROFILE, baseline[profile][1]["sections"])
            _, metadata = worker_instructions.load(root, PROFILE, TOOLS)
            self.assertEqual(metadata["sections"], [PROFILE])
            (root / "instructions/reverse-extended.md").unlink()
            for profile, expected in baseline.items():
                self.assertEqual(worker_instructions.load(root, profile, runner["permitted_tools"](profile)), expected)
            with self.assertRaises(ValueError):
                worker_instructions.load(root, PROFILE, (CATALOG,))
            _, empty = worker_instructions.load(root, PROFILE, ())
            self.assertEqual(empty["sections"], [])


class ExtendedCoordinatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(ROOT / "skills", self.root / "skills")
        self.store = coordinator_jobs.Store(self.root / "state", harness_root=self.root,
                                           allowed_roots=[self.root], backend="claude-native")
        patch = mock.patch.object(self.store, "_dispatch_queued")
        patch.start()
        self.addCleanup(patch.stop)

    def submit(self, key, **options):
        return self.store.submit(task="Inspect the explicitly supplied synthetic application.",
                                 workdir=self.root, idempotency_key=key,
                                 acceptance_criteria="Cite retained evidence and unresolved limits.", **options)

    def test_read_mode_rejects_execution_and_accepts_catalog(self):
        with self.assertRaisesRegex(ValueError, "read mode"):
            self.submit("reject-execute", profile=PROFILE, mode="read", only_tools=[EXECUTE])
        result = self.submit("allow-catalog", profile=PROFILE, mode="read", only_tools=[CATALOG])
        request = json.loads(self.store._job(result["job_id"])["request"])
        self.assertEqual(request["only_tools"], [CATALOG])
        self.assertEqual(request["backend"], "claude-native")
        self.assertNotIn("pinned_skills", request)

    def test_recipe_freezes_skill_and_exact_tools_without_widening(self):
        recipe = task_recipes.get(SKILL)
        self.assertEqual(recipe["profile"], PROFILE)
        self.assertEqual(recipe["mode"], "act")
        self.assertEqual(set(recipe["only_tools"]), set(TOOLS))
        self.assertEqual(recipe["skills"], [SKILL])
        result = self.submit("extended-recipe", recipe=SKILL)
        request = json.loads(self.store._job(result["job_id"])["request"])
        pinned = skills.restore(request["pinned_skills"])
        self.assertEqual([item["name"] for item in pinned], [SKILL])
        self.assertEqual(request["only_tools"], sorted(TOOLS))
        self.assertEqual(request["mode"], "act")
        self.assertEqual(request["recipe_snapshot"], recipe)
        (self.root / "skills" / SKILL / "SKILL.md").unlink()
        duplicate = self.submit("extended-recipe", recipe=SKILL)
        self.assertEqual(duplicate["job_id"], result["job_id"])
        self.assertEqual(skills.restore(request["pinned_skills"]), pinned)
        with self.assertRaisesRegex(ValueError, "cannot add capabilities"):
            self.submit("widen-recipe", recipe=SKILL, only_tools=["Bash"])

    def test_catalog_recipe_remains_read_only_even_with_selected_skill(self):
        recipe = task_recipes.get("reverse-capabilities")
        self.assertEqual(recipe["profile"], PROFILE)
        self.assertEqual(recipe["mode"], "read")
        self.assertEqual(recipe["only_tools"], [CATALOG])
        result = self.submit("catalog-recipe", recipe="reverse-capabilities")
        request = json.loads(self.store._job(result["job_id"])["request"])
        self.assertEqual([item["name"] for item in skills.restore(request["pinned_skills"])], [SKILL])
        self.assertNotIn(EXECUTE, request["only_tools"])
        self.assertFalse(tool_capabilities.requirements(PROFILE, request["only_tools"])["desktop_lock"])


class ExtendedNativeTests(unittest.TestCase):
    def fixture(self, kind):
        # Compose existing fixture setup without inheriting its unrelated tests.
        fixture = kind(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.tearDown)
        return fixture

    def test_native_setup_pins_interpreter_without_fcc_or_implicit_downloads(self):
        fixture = self.fixture(test_native_install.NativeInstallTests)
        fixture.env["FCC_PYTHON"] = "/must-not-exist/fcc-python"
        setup = fixture.setup_native("--profile", PROFILE)
        self.assertEqual(set(setup["configs"]), {"mcp.workspace.json", "mcp.reverse-extended.json"})
        config = json.loads((fixture.root / "mcp.reverse-extended.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {SERVER})
        server = config["mcpServers"][SERVER]
        self.assertEqual(Path(server["command"]).resolve(), Path(sys.executable).resolve())
        self.assertEqual(server["args"], [str(fixture.root.resolve() / "reverse/extended_mcp.py"), "mcp"])
        self.assertFalse((fixture.root / ".vendor").exists())
        self.assertFalse((fixture.root / "reverse/node_modules").exists())
        self.assertFalse(fixture.log.exists())

    def test_missing_extended_runtime_does_not_block_native_workspace(self):
        fixture = self.fixture(test_native_install.NativeInstallTests)
        fixture.setup_native("--profile", PROFILE)
        # This fixture has no Node, REA or extended adapter; setup must not fetch them.
        missing = fixture.run_command("doctor", "--profile", PROFILE)
        self.assertEqual(missing.returncode, 2, missing.stderr + missing.stdout)
        self.assertFalse(json.loads(missing.stdout)["profile_ready"])
        ordinary = fixture.run_command("doctor", "--profile", "workspace")
        self.assertEqual(ordinary.returncode, 0, ordinary.stderr + ordinary.stdout)
        self.assertTrue(json.loads(ordinary.stdout)["profile_ready"])

    def test_native_worker_exact_filter_excludes_execution_and_unrelated_servers(self):
        fixture = self.fixture(test_native_runner.NativeRunnerTests)
        (fixture.root / "mcp.reverse-extended.json").write_text(json.dumps({
            "mcpServers": {SERVER: {"command": "/unused/rea-extended"}}}))
        shutil.copytree(ROOT / "skills", fixture.root / "skills")
        selected = [CATALOG, RESULT]
        process, result = fixture.run_task("--profile", PROFILE, "--skill", SKILL,
                                           "--only-tools", ",".join(selected))
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["worker_instructions"]["sections"], [PROFILE])
        self.assertFalse(result["uses_desktop_lock"])
        self.assertIsNone(result["proxy_preflight"])
        args = json.loads((fixture.root / "received.json").read_text())["argv"]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--allowedTools") + 1].split(","),
                         selected + ["mcp__reporting__report_result"])
        self.assertIn(EXECUTE, args[args.index("--disallowedTools") + 1].split(","))
        config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {SERVER, "reporting"})
        self.assertFalse(result["independently_accepted"])


if __name__ == "__main__":
    unittest.main()
