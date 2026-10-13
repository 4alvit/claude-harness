"""Regression checks for the optional worked-example coverage gate."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "docs/examples/repository-maintenance/check_coverage.py"
SPEC = importlib.util.spec_from_file_location("maintenance_coverage_example", SCRIPT)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def summary(lines=81, statements=100, branches=81, total_branches=100):
    return {"covered_lines": lines, "num_statements": statements,
            "missing_lines": statements - lines, "excluded_lines": 0,
            "num_branches": total_branches, "num_partial_branches": 0,
            "covered_branches": branches, "missing_branches": total_branches - branches,
            # Display percentages are deliberately wrong: only raw counts count.
            "percent_covered": 100, "percent_covered_display": "100"}


def report(*summaries):
    summaries = summaries or (summary(),)
    return {"meta": {"branch_coverage": True},
            "files": {f"src/file{index}.py": {"summary": value}
                      for index, value in enumerate(summaries)},
            "totals": {key: sum(value[key] for value in summaries) for key in gate.COUNTS}}


class MaintenanceCoverageExampleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_both_metrics_must_strictly_exceed_eighty_percent(self):
        for lines, branches, passed in ((80, 100, False), (100, 80, False),
                                        (81, 81, True), (0, 100, False)):
            with self.subTest(lines=lines, branches=branches):
                self.assertEqual(gate.evaluate(report(summary(lines=lines, branches=branches)))["ok"], passed)
        self.assertTrue(gate.evaluate(report(summary(80001, 100000, 80001, 100000)))["ok"])

    def test_file_totals_are_weighted_not_averaged(self):
        result = gate.evaluate(report(summary(80, 100, 80, 100), summary(1, 1, 1, 1)))
        self.assertTrue(result["ok"])
        self.assertEqual(result["line"], {"covered": 81, "total": 101, "status": "pass"})
        self.assertFalse(gate.evaluate(report(summary(79, 100, 79, 100), summary(1, 1, 1, 1)))["ok"])

    def test_empty_or_unmeasured_inventory_fails(self):
        for inventory in ({}, [], None, {"": {"summary": summary()}}, {"src.py": None}):
            value = report()
            value["files"] = inventory
            with self.subTest(inventory=inventory), self.assertRaises(ValueError):
                gate.evaluate(value)
        for counts in (summary(0, 0, 0, 0), summary(81, 100, 0, 0)):
            result = gate.evaluate(report(counts))
            self.assertFalse(result["ok"])
            self.assertEqual(result["branch"]["status"], "unmeasured")

    def test_branch_measurement_requires_literal_true(self):
        for meta in ({}, {"branch_coverage": 1}, {"branch_coverage": "true"},
                     {"branch_coverage": False}, None):
            value = report()
            value["meta"] = meta
            with self.subTest(meta=meta), self.assertRaises(ValueError):
                gate.evaluate(value)

    def test_every_required_count_rejects_invalid_types_or_values(self):
        for key in gate.COUNTS:
            for bad in (True, -1, 1.0, "81", None):
                value = report()
                value["files"]["src/file0.py"]["summary"][key] = bad
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    gate.evaluate(value)
            value = report()
            del value["files"]["src/file0.py"]["summary"][key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                gate.evaluate(value)

    def test_inconsistent_counts_and_totals_are_rejected(self):
        for key, bad in (("covered_lines", 101), ("covered_branches", 101),
                         ("num_partial_branches", 20)):
            value = report()
            value["files"]["src/file0.py"]["summary"][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                gate.evaluate(value)
        value = report()
        value["totals"]["covered_lines"] = 82
        value["totals"]["missing_lines"] = 18
        with self.assertRaises(ValueError):
            gate.evaluate(value)

    def test_reader_rejects_duplicate_keys_nonfinite_and_malformed_json(self):
        path = self.root / "report.json"
        for raw in (b'{"files": {}, "files": {}}', b'{"value": NaN}',
                    b'{"value": Infinity}', b'{', b'\xff'):
            path.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises((ValueError, UnicodeError)):
                gate.read_report(path)

    def test_reader_rejects_symlink_directory_fifo_and_oversize(self):
        path = self.root / "report.json"
        path.write_text(json.dumps(report()))
        link = self.root / "link.json"
        link.symlink_to(path)
        with self.assertRaises((ValueError, OSError)):
            gate.read_report(link)
        with self.assertRaises((ValueError, OSError)):
            gate.read_report(self.root)
        if hasattr(os, "mkfifo"):
            fifo = self.root / "fifo"
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                gate.read_report(fifo)
        with mock.patch.object(gate, "MAX_BYTES", 16), self.assertRaises(ValueError):
            gate.read_report(path)

    def test_cli_exit_status_and_json_output(self):
        path = self.root / "report.json"
        for payload, expected in ((report(), 0), (report(summary(lines=80)), 1),
                                  ({"meta": {}}, 2)):
            path.write_text(json.dumps(payload))
            run = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True,
                                 text=True, timeout=5)
            self.assertEqual(run.returncode, expected, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result["ok"], expected == 0)
            self.assertIn("freshness", result["limits"])
            self.assertEqual(run.stderr, "")
        for args in ([], [str(self.root / "missing.json")], [str(path), "--threshold=0"]):
            run = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                                 text=True, timeout=5)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertFalse(json.loads(run.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
