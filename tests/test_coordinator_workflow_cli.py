"""Host CLI boundaries and recovery across separate parent processes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/coordinator-workflow"


class WorkflowCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.state = self.root / "pool"
        self.spec = self.root / "spec.json"
        self.payload = {"task": "Inspect and repair the synthetic fixture",
                        "workdir": str(self.workspace), "acceptance_criteria": "Verify the fixture",
                        "checks": [{"id": "fixture", "argv": [sys.executable, "-c", "pass"]}]}
        self.spec.write_text(json.dumps(self.payload))

    def cli(self, *args, expected=0, environment=None):
        result = subprocess.run([sys.executable, str(CLI), "--state-dir", str(self.state), *args],
                                capture_output=True, text=True, timeout=10,
                                env=environment or os.environ.copy())
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def initialize(self):
        self.cli("init", "--allow-root", str(self.workspace))

    def test_separate_processes_reopen_idempotent_checkpoint_and_cancel_without_launch(self):
        self.initialize()
        first = json.loads(self.cli("create", "--spec", str(self.spec), "--key", "one").stdout)
        identity = first["workflow_id"]
        duplicate = json.loads(self.cli("create", "--spec", str(self.spec), "--key", "one").stdout)
        self.assertEqual(duplicate["workflow_id"], identity)
        self.assertTrue(duplicate["deduplicated"])
        observed = json.loads(self.cli("status", identity).stdout)
        self.assertEqual(observed["phase"], "start")
        self.assertNotIn(self.payload["task"], json.dumps(observed))
        self.cli("cancel", identity)
        final = json.loads(self.cli("run", identity, expected=2).stdout)
        self.assertEqual(final["state"], "cancelled")
        self.assertFalse(final["independently_accepted"])
        self.assertFalse((self.state / "jobs").exists())

    def test_host_policy_mismatch_does_not_replace_saved_configuration(self):
        self.initialize()
        self.cli("init", "--allow-root", str(self.workspace), "--max-running", "3", expected=2)
        original = json.loads(self.cli("init", "--allow-root", str(self.workspace)).stdout)
        self.assertEqual(original["max_running"], 2)

    def test_worker_environment_cannot_create_host_state(self):
        for marker in ("HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"):
            with self.subTest(marker=marker):
                result = self.cli("init", "--allow-root", str(self.workspace), expected=2,
                                  environment={**os.environ, marker: "fixture"})
                self.assertIn("Delegated workers cannot", result.stderr)
                self.assertFalse(self.state.exists())

    def test_duplicate_keys_symlink_and_oversized_manifests_are_not_saved(self):
        self.initialize()
        for content in ('{"task":"one","task":"two"}', '"' + "x" * 65536 + '"'):
            self.spec.write_text(content)
            self.cli("create", "--spec", str(self.spec), "--key", "invalid", expected=2)
        real = self.root / "real.json"
        real.write_text(json.dumps(self.payload))
        self.spec.unlink()
        self.spec.symlink_to(real)
        self.cli("create", "--spec", str(self.spec), "--key", "invalid", expected=2)
        self.assertEqual(json.loads(self.cli("list").stdout)["workflows"], [])

    def test_invalid_driver_wait_is_rejected_before_state_creation(self):
        for value in ("nan", "inf", "0", "86401"):
            self.cli("run", "workflow-" + "a" * 32, "--wait-timeout", value, expected=2)
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
