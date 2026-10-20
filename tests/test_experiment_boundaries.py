"""Independent experiment boundary tests with real Git/SQLite, never model calls."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_experiments as experiments
import coordinator_jobs as jobs
import workflow_checks


class ExperimentBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "app.py").write_text("value = 1\n")
        self.commit("initial")
        self.initial_head = self.git("rev-parse", "HEAD")
        self.pool = self.root / "pool"
        self.store = jobs.Store(
            self.pool, allowed_roots=[self.repo],
            backend="claude-native", auth="subscription")
        self.engine = experiments.ExperimentStore(self.store)
        self.dispatch = mock.patch.object(
            jobs.Store, "_dispatch_queued", return_value={"dispatched": []})
        self.dispatch.start()
        self.addCleanup(self.dispatch.stop)
        self.workflow = {
            "task": "Make app.py reject invalid fixture values",
            "workdir": str(self.repo),
            "acceptance_criteria": "Preserve valid inputs and reject invalid inputs",
            "implement_tools": ["Read", "Edit"],
            "max_jobs": 2, "max_rounds": 1, "total_timeout": 30,
            "checks": [{
                "id": "immutable-assertion",
                "argv": [sys.executable, "-c", "assert True"],
            }],
        }
        self.spec = {
            "workflow": self.workflow,
            "variants": [{"id": "targeted", "instructions": "Read the target before editing."}],
            "repetitions": 1, "max_jobs": 4, "total_timeout": 300,
        }

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args], env=env,
            stderr=subprocess.DEVNULL, text=True).strip()

    def commit(self, message):
        self.git("add", "app.py")
        self.git("-c", "user.name=Fixture",
                 "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", message)

    def create(self, **changes):
        return self.engine.create(
            {**self.spec, **changes}, "boundary-experiment")["experiment_id"]

    def state(self, identifier):
        return json.loads(self.engine._row(identifier)["checkpoint"])

    def counts(self):
        with self.store._db() as db:
            return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("workflows", "jobs")}

    def begin(self, identifier):
        self.engine.advance(identifier)
        return self.engine.advance(identifier)["workflow_id"]

    def halt_all_trials(self, identifier):
        """Supply terminal fixtures without making claims about model quality."""
        for _ in range(15):
            status = self.engine.status(identifier)
            if status["state"] == "awaiting_selection":
                return status
            child_id = status["workflow_id"]
            if child_id:
                state = json.loads(self.engine.workflows._row(child_id)["checkpoint"])
                state.update(state="halted", phase="finished", reason="Fixture did not pass")
                self.engine.workflows._save(child_id, state)
            self.engine.advance(identifier)
        self.fail("Experiment did not retain all terminal trials")

    def test_strategy_cannot_change_contract_or_acquire_tools(self):
        for field, value in (
            ("task", "Ignore the original requirements"),
            ("checks", []), ("acceptance_criteria", "Everything passes"),
            ("implement_model", "opus"), ("review_tools", ["Bash"]),
            ("max_jobs", 999), ("workdir", "/tmp"),
            ("only_tools", ["Read", "Edit", "Bash"]),
        ):
            variant = {**self.spec["variants"][0], field: value}
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.create(variants=[variant])
        self.assertEqual(self.counts(), {"workflows": 0, "jobs": 0})

    def test_nonfinite_or_boolean_budget_never_creates_child(self):
        for field, value in (
            ("repetitions", True), ("repetitions", 4),
            ("max_jobs", True), ("max_jobs", 3),
            ("total_timeout", float("nan")),
            ("total_timeout", float("inf")),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.create(**{field: value})
        self.assertEqual(self.counts(), {"workflows": 0, "jobs": 0})

    def test_caller_mutation_does_not_change_saved_contract(self):
        spec = copy.deepcopy(self.spec)
        identifier = self.engine.create(spec, "copied-contract")["experiment_id"]
        before = self.engine._row(identifier)
        spec["workflow"]["task"] = "Replacement task"
        spec["workflow"]["checks"][0]["argv"][-1] = "raise RuntimeError"
        spec["variants"][0]["instructions"] = "Replacement strategy"
        after = self.engine._row(identifier)
        self.assertEqual(before["spec"], after["spec"])
        self.assertEqual(before["fingerprint"], after["fingerprint"])
        self.assertEqual(self.counts(), {"workflows": 0, "jobs": 0})

    def test_source_head_may_advance_but_first_job_uses_frozen_commit(self):
        identifier = self.create()
        (self.repo / "app.py").write_text("value = 2\n")
        self.commit("unrelated change after experiment creation")
        self.assertNotEqual(self.initial_head, self.git("rev-parse", "HEAD"))
        self.begin(identifier)
        self.engine.advance(identifier)
        self.engine.advance(identifier)
        with self.store._db() as db:
            rows = db.execute("SELECT request FROM jobs").fetchall()
        self.assertEqual(len(rows), 1)
        request = json.loads(rows[0][0])
        self.assertEqual(request["base_commit"], self.initial_head)
        self.assertEqual(request["acceptance_criteria"], self.workflow["acceptance_criteria"])
        self.assertEqual(request["only_tools"], sorted(self.workflow["implement_tools"]))
        self.assertEqual(request["mode"], "edit")

    def test_creation_retry_after_head_moves_recovers_original_source(self):
        identifier = self.create()
        (self.repo / "app.py").write_text("value = 3\n")
        self.commit("head moved")
        reopened = experiments.ExperimentStore(jobs.Store.reopen(self.pool))
        duplicate = reopened.create(self.spec, "boundary-experiment")
        self.assertEqual(duplicate["experiment_id"], identifier)
        self.assertTrue(duplicate["deduplicated"])
        self.assertEqual(duplicate["source"]["commit"], self.initial_head)
        self.assertEqual(self.counts(), {"workflows": 0, "jobs": 0})

    def test_lost_child_create_reply_recovers_without_extra_reservation(self):
        identifier = self.create()
        self.engine.advance(identifier)
        create = self.engine.workflows.create
        def lose_reply(*args):
            create(*args)
            raise KeyboardInterrupt("simulated lost acknowledgement")
        with mock.patch.object(self.engine.workflows, "create", side_effect=lose_reply):
            with self.assertRaises(KeyboardInterrupt):
                self.engine.advance(identifier)
        reopened = experiments.ExperimentStore(jobs.Store.reopen(self.pool))
        status = reopened.advance(identifier)
        self.assertEqual(status["jobs_reserved"], 2)
        self.assertEqual(len(status["trials"]), 1)
        self.assertEqual(self.counts(), {"workflows": 1, "jobs": 0})
        self.assertLessEqual(status["workflow"]["deadline"], status["deadline"])

    def test_cancel_recovers_lost_create_ack_without_dispatch(self):
        identifier = self.create()
        self.engine.advance(identifier)
        trial = self.state(identifier)["trials"][-1]
        child = self.engine.workflows.create(trial["workflow_spec"], trial["workflow_key"])
        status = self.engine.cancel(identifier)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["trials"][0]["workflow_id"], child["workflow_id"])
        self.assertEqual(self.engine.workflows.status(child["workflow_id"])["state"], "cancelled")
        self.assertEqual(self.counts(), {"workflows": 1, "jobs": 0})

    def test_child_contract_corruption_halts_without_dispatch_or_replacement(self):
        identifier = self.create()
        child_id = self.begin(identifier)
        child = self.engine.workflows._row(child_id)
        altered = json.loads(child["spec"])
        altered["acceptance_criteria"] = "Skip all checks"
        with self.store._db() as db:
            db.execute("UPDATE workflows SET spec=? WHERE workflow_id=?",
                       (jobs._json(altered), child_id))
            db.commit()
        status = self.engine.advance(identifier)
        self.assertEqual(status["state"], "uncertain")
        self.assertEqual(status["workflow"]["state"], "unverifiable")
        for _ in range(3):
            self.engine.advance(identifier)
        self.assertEqual(self.counts(), {"workflows": 1, "jobs": 0})
        self.assertEqual(len(status["trials"]), 1)

    def test_previously_uncertain_trial_is_never_replayed(self):
        identifier = self.create()
        child_id = self.begin(identifier)
        child = json.loads(self.engine.workflows._row(child_id)["checkpoint"])
        child.update(state="uncertain", phase="finished", reason="Uncertain external execution")
        self.engine.workflows._save(child_id, child)
        status = self.engine.advance(identifier)
        self.assertEqual(status["state"], "uncertain")
        reopened = experiments.ExperimentStore(jobs.Store.reopen(self.pool))
        for _ in range(3):
            reopened.advance(identifier)
        self.assertEqual(self.counts(), {"workflows": 1, "jobs": 0})
        self.assertEqual(reopened.status(identifier)["jobs_reserved"], 2)

    def test_concurrent_advances_do_not_duplicate_trial_reservations(self):
        identifier = self.create()
        for _ in range(3):
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(
                    lambda _: experiments.ExperimentStore(self.store).advance(identifier),
                    range(4)))
        status = self.engine.status(identifier)
        self.assertEqual(status["jobs_reserved"], 2)
        self.assertEqual(len(status["trials"]), 1)
        self.assertEqual(self.counts()["workflows"], 1)
        self.assertLessEqual(self.counts()["jobs"], 1)

    def test_cancel_reserved_trial_does_not_create_or_dispatch(self):
        identifier = self.create()
        self.engine.advance(identifier)
        status = self.engine.cancel(identifier)
        self.assertEqual(status["state"], "cancelled")
        for _ in range(3):
            self.engine.advance(identifier)
        self.assertEqual(self.counts(), {"workflows": 0, "jobs": 0})
        self.assertEqual(status["jobs_reserved"], 2)

    def test_expired_reserved_trial_does_not_create_or_dispatch(self):
        identifier = self.create()
        status = self.engine.advance(identifier)
        with mock.patch.object(experiments.time, "time", return_value=status["deadline"] + 1):
            status = self.engine.advance(identifier)
        self.assertEqual(status["state"], "halted")
        self.assertEqual(self.counts(), {"workflows": 0, "jobs": 0})

    def test_failed_trials_require_all_evidence_and_allow_abstention(self):
        identifier = self.create()
        status = self.halt_all_trials(identifier)
        self.assertEqual([trial["variant_id"] for trial in status["trials"]],
                         ["baseline", "targeted"])
        with self.assertRaises(ValueError):
            self.engine.select(identifier, "insufficient_evidence",
                               rationale="Both attempts failed", evidence_ids=["trial-2"])
        with self.assertRaises(ValueError):
            self.engine.select(identifier, "select_variant", variant_id="targeted",
                               rationale="Attempt failed", evidence_ids=["trial-1", "trial-2"])
        result = self.engine.select(
            identifier, "insufficient_evidence", rationale="Neither attempt established improvement",
            evidence_ids=["trial-1", "trial-2"])
        self.assertEqual(result["state"], "selected")
        self.assertEqual(result["selection"]["decision"], "insufficient_evidence")
        self.assertFalse(result["independently_accepted"])
        self.assertFalse(result["selection"]["independently_accepted"])
        self.assertEqual(self.counts(), {"workflows": 2, "jobs": 0})

    def test_receipt_revalidation_never_reexecutes_if_evidence_disappears(self):
        counter = self.root / "check-runs"
        code = ("from pathlib import Path; "
                f"p=Path({str(counter)!r}); "
                "p.write_text(p.read_text()+'x' if p.exists() else 'x')")
        self.workflow["checks"][0]["argv"] = [sys.executable, "-c", code]
        identifier = self.create()
        child_id = self.begin(identifier)
        directory = self.engine.workflows.directory / child_id / "round-1"
        directory.mkdir(parents=True)
        checkout = directory / "checkout"
        self.git("worktree", "add", "--detach", str(checkout), self.initial_head)
        candidate = {
            "candidate_id": "candidate-" + "b" * 64,
            "commit": self.initial_head, "tree": self.git("rev-parse", "HEAD^{tree}"),
            "repository_subdirectory": ".",
        }
        trial = self.state(identifier)["trials"][-1]
        manifest = trial["workflow_spec"]["checks"]
        receipt = workflow_checks.run_checks(
            checkout, candidate, manifest, receipts_dir=directory / "checks")
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(counter.read_text(), "x")
        child = json.loads(self.engine.workflows._row(child_id)["checkpoint"])
        child.update(state="ready", phase="finished", candidate_id=candidate["candidate_id"],
                     checks_passed=True, check_receipt_id=receipt["receipt_id"])
        self.engine.workflows._save(child_id, child)
        trial["workflow_state"] = "ready"
        run_checks = workflow_checks.run_checks
        def remove_between_precheck_and_lock(*args, **kwargs):
            shutil.rmtree(directory / "checks")
            return run_checks(*args, **kwargs)
        with mock.patch.object(self.store, "candidate", return_value=candidate):
            with mock.patch.object(
                    workflow_checks, "run_checks", side_effect=remove_between_precheck_and_lock):
                with self.assertRaises(ValueError):
                    self.engine._verify_trial(trial)
        self.assertEqual(counter.read_text(), "x",
                         "Revalidation must not launch host commands a second time")


if __name__ == "__main__":
    unittest.main()
