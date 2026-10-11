"""Adversarial checks at the public retained-evidence verification boundary."""
import copy
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import evidence_receipts

spec = importlib.util.spec_from_file_location("adversarial_evidence_adapter", ROOT / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class EvidenceVerificationAdversarialTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work = self.root / "work"
        self.artifacts = self.root / "artifacts"
        self.work.mkdir(mode=0o700)
        self.artifacts.mkdir(mode=0o700)
        self.session = evidence.Session(self.work, self.artifacts)

    def index(self, data, name="gateway.log", session=None):
        (self.work / name).write_bytes(data)
        return (session or self.session).call("evidence_index", {"path": name})

    @staticmethod
    def claim(source, *, complete=False, citations=None):
        return {"source_id": source["source_id"], "read_complete": complete,
                "citations": citations or []}

    @staticmethod
    def citation(data, start, end, *, lines=False):
        value = {"byte_start": start, "byte_end": end, "quote": data[start:end].decode("utf-8")}
        if lines:
            value.update(line_start=data.count(b"\n", 0, start) + 1,
                         line_end=data.count(b"\n", 0, end - 1) + 1)
        return value

    def reject(self, claims):
        with self.assertRaises(evidence_receipts.EvidenceVerificationError):
            evidence_receipts.verify_claims(self.artifacts, claims)

    def test_correct_physical_lines_and_exact_crlf_survive_verification(self):
        data = "正常 heading\r\n008888 ERROR packet=4819\r\n".encode()
        source = self.index(data)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        start = data.index(b"008888")
        citation = self.citation(data, start, len(data), lines=True)
        self.assertEqual(citation["line_start"], 2)
        evidence_receipts.verify_claims(self.artifacts, [self.claim(source, complete=True, citations=[citation])])
        facts = evidence_receipts.inspect_evidence(self.artifacts)
        self.assertEqual(facts["status"], "verified")
        self.assertFalse(facts["narrative_verified"])
        self.assertFalse(facts["independently_accepted"])
        self.assertTrue(facts["sources"][0]["coverage"]["read_tool_complete"])

    def test_missing_line_numbers_are_derived_without_mutating_worker_claim(self):
        data = b"header\n008888 ERROR packet=4819\n"
        source = self.index(data)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        claims = [self.claim(source, complete=True, citations=[self.citation(data, 7, len(data))])]
        original = copy.deepcopy(claims)
        verified = evidence_receipts.verify_claims(self.artifacts, claims)
        self.assertEqual(claims, original)
        self.assertEqual(verified[0]["sha256"], source["sha256"])
        self.assertEqual(verified[0]["citations"][0]["line_start"], 2)
        self.assertEqual(verified[0]["citations"][0]["line_end"], 2)

    def test_omitted_quote_is_derived_exactly_with_crlf_and_no_input_mutation(self):
        data = "正常 heading\r\n008888 ERROR packet=4819\r\n".encode()
        source = self.index(data)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        start = data.index(b"008888")
        claims = [self.claim(source, complete=True, citations=[{"byte_start": start, "byte_end": len(data)}])]
        original = copy.deepcopy(claims)
        verified = evidence_receipts.verify_claims(self.artifacts, claims)
        self.assertEqual(claims, original)
        self.assertEqual(verified[0]["citations"][0]["quote"], "008888 ERROR packet=4819\r\n")
        self.assertEqual(verified[0]["citations"][0]["line_start"], 2)
        self.assertEqual(verified[0]["citations"][0]["line_end"], 2)

    def test_omitted_quote_cannot_split_utf8_characters(self):
        data = "A🙂éZ\n".encode()
        source = self.index(data)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        for start, end in ((2, 5), (1, 4), (5, 6)):
            with self.subTest(start=start, end=end):
                self.reject([self.claim(source, complete=True, citations=[{"byte_start": start, "byte_end": end}])])

    def test_omitted_quote_cannot_exceed_the_derived_character_limit(self):
        source = self.index(b"x" * 2050)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        self.reject([self.claim(source, complete=True, citations=[{"byte_start": 0, "byte_end": 2049}])])
        canonical = evidence_receipts.verify_claims(
            self.artifacts, [self.claim(source, complete=True, citations=[{"byte_start": 0, "byte_end": 2048}])])
        self.assertEqual(len(canonical[0]["citations"][0]["quote"]), 2048)

    def test_zero_matches_never_turn_a_scan_into_a_read(self):
        source = self.index(b"healthy\n" * 1000 + b"authentication_failure\n")
        found = self.session.call("evidence_search", {"source_id": source["source_id"], "query": "protocol_crc_failure"})
        self.assertEqual(found["total_matches"], 0)
        self.assertTrue(found["searched_complete_snapshot"])
        evidence_receipts.verify_claims(self.artifacts, [self.claim(source)])
        self.reject([self.claim(source, complete=True)])

    def test_eof_suffix_and_search_delivery_do_not_establish_complete_read(self):
        for use_search in (False, True):
            with self.subTest(use_search=use_search):
                name = "search.log" if use_search else "suffix.log"
                source = self.index(b"head\nERROR tail\n", name)
                if use_search:
                    result = self.session.call("evidence_search", {"source_id": source["source_id"], "query": "ERROR"})
                    self.assertTrue(result["coverage"]["returned_text_complete"])
                else:
                    result = self.session.call("evidence_read", {"source_id": source["source_id"], "offset": 5})
                    self.assertTrue(result["page_reaches_eof"])
                self.assertFalse(result["coverage"]["read_tool_complete"])
                sources = evidence_receipts.inspect_evidence(self.artifacts)["sources"]
                claims = [self.claim(item) for item in sources]
                evidence_receipts.verify_claims(self.artifacts, claims)
                next(item for item in claims if item["source_id"] == source["source_id"])["read_complete"] = True
                self.reject(claims)

    def test_exact_quote_in_unreturned_source_bytes_is_rejected(self):
        data = b"a" * 10000 + b"ERROR packet=4819\n" + b"z" * 10000
        source = self.index(data)
        self.session.call("evidence_search", {"source_id": source["source_id"], "query": "ERROR"})
        self.reject([self.claim(source, citations=[self.citation(data, 0, 8)])])

    def test_quote_cannot_bridge_a_gap_between_admitted_pages(self):
        data = b"0123456789abcdefghijklmnopqrstuv"
        source = self.index(data)
        for offset in (0, 24):
            self.session.call("evidence_read", {"source_id": source["source_id"], "offset": offset, "max_bytes": 8})
        self.reject([self.claim(source, citations=[self.citation(data, 0, 32)])])
        self.reject([self.claim(source, complete=True)])

    def test_partial_claim_is_rejected_after_actual_complete_read(self):
        source = self.index(b"read completely\n")
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        self.reject([self.claim(source, complete=False)])

    def test_printed_label_false_lines_and_modified_terminator_are_rejected(self):
        data = b"heading\n008888 ERROR packet=4819\r\n"
        source = self.index(data)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        original = self.citation(data, 8, len(data), lines=True)
        for mutation in ("printed_label", "one_line_field", "altered_crlf", "wrong_quote"):
            with self.subTest(mutation=mutation):
                citation = copy.deepcopy(original)
                if mutation == "printed_label":
                    citation.update(line_start=8888, line_end=8888)
                elif mutation == "one_line_field":
                    citation.pop("line_end")
                elif mutation == "altered_crlf":
                    citation["quote"] = citation["quote"].replace("\r\n", "\n")
                else:
                    citation["quote"] = citation["quote"].replace("4819", "4818")
                self.reject([self.claim(source, complete=True, citations=[citation])])

    def test_invalid_offsets_and_extra_semantic_claims_are_rejected(self):
        data = b"ERROR\n"
        source = self.index(data)
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        for start, end in ((True, 6), (0, 6.0), (-1, 6), (0, 7), (3, 2), (0, 0)):
            with self.subTest(start=start, end=end):
                citation = {"byte_start": start, "byte_end": end, "quote": "ERROR\n"}
                self.reject([self.claim(source, complete=True, citations=[citation])])
        claim = self.claim(source, complete=True)
        claim["diagnosis_complete"] = True
        self.reject([claim])

    def test_every_observed_source_is_required_exactly_once(self):
        first = self.index(b"first\n", "first.log")
        second = self.index(b"second\n", "second.log")
        claims = [self.claim(first), self.claim(second)]
        evidence_receipts.verify_claims(self.artifacts, claims)
        for malformed in ([], claims[:1], claims + [claims[0]],
                          [self.claim({"source_id": "f" * 64}), claims[1]]):
            with self.subTest(claims=malformed):
                self.reject(malformed)

    def test_empty_source_requires_an_explicit_read(self):
        source = self.index(b"")
        evidence_receipts.verify_claims(self.artifacts, [self.claim(source)])
        self.reject([self.claim(source, complete=True)])
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        evidence_receipts.verify_claims(self.artifacts, [self.claim(source, complete=True)])

    def test_missing_receipts_are_unavailable_and_cannot_verify_claims(self):
        self.assertEqual(evidence_receipts.inspect_evidence(self.artifacts)["status"], "unavailable")
        self.reject([self.claim({"source_id": "a" * 64})])

    def test_reconnected_sessions_cannot_silently_merge_coverage(self):
        source = self.index(b"first second third\n")
        self.session.call("evidence_read", {"source_id": source["source_id"], "max_bytes": 8})
        second = evidence.Session(self.work, self.artifacts)
        second.call("evidence_read", {"source_id": source["source_id"], "offset": 8})
        inspected = evidence_receipts.inspect_evidence(self.artifacts)
        self.assertEqual(inspected["status"], "verified")
        self.assertEqual(len(inspected["sessions"]), 2)
        self.assertEqual(len(inspected["sources"]), 2)
        self.assertTrue(all(not item["coverage"]["read_tool_complete"] for item in inspected["sources"]))
        self.reject([self.claim(source, complete=True)])
        self.reject([self.claim(source)])

    def test_receipt_copy_cannot_establish_another_runs_delivery(self):
        source = self.index(b"ERROR original run\n")
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        other = self.root / "other-artifacts"
        shutil.copytree(self.artifacts, other)
        self.assertEqual(evidence_receipts.inspect_evidence(other)["status"], "invalid")
        with self.assertRaises(evidence_receipts.EvidenceVerificationError):
            evidence_receipts.verify_claims(other, [self.claim(source, complete=True)])

    def test_changed_snapshot_cannot_validate_an_unchanged_receipt(self):
        source = self.index(b"ERROR\n")
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        snapshot = self.artifacts / ".evidence" / (source["source_id"] + ".snapshot")
        snapshot.chmod(0o600)
        snapshot.write_bytes(snapshot.read_bytes()[:-1] + b"!")
        self.assertEqual(evidence_receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        self.reject([self.claim(source, complete=True)])

    def test_earlier_head_cannot_hide_a_later_admitted_read(self):
        source = self.index(b"entire source\n")
        receipt_dir = self.artifacts / ".evidence-receipts" / self.session.receipt_session
        earlier_head = (receipt_dir / "head.json").read_bytes()
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        head = receipt_dir / "head.json"
        head.chmod(0o600)
        head.write_bytes(earlier_head)
        self.assertEqual(evidence_receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        self.reject([self.claim(source)])

    def test_deleting_final_admitted_call_cannot_downgrade_coverage(self):
        source = self.index(b"entire source\n")
        self.session.call("evidence_read", {"source_id": source["source_id"]})
        receipt_dir = self.artifacts / ".evidence-receipts" / self.session.receipt_session
        (receipt_dir / "0002.json").unlink()
        self.assertEqual(evidence_receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        self.reject([self.claim(source)])


if __name__ == "__main__":
    unittest.main()
