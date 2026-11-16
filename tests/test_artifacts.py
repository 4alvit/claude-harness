"""Artifact tests use the bundled runtime through the public launcher."""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "artifacts" / "artifacts-mcp"
RUNTIME = Path(os.environ.get("HARNESS_ARTIFACT_PYTHON") or Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3")
spec = importlib.util.spec_from_file_location("harness_artifacts_test", ROOT / "artifacts" / "artifacts_mcp.py")
MODULE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MODULE)
NAMES = {"artifact_inspect", "artifact_create", "artifact_sheet_read", "artifact_render_pdf", "artifact_office_convert", "artifact_diagram"}
MARKER = "HARNESS-ARTIFACTS-2026"
DOCUMENT = {"title": "Harness Artifact Check", "sections": [{"heading": "Verification", "paragraphs": ["Harness artifact marker: " + MARKER]}]}


class ArtifactLauncherTests(unittest.TestCase):
    def test_explicit_interpreter_works_from_unrelated_directory_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix="artifact launcher ") as temporary:
            interpreter = Path(temporary) / "chosen python"
            interpreter.symlink_to(sys.executable)
            env = dict(os.environ, HARNESS_ARTIFACT_PYTHON=str(interpreter))
            result = subprocess.run([str(LAUNCHER), "check"], cwd=temporary,
                                    env=env, capture_output=True, text=True, timeout=10)
            check = json.loads(result.stdout)
            self.assertEqual(result.returncode, 0 if check["compatible"] else 2, result.stderr)
            self.assertEqual(Path(check["python"]).resolve(),
                             Path(sys.executable).resolve())

    def test_missing_explicit_interpreter_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as temporary:
            env = dict(os.environ, HARNESS_ARTIFACT_PYTHON=str(Path(temporary) / "missing"))
            result = subprocess.run([str(LAUNCHER), "check"], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("HARNESS_ARTIFACT_PYTHON", result.stderr)


@unittest.skipUnless(RUNTIME.is_file() and os.access(RUNTIME, os.X_OK), "Artifact Python is unavailable")
class ArtifactIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name).resolve()
        self.work = self.base / "work"
        self.out = self.base / "artifacts"
        self.work.mkdir()
        self.out.mkdir()
        self.env = dict(os.environ, CLAUDE_HARNESS_WORKDIR=str(self.work), CLAUDE_HARNESS_ARTIFACT_DIR=str(self.out))

    def tearDown(self):
        self.temporary.cleanup()

    def call(self, name, arguments, success=True, env=None):
        result = subprocess.run([str(LAUNCHER), "call", name, "--arguments", json.dumps(arguments)], env=env or self.env, capture_output=True, text=True, timeout=55)
        self.assertIn(result.returncode, (0, 2), result.stderr)
        reply = json.loads(result.stdout)
        self.assertEqual(not reply["isError"], success, reply)
        self.assertEqual(result.returncode, 0 if success else 2)
        return json.loads(reply["content"][0]["text"]), reply

    def create(self, extension, spec=None, name=None):
        specs = {"pdf": DOCUMENT, "docx": DOCUMENT, "xlsx": {"sheets": [{"name": "Checks", "rows": [["Item", "Value"], ["Marker", MARKER], ["Count", 37]]}]}, "pptx": {"slides": [{"title": "Harness Artifact Check", "bullets": [MARKER, "Count: 37"]}]}}
        result, _ = self.call("artifact_create", {"format": extension, "filename": name or "check." + extension, "spec": spec or specs[extension]})
        return Path(result["path"])

    def test_check_and_protocol_need_no_roots(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("CLAUDE_HARNESS_")}
        result = subprocess.run([str(LAUNCHER), "check"], env=env, capture_output=True, text=True, timeout=10)
        check = json.loads(result.stdout)
        self.assertTrue(check["compatible"], check)
        self.assertEqual(set(check["tool_names"]), NAMES)
        requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize"}, {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        result = subprocess.run([str(LAUNCHER)], env=env, input="bad-json\n" + "\n".join(map(json.dumps, requests)) + "\n", capture_output=True, text=True, timeout=10)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(replies), 3)
        self.assertIn("error", replies[0])
        self.assertEqual(replies[1]["result"]["serverInfo"]["name"], "claude-harness-artifacts")
        self.assertEqual({item["name"] for item in replies[2]["result"]["tools"]}, NAMES)
        error, _ = self.call("artifact_inspect", {"path": "missing.pdf"}, False, env)
        self.assertEqual(error["code"], "MISSING_ROOTS")

    def test_create_and_inspect_all_formats(self):
        for extension in ("pdf", "docx", "xlsx", "pptx"):
            with self.subTest(extension=extension):
                path = self.create(extension)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                result, _ = self.call("artifact_inspect", {"path": str(path)})
                self.assertEqual(result["path"], str(path))
                self.assertEqual(result["format"], extension)
                self.assertIn(MARKER, result["text"])
                self.assertTrue(result["untrusted_content"])
                short, _ = self.call("artifact_inspect", {"path": str(path), "max_chars": 13})
                self.assertEqual(len(short["text"]), 13)
                self.assertTrue(short["truncated"])
                if extension != "pdf":
                    with zipfile.ZipFile(path) as archive:
                        self.assertIn("[Content_Types].xml", archive.namelist())

    def test_literal_formula_and_empty_cell_coordinates(self):
        path = self.create("xlsx", {"sheets": [{"name": "Measurements", "rows": [["Item", "Value"], ["Input A", 120], ["Input B", 80], ["Literal formula", "=SUM(B2:B3)"]]}]})
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("xl/worksheets/sheet1.xml")
            self.assertNotIn(b"<f>", xml)
            self.assertIn(b"=SUM(B2:B3)", xml)
        result, _ = self.call("artifact_sheet_read", {"path": str(path), "sheet": "Measurements", "range": "A1:C5"})
        cells = {cell["coordinate"]: cell for cell in result["cells"]}
        self.assertEqual(cells["B4"], {"coordinate": "B4", "kind": "value", "value": "=SUM(B2:B3)"})
        self.assertEqual(cells["C5"]["value"], None)
        self.assertEqual(cells["B2"]["value"] + cells["B3"]["value"], 200)
        self.assertFalse(result["recalculated"])

    def test_saved_formula_cache_is_distinct_and_never_recalculated(self):
        path = self.work / "formula.xlsx"
        script = "from openpyxl import Workbook; import sys; w=Workbook(); s=w.active; s['A1']='=120+80'; s['A2']='=1+1'; w.save(sys.argv[1])"
        subprocess.run([str(RUNTIME), "-c", script, str(path)], check=True, capture_output=True, timeout=10)
        with zipfile.ZipFile(path) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        parts["xl/worksheets/sheet1.xml"] = parts["xl/worksheets/sheet1.xml"].replace(b"<f>120+80</f><v></v>", b"<f>120+80</f><v>999</v>")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        result, _ = self.call("artifact_sheet_read", {"path": "formula.xlsx", "range": "A1:A2"})
        self.assertEqual(result["cells"][0], {"coordinate": "A1", "kind": "formula", "formula": "=120+80", "cached_value": 999, "cached_value_available": True})
        self.assertFalse(result["cells"][1]["cached_value_available"])
        self.assertIsNone(result["cells"][1]["cached_value"])
        self.assertFalse(result["recalculated"])

    def test_unicode_pdf_roundtrip_and_real_png(self):
        # Unicode fixture is deliberately not documentation prose.
        message = "\u041f\u0440\u0438\u0432\u0435\u0442, \u043c\u0438\u0440 — café"
        path = self.create("pdf", {"title": "Unicode", "sections": [{"paragraphs": [message]}]})
        result, _ = self.call("artifact_inspect", {"path": str(path)})
        self.assertIn(message, result["text"])
        rendered, reply = self.call("artifact_render_pdf", {"path": str(path), "page": 1, "dpi": 72, "filename": "page.png"})
        data = base64.b64decode(reply["content"][1]["data"], validate=True)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", data[16:24]), (rendered["width"], rendered["height"]))
        self.assertEqual(Path(rendered["path"]).read_bytes(), data)
        self.assertEqual(hashlib.sha256(data).hexdigest(), rendered["sha256"])
        self.assertEqual(rendered["page"], 1)
        self.assertEqual(stat.S_IMODE(Path(rendered["path"]).stat().st_mode), 0o600)
        error, _ = self.call("artifact_render_pdf", {"path": str(path), "page": 2}, False)
        self.assertEqual(error["code"], "INVALID_PAGE")
        error, _ = self.call("artifact_render_pdf", {"path": str(path), "page": 1, "filename": "page.png"}, False)
        self.assertEqual(error["code"], "OUTPUT_EXISTS")

    def test_pdf_table_and_escaped_text_roundtrip(self):
        paragraph = "Literal <tag> & café"
        document = {"title": "Table compatibility", "sections": [{
            "paragraphs": [paragraph],
            "table": {"headers": ["Item", "Value"], "rows": [["Tariff", "37.50"], ["Unicode", "café"]]},
        }]}
        path = self.create("pdf", document)
        result, _ = self.call("artifact_inspect", {"path": str(path)})
        self.assertEqual(result["page_count"], 1)
        for text in (paragraph, "Item", "Value", "Tariff", "37.50", "Unicode"):
            self.assertIn(text, result["text"])
        rendered, reply = self.call("artifact_render_pdf", {"path": str(path), "page": 1, "dpi": 72, "filename": "table.png"})
        self.assertEqual(base64.b64decode(reply["content"][1]["data"])[:8], b"\x89PNG\r\n\x1a\n")
        self.assertGreater(rendered["width"], 0)
        self.assertGreater(rendered["height"], 0)

    def test_unsupported_pdf_glyph_fails_without_output(self):
        error, _ = self.call("artifact_create", {"format": "pdf", "filename": "unsupported.pdf", "spec": {"sections": [{"paragraphs": ["Missing glyph: \U0001fae0"]}]}}, False)
        self.assertEqual(error["code"], "UNSUPPORTED_GLYPHS")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_path_scope_output_overwrite_and_symlink_boundaries(self):
        path = self.create("pdf")
        outside = self.base / "outside.pdf"
        outside.write_bytes(path.read_bytes())
        (self.work / "link.pdf").symlink_to(outside)
        (self.work / "alias").symlink_to(self.base, target_is_directory=True)
        for target in (str(outside), "../outside.pdf", "link.pdf", "alias/outside.pdf"):
            with self.subTest(path=target):
                error, _ = self.call("artifact_inspect", {"path": target}, False)
                self.assertIn(error["code"], {"PATH_ESCAPE", "INVALID_PATH"})
        original = path.read_bytes()
        error, _ = self.call("artifact_create", {"format": "pdf", "filename": path.name, "spec": DOCUMENT}, False)
        self.assertEqual(error["code"], "OUTPUT_EXISTS")
        self.assertEqual(path.read_bytes(), original)
        (self.out / "linked.pdf").symlink_to(outside)
        error, _ = self.call("artifact_create", {"format": "pdf", "filename": "linked.pdf", "spec": DOCUMENT}, False)
        self.assertEqual(error["code"], "OUTPUT_EXISTS")
        self.assertTrue((self.out / "linked.pdf").is_symlink())
        error, _ = self.call("artifact_create", {"format": "pdf", "filename": "../escape.pdf", "spec": DOCUMENT}, False)
        self.assertEqual(error["code"], "INVALID_FILENAME")
        self.assertFalse(any(p.name.startswith(".artifact-stage-") for p in self.out.iterdir()))

    def test_unsafe_office_packages_are_rejected_before_parsing(self):
        fixtures = [("traversal", "../secret.xml", b"plain"), ("entity", "doc.xml", b"<!DOCTYPE x [<!ENTITY e 'value'>]><x/>"), ("entity-utf16", "doc.xml", "<!DOCTYPE x [<!ENTITY e 'value'>]><x/>".encode("utf-16")), ("macro", "word/vbaProject.bin", b"macro"), ("ratio", "doc.xml", b"A" * (2 * 1024 * 1024))]
        for name, entry, data in fixtures:
            with self.subTest(name=name):
                path = self.work / (name + ".docx")
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr(entry, data)
                error, _ = self.call("artifact_inspect", {"path": path.name}, False)
                self.assertEqual(error["code"], "UNSAFE_PACKAGE")
        (self.work / "invalid.xlsx").write_bytes(b"not a zip")
        error, _ = self.call("artifact_inspect", {"path": "invalid.xlsx"}, False)
        self.assertEqual(error["code"], "INVALID_PACKAGE")

    def test_argument_ranges_and_specs_are_bounded(self):
        path = self.create("xlsx")
        for region in ("A:XFD", "A0:B3", "B3:A1", "A1:Z1000", "XFE1", "A1048577"):
            error, _ = self.call("artifact_sheet_read", {"path": str(path), "range": region}, False)
            self.assertEqual(error["code"], "INVALID_RANGE")
        for arguments in ({"path": str(path), "range": "A1", "max_cells": True}, {"path": str(path), "range": "A1", "extra": 1}):
            self.call("artifact_sheet_read", arguments, False)
        self.call("artifact_render_pdf", {"path": str(path), "page": 1, "dpi": 181}, False)
        self.call("artifact_create", {"format": "xlsx", "filename": "bad.xlsx", "spec": {"sheets": [{"name": "Checks", "rows": [[{}]]}]}}, False)
        self.call("artifact_create", {"format": "pptx", "filename": "bad.pptx", "spec": {"slides": [{"title": "Test", "bullets": ["x"] * 9}]}}, False)
        self.assertFalse((self.out / "bad.xlsx").exists())
        self.assertFalse((self.out / "bad.pptx").exists())


class ArtifactBoundaryUnitTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name).resolve()
        self.work = self.base / "work"
        self.out = self.base / "out"
        self.work.mkdir()
        self.out.mkdir()
        self.patch = mock.patch.dict(os.environ, {"CLAUDE_HARNESS_WORKDIR": str(self.work), "CLAUDE_HARNESS_ARTIFACT_DIR": str(self.out)})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temporary.cleanup()

    def test_snapshot_pins_input_before_later_path_replacement(self):
        source = self.work / "allowed.pdf"
        source.write_bytes(b"INSIDE")
        outside = self.base / "outside.pdf"
        outside.write_bytes(b"OUTSIDE")
        with MODULE.read_input("allowed.pdf") as (snapshot, extension, reported):
            source.unlink()
            source.symlink_to(outside)
            self.assertEqual(snapshot.read_bytes(), b"INSIDE")
            self.assertEqual(reported, source)
            self.assertEqual(extension, "pdf")
            self.assertEqual(stat.S_IMODE(snapshot.stat().st_mode), 0o600)
        self.assertFalse(snapshot.exists())

    def test_atomic_publish_has_complete_bytes_before_final_name(self):
        original_link = os.link
        def link_checked(stage, destination, **kwargs):
            self.assertFalse((self.out / "result.pdf").exists())
            self.assertEqual((self.out / stage).read_bytes(), b"complete payload")
            original_link(stage, destination, **kwargs)
        with mock.patch.object(MODULE.os, "link", side_effect=link_checked):
            result = MODULE.save_output("result.pdf", "pdf", b"complete payload")
        self.assertEqual(Path(result["path"]).read_bytes(), b"complete payload")
        self.assertEqual([p.name for p in self.out.iterdir()], ["result.pdf"])

    def test_publish_failure_removes_private_stage(self):
        with mock.patch.object(MODULE.os, "link", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                MODULE.save_output("result.pdf", "pdf", b"payload")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_worker_inherits_harness_group_and_timeout_stops_owned_child(self):
        process = mock.Mock()
        process.communicate.side_effect = [subprocess.TimeoutExpired("worker", 45), (b"", b"")]
        process.poll.return_value = 0
        with mock.patch.object(MODULE.subprocess, "Popen", return_value=process) as popen:
            result = MODULE.tool_result("artifact_inspect", {"path": "input.pdf"})
        self.assertTrue(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["code"], "OPERATION_TIMEOUT")
        self.assertNotIn("start_new_session", popen.call_args.kwargs)
        self.assertNotIn("process_group", popen.call_args.kwargs)
        process.terminate.assert_called_once()
        self.assertEqual(process.communicate.call_args.kwargs["timeout"], 3)
        environment = popen.call_args.kwargs["env"]
        self.assertEqual(set(environment), {"PATH", "LANG", "CLAUDE_HARNESS_WORKDIR", "CLAUDE_HARNESS_ARTIFACT_DIR", "CLAUDE_HARNESS_ARTIFACT_STAGE"})

    def test_renderer_timeout_and_signal_cleanup_use_owned_handle(self):
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("renderer", 25), 0]
        with mock.patch.object(MODULE.subprocess, "Popen", return_value=process), mock.patch.object(MODULE.signal, "pthread_sigmask", return_value=set()):
            with self.assertRaises(subprocess.TimeoutExpired):
                MODULE.run_renderer(["fixture-renderer"])
        process.kill.assert_called_once()
        self.assertIsNone(MODULE.RENDERER)
        process.reset_mock()
        process.wait.side_effect = None
        with mock.patch.object(MODULE, "RENDERER", process):
            with self.assertRaises(SystemExit):
                MODULE.worker_terminated(signal.SIGTERM, None)
        process.kill.assert_called_once()


if __name__ == "__main__":
    unittest.main()
