"""The pilot actually detects the seeded bug and uses external host checks."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StrategyFixtureTests(unittest.TestCase):
    def test_exhaustive_host_check_rejects_baseline_and_accepts_corrected_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "cohort"
            prepare = runpy.run_path(str(ROOT / "evals/strategies/prepare.py"))["prepare"]
            receipt = prepare(output)
            repo = Path(receipt["repository"])
            spec = json.loads(Path(receipt["spec"]).read_text())
            check = spec["workflow"]["checks"][0]["argv"]
            self.assertFalse(Path(check[-1]).is_relative_to(repo))
            bad = subprocess.run(check, cwd=repo, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("AssertionError", bad.stderr)
            path = repo / "tariff.py"
            path.write_text(path.read_text().replace(
                "return start <= hour < end",
                "return (start <= hour < end) if start <= end else (hour >= start or hour < end)"))
            good = subprocess.run(check, cwd=repo, capture_output=True, text=True, timeout=10)
            self.assertEqual(good.returncode, 0, good.stderr)
            self.assertIn("13,824", good.stdout)
            self.assertEqual(receipt["model_calls"], 0)
            self.assertEqual(receipt["reserved_worker_jobs"], 8)
            self.assertEqual(receipt["workflow_trials"], 4)
            self.assertEqual(spec["workflow"]["base_commit"], receipt["base_commit"])
            with self.assertRaises(FileExistsError):
                prepare(output)
            self.assertIn("if start <= end", path.read_text())

    def test_invalid_budget_or_model_does_not_create_a_cohort(self):
        prepare = runpy.run_path(str(ROOT / "evals/strategies/prepare.py"))["prepare"]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "invalid"
            for value in (0, 4, True):
                with self.subTest(repetitions=value), self.assertRaises(ValueError):
                    prepare(output, repetitions=value)
                self.assertFalse(output.exists())
            with self.assertRaises(ValueError):
                prepare(output, model="unreviewed-model")
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
