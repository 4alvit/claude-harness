"""Admitted-response persistence, bounded replay and fail-closed filesystem checks."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import evidence_receipts as receipts

spec = importlib.util.spec_from_file_location("receipt_evidence_test", ROOT / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.work, self.artifacts = self.root / "work", self.root / "artifacts"
        self.work.mkdir()
        self.artifacts.mkdir()
        (self.work / "log.txt").write_text("first\n008888 ERROR packet=4819\nlast\n", encoding="utf-8")
        self.session = evidence.Session(self.work, self.artifacts)
        self.indexed = self.session.call("evidence_index", {"path": "log.txt"})
        self.source_id = self.indexed["source_id"]
        self.directory = self.artifacts / receipts.RECEIPT_DIRECTORY / self.session.receipt_session

    def read(self):
        return self.session.call("evidence_read", {"source_id": self.source_id})

    def test_admitted_receipts_are_private_chained_and_replay_without_source(self):
        self.read()
        first = json.loads((self.directory / "0001.json").read_bytes())
        second = json.loads((self.directory / "0002.json").read_bytes())
        self.assertIsNone(first["previous_sha256"])
        self.assertEqual(second["previous_sha256"], receipts.digest((self.directory / "0001.json").read_bytes()))
        for name in ("0001.json", "0002.json", "head.json"):
            self.assertEqual(stat.S_IMODE((self.directory / name).stat().st_mode), 0o400)
        shutil.rmtree(self.work)
        with patch.object(os, "mkdir", side_effect=AssertionError("verification must not create directories")):
            inspected = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(inspected["status"], "verified")
        self.assertTrue(inspected["sources"][0]["coverage"]["read_tool_complete"])
        self.assertFalse(inspected["narrative_verified"])
        self.assertFalse(inspected["independently_accepted"])

    def test_repeated_verification_does_not_grow_module_search_path(self):
        original = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), original))
        library_root = str(ROOT / "lib")
        sys.path[:] = [entry for entry in sys.path if entry != library_root]
        claims = [{"source_id": self.source_id, "read_complete": False, "citations": []}]
        for _ in range(5):
            self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "verified")
            self.assertTrue(receipts.verify_evidence_report(self.artifacts, claims)["claims_verified"])
        self.assertEqual(sys.path.count(library_root), 1)
        self.assertEqual(len(sys.path), len([entry for entry in original if entry != library_root]) + 1)

    def test_rejected_admission_and_failed_persistence_do_not_count(self):
        before = self.session.output_bytes
        with self.assertRaises(RuntimeError):
            self.session.call("evidence_read", {"source_id": self.source_id},
                              admit=lambda _: (_ for _ in ()).throw(RuntimeError("too large")))
        self.assertEqual(self.session.receipt_sequence, 1)
        self.assertEqual(self.session.output_bytes, before)
        with patch.object(receipts, "record_response", side_effect=receipts.EvidenceVerificationError("TEST_FAILURE", "No receipt")):
            with self.assertRaises(evidence.EvidenceError):
                self.read()
        self.assertEqual(self.session.receipt_sequence, 1)
        self.assertEqual(self.session.output_bytes, before)
        self.assertFalse(receipts.inspect_evidence(self.artifacts)["sources"][0]["coverage"]["read_tool_complete"])

    def test_storage_budget_rejection_does_not_publish_or_count_read(self):
        with patch.object(receipts, "MAX_RECEIPT_BYTES", 1):
            with self.assertRaises(evidence.EvidenceError):
                self.read()
        self.assertEqual(self.session.receipt_sequence, 1)
        self.assertFalse((self.directory / "0002.json").exists())
        self.assertFalse(receipts.inspect_evidence(self.artifacts)["sources"][0]["coverage"]["read_tool_complete"])

    def test_deleted_tail_changed_head_and_extra_record_fail_closed(self):
        self.read()
        tail = (self.directory / "0002.json").read_bytes()
        (self.directory / "0002.json").unlink()
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        (self.directory / "0002.json").write_bytes(tail)
        (self.directory / "0002.json").chmod(0o400)
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "verified")
        (self.directory / "0003.json").write_bytes(tail)
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")

    def test_missing_snapshot_directory_is_not_recreated(self):
        shutil.rmtree(self.artifacts / ".evidence")
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        self.assertFalse((self.artifacts / ".evidence").exists())

    def test_receipt_hardlinks_symlinks_and_public_permissions_rejected(self):
        path = self.directory / "0001.json"
        raw = path.read_bytes()
        os.link(path, self.root / "alias")
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        (self.root / "alias").unlink()
        path.chmod(0o644)
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        path.unlink()
        (self.root / "outside").write_bytes(raw)
        path.symlink_to(self.root / "outside")
        self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")

    def test_replay_shares_cached_snapshot_across_sessions_and_enforces_output_budget(self):
        self.read()
        other = evidence.Session(self.work, self.artifacts)
        other.call("evidence_read", {"source_id": self.source_id})
        original_load = evidence.Session.load
        calls = []
        def load(session, source_id, directory):
            calls.append(source_id)
            return original_load(session, source_id, directory)
        with patch.object(receipts, "_adapter", return_value=evidence), patch.object(evidence.Session, "load", load):
            inspected = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(inspected["status"], "verified")
        self.assertEqual(calls, [self.source_id])
        self.assertEqual(len(inspected["sessions"]), 2)
        with patch.object(receipts, "_adapter", return_value=evidence), patch.object(evidence, "SESSION_OUTPUT", 1):
            self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")

    def test_receipt_storage_cannot_be_recursively_indexed(self):
        with self.assertRaises(evidence.EvidenceError) as caught:
            self.session.call("evidence_index", {"path": str(self.directory / "0001.json")})
        self.assertEqual(caught.exception.code, "PATH_ESCAPE")

    def test_verified_claims_cannot_be_made_from_index_without_returned_text(self):
        with self.assertRaises(receipts.EvidenceVerificationError) as caught:
            receipts.verify_claims(self.artifacts, [{"source_id": self.source_id, "read_complete": False,
                "citations": [{"byte_start": 0, "byte_end": 5, "quote": "first"}]}])
        self.assertEqual(caught.exception.code, "FALSE_EVIDENCE_CITATION")

    def test_report_uses_one_receipt_state_for_inspection_and_claims(self):
        before = receipts._verified(self.artifacts)
        self.read()
        after = receipts._verified(self.artifacts)
        claims = [{"source_id": self.source_id, "read_complete": False, "citations": []}]
        with patch.object(receipts, "_verified", side_effect=[before, after]) as replay:
            verified = receipts.verify_evidence_report(self.artifacts, claims)
        replay.assert_called_once_with(self.artifacts)
        self.assertTrue(verified["claims_verified"])
        self.assertFalse(verified["sources"][0]["coverage"]["read_tool_complete"])
        self.assertFalse(verified["claims"][0]["coverage"]["read_tool_complete"])
        self.assertFalse(verified["narrative_verified"])

    def test_report_fails_if_session_appears_during_receipt_replay(self):
        listdir = os.listdir
        calls = 0
        def changed(fd):
            nonlocal calls
            calls += 1
            values = listdir(fd)
            if calls == 3:
                values.append("a" * 32)
            return values
        with patch.object(os, "listdir", side_effect=changed):
            self.assertEqual(receipts.inspect_evidence(self.artifacts)["status"], "invalid")
        self.assertEqual(calls, 3)

    def test_range_only_citation_derives_exact_quote_including_newline(self):
        self.read()
        citation = {"byte_start": 6, "byte_end": 31}
        claims = [{"source_id": self.source_id, "read_complete": True, "citations": [citation]}]
        canonical = receipts.verify_claims(self.artifacts, claims)[0]["citations"][0]
        self.assertEqual(canonical, {**citation, "quote": "008888 ERROR packet=4819\n",
                                     "line_start": 2, "line_end": 2})
        self.assertNotIn("quote", citation)
        citation["quote"] = "008888 ERROR packet=4819"
        with self.assertRaises(receipts.EvidenceVerificationError) as caught:
            receipts.verify_claims(self.artifacts, claims)
        self.assertEqual(caught.exception.code, "FALSE_EVIDENCE_CITATION")

    def test_range_only_citation_rejects_split_utf8_and_oversized_quotes(self):
        text = "🙂" + "x" * 2049
        (self.work / "log.txt").write_text(text, encoding="utf-8")
        new_id = self.session.call("evidence_index", {"path": "log.txt"})["source_id"]
        self.session.call("evidence_read", {"source_id": new_id})
        for start, end in ((1, 4), (0, 3), (4, 2053)):
            claims = [{"source_id": self.source_id, "read_complete": False, "citations": []},
                      {"source_id": new_id, "read_complete": True,
                       "citations": [{"byte_start": start, "byte_end": end}]}]
            with self.subTest(start=start, end=end), self.assertRaises(receipts.EvidenceVerificationError) as caught:
                receipts.verify_claims(self.artifacts, claims)
            self.assertEqual(caught.exception.code, "INVALID_EVIDENCE_CITATION")

    def test_compact_range_claims_cannot_expand_past_canonical_export_limit(self):
        artifacts = self.root / "large-quotation-artifacts"
        artifacts.mkdir()
        session = evidence.Session(self.work, artifacts)
        claims = []
        text = "🙂" * 2048
        for name in ("one.txt", "two.txt"):
            (self.work / name).write_text(text, encoding="utf-8")
            source_id = session.call("evidence_index", {"path": name})["source_id"]
            session.call("evidence_read", {"source_id": source_id, "max_bytes": 8192})
            claims.append({"source_id": source_id, "read_complete": True,
                           "citations": [{"byte_start": 0, "byte_end": 8192} for _ in range(16)]})
        self.assertLess(len(receipts.encoded(claims)), 4096)
        self.assertEqual(receipts.inspect_evidence(artifacts)["status"], "verified")
        for verify in (receipts.verify_claims, receipts.verify_evidence_report):
            with self.subTest(verify=verify.__name__), self.assertRaises(receipts.EvidenceVerificationError) as caught:
                verify(artifacts, claims)
            self.assertEqual(caught.exception.code, "EVIDENCE_EXPORT_TOO_LARGE")
            self.assertNotIn(text, str(caught.exception))
        for claim in claims:
            claim["citations"] = claim["citations"][:1]
        smaller = receipts.verify_evidence_report(artifacts, claims)
        self.assertLessEqual(len(receipts.encoded(smaller)), receipts.MAX_EXPORT_BYTES)
        self.assertEqual(smaller["claims"][0]["citations"][0]["quote"], text)

    def test_inspection_with_repeated_long_paths_returns_small_invalid_export(self):
        state = receipts._verified(self.artifacts)[0]
        source = state["sources"][self.source_id]
        states = [{**state, "session_id": f"{session:032x}", "sources": {
            f"{index:064x}": {**source, "source_path": "/" + "private-path/" * 250}
            for index in range(32)}} for session in range(4)]
        self.assertGreater(len(receipts.encoded(receipts._inspection(states))), receipts.MAX_EXPORT_BYTES)
        with patch.object(receipts, "_verified", return_value=states):
            inspected = receipts.inspect_evidence(self.artifacts)
        self.assertEqual(inspected["status"], "invalid")
        self.assertEqual(inspected["code"], "EVIDENCE_EXPORT_TOO_LARGE")
        self.assertEqual(inspected["sources"], [])
        self.assertEqual(inspected["sessions"], [])
        self.assertLess(len(receipts.encoded(inspected)), 1024)
        self.assertNotIn("private-path", inspected["error"])


if __name__ == "__main__":
    unittest.main()
