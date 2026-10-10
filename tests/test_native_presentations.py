"""Verify native editable slide data separately from visual acceptance."""
import copy
import importlib.util
import io
from pathlib import Path
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("harness_native_presentation", ROOT / "artifacts/presentation.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
HAS_OFFICE = all(importlib.util.find_spec(name) for name in ("pptx", "openpyxl"))

# These are input examples, not a current utility plan or measured consumption.
VICTRON = {
    "style": {"accent": "#205781", "font": "Arial", "footer": "Victron example — synthetic consumption"},
    "slides": [
        {"title": "Time-of-use plan review", "bullets": ["Summer rates from a user-supplied example.", "Billing cycle starts on day 17; verify the actual bill separately."], "notes": "Rates alone do not define time windows or the season boundary. This is not a bill calculation."},
        {"title": "Summer rates (USD/kWh)", "layout": "chart", "chart": {"type": "column", "categories": ["Off-peak", "Partial-peak", "Peak"], "series": [{"name": "Energy charge", "values": [0.2256, 0.4276, 0.5381]}], "number_format": "usd"}},
        {"title": "Illustrative consumption by day", "layout": "chart", "chart": {"type": "line", "categories": ["Oct 7", "Oct 8", "Oct 9"], "series": [{"name": "Grid import", "values": [12.4, 10.2, 9.6]}, {"name": "Solar generation", "values": [7.3, 8.1, 8.7]}], "number_format": "kwh"}},
        {"title": "Tariff configuration to verify", "layout": "table", "table": {"headers": ["Period", "USD/kWh", "Fees USD/kWh"], "rows": [["Off-peak summer", 0.2256, 0], ["Partial-peak summer", 0.4276, 0], ["Peak summer", 0.5381, 0]]}},
        {"title": "Acceptance before deployment", "layout": "two_column", "columns": [{"heading": "Configuration", "bullets": ["Verify season dates and time windows.", "Keep billing start day 17."]}, {"heading": "Evidence", "bullets": ["Compare interval consumption to the source.", "Inspect native chart data and the rendered slides."]}], "notes": "Human review is separate from the worker's completion report."},
    ],
}


class PresentationValidationTests(unittest.TestCase):
    def test_old_interface_and_realistic_fixture_are_accepted(self):
        MODULE.validate_presentation({"slides": [{"title": "Existing", "bullets": ["Still supported"]}]})
        MODULE.validate_presentation(VICTRON)

    def test_invalid_nested_spec_is_rejected_before_importing_or_writing(self):
        bad = copy.deepcopy(VICTRON)
        bad["slides"][-1]["columns"][1]["bullets"] = ["too many"] * 7
        with mock.patch("builtins.__import__", side_effect=AssertionError("No output libraries should be imported")):
            with self.assertRaises(MODULE.PresentationError):
                MODULE.create_presentation(bad)

    def test_chart_rejects_nonfinite_values_booleans_shapes_and_unknown_fields(self):
        mutations = [
            ("values", [True, 2, 3]), ("values", [float("nan"), 2, 3]),
            ("values", [float("inf"), 2, 3]), ("values", [10 ** 500, 2, 3]),
            ("values", [1, 2]), ("values", [1, None, 3]),
            ("categories", ["x"] * 13), ("categories", ["", "a", "b"]),
            ("categories", ["a\nb\nc", "a", "b"]), ("type", "pie"),
            ("number_format", "[Red]0;cmd"), ("url", "https://example.test/chart"),
        ]
        for key, value in mutations:
            with self.subTest(key=key, value=value):
                spec = copy.deepcopy(VICTRON)
                chart = spec["slides"][1]["chart"]
                if key == "values":
                    chart["series"][0][key] = value
                else:
                    chart[key] = value
                with self.assertRaises(MODULE.PresentationError):
                    MODULE.validate_presentation(spec)

    def test_tables_reject_jagged_nested_oversized_and_dense_data(self):
        for rows in ([["a"]], [[{}, 2, 3]], [[float("inf"), 2, 3]], [["x"] * 3] * 11,
                     [["long text " * 10] * 3] * 10):
            with self.subTest(rows=rows):
                spec = copy.deepcopy(VICTRON)
                spec["slides"][3]["table"]["rows"] = rows
                with self.assertRaises(MODULE.PresentationError):
                    MODULE.validate_presentation(spec)

    def test_layout_style_and_text_fields_are_strict(self):
        bad_specs = [
            {"slides": []}, {"slides": [{"title": "x"}] * 31},
            {"slides": [{"title": "x", "bullets": ["x"] * 9}]},
            {"slides": [{"title": "x", "bullets": ["\n" * 20]}]},
            {"slides": [{"title": "x", "notes": "x" * 2001}]},
            {"slides": [{"title": "x\ny\nz"}]},
            {"slides": [{"title": "x", "layout": "chart"}]},
            {"slides": [{"title": "x", "layout": "two_column", "columns": []}]},
            {"slides": [{"title": "x", "table": {"headers": ["x"], "rows": [[1]]}}]},
            {"slides": [{"title": "x\u0000"}]},
            {"slides": [{"title": "\ud800"}]},
            {"slides": [{"title": "x"}], "style": {"font": "https://example.test/font"}},
            {"slides": [{"title": "x"}], "style": {"accent": "red"}},
            {"slides": [{"title": "x"}], "style": {"footer": "x\ny"}},
            {"slides": [{"title": "x"}], "template": "/tmp/custom.pptx"},
        ]
        for spec in bad_specs:
            with self.subTest(spec=spec), self.assertRaises(MODULE.PresentationError):
                MODULE.validate_presentation(spec)

    def test_total_text_budget_is_enforced(self):
        slide = {"title": "x", "bullets": ["a " * 140] * 4, "notes": "x" * 2000}
        # Each slide individually fits the original bullet count/line limits.
        spec = {"slides": [slide] * 30, "style": {"footer": "x" * 120}}
        MODULE.validate_presentation(spec)
        spec["slides"] = [dict(slide, title="y" * 100, bullets=["a " * 80] * 8)] * 30
        with self.assertRaises(MODULE.PresentationError):
            MODULE.validate_presentation(spec)

    def test_trailing_line_breaks_cannot_bypass_layout_density_limits(self):
        for newline in ("\n", "\r\n"):
            bad_specs = [
                {"slides": [{"title": newline.join(("A", "B", ""))}]},
                {"slides": [{"title": "x"}], "style": {"footer": "Footer" + newline}},
                {"slides": [{"title": "x", "bullets": [newline.join(("first", "second", ""))] * 8}]},
                {"slides": [{"title": "x", "layout": "table", "table": {
                    "headers": ["Column"], "rows": [["text" + newline]] * 10}}]},
                {"slides": [{"title": "x", "layout": "two_column", "columns": [
                    {"heading": newline.join(("A", "B", "")), "bullets": ["one"]},
                    {"bullets": ["two"]}]}]},
                {"slides": [{"title": "x", "layout": "chart", "chart": {
                    "type": "bar", "categories": [newline.join(("A", "B", ""))],
                    "series": [{"name": "series", "values": [1]}]}}]},
            ]
            for spec in bad_specs:
                with self.subTest(newline=repr(newline), spec=spec), self.assertRaises(MODULE.PresentationError):
                    MODULE.validate_presentation(spec)

    def test_lf_and_crlf_each_count_as_one_boundary_without_rewriting_input(self):
        for newline in ("\n", "\r\n"):
            spec = {"slides": [{"title": "First" + newline + "Second",
                                "bullets": ["one" + newline + "two"] * 4}]}
            original = copy.deepcopy(spec)
            MODULE.validate_presentation(spec)
            self.assertEqual(spec, original)


@unittest.skipUnless(HAS_OFFICE, "python-pptx and openpyxl are required")
class NativePresentationTests(unittest.TestCase):
    def open_fixture(self, spec=VICTRON):
        from pptx import Presentation
        data = MODULE.create_presentation(copy.deepcopy(spec))
        return data, Presentation(io.BytesIO(data))

    def test_chart_values_categories_and_table_cells_are_native_editable_objects(self):
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        data, deck = self.open_fixture()
        self.assertEqual(len(deck.slides), 5)
        charts = [shape for slide in deck.slides for shape in slide.shapes if shape.has_chart]
        self.assertEqual(len(charts), 2)
        self.assertEqual(charts[0].shape_type, MSO_SHAPE_TYPE.CHART)
        self.assertEqual(tuple(charts[0].chart.series[0].values), (0.2256, 0.4276, 0.5381))
        self.assertEqual([item.label for item in charts[0].chart.plots[0].categories], ["Off-peak", "Partial-peak", "Peak"])
        self.assertEqual(charts[1].chart.series[1].name, "Solar generation")
        self.assertEqual(tuple(charts[1].chart.series[1].values), (7.3, 8.1, 8.7))
        tables = [shape.table for slide in deck.slides for shape in slide.shapes if shape.has_table]
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].cell(2, 0).text, "Partial-peak summer")
        self.assertEqual(tables[0].cell(2, 1).text, "0.4276")
        self.assertIn("This is not a bill calculation.", deck.slides[0].notes_slide.notes_text_frame.text)
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            self.assertFalse(any(name.startswith("ppt/media/") for name in package.namelist()))
            self.assertEqual(len([name for name in package.namelist() if name.endswith(".xlsx")]), 2)

    def test_literal_formula_like_strings_and_urls_do_not_become_workbook_actions(self):
        from openpyxl import load_workbook
        categories = ['=WEBSERVICE("https://example.test")', "+cmd", "https://example.test"]
        name = '=HYPERLINK("https://example.test")'
        spec = {"slides": [{"title": "Literal data", "layout": "chart", "chart": {"type": "bar", "categories": categories, "series": [{"name": name, "values": [1, 2, 3]}]}}]}
        data, deck = self.open_fixture(spec)
        chart = next(shape.chart for shape in deck.slides[0].shapes if shape.has_chart)
        self.assertEqual(chart.series[0].name, name)
        self.assertEqual([item.label for item in chart.plots[0].categories], categories)
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            embedded = next(item for item in package.namelist() if item.endswith(".xlsx"))
            workbook_bytes = package.read(embedded)
            workbook = load_workbook(io.BytesIO(workbook_bytes), data_only=False)
            try:
                sheet = workbook["Sheet1"]
                self.assertEqual(sheet["B1"].value, name)
                self.assertEqual([sheet.cell(row, 1).value for row in range(2, 5)], categories)
                self.assertEqual([sheet.cell(row, 2).value for row in range(2, 5)], [1, 2, 3])
                for row in sheet:
                    for cell in row:
                        self.assertNotEqual(cell.data_type, "f")
                        self.assertIsNone(cell.hyperlink)
            finally:
                workbook.close()
            for blob in (data, workbook_bytes):
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    for part in archive.namelist():
                        if part.endswith(".rels"):
                            for node in ET.fromstring(archive.read(part)):
                                self.assertNotEqual(node.attrib.get("TargetMode"), "External")

    def test_all_chart_types_preserve_signed_numeric_values(self):
        for kind in ("column", "bar", "line"):
            with self.subTest(kind=kind):
                _, deck = self.open_fixture({"slides": [{"title": kind, "layout": "chart", "chart": {"type": kind, "categories": ["Export", "Idle", "Import"], "series": [{"name": "Net kWh", "values": [-5, 0, 7]}]}}]})
                chart = next(shape.chart for shape in deck.slides[0].shapes if shape.has_chart)
                self.assertEqual(tuple(chart.series[0].values), (-5, 0, 7))

    def test_shapes_stay_inside_slide_bounds_for_fixture(self):
        _, deck = self.open_fixture()
        for slide in deck.slides:
            for shape in slide.shapes:
                self.assertGreaterEqual(shape.left, 0)
                self.assertGreaterEqual(shape.top, 0)
                self.assertLessEqual(shape.left + shape.width, deck.slide_width)
                self.assertLessEqual(shape.top + shape.height, deck.slide_height)

    def test_retained_trailing_break_gets_a_second_table_line_of_space(self):
        from pptx.util import Inches
        _, deck = self.open_fixture({"slides": [{"title": "Two lines\n", "layout": "table",
                                                "table": {"headers": ["Column"], "rows": [["Value\n"]]}}]})
        slide = deck.slides[0]
        self.assertEqual(len(slide.shapes[0].text_frame.paragraphs), 2)
        table = next(shape.table for shape in slide.shapes if shape.has_table)
        self.assertEqual(table.cell(1, 0).text, "Value\n")
        self.assertEqual(len(table.cell(1, 0).text_frame.paragraphs), 2)
        self.assertGreater(table.rows[1].height, table.rows[0].height)
        self.assertGreaterEqual(table.rows[1].height, Inches(.6))


if __name__ == "__main__":
    unittest.main()
