"""Native-only coordinator policy and dispatch, without FCC or model requests."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_jobs as jobs
from coordinator_operations import build_registry
from coordinator_workflows import WorkflowStore
from test_coordinator_jobs import FAKE_RUNNER


class NativeCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.harness = self.root / "harness"
        (self.harness / ".state").mkdir(parents=True)
        self.policy = self.harness / ".state/installation.json"
        self.policy.write_text(json.dumps({"schema_version": 1, "backend": "claude-native", "auth": "subscription"}))
        self.work = self.root / "workspace"
        self.work.mkdir()
        self.runner = self.harness / "runner.py"
        self.runner.write_text(FAKE_RUNNER)
        self.state = self.root / "pool"
        self.store = self.open()

    def open(self, **kwargs):
        return jobs.Store(self.state, harness_root=self.harness, allowed_roots=[self.work],
                          runner_command=[sys.executable, str(self.runner)], **kwargs)

    def tearDown(self):
        for row in self.store.list():
            self.store.cancel(row["job_id"])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.store.tick()
            rows = self.store.list()
            if all(r["state"] in jobs.TERMINAL for r in rows) and all(
                    not jobs._lease_held(self.store._directory(r["job_id"]) / "worker.lock") for r in rows):
                break
            time.sleep(.03)
        self.temporary.cleanup()

    def finish(self, job_id):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            self.store.tick()
            value = self.store.result(job_id)
            if value["state"] in jobs.TERMINAL:
                return value
            time.sleep(.03)
        self.fail("Native fixture did not finish")

    def test_native_dispatch_and_reopen_do_not_select_an_fcc_model(self):
        with mock.patch("model_policy.select_model", side_effect=AssertionError("FCC path reached")):
            job = self.store.submit(task="Read fixture", workdir=self.work, idempotency_key="native")
            result = self.finish(job["job_id"])
            self.assertEqual(result["state"], "completed", result)
            self.assertEqual(result["provenance"]["backend"], "claude-native")
            self.assertEqual(result["provenance"]["auth"], "subscription")
            self.assertEqual(result["provenance"]["selected_model"], "sonnet")
            self.assertFalse(result["independently_accepted"])
        # Reopening the persisted pool keeps policy even if installation defaults change.
        self.policy.write_text(json.dumps({"schema_version": 1, "backend": "fcc", "auth": "subscription"}))
        reopened = jobs.Store.reopen(self.state)
        self.assertEqual(reopened.execution, {"backend": "claude-native", "auth": "subscription"})
        duplicate = reopened.submit(task="Read fixture", workdir=self.work, idempotency_key="native")
        self.assertTrue(duplicate["deduplicated"])
        self.assertEqual(len((self.harness / "launches").read_text().splitlines()), 1)

    def test_other_backend_or_auth_cannot_join_native_pool(self):
        before = (self.state / "jobs.sqlite3").read_bytes()
        for arguments in ({"backend": "fcc"}, {"backend": "claude-native", "auth": "api"}):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(ValueError, "startup policy"):
                self.open(**arguments)
        self.assertEqual(before, (self.state / "jobs.sqlite3").read_bytes())

    def test_discovery_returns_native_models_and_only_supported_profiles(self):
        registry = build_registry(self.store)
        summary = registry.execute("coordinator.capabilities", {})
        self.assertEqual(summary["execution"]["backend"], "claude-native")
        self.assertNotIn("research", summary["profiles"])
        self.assertNotIn("full", summary["profiles"])
        models = registry.execute("coordinator.capabilities", {"topic": "models"})
        self.assertEqual(set(models["models"]), {"sonnet", "opus", "haiku"})
        profile = registry.execute("coordinator.capabilities", {"topic": "profile", "profile": "reverse"})
        self.assertEqual(profile["exact_tool_requirements"]["native_cli_mode"], "standard")
        with self.assertRaises(ValueError):
            registry.execute("coordinator.capabilities", {"topic": "profile", "profile": "research"})
        recipes = registry.execute("coordinator.capabilities", {"topic": "recipes", "query": "public-research"})
        self.assertEqual(recipes["recipes"], [])
        self.assertIsNone(recipes["next_offset"])
        names, offset = [], 0
        while True:
            page = registry.execute("coordinator.capabilities", {"topic": "recipes", "limit": 2, "offset": offset})
            names.extend(item["name"] for item in page["recipes"])
            offset = page["next_offset"]
            if offset is None:
                break
        self.assertNotIn("public-research", names)
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("reverse-javascript", names)

    def test_fcc_model_and_profile_rejected_before_dispatch(self):
        for fields in ({"model": "north"}, {"model": "open_router/cohere/north-mini-code:free"},
                       {"profile": "research", "only_tools": ["mcp__web__web_search"]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.store.submit(task="Inspect", workdir=self.work, idempotency_key="bad", **fields)
        self.assertEqual(self.store.list(), [])
        self.assertFalse((self.harness / "launches").exists())

    def test_workflows_default_to_native_models_and_preserve_explicit_selection(self):
        workflows = WorkflowStore(self.store)
        spec = {"task": "Fix", "workdir": str(self.work), "acceptance_criteria": "Checks pass",
                "checks": [{"id": "check", "argv": [sys.executable, "-c", "pass"],
                            "mode": "execute", "required": True}]}
        value = workflows._spec(spec)
        self.assertEqual((value["implement_model"], value["review_model"]), ("sonnet", "sonnet"))
        self.assertEqual(workflows._spec({**spec, "review_model": "opus"})["review_model"], "opus")
        with self.assertRaises(ValueError):
            workflows._spec({**spec, "review_model": "nemotron"})

    def test_native_client_configuration_pins_only_python_and_harness(self):
        result = subprocess.run([sys.executable, str(ROOT / "bin/coordinator-config"),
                                 "--client", "claude", "--backend", "claude-native",
                                 "--auth", "subscription", "--allow-root", str(self.work)],
                                text=True, capture_output=True, check=True)
        entry = json.loads(result.stdout)["mcpServers"]["fcc-harness"]
        self.assertEqual(entry["command"], sys.executable)
        self.assertEqual(entry["args"][-4:], ["--backend", "claude-native", "--auth", "subscription"])
        self.assertEqual(entry["args"][0], str(ROOT / "bin/harness-mcp"))


if __name__ == "__main__":
    unittest.main()
