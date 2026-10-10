"""Regression checks for the passive native-chart workbook conversion exception."""
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import warnings
import xml.etree.ElementTree as ET
import zipfile

from test_artifacts import MODULE, ROOT, RUNTIME
from test_native_presentations import VICTRON
from artifacts.presentation import create_presentation
from artifacts.chart_workbooks import REL, NS, SHEET_NS

HAS_OFFICE = all(importlib.util.find_spec(name) for name in ("pptx", "openpyxl"))
EMBED = "ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
CHART = "ppt/charts/chart1.xml"
CHART_RELS = "ppt/charts/_rels/chart1.xml.rels"
SHEET = "xl/worksheets/sheet1.xml"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def pack(parts):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, contents in parts.items():
            archive.writestr(name, contents)
    return output.getvalue()


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def edit_xml(parts, name, mutate):
    root = ET.fromstring(parts[name])
    mutate(root)
    parts[name] = ET.tostring(root, encoding="utf-8")


@unittest.skipUnless(HAS_OFFICE, "python-pptx and openpyxl are required")
class ChartWorkbookBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = unpack(create_presentation({"slides": [{"title": "Native chart", "layout": "chart", "chart": {
            "type": "column", "categories": ["Low", "High"],
            "series": [{"name": "Values", "values": [0.2256, 0.5381]}],
        }}]}))

    def setUp(self):
        self.parts = dict(self.original)

    def check(self):
        data = io.BytesIO(pack(self.parts))
        MODULE.validate_zip(data)
        data.seek(0)
        return MODULE.validate_conversion_package(data, "pptx")

    def reject(self):
        with self.assertRaises(MODULE.ArtifactError) as raised:
            self.check()
        self.assertIn(raised.exception.code, {"UNSAFE_CONVERSION", "UNSAFE_PACKAGE", "UNSAFE_FORMULA"})

    def edit_book(self, mutate):
        parts = unpack(self.parts[EMBED])
        mutate(parts)
        self.parts[EMBED] = pack(parts)

    def test_generated_native_chart_and_literal_formula_text_are_accepted(self):
        self.assertEqual(self.check(), {})
        self.parts = unpack(create_presentation({"slides": [{"title": "Literal strings", "layout": "chart", "chart": {
            "type": "bar", "categories": ['=WEBSERVICE("https://example.test")', "+cmd"],
            "series": [{"name": "https://example.test", "values": [1, 2]}],
        }}]}))
        self.assertEqual(self.check(), {})

    def test_unreferenced_foreign_and_missing_chart_embeddings_are_rejected(self):
        for mode in ("unreferenced", "foreign", "missing-chart", "missing-externalData", "wrong-id"):
            with self.subTest(mode=mode):
                self.parts = dict(self.original)
                if mode == "unreferenced":
                    self.parts["ppt/embeddings/extra.xlsx"] = self.parts[EMBED]
                elif mode == "foreign":
                    self.parts["ppt/embeddings/package.bin"] = self.parts.pop(EMBED)
                    edit_xml(self.parts, CHART_RELS, lambda root: root[0].set("Target", "../embeddings/package.bin"))
                elif mode == "missing-chart":
                    del self.parts[CHART]
                elif mode == "missing-externalData":
                    edit_xml(self.parts, CHART, lambda root: root.remove(root.find("{" + NS + "}externalData")))
                else:
                    edit_xml(self.parts, CHART_RELS, lambda root: root[0].set("Id", "unexpected"))
                self.reject()

    def test_package_relationship_outside_a_chart_is_rejected(self):
        edit_xml(self.parts, "ppt/slides/_rels/slide1.xml.rels", lambda root: ET.SubElement(root, "{" + REL_NS + "}Relationship", {
            "Id": "rIdWorkbook", "Type": REL + "package", "Target": "../embeddings/Microsoft_Excel_Sheet1.xlsx",
        }))
        self.reject()

    def test_duplicate_relationship_ids_are_rejected(self):
        for mode in ("same-chart", "nested"):
            with self.subTest(mode=mode):
                self.parts = dict(self.original)
                if mode == "same-chart":
                    edit_xml(self.parts, CHART_RELS, lambda root: root.append(copy.deepcopy(root[0])))
                else:
                    self.edit_book(lambda parts: edit_xml(parts, "xl/_rels/workbook.xml.rels", lambda root: root[1].set("Id", root[0].get("Id"))))
                self.reject()

    def test_formulas_names_and_internal_or_external_hyperlinks_are_rejected(self):
        for mode in ("formula", "defined-name", "internal-hyperlink", "external-hyperlink"):
            with self.subTest(mode=mode):
                self.parts = dict(self.original)
                def mutate(parts):
                    if mode == "formula":
                        edit_xml(parts, SHEET, lambda root: ET.SubElement(root.find(".//{" + SHEET_NS + "}c[@r='B2']"), "{" + SHEET_NS + "}f").__setattr__("text", "SUM(1,2)"))
                    elif mode == "defined-name":
                        edit_xml(parts, "xl/workbook.xml", lambda root: ET.SubElement(root.find("{" + SHEET_NS + "}definedNames"), "{" + SHEET_NS + "}definedName", {"name": "Local"}).__setattr__("text", "Sheet1!$A$1"))
                    else:
                        def add_link(root):
                            links = ET.SubElement(root, "{" + SHEET_NS + "}hyperlinks")
                            ET.SubElement(links, "{" + SHEET_NS + "}hyperlink", {"ref": "A2", "location": "Sheet1!A1" if mode == "internal-hyperlink" else "https://example.test"})
                        edit_xml(parts, SHEET, add_link)
                self.edit_book(mutate)
                self.reject()

    def test_nested_zip_hazards_and_unreferenced_binaries_are_rejected(self):
        for mode in ("path-traversal", "unreferenced-binary", "entity", "expansion", "duplicate"):
            with self.subTest(mode=mode):
                self.parts = dict(self.original)
                def mutate(parts):
                    if mode == "path-traversal":
                        parts["../outside.xml"] = b"<x/>"
                    elif mode == "unreferenced-binary":
                        parts["xl/unreferenced.bin"] = b"Not passive chart data"
                    elif mode == "entity":
                        parts[SHEET] = b'<!DOCTYPE worksheet [<!ENTITY x "value">]><worksheet/>'
                    else:
                        parts["xl/padding.bin"] = b"x" * (2 * 1024 * 1024)
                if mode == "duplicate":
                    stream = io.BytesIO(self.parts[EMBED])
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", UserWarning)
                        with zipfile.ZipFile(stream, "a") as archive:
                            archive.writestr("xl/styles.xml", b"<styleSheet/>")
                    self.parts[EMBED] = stream.getvalue()
                else:
                    self.edit_book(mutate)
                self.reject()

    def test_small_declared_dimensions_cannot_hide_real_cells(self):
        for mode in ("hidden-in-range", "hidden-outside-range", "duplicate-row", "duplicate-cell", "out-of-order"):
            with self.subTest(mode=mode):
                self.parts = dict(self.original)
                def mutate(root):
                    data = root.find("{" + SHEET_NS + "}sheetData")
                    if mode == "hidden-in-range":
                        root.find("{" + SHEET_NS + "}dimension").set("ref", "A1:A1")
                    elif mode == "hidden-outside-range":
                        row = ET.SubElement(data, "{" + SHEET_NS + "}row", {"r": "14"})
                        ET.SubElement(row, "{" + SHEET_NS + "}c", {"r": "F14", "t": "n"})
                    elif mode == "duplicate-row":
                        data.append(copy.deepcopy(data[0]))
                    elif mode == "duplicate-cell":
                        data[0].append(copy.deepcopy(data[0][0]))
                    else:
                        first = data[0]
                        data.remove(first)
                        data.append(first)
                self.edit_book(lambda parts: edit_xml(parts, SHEET, mutate))
                self.reject()

    def test_nested_content_types_relationships_and_foreign_chart_ranges_are_rejected(self):
        for mode in ("type", "foreign-target", "unc-target", "no-relationships", "chart-range"):
            with self.subTest(mode=mode):
                self.parts = dict(self.original)
                if mode == "chart-range":
                    edit_xml(self.parts, CHART, lambda root: root.find(".//{" + NS + "}f").__setattr__("text", "'[remote.xlsx]Sheet1'!$A$1"))
                elif mode == "type":
                    self.edit_book(lambda parts: edit_xml(parts, "[Content_Types].xml", lambda root: root.find("{" + TYPES + "}Override[@PartName='/xl/worksheets/sheet1.xml']").set("ContentType", "application/xml")))
                else:
                    def mutate(root):
                        if mode == "no-relationships":
                            root.clear()
                        else:
                            root[0].set("Target", "//example.test/workbook" if mode == "unc-target" else "styles.xml")
                    self.edit_book(lambda parts: edit_xml(parts, "xl/_rels/workbook.xml.rels", mutate))
                self.reject()


SOFFICE = os.environ.get("HARNESS_TEST_SOFFICE", "")


@unittest.skipUnless(SOFFICE and Path(SOFFICE).is_file() and RUNTIME.is_file(),
                     "Set HARNESS_TEST_SOFFICE with the artifact runtime for real conversion")
class PublicNativeChartConversionTests(unittest.TestCase):
    def test_public_create_convert_and_render_passes_the_package_guard(self):
        with tempfile.TemporaryDirectory(prefix="chart-public-") as temporary:
            base = Path(temporary)
            work, out = base / "work", base / "out"
            work.mkdir()
            out.mkdir()
            env = dict(os.environ, CLAUDE_HARNESS_WORKDIR=str(work), CLAUDE_HARNESS_ARTIFACT_DIR=str(out), HARNESS_SOFFICE=SOFFICE)

            def call(name, args):
                run = subprocess.run([str(ROOT / "artifacts/artifacts-mcp"), "call", name, "--arguments", json.dumps(args)],
                                     env=env, capture_output=True, text=True, timeout=55)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                result = json.loads(run.stdout)
                self.assertFalse(result["isError"], result)
                return json.loads(result["content"][0]["text"])

            created = call("artifact_create", {"format": "pptx", "filename": "victron.pptx", "spec": VICTRON})
            converted = call("artifact_office_convert", {"path": created["path"], "operation": "pdf", "filename": "victron.pdf"})
            self.assertEqual(converted["pages"], 5)
            self.assertFalse(converted["visually_verified"])
            rendered = call("artifact_render_pdf", {"path": converted["path"], "page": 2, "filename": "rates.png"})
            self.assertGreater(rendered["width"], 500)
            self.assertTrue(Path(rendered["path"]).is_file())


if __name__ == "__main__":
    unittest.main()
