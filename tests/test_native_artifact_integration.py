"""Exercise native presentation creation and bounded inspection through MCP CLI."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from test_artifacts import LAUNCHER, RUNTIME
from test_native_presentations import VICTRON


@unittest.skipUnless(RUNTIME.is_file() and os.access(RUNTIME, os.X_OK), "Artifact Python is unavailable")
class NativeArtifactIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="native-artifact-")
        root = Path(self.temporary.name).resolve()
        self.work, self.out = root / "work", root / "out"
        self.work.mkdir()
        self.out.mkdir()
        self.env = dict(os.environ, HARNESS_ARTIFACT_PYTHON=str(RUNTIME),
                        CLAUDE_HARNESS_WORKDIR=str(self.work), CLAUDE_HARNESS_ARTIFACT_DIR=str(self.out))

    def tearDown(self):
        self.temporary.cleanup()

    def call(self, name, arguments, success=True):
        run = subprocess.run([str(LAUNCHER), "call", name, "--arguments", json.dumps(arguments)],
                             env=self.env, capture_output=True, text=True, timeout=55)
        self.assertEqual(run.returncode, 0 if success else 2, run.stdout + run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["isError"], not success, result)
        return json.loads(result["content"][0]["text"])

    def create(self, spec=VICTRON):
        return self.call("artifact_create", {"format": "pptx", "filename": "native.pptx", "spec": spec})

    def test_public_creation_inspection_preserves_chart_table_and_notes_values(self):
        created = self.create()
        self.assertFalse(created["recalculated"])
        inspected = self.call("artifact_inspect", {"path": created["path"]})
        self.assertEqual(inspected["slide_count"], 5)
        self.assertFalse(inspected["truncated"])
        self.assertTrue(inspected["untrusted_content"])
        lines = inspected["text"].splitlines()
        categories = [json.loads(line.removeprefix("Categories: ")) for line in lines if line.startswith("Categories: ")]
        series = [json.loads(line.removeprefix("Series: ")) for line in lines if line.startswith("Series: ")]
        self.assertEqual(categories, [["Off-peak", "Partial-peak", "Peak"], ["Oct 7", "Oct 8", "Oct 9"]])
        self.assertEqual(series, [
            {"name": "Energy charge", "values": [0.2256, 0.4276, 0.5381]},
            {"name": "Grid import", "values": [12.4, 10.2, 9.6]},
            {"name": "Solar generation", "values": [7.3, 8.1, 8.7]},
        ])
        self.assertIn("Table: 4 rows, 3 columns", lines)
        self.assertIn("Period | USD/kWh | Fees USD/kWh", lines)
        self.assertIn("Partial-peak summer | 0.4276 | 0", lines)
        for slide in VICTRON["slides"]:
            if "notes" in slide:
                self.assertIn("Notes: " + slide["notes"], lines)
        self.assertIn("Billing cycle starts on day 17", inspected["text"])

    def test_character_budget_exact_fit_and_omitted_notes_report_truncation(self):
        created = self.create()
        full = self.call("artifact_inspect", {"path": created["path"], "max_chars": 24000})
        text = full["text"]
        # The notes boundary is exactly after a complete preceding shape. It
        # must not be mistaken for a complete inspection when notes remain.
        limits = (1, len("Slide 1"), text.index("Notes:") - 1,
                  text.index("Series:") + 30, len(text) - 1, len(text))
        for limit in limits:
            with self.subTest(limit=limit):
                result = self.call("artifact_inspect", {"path": created["path"], "max_chars": limit})
                self.assertEqual(result["text"], text[:limit])
                self.assertLessEqual(len(result["text"]), limit)
                self.assertEqual(result["truncated"], limit < len(text))
                self.assertEqual(result["slide_count"], 5)

    def test_public_malformed_chart_fails_without_creating_output(self):
        spec = copy.deepcopy(VICTRON)
        spec["slides"][1]["chart"]["series"][0]["values"] = [True, 0.4, 0.5]
        result = self.call("artifact_create", {"format": "pptx", "filename": "bad.pptx", "spec": spec}, success=False)
        self.assertEqual(result["code"], "INVALID_SPEC")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_extra_imported_chart_values_are_bounded_and_marked_truncated(self):
        created = self.create({"slides": [VICTRON["slides"][1]]})
        with zipfile.ZipFile(created["path"]) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        ns = "http://schemas.openxmlformats.org/drawingml/2006/chart"
        chart = ET.fromstring(parts["ppt/charts/chart1.xml"])
        cache = chart.find(".//{" + ns + "}val/{" + ns + "}numRef/{" + ns + "}numCache")
        cache.find("{" + ns + "}ptCount").set("val", "13")
        for index in range(3, 13):
            point = ET.SubElement(cache, "{" + ns + "}pt", {"idx": str(index)})
            ET.SubElement(point, "{" + ns + "}v").text = str(index)
        parts["ppt/charts/chart1.xml"] = ET.tostring(chart, encoding="utf-8")
        imported = self.work / "imported.pptx"
        with zipfile.ZipFile(imported, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        inspected = self.call("artifact_inspect", {"path": str(imported)})
        self.assertTrue(inspected["truncated"])
        series = next(json.loads(line.removeprefix("Series: ")) for line in inspected["text"].splitlines() if line.startswith("Series: "))
        self.assertEqual(series["values"], [0.2256, 0.4276, 0.5381] + list(range(3, 12)))


if __name__ == "__main__":
    unittest.main()
