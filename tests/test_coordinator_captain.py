"""Captain policy regressions: real SQLite/Git, no model dispatch, no network."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_captain as captains
import coordinator_jobs as jobs


def step(identifier, kind="read", depends_on=(), task=None, acceptance="Observable result"):
    return {"id": identifier, "title": f"Step {identifier}", "kind": kind,
            "task": task or f"Carry out fixture assignment {identifier}.",
            "acceptance": acceptance, "depends_on": list(depends_on)}


def plan(*steps, title="Fixture plan"):
    return {"title": title, "steps": list(steps)}


class CaptainTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "app.py").write_text("value = 1\n")
        self.git("add", "app.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.pool = self.root / "pool"
        self.store = jobs.Store(self.pool, allowed_roots=[self.repo],
                                backend="claude-native", auth="subscription")
        self.captains = captains.CaptainStore(self.store)
        # Persist genuine coordinator job requests, but never launch a model.
        self.dispatch = mock.patch.object(jobs.Store, "_dispatch_queued",
                                          return_value={"dispatched": []})
        self.dispatch.start()
        self.addCleanup(self.dispatch.stop)
        self.checks = [{"id": "fixture", "argv": [sys.executable, "-c", "assert True"],
                        "timeout_seconds": 30}]

    # ------------------------------------------------------------------ fixtures

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       stderr=subprocess.DEVNULL, text=True).strip()

    def spec(self, **changes):
        value = {"goal": "Fixture goal", "workdir": str(self.repo),
                 "acceptance_criteria": "Fixture acceptance criteria",
                 "max_steps": 4, "max_jobs": 12, "max_retries_per_step": 1,
                 "max_replans": 1, "max_turns": 4, "per_job_timeout": 30,
                 "total_timeout": 120}
        value.update(changes)
        return value

    def create(self, key=None, **changes):
        if not hasattr(self, "_keys"):
            self._keys = 0
        if key is None:
            self._keys += 1
            key = f"fixture-{self._keys}"
        return self.captains.create(self.spec(**changes), key)["captain_id"]

    def state(self, identifier):
        return json.loads(self.captains._row(identifier)["checkpoint"])

    def counts(self):
        with self.store._db() as db:
            return (db.execute("SELECT count(*) FROM jobs").fetchone()[0],
                    db.execute("SELECT count(*) FROM workflows").fetchone()[0])

    def job_rows(self, key):
        with self.store._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM jobs WHERE idempotency_key=?", (key,))]

    def complete(self, job_id, summary, *, outcome="succeeded", task_outcome="succeeded",
                 state="completed", evidence=("fixture evidence",)):
        result = {"task_outcome": task_outcome,
                  "worker_report": {"outcome": outcome, "summary": summary,
                                    "evidence": list(evidence), "changes": [], "blockers": []}}
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state=?, result=?, updated_at=? WHERE job_id=?",
                       (state, jobs._json(result), jobs._now(), job_id))
            db.commit()

    def complete_plan(self, identifier, value):
        self.complete(self.state(identifier)["plan_job_id"], jobs._json(value))

    def complete_decision(self, identifier, value):
        self.complete(self.state(identifier)["decision_job_id"], jobs._json(value))

    def tick(self, identifier):
        return self.captains.tick(identifier)

    def planned(self, steps, **changes):
        """Create a captain and finish its planning job with this plan."""
        identifier = self.create(**changes)
        self.tick(identifier)
        self.complete_plan(identifier, plan(*steps))
        self.tick(identifier)
        self.assertEqual(self.state(identifier)["phase"], "dispatching")
        return identifier

    # -------------------------------------------------------------- specification

    def test_specification_rejects_unknown_fields_and_bad_budgets(self):
        for change in ({"continuous": True}, {"max_steps": True}, {"max_steps": 9},
                       {"max_jobs": 2}, {"max_retries_per_step": 3},
                       {"max_replans": -1}, {"total_timeout": float("inf")},
                       {"per_job_timeout": 0}, {"allow_code": "yes"},
                       {"workdir": str(self.root)}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.create(key="invalid", **change)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM captains").fetchone()[0], 0)

    def test_code_steps_require_host_authored_execute_checks(self):
        for change in ({"allow_code": True},
                       {"allow_code": True, "checks": [{"id": "manual", "mode": "manual"}]},
                       {"allow_code": True, "checks": self.checks, "max_jobs": 5}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.create(key="invalid", **change)

    def test_exact_free_route_keeps_its_catalog_id(self):
        store = type("Store", (), {"execution": {"backend": "fcc"}})()
        holder = type("Holder", (), {"store": store})()
        with mock.patch.object(captains, "resolve_alias",
                               return_value=("catalog", {"id": "vendor/model:free"})):
            self.assertEqual(captains.CaptainStore._model(holder, "vendor/model:free", "north"),
                             "vendor/model:free")
        with mock.patch.object(captains, "resolve_alias", return_value=("north", {"id": "vendor/other:free"})):
            self.assertEqual(captains.CaptainStore._model(holder, None, "north"), "north")

    def test_create_is_idempotent_and_rejects_a_changed_specification(self):
        identifier = self.create(key="fixture-captain")
        reopened = captains.CaptainStore(jobs.Store.reopen(self.pool))
        again = reopened.create(self.spec(), "fixture-captain")
        self.assertEqual(again["captain_id"], identifier)
        self.assertTrue(again["deduplicated"])
        self.assertEqual(again["spec_sha256"], self.captains.status(identifier)["spec_sha256"])
        with self.assertRaises(ValueError):
            reopened.create(self.spec(max_steps=3), "fixture-captain")

    # ------------------------------------------------------------------ contracts

    def plan_spec(self, **changes):
        return {**captains.DEFAULTS, "checks": [], **changes}

    def test_plan_contract_rejects_unsafe_or_unbounded_plans(self):
        spec = self.plan_spec(allow_code=True, max_steps=4)
        cases = {
            "prose": "not json",
            "duplicate keys": '{"title":"a","title":"b","steps":[]}',
            "unknown top field": json.dumps({"title": "t", "steps": [step("a")], "budget": 99}),
            "unknown step field": json.dumps(plan({**step("a"), "argv": ["sh"]})),
            "duplicate ids": json.dumps(plan(step("a"), step("a"))),
            "cycle": json.dumps(plan(step("a", depends_on=["b"]), step("b", depends_on=["a"]))),
            "self dependency": json.dumps(plan(step("a", depends_on=["a"]))),
            "unknown dependency": json.dumps(plan(step("a", depends_on=["missing"]))),
            "too many steps": json.dumps(plan(*[step(f"s{index}") for index in range(5)])),
            "three code steps": json.dumps(plan(*[step(f"c{index}", "code") for index in range(3)])),
            "oversized task": json.dumps(plan(step("a", task="x" * 769))),
            "oversized acceptance": json.dumps(plan(step("a", acceptance="x" * 257))),
            "oversized plan": json.dumps(plan(*[
                {**step(f"s{index}"), "title": "x" * 128, "task": "x" * 768, "acceptance": "x" * 256}
                for index in range(4)])),
            "empty steps": json.dumps(plan()),
        }
        for name, summary in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                captains.parse_plan(summary, spec)
        read_only = self.plan_spec(allow_code=False)
        with self.assertRaises(ValueError):
            captains.parse_plan(json.dumps(plan(step("c", "code"))), read_only)
        accepted = captains.parse_plan(json.dumps(plan(step("a"), step("b", depends_on=["a"]))), spec)
        self.assertEqual([item["id"] for item in accepted["steps"]], ["a", "b"])

    def test_decision_contract_rejects_malformed_and_unsafe_choices(self):
        spec = self.plan_spec(allow_code=True, max_steps=4)
        cases = {
            "prose": "continue please",
            "unknown decision": json.dumps({"decision": "publish", "reason": "because"}),
            "steps without replan": json.dumps({"decision": "continue", "reason": "ok",
                                               "steps": [step("a")]}),
            "replan without steps": json.dumps({"decision": "replan", "reason": "ok"}),
            "oversized reason": json.dumps({"decision": "ask_host", "reason": "x" * 401}),
            "duplicate keys": '{"decision":"continue","decision":"retry","reason":"x"}',
        }
        for name, summary in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                captains.parse_decision(summary, spec)
        parsed = captains.parse_decision(json.dumps({"decision": "replan", "reason": "retry plan",
                                                     "steps": [step("c", "code")]}), spec)
        self.assertEqual(parsed["steps"][0]["kind"], "code")

    # ------------------------------------------------------------------ behaviour

    def test_read_steps_advance_with_a_validated_decision_until_review(self):
        identifier = self.planned([step("first"), step("second", depends_on=["first"])])
        before = self.counts()[0]
        self.tick(identifier)
        request = json.loads(self.job_rows(f"{identifier}:first:1")[0]["request"])
        self.assertEqual(request["mode"], "read")
        self.assertEqual(request["only_tools"], ["Glob", "Grep", "Read"])
        self.assertEqual(self.counts()[0], before + 1)
        self.complete(self.state(identifier)["steps"][0]["job_id"], "Found app.py on line 1")
        self.assertEqual(self.tick(identifier)["phase"], "deciding")
        self.tick(identifier)
        self.complete_decision(identifier, {"decision": "continue", "reason": "Second step is still correct"})
        self.assertEqual(self.tick(identifier)["phase"], "dispatching")
        self.tick(identifier)
        self.complete(self.state(identifier)["steps"][1]["job_id"], "Second observation")
        result = self.tick(identifier)
        self.assertEqual(result["state"], "ready_for_review")
        self.assertFalse(result["independently_accepted"])
        self.assertEqual([item["state"] for item in result["steps"]], ["done", "done"])
        jobs_after = self.counts()[0]
        for _ in range(3):
            self.assertEqual(self.tick(identifier)["state"], "ready_for_review")
        self.assertEqual(self.counts()[0], jobs_after)

    def test_failed_step_never_dispatches_its_dependents(self):
        identifier = self.planned([step("first"), step("second", depends_on=["first"])])
        self.tick(identifier)
        self.complete(self.state(identifier)["steps"][0]["job_id"], "Fixture refusal",
                      outcome="blocked", task_outcome="blocked")
        self.assertEqual(self.tick(identifier)["phase"], "deciding")
        self.tick(identifier)
        self.complete_decision(identifier, {"decision": "continue", "reason": "Proceed with the rest"})
        self.assertEqual(self.tick(identifier)["phase"], "dispatching")
        value = self.tick(identifier)
        self.assertEqual(value["state"], "needs_host")
        self.assertEqual(self.job_rows(f"{identifier}:second:1"), [])
        self.assertEqual([item["state"] for item in self.state(identifier)["steps"]], ["failed", "pending"])

    def test_exhausted_job_budget_stops_before_another_submit(self):
        identifier = self.planned([step("first"), step("second", depends_on=["first"])], max_jobs=3)
        self.tick(identifier)
        self.complete(self.state(identifier)["steps"][0]["job_id"], "First observation")
        self.tick(identifier)
        self.tick(identifier)
        self.complete_decision(identifier, {"decision": "continue", "reason": "Second step remains"})
        self.assertEqual(self.tick(identifier)["phase"], "dispatching")
        before = self.counts()
        value = self.tick(identifier)
        self.assertEqual(value["state"], "needs_host")
        self.assertIn("budget", value["reason"])
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.tick(identifier)["state"], "needs_host")

    def test_lost_job_acknowledgement_recovers_one_job_by_key(self):
        identifier = self.create()
        original = self.captains.store.submit

        def crash(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch.object(self.captains.store, "submit", side_effect=crash), \
                self.assertRaises(KeyboardInterrupt):
            self.tick(identifier)
        self.assertEqual(len(self.job_rows(f"{identifier}:plan:1")), 1)
        self.assertEqual(self.state(identifier)["jobs_used"], 1)
        reopened = captains.CaptainStore(jobs.Store.reopen(self.pool))
        value = reopened.tick(identifier)
        self.assertEqual(value["jobs_used"], 1)
        recovered = self.state(identifier)["plan_job_id"]
        self.assertEqual(recovered, self.job_rows(f"{identifier}:plan:1")[0]["job_id"])
        self.assertEqual(len(self.job_rows(f"{identifier}:plan:1")), 1)
        self.assertEqual(reopened.status(identifier)["state"], "running")

    def test_lost_workflow_create_acknowledgement_recovers_one_workflow(self):
        identifier = self.planned([step("change", "code")], allow_code=True, checks=self.checks, max_steps=2)
        original = self.captains.workflows.create

        def crash(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch.object(self.captains.workflows, "create", side_effect=crash), \
                self.assertRaises(KeyboardInterrupt):
            self.tick(identifier)
        self.assertEqual(self.counts()[1], 1)
        self.assertIsNone(self.state(identifier)["steps"][0]["workflow_id"])
        reopened = captains.CaptainStore(jobs.Store.reopen(self.pool))
        reopened.tick(identifier)
        self.assertEqual(self.counts()[1], 1)
        workflow_id = self.state(identifier)["steps"][0]["workflow_id"]
        self.assertTrue(workflow_id)
        self.assertEqual(self.counts()[1], 1)

    def test_uncertain_job_and_workflow_stop_without_replay(self):
        identifier = self.planned([step("first")])
        self.tick(identifier)
        job_id = self.state(identifier)["steps"][0]["job_id"]
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='uncertain', updated_at=? WHERE job_id=?",
                       (jobs._now(), job_id))
            db.commit()
        value = self.tick(identifier)
        self.assertEqual(value["state"], "uncertain")
        before = self.counts()
        for _ in range(3):
            self.assertEqual(self.tick(identifier)["state"], "uncertain")
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.job_rows(f"{identifier}:first:1")[0]["state"], "uncertain")

        code = self.planned([step("change", "code")], allow_code=True, checks=self.checks, max_steps=2)
        self.tick(code)
        workflow_id = self.state(code)["steps"][0]["workflow_id"]
        checkpoint = json.loads(self.captains.workflows._row(workflow_id)["checkpoint"])
        checkpoint.update(state="uncertain", phase="finished", reason="Fixture uncertainty")
        self.captains.workflows._save(workflow_id, checkpoint)
        self.assertEqual(self.tick(code)["state"], "uncertain")
        self.assertEqual(self.state(code)["steps"][0]["state"], "running")
        self.assertEqual(self.counts()[1], 1)

    def test_identical_consecutive_failures_stop_as_needs_host(self):
        identifier = self.planned([step("first")])
        self.tick(identifier)
        self.complete(self.state(identifier)["steps"][0]["job_id"], "Same refusal",
                      outcome="blocked", task_outcome="blocked")
        self.tick(identifier)
        self.tick(identifier)
        self.complete_decision(identifier, {"decision": "retry", "reason": "One more attempt is valid"})
        self.tick(identifier)
        self.assertEqual(self.state(identifier)["phase"], "dispatching")
        self.tick(identifier)
        self.assertEqual(self.state(identifier)["steps"][0]["attempts"], 2)
        self.complete(self.state(identifier)["steps"][0]["job_id"], "Same refusal",
                      outcome="blocked", task_outcome="blocked")
        value = self.tick(identifier)
        self.assertEqual(value["state"], "needs_host")
        self.assertIn("identical", value["reason"])

    def test_decider_finish_and_ask_host_stop_for_the_owner(self):
        identifier = self.planned([step("first"), step("second", depends_on=["first"])])
        self.tick(identifier)
        self.complete(self.state(identifier)["steps"][0]["job_id"], "First observation")
        self.tick(identifier)
        self.tick(identifier)
        self.complete_decision(identifier, {"decision": "finish", "reason": "Goal is already satisfied"})
        value = self.tick(identifier)
        self.assertEqual(value["state"], "needs_host")
        self.assertIn("host review", value["reason"])
        self.assertEqual(value["decisions"][-1]["decision"], "finish")
        self.assertFalse(value["independently_accepted"])
        self.assertEqual(self.job_rows(f"{identifier}:second:1"), [])

        other = self.planned([step("first"), step("second", depends_on=["first"])])
        self.tick(other)
        self.complete(self.state(other)["steps"][0]["job_id"], "First observation")
        self.tick(other)
        self.tick(other)
        self.complete_decision(other, {"decision": "ask_host", "reason": "Owner must choose scope"})
        self.assertEqual(self.tick(other)["state"], "needs_host")

    def test_cancellation_stops_dispatch_and_settles_a_live_step(self):
        identifier = self.planned([step("first"), step("second", depends_on=["first"])])
        self.tick(identifier)
        job_id = self.state(identifier)["steps"][0]["job_id"]
        with self.store._db() as db:
            db.execute("UPDATE jobs SET state='running', updated_at=? WHERE job_id=?",
                       (jobs._now(), job_id))
            db.commit()
        value = self.captains.cancel(identifier)
        self.assertEqual(value["state"], "cancelling")
        self.complete(job_id, "Stopped work")
        self.assertEqual(self.tick(identifier)["state"], "cancelled")
        before = self.counts()
        for _ in range(3):
            self.assertEqual(self.tick(identifier)["state"], "cancelled")
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.job_rows(f"{identifier}:second:1"), [])

    def test_second_driver_gets_advance_busy(self):
        identifier = self.create()
        lease = jobs._lease(self.captains._directory(identifier) / "advance.lock")
        try:
            self.assertIsNotNone(lease)
            before = self.state(identifier)
            self.assertTrue(self.tick(identifier)["advance_busy"])
            self.assertEqual(self.state(identifier), before)
        finally:
            lease.close()
        self.assertFalse(self.tick(identifier).get("advance_busy", False))

    def test_status_and_list_hide_the_goal_while_brief_shows_it(self):
        secret = "PRIVATE GOAL TEXT 42"
        identifier = self.create(key="privacy", goal=secret)
        status = self.captains.status(identifier)
        listing = self.captains.list()
        self.assertNotIn(secret, jobs._json(status))
        self.assertNotIn(secret, jobs._json(listing))
        self.assertFalse(status["independently_accepted"])
        self.assertFalse(listing[0]["independently_accepted"])
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            print(self.captains.brief(identifier), end="")
        self.assertIn(secret, stream.getvalue())
        self.assertIn("not recorded", stream.getvalue())


class CaptainCodeWorkflowTests(unittest.TestCase):
    """A captain code step runs one real workflow to a terminal state.

    The coordinator, Git worktrees, candidate capture, host checks and review
    bundling are the real implementations; only the model process is replaced by
    the repository's inert runner, and the planner summary is supplied as data.
    """

    WAIT_SECONDS = 180

    def setUp(self):
        import test_coordinator_jobs
        from test_coordinator_workflows import review_runner_source
        self.fixture = test_coordinator_jobs.CoordinatorJobsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fixture.git_repo()
        # The shared runner also serves read-only jobs that are not reviews, so
        # only a real review bundle makes it emit a verdict.
        runner = review_runner_source().replace(
            "if 'Write' not in a.only_tools.split(','):",
            "if 'Write' not in a.only_tools.split(',') and 'Bundle reference: ' in task:")
        # First-round approval has no previous finding to resolve.
        runner = runner.replace("'resolved_findings': [{'id': 'value', 'evidence': 'app.py:1 now sets value = 1'}] if fixed else []",
                                "'resolved_findings': []")
        self.fixture.runner.write_text(runner)
        self.store = self.fixture.store
        self.workspace = self.fixture.workspace
        self.captains = captains.CaptainStore(self.store)

    def checkpoint(self, identifier):
        return json.loads(self.captains._row(identifier)["checkpoint"])

    def test_code_step_reaches_workflow_terminal_state_and_captain_review(self):
        spec = {"goal": "Fix only app.py so it stores value one, then prove it.",
                "workdir": str(self.workspace),
                "acceptance_criteria": "app.py contains value one and the host check passes",
                "checks": [{"id": "value-check", "argv": [
                    sys.executable, "-c",
                    "from pathlib import Path; assert Path('app.py').read_text().strip() == 'value = 1'"],
                    "timeout_seconds": 60}],
                "allow_code": True, "max_steps": 2, "max_jobs": 8, "max_turns": 4,
                "per_job_timeout": 30, "total_timeout": 180}
        identifier = self.captains.create(spec, "code-step-captain")["captain_id"]
        self.captains.tick(identifier)
        job_id = self.checkpoint(identifier)["plan_job_id"]
        self.assertIsNotNone(job_id)
        self.assertEqual(self.fixture.finished(job_id, timeout=self.WAIT_SECONDS)["state"], "completed")
        # The planner is model output; substitute a bounded plan as data.
        plan_value = plan(step("fix", "code", task="Fix only app.py so it stores value one.",
                               acceptance="app.py stores value one and the check passes"))
        with self.store._db() as db:
            db.execute("UPDATE jobs SET result=? WHERE job_id=?",
                       (jobs._json({"task_outcome": "succeeded", "worker_report": {
                           "outcome": "succeeded", "summary": jobs._json(plan_value),
                           "evidence": ["fixture plan"], "changes": [], "blockers": []}}), job_id))
            db.commit()
        self.assertEqual(self.captains.tick(identifier)["phase"], "dispatching")
        deadline = time.monotonic() + self.WAIT_SECONDS
        value = self.captains.tick(identifier)
        while value["state"] not in captains.TERMINAL:
            self.assertLess(time.monotonic(), deadline, f"Captain did not reach a terminal state: {value}")
            time.sleep(.05)
            value = self.captains.tick(identifier)
        state = self.checkpoint(identifier)
        workflow_id = state["steps"][0]["workflow_id"]
        self.assertIsNotNone(workflow_id)
        workflow = self.captains.workflows.status(workflow_id)
        self.assertEqual(workflow["state"], "ready", workflow)
        self.assertFalse(workflow["independently_accepted"])
        self.assertTrue(workflow["checks_passed"])
        self.assertEqual([item["status"] for item in workflow["check_summary"]], ["passed"])
        self.assertEqual(value["state"], "ready_for_review", value)
        self.assertEqual(value["steps"][0]["state"], "done")
        self.assertRegex(value["steps"][0]["candidate_id"], r"^candidate-[0-9a-f]+$")
        self.assertFalse(value["independently_accepted"])
        self.assertFalse((self.workspace / "app.py").exists())
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE idempotency_key LIKE ?",
                                        (f"{identifier}:decide:%",)).fetchone()[0], 0)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 1)
        for _ in range(3):
            self.assertEqual(self.captains.tick(identifier)["state"], "ready_for_review")


if __name__ == "__main__":
    unittest.main()
