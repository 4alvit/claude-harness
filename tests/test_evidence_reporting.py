"""Evidence publication gates without live models or application mutations."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import run_reports
import evidence_receipts


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adapter = load("report_evidence_adapter", ROOT / "evidence/evidence_mcp.py")
reporting = load("evidence_reporting_server", ROOT / "reporting/reporting_mcp.py")


class EvidenceReportingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name).resolve()
        self.directory = root / ".runs/20261011T010203Z-1234abcd"
        self.directory.mkdir(parents=True, mode=0o700)
        self.artifacts = self.directory / "artifacts"
        self.artifacts.mkdir(mode=0o700)
        self.workdir = root / "inputs"
        self.workdir.mkdir()
        self.nonce = run_reports.prepare_run(self.directory, self.directory.name, evidence_required=True)
        self.report = {"outcome": "succeeded", "summary": "Found the requested error.",
                       "evidence": ["Exact source citation attached."], "changes": [], "blockers": []}

    def tearDown(self):
        self.temporary.cleanup()

    def retrieve(self):
        (self.workdir / "fixture.log").write_text("008888 ERROR packet=4819\n")
        self.session = adapter.Session(str(self.workdir), str(self.artifacts))
        source = self.session.call("evidence_index", {"path": "fixture.log"})
        self.session.call("evidence_search", {"source_id": source["source_id"], "query": "packet"})
        return {"source_id": source["source_id"], "read_complete": False,
                "citations": [{"byte_start": 0, "byte_end": 25, "quote": "008888 ERROR packet=4819\n"}]}

    def test_false_claims_rejected_then_corrected_without_repeating_actions(self):
        claim = self.retrieve()
        calls = self.session.calls
        for bad in ({**claim, "read_complete": True},
                    {**claim, "citations": [{**claim["citations"][0], "line_start": 8888, "line_end": 8888}]}):
            with self.assertRaises(run_reports.ReportError):
                run_reports.store_report(self.directory, {**self.report, "evidence_claims": [bad]})
            self.assertFalse((self.directory / run_reports.REPORT_FILE).exists())
        report = {**self.report, "evidence_claims": [claim]}
        receipt = run_reports.store_report(self.directory, report)
        self.assertTrue(receipt["evidence_claims_verified"])
        self.assertFalse(receipt["independently_verified"])
        self.assertEqual(self.session.calls, calls)
        self.assertEqual(run_reports.read_report(self.directory, self.directory.name, self.nonce), report)
        verification = run_reports.verify_evidence_report(self.directory, report, required=True)
        self.assertTrue(verification["claims_verified"])
        self.assertEqual(verification["claims"][0]["citations"][0]["line_start"], 1)
        self.assertFalse(verification["narrative_verified"])
        self.assertFalse(verification["independently_accepted"])

    def test_required_claims_cannot_be_omitted_or_empty_on_success(self):
        for report in (self.report, {**self.report, "evidence_claims": []}):
            with self.assertRaises(run_reports.ReportError):
                run_reports.store_report(self.directory, report)
        self.assertFalse((self.directory / run_reports.REPORT_FILE).exists())

    def test_true_claims_never_certify_contradictory_free_text(self):
        claim = self.retrieve()
        report = {**self.report, "evidence_claims": [claim],
                  "summary": "The entire log was read and all possible errors diagnosed."}
        verification = run_reports.verify_evidence_report(self.directory, report, required=True)
        self.assertTrue(verification["claims_verified"])
        self.assertFalse(verification["claims"][0]["read_complete"])
        self.assertFalse(verification["narrative_verified"])
        self.assertFalse(verification["independently_accepted"])

    def test_source_range_can_be_reported_without_retyping_its_quote(self):
        claim = self.retrieve()
        del claim["citations"][0]["quote"]
        report = {**self.report, "evidence_claims": [claim]}
        receipt = run_reports.store_report(self.directory, report)
        self.assertTrue(receipt["evidence_claims_verified"])
        verification = run_reports.verify_evidence_report(self.directory, report, required=True)
        self.assertEqual(verification["claims"][0]["citations"][0]["quote"], "008888 ERROR packet=4819\n")
        self.assertNotIn("quote", report["evidence_claims"][0]["citations"][0])

    def test_blocked_before_retrieval_can_record_no_claims_without_verification(self):
        report = {**self.report, "outcome": "blocked", "blockers": ["Requested input is unavailable."],
                  "evidence": [], "evidence_claims": []}
        receipt = run_reports.store_report(self.directory, report)
        self.assertFalse(receipt["evidence_claims_verified"])
        verification = run_reports.verify_evidence_report(self.directory, report, required=True)
        self.assertEqual(verification["status"], "unavailable")
        self.assertFalse(verification["claims_verified"])

    def test_unverified_report_branches_respect_complete_export_byte_limit(self):
        self.retrieve()
        source = evidence_receipts.inspect_evidence(self.artifacts)["sources"][0]
        states = []
        for session_index in range(2):
            session_id = f"{session_index:032x}"
            sources = {}
            for index in range(32):
                source_id = f"{session_index * 32 + index:064x}"
                sources[source_id] = {**source, "source_id": source_id,
                                      "session_id": session_id, "source_path": "/"}
            states.append({"session_id": session_id, "sources": sources})
        # Exercise wrapper framing at the real boundary independently of
        # receipt validation. Every synthetic path stays below 4096 bytes.
        with mock.patch.object(evidence_receipts, "_verified", return_value=states):
            inspection = evidence_receipts.inspect_evidence(self.artifacts)
            padding = evidence_receipts.MAX_EXPORT_BYTES - len(evidence_receipts.encoded(inspection))
            self.assertGreater(padding, 0)
            for state in states:
                for item in state["sources"].values():
                    added = min(padding, 4094)
                    item["source_path"] += "x" * added
                    padding -= added
            self.assertEqual(padding, 0)
            blocked = {**self.report, "outcome": "blocked", "evidence_claims": [],
                       "blockers": ["Investigation did not produce a verifiable report."]}
            for report in (None, blocked):
                with self.subTest(report_missing=report is None):
                    result = run_reports.verify_evidence_report(self.directory, report, required=True)
                    self.assertEqual(result["status"], "verified")
                    self.assertFalse(result["claims_verified"])
                    self.assertLessEqual(len(evidence_receipts.encoded(result)),
                                         evidence_receipts.MAX_EXPORT_BYTES)

    def test_catalog_extension_is_selected_from_pinned_context(self):
        self.assertNotIn("evidence_claims", run_reports.REPORT_SCHEMA["properties"])
        with mock.patch.dict(os.environ, {"HARNESS_RUN_DIR": str(self.directory)}):
            schema = reporting.tool_definition()["inputSchema"]
        self.assertIn("evidence_claims", schema["required"])
        self.assertFalse(schema["properties"]["evidence_claims"]["items"]["additionalProperties"])
        with mock.patch.dict(os.environ, {"HARNESS_RUN_DIR": ""}):
            self.assertEqual(reporting.tool_definition()["inputSchema"], run_reports.REPORT_SCHEMA)

    def test_claim_shape_rejects_boolean_offsets_and_unpaired_line_fields(self):
        claim = self.retrieve()
        for extra in ({"byte_start": False}, {"line_start": 1}, {"line_start": True, "line_end": 1}):
            bad = copy.deepcopy(claim)
            bad["citations"][0].update(extra)
            with self.assertRaises(run_reports.ReportError):
                run_reports.validate_report({**self.report, "evidence_claims": [bad]})

    def test_stale_claims_fail_after_additional_read_but_original_report_stays(self):
        claim = self.retrieve()
        report = {**self.report, "evidence_claims": [claim]}
        run_reports.store_report(self.directory, report)
        original = (self.directory / run_reports.REPORT_FILE).read_bytes()
        self.session.call("evidence_read", {"source_id": claim["source_id"]})
        with self.assertRaises(run_reports.ReportError):
            run_reports.verify_evidence_report(self.directory, report, required=True)
        with self.assertRaises(run_reports.ReportError) as error:
            run_reports.store_report(self.directory, report)
        self.assertEqual(error.exception.code, "REPORT_EXISTS")
        self.assertEqual((self.directory / run_reports.REPORT_FILE).read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
