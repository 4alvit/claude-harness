import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ci/install-browser-system-deps.sh"
WORKFLOW = ROOT / ".github/workflows/tests.yml"


def job_section(workflow, name):
    start = workflow.index(f"  {name}:\n") + len(f"  {name}:\n")
    rest = workflow[start:]
    following = re.search(r"(?m)^  [a-z0-9_-]+:\s*$", rest)
    return rest if following is None else rest[:following.start()]


class WiringTests(unittest.TestCase):
    def test_both_browser_jobs_and_the_fixture_job_install_runtime_libraries(self):
        workflow = WORKFLOW.read_text()
        for name in ("browser-compatibility", "workbench-browser"):
            section = job_section(workflow, name)
            self.assertIn(
                "scripts/ci/install-browser-system-deps.sh '${CI_BROWSER_CHANNEL:-$CI_BROWSER_ENGINE}'",
                section,
                f"{name} must install browser libraries before launching a self-hosted browser",
            )
        fixtures = job_section(workflow, "fixtures")
        self.assertIn("bash ../scripts/ci/install-browser-system-deps.sh chromium", fixtures)
        self.assertLess(
            fixtures.index("install-browser-system-deps.sh chromium"),
            fixtures.index("playwright install chromium --only-shell"),
            "fixtures must install libraries before the browser",
        )


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.marker = self.root / "calls.log"
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "CALL_MARKER": str(self.marker),
        }

    def fake(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -eu\n" + body + "\n")
        path.chmod(0o755)
        return path

    def module(self):
        directory = self.root / "toolchain/node_modules/playwright"
        directory.mkdir(parents=True)
        (directory / "cli.js").write_text("")
        return directory

    def run_script(self, browser, **env):
        return subprocess.run(
            ["bash", str(SCRIPT), browser],
            cwd=self.root,
            env={**self.env, **env},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_hosted_and_non_linux_workers_leave_provisioning_to_the_workflow(self):
        self.fake("node", 'printf "node %s\\n" "$*" >> "$CALL_MARKER"')
        self.fake("npm", 'printf "npm %s\\n" "$*" >> "$CALL_MARKER"')
        for platform, environment in (("Linux", "github-hosted"), ("Darwin", "self-hosted")):
            result = self.run_script("chromium", RUNNER_OS=platform, RUNNER_ENVIRONMENT=environment)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.marker.exists(), "provisioned workers must not install packages again")

    def test_self_hosted_linux_installs_the_requested_browser_libraries(self):
        self.fake("sudo", "exit 0")
        self.fake("node", 'printf "node %s\\n" "$*" >> "$CALL_MARKER"')
        result = self.run_script(
            "firefox", RUNNER_OS="Linux", RUNNER_ENVIRONMENT="self-hosted", CI_PLAYWRIGHT_MODULE=str(self.module()),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker.read_text().splitlines(), [f"node {self.root}/toolchain/node_modules/playwright/cli.js install-deps firefox"])

    def test_missing_module_is_installed_from_the_locked_toolchain(self):
        self.fake("sudo", "exit 0")
        self.fake("node", 'printf "node %s\\n" "$*" >> "$CALL_MARKER"')
        toolchain = self.root / "tools/browser"
        toolchain.mkdir(parents=True)
        (toolchain / "package.json").write_text("{}\n")
        self.fake(
            "npm",
            f'printf "npm %s\\n" "$*" >> "$CALL_MARKER"\n'
            f'mkdir -p "{toolchain}/node_modules/playwright"\n'
            f': > "{toolchain}/node_modules/playwright/cli.js"',
        )
        result = self.run_script(
            "chromium", RUNNER_OS="Linux", RUNNER_ENVIRONMENT="self-hosted", CI_BROWSER_TOOLCHAIN=str(toolchain),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.marker.read_text().splitlines()
        self.assertTrue(calls[0].startswith("npm ci --prefix "))
        self.assertEqual(calls[1], f"node {toolchain}/node_modules/playwright/cli.js install-deps chromium")

    def test_missing_passwordless_sudo_fails_before_a_browser_launch(self):
        self.fake("sudo", "exit 1")
        self.fake("node", "exit 0")
        result = self.run_script(
            "chromium", RUNNER_OS="Linux", RUNNER_ENVIRONMENT="self-hosted", CI_PLAYWRIGHT_MODULE=str(self.module()),
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("passwordless sudo", result.stderr)

    def test_unresolvable_module_fails_loudly(self):
        result = self.run_script("chromium", RUNNER_OS="Linux", RUNNER_ENVIRONMENT="self-hosted")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No locked Playwright module", result.stderr)

    def test_rejects_an_unsupported_browser_name(self):
        result = self.run_script("../escape", RUNNER_OS="Linux", RUNNER_ENVIRONMENT="self-hosted")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Unsupported browser name", result.stderr)


if __name__ == "__main__":
    unittest.main()
