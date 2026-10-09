"""Offline scope checks plus opt-in real Chromium fixture acceptance."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node.js is required for headless adapter checks")
class HeadlessAdapterTests(unittest.TestCase):
    def test_adapter_scope_and_optional_live_fixture(self):
        result = subprocess.run(
            [shutil.which("node"), "--test", str(ROOT / "headless/test_headless.mjs")],
            cwd=ROOT, env=os.environ.copy(), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stdout[-16000:])


if __name__ == "__main__":
    unittest.main()
