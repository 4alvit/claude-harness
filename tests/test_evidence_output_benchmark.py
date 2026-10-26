"""Offline retrieval comparisons must retain checked answers and honest costs."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("evidence_output_benchmark", ROOT / "evals/evidence_output/benchmark.py")
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class EvidenceOutputBenchmarkTests(unittest.TestCase):
    def test_real_receipts_verify_same_answer_with_separate_read_scopes(self):
        result = benchmark.run_benchmark()
        complete, focused = result["results"]
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["model_attempts"], 0)
        self.assertFalse(result["model_quality_measured"])
        self.assertTrue(complete["exact_quote_verified"] and focused["exact_quote_verified"])
        self.assertTrue(complete["task_contract_passed"] and focused["task_contract_passed"])
        self.assertTrue(complete["read_complete"])
        self.assertFalse(focused["read_complete"])
        self.assertEqual(complete["usage"]["unique_returned_source_bytes"], result["source"]["utf8_bytes"])
        self.assertLess(focused["usage"]["unique_returned_source_bytes"], result["source"]["utf8_bytes"])
        baseline = complete["usage"]["canonical_payload_utf8_bytes"]
        actual = focused["usage"]["canonical_payload_utf8_bytes"]
        self.assertLess(actual, baseline)
        self.assertEqual(result["comparison"]["canonical_payload_bytes_saved"], baseline - actual)
        self.assertEqual(result["comparison"]["canonical_payload_reduction_percent"],
                         round(100 * (baseline - actual) / baseline, 2))

    def test_corpus_contains_one_late_multilingual_error_and_fits_normal_budgets(self):
        data = benchmark.corpus()
        self.assertEqual(data.count(benchmark.QUERY.encode()), 1)
        self.assertGreater(len(data), len(data.decode("utf-8")))
        self.assertLess(len(data), benchmark.adapter.SESSION_OUTPUT // 2)
        self.assertGreater(data.index(benchmark.QUERY.encode()), len(data) * 0.75)
        self.assertEqual(data.decode("utf-8").splitlines(keepends=True)[987], benchmark.EXPECTED_LINE)

    def test_absent_canonical_metrics_cannot_report_success(self):
        original = benchmark.receipts.verify_evidence_report

        def omit_usage(*args, **kwargs):
            result = original(*args, **kwargs)
            result.pop("usage", None)
            return result

        with mock.patch.object(benchmark.receipts, "verify_evidence_report", side_effect=omit_usage):
            with self.assertRaisesRegex(benchmark.BenchmarkError, "metrics are missing"):
                benchmark.run_benchmark()

    def test_incorrect_canonical_cost_and_coverage_cannot_report_success(self):
        original = benchmark.receipts.verify_evidence_report
        for field in ("canonical_payload_utf8_bytes", "admitted_responses", "unique_returned_source_bytes"):
            with self.subTest(field=field):
                def corrupt_metric(*args, **kwargs):
                    result = copy.deepcopy(original(*args, **kwargs))
                    result["usage"][field] += 1
                    return result

                with mock.patch.object(benchmark.receipts, "verify_evidence_report", side_effect=corrupt_metric):
                    with self.assertRaises(benchmark.BenchmarkError):
                        benchmark.run_benchmark()

    def test_tampered_receipt_is_rejected_by_actual_verifier(self):
        original = benchmark.receipts.verify_evidence_report

        def tamper_before_verification(artifacts, *args, **kwargs):
            root = Path(artifacts) / benchmark.receipts.RECEIPT_DIRECTORY
            record_path = next(root.glob("*/0001.json"))
            record = json.loads(record_path.read_text())
            record["result_sha256"] = "0" * 64
            record_path.chmod(0o600)
            record_path.write_text(json.dumps(record))
            record_path.chmod(0o400)
            return original(artifacts, *args, **kwargs)

        with mock.patch.object(benchmark.receipts, "verify_evidence_report", side_effect=tamper_before_verification):
            with self.assertRaises(benchmark.receipts.EvidenceVerificationError):
                benchmark.run_benchmark()

    def test_contract_failure_cannot_be_hidden_by_verified_claims(self):
        original = benchmark.receipts.verify_evidence_report

        def fail_requirement(*args, **kwargs):
            result = original(*args, **kwargs)
            self.assertTrue(result["claims_verified"])
            result["task_verification"]["requirements_passed"] = False
            return result

        with mock.patch.object(benchmark.receipts, "verify_evidence_report", side_effect=fail_requirement):
            with self.assertRaisesRegex(benchmark.BenchmarkError, "contract did not pass"):
                benchmark.run_benchmark()

    def test_cli_emits_one_compact_json_result_and_removes_temporary_receipts(self):
        import os
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, str(ROOT / "evals/evidence_output/benchmark.py")],
                capture_output=True, text=True, timeout=30,
                env={**os.environ, "TMPDIR": directory, "TMP": directory, "TEMP": directory},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stdout.splitlines()), 1)
            self.assertEqual(json.loads(result.stdout)["status"], "passed")
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
