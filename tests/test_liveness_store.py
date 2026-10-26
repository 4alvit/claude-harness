"""Conserved replay budgets and owned request closure, using local fixtures."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import liveness_store as store

MODEL = "custom_test/example-model"
NONCE = "1" * 32
SECOND_NONCE = "2" * 32


class LivenessStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.run = self.root / ".runs" / "run-1"
        self.run.mkdir(parents=True)

    def prepare(self, binding=None, *, run_id="run-1", nonce=NONCE):
        path = self.root / ".runs" / run_id
        path.mkdir(exist_ok=True)
        return store.prepare_run(path, run_id, nonce, binding, model=MODEL, root=self.root)

    def lineage(self, *, dispatches=4, calls=4, output=20000):
        return store.prepare_lineage("lineage-1", "3" * 32, MODEL,
                                     max_dispatches=dispatches, input_tokens=1000,
                                     output_tokens=100, max_tool_calls=calls,
                                     max_tool_output_bytes=output, root=self.root)

    def open(self, request_id="request-1", *, run_id="run-1", nonce=NONCE):
        return store.open_request_activity(run_id, nonce, request_id, model=MODEL, root=self.root)

    def snapshot(self):
        return store.snapshot("run-1", NONCE, root=self.root)

    def test_legacy_missing_header_only_allowed_without_config(self):
        self.assertIsNone(store.open_request_activity("unknown", None, "req", root=self.root))
        self.prepare()
        self.assertTrue(store.requires_liveness("run-1", root=self.root))
        with self.assertRaises(store.LivenessError):
            store.open_request_activity("run-1", None, "req", root=self.root)

    def test_existing_config_and_wrong_identity_cannot_be_reused(self):
        self.prepare()
        with self.assertRaises(store.LivenessError):
            self.prepare()
        with self.assertRaises(store.LivenessError):
            store.snapshot("run-1", SECOND_NONCE, root=self.root)
        with self.assertRaises(store.LivenessError):
            store.open_request_activity("run-1", NONCE, "req", model="other/model", root=self.root)
        self.assertEqual(self.snapshot()["requests"], [])

    def test_snapshot_lock_wait_respects_callers_shorter_budget(self):
        self.prepare()
        with (self.run / "liveness.lock").open("rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            started = time.monotonic()
            with self.assertRaisesRegex(store.LivenessError, "lock did not become available"):
                store.snapshot("run-1", NONCE, root=self.root, lock_timeout=0.05)
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 0.04)
            self.assertLess(elapsed, 0.5)  # Scheduling tolerance, far below the old fixed second.
            with self.assertRaises(store.LivenessError):
                store.snapshot("run-1", NONCE, root=self.root, lock_timeout=0)
        self.assertEqual(store.snapshot("run-1", NONCE, root=self.root, lock_timeout=0)["requests"], [])

    def test_snapshot_lock_wait_rejects_invalid_budgets(self):
        self.prepare()
        for value in (-1, 1.01, float("nan"), float("inf"), True, None, "0.1"):
            with self.subTest(value=value), self.assertRaises(store.LivenessError):
                store.snapshot("run-1", NONCE, root=self.root, lock_timeout=value)

    def test_path_traversal_and_wrong_run_directory_rejected(self):
        for run_id in ("../outside", "a/b", ".", ".."):
            with self.subTest(run_id=run_id), self.assertRaises(store.LivenessError):
                store.snapshot(run_id, NONCE, root=self.root)
        with self.assertRaises(store.LivenessError):
            store.prepare_run(self.run, "other", NONCE, model=MODEL, root=self.root)

    def test_pending_request_then_close_ack_then_seal(self):
        self.prepare()
        recorder = self.open()
        self.assertEqual(recorder.admitted_monotonic, self.snapshot()["requests"][0]["admitted_monotonic"])
        recorder.write({"dispatch_observed": True})
        self.assertFalse(store.seal_run("run-1", NONCE, root=self.root)["all_closed"])
        recorder.write({"stage": "closed", "terminal": True, "local_stream_closed": True})
        self.assertTrue(self.snapshot()["all_closed"])
        with self.assertRaises(store.LivenessError):
            self.open("request-2")

    def test_terminal_without_awaited_close_is_not_quiescent(self):
        self.prepare()
        recorder = self.open()
        recorder.write({"dispatch_observed": True, "stage": "closed", "terminal": True})
        self.assertFalse(store.seal_run("run-1", NONCE, root=self.root)["all_closed"])
        with self.assertRaises(store.LivenessError):
            recorder.write({"local_stream_closed": True})

    def test_default_no_dispatch_flag_is_not_proof_of_safe_closure(self):
        self.prepare()
        self.open().write({"stage": "closed", "terminal": True})
        self.assertFalse(store.seal_run("run-1", NONCE, root=self.root)["all_closed"])

    def test_one_pending_request_blocks_all_closed(self):
        self.prepare()
        self.open("one").write({"terminal": True, "stage": "closed", "local_stream_closed": True})
        self.open("two")
        self.assertFalse(store.seal_run("run-1", NONCE, root=self.root)["all_closed"])

    def test_failed_close_is_sticky_and_never_authorizes_replay(self):
        self.prepare()
        recorder = self.open()
        recorder.write({"dispatch_observed": True, "close_error": True})
        for update in ({"close_error": False}, {"local_stream_closed": True}):
            with self.assertRaises(store.LivenessError):
                recorder.write(update)
        recorder.write({"terminal": True, "stage": "closed"})
        self.assertFalse(store.seal_run("run-1", NONCE, root=self.root)["all_closed"])

    def test_no_untrusted_content_or_remote_success_fields(self):
        self.prepare()
        recorder = self.open()
        for update in ({"text": "PRIVATE"}, {"error": "PRIVATE"}, {"remote_completion_verified": True},
                       {"observation_boundary": "PRIVATE"}, {"stage": "PRIVATE"}):
            with self.subTest(update=update), self.assertRaises(store.LivenessError):
                recorder.write(update)
        self.assertNotIn("PRIVATE", (self.run / "liveness.json").read_text())

    def test_activity_clocks_and_counters_cannot_regress(self):
        self.prepare()
        recorder = self.open()
        now = recorder.admitted_monotonic
        recorder.write({"first_output_monotonic": now, "last_output_monotonic": now,
                        "thinking_events": 1, "stage": "streaming"})
        for update in ({"first_output_monotonic": now + .01}, {"last_output_monotonic": now - 1},
                       {"first_output_monotonic": None}, {"thinking_events": 0},
                       {"thinking_events": True}, {"stage": "admitted"},
                       {"last_output_monotonic": float("nan")},
                       {"last_output_monotonic": float("inf")}):
            with self.subTest(update=update), self.assertRaises(store.LivenessError):
                recorder.write(update)

    def test_request_identity_cannot_be_reserved_twice(self):
        binding = self.lineage()
        self.prepare(binding)
        self.open()
        with self.assertRaises(store.LivenessError):
            self.open()
        self.assertEqual(store.budget_snapshot(binding, root=self.root)["used"]["dispatches"], 1)

    def test_shared_request_budget_not_reset_by_child(self):
        binding = self.lineage(dispatches=2)
        self.prepare(binding)
        self.open("one")
        self.prepare(binding, run_id="run-2", nonce=SECOND_NONCE)
        self.open("two", run_id="run-2", nonce=SECOND_NONCE)
        with self.assertRaises(store.LivenessError):
            self.open("three", run_id="run-2", nonce=SECOND_NONCE)
        value = store.budget_snapshot(binding, root=self.root)
        self.assertEqual(value["used"]["dispatches"], 2)
        self.assertEqual(value["used"]["reserved_tokens"], 2200)

    def test_two_racing_requests_reserve_only_remaining_slot(self):
        binding = self.lineage(dispatches=1)
        self.prepare(binding)
        def attempt(number):
            try:
                self.open("req-" + str(number))
                return True
            except store.LivenessError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, range(2)))
        self.assertEqual(sorted(outcomes), [False, True])
        self.assertEqual(len(self.snapshot()["requests"]), 1)

    def test_failure_after_budget_reservation_does_not_refund(self):
        binding = self.lineage(dispatches=1)
        self.prepare(binding)
        write = store._write
        def fail_run_write(directory, value):
            if value.get("run_id"):
                raise OSError("synthetic write failure")
            write(directory, value)
        with patch.object(store, "_write", side_effect=fail_run_write), self.assertRaises(OSError):
            self.open()
        self.assertEqual(store.budget_snapshot(binding, root=self.root)["used"]["dispatches"], 1)
        with self.assertRaises(store.LivenessError):
            self.open("again")

    def test_at_most_four_attempts_without_resetting_shared_budget(self):
        binding = self.lineage()
        for index in range(1, 5):
            run_id = f"run-{index}"
            self.prepare(binding, run_id=run_id)
            self.open(f"request-{index}", run_id=run_id)
        with self.assertRaises(store.LivenessError):
            self.prepare(binding, run_id="run-5")
        with self.assertRaises(store.LivenessError):
            self.open("exhausted", run_id="run-4")
        budget = store.budget_snapshot(binding, root=self.root)
        self.assertEqual(budget["runs"], [f"run-{index}" for index in range(1, 5)])
        self.assertEqual(budget["used"]["dispatches"], 4)
        self.assertEqual(budget["used"]["reserved_tokens"], 4400)
        with self.assertRaises(store.LivenessError):
            self.lineage()

    def test_tool_calls_and_output_share_conserved_budget(self):
        binding = self.lineage(calls=2, output=12)
        self.prepare(binding)
        store.reserve_tool("run-1", NONCE, root=self.root)
        store.reserve_tool("run-1", NONCE, output_bytes=8, root=self.root)
        self.prepare(binding, run_id="run-2", nonce=SECOND_NONCE)
        store.reserve_tool("run-2", SECOND_NONCE, root=self.root)
        store.reserve_tool("run-2", SECOND_NONCE, output_bytes=4, root=self.root)
        for kwargs in ({}, {"output_bytes": 1}):
            with self.assertRaises(store.LivenessError):
                store.reserve_tool("run-2", SECOND_NONCE, root=self.root, **kwargs)
        value = store.budget_snapshot(binding, root=self.root)
        self.assertEqual(value["used"]["tool_calls"], 2)
        self.assertEqual(value["used"]["tool_output_bytes"], 12)

    def test_sealed_run_disallows_tools(self):
        self.prepare()
        store.seal_run("run-1", NONCE, root=self.root)
        with self.assertRaises(store.LivenessError):
            store.reserve_tool("run-1", NONCE, root=self.root)

    def test_sealed_run_disallows_dispatch_of_previously_admitted_request(self):
        self.prepare()
        recorder = self.open()
        store.seal_run("run-1", NONCE, root=self.root)
        with self.assertRaises(store.LivenessError):
            recorder.write({"dispatch_observed": True})
        self.assertFalse(self.snapshot()["requests"][0]["dispatch_observed"])

    def test_sealed_run_allows_close_of_already_dispatched_request(self):
        self.prepare()
        recorder = self.open()
        recorder.write({"dispatch_observed": True})
        store.seal_run("run-1", NONCE, root=self.root)
        recorder.write({"dispatch_observed": True, "terminal": True,
                        "stage": "closed", "local_stream_closed": True})
        self.assertTrue(self.snapshot()["all_closed"])

    def test_compare_and_seal_rechecks_fresh_progress(self):
        self.prepare()
        recorder = self.open()
        old = self.snapshot()["sequence"]
        recorder.write({"thinking_events": 1})
        with self.assertRaises(store.LivenessChanged):
            store.seal_run("run-1", NONCE, root=self.root, expected_sequence=old)
        fresh = self.snapshot()
        self.assertFalse(fresh["sealed"])
        self.assertTrue(store.seal_run("run-1", NONCE, root=self.root,
                                     expected_sequence=fresh["sequence"])["sealed"])

    def test_malformed_or_missing_required_state_fails_closed(self):
        self.prepare()
        self.open()
        path = self.run / "liveness.json"
        value = json.loads(path.read_text())
        del value["requests"][0]["local_stream_closed"]
        path.write_text(json.dumps(value))
        with self.assertRaises(store.LivenessError):
            self.snapshot()

    def test_symlink_file_fifo_hardlink_and_unsafe_mode_rejected(self):
        self.prepare()
        path = self.run / "liveness.json"
        saved = path.read_bytes()
        path.unlink()
        outside = self.root / "outside"
        outside.write_bytes(saved)
        path.symlink_to(outside)
        with self.assertRaises(OSError):
            self.snapshot()
        path.unlink()
        os.mkfifo(path, 0o600)
        with self.assertRaises(store.LivenessError):
            self.snapshot()
        path.unlink()
        os.chmod(outside, 0o600)
        os.link(outside, path)
        with self.assertRaises(store.LivenessError):
            self.snapshot()
        path.unlink()
        path.write_bytes(saved)
        os.chmod(path, 0o644)
        with self.assertRaises(store.LivenessError):
            self.snapshot()

    def test_symlink_parent_rejected_and_broken_config_requires_nonce(self):
        self.prepare()
        alias = self.root / ".runs" / "alias"
        alias.symlink_to(self.run, target_is_directory=True)
        with self.assertRaises(OSError):
            store.snapshot("alias", NONCE, root=self.root)
        path = self.run / "liveness.json"
        path.unlink()
        path.symlink_to(self.root / "missing")
        self.assertTrue(store.requires_liveness("run-1", root=self.root))
        with self.assertRaises(store.LivenessError):
            store.open_request_activity("run-1", None, "req", root=self.root)

    def test_duplicate_json_fields_and_oversized_receipt_rejected(self):
        self.prepare()
        path = self.run / "liveness.json"
        path.write_text('{"version":1,"version":1}')
        with self.assertRaises(store.LivenessError):
            self.snapshot()
        path.write_bytes(b" " * (store.MAX_BYTES + 1))
        with self.assertRaises(store.LivenessError):
            self.snapshot()

    def test_budget_tampering_cannot_erase_ambiguous_token_exposure(self):
        binding = self.lineage()
        self.prepare(binding)
        self.open()
        path = self.root / ".state" / "liveness" / "lineage-1" / "liveness.json"
        value = json.loads(path.read_text())
        value["used"]["reserved_tokens"] = 0
        path.write_text(json.dumps(value))
        with self.assertRaises(store.LivenessError):
            store.budget_snapshot(binding, root=self.root)

    def test_evidence_binding_discovery_is_specific_and_nonce_bound(self):
        self.prepare()
        artifacts = self.run / "artifacts"
        artifacts.mkdir()
        expected = {"run_id": "run-1", "nonce": NONCE, "root": self.root}
        self.assertEqual(store.evidence_budget(artifacts), expected)
        self.assertIsNone(store.evidence_budget(self.root / "arbitrary"))
        self.assertIsNone(store.evidence_budget(None))

    def test_real_evidence_call_cannot_exceed_shared_budget(self):
        binding = self.lineage(calls=1)
        self.prepare(binding)
        artifacts = self.run / "artifacts"
        artifacts.mkdir()
        workdir = self.root / "source"
        workdir.mkdir()
        source = workdir / "example.txt"
        source.write_text("synthetic source\n")
        module_path = Path(__file__).resolve().parents[1] / "evidence" / "evidence_mcp.py"
        spec = importlib.util.spec_from_file_location("budget_evidence_fixture", module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        session = module.Session(str(workdir), str(artifacts))
        self.assertTrue(session.call("evidence_index", {"path": str(source)})["ok"])
        with self.assertRaises(store.LivenessError):
            session.call("evidence_index", {"path": str(source)})
        budget = store.budget_snapshot(binding, root=self.root)
        self.assertEqual(budget["used"]["tool_calls"], 1)
        self.assertGreater(budget["used"]["tool_output_bytes"], 0)
        self.assertEqual(source.read_text(), "synthetic source\n")


if __name__ == "__main__":
    unittest.main()
