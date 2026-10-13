"""Native-only Workbench configuration, routing and evidence; no provider calls."""
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest import mock

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from lib.run_reports import prepare_run, store_report
from workbench.artifacts import result_view
from workbench.config import initialize, read_config, validate_installation
from workbench.jobs import JobManager, policy_hash
from workbench.plans import PlanManager
from workbench.results import read_result
from workbench.server import Workbench


class NativeWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.harness = self.root / "harness"
        (self.harness / ".state").mkdir(parents=True)
        (self.harness / "bin").mkdir()
        (self.harness / "bin/harness").touch()
        self.installation = self.harness / ".state/installation.json"
        self.installation.write_text(json.dumps({"schema_version": 1, "backend": "claude-native", "auth": "subscription"}))
        self.state = self.root / "workbench"
        with mock.patch("workbench.config.subprocess.run"):
            self.path = initialize(self.state, self.harness)
        self.config = read_config(self.path)
        self.projects = {key: Path(project["path"]) for key, project in self.config["projects"].items()}

    def test_new_native_configuration_contains_only_claude_and_no_vm_or_other_cli_state(self):
        self.assertEqual(self.config["backend"], "claude-native")
        self.assertEqual(set(self.config["providers"]), {"claude-native", "claude-native-planner"})
        self.assertEqual(set(self.config["commands"]), {"shell", "claude-native"})
        self.assertFalse((self.state / "providers").exists())
        for config in self.config["providers"].values():
            self.assertEqual(config["argv"][:2], [sys.executable, str(self.harness / "bin/harness")])
            self.assertEqual(config["argv"][config["argv"].index("--backend") + 1], "claude-native")
            self.assertEqual(config["argv"][config["argv"].index("--auth") + 1], "subscription")
            self.assertEqual(config["model"], "sonnet")
            self.assertEqual(config["prompt_style"], "harness")
            self.assertEqual(config["cost_class"], "subscription")
        planner = self.config["providers"]["claude-native-planner"]
        self.assertEqual(planner["argv"][planner["argv"].index("--only-tools") + 1], "Read")
        self.assertEqual(planner["role"], "planner")
        self.assertEqual(self.config["providers"]["claude-native"]["role"], "worker")
        self.assertNotIn("claude-native-planner", self.config["commands"])
        validate_installation(self.config, self.harness)

    def test_native_launch_binds_task_path_timeout_and_rejects_inherited_provider_credentials(self):
        manager = JobManager(self.state / "jobs", self.projects, self.config["providers"])
        row = {"provider_id": "claude-native", "project_id": "demo", "task": "--option-looking task",
               "timeout_seconds": 45, "workdir": str(self.projects["demo"]),
               "provider_policy_sha256": policy_hash(self.config["providers"]["claude-native"])}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "do-not-inherit", "OPENROUTER_API_KEY": "do-not-inherit",
                                          "ANTHROPIC_BASE_URL": "http://proxy.invalid", "FCC_PROXY_URL": "http://proxy.invalid", "CLAUDE_CODE_OAUTH_TOKEN": "private-token",
                                          "CLAUDE_CONFIG_DIR": "/private/native-config", "HTTPS_PROXY": "http://transport.invalid"}):
            argv, env, cwd, style = manager._launch(row)
        self.assertEqual(argv[-5:], ["--workdir", str(cwd), "--timeout", "45", "--prompt=--option-looking task"])
        self.assertEqual(style, "harness")
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "private-token")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/private/native-config")
        self.assertEqual(env["HTTPS_PROXY"], "http://transport.invalid")
        self.assertNotIn("private-token", self.path.read_text())
        for key in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_BASE_URL", "FCC_PROXY_URL"):
            self.assertNotIn(key, env)
        self.assertEqual(manager.provider_states()["claude-native-planner"]["role"], "planner")
        row["provider_policy_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            manager._launch(row)

    def test_existing_config_preserved_but_incompatible_backend_fails_before_serving(self):
        self.path.write_text(json.dumps({**self.config, "backend": "fcc"}))
        before = self.path.read_bytes()
        self.assertEqual(initialize(self.state, self.harness), self.path)
        self.assertEqual(self.path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "separate|new/private/path"):
            validate_installation(read_config(self.path), self.harness)

    def test_changing_only_backend_label_cannot_keep_non_native_provider(self):
        self.config["providers"]["old-route"] = {"argv": ["opencode", "run"], "prompt_style": "opencode", "cost_class": "free"}
        with self.assertRaisesRegex(ValueError, "explicit"):
            validate_installation(self.config, self.harness)

    def test_native_policy_rejects_changed_routes_commands_and_model_fallbacks(self):
        variants = []
        for extra in (["--executable", "opencode"], ["--backend", "fcc"], ["--auth=api"]):
            candidate = json.loads(json.dumps(self.config))
            candidate["providers"]["claude-native"]["argv"].extend(extra)
            variants.append(candidate)
        for flag, value in [("--model", "north"), ("--profile", "full")]:
            candidate = json.loads(json.dumps(self.config))
            argv = candidate["providers"]["claude-native"]["argv"]
            argv[argv.index(flag) + 1] = value
            variants.append(candidate)
        candidate = json.loads(json.dumps(self.config))
        candidate["commands"]["other"] = {"argv": ["opencode", "run"]}
        variants.append(candidate)
        candidate = json.loads(json.dumps(self.config))
        candidate["providers"]["claude-native"]["argv"][1] = "/other/bin/harness"
        variants.append(candidate)
        for candidate in variants:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                validate_installation(candidate, self.harness)

    def test_native_flags_match_runner_skills_and_mode_options(self):
        self.config["providers"]["claude-native"]["argv"].extend(["--skill", "one", "--skill", "two"])
        validate_installation(self.config, self.harness)
        for target, extra in [("provider", ["--skills", "one"]),
                              ("terminal", ["--max-turns", "2"]),
                              ("provider", ["--profile", "unknown-profile"])]:
            candidate = json.loads(json.dumps(self.config))
            if target == "terminal":
                candidate["commands"]["claude-native"]["argv"].extend(extra)
            elif extra[0] == "--profile":
                argv = candidate["providers"]["claude-native"]["argv"]
                argv[argv.index("--profile") + 1] = extra[1]
            else:
                candidate["providers"]["claude-native"]["argv"].extend(extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_installation(candidate, self.harness)

    def test_unsupported_runtime_refuses_initialization_before_any_state_writes(self):
        state = self.root / "unsupported-workbench"
        unsupported = {"compatible": False, "missing_process_controls": ["waitid"],
                       "requirement": "claude-native requires a supported Python runtime"}
        with mock.patch("workbench.config.native_runtime_check", return_value=unsupported), \
                mock.patch("workbench.config.subprocess.run") as process:
            with self.assertRaisesRegex(ValueError, "missing: waitid"):
                initialize(state, self.harness)
        process.assert_not_called()
        self.assertFalse(state.exists())

    def test_unsupported_runtime_rejects_existing_native_state_without_changing_it(self):
        before = self.path.read_bytes()
        unsupported = {"compatible": False, "missing_process_controls": [],
                       "requirement": "claude-native requires Python 3.13+ on macOS"}
        with mock.patch("workbench.config.native_runtime_check", return_value=unsupported):
            with self.assertRaisesRegex(ValueError, "requires Python"):
                validate_installation(self.config, self.harness)
            with self.assertRaisesRegex(ValueError, "requires Python"):
                initialize(self.state, self.harness)
        self.assertEqual(self.path.read_bytes(), before)

    def test_api_installation_does_not_mislabel_metered_use_as_subscription(self):
        self.installation.write_text(json.dumps({"schema_version": 1, "backend": "claude-native", "auth": "api"}))
        with self.assertRaisesRegex(ValueError, "CLI/MCP"):
            initialize(self.root / "api-instance", self.harness)
        self.assertFalse((self.root / "api-instance/demo").exists())
        with self.assertRaisesRegex(ValueError, "CLI/MCP"):
            validate_installation(self.config, self.harness)

    def test_native_planner_requires_same_structured_report_contract(self):
        manager = JobManager(self.state / "jobs", self.projects, self.config["providers"])
        planner = PlanManager(self.state / "plans", manager)
        prompt = planner._planner_prompt({"planner_provider_id": "claude-native-planner",
            "budgets": {"max_steps": 2, "max_jobs": 3}, "host_constraints": "Fixture constraints", "objective": "Inspect fixture"})
        self.assertIn("mcp__reporting__report_result", prompt)
        self.assertIn("summary equal to the serialized JSON plan", prompt)
        self.assertIn("Do not modify files", prompt)

    def test_native_result_and_artifacts_use_verified_harness_report(self):
        provider = self.config["providers"]["claude-native"]
        run_id = "20261013T010203Z-1234abcd"
        directory = self.harness / ".runs" / run_id
        directory.mkdir(parents=True, mode=0o700)
        prepare_run(directory, run_id)
        task = "Inspect fixture"
        status = {"run_id": run_id, "status": "completed", "task_outcome": "succeeded",
                  "report_source": "report_result", "workdir": str(self.projects["demo"])}
        (directory / "task.md").write_text(task)
        (directory / "status.json").write_text(json.dumps(status))
        (directory / "status.json").chmod(0o600)
        store_report(directory, {"outcome": "succeeded", "summary": "Checked fixture", "evidence": ["Read exact bytes"],
                                 "changes": [], "blockers": []})
        row = {"id": "native-fixture", "status": "completed", "provider_id": "claude-native", "task": task,
               "workdir": status["workdir"], "stdout": json.dumps(status), "independently_accepted": False,
               "provider_policy_sha256": policy_hash(provider)}
        self.assertEqual(read_result(row, self.config["providers"]), "Checked fixture")
        result = result_view(row, self.config["providers"])
        self.assertEqual(result["report"]["summary"], "Checked fixture")
        self.assertFalse(result["independently_accepted"])
        report = directory / "worker-report.json"
        report.write_text(report.read_text().replace("Checked fixture", "Tampered value"))
        with self.assertRaises(ValueError):
            read_result(row, self.config["providers"])
        self.assertIsNone(result_view(row, self.config["providers"])["report"])


class NativeWorkbenchHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.root = Path(self.tmp.name)
        self.config = {"version": 1, "backend": "claude-native", "projects": {"demo": {"path": str(self.root)}},
                       "commands": {}, "providers": {"claude-native": {
                           "argv": ["/definitely/missing/bin/harness"], "prompt_style": "harness", "required_executable": "claude",
                           "cost_class": "subscription", "role": "worker"}}}
        with mock.patch("workbench.server.EnvironmentManager", side_effect=AssertionError("Native must not initialize Lima")):
            self.owner = Workbench(self.root / "state", self.config, 18787)
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        await self.client.post("/api/login", json={"token": self.owner.token})
        self.state = await (await self.client.get("/api/state")).json()
        self.headers = {"X-CSRF-Token": self.state["csrf_token"]}

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def test_native_state_has_no_hidden_vm_route_and_exposes_missing_executable(self):
        self.assertEqual(self.state["backend"], "claude-native")
        self.assertEqual([p["id"] for p in self.state["providers"]], ["claude-native"])
        self.assertFalse(self.state["providers"][0]["available"])
        self.assertFalse(self.state["environment_capability"]["available"])
        self.assertEqual(self.state["environments"], [])
        self.assertFalse((self.root / "state/environments").exists())

    async def test_native_rejects_all_vm_endpoints_before_provisioning_or_lookup(self):
        for method, route, payload in [("post", "/api/environments", {"source_id": "demo", "name": "fixture"}),
                                       ("post", "/api/environments/env-fixture/start", {}),
                                       ("get", "/api/environments/env-fixture", None),
                                       ("get", "/api/environments/env-fixture/file", None)]:
            with self.subTest(route=route):
                response = await self.client.request(method, route, json=payload, headers=self.headers)
                self.assertEqual(response.status, 400)
                self.assertIn("disabled", (await response.json())["error"])


class WorkbenchInterpreterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = Path(__file__).resolve().parents[1]
        (self.root / "lib").mkdir()
        (self.root / "lib/execution_backend.py").write_bytes((self.repo / "lib/execution_backend.py").read_bytes())
        (self.root / ".state").mkdir()
        self.policy = self.root / ".state/installation.json"
        self.policy.write_text(json.dumps({"schema_version": 1, "backend": "claude-native", "auth": "subscription"}))
        self.fake_fcc = self.root / "fcc-python"
        self.fake_fcc.write_text("#!/bin/sh\nexit 98\n")
        self.fake_fcc.chmod(0o700)

    def select(self, extra=None):
        env = {key: value for key, value in os.environ.items() if key not in {"HARNESS_PYTHON", "FCC_PYTHON"}}
        env.update({"FCC_PYTHON": str(self.fake_fcc), "HOME": str(self.root)})
        env.update(extra or {})
        return subprocess.run(["/bin/bash", "-c", 'set -euo pipefail; workbench_root="$1"; source "$2"; printf "%s" "$workbench_python"',
                               "fixture", str(self.root), str(self.repo / "workbench/python-runtime.sh")],
                              env=env, capture_output=True, text=True, timeout=5)

    def test_native_never_selects_fcc_interpreter(self):
        result = self.select()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(result.stdout, str(self.fake_fcc))
        self.assertTrue(Path(result.stdout).is_file())

    def test_legacy_keeps_fcc_interpreter_without_policy(self):
        self.policy.unlink()
        result = self.select()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, str(self.fake_fcc))

    def test_explicit_python_then_local_venv_have_precedence(self):
        venv = self.root / ".venv/bin/python"
        venv.parent.mkdir(parents=True)
        venv.symlink_to(sys.executable)
        self.assertEqual(self.select().stdout, str(venv))
        self.assertEqual(self.select({"HARNESS_PYTHON": sys.executable}).stdout, sys.executable)

    def test_malformed_policy_never_falls_back_to_fcc(self):
        self.policy.write_text("not-json")
        result = self.select()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid installation policy", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_explicit_legacy_fcc_python_precedes_local_venv(self):
        self.policy.unlink()
        venv = self.root / ".venv/bin/python"
        venv.parent.mkdir(parents=True)
        venv.symlink_to(sys.executable)
        result = self.select()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, str(self.fake_fcc))
