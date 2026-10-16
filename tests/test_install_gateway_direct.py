"""Terminal installation flow with real shell/Python and isolated fake tools."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InstallGatewayDirectTests(unittest.TestCase):
    def run_script(self, argument=None, failure=None):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for directory in ("scripts", "lib", "bin", "tools"):
                (root / directory).mkdir()
            script = root / "scripts/install-gateway-direct.sh"
            shutil.copyfile(ROOT / "scripts/install-gateway-direct.sh", script)
            shutil.copyfile(ROOT / "lib/gateway_pilot.py", root / "lib/gateway_pilot.py")
            (root / "bin/gateway-pilot").write_text(
                "import json, pathlib, sys\n"
                f"root = pathlib.Path({str(root)!r})\n"
                "with (root / 'calls').open('a') as stream: stream.write(sys.argv[1] + '\\n')\n"
                f"failed = sys.argv[1] == {failure!r}\n"
                f"if {failure!r} == 'receipt' and sys.argv[1] == 'check':\n"
                "    next((root / '.state/gateway-pilot/terminal-runs').glob('run-*')).joinpath('result.json').mkdir()\n"
                f"if {failure!r} == 'exit-code' and sys.argv[1] == 'check':\n"
                "    next((root / '.state/gateway-pilot/terminal-runs').glob('run-*')).joinpath('exit-code').mkdir()\n"
                "print(json.dumps({'accepted': not failed}))\n"
                "raise SystemExit(2 if failed else 0)\n"
            )
            for name, body in {
                "node": "print('v24.1.0')\n",
                "git": "pass\n",
                "npm": (
                    "import json, os, pathlib\n"
                    "pathlib.Path('npm-observed.json').write_text(json.dumps({\n"
                    " 'proxy': os.environ.get('HTTPS_PROXY'),\n"
                    " 'no_proxy': os.environ.get('NO_PROXY'),\n"
                    " 'registry': os.environ.get('npm_config_registry'),\n"
                    " 'configuration': pathlib.Path(os.environ['npm_config_userconfig']).read_text()}))\n"
                    f"print({'incorrect-version' if failure == 'npm' else '2.0.4'!r})\n"
                ),
            }.items():
                path = root / "tools" / name
                path.write_text(f"#!{sys.executable}\n{body}")
                path.chmod(0o700)
            environment = {**os.environ, "HARNESS_PYTHON": sys.executable,
                "PATH": str(root / "tools") + os.pathsep + os.environ.get("PATH", ""),
                "HTTPS_PROXY": "http://must-not-use.invalid:3128"}
            result = subprocess.run(["bash", str(script), *([argument] if argument else [])],
                env=environment, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=30)
            runs = list((root / ".state/gateway-pilot/terminal-runs").glob("run-*"))
            evidence = {}
            if runs:
                if (runs[0] / "result.json").is_file():
                    evidence = json.loads((runs[0] / "result.json").read_text())
                if (runs[0] / "exit-code").is_file():
                    evidence["exit_file"] = int((runs[0] / "exit-code").read_text())
                if (runs[0] / "npm-observed.json").exists():
                    evidence["npm"] = json.loads((runs[0] / "npm-observed.json").read_text())
            calls = (root / "calls").read_text().splitlines() if (root / "calls").exists() else []
            return result, evidence, calls

    def test_default_install_and_check_uses_direct_registry_and_retains_evidence(self):
        result, evidence, calls = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(calls, ["install", "check"])
        self.assertTrue(evidence["synthetic_checks_passed"])
        self.assertFalse(evidence["live_model_accepted"])
        self.assertIsNone(evidence["npm"]["proxy"])
        self.assertEqual(evidence["npm"]["no_proxy"], "*")
        self.assertEqual(evidence["npm"]["registry"], "https://registry.npmjs.org")
        self.assertIn("proxy=null", evidence["npm"]["configuration"])
        self.assertNotIn("registry.a.org", evidence["npm"]["configuration"])

    def test_check_only_does_not_reinstall_or_contact_npm(self):
        result, evidence, calls = self.run_script("--check-only")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(calls, ["check"])
        self.assertNotIn("npm", evidence)
        self.assertTrue(evidence["synthetic_checks_passed"])

    def test_install_only_does_not_claim_synthetic_acceptance(self):
        result, evidence, calls = self.run_script("--install-only")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(calls, ["install"])
        self.assertFalse(evidence["synthetic_checks_passed"])

    def test_failed_stage_is_retained_and_later_stages_do_not_run(self):
        for failure, stage, calls in (("npm", "npm_preflight", []),
                                      ("install", "install", ["install"]),
                                      ("check", "synthetic_check", ["install", "check"])):
            with self.subTest(failure=failure):
                result, evidence, observed = self.run_script(failure=failure)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(evidence["exit_file"], 2)
                self.assertEqual(evidence["last_stage"], stage)
                self.assertFalse(evidence["synthetic_checks_passed"])
                self.assertEqual(observed, calls)
                if failure == "check":
                    self.assertIn('"accepted": false', result.stdout)

    def test_receipt_failure_cannot_report_success(self):
        result, evidence, calls = self.run_script(failure="receipt")
        self.assertEqual(calls, ["install", "check"])
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(evidence["exit_file"], 2)
        self.assertNotIn("synthetic_checks_passed", evidence)
        self.assertIn("Cannot preserve", result.stdout)
        self.assertIn("has NOT been accepted", result.stdout)
        self.assertNotIn("Synthetic checks passed.", result.stdout)

    def test_exit_code_evidence_failure_invalidates_receipt(self):
        result, evidence, calls = self.run_script(failure="exit-code")
        self.assertEqual(calls, ["install", "check"])
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(evidence["exit_code"], 2)
        self.assertFalse(evidence["synthetic_checks_passed"])
        self.assertNotIn("Synthetic checks passed.", result.stdout)

    def test_unknown_option_has_no_installation_side_effect(self):
        result, evidence, calls = self.run_script("--unknown")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(calls, [])
        self.assertEqual(evidence, {})


if __name__ == "__main__":
    unittest.main()
