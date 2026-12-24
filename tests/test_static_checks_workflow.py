"""Pinned static-check workflows and generated-documentation gates."""
from __future__ import annotations

from pathlib import Path
import re
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/static-checks.yml"
TESTS_WORKFLOW = ROOT / ".github/workflows/tests.yml"
PIN = re.compile(r"uses:\s*(\S+)@([0-9a-f]{40})(?:\s+#\s*v\S+)?\s*$")


class StaticChecksWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_actions_are_pinned_to_commits_with_version_comments(self):
        uses = [line.strip() for line in self.workflow.splitlines() if "uses:" in line]
        self.assertGreaterEqual(len(uses), 4)
        for line in uses:
            match = PIN.fullmatch(line)
            self.assertIsNotNone(match, f"unpinned or uncommented action: {line}")
            self.assertTrue(match[1].startswith(("actions/", "step-security/",
                                                "DavidAnson/")), match[1])
        self.assertIn("step-security/harden-runner@46b06cea07f9e64621fdf066ba77ac6915163d43",
                      self.workflow)
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
                      self.workflow)
        self.assertIn("DavidAnson/markdownlint-cli2-action@"
                      "3ce8f712b5d8f31acd8e201be6d97e3d2bb23eb7 # v25.1.0",
                      self.workflow)

    def test_workflow_is_read_only_separate_and_not_pull_request_target(self):
        self.assertIn("name: Static checks", self.workflow)
        self.assertIn("permissions:\n  contents: read\n", self.workflow)
        self.assertNotIn("pull_request_target", self.workflow)
        self.assertNotIn("ci-gate", self.workflow)
        self.assertIn("group: static-checks-${{ github.workflow }}-${{ github.event_name }}-${{ github.ref }}",
                      self.workflow)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
                      self.workflow)
        jobs = re.findall(r"(?m)^  ([a-z0-9-]+):\s*$", self.workflow.split("jobs:\n", 1)[1])
        self.assertEqual(jobs, ["python-syntax", "shellcheck", "secrets", "markdown"])

    def test_every_downloaded_binary_is_checksum_verified(self):
        for url, checksum in (
            ("https://github.com/astral-sh/ruff/releases/download/0.17.8/"
             "ruff-x86_64-unknown-linux-musl.tar.gz",
             "fdd7fac9ac7658db5c045c6683438e08e3f524f9bad68ed7e898b96e3915b96e"),
            ("https://github.com/koalaman/shellcheck/releases/download/v0.12.0/"
             "shellcheck-v0.12.0.linux.x86_64.tar.xz",
             "28827970d4166f58329182a0593f506ea54b40e34f18414ff43392baff9dc754"),
            ("https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/"
             "gitleaks_8.30.1_linux_x64.tar.gz",
             "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"),
        ):
            self.assertIn(url, self.workflow)
            self.assertIn(checksum, self.workflow)
        self.assertEqual(self.workflow.count("sha256sum --check --strict"), 3)
        self.assertIn("--proto '=https' --proto-redir '=https'", self.workflow)
        self.assertNotIn("pip install", self.workflow)
        self.assertNotIn("releases/latest", self.workflow)
        self.assertNotIn("/latest/", self.workflow)

    def test_ruff_shellcheck_and_gitleaks_configs(self):
        ruff = tomllib.loads(
            (ROOT / ".github/static-checks/ruff.toml").read_text(encoding="utf-8"))
        self.assertEqual(ruff["lint"]["select"], ["E9", "F63", "F7", "F82"])
        self.assertEqual(ruff["target-version"], "py311")
        shell_step = self.workflow.split("  shellcheck:\n", 1)[1].split("\n  secrets:\n", 1)[0]
        self.assertIn("git ls-files -z '*.sh' '*.bash'", shell_step)
        self.assertIn("grep -zv '^workbench/python-runtime.sh$'", shell_step)
        self.assertIn("xargs -0", shell_step)
        gitleaks = tomllib.loads((ROOT / ".gitleaks.toml").read_text(encoding="utf-8"))
        self.assertTrue(gitleaks["extend"]["useDefault"])
        paths = gitleaks["allowlists"][0]["paths"]
        for expected in ("lib/recurring_review_alerts", "provenance", "EVIDENCE_AND_DELIVERY",
                         "browser/extension/manifest", "tests/"):
            self.assertTrue(any(expected in pattern for pattern in paths),
                            f"missing gitleaks allowlist entry for {expected}")
        self.assertIn("gitleaks\" dir --config .gitleaks.toml", self.workflow)

    def test_markdownlint_config_and_globs_cover_maintained_docs_only(self):
        config = (ROOT / ".github/static-checks/markdownlint-cli2.jsonc").read_text(
            encoding="utf-8")
        for rule in ("MD013", "MD012", "MD041", "MD038", "MD033", "MD018", "MD046",
                     "MD034", "MD032"):
            self.assertIn(f"\"{rule}\": false", config)
        markdown = self.workflow.split("  markdown:\n", 1)[1]
        self.assertIn("config: .github/static-checks/markdownlint-cli2.jsonc", markdown)
        for glob in ("docs/**/*.md", "!docs/releases/**", "!AGENTS.md", "agent/**/*.md",
                     "workbench/**/*.md", "!**/node_modules/**"):
            self.assertIn(glob, markdown)
        self.assertNotIn("docs/wiki/**/*.md", markdown)

    def test_docs_check_job_runs_golden_render_checks(self):
        workflow = TESTS_WORKFLOW.read_text(encoding="utf-8")
        docs_step = workflow.split("  docs-check:\n", 1)[1].split("  native-core:\n", 1)[0]
        self.assertIn("run: python3 scripts/docs.py check", docs_step)
        self.assertIn("python3 scripts/docs.py render --check", docs_step)
        self.assertIn("python3 scripts/render-provider-candidates.py --check", docs_step)
        self.assertNotIn("    if:", docs_step.split("  native-core:\n", 1)[0])
        self.assertEqual(workflow.count("required-paths: '[\"docs/PROJECT_ONBOARDING.md\"]'"), 1)
        self.assertEqual(workflow.count("force-full: true"), 2)


if __name__ == "__main__":
    unittest.main()
