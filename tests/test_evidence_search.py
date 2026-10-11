"""Real-filesystem provenance, bounded retrieval, and stdio protocol checks."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("harness_evidence_tested", ROOT / "evidence/evidence_mcp.py")
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.work = self.base / "work"
        self.artifacts = self.base / "run-1"
        self.work.mkdir()
        self.artifacts.mkdir()
        self.session = evidence.Session(self.work, self.artifacts)

    def index(self, data, name="input.log"):
        (self.work / name).write_bytes(data)
        return self.session.call("evidence_index", {"path": name})

    def error(self, code, call, *args):
        with self.assertRaises(evidence.EvidenceError) as context:
            call(*args)
        self.assertEqual(context.exception.code, code)

    def test_launcher_rejects_invalid_explicit_interpreter_without_fallback(self):
        for selected in (str(self.base / "missing-python"), "", "python3", str(self.base)):
            with self.subTest(selected=selected):
                process = subprocess.run([str(ROOT / "evidence/evidence-mcp"), "check"],
                                         env={**os.environ, "HARNESS_EVIDENCE_PYTHON": selected},
                                         capture_output=True, text=True, timeout=10)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(process.stdout, "")
                self.assertIn("HARNESS_EVIDENCE_PYTHON", process.stderr)

    def test_launcher_uses_valid_explicit_interpreter_with_spaces(self):
        selected = self.base / "chosen python"
        selected.symlink_to(sys.executable)
        process = subprocess.run([str(ROOT / "evidence/evidence-mcp"), "check"],
                                 env={**os.environ, "HARNESS_EVIDENCE_PYTHON": str(selected)},
                                 cwd=self.base, capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(json.loads(process.stdout)["compatible"])

    def test_rare_tail_error_has_exact_content_hash_byte_and_line_provenance(self):
        prefix = ("正常 accepted event\n" * 45000).encode("utf-8")
        needle = "RARE_ERROR_9381 MQTT acknowledgement absent"
        data = prefix + needle.encode() + b"\nshutdown\n"
        indexed = self.index(data)
        self.assertEqual(indexed["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(indexed["source_bytes"], len(data))
        self.assertTrue(indexed["snapshot_complete"])
        self.assertNotIn("text", indexed)
        found = self.session.call("evidence_search", {"source_id": indexed["source_id"], "query": needle})
        self.assertEqual(found["total_matches"], 1)
        self.assertTrue(found["searched_complete_snapshot"])
        self.assertTrue(found["complete"])
        match = found["matches"][0]
        self.assertEqual((match["byte_start"], match["byte_end"]), (len(prefix), len(prefix) + len(needle)))
        self.assertEqual((match["line_start"], match["line_end"]), (45001, 45001))
        self.assertEqual(match["range_kind"], "query_match")
        self.assertEqual(match["containing_line"]["text"], needle + "\n")
        self.assertEqual(match["containing_line"]["byte_end"], len(prefix) + len(needle) + 1)
        excerpt = match["excerpt"]
        self.assertEqual(excerpt["text"].encode(), data[excerpt["byte_start"]:excerpt["byte_end"]])
        self.assertFalse(found["independent_acceptance"])
        self.assertTrue(found["untrusted_content"])

    def test_snapshot_is_immutable_after_source_changes_and_restart(self):
        indexed = self.index(b"original evidence\n")
        source_id = indexed["source_id"]
        (self.work / "input.log").write_text("replacement", encoding="utf-8")
        reopened = evidence.Session(self.work, self.artifacts)
        page = reopened.call("evidence_read", {"source_id": source_id})
        self.assertEqual(page["text"], "original evidence\n")
        updated = reopened.call("evidence_index", {"path": "input.log"})
        self.assertNotEqual(updated["source_id"], source_id)
        self.assertNotEqual(updated["sha256"], indexed["sha256"])
        repeated = reopened.call("evidence_index", {"path": "input.log"})
        self.assertEqual(repeated["source_id"], updated["source_id"])
        snapshot = self.artifacts / ".evidence" / (source_id + ".snapshot")
        self.assertEqual(stat.S_IMODE(snapshot.stat().st_mode), 0o400)

    def test_utf8_byte_pagination_roundtrips_and_rejects_split_offset(self):
        data = "A🙂é字\nB🙂\n".encode()
        indexed = self.index(data)
        source_id = indexed["source_id"]
        self.error("INVALID_OFFSET", self.session.call, "evidence_read", {"source_id": source_id, "offset": 2})
        self.error("INVALID_OFFSET", self.session.call, "evidence_search", {"source_id": source_id, "offset": 2, "query": "é"})
        pages, offset = [], 0
        while offset is not None:
            page = self.session.call("evidence_read", {"source_id": source_id, "offset": offset, "max_bytes": 4})
            self.assertLessEqual(len(page["text"].encode()), 4)
            self.assertEqual(page["text"].encode(), data[page["byte_start"]:page["byte_end"]])
            pages.append(page["text"])
            offset = page["next_offset"]
        self.assertEqual("".join(pages).encode(), data)
        self.assertTrue(page["complete"])
        eof = self.session.call("evidence_read", {"source_id": source_id, "offset": len(data)})
        self.assertEqual(eof["text"], "")
        self.assertIsNone(eof["line_start"])

    def test_literal_nonoverlapping_matching_has_honest_counts_and_pages(self):
        data = b"aaaa\n.*\n.*\nCASE\ncase\n"
        source_id = self.index(data)["source_id"]
        first = self.session.call("evidence_search", {"source_id": source_id, "query": "aa", "limit": 1})
        self.assertEqual(first["total_matches"], 2)
        self.assertTrue(first["truncated"])
        self.assertEqual(first["next_offset"], 2)
        second = self.session.call("evidence_search", {"source_id": source_id, "query": "aa", "limit": 1, "offset": 2})
        self.assertEqual(second["total_matches"], 1)
        self.assertFalse(second["searched_complete_snapshot"])
        self.assertFalse(second["truncated"])
        wildcard = self.session.call("evidence_search", {"source_id": source_id, "query": ".*"})
        self.assertEqual(wildcard["total_matches"], 2)
        case = self.session.call("evidence_search", {"source_id": source_id, "query": "CASE"})
        self.assertEqual(case["total_matches"], 1)
        missing = self.session.call("evidence_search", {"source_id": source_id, "query": "absent"})
        self.assertEqual(missing["matches"], [])
        self.assertTrue(missing["complete"])

    def test_excerpt_budget_returns_more_cursor_without_losing_matches(self):
        needle = "x" * 500
        source_id = self.index(((needle + "Y") * 20).encode())["source_id"]
        found, offset = [], 0
        while offset is not None:
            result = self.session.call("evidence_search", {"source_id": source_id, "query": needle, "limit": 20, "offset": offset})
            found.extend(match["byte_start"] for match in result["matches"])
            self.assertLessEqual(sum(len(match["excerpt"]["text"].encode()) +
                                     len(match["containing_line"].get("text", "").encode())
                                     for match in result["matches"]), evidence.MAX_EXCERPTS)
            offset = result["next_offset"]
        self.assertEqual(found, [501 * index for index in range(20)])

    def test_containing_line_separates_query_range_and_preserves_line_endings(self):
        prefix = "正常 prefix\n".encode()
        for ending in (b"\n", b"\r\n", b""):
            line = "2026-10-10 ERROR_9381 — missing acknowledgement".encode() + ending
            data = prefix + line + (b"following line\n" if ending else b"")
            source_id = self.index(data)["source_id"]
            result = self.session.call("evidence_search", {"source_id": source_id, "query": "ERROR_9381"})
            match = result["matches"][0]
            self.assertEqual(data[match["byte_start"]:match["byte_end"]], b"ERROR_9381")
            full = match["containing_line"]
            self.assertTrue(full["complete"])
            self.assertEqual(full["text"].encode(), line)
            self.assertEqual((full["byte_start"], full["byte_end"]), (len(prefix), len(prefix) + len(line)))
            self.assertEqual((full["line_start"], full["line_end"]), (2, 2))

    def test_containing_line_cap_counts_utf8_bytes_and_includes_terminator(self):
        for line, complete in (("é" * 255 + "X\n", True),
                               ("é" * 255 + "X\r\n", False),
                               ("x" * 511 + "X", True),
                               ("x" * 512 + "X", False)):
            source_id = self.index(line.encode())["source_id"]
            result = self.session.call("evidence_search", {"source_id": source_id, "query": "X"})
            full = result["matches"][0]["containing_line"]
            self.assertEqual(full["complete"], complete)
            if complete:
                self.assertEqual(full["text"], line)
                self.assertLessEqual(len(full["text"].encode()), evidence.MAX_CONTAINING_LINE)
            else:
                self.assertEqual(full, {"complete": False, "reason": "line_too_long"})

    def test_multiline_query_returns_no_misleading_complete_line(self):
        source_id = self.index(b"first error\nsecond detail\n")["source_id"]
        for query in ("error\nsecond", "error\n", "\n"):
            result = self.session.call("evidence_search", {"source_id": source_id, "query": query})
            for match in result["matches"]:
                self.assertEqual(match["containing_line"], {"complete": False, "reason": "multiline_match"})
                self.assertIn(query, match["excerpt"]["text"])

    def test_containing_line_text_shares_excerpt_budget_and_preserves_pagination(self):
        line = b"x" * 245 + b"ERROR" + b"y" * 245 + b"\n"
        source_id = self.index(line * 20)["source_id"]
        found, offset, pages = [], 0, 0
        while offset is not None:
            result = self.session.call("evidence_search", {"source_id": source_id, "query": "ERROR", "limit": 20, "offset": offset})
            returned = sum(len(match["excerpt"]["text"].encode()) + len(match["containing_line"]["text"].encode())
                           for match in result["matches"])
            self.assertLessEqual(returned, evidence.MAX_EXCERPTS)
            self.assertTrue(result["matches"])
            found.extend(match["containing_line"]["line_start"] for match in result["matches"])
            offset = result["next_offset"]
            pages += 1
        self.assertEqual(found, list(range(1, 21)))
        self.assertGreater(pages, 1)

    def test_empty_input_has_zero_lines_and_no_matches(self):
        indexed = self.index(b"")
        self.assertEqual(indexed["source_lines"], 0)
        result = self.session.call("evidence_search", {"source_id": indexed["source_id"], "query": "x"})
        self.assertEqual(result["total_matches"], 0)
        self.assertTrue(result["complete"])

    def test_complete_query_scan_does_not_claim_full_log_was_read(self):
        data = b"healthy\n" * 1000 + b"008888 ERROR packet=4819\n" + b"healthy\n" * 1000
        indexed = self.index(data)
        self.assertEqual(indexed["coverage"]["read_tool_bytes"], 0)
        self.assertEqual(indexed["coverage"]["returned_text_bytes"], 0)
        found = self.session.call("evidence_search", {"source_id": indexed["source_id"], "query": "ERROR"})
        self.assertTrue(found["searched_complete_snapshot"])
        self.assertTrue(found["matches_complete"])
        self.assertEqual(found["complete_scope"], "matches_in_requested_suffix")
        coverage = found["coverage"]
        self.assertEqual(coverage["scope"], "evidence_server_session")
        self.assertFalse(coverage["read_tool_complete"])
        self.assertEqual(coverage["read_tool_bytes"], 0)
        self.assertGreater(coverage["returned_text_bytes"], 0)
        self.assertLess(coverage["returned_text_bytes"], len(data))
        self.assertFalse(coverage["returned_text_complete"])
        self.assertEqual(coverage["next_unread_offset"], 0)
        self.assertEqual(coverage["review_complete"], "not_established")
        self.assertEqual(coverage["diagnosis_complete"], "not_established")

    def test_suffix_eof_and_empty_eof_pages_do_not_cover_unread_prefix(self):
        source_id = self.index(b"0123456789")["source_id"]
        eof = self.session.call("evidence_read", {"source_id": source_id, "offset": 10})
        self.assertEqual(eof["coverage"]["read_tool_bytes"], 0)
        self.assertFalse(eof["coverage"]["read_tool_complete"])
        self.assertFalse(eof["coverage"]["returned_text_complete"])
        suffix = self.session.call("evidence_read", {"source_id": source_id, "offset": 6})
        self.assertTrue(suffix["complete"])
        self.assertTrue(suffix["page_reaches_eof"])
        self.assertFalse(suffix["page_covers_snapshot"])
        self.assertFalse(suffix["read_complete_snapshot"])
        self.assertEqual(suffix["complete_scope"], "page_reaches_eof")
        self.assertEqual(suffix["coverage"]["read_tool_bytes"], 4)
        self.assertEqual(suffix["coverage"]["next_unread_offset"], 0)
        self.assertFalse(suffix["coverage"]["read_tool_complete"])

    def test_read_coverage_unions_overlapping_out_of_order_pages_and_preserves_gaps(self):
        source_id = self.index(b"0123456789abcdef")["source_id"]

        def read(offset, count=4):
            return self.session.call("evidence_read", {"source_id": source_id, "offset": offset, "max_bytes": count})

        read(12)
        read(0, 6)
        overlap = read(2)
        self.assertEqual(overlap["coverage"]["read_tool_bytes"], 10)
        self.assertEqual(overlap["coverage"]["next_unread_offset"], 6)
        self.assertFalse(overlap["coverage"]["read_tool_complete"])
        final = read(6, 6)
        self.assertFalse(final["page_reaches_eof"])
        self.assertFalse(final["page_covers_snapshot"])
        self.assertEqual(final["coverage"]["read_tool_bytes"], 16)
        self.assertTrue(final["coverage"]["read_tool_complete"])
        self.assertTrue(final["coverage"]["returned_text_complete"])
        self.assertIsNone(final["coverage"]["next_unread_offset"])
        self.assertEqual(final["coverage"]["review_complete"], "not_established")
        repeated = read(0, 16)
        self.assertEqual(repeated["coverage"], final["coverage"])
        self.assertTrue(repeated["page_covers_snapshot"])

    def test_search_can_return_all_small_source_text_without_a_read_tool_call(self):
        source_id = self.index(b"ERROR detail\n")["source_id"]
        result = self.session.call("evidence_search", {"source_id": source_id, "query": "ERROR"})
        self.assertTrue(result["coverage"]["returned_text_complete"])
        self.assertEqual(result["coverage"]["returned_text_bytes"], len(b"ERROR detail\n"))
        self.assertFalse(result["coverage"]["read_tool_complete"])
        self.assertEqual(result["coverage"]["read_tool_bytes"], 0)
        page = self.session.call("evidence_read", {"source_id": source_id, "max_bytes": 4})
        self.assertTrue(page["coverage"]["returned_text_complete"])
        self.assertFalse(page["coverage"]["read_tool_complete"])
        self.assertEqual(page["coverage"]["read_tool_bytes"], 4)
        self.assertEqual(page["coverage"]["next_unread_offset"], 4)

    def test_no_match_query_and_reindex_do_not_advance_text_coverage(self):
        data = b"healthy\n" * 1000
        source_id = self.index(data)["source_id"]
        for query in ("ERROR", "failure", "alarm"):
            result = self.session.call("evidence_search", {"source_id": source_id, "query": query})
            self.assertTrue(result["searched_complete_snapshot"])
            self.assertTrue(result["matches_complete"])
            self.assertEqual(result["coverage"]["returned_text_bytes"], 0)
            self.assertFalse(result["coverage"]["read_tool_complete"])
        self.assertEqual(self.index(data)["coverage"], result["coverage"])

    def test_empty_source_requires_explicit_read_before_read_coverage_is_complete(self):
        indexed = self.index(b"")
        self.assertFalse(indexed["coverage"]["read_tool_complete"])
        self.assertFalse(indexed["coverage"]["returned_text_complete"])
        self.assertEqual(indexed["coverage"]["next_unread_offset"], 0)
        found = self.session.call("evidence_search", {"source_id": indexed["source_id"], "query": "x"})
        self.assertEqual(found["coverage"], indexed["coverage"])
        page = self.session.call("evidence_read", {"source_id": indexed["source_id"]})
        self.assertTrue(page["coverage"]["read_tool_complete"])
        self.assertTrue(page["coverage"]["returned_text_complete"])
        self.assertEqual(page["coverage"]["read_tool_bytes"], 0)
        self.assertIsNone(page["coverage"]["next_unread_offset"])

    def test_coverage_isolated_by_source_and_reset_on_server_restart(self):
        first = self.index(b"first source", "first.txt")
        self.session.call("evidence_read", {"source_id": first["source_id"]})
        second = self.index(b"second source", "second.txt")
        self.assertEqual(second["coverage"]["read_tool_bytes"], 0)
        self.assertTrue(self.session.call("evidence_index", {"path": "first.txt"})["coverage"]["read_tool_complete"])
        changed = self.index(b"changed source", "first.txt")
        self.assertEqual(changed["coverage"]["read_tool_bytes"], 0)
        reopened = evidence.Session(self.work, self.artifacts)
        suffix = reopened.call("evidence_read", {"source_id": first["source_id"], "offset": 6})
        self.assertEqual(suffix["text"], "source")
        self.assertEqual(suffix["coverage"]["read_tool_bytes"], 6)
        self.assertFalse(suffix["coverage"]["read_tool_complete"])
        self.assertEqual(suffix["coverage"]["next_unread_offset"], 0)

    def test_utf8_coverage_counts_source_bytes_and_not_unicode_characters(self):
        data = "A🙂é字\nB🙂\n".encode()
        source_id = self.index(data)["source_id"]
        offset = 0
        while offset is not None:
            page = self.session.call("evidence_read", {"source_id": source_id, "offset": offset, "max_bytes": 4})
            self.assertEqual(page["coverage"]["read_tool_bytes"], page["byte_end"])
            offset = page["next_offset"]
        self.assertEqual(page["coverage"]["read_tool_bytes"], len(data))
        self.assertTrue(page["coverage"]["read_tool_complete"])
        self.assertIsNone(page["coverage"]["next_unread_offset"])

    def test_per_run_artifact_input_and_cross_run_isolation(self):
        (self.artifacts / "tool-output.txt").write_text("run evidence", encoding="utf-8")
        indexed = self.session.call("evidence_index", {"path": str(self.artifacts / "tool-output.txt")})
        other_root = self.base / "run-2"
        other_root.mkdir()
        other = evidence.Session(self.work, other_root)
        self.error("SOURCE_NOT_FOUND", other.call, "evidence_read", {"source_id": indexed["source_id"]})
        self.error("PATH_ESCAPE", other.call, "evidence_index", {"path": str(self.artifacts / "tool-output.txt")})
        shutil.copy2(self.artifacts / ".evidence" / (indexed["source_id"] + ".snapshot"), other_root / ".evidence")
        self.error("CORRUPT_SNAPSHOT", other.call, "evidence_read", {"source_id": indexed["source_id"]})

    def test_outside_paths_traversal_symlinks_and_fifo_are_rejected(self):
        outside = self.base / "outside.txt"
        outside.write_text("not scoped", encoding="utf-8")
        self.error("PATH_ESCAPE", self.session.call, "evidence_index", {"path": str(outside)})
        self.error("PATH_ESCAPE", self.session.call, "evidence_index", {"path": "../outside.txt"})
        (self.work / "link").symlink_to(outside)
        (self.work / "linked-dir").symlink_to(self.base, target_is_directory=True)
        for path in ("link", "linked-dir/outside.txt"):
            with self.subTest(path=path), self.assertRaises(OSError):
                self.session.call("evidence_index", {"path": path})
        os.mkfifo(self.work / "pipe")
        self.error("INVALID_FILE", self.session.call, "evidence_index", {"path": "pipe"})
        self.error("PATH_ESCAPE", self.session.call, "evidence_index", {"path": "."})

    def test_symlink_replacement_during_walk_cannot_escape_pinned_root(self):
        directory = self.work / "logs"
        directory.mkdir()
        (directory / "output.txt").write_text("authorized", encoding="utf-8")
        outside = self.base / "external"
        outside.mkdir()
        (outside / "output.txt").write_text("outside", encoding="utf-8")
        original_open = evidence.os.open

        def replacing_open(path, flags, *args, **kwargs):
            fd = original_open(path, flags, *args, **kwargs)
            if path == "logs":
                directory.rename(self.work / "moved-logs")
                directory.symlink_to(outside, target_is_directory=True)
            return fd

        with patch.object(evidence.os, "open", side_effect=replacing_open):
            result = self.session.call("evidence_index", {"path": "logs/output.txt"})
        page = self.session.call("evidence_read", {"source_id": result["source_id"]})
        self.assertEqual(page["text"], "authorized")

    def test_source_mutation_during_capture_fails_instead_of_claiming_complete(self):
        path = self.work / "changing.txt"
        path.write_bytes(b"initial\n")
        original_read = evidence.os.read
        changed = False

        def changing_read(fd, maximum):
            nonlocal changed
            result = original_read(fd, maximum)
            if not changed:
                changed = True
                path.write_bytes(b"replacement grows\n")
            return result

        with patch.object(evidence.os, "read", side_effect=changing_read):
            self.error("SOURCE_CHANGED", self.session.call, "evidence_index", {"path": "changing.txt"})
        self.assertFalse((self.artifacts / ".evidence").exists())

    def test_invalid_utf8_binary_and_oversized_files_never_create_partial_snapshots(self):
        for data, code in ((b"\xffinvalid", "INVALID_UTF8"), (b"binary\0value", "BINARY_INPUT")):
            (self.work / "input").write_bytes(data)
            self.error(code, self.session.call, "evidence_index", {"path": "input"})
        (self.work / "input").write_bytes(b"x" * 33)
        with patch.object(evidence, "MAX_FILE", 32):
            self.error("FILE_TOO_LARGE", self.session.call, "evidence_index", {"path": "input"})
        self.assertFalse((self.artifacts / ".evidence").exists())

    def test_store_limits_count_metadata_and_deduplicate_unchanged_sources(self):
        one = self.index(b"one")
        with patch.object(evidence, "MAX_SOURCES", 1):
            self.assertEqual(self.index(b"one")["source_id"], one["source_id"])
            self.error("STORE_LIMIT", self.index, b"two", "second.txt")
        with patch.object(evidence, "MAX_STORE", 1):
            self.error("STORE_LIMIT", self.index, b"three", "third.txt")

    def test_snapshot_and_metadata_tampering_fail_before_returning_text(self):
        indexed = self.index(b"provenance\n")
        snapshot = self.artifacts / ".evidence" / (indexed["source_id"] + ".snapshot")
        original = snapshot.read_bytes()
        snapshot.chmod(0o600)
        for replacement in (original[:-1] + b"x", original.replace(b"input.log", b"other.log")):
            snapshot.write_bytes(replacement)
            self.error("CORRUPT_SNAPSHOT", self.session.call, "evidence_read", {"source_id": indexed["source_id"]})

    def test_store_symlink_hardlink_permissions_and_recursive_index_are_rejected(self):
        indexed = self.index(b"stored")
        store = self.artifacts / ".evidence"
        snapshot = store / (indexed["source_id"] + ".snapshot")
        self.error("PATH_ESCAPE", self.session.call, "evidence_index", {"path": str(snapshot)})
        os.link(snapshot, self.base / "hardlink")
        self.error("UNSAFE_STORE", self.session.call, "evidence_read", {"source_id": indexed["source_id"]})
        (self.base / "hardlink").unlink()
        snapshot.chmod(0o644)
        self.error("UNSAFE_STORE", self.session.call, "evidence_read", {"source_id": indexed["source_id"]})
        snapshot.unlink()
        snapshot.symlink_to(self.work / "input.log")
        with self.assertRaises(OSError):
            self.session.call("evidence_read", {"source_id": indexed["source_id"]})
        store.rename(self.artifacts / "old-store")
        store.symlink_to(self.artifacts / "old-store", target_is_directory=True)
        with self.assertRaises(OSError):
            self.session.call("evidence_read", {"source_id": indexed["source_id"]})

    def test_strict_arguments_reject_booleans_unknown_keys_path_ids_and_large_queries(self):
        source_id = self.index(b"test")["source_id"]
        invalid = [
            ("evidence_index", {"path": "input.log", "destination": "/tmp/copy"}),
            ("evidence_read", {"source_id": "../escape"}),
            ("evidence_read", {"source_id": source_id, "offset": True}),
            ("evidence_read", {"source_id": source_id, "max_bytes": 3}),
            ("evidence_search", {"source_id": source_id, "query": "é" * 257}),
            ("evidence_search", {"source_id": source_id, "query": ""}),
            ("evidence_search", {"source_id": source_id, "query": "test", "limit": True}),
        ]
        for name, args in invalid:
            with self.subTest(name=name, args=args), self.assertRaises(evidence.EvidenceError):
                self.session.call(name, args)
        self.error("INVALID_OFFSET", self.session.call, "evidence_read", {"source_id": source_id, "offset": 5})

    def test_session_call_and_serialized_output_budgets(self):
        source_id = self.index(b"x" * 200)["source_id"]
        original_bytes = self.session.output_bytes
        with patch.object(evidence, "SESSION_OUTPUT", self.session.output_bytes + 10):
            self.error("SESSION_LIMIT", self.session.call, "evidence_read", {"source_id": source_id})
        self.assertEqual(self.session.output_bytes, original_bytes)
        page = self.session.call("evidence_read", {"source_id": source_id, "offset": 196})
        self.assertEqual(page["coverage"]["read_tool_bytes"], 4)
        self.assertFalse(page["coverage"]["read_tool_complete"])
        with patch.object(evidence, "SESSION_CALLS", self.session.calls):
            self.error("SESSION_LIMIT", self.session.call, "evidence_read", {"source_id": source_id})

    def test_rejected_wire_response_does_not_commit_coverage_or_output_budget(self):
        source_id = self.index(b"x" * 4000)["source_id"]
        server = evidence.Server()
        server.session = self.session
        before = self.session.output_bytes
        with patch.object(evidence, "MAX_RESPONSE", 1500):
            response = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "evidence_read", "arguments": {"source_id": source_id}}})
        self.assertTrue(response["result"]["isError"])
        self.assertEqual(json.loads(response["result"]["content"][0]["text"])["code"], "OUTPUT_LIMIT")
        self.assertEqual(self.session.output_bytes, before)
        page = self.session.call("evidence_read", {"source_id": source_id, "offset": 3996})
        self.assertEqual(page["coverage"]["read_tool_bytes"], 4)
        self.assertEqual(page["coverage"]["returned_text_bytes"], 4)
        self.assertFalse(page["coverage"]["read_tool_complete"])

    def test_stdio_check_catalog_invalid_json_and_bounded_requests(self):
        script = [sys.executable, str(ROOT / "evidence/evidence_mcp.py")]
        checked = subprocess.run(script + ["check"], check=True, capture_output=True, text=True, env={})
        self.assertTrue(json.loads(checked.stdout)["compatible"])
        requests = [
            '{"jsonrpc":"2.0","id":1,"method":"initialize"}',
            '{"jsonrpc":"2.0","method":"notifications/initialized"}',
            '{"jsonrpc":"2.0","id":2,"method":"tools/list"}',
            '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"evidence_index","arguments":{"path":"input.log"}}}',
            '{"jsonrpc":"2.0","id":4,"id":5,"method":"ping"}',
        ]
        process = subprocess.run(script, input="\n".join(requests) + "\n", check=True, capture_output=True, text=True, env={})
        results = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(len(results), 4)
        self.assertEqual({tool["name"] for tool in results[1]["result"]["tools"]}, set(evidence.CATALOG))
        self.assertEqual(json.loads(results[2]["result"]["content"][0]["text"])["code"], "MISSING_ROOTS")
        self.assertEqual(results[3]["error"]["code"], -32700)
        long_request = subprocess.run(script, input=b"x" * (evidence.MAX_REQUEST + 1), capture_output=True)
        self.assertEqual(long_request.returncode, 2)
        self.assertIn(b"Request exceeds", long_request.stdout)

    def test_control_heavy_output_is_bounded_on_the_wire(self):
        source_id = self.index(b"\x01" * evidence.MAX_READ)["source_id"]
        server = evidence.Server()
        server.session = self.session
        response = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": "evidence_read", "arguments": {"source_id": source_id, "max_bytes": evidence.MAX_READ}}})
        self.assertLessEqual(len(evidence.encode(response)), evidence.MAX_RESPONSE)
        self.assertFalse(response["result"]["isError"])

    def test_real_stdio_roundtrip_uses_run_context_and_returns_exact_evidence(self):
        (self.work / "trace.txt").write_text("正常\nrare failure\n", encoding="utf-8")
        environment = {**os.environ, "CLAUDE_HARNESS_WORKDIR": str(self.work),
                       "CLAUDE_HARNESS_ARTIFACT_DIR": str(self.artifacts)}
        process = subprocess.Popen([sys.executable, str(ROOT / "evidence/evidence_mcp.py")],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env=environment)
        try:
            def call(number, name, arguments):
                process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": "tools/call",
                                                "params": {"name": name, "arguments": arguments}}) + "\n")
                process.stdin.flush()
                response = json.loads(process.stdout.readline())
                self.assertFalse(response["result"]["isError"])
                return json.loads(response["result"]["content"][0]["text"])

            indexed = call(1, "evidence_index", {"path": "trace.txt"})
            found = call(2, "evidence_search", {"source_id": indexed["source_id"], "query": "rare failure"})
            self.assertEqual(found["total_matches"], 1)
            self.assertEqual(found["matches"][0]["byte_start"], 7)
            self.assertEqual(found["matches"][0]["line_start"], 2)
            process.stdin.close()
            process.wait(timeout=5)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(process.stderr.read(), "")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()


if __name__ == "__main__":
    unittest.main()
