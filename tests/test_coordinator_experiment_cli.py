"""Real CLI/process boundaries; no worker or model is launched."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/coordinator-experiment"


class ExperimentCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("GIT_") and key not in
                    {"HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"}}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q")
        (self.repo / "value.py").write_text("VALUE = 1\n")
        self.git("add", "value.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic fixture")
        self.pool = self.root / "pool"
        self.spec = self.root / "experiment.json"
        self.payload = {
            "workflow": {
                "task": "Read value.py and correct VALUE to 2.",
                "workdir": str(self.repo),
                "acceptance_criteria": "VALUE is 2, with independent review.",
                "max_jobs": 2, "max_rounds": 1, "total_timeout": 60,
                "checks": [{"id": "value", "argv":
                            [sys.executable, "-c", "import value; assert value.VALUE == 2"]}],
            },
            "variants": [{"id": "inspect-first", "instructions": "Read before editing."}],
            "repetitions": 1, "max_jobs": 4, "total_timeout": 120,
        }
        self.spec.write_text(json.dumps(self.payload))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       env=self.env, stderr=subprocess.DEVNULL, text=True).strip()

    def call(self, *args, expected=0, environment=None, cli=CLI):
        result = subprocess.run([sys.executable, str(cli), "--state-dir", str(self.pool), *args],
                                env=environment or self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def initialize(self):
        self.call("init", "--allow-root", str(self.repo), "--backend", "claude-native",
                  "--auth", "subscription", cli=ROOT / "bin/coordinator-workflow")

    def create(self):
        return json.loads(self.call("create", "--spec", str(self.spec), "--key", "comparison").stdout)

    def test_separate_processes_preserve_policy_without_starting_a_worker(self):
        self.initialize()
        first = self.create()
        identifier = first["experiment_id"]
        repeated = self.create()
        self.assertEqual(repeated["experiment_id"], identifier)
        self.assertTrue(repeated["deduplicated"])
        observed = json.loads(self.call("status", identifier).stdout)
        self.assertEqual(observed["jobs_reserved"], 0)
        self.assertFalse(observed["independently_accepted"])
        self.assertNotIn(self.payload["workflow"]["task"], json.dumps(observed))
        listed = json.loads(self.call("list").stdout)["experiments"]
        self.assertEqual(listed[0]["experiment_id"], identifier)
        cancelled = json.loads(self.call("cancel", identifier).stdout)
        self.assertEqual(cancelled["state"], "cancelled")
        ended = json.loads(self.call("run", identifier, expected=2).stdout)
        self.assertEqual(ended["state"], "cancelled")
        self.assertFalse((self.pool / "jobs").exists())

    def test_policy_change_cannot_reuse_existing_key(self):
        self.initialize()
        identifier = self.create()["experiment_id"]
        self.payload["workflow"]["acceptance_criteria"] = "A different goal"
        self.spec.write_text(json.dumps(self.payload))
        self.call("create", "--spec", str(self.spec), "--key", "comparison", expected=2)
        self.assertEqual(json.loads(self.call("status", identifier).stdout)["jobs_reserved"], 0)

    def test_invalid_driver_bounds_do_not_open_or_create_state(self):
        for value in ("nan", "inf", "0", "-1", "86401"):
            with self.subTest(value=value):
                self.call("run", "experiment-" + "a" * 32,
                          "--wait-timeout", value, expected=2)
        self.assertFalse(self.pool.exists())

    def test_workers_cannot_create_host_experiments(self):
        for marker in ("HARNESS_RUN_DIR", "CLAUDE_HARNESS_CURRENT_RUN_ID"):
            with self.subTest(marker=marker):
                result = self.call("create", "--spec", str(self.spec), "--key", "blocked",
                                   environment={**self.env, marker: "synthetic-worker"}, expected=2)
                self.assertIn("Delegated workers cannot", result.stderr)
                self.assertFalse(self.pool.exists())

    def test_ambiguous_linked_oversized_and_fifo_specs_fail_without_dispatch(self):
        self.initialize()
        for text in ('{"workflow":{},"workflow":{}}', '"not an object"', '"' + "x" * 131072 + '"'):
            with self.subTest(text=text[:30]):
                self.spec.write_text(text)
                self.call("create", "--spec", str(self.spec), "--key", "bad", expected=2)
        self.spec.unlink()
        real = self.root / "real.json"
        real.write_text(json.dumps(self.payload))
        self.spec.symlink_to(real)
        self.call("create", "--spec", str(self.spec), "--key", "link", expected=2)
        self.spec.unlink()
        os.mkfifo(self.spec)
        self.call("create", "--spec", str(self.spec), "--key", "pipe", expected=2)
        self.assertEqual(json.loads(self.call("list").stdout)["experiments"], [])
        self.assertFalse((self.pool / "jobs").exists())

    def test_selection_before_trials_cannot_claim_success(self):
        self.initialize()
        identifier = self.create()["experiment_id"]
        self.call("select", identifier, "--decision", "select_variant",
                  "--variant", "inspect-first", "--rationale", "Unverified claim", expected=2)
        self.assertFalse(json.loads(self.call("status", identifier).stdout)["independently_accepted"])


if __name__ == "__main__":
    unittest.main()
