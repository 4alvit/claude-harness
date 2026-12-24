"""Checks for the stdlib unittest timing wrapper and its runner integration."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts/run-unittest-timed.py"


class TimedUnittestTests(unittest.TestCase):
    def run_wrapper(self, suite, arguments=("discover", "-s", "tests", "-p", "test_*.py"),
                    **extra_env):
        directory = suite
        env = {key: value for key, value in os.environ.items()
               if key not in {"CI", "GITHUB_ACTIONS", "HARNESS_TEST_TIMING_JSON"}}
        env.update(extra_env)
        if arguments and arguments[0] == "discover":
            return subprocess.run(
                [sys.executable, str(WRAPPER), *arguments],
                cwd=directory, env=env, capture_output=True, text=True, timeout=30)
        return subprocess.run(
            [sys.executable, str(WRAPPER), *arguments],
            cwd=directory, env=env, capture_output=True, text=True, timeout=30)

    def make_suite(self, root, body):
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_fixture.py").write_text(
            "import unittest\n\n"
            "class FixtureTests(unittest.TestCase):\n"
            + body,
            encoding="utf-8",
        )
        return tests

    def test_discovery_runs_normally_and_writes_timing_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_suite(root, (
                "    def test_pass(self):\n"
                "        self.assertEqual(1 + 1, 2)\n"
                "    @unittest.skip('synthetic')\n"
                "    def test_skip(self):\n"
                "        pass\n"
            ))
            report = root / "reports" / "timing.json"
            result = self.run_wrapper(
                root, HARNESS_TEST_TIMING_JSON=str(report))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Ran 2 tests", result.stderr)
            self.assertIn("Timing: 2 tests in ", result.stderr)
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(
                {row["test"]: row["outcome"] for row in payload["tests"]},
                {"test_fixture.FixtureTests.test_pass": "success",
                 "test_fixture.FixtureTests.test_skip": "skipped"},
            )
            self.assertTrue(all(row["seconds"] >= 0 for row in payload["tests"]))
            self.assertGreaterEqual(payload["total_seconds"], 0)

    def test_failures_keep_exit_status_and_report_outcome(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_suite(root, (
                "    def test_fail(self):\n"
                "        self.fail('synthetic failure')\n"
            ))
            report = root / "timing.json"
            result = self.run_wrapper(
                root, HARNESS_TEST_TIMING_JSON=str(report))
            self.assertEqual(result.returncode, 1)
            self.assertIn("FAILED", result.stderr)
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["tests"][0]["outcome"], "failure")
            self.assertEqual(payload["tests"][0]["test"],
                             "test_fixture.FixtureTests.test_fail")

    def test_current_directory_modules_remain_importable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = root / "fixture_package"
            package.mkdir()
            (package / "__init__.py").write_text("VALUE = 42\n", encoding="utf-8")
            tests = self.make_suite(root, (
                "    def test_package_import(self):\n"
                "        import fixture_package\n"
                "        self.assertEqual(fixture_package.VALUE, 42)\n"
            ))
            self.assertEqual(tests, root / "tests")
            result = self.run_wrapper(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Ran 1 test", result.stderr)

    def test_missing_discovery_directory_remains_unittest_error(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_suite(root, (
                "    def test_pass(self):\n"
                "        pass\n"
            ))
            result = self.run_wrapper(
                root, arguments=("discover", "-s", "missing", "-p", "test_*.py"))
            self.assertEqual(result.returncode, 1)
            self.assertIn("Start directory is not importable", result.stderr)

    def test_suite_runners_use_wrapper_and_keep_discovery_contract(self):
        test_sh = (ROOT / "scripts/test.sh").read_text(encoding="utf-8")
        self.assertIn("scripts/run-unittest-timed.py", test_sh)
        self.assertRegex(test_sh, r"discover -s tests -p 'test_\*\.py'")
        native = (ROOT / "scripts/test-native.sh").read_text(encoding="utf-8")
        self.assertIn("scripts/run-unittest-timed.py", native)
        self.assertIn("test_toolkit_pin", native.split())


if __name__ == "__main__":
    unittest.main()
