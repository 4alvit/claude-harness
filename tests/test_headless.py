"""Offline scope checks plus opt-in real Chromium fixture acceptance."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_TAIL_BYTES = 16 * 1024


def output_tail(output):
    """TimeoutExpired.output is bytes even with subprocess text=True."""
    if output is None:
        return "(no child output captured)"
    if isinstance(output, str):
        output = output.encode("utf-8", errors="replace")
    decoded = output[-OUTPUT_TAIL_BYTES:].decode("utf-8", errors="replace")
    # Replacement characters can expand malformed bytes. Bound the rendered tail
    # too, discarding only a partial UTF-8 code point at its leading boundary.
    return decoded.encode("utf-8")[-OUTPUT_TAIL_BYTES:].decode("utf-8", errors="ignore")


@unittest.skipUnless(shutil.which("node"), "Node.js is required for headless adapter checks")
class HeadlessAdapterTests(unittest.TestCase):
    def test_adapter_scope_and_optional_live_fixture(self):
        try:
            result = subprocess.run(
                [shutil.which("node"), "--test",
                 str(ROOT / "headless/test_headless.mjs"),
                 str(ROOT / "headless/test_fixture_lifecycle.mjs")],
                cwd=ROOT, env=os.environ.copy(), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, timeout=120,
            )
        except subprocess.TimeoutExpired as error:
            self.fail("Headless test process exceeded 120 seconds. Child output tail:\n"
                      + output_tail(error.output))
        self.assertEqual(result.returncode, 0, output_tail(result.stdout))


if __name__ == "__main__":
    unittest.main()
