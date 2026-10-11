"""Opt-in evidence requirements distinguish true citations from requested evidence."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import evidence_receipts as receipts
import evidence_task_contracts as contracts
import run_reports

spec = importlib.util.spec_from_file_location("contract_evidence_adapter", ROOT / "evidence/evidence_mcp.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class EvidenceTaskContractTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.workdir = self.root / "work"
        self.workdir.mkdir()
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.data = b"first\n008888 ERROR packet=4819\nlast\n"
        self.source_path = self.workdir / "gateway.log"
        self.source_path.write_bytes(self.data)
        self.session = adapter.Session(self.workdir, self.artifacts)
        self.source = self.session.call("evidence_index", {"path": "gateway.log"})
        self.claim = {"source_id": self.source["source_id"], "read_complete": False, "citations": []}

    def contract(self, kind="complete_line", **extra):
        if kind == "complete_line":
            extra.setdefault("contains", "packet=4819")
        elif kind == "literal_search":
            extra.setdefault("query", "packet=4819")
        return {"version": 1, "requirements": [{"id": "error", "source_path": str(self.source_path),
                "source_sha256": self.source["sha256"], "kind": kind, **extra}]}

    def read(self):
        self.session.call("evidence_read", {"source_id": self.source["source_id"]})
        self.claim["read_complete"] = True

    def search(self, query="packet=4819", **extra):
        return self.session.call("evidence_search", {"source_id": self.source["source_id"], "query": query, **extra})

    def cite(self, start=6, end=31):
        self.claim["citations"] = [{"byte_start": start, "byte_end": end}]

    def verify(self, contract=None):
        return receipts.verify_evidence_report(self.artifacts, [self.claim], contract=contract or self.contract())

    def test_complete_line_and_full_scan_produce_separate_bounded_facts(self):
        self.search()
        self.cite()
        contract = self.contract()
        contract["requirements"].append({**self.contract("literal_search")["requirements"][0], "id": "scan"})
        result = self.verify(contract)
        self.assertTrue(result["claims_verified"])
        verification = result["task_verification"]
        self.assertTrue(verification["requirements_passed"])
        line, scan = verification["requirements"]
        self.assertEqual((line["byte_start"], line["byte_end"], line["line_start"], line["line_end"]), (6, 31, 2, 2))
        self.assertNotIn("quote", line)
        self.assertEqual((scan["total_matches"], scan["search_byte_start"], scan["search_byte_end"]), (1, 0, len(self.data)))
        self.assertFalse(verification["narrative_verified"])
        self.assertFalse(verification["independently_accepted"])

    def test_truthful_query_substring_does_not_satisfy_complete_line(self):
        self.search()
        start = self.data.index(b"packet=4819")
        self.cite(start, start + len(b"packet=4819"))
        result = self.verify()
        self.assertTrue(result["claims_verified"])
        self.assertFalse(result["task_verification"]["requirements_passed"])
        self.assertEqual(result["task_verification"]["requirements"][0]["code"], "complete_line_not_cited")

    def test_neighboring_context_and_missing_newline_do_not_satisfy_line(self):
        self.read()
        for start, end in ((0, 31), (6, len(self.data)), (6, 30)):
            with self.subTest(start=start, end=end):
                self.cite(start, end)
                self.assertFalse(self.verify()["task_verification"]["requirements_passed"])

    def test_crlf_unterminated_final_line_and_multibyte_text(self):
        for index, data in enumerate(("first\r\nERROR café\r\n", "first\nERROR café")):
            with self.subTest(data=data):
                source_path = self.workdir / f"line-{index}.log"
                raw = data.encode("utf-8")
                source_path.write_bytes(raw)
                source = self.session.call("evidence_index", {"path": source_path.name})
                self.session.call("evidence_read", {"source_id": source["source_id"]})
                claim = {"source_id": source["source_id"], "read_complete": True,
                         "citations": [{"byte_start": raw.index(b"ERROR"), "byte_end": len(raw)}]}
                contract = self.contract(contains="ERROR café")
                contract["requirements"][0].update(source_path=str(source_path), source_sha256=source["sha256"])
                # One claim is required for every previously observed source.
                claims = [{"source_id": observed["source_id"], "read_complete": observed["coverage"]["read_tool_complete"],
                           "citations": []} for observed in receipts.inspect_evidence(self.artifacts)["sources"]]
                claims = [claim if item["source_id"] == claim["source_id"] else item for item in claims]
                result = receipts.verify_evidence_report(self.artifacts, claims, contract=contract)
                self.assertTrue(result["task_verification"]["requirements_passed"])

    def test_contains_is_case_sensitive_literal_and_requires_a_citation(self):
        self.read()
        self.cite()
        for literal in ("PACKET=4819", "packet=.*", "not present"):
            with self.subTest(literal=literal):
                self.assertFalse(self.verify(self.contract(contains=literal))["task_verification"]["requirements_passed"])
        self.claim["citations"] = []
        self.assertFalse(self.verify()["task_verification"]["requirements_passed"])

    def test_source_path_and_digest_are_pinned_separately(self):
        self.search()
        self.cite()
        for key, value, code in (("source_path", str(self.workdir / "other.log"), "source_not_observed"),
                                 ("source_sha256", "0" * 64, "source_hash_mismatch")):
            contract = self.contract()
            contract["requirements"][0][key] = value
            self.assertEqual(self.verify(contract)["task_verification"]["requirements"][0]["code"], code)

    def test_search_returning_all_text_cannot_establish_read_complete(self):
        self.search()
        result = self.verify(self.contract("read_complete"))
        self.assertFalse(result["task_verification"]["requirements_passed"])
        self.assertEqual(result["task_verification"]["requirements"][0]["code"], "read_incomplete")
        self.read()
        self.assertTrue(self.verify(self.contract("read_complete"))["task_verification"]["requirements_passed"])

    def test_full_scan_count_survives_truncated_match_list(self):
        search = self.search("a", limit=1)
        self.assertTrue(search["truncated"])
        result = self.verify(self.contract("literal_search", query="a"))
        checked = result["task_verification"]["requirements"][0]
        self.assertTrue(checked["passed"])
        self.assertEqual(checked["total_matches"], self.data.count(b"a"))

    def test_no_hit_scan_exposes_zero_without_inventing_an_absence_diagnosis(self):
        self.search("absent")
        result = self.verify(self.contract("literal_search", query="absent"))["task_verification"]
        self.assertTrue(result["requirements_passed"])
        self.assertEqual(result["requirements"][0]["total_matches"], 0)
        self.assertFalse(result["narrative_verified"])
        self.assertFalse(result["independently_accepted"])

    def test_suffix_scan_wrong_query_and_read_only_do_not_satisfy_full_scan(self):
        self.read()
        self.search(offset=6)
        self.search("ERROR")
        result = self.verify(self.contract("literal_search"))["task_verification"]
        self.assertFalse(result["requirements_passed"])
        self.assertEqual(result["requirements"][0]["code"], "complete_literal_search_missing")

    def test_unadmitted_search_cannot_satisfy_scan_requirement(self):
        with self.assertRaisesRegex(RuntimeError, "not admitted"):
            self.session.call("evidence_search", {"source_id": self.source["source_id"], "query": "packet=4819"},
                              admit=lambda result: (_ for _ in ()).throw(RuntimeError("not admitted")))
        result = self.verify(self.contract("literal_search"))["task_verification"]
        self.assertFalse(result["requirements_passed"])
        self.assertEqual(result["requirements"][0]["code"], "complete_literal_search_missing")

    def test_missing_session_or_claim_fails_every_requested_requirement(self):
        contract = self.contract()
        unavailable = contracts.evaluate([], [], contract)
        self.assertFalse(unavailable["requirements_passed"])
        self.assertEqual(unavailable["requirements"][0]["code"], "evidence_session_unverified")
        unreported = contracts.evaluate(receipts._verified(self.artifacts), [], contract)
        self.assertFalse(unreported["requirements_passed"])
        self.assertEqual(unreported["requirements"][0]["code"], "source_claim_missing")

    def test_contract_is_evaluated_with_one_replay_and_frozen_source(self):
        self.search()
        self.cite()
        self.source_path.unlink()
        with mock.patch.object(receipts, "_verified", wraps=receipts._verified) as replay:
            result = self.verify()
        self.assertEqual(replay.call_count, 1)
        self.assertTrue(result["task_verification"]["requirements_passed"])

    def test_corrupt_receipt_cannot_satisfy_even_a_well_formed_contract(self):
        self.search()
        self.cite()
        path = self.artifacts / receipts.RECEIPT_DIRECTORY / self.session.receipt_session / "0002.json"
        record = json.loads(path.read_text())
        record["result_sha256"] = "0" * 64
        path.chmod(0o600)
        path.write_text(json.dumps(record))
        path.chmod(0o400)
        with self.assertRaises(receipts.EvidenceVerificationError):
            self.verify()

    def test_generic_verification_and_report_schema_do_not_grow(self):
        baseline = copy.deepcopy(run_reports.REPORT_SCHEMA)
        result = receipts.verify_evidence_report(self.artifacts, [self.claim])
        self.assertNotIn("task_verification", result)
        self.assertEqual(run_reports.REPORT_SCHEMA, baseline)
        self.assertNotIn("task_verification", run_reports.REPORT_SCHEMA["properties"])

    def test_complete_export_limit_includes_contract_result(self):
        self.search()
        self.cite()
        generic = receipts.verify_evidence_report(self.artifacts, [self.claim])
        with mock.patch.object(receipts, "MAX_EXPORT_BYTES", len(receipts.encoded(generic))):
            self.assertTrue(receipts.verify_evidence_report(self.artifacts, [self.claim])["claims_verified"])
            with self.assertRaises(receipts.EvidenceVerificationError) as caught:
                self.verify()
        self.assertEqual(caught.exception.code, "EVIDENCE_EXPORT_TOO_LARGE")

    def test_all_requirements_must_pass_without_blanket_acceptance(self):
        self.search()
        self.cite()
        contract = self.contract()
        contract["requirements"].append({**self.contract("read_complete")["requirements"][0], "id": "full-read"})
        result = self.verify(contract)["task_verification"]
        self.assertEqual([item["passed"] for item in result["requirements"]], [True, False])
        self.assertFalse(result["requirements_passed"])
        self.assertEqual(result["contract_sha256"], contracts.contract_digest(contract))

    def test_instructions_are_opt_in_and_exclude_expected_hash(self):
        contract = self.contract()
        instructions = contracts.contract_instructions(contract)
        self.assertIn("complete_line", instructions)
        self.assertIn("packet=4819", instructions)
        self.assertNotIn(self.source["sha256"], instructions)
        self.assertNotIn("literal_search:", instructions)

    def test_schema_rejects_extra_missing_duplicate_unknown_and_boolean_fields(self):
        valid = self.contract()
        invalid = [{**valid, "version": True}, {**valid, "extra": True}, {**valid, "requirements": []},
                   {**valid, "requirements": valid["requirements"] * 2},
                   {**valid, "requirements": [{**valid["requirements"][0], "kind": "semantic_judge"}]},
                   {**valid, "requirements": [{**valid["requirements"][0], "contains": True}]},
                   {**valid, "requirements": [{**valid["requirements"][0], "id": "line\n"}]},
                   {**valid, "requirements": [{**valid["requirements"][0], "source_sha256": "a" * 63 + "\n"}]}]
        for contract in invalid:
            with self.subTest(contract=contract), self.assertRaises(ValueError):
                contracts.validate_contract(contract)

    def test_paths_literals_and_total_size_obey_utf8_byte_bounds(self):
        for path in ("gateway.log", "/tmp/../gateway.log", "/tmp/./gateway.log", "//tmp/gateway.log",
                     "/tmp//gateway.log", "/" + "é" * 2048):
            contract = self.contract()
            contract["requirements"][0]["source_path"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                contracts.validate_contract(contract)
        for contains in ("x\ny", "x\ry", "é" * 257, "\x00"):
            with self.subTest(contains=contains), self.assertRaises(ValueError):
                contracts.validate_contract(self.contract(contains=contains))
        contracts.validate_contract(self.contract(contains="é" * 256))
        contracts.validate_contract(self.contract("literal_search", query="x\ny"))
        large = self.contract()
        large["requirements"] = [{**large["requirements"][0], "id": f"r{index}", "source_path": "/" + "a" * 1000}
                                 for index in range(24)]
        with self.assertRaisesRegex(ValueError, "16 KiB"):
            contracts.validate_contract(large)
        large["requirements"] = [{**self.contract()["requirements"][0], "id": f"r{index}"} for index in range(25)]
        with self.assertRaises(ValueError):
            contracts.validate_contract(large)


if __name__ == "__main__":
    unittest.main()
