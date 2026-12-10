"""Source incidents own only the matching generic completion, not GitHub facts."""
import copy
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import recurring_service as service
import recurring_review_alerts as alerts
import recurring_tasks as tasks
import telegram_delivery


class SourceCompletionDeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name).resolve() / "state"
        self.now = 10000.0
        self.store = tasks.RecurringStore(self.state, clock=lambda: self.now)
        self.source = self.create("inventory")
        self.outbox = mock.Mock()
        self.outbox.flush.return_value = []
        self.enterContext(mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")))
        self.enterContext(mock.patch.object(telegram_delivery, "TelegramOutbox", return_value=self.outbox))

    def create(self, key, **task):
        return self.store.create({"kind": "github-maintenance", "interval_seconds": 3600,
                                  "task": {"owners": ["fixture"], **task}}, key)["job_id"]

    def finish(self, job=None, **result):
        self.now += 1
        return self.store.tick(job or self.source, force=True, executor=lambda *_: {
            "status": "uncertain", "replay_safe": False, "reason": "interrupted_attempt", **result})["run"]

    def deliver(self, source=None, *, health=True):
        source_health = ({"state": "source_blocked", "source_job_id": source or self.source,
                          "reason": "source_uncertain", "excluded_job_ids": []} if health else None)
        return service.deliver_completed(self.store, self.state, "/unused-config", source_health=source_health)

    def keys(self):
        return [call.args[0] for call in self.outbox.enqueue.call_args_list]

    def test_generic_source_incident_has_one_notice_and_advances_cursor(self):
        run = self.finish()
        before = copy.deepcopy(run)
        self.assertTrue(run["result"]["host_github_generic_only"])
        self.deliver()
        self.deliver()
        self.assertEqual(self.keys(), ["source:" + self.source + ":1"])
        text = self.outbox.enqueue.call_args.args[1]
        self.assertIn("read-only", text)
        self.assertNotIn("uncertain write", text)
        self.assertIn("inspect " + run["occurrence_id"], text)
        self.assertEqual((self.state / "delivery.cursor").read_text(), str(run["sequence"]))
        self.assertEqual(self.store.inspect(run["occurrence_id"]), before)

    def test_social_notice_survives_generic_completion_suppression(self):
        run = self.finish(events=[{"kind": "stars_changed", "repository": "fixture/repo", "before": 1, "after": 2}])
        self.deliver()
        self.assertEqual(len(self.keys()), 2)
        self.assertTrue(any(key.startswith("schedule:" + run["occurrence_id"] + ":event:") for key in self.keys()))
        self.assertNotIn("schedule:" + run["occurrence_id"], self.keys())

    def test_action_alert_and_mutating_source_warning_are_preserved(self):
        source = self.create("mutation-source", apply_renovate=True)
        run = self.finish(source, actions=[{"repository": "fixture/repo", "number": 7, "state": "merge_uncertain"}],
                          host_github_generic_only=True)
        self.assertFalse(run["result"]["host_github_generic_only"])
        self.deliver(source)
        self.assertIn("schedule:" + run["occurrence_id"], self.keys())
        texts = [call.args[1] for call in self.outbox.enqueue.call_args_list]
        self.assertTrue(any("https://github.com/fixture/repo/pull/7" in text for text in texts))
        self.assertIn("uncertain write", texts[0])

    def test_ci_finding_is_not_suppressed_with_source_incident(self):
        run = self.finish(events=[{"kind": "workflow_changed", "repository": "fixture/repo",
                                  "id": 12, "status": "completed", "conclusion": "failure"}])
        self.assertFalse(run["result"]["host_github_generic_only"])
        self.deliver()
        self.assertIn("schedule:" + run["occurrence_id"], self.keys())
        self.assertIn("https://github.com/fixture/repo/actions/runs/12", self.outbox.enqueue.call_args.args[1])

    def test_non_source_failure_keeps_its_completion_notice(self):
        source_run = self.finish()
        other = self.create("unrelated")
        other_run = self.finish(other)
        self.deliver()
        self.assertNotIn("schedule:" + source_run["occurrence_id"], self.keys())
        self.assertIn("schedule:" + other_run["occurrence_id"], self.keys())

    def test_older_occurrence_is_not_owned_by_latest_source_incident(self):
        old = self.finish(status="failed", replay_safe=True)
        latest = self.finish()
        self.deliver()
        self.assertIn("schedule:" + old["occurrence_id"], self.keys())
        self.assertNotIn("schedule:" + latest["occurrence_id"], self.keys())

    def test_legacy_unmarked_completion_is_unchanged(self):
        run = self.finish()
        result = dict(run["result"])
        result.pop("host_github_generic_only", None)
        with self.store._db() as db:
            db.execute("UPDATE runs SET result=? WHERE run_id=?", (json.dumps(result), run["occurrence_id"]))
        before = self.store.inspect(run["occurrence_id"])
        self.deliver()
        self.assertIn("schedule:" + run["occurrence_id"], self.keys())
        self.assertEqual(self.store.inspect(run["occurrence_id"]), before)

    def test_without_source_health_completion_is_not_suppressed(self):
        run = self.finish()
        self.deliver(health=False)
        self.assertEqual(self.keys(), ["schedule:" + run["occurrence_id"]])

    def test_invalid_or_forged_source_context_does_not_hide_completion(self):
        run = self.finish()
        health = {"state": [], "source_job_id": self.source, "reason": "source_uncertain",
                  "source_occurrence_id": run["occurrence_id"], "source_read_only": True}
        service.deliver_completed(self.store, self.state, "/unused-config", source_health=health)
        self.assertEqual(self.keys(), ["schedule:" + run["occurrence_id"]])

    def test_custom_model_cannot_forge_generic_inventory_marker(self):
        job = self.store.create({"kind": "model-analysis", "interval_seconds": 60,
                                "task": {"prompt": "Synthetic review", "workdir": str(self.state), "input_files": []},
                                "models": [{"backend": "fcc", "model": "north"}]}, "custom")["job_id"]
        run = self.finish(job, host_github_generic_only=True)
        self.assertNotIn("host_github_generic_only", run["result"])
        self.deliver(health=False)
        self.assertEqual(self.keys(), ["schedule:" + run["occurrence_id"]])

    def test_source_enqueue_failure_cannot_advance_completion(self):
        run = self.finish()
        self.outbox.enqueue.side_effect = OSError("queue unavailable")
        with self.assertRaises(OSError):
            self.deliver()
        self.assertFalse((self.state / "delivery.cursor").exists())
        self.outbox.enqueue.reset_mock(side_effect=True)
        self.deliver()
        self.assertEqual(self.keys(), ["source:" + self.source + ":1"])
        self.assertEqual((self.state / "delivery.cursor").read_text(), str(run["sequence"]))

    def test_crash_after_source_handoff_does_not_restore_generic_duplicate(self):
        run = self.finish()
        real_open = service.os.open
        def fail_cursor(path, *args, **kwargs):
            if Path(path).name == "delivery.tmp":
                raise OSError("cursor interruption")
            return real_open(path, *args, **kwargs)
        with mock.patch.object(service.os, "open", side_effect=fail_cursor):
            with self.assertRaisesRegex(OSError, "cursor interruption"):
                self.deliver()
        self.deliver()
        self.assertEqual(self.keys(), ["source:" + self.source + ":1"])
        self.assertEqual((self.state / "delivery.cursor").read_text(), str(run["sequence"]))

    def test_new_occurrence_with_the_same_reason_has_its_own_source_notice(self):
        first = self.finish()
        self.deliver()
        journal = alerts.SourceAlertJournal(self.state / "review-alerts")
        with journal._db() as db:
            original_notice = tuple(db.execute("SELECT * FROM source_notices").fetchone())
        note = self.state / "stopped.txt"
        note.write_text("The fixture collector and its children are stopped.\n")
        note.chmod(0o600)
        self.store.reconcile_github_readonly(self.source, first["occurrence_id"], note, workers_stopped=True)
        self.store.resume(self.source)
        second = self.finish()
        # No delivery tick observed a healthy source between the two failures.
        self.deliver()
        self.deliver()
        self.assertEqual(self.keys(), ["source:" + self.source + ":1", "source:" + self.source + ":2"])
        self.assertIn("inspect " + second["occurrence_id"], self.outbox.enqueue.call_args.args[1])
        self.assertNotIn("schedule:" + first["occurrence_id"], self.keys())
        self.assertNotIn("schedule:" + second["occurrence_id"], self.keys())
        with journal._db() as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM source_notices WHERE notice_key=?",
                                             (original_notice[0],)).fetchone()), original_notice)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM source_notices").fetchone()[0], 2)

    def test_legacy_unbound_source_handoff_cannot_suppress_a_completion(self):
        run = self.finish()
        journal = alerts.ReviewAlertJournal(self.state / "review-alerts")
        key = "source:" + self.source + ":1"
        with journal._db() as db:
            db.execute("""CREATE TABLE source_health (
                source_id TEXT PRIMARY KEY, reason TEXT NOT NULL, generation INTEGER NOT NULL,
                notice_key TEXT, observed_at REAL NOT NULL)""")
            db.execute("""CREATE TABLE source_notices (
                notice_key TEXT PRIMARY KEY, source_id TEXT NOT NULL, reason TEXT NOT NULL,
                notice_text TEXT NOT NULL, reserved_at REAL NOT NULL, handed_off_at REAL)""")
            db.execute("INSERT INTO source_health VALUES(?,?,?,?,?)",
                       (self.source, "source_uncertain", 1, key, self.now))
            db.execute("INSERT INTO source_notices VALUES(?,?,?,?,?,?)",
                       (key, self.source, "source_uncertain", "Original legacy notice", self.now, self.now))
            original_notice = tuple(db.execute("SELECT * FROM source_notices").fetchone())
        self.deliver()
        self.assertEqual(self.keys(), ["schedule:" + run["occurrence_id"]])
        with journal._db() as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM source_notices").fetchone()), original_notice)


if __name__ == "__main__":
    unittest.main()
