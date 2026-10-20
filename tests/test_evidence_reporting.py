"""Evidence publication gates without live models or application mutations."""
import copy
import hashlib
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
import evidence_task_contracts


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

    def prepare_contract(self, kind="complete_line", **fields):
        self.contract_index = getattr(self, "contract_index", 0) + 1
        self.directory = self.directory.parent / f"20261011T010203Z-{self.contract_index:08x}"
        self.directory.mkdir(mode=0o700)
        self.artifacts = self.directory / "artifacts"
        self.artifacts.mkdir(mode=0o700)
        if kind == "complete_line":
            fields.setdefault("contains", "packet=4819")
        if kind == "literal_search":
            fields.setdefault("query", "packet")
        contract = {"version": 1, "requirements": [{"id": "requested-line", "kind": kind,
                    "source_path": str(self.workdir / "fixture.log"),
                    "source_sha256": hashlib.sha256(b"008888 ERROR packet=4819\n").hexdigest(), **fields}]}
        self.nonce = run_reports.prepare_run(self.directory, self.directory.name,
                                              evidence_required=True, evidence_contract=contract)
        return contract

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
        observed = evidence_receipts._verified(self.artifacts)[0]
        source = next(iter(observed["sources"].values()))
        states = []
        for session_index in range(2):
            session_id = f"{session_index:032x}"
            sources = {}
            for index in range(32):
                source_id = f"{session_index * 32 + index:064x}"
                sources[source_id] = {**source, "source_id": source_id,
                                      "session_id": session_id, "source_path": "/"}
            states.append({**observed, "session_id": session_id, "sources": sources})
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

    def test_contract_rejects_true_substring_then_accepts_line_without_retrieval(self):
        self.prepare_contract()
        claim = self.retrieve()
        short = {**claim, "citations": [{"byte_start": 13, "byte_end": 24}]}
        report = {**self.report, "evidence_claims": [short]}
        calls = self.session.calls
        with self.assertRaises(run_reports.ReportError) as caught:
            run_reports.store_report(self.directory, report)
        self.assertEqual(caught.exception.code, "INVALID_REPORT")
        self.assertIn("requested-line:complete_line_not_cited", str(caught.exception))
        self.assertNotIn(str(self.workdir), str(caught.exception))
        self.assertFalse((self.directory / run_reports.REPORT_FILE).exists())
        report["evidence_claims"] = [claim]
        run_reports.store_report(self.directory, report)
        self.assertEqual(self.session.calls, calls)
        checked = run_reports.verify_evidence_report(self.directory, report, required=True)
        self.assertTrue(checked["task_verification"]["requirements_passed"])
        self.assertFalse(checked["task_verification"]["narrative_verified"])
        self.assertFalse(checked["task_verification"]["independently_accepted"])

    def test_partial_report_retains_unmet_requirement_and_arbitrary_prose_is_not_certified(self):
        self.prepare_contract("read_complete")
        claim = self.retrieve()
        report = {**self.report, "outcome": "partial", "evidence_claims": [claim],
                  "summary": "Every possible fault was exhaustively diagnosed."}
        run_reports.store_report(self.directory, report)
        checked = run_reports.verify_evidence_report(self.directory, report, required=True)
        self.assertTrue(checked["claims_verified"])
        self.assertFalse(checked["task_verification"]["requirements_passed"])
        self.assertFalse(checked["task_verification"]["narrative_verified"])

    def test_context_pins_private_contract_copy_and_host_object_changes_do_not_mutate_it(self):
        contract = self.prepare_contract()
        context = json.loads((self.directory / run_reports.CONTEXT_FILE).read_text())
        self.assertEqual(context["evidence_contract_sha256"], evidence_task_contracts.contract_digest(contract))
        self.assertNotIn("requirements", context)
        expected = copy.deepcopy(contract)
        contract["requirements"][0]["contains"] = "changed outside the run"
        self.assertEqual(run_reports.load_evidence_contract(self.directory), expected)
        self.assertEqual((self.directory / run_reports.CONTRACT_FILE).stat().st_mode & 0o777, 0o600)

    def test_changed_missing_linked_and_unbound_contracts_fail_closed(self):
        for mutation in ("changed", "missing", "symlink", "hardlink", "public", "missing-context", "unbound"):
            with self.subTest(mutation=mutation):
                self.prepare_contract()
                path = self.directory / run_reports.CONTRACT_FILE
                if mutation == "changed":
                    value = json.loads(path.read_text())
                    value["requirements"][0]["contains"] = "changed"
                    path.write_text(json.dumps(value))
                elif mutation == "missing":
                    path.unlink()
                elif mutation == "symlink":
                    target = self.directory.parent / f"outside-{self.contract_index}.json"
                    path.rename(target)
                    path.symlink_to(target)
                elif mutation == "hardlink":
                    os.link(path, self.directory / "duplicate.json")
                elif mutation == "public":
                    path.chmod(0o644)
                elif mutation == "missing-context":
                    (self.directory / run_reports.CONTEXT_FILE).unlink()
                else:
                    context_path = self.directory / run_reports.CONTEXT_FILE
                    value = json.loads(context_path.read_text())
                    del value["evidence_contract_sha256"]
                    context_path.write_text(json.dumps(value))
                with self.assertRaises(run_reports.ReportError):
                    run_reports.verify_evidence_report(self.directory, None, required=True)

    def test_missing_and_empty_claims_never_pass_pinned_contract(self):
        self.prepare_contract()
        for report in (None, {**self.report, "outcome": "blocked", "blockers": ["Input unavailable"],
                              "evidence_claims": []}):
            with self.subTest(report_missing=report is None):
                result = run_reports.verify_evidence_report(self.directory, report, required=True)
                self.assertFalse(result["task_verification"]["requirements_passed"])
                self.assertFalse(result["claims_verified"])

    def test_claimless_contract_export_error_is_a_report_error(self):
        self.prepare_contract()
        self.retrieve()
        base = evidence_receipts.inspect_evidence(self.artifacts)
        cap = len(evidence_receipts.encoded(base))
        with mock.patch.object(evidence_receipts, "MAX_EXPORT_BYTES", cap):
            for report in (None, {**self.report, "outcome": "blocked", "blockers": ["Input unavailable"],
                                  "evidence_claims": []}):
                with self.subTest(report_missing=report is None), self.assertRaises(run_reports.ReportError) as caught:
                    run_reports.verify_evidence_report(self.directory, report, required=True)
                self.assertEqual(caught.exception.code, "INVALID_REPORT")
                self.assertIn("export limit", str(caught.exception))

    def test_contract_failure_message_is_bounded_for_many_requirements(self):
        contract = self.prepare_contract("read_complete")
        context_path = self.directory / run_reports.CONTEXT_FILE
        contract_path = self.directory / run_reports.CONTRACT_FILE
        # Prepare another fresh run with the maximum number of requirements.
        context_path.unlink()
        contract_path.unlink()
        contract["requirements"] = [{**contract["requirements"][0], "id": "r" * 61 + str(index)}
                                    for index in range(24)]
        self.nonce = run_reports.prepare_run(self.directory, self.directory.name,
                                            evidence_required=True, evidence_contract=contract)
        claim = self.retrieve()
        with self.assertRaises(run_reports.ReportError) as caught:
            run_reports.store_report(self.directory, {**self.report, "evidence_claims": [claim]})
        self.assertIn("+16 more", str(caught.exception))
        self.assertLess(len(str(caught.exception).encode()), 1024)

    def test_contract_preparation_rejects_invalid_schema_before_publishing_state(self):
        fresh = self.directory.parent / "20261011T010203Z-abcdef00"
        fresh.mkdir(mode=0o700)
        with self.assertRaises(run_reports.ReportError) as caught:
            run_reports.prepare_run(fresh, fresh.name, evidence_required=True,
                                    evidence_contract={"version": 1, "requirements": []})
        self.assertEqual(caught.exception.code, "INVALID_CONTRACT")
        self.assertEqual(list(fresh.iterdir()), [])

    def test_large_contract_uses_separate_file_instead_of_overflowing_context(self):
        template = self.prepare_contract()
        fresh = self.directory.parent / "20261011T010203Z-abcdef00"
        fresh.mkdir(mode=0o700)
        template["requirements"] = [{**template["requirements"][0], "id": f"line-{index}",
                                     "source_path": "/" + "x" * 500 + f"/{index}.log"}
                                    for index in range(20)]
        run_reports.prepare_run(fresh, fresh.name, evidence_required=True, evidence_contract=template)
        self.assertGreater((fresh / run_reports.CONTRACT_FILE).stat().st_size, 8192)
        self.assertLess((fresh / run_reports.CONTEXT_FILE).stat().st_size, 4096)
        self.assertEqual(run_reports.load_evidence_contract(fresh), template)

    def test_stored_report_stays_single_assignment_after_contract_corruption(self):
        self.prepare_contract()
        claim = self.retrieve()
        report = {**self.report, "evidence_claims": [claim]}
        run_reports.store_report(self.directory, report)
        original = (self.directory / run_reports.REPORT_FILE).read_bytes()
        path = self.directory / run_reports.CONTRACT_FILE
        path.write_text("{}")
        with self.assertRaises(run_reports.ReportError) as caught:
            run_reports.store_report(self.directory, report)
        self.assertEqual(caught.exception.code, "REPORT_EXISTS")
        self.assertEqual((self.directory / run_reports.REPORT_FILE).read_bytes(), original)
        with self.assertRaises(run_reports.ReportError):
            run_reports.verify_evidence_report(self.directory, report, required=True)

    def test_host_contract_reader_rejects_duplicate_fields_symlink_fifo_and_oversize(self):
        contract = self.prepare_contract()
        path = self.workdir / "contract.json"
        path.write_text(json.dumps(contract))
        self.assertEqual(run_reports.read_evidence_contract(path), contract)
        invalid = (b'{"version":1,"version":1,"requirements":[]}', b"[1]", b" " * (16 * 1024 + 1))
        for value in invalid:
            path.write_bytes(value)
            with self.assertRaises(ValueError):
                run_reports.read_evidence_contract(path)
        path.unlink()
        path.symlink_to(self.directory / run_reports.CONTRACT_FILE)
        with self.assertRaises(ValueError):
            run_reports.read_evidence_contract(path)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(ValueError):
            run_reports.read_evidence_contract(path)

    def test_contract_tool_and_workdir_admission_is_static_and_precise(self):
        contract = self.prepare_contract()
        index, read, search = ("mcp__evidence__evidence_" + suffix for suffix in ("index", "read", "search"))
        for tools in ([index, read], [index, search]):
            self.assertEqual(run_reports.validate_evidence_contract(contract, self.workdir, tools), contract)
        for tools in ([], [read, search], [index]):
            with self.assertRaises(ValueError):
                run_reports.validate_evidence_contract(contract, self.workdir, tools)
        for kind, tools in (("read_complete", [index, search]), ("literal_search", [index, read])):
            changed = copy.deepcopy(contract)
            changed["requirements"][0].pop("contains")
            changed["requirements"][0]["kind"] = kind
            if kind == "literal_search":
                changed["requirements"][0]["query"] = "packet"
            with self.assertRaises(ValueError):
                run_reports.validate_evidence_contract(changed, self.workdir, tools)
        changed = copy.deepcopy(contract)
        changed["requirements"][0]["source_path"] = str(self.workdir.parent / "outside.log")
        with self.assertRaises(ValueError):
            run_reports.validate_evidence_contract(changed, self.workdir, [index, read, search])


if __name__ == "__main__":
    unittest.main()
