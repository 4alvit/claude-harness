from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BrowserExtensionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js required for mock Chrome API tests")
    def test_chrome_api_contract(self):
        result = subprocess.run([shutil.which("node"), str(ROOT / "browser/test_extension.mjs")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passed", result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js required for DOM contract tests")
    def test_dom_action_contracts(self):
        result = subprocess.run([shutil.which("node"), str(ROOT / "browser/test_dom_actions.mjs")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
