"""Retained response usage has bounded provenance and conservative freshness."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import context_observation as co


def complete(identifier="m1", **usage):
    return {"type": "assistant", "session_id": "s1", "parent_tool_use_id": None,
            "message": {"id": identifier, "model": "fixture-model", "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": "PRIVATE CONTENT"}],
                        "usage": {"input_tokens": 100, "output_tokens": 10, **usage}}}


class ContextObservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.file = self.root / "stdout.jsonl"

    def write(self, *events, suffix=b""):
        raw = b"".join(json.dumps(event).encode() + b"\n" for event in events) + suffix
        self.file.write_bytes(raw)
        return raw

    def test_complete_response_preserves_disjoint_counts_without_total(self):
        raw = self.write(complete(cache_read_input_tokens=300, cache_creation_input_tokens=40))
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "latest_completed_response")
        last = result["last_complete_response"]
        self.assertEqual([last[key] for key in co.COUNTS], [100, 10, 300, 40])
        self.assertEqual(last["source_line"], 1)
        self.assertIsNone(result["current_context_tokens"])
        self.assertIsNone(result["context_window_tokens"])
        self.assertNotIn("PRIVATE CONTENT", json.dumps(result))
        self.assertEqual(result["source"]["read_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["source"]["hash_scope"], "complete_file")

    def test_absent_caches_remain_unknown(self):
        self.write(complete())
        result = co.observe(self.root)
        self.assertIsNone(result["last_complete_response"]["cache_read_input_tokens"])
        self.assertIn("cache_creation_input_tokens=unknown", co.describe(result))

    def test_compaction_invalidates_and_new_complete_response_refreshes(self):
        compact = {"type": "system", "subtype": "compact_boundary", "session_id": "s1"}
        self.write(complete(), compact)
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "historical")
        self.assertEqual(result["reason"], "compaction_observed")
        self.write(complete(), compact, complete("m2", input_tokens=50))
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "latest_completed_response")
        self.assertEqual(result["last_complete_response"]["input_tokens"], 50)

    def test_duplicate_cannot_refresh_old_response_after_compaction(self):
        self.write(complete(), {"type": "system", "subtype": "compact_boundary"}, complete())
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "historical")
        self.assertEqual(result["counts"]["duplicates"], 1)
        self.assertEqual(result["counts"]["completed_responses"], 1)

    def test_compaction_start_invalidates_before_boundary_or_completion(self):
        compacting = {"type": "system", "subtype": "status", "status": "compacting", "session_id": "s1"}
        idle = {"type": "system", "subtype": "status", "status": None, "session_id": "s1"}
        for ending in ((), (idle,), (complete(),)):
            with self.subTest(ending=ending):
                self.write(complete(), compacting, *ending)
                result = co.observe(self.root)
                self.assertEqual(result["freshness"], "historical")
                self.assertEqual(result["reason"], "compaction_observed")
                self.assertEqual(result["last_complete_response"]["input_tokens"], 100)
        self.write(complete(), compacting, idle, complete("m2", input_tokens=50))
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "latest_completed_response")
        self.assertEqual(result["last_complete_response"]["input_tokens"], 50)

    def test_child_compaction_status_does_not_invalidate_parent(self):
        self.write(complete(), {"type": "system", "subtype": "status", "status": "compacting",
                                "parent_tool_use_id": "child-tool", "session_id": "child-session"})
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "latest_completed_response")
        self.assertEqual(result["counts"]["subagent_events"], 1)

    def test_conflicting_duplicate_keeps_original_only_as_history(self):
        self.write(complete(), complete(input_tokens=300))
        result = co.observe(self.root)
        self.assertEqual(result["reason"], "conflicting_duplicate_response")
        self.assertEqual(result["freshness"], "historical")
        self.assertEqual(result["last_complete_response"]["input_tokens"], 100)

    def test_error_and_zero_usage_do_not_replace_historical_response(self):
        for later in ({"type": "error"}, {"type": "result", "is_error": True},
                      complete("m2", input_tokens=0, output_tokens=0)):
            with self.subTest(later=later):
                self.write(complete(), later)
                result = co.observe(self.root)
                self.assertEqual(result["freshness"], "historical")
                self.assertEqual(result["last_complete_response"]["input_tokens"], 100)

    def test_invalid_counts_and_stop_metadata_are_not_measurements(self):
        for field in co.COUNTS:
            for value in (-1, 1.5, True, "50", 10**10):
                with self.subTest(field=field, value=value):
                    self.write(complete(**{field: value}))
                    self.assertIsNone(co.observe(self.root)["last_complete_response"])
        for reason in ([], {}, None, False, "max_tokens"):
            with self.subTest(reason=reason):
                event = complete()
                event["message"]["stop_reason"] = reason
                self.write(event)
                self.assertEqual(co.observe(self.root)["freshness"], "unknown")

    def test_fcc_null_stop_snapshots_are_not_promoted_by_final_aggregate(self):
        event = complete()
        event["message"]["stop_reason"] = None
        self.write(event, event, {"type": "result", "subtype": "success", "is_error": False,
                                 "usage": {"input_tokens": 3000, "output_tokens": 90},
                                 "modelUsage": {"fixture-model": {"contextWindow": 99999}}})
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "unknown")
        self.assertIsNone(result["last_complete_response"])
        self.assertIsNone(result["context_window_tokens"])
        self.assertEqual(result["counts"]["aggregate_results"], 1)

    def test_partial_stream_and_later_input_invalidate(self):
        for event in ({"type": "stream_event", "event": {"type": "message_start"}},
                      {"type": "user", "message": {"content": "PRIVATE CONTENT"}}):
            with self.subTest(event=event):
                self.write(complete(), event)
                self.assertEqual(co.observe(self.root)["freshness"], "historical")

    def test_session_and_model_switch_preserve_old_model_as_history(self):
        for event, reason in (({"type": "system", "subtype": "init", "session_id": "s2"}, "session_changed"),
                              ({"type": "system", "subtype": "init", "model": "next-model"}, "model_changed")):
            with self.subTest(event=event):
                self.write(complete(), event)
                result = co.observe(self.root)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["freshness"], "historical")
                self.assertEqual(result["last_complete_response"]["model"], "fixture-model")

    def test_first_explicit_session_invalidates_prior_unbound_usage(self):
        event = complete()
        del event["session_id"]
        self.write(event, {"type": "system", "subtype": "init", "session_id": "s2"})
        result = co.observe(self.root)
        self.assertEqual(result["reason"], "session_changed")
        self.assertEqual(result["freshness"], "historical")

    def test_first_explicit_model_invalidates_prior_unbound_usage(self):
        event = complete()
        del event["message"]["model"]
        init = {"type": "system", "subtype": "init", "session_id": "s1", "model": "next-model"}
        for ending in ((), (event,)):
            with self.subTest(ending=ending):
                self.write(event, init, *ending)
                result = co.observe(self.root)
                self.assertEqual(result["reason"], "model_changed")
                self.assertEqual(result["freshness"], "historical")
                self.assertEqual(result["model"], "next-model")
                self.assertIsNone(result["last_complete_response"]["model"])
        next_event = complete("m2")
        next_event["message"]["model"] = "next-model"
        self.write(event, init, next_event)
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "latest_completed_response")
        self.assertEqual(result["last_complete_response"]["model"], "next-model")

    def test_subagent_events_do_not_switch_parent_session(self):
        self.write(complete(), {"type": "system", "subtype": "compact_boundary",
                                "parent_tool_use_id": "child-tool", "session_id": "child-session"})
        result = co.observe(self.root)
        self.assertEqual(result["freshness"], "latest_completed_response")
        self.assertEqual(result["counts"]["subagent_events"], 1)

    def test_missing_model_is_not_inferred(self):
        event = complete()
        del event["message"]["model"]
        self.write(event)
        result = co.observe(self.root)
        self.assertIsNone(result["model"])
        self.assertIsNone(result["last_complete_response"]["model"])

    def test_incomplete_last_line_invalidates_prior_complete_usage(self):
        self.write(complete(), suffix=b'{"type":"result"}')
        result = co.observe(self.root)
        self.assertFalse(result["scan_complete"])
        self.assertEqual(result["reason"], "incomplete_last_line")
        self.assertEqual(result["freshness"], "historical")
        self.assertEqual(result["source"]["hash_scope"], "read_prefix")

    def test_malformed_json_duplicate_keys_and_nonfinite_counts_fail_closed(self):
        for raw in (b"{\n", b'{"type":"user","type":"result"}\n', b"\xff\n", b"[]\n",
                    b'{"type":"assistant","message":{"usage":{"input_tokens":NaN}}}\n'):
            with self.subTest(raw=raw):
                self.write(complete(), suffix=raw)
                result = co.observe(self.root)
                self.assertFalse(result["scan_complete"])
                self.assertEqual(result["reason"], "invalid_event")
                self.assertEqual(result["freshness"], "historical")

    def test_scan_limits_are_explicit_and_invalidate_history(self):
        raw = self.write(complete(), complete("m2"))
        first_size = len(raw.splitlines(keepends=True)[0])
        for bounds in ({"max_bytes": first_size}, {"max_events": 1}, {"max_line_bytes": 5}):
            with self.subTest(bounds=bounds):
                result = co.observe(self.root, **bounds)
                self.assertFalse(result["scan_complete"])
                self.assertEqual(result["reason"], "scan_limit_reached")
                self.assertNotEqual(result["freshness"], "latest_completed_response")
        for value in (0, -1, True, 1.5, co.MAX_EVENTS + 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                co.observe(self.root, max_events=value)

    def test_empty_and_estimate_only_streams_do_not_invent_zero(self):
        for events in ((), ({"type": "system", "thinking_tokens": 1234},)):
            self.write(*events)
            result = co.observe(self.root)
            self.assertEqual(result["freshness"], "unknown")
            self.assertIsNone(result["last_complete_response"])
            self.assertTrue(result["scan_complete"])

    def test_source_changed_during_read_is_incomplete(self):
        self.write(complete())
        feed = co.Observation.feed

        def changing(instance, event, line):
            feed(instance, event, line)
            with self.file.open("ab") as stream:
                stream.write(b"{}\n")

        with patch.object(co.Observation, "feed", changing):
            result = co.observe(self.root, max_events=1)
        self.assertFalse(result["scan_complete"])
        self.assertEqual(result["reason"], "source_changed_during_read")
        self.assertEqual(result["freshness"], "historical")

    def test_symlink_directories_files_and_nonregular_files_are_rejected(self):
        actual = self.root / "actual"
        actual.mkdir()
        (actual / "stdout.jsonl").write_bytes(b"")
        linked = self.root / "linked"
        linked.symlink_to(actual, target_is_directory=True)
        with self.assertRaises(OSError):
            co.observe(linked)
        self.file.symlink_to(actual / "stdout.jsonl")
        with self.assertRaises(OSError):
            co.observe(self.root)
        self.file.unlink()
        os.mkfifo(self.file)
        with self.assertRaises(ValueError):
            co.observe(self.root)
        with self.assertRaises(ValueError):
            co.observe(Path("relative"))

    def test_cli_human_json_and_incomplete_exit_status(self):
        self.write(complete())
        command = [sys.executable, str(ROOT / "bin/context-observation"), "--run-dir", str(self.root)]
        human = subprocess.run(command, text=True, capture_output=True, check=True)
        self.assertIn("Current context: unknown", human.stdout)
        structured = subprocess.run(command + ["--json"], text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(structured.stdout)["freshness"], "latest_completed_response")
        self.assertNotIn("PRIVATE CONTENT", human.stdout + structured.stdout)
        self.write(complete(), suffix=b"partial")
        incomplete = subprocess.run(command + ["--json"], text=True, capture_output=True)
        self.assertEqual(incomplete.returncode, 2)
        self.assertFalse(json.loads(incomplete.stdout)["scan_complete"])


if __name__ == "__main__":
    unittest.main()
