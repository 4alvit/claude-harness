"""Receipt-derived payload accounting without model or delivery claims."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import evidence_receipts as receipts

spec = importlib.util.spec_from_file_location("usage_evidence_test", ROOT / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


def payload_size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":")).encode("utf-8"))


class EvidenceUsageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work, self.artifacts = self.root / "work", self.root / "artifacts"
        self.work.mkdir()
        self.artifacts.mkdir()
        self.path = self.work / "source.txt"
        self.path.write_text("0123456789abcdef\n", encoding="utf-8")
        self.session = evidence.Session(self.work, self.artifacts)

    def index(self):
        return self.session.call("evidence_index", {"path": "source.txt"})

    def usage(self):
        inspection = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(inspection["status"], "verified", inspection)
        self.assertFalse(inspection["narrative_verified"])
        self.assertFalse(inspection["independently_accepted"])
        return inspection["usage"]

    def test_index_accounts_payload_without_returned_source_text(self):
        indexed = self.index()
        self.assertEqual(self.usage(), {
            "scope": "verified_evidence_receipts", "admitted_responses": 1,
            "responses_by_tool": {"evidence_index": 1},
            "canonical_payload_utf8_bytes": payload_size(indexed),
            "unique_returned_source_bytes": 0, "source_identity_count": 1,
            "session_count": 1, "delivery_acknowledged": False,
            "repetition": {"scope": "consecutive_admitted_responses_per_session",
                           "repeated_response_count": 0, "longest_identical_run": 1,
                           "advisory": None, "task_progress_inferred": False},
            "model_tokens_measured": False,
        })
        # Accounting is host output; worker payloads and stored receipt v1 stay unchanged.
        self.assertNotIn("usage", indexed)
        record = self.artifacts / receipts.RECEIPT_DIRECTORY / self.session.receipt_session / "0001.json"
        saved = json.loads(record.read_bytes())
        self.assertEqual(saved["version"], 1)
        self.assertNotIn("usage", saved)

    def test_unicode_and_escaping_count_actual_canonical_utf8_payload(self):
        content = 'Привет 🙂 "quoted"\nback\\slash\tend\n'
        self.path.write_text(content, encoding="utf-8")
        indexed = self.index()
        read = self.session.call("evidence_read", {"source_id": indexed["source_id"]})
        usage = self.usage()
        self.assertEqual(usage["canonical_payload_utf8_bytes"], payload_size(indexed) + payload_size(read))
        self.assertEqual(usage["canonical_payload_utf8_bytes"], self.session.output_bytes)
        self.assertEqual(usage["unique_returned_source_bytes"], len(content.encode("utf-8")))
        self.assertGreater(payload_size(read), len(json.dumps(read, ensure_ascii=False,
                               sort_keys=True, separators=(",", ":"))))

    def test_repeated_and_overlapping_reads_increase_payload_not_unique_bytes(self):
        indexed = self.index()
        arguments = {"source_id": indexed["source_id"], "max_bytes": 8}
        first = self.session.call("evidence_read", arguments)
        repeated = self.session.call("evidence_read", arguments)
        overlap = self.session.call("evidence_read", {**arguments, "offset": 4})
        usage = self.usage()
        self.assertEqual(usage["admitted_responses"], 4)
        self.assertEqual(usage["responses_by_tool"], {"evidence_index": 1, "evidence_read": 3})
        self.assertEqual(usage["unique_returned_source_bytes"], 12)
        self.assertEqual(usage["canonical_payload_utf8_bytes"],
                         sum(map(payload_size, (indexed, first, repeated, overlap))))

    def test_identical_read_chain_is_advisory_without_source_or_argument_text(self):
        indexed = self.index()
        arguments = {"source_id": indexed["source_id"], "max_bytes": 8}
        for _ in range(4):
            self.session.call("evidence_read", arguments)
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["repeated_response_count"], 3)
        self.assertEqual(repetition["longest_identical_run"], 4)
        self.assertEqual(repetition["advisory"], "inspect_repeated_evidence")
        self.assertFalse(repetition["task_progress_inferred"])
        self.assertNotIn(indexed["source_id"], json.dumps(repetition))
        self.assertNotIn("01234567", json.dumps(repetition))
        self.assertEqual(self.usage()["unique_returned_source_bytes"], 8)

    def test_other_admitted_calls_break_chain_instead_of_cumulative_repetition(self):
        indexed = self.index()
        read = {"source_id": indexed["source_id"], "max_bytes": 8}
        for _ in range(4):
            self.session.call("evidence_read", read)
            self.session.call("evidence_search", {"source_id": indexed["source_id"], "query": "89"})
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["repeated_response_count"], 0)
        self.assertEqual(repetition["longest_identical_run"], 1)
        self.assertIsNone(repetition["advisory"])

    def test_json_argument_order_does_not_hide_identical_responses(self):
        indexed = self.index()
        for arguments in ({"source_id": indexed["source_id"], "max_bytes": 8},
                          {"max_bytes": 8, "source_id": indexed["source_id"]},
                          {"source_id": indexed["source_id"], "max_bytes": 8}):
            self.session.call("evidence_read", arguments)
        self.assertEqual(self.usage()["repetition"]["longest_identical_run"], 3)

    def test_changed_snapshot_resets_same_argument_chain(self):
        self.index()
        self.index()
        self.path.write_text("different source bytes\n", encoding="utf-8")
        self.index()
        self.index()
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["repeated_response_count"], 2)
        self.assertEqual(repetition["longest_identical_run"], 2)
        self.assertIsNone(repetition["advisory"])

    def test_different_saved_arguments_break_chain_even_with_identical_results(self):
        indexed = self.index()
        responses = []
        for maximum in (4096, 8192, 4096):
            responses.append(self.session.call("evidence_read", {
                "source_id": indexed["source_id"], "max_bytes": maximum}))
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(responses[1], responses[2])
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["repeated_response_count"], 0)
        self.assertEqual(repetition["longest_identical_run"], 1)

    def test_explicit_default_and_omitted_default_have_same_saved_identity(self):
        indexed = self.index()
        for defaults in ({}, {"offset": 0, "max_bytes": 4096}, {}):
            self.session.call("evidence_read", {"source_id": indexed["source_id"], **defaults})
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["repeated_response_count"], 2)
        self.assertEqual(repetition["longest_identical_run"], 3)

    def test_separate_sessions_never_join_identical_response_chains(self):
        indexed = self.index()
        other = evidence.Session(self.work, self.artifacts)
        for session in (self.session, other):
            for _ in range(2):
                session.call("evidence_read", {"source_id": indexed["source_id"], "max_bytes": 8})
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["repeated_response_count"], 2)
        self.assertEqual(repetition["longest_identical_run"], 2)
        self.assertIsNone(repetition["advisory"])

    def test_nonpersisted_failed_attempt_does_not_claim_a_break_in_admitted_chain(self):
        indexed = self.index()
        read = {"source_id": indexed["source_id"], "max_bytes": 8}
        self.session.call("evidence_read", read)
        with self.assertRaises(evidence.EvidenceError):
            self.session.call("evidence_read", {**read, "max_bytes": 3})
        self.session.call("evidence_read", read)
        repetition = self.usage()["repetition"]
        self.assertEqual(repetition["scope"], "consecutive_admitted_responses_per_session")
        self.assertEqual(repetition["longest_identical_run"], 2)

    def test_search_excerpt_and_containing_line_are_deduplicated(self):
        indexed = self.index()
        search = self.session.call("evidence_search", {"source_id": indexed["source_id"], "query": "789"})
        match = search["matches"][0]
        self.assertTrue(match["containing_line"]["complete"])
        self.assertEqual(match["containing_line"]["text"], match["excerpt"]["text"])
        self.assertEqual(self.usage()["unique_returned_source_bytes"], self.path.stat().st_size)
        self.assertEqual(self.usage()["responses_by_tool"], {"evidence_index": 1, "evidence_search": 1})
        self.assertFalse(search["coverage"]["read_tool_complete"])

    def test_disjoint_out_of_order_pages_do_not_count_the_gap(self):
        indexed = self.index()
        for offset in (8, 0, 8):
            self.session.call("evidence_read", {"source_id": indexed["source_id"],
                                               "offset": offset, "max_bytes": 4})
        self.assertEqual(self.usage()["unique_returned_source_bytes"], 8)

    def test_changed_snapshot_at_same_path_has_separate_identity(self):
        indexed = self.index()
        original_size = self.path.stat().st_size
        self.session.call("evidence_read", {"source_id": indexed["source_id"]})
        self.path.write_text("changed\n", encoding="utf-8")
        changed = self.index()
        self.assertNotEqual(indexed["source_id"], changed["source_id"])
        self.session.call("evidence_read", {"source_id": changed["source_id"]})
        self.assertEqual(self.usage()["source_identity_count"], 2)
        self.assertEqual(self.usage()["unique_returned_source_bytes"], original_size + 8)

    def test_rejected_calls_and_failed_receipt_persistence_are_not_counted(self):
        indexed = self.index()
        before = self.usage()
        arguments = {"source_id": indexed["source_id"]}
        with self.assertRaises(RuntimeError):
            self.session.call("evidence_read", arguments,
                              admit=lambda _: (_ for _ in ()).throw(RuntimeError("not admitted")))
        with patch.object(receipts, "record_response", side_effect=receipts.EvidenceVerificationError("FAILED", "test")):
            with self.assertRaises(evidence.EvidenceError):
                self.session.call("evidence_read", arguments)
        with self.assertRaises(evidence.EvidenceError):
            self.session.call("evidence_read", {**arguments, "max_bytes": 3})
        self.assertEqual(self.usage(), before)
        self.assertGreater(self.session.calls, before["admitted_responses"])

    def test_cross_session_union_does_not_promote_claim_coverage(self):
        indexed = self.index()
        source_id = indexed["source_id"]
        self.session.call("evidence_read", {"source_id": source_id, "max_bytes": 8})
        other = evidence.Session(self.work, self.artifacts)
        other.call("evidence_read", {"source_id": source_id, "offset": 4})
        inspection = receipts.inspect_evidence(self.artifacts)
        usage = inspection["usage"]
        self.assertEqual(usage["session_count"], 2)
        self.assertEqual(usage["source_identity_count"], 1)
        self.assertEqual(usage["admitted_responses"], 3)
        self.assertEqual(usage["canonical_payload_utf8_bytes"], self.session.output_bytes + other.output_bytes)
        self.assertEqual(usage["unique_returned_source_bytes"], self.path.stat().st_size)
        self.assertTrue(all(not source["coverage"]["read_tool_complete"] for source in inspection["sources"]))
        with self.assertRaises(receipts.EvidenceVerificationError) as caught:
            receipts.verify_evidence_report(self.artifacts, [{"source_id": source_id, "read_complete": True, "citations": []}])
        self.assertEqual(caught.exception.code, "EVIDENCE_SESSION_UNVERIFIED")

    def test_identical_bytes_under_distinct_source_identities_count_separately(self):
        indexed = self.index()
        self.session.call("evidence_read", {"source_id": indexed["source_id"]})
        (self.work / "copy.txt").write_bytes(self.path.read_bytes())
        copied = self.session.call("evidence_index", {"path": "copy.txt"})
        self.assertNotEqual(indexed["source_id"], copied["source_id"])
        self.session.call("evidence_read", {"source_id": copied["source_id"]})
        self.assertEqual(self.usage()["source_identity_count"], 2)
        self.assertEqual(self.usage()["unique_returned_source_bytes"], 2 * self.path.stat().st_size)

    def test_unavailable_and_corrupt_receipts_do_not_report_zero_usage(self):
        missing = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(missing["status"], "unavailable")
        self.assertIsNone(missing["usage"])
        self.index()
        record = self.artifacts / receipts.RECEIPT_DIRECTORY / self.session.receipt_session / "0001.json"
        record.chmod(0o600)
        record.write_text("{}", encoding="utf-8")
        record.chmod(0o400)
        invalid = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(invalid["status"], "invalid")
        self.assertIsNone(invalid["usage"])

    def test_claim_verification_and_reinspection_use_same_replayed_usage(self):
        indexed = self.index()
        self.session.call("evidence_read", {"source_id": indexed["source_id"]})
        claims = [{"source_id": indexed["source_id"], "read_complete": True, "citations": []}]
        verified = receipts.verify_evidence_report(self.artifacts, claims)
        self.assertTrue(verified["claims_verified"])
        self.assertFalse(verified["narrative_verified"])
        self.assertFalse(verified["independently_accepted"])
        self.assertEqual(verified["usage"], self.usage())
        self.assertEqual(verified["usage"]["admitted_responses"], 2)

    def test_missing_replay_counters_fail_closed_instead_of_defaulting_to_zero(self):
        self.index()
        states = receipts._verified(self.artifacts)
        del states[0]["usage"]
        with patch.object(receipts, "_verified", return_value=states):
            invalid = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(invalid["status"], "invalid")
        self.assertIsNone(invalid["usage"])


if __name__ == "__main__":
    unittest.main()
