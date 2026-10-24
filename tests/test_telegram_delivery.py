"""Host delivery persistence and ambiguous-acknowledgement regressions."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import telegram_delivery as delivery


class TelegramDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.token = self.root / "token"
        self.secret = "123456789:" + "a" * 35
        self.token.write_text(self.secret)
        self.token.chmod(0o600)
        self.config = self.root / "telegram.json"
        delivery.configure(self.config, self.token, "987654321")
        self.now = 1000
        self.calls = []
        self.response = (200, {"ok": True, "result": {"message_id": 12,
                                                    "chat": {"id": 987654321, "type": "private"}}})
        self.box = self.new_box()

    def send(self, token, payload, timeout):
        self.calls.append((token, payload, timeout))
        return self.response

    def new_box(self):
        return delivery.TelegramOutbox(self.root / "outbox", self.config,
                                      transport=self.send, clock=lambda: self.now)

    def test_deduplication_survives_restart(self):
        self.box.enqueue("run-1", "A useful result")
        self.assertEqual(self.box.flush()[0]["state"], "sent")
        restarted = self.new_box()
        self.assertEqual(restarted.enqueue("run-1", "A useful result")["state"], "sent")
        self.assertEqual(restarted.flush(), [])
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(delivery.DeliveryError):
            restarted.enqueue("run-1", "Changed result")

    def test_send_uses_only_plain_text_and_no_paid_broadcast(self):
        self.box.enqueue("run-1", "<b>literal</b>")
        self.box.flush()
        _, payload, _ = self.calls[0]
        self.assertNotIn("parse_mode", payload)
        self.assertIs(payload["allow_paid_broadcast"], False)
        self.assertEqual(payload["text"], "<b>literal</b>")
        self.assertEqual(payload["link_preview_options"], {"is_disabled": True})

    def test_429_waits_persisted_retry_after(self):
        self.response = (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 42}})
        self.box.enqueue("run-1", "Result")
        row = self.box.flush()[0]
        self.assertEqual((row["state"], row["next_due"]), ("retry_wait", 1042))
        self.now = 1041
        self.assertEqual(self.new_box().flush(), [])
        self.now = 1042
        self.assertEqual(self.new_box().flush()[0]["attempts"], 2)

    def test_rate_limit_stops_batch_and_caps_attempts(self):
        self.response = (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 1}})
        self.box.enqueue("a", "Result A")
        self.box.enqueue("b", "Result B")
        self.assertEqual(len(self.box.flush()), 1)
        for _ in range(4):
            self.now += 1
            self.box.flush(key="a")
        row = next(r for r in self.box.list() if r["key"] == "a")
        self.assertEqual((row["state"], row["attempts"]), ("failed", 5))
        with self.assertRaises(delivery.DeliveryError):
            self.box.reconcile("a", "retry")

    def test_rate_limit_applies_to_other_messages_across_restart(self):
        self.response = (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 42}})
        self.box.enqueue("a", "Result A")
        self.box.enqueue("b", "Result B")
        self.box.flush()
        self.now += 1
        self.assertEqual(self.new_box().flush(key="b"), [])
        self.assertEqual(len(self.calls), 1)
        self.now += 41
        self.assertEqual(self.new_box().flush(key="b")[0]["state"], "retry_wait")
        self.assertEqual(len(self.calls), 2)

    def test_timeout_never_automatically_resends(self):
        self.response = (0, {})
        self.box.enqueue("run-1", "Result")
        self.assertEqual(self.box.flush()[0]["state"], "uncertain")
        self.now += 3600
        self.assertEqual(self.new_box().flush(), [])
        self.assertEqual(len(self.calls), 1)

    def test_interrupted_sending_is_uncertain_on_restart(self):
        self.box.enqueue("run-1", "Result")
        with contextlib.closing(sqlite3.connect(self.box.db_path)) as db, db:
            db.execute("UPDATE notifications SET state='sending', attempts=1")
        restarted = self.new_box()
        self.assertEqual(restarted.list()[0]["reason"], "interrupted_send")
        self.assertEqual(restarted.flush(), [])
        self.assertEqual(self.calls, [])

    def test_network_exception_is_redacted(self):
        self.box.enqueue("run-1", "Result")
        self.box.transport = mock.Mock(side_effect=RuntimeError("https://api.telegram.org/bot" + self.secret))
        result = self.box.flush()
        self.assertNotIn(self.secret, json.dumps(result))
        self.assertNotIn(self.secret.encode(), self.box.db_path.read_bytes())
        self.assertEqual(result[0]["state"], "uncertain")

    def test_server_error_malformed_and_mismatched_ack_are_uncertain(self):
        responses = [(503, {"ok": False, "error_code": 503}), (200, {}),
                     (200, {"ok": True, "result": {"message_id": 12, "chat": {"id": 1, "type": "private"}}}),
                     (200, {"ok": True, "result": {"message_id": True, "chat": {"id": 987654321, "type": "private"}}})]
        for index, response in enumerate(responses):
            with self.subTest(response=response):
                self.response = response
                key = "run-" + str(index)
                self.box.enqueue(key, "Result")
                self.assertEqual(self.box.flush(key=key)[0]["state"], "uncertain")

    def test_explicit_rejection_and_invalid_retry_after_do_not_loop(self):
        for index, response in enumerate([(403, {"ok": False, "error_code": 403}),
                                          (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": True}})]):
            self.response = response
            key = "run-" + str(index)
            self.box.enqueue(key, "Result")
            self.assertEqual(self.box.flush(key=key)[0]["state"], "failed")
        self.assertEqual(self.box.flush(), [])

    def test_reconcile_requires_explicit_decision_and_observed_id(self):
        self.response = (0, {})
        self.box.enqueue("run-1", "Result")
        self.box.flush()
        with self.assertRaises(delivery.DeliveryError):
            self.box.reconcile("run-1", "mark_sent")
        receipt = self.box.reconcile("run-1", "mark_sent", message_id=999)
        self.assertEqual((receipt["state"], receipt["message_id"], receipt["reason"]),
                         ("sent", 999, "operator_mark_sent"))
        with self.assertRaises(delivery.DeliveryError):
            self.box.reconcile("run-1", "retry")

    def test_explicit_retry_preserves_attempts_and_audit(self):
        self.response = (0, {})
        self.box.enqueue("run-1", "Result")
        self.box.flush()
        self.box.reconcile("run-1", "retry")
        self.assertEqual(self.box.flush()[0]["attempts"], 2)
        with contextlib.closing(sqlite3.connect(self.box.db_path)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM delivery_events WHERE reason='operator_retry'").fetchone()[0], 1)

    def prepare_supersession(self):
        acknowledged = self.response
        self.response = (0, {})
        self.box.enqueue("original", "Old status")
        self.box.flush(key="original")
        self.response = acknowledged
        self.box.enqueue("summary", "Reviewed replacement status; old delivery remains unknown")
        self.box.flush(key="summary")

    def test_supersession_preserves_unknown_delivery_and_is_idempotent(self):
        self.prepare_supersession()
        receipt = self.box.supersede(["original"], "summary")[0]
        self.assertEqual(receipt["state"], "superseded")
        self.assertIsNone(receipt["message_id"])
        self.assertEqual(receipt["replacement_message_id"], 12)
        self.assertEqual(receipt["replacement_key"], "summary")
        restarted = self.new_box()
        self.assertEqual(restarted.supersede(["original"], "summary"), [receipt])
        self.assertIn(receipt, restarted.list())
        self.assertEqual(restarted.flush(), [])
        self.assertEqual(len(self.calls), 2)
        with contextlib.closing(sqlite3.connect(self.box.db_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM delivery_events WHERE key='original' AND state='uncertain'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM delivery_supersessions").fetchone()[0], 1)

    def test_supersession_batch_rejects_missing_source_without_partial_change(self):
        self.prepare_supersession()
        with self.assertRaises(delivery.DeliveryError):
            self.box.supersede(["original", "missing"], "summary")
        original = next(r for r in self.box.list() if r["key"] == "original")
        self.assertEqual(original["state"], "uncertain")

    def test_supersession_requires_real_ack_for_same_destination(self):
        self.prepare_supersession()
        with self.box._locked() as db:
            db.execute("UPDATE notifications SET reason='operator_mark_sent' WHERE key='summary'")
        with self.assertRaises(delivery.DeliveryError):
            self.box.supersede(["original"], "summary")
        with self.box._locked() as db:
            db.execute("UPDATE notifications SET reason='telegram_acknowledged',destination='different' WHERE key='summary'")
        with self.assertRaises(delivery.DeliveryError):
            self.box.supersede(["original"], "summary")

    def test_supersession_rejects_rebinding_and_invalid_batch(self):
        self.prepare_supersession()
        for keys, replacement in [([], "summary"), (["original", "original"], "summary"),
                                  (["original"], "original"), (["summary"], "original"),
                                  (["original"], None)]:
            with self.subTest(keys=keys, replacement=replacement), self.assertRaises(delivery.DeliveryError):
                self.box.supersede(keys, replacement)
        self.box.supersede(["original"], "summary")
        self.box.enqueue("new-summary", "Another summary")
        self.box.flush(key="new-summary")
        with self.assertRaises(delivery.DeliveryError):
            self.box.supersede(["original"], "new-summary")

    def test_recipient_change_never_redirects_retained_messages(self):
        self.box.enqueue("run-1", "Result")
        delivery.configure(self.config, self.token, "333333333")
        self.assertEqual(self.box.flush()[0]["reason"], "destination_changed")
        self.assertEqual(self.calls, [])
        with self.assertRaises(delivery.DeliveryError):
            self.box.enqueue("run-1", "Result")

    def test_disabled_retains_pending_without_reading_token(self):
        self.box.enqueue("run-1", "Result")
        delivery.configure(self.config, self.token, "987654321", False)
        self.token.unlink()
        self.assertEqual(self.box.flush(), [])
        self.assertEqual(self.box.list()[0]["state"], "pending")

    def test_only_private_numeric_chat_ids_accepted(self):
        for value in ("-10012345", "@channel", "0", "1e7", "9" * 16, True):
            with self.subTest(value=value), self.assertRaises(delivery.DeliveryError):
                delivery.configure(self.config, self.token, value)

    def test_text_bounds_account_for_emoji_utf16_units(self):
        self.box.enqueue("valid", "🌟" * 2000)
        for value in ("🌟" * 2001, "", " \n", "unsafe\x00text"):
            with self.subTest(value=value[:10]), self.assertRaises(delivery.DeliveryError):
                self.box.enqueue("invalid", value)

    def test_private_regular_inputs_and_state_required(self):
        self.token.chmod(0o644)
        with self.assertRaises(delivery.DeliveryError):
            self.box.flush()
        self.token.chmod(0o600)
        self.config.chmod(0o644)
        with self.assertRaises(delivery.DeliveryError):
            self.box.enqueue("invalid", "Result")
        public = self.root / "public"
        public.mkdir(mode=0o755)
        public.chmod(0o755)
        with self.assertRaises(delivery.DeliveryError):
            delivery.TelegramOutbox(public, self.config)

    def test_symlink_and_fifo_token_rejected_without_blocking(self):
        for kind in ("symlink", "fifo"):
            path = self.root / kind
            if kind == "symlink":
                path.symlink_to(self.token)
            else:
                os.mkfifo(path, 0o600)
            with self.subTest(kind=kind), self.assertRaises(delivery.DeliveryError):
                delivery.configure(self.config, path, "987654321")

    def test_lock_excludes_simultaneous_driver_and_crash_recovery(self):
        self.box.enqueue("run-1", "Result")
        with self.box._locked():
            with self.assertRaises(delivery.DeliveryError):
                self.new_box()
            with self.assertRaises(delivery.DeliveryError):
                self.box.flush()
        self.assertEqual(self.calls, [])

    def test_test_cli_targets_its_own_key_not_old_pending_message(self):
        self.box.enqueue("a-old", "Old project result")
        with mock.patch.object(delivery, "_send", self.send), contextlib.redirect_stdout(io.StringIO()):
            code = delivery.main(["--config", str(self.config), "--state-dir", str(self.root / "outbox"),
                                  "test", "--key", "z-test"])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("No project data", self.calls[0][1]["text"])
        self.assertEqual(next(r for r in self.box.list() if r["key"] == "a-old")["state"], "pending")

    def test_total_network_deadline_and_token_not_in_process_arguments(self):
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("redacted", 1)) as run:
            self.assertEqual(delivery._send(self.secret, {"text": "Result"}, 1), (0, {}))
        self.assertNotIn(self.secret, str(run.call_args.args))
        self.assertEqual(run.call_args.kwargs["timeout"], 1)
        self.assertIn(self.secret, run.call_args.kwargs["input"])

    def test_worker_cannot_use_delivery_cli(self):
        with mock.patch.dict(os.environ, {"HARNESS_RUN_DIR": "synthetic"}), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                delivery.main(["--config", str(self.config), "--state-dir", str(self.root / "other"), "status"])
        self.assertEqual(error.exception.code, 2)
        self.assertFalse((self.root / "other").exists())

    def test_duplicate_config_keys_rejected(self):
        self.config.write_text('{"version":1,"enabled":true,"enabled":false,"chat_id":"123456789","token_file":"/token"}')
        with self.assertRaises(delivery.DeliveryError):
            delivery.load_config(self.config)


if __name__ == "__main__":
    unittest.main()
