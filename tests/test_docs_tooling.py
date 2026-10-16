"""Checks for documentation link failures and non-destructive wiki exports."""
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("harness_docs", Path(__file__).resolve().parents[1] / "scripts/docs.py")
docs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(docs)


class DocumentationTests(unittest.TestCase):
    def fixture(self, root):
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "docs/i18n").mkdir(parents=True)
        (root / "README.md").write_text("[English](README.md)\n## Start\n", encoding="utf-8")
        (root / "docs/i18n/languages.json").write_text(json.dumps({"languages": [
            {"code": "en", "readme": "README.md", "guides": []}]}), encoding="utf-8")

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
