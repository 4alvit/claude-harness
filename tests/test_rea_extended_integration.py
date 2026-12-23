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
sys.path.insert(0, str(ROOT / "reverse"))
import acestream_profile

PROFILE = "reverse-extended"
SERVER = "rea_extended"
CATALOG = "mcp__rea_extended__rea_catalog"
EXECUTE = "mcp__rea_extended__rea_execute"
RESULT = "mcp__rea_extended__rea_result"
PROMPT = "mcp__rea_extended__rea_prompt"
TOOLS = (CATALOG, EXECUTE, RESULT, PROMPT)
SKILL = "reverse-engineer-anything"


class ExtendedCapabilityTests(unittest.TestCase):
    def test_clean_install_lock_keeps_rea_dependencies_and_security_pins(self):
        manifest = json.loads((ROOT / "reverse/package.json").read_text())
        lock = json.loads((ROOT / "reverse/package-lock.json").read_text())
        package = lock["packages"]["node_modules/rea-agents"]
        self.assertEqual(package["version"], "6.9.0")
        self.assertEqual(package["optionalDependencies"]["frida"], "17.23.2")
        self.assertEqual(lock["packages"]["node_modules/rea-agents/node_modules/frida"]["version"], "17.23.2")
        # The reviewed 6.9.0 tree keeps zod inside the package and satisfies the
        # minimatch override at the root; docs/REA_EXTENDED.md records why.
        self.assertEqual(manifest["overrides"], {"zod": "4.6.7", "glob": "14.0.9", "minimatch": "11.0.13"})
        self.assertEqual(lock["packages"]["node_modules/rea-agents/node_modules/zod"]["version"], "4.6.6")
        self.assertEqual(lock["packages"]["node_modules/minimatch"]["version"], manifest["overrides"]["minimatch"])
        setup_script = (ROOT / "bin/setup-rea").read_text()
        self.assertIn("ci --ignore-scripts", setup_script)

    def test_extended_capabilities_are_opt_in_and_preserve_static_reverse(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        self.assertEqual(set(runner["permitted_tools"](PROFILE)), set(TOOLS))
        self.assertEqual(set(runner["permitted_tools"]("reverse")), {
            "mcp__rea__rea_analyze", "mcp__rea__rea_read_result",
            "mcp__rea__rea_trace", "mcp__rea__rea_compare"})
        for profile in runner["PROFILES"]:
            if profile not in {PROFILE, "acestream-study"}:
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
            shutil.copy2(ROOT / "WORKER_CONTRACT.md", root / "WORKER_CONTRACT.md")
            shutil.copytree(ROOT / "instructions", root / "instructions")
            runner = runpy.run_path(str(ROOT / "bin/harness"))
            baseline = {}
            for profile in runner["PROFILES"]:
                if profile not in {PROFILE, "acestream-study"}:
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

    def test_acestream_profile_always_includes_narrow_scope_instructions(self):
        _, metadata = worker_instructions.load(ROOT, "acestream-study", TOOLS)
        self.assertIn("acestream-study", metadata["sections"])
        self.assertIn("reverse-extended", metadata["sections"])
        self.assertIn("contact peers", worker_instructions.load(ROOT, "acestream-study", TOOLS)[0])

    def test_acestream_launch_config_rejects_missing_or_widened_scope(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "reverse").mkdir()
            runner["validate_config"].__globals__["ROOT"] = root
            server = {"command": sys.executable,
                      "args": [str(root / "reverse/extended_mcp.py"), "mcp"],
                      "env": {
                          "CLAUDE_HARNESS_REA_ALLOWED_TOOLS": json.dumps(
                              list(acestream_profile.ALLOWED_TOOLS), separators=(",", ":")),
                          "CLAUDE_HARNESS_REA_PROVIDER": "ghidra",
                      }}

            def write_config(value):
                (root / "mcp.acestream-study.json").write_text(json.dumps({"mcpServers": {
                    "rea_extended": value}}))

            write_config(server)
            self.assertEqual(set(runner["validate_config"]("acestream-study")["mcpServers"]),
                             {"rea_extended"})

            invalid = []
            missing_scope = json.loads(json.dumps(server))
            missing_scope["env"].pop("CLAUDE_HARNESS_REA_ALLOWED_TOOLS")
            invalid.append(missing_scope)
            widened_scope = json.loads(json.dumps(server))
            widened_scope["env"]["CLAUDE_HARNESS_REA_ALLOWED_TOOLS"] = json.dumps(
                [*acestream_profile.ALLOWED_TOOLS, "load_frida_script"])
            invalid.append(widened_scope)
            missing_provider = json.loads(json.dumps(server))
            missing_provider["env"].pop("CLAUDE_HARNESS_REA_PROVIDER")
            invalid.append(missing_provider)
            wrong_provider = json.loads(json.dumps(server))
            wrong_provider["env"]["CLAUDE_HARNESS_REA_PROVIDER"] = "ida"
            invalid.append(wrong_provider)
            wrong_command = json.loads(json.dumps(server))
            wrong_command["args"] = [str(root / "reverse/reverse_mcp.py"), "mcp"]
            invalid.append(wrong_command)
            arbitrary_executable = json.loads(json.dumps(server))
            arbitrary_executable["command"] = "/bin/sh"
            invalid.append(arbitrary_executable)
            masquerading_python = root / "python3"
            masquerading_python.symlink_to("/bin/sh")
            symlink_executable = json.loads(json.dumps(server))
            symlink_executable["command"] = str(masquerading_python)
            invalid.append(symlink_executable)

            for config in invalid:
                with self.subTest(config=config):
                    write_config(config)
                    with self.assertRaisesRegex(ValueError, "acestream-study"):
                        runner["validate_config"]("acestream-study")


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

    def test_acestream_profile_pins_ghidra_and_a_narrow_rea_operation_set(self):
        fixture = self.fixture(test_native_install.NativeInstallTests)
        fixture.env["FCC_PYTHON"] = "/must-not-exist/fcc-python"
        setup = fixture.setup_native("--profile", "acestream-study")
        self.assertIn("mcp.acestream-study.json", setup["configs"])
        config = json.loads((fixture.root / "mcp.acestream-study.json").read_text())
        server = config["mcpServers"][SERVER]
        self.assertEqual(Path(server["command"]).resolve(), Path(sys.executable).resolve())
        self.assertEqual(server["args"], [str(fixture.root.resolve() / "reverse/extended_mcp.py"), "mcp"])
        self.assertEqual(server["env"]["CLAUDE_HARNESS_REA_PROVIDER"], "ghidra")
        allowed = json.loads(server["env"]["CLAUDE_HARNESS_REA_ALLOWED_TOOLS"])
        self.assertIn("analyze_function", allowed)
        self.assertIn("inspect_pcap_capture", allowed)
        dynamic_operations = {
            "start_rizin_debug_session", "rizin_debug_command",
            "rizin_debug_session_status", "close_rizin_debug_session",
            "capture_process_scenario", "compare_process_captures",
            "correlate_static_and_runtime",
        }
        self.assertTrue(dynamic_operations.isdisjoint(allowed))
        self.assertNotIn("load_frida_script", allowed)
        self.assertEqual(len(allowed), len(set(allowed)))
        self.assertFalse((fixture.root / ".vendor").exists())
        self.assertFalse(fixture.log.exists())

    def test_doctor_rejects_acestream_config_with_removed_scope(self):
        fixture = self.fixture(test_native_install.NativeInstallTests)
        fixture.setup_native("--profile", "acestream-study")
        path = fixture.root / "mcp.acestream-study.json"
        config = json.loads(path.read_text())
        config["mcpServers"][SERVER]["env"].pop("CLAUDE_HARNESS_REA_ALLOWED_TOOLS")
        path.write_text(json.dumps(config))
        result = fixture.run_command("doctor", "--profile", "acestream-study")
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        report = json.loads(result.stdout)
        self.assertFalse(report["profile_ready"])
        self.assertFalse(report["checks"]["profile_configs"]["acestream-study"]["valid"])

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
