"""Container publication workflow stays pinned and credential-free."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/images.yml"

REQUIRED_PINS = {
    "python-base": re.compile(r"python:3\.14\.10-slim@sha256:[0-9a-f]{64}\Z"),
    "node-version": re.compile(r"24\.[0-9]+\.[0-9]+\Z"),
    "node-sha": re.compile(r"[0-9a-f]{64}\Z"),
    "kubectl-version": re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z"),
    "kubectl-sha": re.compile(r"[0-9a-f]{64}\Z"),
    "gh-version": re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z"),
    "gh-sha": re.compile(r"[0-9a-f]{64}\Z"),
    "claude-sha": re.compile(r"[0-9a-f]{128}\Z"),
}


def workflow_env(text):
    env_block = text.split("\nenv:\n", 1)[1].split("\njobs:\n", 1)[0]
    values = {}
    for line in env_block.splitlines():
        match = re.fullmatch(r"  ([A-Z0-9_]+):\s*(\S+)", line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def job_block(text, name):
    block = text.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"\n  [a-z0-9_-]+:\n", block, maxsplit=1)[0]


class ImagePublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = WORKFLOW.read_text()

    def test_publishes_only_from_main_or_manual_dispatch(self):
        trigger = self.workflow.split("\non:\n", 1)[1].split("\npermissions:\n", 1)[0]
        self.assertIn("  push:\n    branches: [main]\n", trigger)
        self.assertIn("  workflow_dispatch:\n", trigger)
        self.assertNotIn("pull_request", trigger)
        self.assertIn("\npermissions:\n  contents: read\n\n", self.workflow)
        for job in ("pr-repair", "workbench"):
            self.assertIn(
                "    permissions:\n      contents: read\n      packages: write\n",
                job_block(self.workflow, job),
                job,
            )

    def test_action_references_are_pinned_to_commits(self):
        uses = re.findall(r"uses: (\S+)", self.workflow)
        self.assertTrue(uses)
        for reference in uses:
            self.assertTrue(reference.startswith("./") is False)
            name, version = reference.split("@", 1)
            self.assertRegex(version, r"^[0-9a-f]{40}$", name)

    def test_build_pins_are_exact_for_linux_amd64(self):
        env = workflow_env(self.workflow)
        self.assertRegex(env["PYTHON_BASE"], REQUIRED_PINS["python-base"])
        self.assertEqual(env["NODE_ARCH"], "x64")
        self.assertEqual(env["CLAUDE_ARCH"], "x64")
        self.assertEqual(env["GH_ARCH"], "amd64")
        for key, pattern in (("NODE_VERSION", "node-version"), ("NODE_SHA256", "node-sha"),
                             ("KUBECTL_VERSION", "kubectl-version"), ("KUBECTL_SHA256", "kubectl-sha"),
                             ("GH_VERSION", "gh-version"), ("GH_SHA256", "gh-sha")):
            self.assertRegex(env[key], REQUIRED_PINS[pattern], key)
        for key in ("PR_REPAIR_CLAUDE_PACKAGE_SHA512", "WORKBENCH_CLAUDE_PACKAGE_SHA512"):
            self.assertRegex(env[key], REQUIRED_PINS["claude-sha"], key)

    def test_no_secret_or_credential_is_a_build_input(self):
        self.assertNotIn("secrets.", self.workflow)
        self.assertNotIn("password: ${{ secrets", self.workflow)
        self.assertEqual(self.workflow.count("password: ${{ github.token }}"), 2)
        self.assertEqual(self.workflow.count("persist-credentials: false"), 2)
        build_args = re.findall(r"(?ms)^          build-args: \|\n(.*?)(?=^          labels:)", self.workflow)
        self.assertEqual(len(build_args), 2)
        for block in build_args:
            for line in block.splitlines():
                self.assertNotRegex(line, r"(?i)token|secret|password|credential|oauth|key")
                self.assertRegex(line.strip(), r"^[A-Z0-9_]+=\$\{\{ env\.[A-Z0-9_]+ \}\}$")
        for dockerfile in ("containers/pr-repair/Dockerfile", "containers/workbench/Dockerfile"):
            text = (ROOT / dockerfile).read_text()
            for forbidden in ("OAUTH_TOKEN", "API_KEY", "client_secret", "credentials.json",
                              ".fcc/.env", "COPY .env", "COPY .git"):
                self.assertNotIn(forbidden, text, dockerfile)
        for ignore in ("containers/pr-repair/Dockerfile.dockerignore",
                       "containers/workbench/Dockerfile.dockerignore"):
            text = (ROOT / ignore).read_text()
            self.assertTrue(text.startswith("**\n"), ignore)
            self.assertIn("**/.env", text, ignore)
            self.assertIn("**/credentials*", text, ignore)

    def test_both_images_build_for_amd64_and_push_to_public_ghcr(self):
        for job, image, dockerfile, args in (
            ("pr-repair", "harness-pr-repair", "containers/pr-repair/Dockerfile",
             ("PYTHON_BASE", "CLAUDE_ARCH", "CLAUDE_PACKAGE_SHA512", "NODE_VERSION",
              "NODE_ARCH", "NODE_SHA256", "GH_VERSION", "GH_ARCH", "GH_SHA256")),
            ("workbench", "harness-workbench", "containers/workbench/Dockerfile",
             ("PYTHON_BASE", "NODE_VERSION", "NODE_ARCH", "NODE_SHA256", "CLAUDE_ARCH",
              "CLAUDE_PACKAGE_SHA512", "KUBECTL_VERSION", "KUBECTL_SHA256")),
        ):
            with self.subTest(job=job):
                block = job_block(self.workflow, job)
                self.assertIn(f"file: {dockerfile}", block)
                self.assertIn("platforms: linux/amd64", block)
                self.assertIn("push: true", block)
                self.assertIn(f"ghcr.io/4alvit/{image}:main", block)
                self.assertIn(f"ghcr.io/4alvit/{image}:sha-${{{{ github.sha }}}}", block)
                self.assertIn(f"ghcr.io/4alvit/{image}@${{{{ steps.build.outputs.digest }}}}", block)
                build_args = block.split("          build-args: |\n", 1)[1].split("\n          labels:", 1)[0]
                names = [line.strip().split("=", 1)[0] for line in build_args.splitlines() if line.strip()]
                self.assertEqual(names, list(args))


if __name__ == "__main__":
    unittest.main()
