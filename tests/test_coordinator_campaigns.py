"""Campaign scheduler regressions: real SQLite/Git and no model network calls."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_campaigns as campaigns
import coordinator_jobs as jobs


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "app.py").write_text("value = 1\n")
        self.git("add", "app.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.pool = self.root / "pool"
        self.store = jobs.Store(self.pool, allowed_roots=[self.repo], backend="claude-native", auth="subscription")
        self.engine = campaigns.CampaignStore(self.store)
        # Persist genuine coordinator job requests, but never launch a model.
        self.dispatch = mock.patch.object(jobs.Store, "_dispatch_queued", return_value={"dispatched": []})
        self.dispatch.start()
        self.addCleanup(self.dispatch.stop)
        self.workflow = {"task": "Inspect app.py and fix the specified fixture defect", "workdir": str(self.repo),
                         "acceptance_criteria": "Fixture assertion and independent review pass",
                         "max_jobs": 2, "max_rounds": 1, "total_timeout": 60,
                         "checks": [{"id": "fixture", "argv": [sys.executable, "-c", "assert True"]}]}
        self.spec = {"workflow": self.workflow, "max_attempts": 2, "max_jobs": 4, "total_timeout": 600, "interval_seconds": 60}

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.DEVNULL, text=True).strip()

    def create(self, **changes):
        return self.engine.create({**self.spec, **changes}, "test-campaign")["campaign_id"]

    def state(self, identifier):
        return json.loads(self.engine._row(identifier)["checkpoint"])

    def begin(self, identifier):
        self.engine.tick(identifier)  # Reserve immutable create intent.
        return self.engine.tick(identifier)["workflow_id"]

    def terminal_fixture(self, identifier, state="ready"):
        """Supply a completed workflow fixture; scheduler must still demand review."""
        workflow_id = self.engine.status(identifier)["workflow_id"]
        row = self.engine.workflows._row(workflow_id)
        value = json.loads(row["checkpoint"])
        value.update(state=state, phase="finished", jobs_used=2)
        self.engine.workflows._save(workflow_id, value)
        return self.engine.tick(identifier)

    def review(self, identifier, decision="continue", workflow_id=None):
        workflow_id = workflow_id or self.engine.status(identifier)["workflow_id"]
        return self.engine.review(identifier, workflow_id, decision, "Inspected fixture evidence", ["fixture://checks-and-diff"])

    def test_policy_is_immutable_and_create_is_idempotent_across_restart(self):
        identifier = self.create()
        reopened = campaigns.CampaignStore(jobs.Store.reopen(self.pool))
        result = reopened.create(self.spec, "test-campaign")
        self.assertEqual(result["campaign_id"], identifier)
        self.assertTrue(result["deduplicated"])
        with self.assertRaises(ValueError):
            reopened.create({**self.spec, "max_attempts": 3}, "test-campaign")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 0)
        self.assertNotIn(self.workflow["task"], jobs._json(result))

    def test_invalid_budgets_and_unknown_fields_are_rejected(self):
        for change in ({"max_attempts": 301}, {"max_attempts": True}, {"max_jobs": 1},
                       {"total_timeout": float("inf")}, {"interval_seconds": -1}, {"continuous": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.engine.create({**self.spec, **change}, "invalid")

    def test_ready_and_halted_both_require_explicit_candidate_review(self):
        identifier = self.create()
        first = self.begin(identifier)
        self.assertEqual(self.terminal_fixture(identifier)["state"], "awaiting_review")
        for _ in range(3):
            self.assertEqual(self.engine.tick(identifier)["attempts_started"], 1)
        value = self.review(identifier)
        due = value["next_due"]
        self.assertFalse(value["independently_accepted"])
        self.assertEqual(self.review(identifier, workflow_id=first)["next_due"], due)
        with self.assertRaises(ValueError):
            self.review(identifier, "finish", first)
        self.assertEqual(self.engine.tick(identifier)["attempts_started"], 1)
        with mock.patch.object(campaigns.time, "time", return_value=due + 180):
            self.assertEqual(self.engine.tick(identifier)["attempts_started"], 2)
            self.engine.tick(identifier)
        self.assertEqual(self.terminal_fixture(identifier, "halted")["state"], "awaiting_review")
        self.assertEqual(self.review(identifier)["state"], "finished")
        self.assertEqual(len(self.state(identifier)["attempts"]), 2)

    def test_lost_create_ack_recovers_one_workflow_and_original_deadline(self):
        identifier = self.create(total_timeout=5)
        self.engine.tick(identifier)
        original = self.engine.workflows.create
        def crash(*args):
            original(*args)
            raise KeyboardInterrupt
        with mock.patch.object(self.engine.workflows, "create", side_effect=crash), self.assertRaises(KeyboardInterrupt):
            self.engine.tick(identifier)
        reopened = campaigns.CampaignStore(jobs.Store.reopen(self.pool))
        value = reopened.tick(identifier)
        self.assertEqual(value["attempts_started"], 1)
        self.assertEqual(value["jobs_reserved"], 2)
        self.assertLessEqual(value["workflow"]["deadline"], value["deadline"])
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 1)

    def test_delayed_intent_does_not_refresh_reserved_time_window(self):
        identifier = self.create()
        self.engine.tick(identifier)
        deadline = self.state(identifier)["pending_workflow"]["deadline"]
        with mock.patch.object(campaigns.time, "time", return_value=deadline + 1):
            value = self.engine.tick(identifier)
        self.assertLessEqual(value["workflow"]["deadline"], deadline)
        with mock.patch.object(campaigns.time, "time", return_value=deadline + 1):
            value = self.engine.tick(identifier)
        self.assertEqual(value["state"], "awaiting_review")
        self.assertEqual(value["workflow"]["state"], "halted")
        self.assertEqual(value["workflow"]["jobs_used"], 0)

    def test_concurrent_ticks_reserve_only_one_attempt_and_one_workflow(self):
        identifier = self.create()
        for _ in range(2):
            with ThreadPoolExecutor(max_workers=6) as executor:
                list(executor.map(lambda _: campaigns.CampaignStore(self.store).tick(identifier), range(6)))
        self.assertEqual(self.engine.status(identifier)["attempts_started"], 1)
        self.assertEqual(self.engine.status(identifier)["jobs_reserved"], 2)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 1)
            self.assertLessEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_paused_campaign_preserves_counters_and_cannot_extend_deadline(self):
        identifier = self.create()
        before = self.engine.pause(identifier)
        self.assertTrue(self.engine.tick(identifier)["paused"])
        self.assertEqual(self.engine.tick(identifier)["attempts_started"], 0)
        self.engine.resume(identifier)
        self.begin(identifier)
        self.engine.pause(identifier)
        self.assertEqual(self.engine.tick(identifier)["workflow"]["phase"], "start")
        self.assertEqual(self.engine.resume(identifier)["deadline"], before["deadline"])
        with mock.patch.object(campaigns.time, "time", return_value=before["deadline"] + 1):
            result = self.engine.tick(identifier)
        self.assertEqual(result["state"], "halted")
        self.assertEqual(result["workflow"]["state"], "cancelled")
        with self.assertRaises(ValueError):
            self.engine.resume(identifier)

    def test_cancel_after_reservation_does_not_create_workflow(self):
        identifier = self.create()
        self.engine.tick(identifier)
        result = self.engine.cancel(identifier)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(result["jobs_reserved"], 2)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 0)

    def test_cancel_after_lost_ack_recovers_then_cancels_same_workflow(self):
        identifier = self.create()
        self.engine.tick(identifier)
        pending = self.state(identifier)["pending_workflow"]
        original = self.engine.workflows.create(pending["spec"], pending["key"])
        result = self.engine.cancel(identifier)
        self.assertEqual(result["workflow_id"], original["workflow_id"])
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(result["workflow"]["state"], "cancelled")

    def test_foreign_driver_during_lost_ack_is_uncertain_not_recreated(self):
        identifier = self.create()
        self.engine.tick(identifier)
        pending = self.state(identifier)["pending_workflow"]
        original = self.engine.workflows.create(pending["spec"], pending["key"])
        self.engine.workflows.advance(original["workflow_id"])
        self.assertEqual(self.engine.tick(identifier)["state"], "uncertain")
        self.assertEqual(self.engine.tick(identifier)["attempts_started"], 1)
        cancelled = self.engine.cancel(identifier)
        self.assertEqual(cancelled["state"], "uncertain")
        self.assertEqual(cancelled["workflow"]["state"], "cancelled")

    def test_cancel_queued_native_job_preserves_one_attempt(self):
        identifier = self.create()
        self.begin(identifier)
        self.engine.tick(identifier)
        started = self.engine.tick(identifier)
        job_id = started["workflow"]["active_job_id"]
        result = self.engine.cancel(identifier)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(self.store.result(job_id)["state"], "cancelled")
        self.assertEqual(result["jobs_reserved"], 2)

    def test_busy_foreign_driver_preserves_id_for_cancellation(self):
        identifier = self.create()
        self.engine.tick(identifier)
        pending = self.state(identifier)["pending_workflow"]
        workflow = self.engine.workflows.create(pending["spec"], pending["key"])
        directory = jobs._private_directory(self.engine.workflows.directory / workflow["workflow_id"])
        lease = jobs._lease(directory / "advance.lock")
        try:
            result = self.engine.tick(identifier)
            self.assertEqual(result["state"], "uncertain")
            self.assertEqual(result["workflow_id"], workflow["workflow_id"])
        finally:
            lease.close()
        cancelled = self.engine.cancel(identifier)
        self.assertEqual(cancelled["state"], "uncertain")
        self.assertEqual(cancelled["workflow"]["state"], "cancelled")

    def test_cancel_reaches_workflow_while_campaign_driver_holds_lease(self):
        identifier = self.create()
        self.begin(identifier)
        self.engine.tick(identifier)
        started = self.engine.tick(identifier)
        job_id = started["workflow"]["active_job_id"]
        lease = self.engine._lease(identifier)
        try:
            cancelled = self.engine.cancel(identifier)
            self.assertTrue(cancelled["tick_busy"])
            self.assertTrue(cancelled["cancel_requested"])
            self.assertEqual(self.store.result(job_id)["state"], "cancelled")
            self.assertTrue(self.engine.workflows.status(started["workflow_id"])["cancel_requested"])
        finally:
            lease.close()
        self.assertEqual(self.engine.tick(identifier)["state"], "cancelled")

    def test_native_job_is_pinned_to_current_checkout_and_uncertainty_never_replays(self):
        identifier = self.create()
        self.begin(identifier)
        self.engine.tick(identifier)
        result = self.engine.tick(identifier)
        job_id = result["workflow"]["active_job_id"]
        with self.store._db() as db:
            row = db.execute("SELECT request FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            request = json.loads(row[0])
            self.assertEqual(request["backend"], "claude-native")
            self.assertEqual(request["selected_model"], "sonnet")
            self.assertEqual(request["base_commit"], self.git("rev-parse", "HEAD"))
            db.execute("UPDATE jobs SET state='uncertain' WHERE job_id=?", (job_id,))
            db.commit()
        result = self.engine.tick(identifier)
        self.assertEqual(result["state"], "uncertain")
        with self.assertRaises(ValueError):
            self.review(identifier)
        for _ in range(3):
            self.assertEqual(self.engine.tick(identifier)["jobs_reserved"], 2)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_job_reservation_is_conservative_even_when_attempt_uses_fewer_jobs(self):
        identifier = self.create(max_jobs=3)
        self.begin(identifier)
        self.terminal_fixture(identifier)
        self.assertEqual(self.review(identifier)["state"], "finished")
        self.assertEqual(self.engine.status(identifier)["remaining_job_reservations"], 1)

    def test_review_requires_bound_identity_notes_and_evidence(self):
        identifier = self.create()
        self.begin(identifier)
        self.terminal_fixture(identifier)
        with self.assertRaises(ValueError):
            self.review(identifier, workflow_id="workflow-" + "f" * 32)
        for notes, evidence in (("", ["receipt"]), ("Reviewed", []), ("Reviewed", [""])):
            with self.assertRaises(ValueError):
                self.engine.review(identifier, self.engine.status(identifier)["workflow_id"], "continue", notes, evidence)

    def test_spec_tampering_is_rejected(self):
        identifier = self.create()
        with self.store._db() as db:
            db.execute("UPDATE campaigns SET spec='{}' WHERE campaign_id=?", (identifier,))
            db.commit()
        with self.assertRaises(ValueError):
            self.engine.tick(identifier)

    def test_cli_uses_existing_native_pool_and_refuses_worker_environment(self):
        cli = runpy.run_path(str(ROOT / "bin/coordinator-campaign"))
        spec = self.root / "campaign.json"
        spec.write_text(json.dumps(self.spec))
        arguments = ["coordinator-campaign", "--state-dir", str(self.pool), "create", "--spec", str(spec), "--key", "cli"]
        output = io.StringIO()
        with mock.patch.object(sys, "argv", arguments), contextlib.redirect_stdout(output):
            self.assertEqual(cli["main"](), 0)
        self.assertEqual(json.loads(output.getvalue())["state"], "scheduled")
        with mock.patch.object(sys, "argv", arguments), mock.patch.dict("os.environ", {"HARNESS_RUN_DIR": "fixture"}), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                cli["main"]()
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
