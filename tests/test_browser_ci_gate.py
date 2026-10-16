"""Execute the actual CI gate against incomplete and unsuccessful job results."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BrowserCIGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        gate = workflow.split("  ci-gate:\n", 1)[1]
        cls.needs = re.search(r"needs: \[([^\]]+)\]", gate).group(1).split(", ")
        cls.script = textwrap.dedent(gate.split("python3 - <<'PYTHON'\n", 1)[1].split("          PYTHON", 1)[0])

    def execute(self, results):
        return subprocess.run(
            [sys.executable, "-c", self.script], capture_output=True, text=True,
            env={**os.environ, "CHECK_RESULTS": json.dumps(results)}, timeout=5,
        )

    def test_both_browser_jobs_are_required_and_success_passes(self):
        self.assertIn("browser-compatibility", self.needs)
        self.assertIn("workbench-browser", self.needs)
        result = self.execute({job: {"result": "success"} for job in self.needs})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_failed_skipped_cancelled_or_missing_job_blocks(self):
        for job in self.needs:
            for state in ("failure", "skipped", "cancelled", None):
                with self.subTest(job=job, state=state):
                    results = {name: {"result": "success"} for name in self.needs}
                    if state is None:
                        del results[job]
                    else:
                        results[job]["result"] = state
                    self.assertNotEqual(self.execute(results).returncode, 0)


if __name__ == "__main__":
    unittest.main()
