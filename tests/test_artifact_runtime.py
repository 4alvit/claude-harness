"""Reviewed dependency gates use synthetic metadata, never package installation."""
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from artifacts import artifacts_mcp as target

ROOT = Path(__file__).resolve().parents[1]
OLD = {"Pillow": "12.3.0", "pypdf": "6.10.0"}
PDF_MINIMUM = target.DEPENDENCY_MINIMUMS["pypdf"]


class ArtifactRuntimeTests(unittest.TestCase):
    def versions(self, values):
        return mock.patch.object(target.importlib.metadata, "version", side_effect=values.__getitem__)

    def test_reviewed_minima_match_exact_source_test_pins(self):
        pins = (ROOT / "requirements-test.txt").read_text().splitlines()
        for package, version in target.DEPENDENCY_MINIMUMS.items():
            self.assertIn(f"{package}=={version}", pins)

    def test_only_stable_release_and_postrelease_metadata_is_accepted(self):
        for version in ("13.0", "13.0.0", "13.0.0.post1", "14.1.2"):
            with self.subTest(version=version), self.versions({"Pillow": version, "pypdf": PDF_MINIMUM}):
                self.assertTrue(all(v["meets_minimum"] for v in target.dependency_versions().values()))
        for version in ("12.3.0", "13.0.0rc1", "13.0.0.dev1", "13.0.0+local", "1!13.0.0", "13.0.0 ", "secret-value", "9" * 100):
            with self.subTest(version=version), self.versions({"Pillow": version, "pypdf": PDF_MINIMUM}):
                result = target.dependency_versions()["Pillow"]
                self.assertFalse(result["meets_minimum"])
                if version != "12.3.0":
                    self.assertIsNone(result["version"])
                    self.assertNotIn(version, json.dumps(result))

    def test_pdf_security_floor_rejects_previous_and_unqualified_releases(self):
        # 6.x is in GHSA-59jv-x5x2-gg4c's affected range; 7.0.x-7.3.x are below
        # this adapter's reviewed 7.4.0 baseline. No old parser is executed.
        for version in ("6.21.4", "6.99.0", "7.0.0", "7.0.1", "7.1.0rc1", "7.1.0+local",
                        "7.1.0", "7.1.0.post1", "7.2.0", "7.3.1", "7.3.1.post1"):
            with self.subTest(version=version), self.versions({"Pillow": "13.0.0", "pypdf": version}), \
                    mock.patch.object(target, "roots") as roots, \
                    mock.patch.object(target.subprocess, "Popen") as spawn:
                with self.assertRaises(target.ArtifactError) as raised:
                    target.execute("artifact_inspect", {"path": "/must-not-read.pdf"})
                self.assertEqual(raised.exception.code, "ARTIFACT_RUNTIME_INCOMPATIBLE")
                roots.assert_not_called()
                spawn.assert_not_called()
        for version in ("7.4.0", "7.4.0.post1", "7.5.0"):
            with self.subTest(version=version), self.versions({"Pillow": "13.0.0", "pypdf": version}):
                self.assertTrue(target.dependency_versions()["pypdf"]["meets_minimum"])

    def test_missing_or_unreadable_metadata_fails_without_echoing_errors(self):
        for error in (importlib.metadata.PackageNotFoundError("private-value"), ValueError("private-value")):
            with self.subTest(error=type(error).__name__), mock.patch.object(target.importlib.metadata, "version", side_effect=error):
                result = target.dependency_versions()
                self.assertFalse(any(v["meets_minimum"] for v in result.values()))
                self.assertNotIn("private-value", json.dumps(result))

    def test_module_presence_does_not_make_old_versions_compatible(self):
        with self.versions(OLD), mock.patch.object(target.importlib.util, "find_spec", return_value=object()), \
                mock.patch.object(target, "PDFTOPPM", Path(sys.executable)), \
                mock.patch.object(target, "FONT_PATHS", (Path(__file__),)):
            result = target.check()
        self.assertTrue(all(result["modules"].values()))
        self.assertFalse(result["compatible"])
        self.assertTrue(result["stdlib_diagram_available"])
        self.assertEqual(result["dependency_versions"]["Pillow"]["status"], "outdated")

    def test_execute_and_server_refuse_before_reading_roots_or_spawning(self):
        args = {"path": "/unread/document.pdf"}
        with self.versions(OLD), mock.patch.object(target, "roots") as roots, \
                mock.patch.object(target, "inspect") as inspect, \
                mock.patch.object(target.subprocess, "Popen") as spawn:
            with self.assertRaises(target.ArtifactError) as raised:
                target.execute("artifact_inspect", args)
            self.assertEqual(raised.exception.code, "ARTIFACT_RUNTIME_INCOMPATIBLE")
            result = target.tool_result("artifact_inspect", args)
            self.assertEqual(json.loads(result["content"][0]["text"])["code"], "ARTIFACT_RUNTIME_INCOMPATIBLE")
        roots.assert_not_called()
        inspect.assert_not_called()
        spawn.assert_not_called()

    def test_worker_rechecks_runtime_before_document_processing(self):
        with self.versions(OLD), mock.patch.object(target, "roots") as roots, \
                mock.patch.object(target.resource, "setrlimit"), mock.patch.object(target.signal, "signal"):
            result = target.worker({"name": "artifact_inspect", "arguments": {"path": "/unread.pdf"}})
        self.assertEqual(json.loads(result["content"][0]["text"])["code"], "ARTIFACT_RUNTIME_INCOMPATIBLE")
        roots.assert_not_called()

    def test_svg_creation_uses_no_optional_dependency_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            with mock.patch.dict(os.environ, {"CLAUDE_HARNESS_WORKDIR": str(folder), "CLAUDE_HARNESS_ARTIFACT_DIR": str(folder)}), \
                    mock.patch.object(target.importlib.metadata, "version", side_effect=AssertionError("SVG must not query optional packages")):
                result = target.execute("artifact_diagram", {"filename": "diagram.svg", "title": "Fixture", "nodes": [{"id": "a", "label": "A"}], "edges": []})
            self.assertFalse(result["isError"])
            self.assertTrue((folder / "diagram.svg").is_file())

    def test_public_cli_worker_and_protocol_use_selected_runtime_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for package, version in OLD.items():
                info = folder / f"{package}-{version}.dist-info"
                info.mkdir()
                (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {package}\nVersion: {version}\n")
            env = dict(os.environ, PYTHONPATH=str(folder) + os.pathsep + os.environ.get("PYTHONPATH", ""))
            env.pop("CLAUDE_HARNESS_WORKDIR", None)
            env.pop("CLAUDE_HARNESS_ARTIFACT_DIR", None)
            command = [sys.executable, str(ROOT / "artifacts/artifacts_mcp.py")]
            args = {"path": "/must-not-read.pdf"}
            for options, payload, code in ((["call", "artifact_inspect", "--arguments", json.dumps(args)], None, 2),
                                           (["--worker"], json.dumps({"name": "artifact_inspect", "arguments": args}), 0)):
                result = subprocess.run([*command, *options], input=payload, capture_output=True, text=True, env=env, timeout=5)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(json.loads(result.stdout)["content"][0]["text"])["code"], "ARTIFACT_RUNTIME_INCOMPATIBLE")
            messages = [dict(jsonrpc="2.0", id=1, method="initialize"), dict(jsonrpc="2.0", id=2, method="tools/list")]
            result = subprocess.run([*command, "mcp"], input="".join(json.dumps(m) + "\n" for m in messages),
                                    capture_output=True, text=True, env=env, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual({item["name"] for item in responses[1]["result"]["tools"]}, set(target.CATALOG))


if __name__ == "__main__":
    unittest.main()
