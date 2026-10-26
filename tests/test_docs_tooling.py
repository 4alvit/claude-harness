"""Checks for documentation link failures and non-destructive wiki exports."""
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("harness_docs", Path(__file__).resolve().parents[1] / "scripts/docs.py")
docs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(docs)


class DocumentationTests(unittest.TestCase):
    def fixture(self, root, *, checkout=True):
        if checkout:
            subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "docs/i18n").mkdir(parents=True)
        (root / "README.md").write_text("[English](README.md)\n## Start\n", encoding="utf-8")
        (root / "docs/i18n/languages.json").write_text(json.dumps({"languages": [
            {"code": "en", "readme": "README.md", "guides": []}]}), encoding="utf-8")

    def test_archive_finds_source_docs_without_git_or_parent_checkout_discovery(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            subprocess.run(["git", "init", "-q", str(parent)], check=True)
            root = parent / "source-archive"
            root.mkdir()
            self.fixture(root, checkout=False)
            for name in ("docs/nested/Guide.md", "browser/README.md", "mobile/README.extra.md",
                         "browser/notes.md", ".hidden.md", ".private/README.md",
                         "docs/.drafts/Guide.md", "node_modules/pkg/README.md",
                         "browser/vendor/README.md", "runtime/README.md",
                         "output/README.md", "dist/README.md"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# Fixture\n", encoding="utf-8")
            outside = parent / "outside"
            outside.mkdir()
            (outside / "README.md").write_text("[bad](missing.md)\n", encoding="utf-8")
            (root / "docs/linked").symlink_to(outside, target_is_directory=True)
            (root / "linked.md").symlink_to(outside / "README.md")
            with mock.patch.object(docs.subprocess, "run", side_effect=AssertionError("Git not needed")):
                found = {path.relative_to(root).as_posix() for path in docs.documents(root)}
                self.assertEqual(found, {
                    "README.md", "docs/nested/Guide.md", "browser/README.md", "mobile/README.extra.md",
                })
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.assertEqual(docs.check(root), 0)

    def test_checkout_uses_tracked_readmes_and_excludes_symlinks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            (root / "browser").mkdir()
            for name in ("README.md", "README.untracked.md"):
                (root / "browser" / name).write_text("# Browser\n", encoding="utf-8")
            (root / "browser/README.link.md").symlink_to(root / "README.md")
            subprocess.run(["git", "-C", str(root), "add", "browser/README.md",
                            "browser/README.link.md"], check=True)
            self.assertEqual({path.relative_to(root).as_posix() for path in docs.documents(root)},
                             {"README.md", "browser/README.md"})

    def test_missing_git_and_broken_checkout_never_fall_back_to_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            with mock.patch.object(docs.subprocess, "run", side_effect=FileNotFoundError("git")):
                with self.assertRaises(FileNotFoundError):
                    docs.documents(root)
        for marker in ("directory", "worktree", "symlink"):
            with self.subTest(marker=marker), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.fixture(root, checkout=False)
                if marker == "directory":
                    (root / ".git").mkdir()
                elif marker == "worktree":
                    (root / ".git").write_text("gitdir: missing-git-directory\n", encoding="utf-8")
                else:
                    (root / ".git").symlink_to(root / "missing-git-directory", target_is_directory=True)
                with self.assertRaises(subprocess.CalledProcessError):
                    docs.documents(root)

    def test_archive_cli_checks_without_git_on_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root, checkout=False)
            (root / "scripts").mkdir()
            script = root / "scripts/docs.py"
            script.write_bytes(Path(docs.__file__).read_bytes())
            result = subprocess.run([sys.executable, str(script), "check"], cwd=root,
                                    env=dict(os.environ, PATH=""), capture_output=True, text=True,
                                    timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Checked 1 Markdown files; 0 issue(s).", result.stdout)

    def test_cli_reports_git_failure_without_traceback_or_archive_fallback(self):
        failure = subprocess.CalledProcessError(128, ["git", "ls-files"])
        with mock.patch.object(docs, "check", side_effect=failure), \
                redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(docs.main(["check"]), 2)
        self.assertIn("Documentation command failed:", errors.getvalue())
        self.assertNotIn("Traceback", errors.getvalue())

    def test_checks_real_links_but_not_command_examples(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            (root / "docs/Guide.md").write_text(
                "[start](../README.md#start)\n`[example](missing.md)`\n"
                "```markdown\n[example](missing.md)\n```\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(docs.check(root), 0)
            (root / "docs/Guide.md").write_text("[bad](../README.md#missing)\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(docs.check(root), 1)
            self.assertIn("missing heading", errors.getvalue())

    def test_translation_manifest_detects_unlinked_language(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            (root / "README.ru.md").write_text("[English](README.md)\n## Начало\n", encoding="utf-8")
            manifest = root / "docs/i18n/languages.json"
            data = json.loads(manifest.read_text())
            data["languages"].append({"code": "ru", "readme": "README.ru.md", "guides": []})
            manifest.write_text(json.dumps(data), encoding="utf-8")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(docs.check(root), 1)
            self.assertIn("missing language link", errors.getvalue())

    def test_example_headings_are_not_real_anchors(self):
        self.assertEqual(docs.anchors("# Real\n```markdown\n# Fake\n```\n# Real\n"), {"real", "real-1"})

    def test_export_rewrites_navigation_and_preserves_existing_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "docs/wiki").mkdir(parents=True)
            (root / "docs/wiki/Home.md").write_text(
                "[Page.md](Page.md) [manual](../Guide.md#setup)\n"
                "![diagram](../assets/example.png) [source](../assets/example.png)\n"
                "```markdown\n[example](Page.md)\n```\n`[inline](Page.md)`\n", encoding="utf-8")
            (root / "docs/wiki/Page.md").write_text("# Page\n", encoding="utf-8")
            output = root / "export"
            with redirect_stdout(io.StringIO()):
                docs.export_wiki(output, "a" * 40, root)
            content = (output / "Home.md").read_text()
            self.assertIn(docs.REPOSITORY + "/wiki/Page", content)
            self.assertIn("[Page.md](https://", content)
            self.assertIn("```markdown\n[example](Page.md)\n```", content)
            self.assertIn("`[inline](Page.md)`", content)
            self.assertIn("/blob/" + "a" * 40 + "/docs/Guide.md#setup", content)
            self.assertIn("/docs/assets/example.png?raw=true)", content)
            self.assertIn("/docs/assets/example.png)", content)
            self.assertFalse(json.loads((output / "export-manifest.json").read_text())["published"])
            with self.assertRaisesRegex(ValueError, "empty directory"):
                docs.export_wiki(output, "main", root)
            self.assertEqual((output / "Home.md").read_text(), content)

    def test_generated_diagrams_are_deterministic_and_accessible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            with redirect_stdout(io.StringIO()):
                docs.render(root)
            first = {p.name: p.read_bytes() for p in (root / "docs/assets").glob("*.svg")}
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                docs.render(root)
                self.assertEqual(docs.check(root), 0)
            self.assertEqual(first, {p.name: p.read_bytes() for p in (root / "docs/assets").glob("*.svg")})
            diagram = root / "docs/assets/architecture.svg"
            diagram.write_text(diagram.read_text().replace("</svg>", "<script>alert(1)</script></svg>"))
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(docs.check(root), 1)
            self.assertIn("active SVG content", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
