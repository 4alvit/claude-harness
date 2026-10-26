"""Execute the actual CI gate against incomplete and unsuccessful job results."""
import json
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BrowserCIGateTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for browser reporter fixtures")
    def test_browser_reporter_requires_a_complete_dynamic_runner_plan(self):
        result = subprocess.run(
            [shutil.which("node"), "--test", str(ROOT / "workbench/ui/tests/compatibility-reporter.test.mjs")],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @classmethod
    def setUpClass(cls):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        gate = workflow.split("  ci-gate:\n", 1)[1]
        cls.needs = re.search(r"needs: \[([^\]]+)\]", gate).group(1).split(", ")
        cls.script = textwrap.dedent(gate.split("python3 - <<'PYTHON'\n", 1)[1].split("          PYTHON", 1)[0])

    def execute(self, results):
        return subprocess.run(
            [sys.executable, "-c", self.script], capture_output=True, text=True,
            env={**os.environ, "CHECK_RESULTS": json.dumps(results), "CI_HOSTED_RUNNERS_ENABLED": "false"}, timeout=5,
        )

    def passing_results(self):
        results = {job: {"result": "success"} for job in self.needs}
        for name in ("browser-compatibility", "workbench-browser"):
            results[name]["outputs"] = {"browser-coverage": json.dumps({
                "schema": 1, "status": "selected-targets-passed", "hostedRunnersEnabled": False,
                "platformScope": "linux", "selectedTargetIds": ["chromium-linux"],
                "skippedTargets": [{"id": "webkit-macos", "os": "macos-15", "reason": "hosted-runners-disabled"}],
            })}
        return results

    def test_both_browser_jobs_are_required_and_success_passes(self):
        self.assertIn("browser-compatibility", self.needs)
        self.assertIn("workbench-browser", self.needs)
        result = self.execute(self.passing_results())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipped: webkit-macos", result.stdout)

    def test_every_failed_skipped_cancelled_or_missing_job_blocks(self):
        for job in self.needs:
            for state in ("failure", "skipped", "cancelled", None):
                with self.subTest(job=job, state=state):
                    results = self.passing_results()
                    if state is None:
                        del results[job]
                    else:
                        results[job]["result"] = state
                    self.assertNotEqual(self.execute(results).returncode, 0)

    def test_missing_or_mismatched_coverage_cannot_pass_as_reduced_acceptance(self):
        for name in ("browser-compatibility", "workbench-browser"):
            for replacement in ("", "{}", '{"schema":1,"status":"documentation-only"}'):
                results = self.passing_results()
                results[name]["outputs"]["browser-coverage"] = replacement
                self.assertNotEqual(self.execute(results).returncode, 0)
            for changes in ({"selectedTargetIds": []}, {"hostedRunnersEnabled": True}, {"platformScope": "all"}):
                results = self.passing_results()
                receipt = json.loads(results[name]["outputs"]["browser-coverage"])
                results[name]["outputs"]["browser-coverage"] = json.dumps(receipt | changes)
                self.assertNotEqual(self.execute(results).returncode, 0)

    def test_explicit_documentation_only_receipt_is_not_browser_acceptance(self):
        results = self.passing_results()
        receipt = {"schema": 1, "status": "documentation-only", "selectedTargetIds": [], "skippedTargets": []}
        for name in ("browser-compatibility", "workbench-browser"):
            results[name]["outputs"]["browser-coverage"] = json.dumps(receipt)
            result = self.execute(results)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"{name}: documentation-only; browser scenarios were not exercised.", result.stdout)
            self.assertNotIn(f"{name}: 0 selected targets passed.", result.stdout)

    def test_documentation_only_cannot_mix_in_browser_results_or_missing_fields(self):
        receipt = {"schema": 1, "status": "documentation-only", "selectedTargetIds": [], "skippedTargets": []}
        variants = [receipt | {"selectedTargetIds": ["chromium-linux"]},
                    receipt | {"skippedTargets": [{"id": "webkit-macos"}]},
                    receipt | {"hostedRunnersEnabled": False},
                    {key: value for key, value in receipt.items() if key != "skippedTargets"}]
        for name in ("browser-compatibility", "workbench-browser"):
            for malformed in variants:
                results = self.passing_results()
                results[name]["outputs"]["browser-coverage"] = json.dumps(malformed)
                self.assertNotEqual(self.execute(results).returncode, 0)

    def test_local_browser_workflows_match_their_source_lock(self):
        lock = json.loads((ROOT / ".github/ci-toolkit-workflows.lock.json").read_text())
        self.assertEqual(lock["schema"], 1)
        callers = lock["calls"][".github/workflows/tests.yml"]
        self.assertEqual(set(callers), {"browser-compatibility", "workbench-browser"})
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        for source in callers.values():
            match = re.fullmatch(
                r"victron-venus/venus-os-ci-toolkit/\.github/workflows/([\w-]+)\.yml@([0-9a-f]{40})", source,
            )
            self.assertIsNotNone(match, "Browser workflow source must be immutable")
            name, revision = match.groups()
            relative = f".github/workflows/toolkit-{name}-{revision}.yml"
            self.assertIn(relative, lock["files"])
            self.assertIn(f"uses: ./{relative}", workflow)
        for relative, metadata in lock["files"].items():
            self.assertEqual(
                hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), metadata["sha256"],
                f"Regenerate the edited workflow instead of changing it manually: {relative}",
            )


if __name__ == "__main__":
    unittest.main()
