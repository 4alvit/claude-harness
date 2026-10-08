"""Bounded plan validation, durable dispatch recovery and real job integration."""
import asyncio
import copy
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import jobs, plans


PLAN = {"title": "Build a checked result", "steps": [
    {"id": "build", "title": "Create result", "task": "Write result.txt containing 42.",
     "depends_on": [], "acceptance": "The file contains exactly 42."},
    {"id": "verify", "title": "Verify result", "task": "Read result.txt and verify its content.",
     "depends_on": ["build"], "acceptance": "The content is exactly 42."},
]}


class FakeJobs:
    def __init__(self, root):
        self.projects = {"project": root}
        self.providers = {"free": {"argv": ["fixture"], "cost_class": "free"},
                          "other": {"argv": ["other-fixture"], "cost_class": "subscription"}}
        self.rows = {}
        self.calls = []
        self.cancelled = []
        self.after_submit = None

    async def submit(self, **request):
        self.calls.append(copy.deepcopy(request))
        for row in self.rows.values():
            if row["idempotency_key"] == request["idempotency_key"]:
                return copy.deepcopy(row)
        key = "job-" + str(len(self.rows) + 1)
        row = dict(request, id=key, job_id=key, status="queued", stdout="", stderr="", error_code=None)
        self.rows[key] = row
        if self.after_submit:
            await self.after_submit(row)
        return copy.deepcopy(row)

    def get(self, key):
        return copy.deepcopy(self.rows[key])

    def summaries(self):
        return [self.get(key) for key in self.rows]

    async def cancel(self, key):
        self.cancelled.append(key)
        self.rows[key].update(status="cancelled", error_code="cancelled")
        return self.get(key)

    def finish(self, key, output="Completed and checked.", status="completed"):
        self.rows[key].update(status=status, stdout=output)


class ValidationTests(unittest.TestCase):
    def test_valid_graph_and_closed_schema(self):
        title, steps = plans.validate_plan(json.dumps(PLAN))
        self.assertEqual(title, PLAN["title"])
        self.assertEqual(steps[1]["depends_on"], ["build"])
        self.assertTrue(all(step["status"] == "pending" and step["job_id"] is None for step in steps))
        self.assertEqual(plans.validate_plan('```json\n' + json.dumps(PLAN) + '\n```')[0], title)
        unknown = copy.deepcopy(PLAN)
        unknown["command"] = "do not execute"
        with self.assertRaises(ValueError):
            plans.validate_plan(json.dumps(unknown))
        unknown = copy.deepcopy(PLAN)
        unknown["steps"][0]["provider_id"] = "paid"
        with self.assertRaises(ValueError):
            plans.validate_plan(json.dumps(unknown))

    def test_reject_cycles_missing_dependencies_duplicate_ids_and_fields(self):
        mutations = [
            lambda p: p["steps"][0].update(depends_on=["verify"]),
            lambda p: p["steps"][0].update(depends_on=["missing"]),
            lambda p: p["steps"][0].update(depends_on=["build"]),
            lambda p: p["steps"][1].update(id="build"),
            lambda p: p["steps"][1].update(depends_on=["build", "build"]),
            lambda p: p["steps"][1].update(depends_on=[{}]),
            lambda p: p["steps"][0].pop("acceptance"),
            lambda p: p["steps"][0].update(id="../escape"),
            lambda p: p["steps"][0].update(task="é" * 769),
            lambda p: p.update(steps=[]),
        ]
        for mutation in mutations:
            value = copy.deepcopy(PLAN)
            mutation(value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                plans.validate_plan(json.dumps(value))
        with self.assertRaises(ValueError):
            plans.validate_plan('{"title":"one","title":"two","steps":[]}')
        with self.assertRaises(ValueError):
            plans.validate_plan(json.dumps(PLAN), max_steps=1)
        with self.assertRaises(ValueError):
            plans.validate_plan('\ud800')
        with self.assertRaises(ValueError):
            plans.validate_plan("prefix " + json.dumps(PLAN))

    def test_normalizer_ignores_tool_output_and_unwraps_native_text(self):
        self.assertEqual(plans.result_text({"stdout": '{"status":"SUCCESS","response":"hello"}'}), "hello")
        text = '\n'.join(json.dumps(event) for event in [
            {"type": "step_start"}, {"type": "tool", "part": {"text": "untrusted tool"}},
            {"type": "text", "part": {"text": "first"}}, {"type": "text", "part": {"text": "second"}},
        ])
        self.assertEqual(plans.result_text({"stdout": text}), "first\nsecond")
        self.assertEqual(plans.result_text({"stdout": json.dumps(PLAN)}), json.dumps(PLAN))


class PlanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.jobs = FakeJobs(self.root)
        self.manager = self.make_manager()
        await self.manager.start()

    def make_manager(self, **kwargs):
        return plans.PlanManager(self.root / "plans", self.jobs, poll_seconds=.01, **kwargs)

    async def asyncTearDown(self):
        await self.manager.stop()
        self.temp.cleanup()

    async def until(self, key, predicate, timeout=2):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = self.manager.get(key)
            if predicate(row):
                return row
            await asyncio.sleep(.01)
        self.fail(f"Plan did not reach expected condition: {self.manager.get(key)}")

    async def create(self, **kwargs):
        row = await self.manager.create("project", "free", "Build a minimal checked file.", **kwargs)
        return await self.until(row["id"], lambda item: item["planner_job_id"] is not None)

    async def ready(self, **kwargs):
        row = await self.create(**kwargs)
        self.jobs.finish(row["planner_job_id"], json.dumps(PLAN))
        return await self.until(row["id"], lambda item: item["status"] == "ready")

    async def test_explicit_run_fresh_contexts_and_separate_acceptance(self):
        row = await self.ready()
        await asyncio.sleep(.04)
        self.assertEqual(len(self.jobs.calls), 1, "Ready plan executed without owner Run")
        with self.assertRaises(ValueError):
            self.manager.accept(row["id"])
        running = await self.manager.run(row["id"])
        self.assertEqual(running["status"], "running")
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        first = row["steps"][0]["job_id"]
        await asyncio.sleep(.03)
        self.assertEqual(len(self.jobs.calls), 2, "Dependent step started before completion")
        self.jobs.finish(first, "Created result.txt. Asserted it contains 42. " + "é" * 1000)
        row = await self.until(row["id"], lambda item: item["steps"][1]["job_id"] is not None)
        second = row["steps"][1]["job_id"]
        self.assertNotEqual(first, second)
        first_prompt = self.jobs.get(first)["task"]
        second_prompt = self.jobs.get(second)["task"]
        for prompt in (first_prompt, second_prompt):
            self.assertIn("Build a minimal checked file.", prompt)
            self.assertIn(plans.HOST_CONSTRAINTS, prompt)
            self.assertLessEqual(len(prompt.encode()), jobs.MAX_TASK_BYTES)
        self.assertNotIn("Created result.txt", first_prompt)
        self.assertIn("Created result.txt", second_prompt)
        self.assertIn('"independently_accepted": false', second_prompt)
        self.assertLessEqual(len(row["steps"][0]["summary"].encode()), plans.MAX_SUMMARY_BYTES)
        self.assertEqual(self.jobs.get(first)["status"], "completed", "Ancestor auto-accepted")
        self.jobs.finish(second)
        row = await self.until(row["id"], lambda item: item["status"] == "needs_review")
        self.assertFalse(row["independently_accepted"])
        self.assertEqual(row["budgets"]["used_jobs"], 3)
        self.assertEqual(self.manager.accept(row["id"])["status"], "accepted")
        self.assertEqual(self.jobs.get(second)["status"], "completed")
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        self.assertEqual(self.manager.get(row["id"])["status"], "accepted")
        self.assertEqual(len(self.jobs.calls), 3)

    async def test_idempotent_creation_and_running_do_not_dispatch_twice(self):
        first, second = await asyncio.gather(*[self.manager.create(
            "project", "free", "same objective", idempotency_key="request") for _ in range(2)])
        self.assertEqual(first["id"], second["id"])
        with self.assertRaisesRegex(ValueError, "different request"):
            await self.manager.create("project", "free", "changed", idempotency_key="request")
        row = await self.until(first["id"], lambda item: item["planner_job_id"] is not None)
        self.jobs.finish(row["planner_job_id"], json.dumps(PLAN))
        await self.until(row["id"], lambda item: item["status"] == "ready")
        await asyncio.gather(self.manager.run(row["id"]), self.manager.run(row["id"]))
        await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        self.assertEqual(len(self.jobs.calls), 2)
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        repeated = await self.manager.create("project", "free", "same objective", idempotency_key="request")
        self.assertEqual(repeated["id"], row["id"])
        self.assertEqual(len(self.jobs.calls), 2)

    async def test_planner_failures_and_malformed_plans_never_execute(self):
        for output, status, code in (("not JSON", "completed", "invalid_plan"),
                                      ("declined", "failed", "planner_failed"),
                                      (json.dumps(PLAN), "uncertain", "planner_uncertain")):
            row = await self.create()
            self.jobs.finish(row["planner_job_id"], output, status)
            row = await self.until(row["id"], lambda item: item["status"] == "blocked")
            self.assertEqual(row["error_code"], code)
            with self.assertRaises(ValueError):
                await self.manager.run(row["id"])
        self.assertEqual(len(self.jobs.calls), 3)

    async def test_failed_or_uncertain_step_stops_all_later_work(self):
        for status in ("failed", "uncertain", "timed_out"):
            row = await self.ready()
            await self.manager.run(row["id"])
            row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
            self.jobs.finish(row["steps"][0]["job_id"], "partial side effects", status)
            blocked = await self.until(row["id"], lambda item: item["status"] == "blocked")
            self.assertEqual(blocked["steps"][1]["status"], "blocked")
            self.assertIsNone(blocked["steps"][1]["job_id"])
            self.assertEqual(blocked["error_code"], "step_" + status)
        self.assertEqual(len(self.jobs.calls), 6)

    async def test_cancel_queued_running_and_ready_preserves_effects(self):
        first = await self.create()
        cancelled = await self.manager.cancel(first["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIn(first["planner_job_id"], self.jobs.cancelled)
        ready = await self.ready()
        self.assertEqual((await self.manager.cancel(ready["id"]))["status"], "cancelled")
        row = await self.ready()
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        self.jobs.rows[row["steps"][0]["job_id"]]["status"] = "running"
        cancelled = await self.manager.cancel(row["id"])
        self.assertEqual(cancelled["steps"][0]["status"], "cancelled")
        self.assertEqual(cancelled["steps"][1]["status"], "cancelled")
        await asyncio.sleep(.03)
        self.assertEqual(len(self.jobs.calls), 4)

    async def test_cancellation_uncertainty_is_visible_and_blocks(self):
        row = await self.create()
        async def uncertain_cancel(key):
            self.jobs.rows[key]["status"] = "uncertain"
            return self.jobs.get(key)
        with mock.patch.object(self.jobs, "cancel", side_effect=uncertain_cancel):
            row = await self.manager.cancel(row["id"])
        self.assertEqual(row["status"], "blocked")
        self.assertEqual(row["error_code"], "job_uncertain")

    async def test_total_budget_cancels_queued_cooldown_and_excludes_owner_wait(self):
        row = await self.ready(total_timeout_seconds=3)
        self.assertIsNone(row["deadline"])
        await asyncio.sleep(.04)
        now = time.time()
        running = await self.manager.run(row["id"])
        self.assertGreater(running["deadline"], now + 2)
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        self.manager._plans[row["id"]]["deadline"] = time.time() - 1
        blocked = await self.until(row["id"], lambda item: item["status"] == "blocked")
        self.assertEqual(blocked["error_code"], "budget_exhausted")
        self.assertIn(row["steps"][0]["job_id"], self.jobs.cancelled)
        self.assertIsNone(blocked["steps"][1]["job_id"])
        self.assertLessEqual(self.jobs.calls[-1]["timeout_seconds"], 3)

    async def test_changed_policy_rejected_at_review_and_between_steps(self):
        row = await self.ready()
        self.jobs.providers["free"]["model"] = "changed"
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            await self.manager.run(row["id"])
        self.jobs.providers["free"].pop("model")
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        self.jobs.providers["free"]["model"] = "changed"
        self.jobs.finish(row["steps"][0]["job_id"])
        blocked = await self.until(row["id"], lambda item: item["status"] == "blocked")
        self.assertEqual(blocked["error_code"], "configuration_changed")
        self.assertEqual(len(self.jobs.calls), 2)

    async def test_restart_reconciles_existing_jobs_without_replay(self):
        row = await self.ready()
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        await self.manager.stop()
        self.jobs.finish(row["steps"][0]["job_id"], "Launch lost", "uncertain")
        self.manager = self.make_manager()
        await self.manager.start()
        blocked = await self.until(row["id"], lambda item: item["status"] == "blocked")
        self.assertEqual(blocked["error_code"], "step_uncertain")
        self.assertEqual(len(self.jobs.calls), 2)

    async def test_crash_between_submit_and_link_finds_existing_completed_job(self):
        row = await self.ready()
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        await self.manager.stop()
        actual = self.manager._plans[row["id"]]
        first_job = self.jobs.get(actual["steps"][0]["job_id"])
        actual["steps"][0].update(job_id=None, status="pending")
        actual["dispatch"] = dict(self.jobs.calls[1], step_id="build")
        self.manager._write(actual)
        self.jobs.finish(first_job["id"], "Created and checked original result.")
        self.manager = self.make_manager()
        await self.manager.start()
        recovered = await self.until(row["id"], lambda item: item["steps"][1]["job_id"] is not None)
        self.assertEqual(recovered["steps"][0]["job_id"], first_job["id"])
        self.assertIn("Created and checked", recovered["steps"][0]["summary"])
        self.assertEqual(len(self.jobs.calls), 3)

    async def test_unconfirmed_dispatch_or_missing_job_is_never_replayed(self):
        row = await self.create()
        await self.manager.stop()
        actual = self.manager._plans[row["id"]]
        actual["planner_job_id"] = None
        actual["dispatch"] = dict(self.jobs.calls[0], step_id=None)
        self.manager._write(actual)
        self.jobs.rows.clear()
        self.manager = self.make_manager()
        await self.manager.start()
        blocked = self.manager.get(row["id"])
        self.assertEqual(blocked["error_code"], "dispatch_uncertain")
        self.assertEqual(len(self.jobs.calls), 1)
        other = await self.create()
        self.jobs.rows.pop(other["planner_job_id"])
        blocked = await self.until(other["id"], lambda item: item["status"] == "blocked")
        self.assertEqual(blocked["error_code"], "missing_job")
        self.assertEqual(len(self.jobs.calls), 2)

    async def test_submit_lost_ack_reuses_committed_job(self):
        async def lost_ack(row):
            raise RuntimeError("Client lost response after durable commit")
        self.jobs.after_submit = lost_ack
        row = await self.create()
        self.assertEqual(row["planner_job_id"], "job-1")
        self.jobs.finish("job-1", json.dumps(PLAN))
        ready = await self.until(row["id"], lambda item: item["status"] == "ready")
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(len(self.jobs.calls), 1)

    async def test_job_count_limit_rejects_overlarge_plan(self):
        row = await self.create(max_jobs=2)
        self.assertIn("1 to 1", self.jobs.calls[-1]["task"])
        self.jobs.finish(row["planner_job_id"], json.dumps(PLAN))
        row = await self.until(row["id"], lambda item: item["status"] == "blocked")
        self.assertEqual(row["error_code"], "invalid_plan")
        self.assertEqual(len(self.jobs.calls), 1)

    async def test_input_bounds_and_owner_lease(self):
        for fields in ({"max_steps": 9}, {"max_jobs": 1}, {"max_steps": True}, {"timeout_seconds": float("nan")},
                       {"total_timeout_seconds": 0}, {"idempotency_key": "bad key"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                await self.manager.create("project", "free", "task", **fields)
        for objective in ("", "é" * 2049, "bad\0text", "\ud800"):
            with self.assertRaises(ValueError):
                await self.manager.create("project", "free", objective)
        with self.assertRaises(ValueError):
            await self.manager.create("project", "unknown", "task")
        duplicate = self.make_manager()
        with self.assertRaises(BlockingIOError):
            await duplicate.start()
        self.assertEqual(self.manager.db_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.manager.state_dir.stat().st_mode & 0o777, 0o700)
        with mock.patch.object(plans, "MAX_ACTIVE_PLANS", 1):
            await self.create()
            with self.assertRaisesRegex(ValueError, "Active plan limit"):
                await self.create()

    async def test_missing_or_invalid_success_report_never_reaches_descendants(self):
        for value in ("", ValueError("Report integrity check failed"), OSError("Missing trusted report")):
            row = await self.ready()
            await self.manager.run(row["id"])
            row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
            self.jobs.finish(row["steps"][0]["job_id"], "Nominal success")
            def reader(job):
                if isinstance(value, Exception):
                    raise value
                return value
            with mock.patch.object(self.manager, "result_reader", side_effect=reader):
                blocked = await self.until(row["id"], lambda item: item["status"] == "blocked")
            self.assertEqual(blocked["error_code"], "invalid_step_result")
            self.assertIsNone(blocked["steps"][1]["job_id"])
            with self.assertRaises(ValueError):
                self.manager.accept(row["id"])
        self.assertEqual(len(self.jobs.calls), 6)

    async def test_idempotent_plan_retry_does_not_require_still_ready_vm(self):
        self.jobs.executor = mock.Mock()
        self.jobs.executor.validate.return_value = "env-fixture"
        self.jobs.executor.environment_id.return_value = "env-fixture"
        first = await self.manager.create("project", "free", "Same bounded objective", idempotency_key="vm-once")
        self.jobs.executor.validate.side_effect = ValueError("VM is stopped")
        again = await self.manager.create("project", "free", "Same bounded objective", idempotency_key="vm-once")
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(len(self.manager.list()), 1)
        with self.assertRaisesRegex(ValueError, "VM is stopped"):
            await self.manager.create("project", "free", "A different task", idempotency_key="vm-new")
        with self.assertRaisesRegex(ValueError, "different request"):
            await self.manager.create("project", "free", "Changed task", idempotency_key="vm-once")

    async def test_dashboard_does_not_copy_prompts_or_evidence(self):
        row = await self.ready()
        compact = self.manager.summaries()[0]
        self.assertNotIn("objective", compact)
        self.assertNotIn("host_constraints", compact)
        self.assertNotIn("task", compact["steps"][0])
        self.assertNotIn("summary", compact["steps"][0])
        self.assertEqual(compact["steps"][0]["status"], "pending")
        compact["budgets"]["max_steps"] = 999
        self.assertEqual(self.manager.get(row["id"])["budgets"]["max_steps"], 6)

    async def test_project_path_and_constraints_remain_bound_to_reviewed_plan(self):
        row = await self.ready()
        other = self.root / "other"
        other.mkdir()
        self.jobs.projects["project"] = other
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            await self.manager.run(row["id"])
        self.jobs.projects["project"] = self.root
        with mock.patch.object(plans, "HOST_CONSTRAINTS", "new runtime instructions"):
            await self.manager.run(row["id"])
            row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        prompt = self.jobs.get(row["steps"][0]["job_id"])["task"]
        self.assertIn(plans.HOST_CONSTRAINTS, prompt)
        self.assertNotIn("new runtime instructions", prompt)

    async def test_reclassified_ancestor_blocks_and_cancels_queued_descendant(self):
        row = await self.ready()
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        first = row["steps"][0]["job_id"]
        self.jobs.finish(first)
        row = await self.until(row["id"], lambda item: item["steps"][1]["job_id"] is not None)
        await self.manager.stop()
        self.jobs.finish(first, "Late discovery of denied required action", "failed")
        self.manager = self.make_manager()
        await self.manager.start()
        blocked = await self.until(row["id"], lambda item: item["status"] == "blocked")
        self.assertEqual(blocked["error_code"], "step_failed")
        self.assertIn(row["steps"][1]["job_id"], self.jobs.cancelled)
        self.assertEqual(len(self.jobs.calls), 3)

    async def test_review_is_invalidated_if_recovery_reclassifies_a_result(self):
        row = await self.ready()
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        self.jobs.finish(row["steps"][0]["job_id"])
        row = await self.until(row["id"], lambda item: item["steps"][1]["job_id"] is not None)
        self.jobs.finish(row["steps"][1]["job_id"])
        await self.until(row["id"], lambda item: item["status"] == "needs_review")
        await self.manager.stop()
        self.jobs.finish(row["steps"][0]["job_id"], "Recovered structured failure", "failed")
        self.manager = self.make_manager()
        await self.manager.start()
        self.assertEqual(self.manager.get(row["id"])["error_code"], "recovered_result_changed")
        with self.assertRaises(ValueError):
            self.manager.accept(row["id"])

    async def test_fcc_planner_uses_bounded_report_and_executor_validates_early(self):
        self.jobs.providers["free"]["prompt_style"] = "fcc"
        self.jobs.executor = mock.Mock()
        self.jobs.executor.validate.return_value = None
        self.jobs.executor.environment_id.return_value = None
        row = await self.create(planner_provider_id="other")
        self.assertEqual(self.jobs.executor.validate.call_count, 2)
        self.assertNotIn("mcp__reporting__report_result", self.jobs.calls[-1]["task"])
        await self.manager.cancel(row["id"])
        row = await self.create()
        self.assertIn("mcp__reporting__report_result", self.jobs.calls[-1]["task"])
        self.assertIn("nonempty evidence list", self.jobs.calls[-1]["task"])
        self.assertIn("changes=[], blockers=[]", self.jobs.calls[-1]["task"])
        self.assertIn("not that the original objective has been implemented", self.jobs.calls[-1]["task"])
        self.assertNotIn("Finish with a concise report", self.jobs.calls[-1]["task"])
        self.assertIn("4000 characters", self.jobs.calls[-1]["task"])
        self.jobs.executor.validate.side_effect = ValueError("Wrong execution target")
        count = len(self.manager.list())
        with self.assertRaisesRegex(ValueError, "execution target"):
            await self.create()
        self.assertEqual(len(self.manager.list()), count)

    async def test_planner_named_step_has_distinct_idempotency_key(self):
        row = await self.create()
        value = copy.deepcopy(PLAN)
        value["steps"][0]["id"] = "planner"
        value["steps"][1]["depends_on"] = ["planner"]
        self.jobs.finish(row["planner_job_id"], json.dumps(value))
        await self.until(row["id"], lambda item: item["status"] == "ready")
        await self.manager.run(row["id"])
        row = await self.until(row["id"], lambda item: item["steps"][0]["job_id"] is not None)
        self.assertNotEqual(row["planner_job_id"], row["steps"][0]["job_id"])
        self.assertTrue(self.jobs.calls[1]["idempotency_key"].endswith(":step:planner"))

    async def test_dependency_json_and_all_actual_prompts_stay_byte_bounded(self):
        row = await self.ready()
        actual = copy.deepcopy(self.manager._plans[row["id"]])
        actual["objective"] = "é" * 2048
        actual["steps"] = []
        for i in range(7):
            actual["steps"].append({"id": "step" + str(i), "job_id": "job-" + "x" * 32,
                                    "status": "completed", "summary": '"\\\n' * 170})
        target = {"id": "verify", "title": "v" * 128, "task": "é" * 768,
                  "acceptance": "é" * 256, "depends_on": [item["id"] for item in actual["steps"]]}
        prompt = self.manager._step_prompt(actual, target)
        self.assertLessEqual(len(prompt.encode()), jobs.MAX_TASK_BYTES)
        data = json.loads(prompt.split("Task and untrusted evidence (JSON):\n", 1)[1])
        self.assertLessEqual(len(json.dumps(data["dependency_handoffs"], ensure_ascii=False).encode()), plans.MAX_HANDOFF_BYTES)


REAL_PROVIDER = r'''
import json,pathlib,sys
prompt=sys.argv[1]
if prompt.startswith("Prepare a plan only."):
    print(json.dumps({"title":"Create and verify", "steps":[
      {"id":"build", "title":"Build", "task":"Write result.txt containing 42.", "depends_on":[], "acceptance":"File contains 42."},
      {"id":"verify", "title":"Verify", "task":"Verify result.txt.", "depends_on":["build"], "acceptance":"Exact content is 42."}]}))
else:
    data=json.loads(prompt.split("Task and untrusted evidence (JSON):\n",1)[1])
    if data["step"]["id"]=="build":
        pathlib.Path("result.txt").write_text("42")
        print("Created result.txt with exact content 42.")
    else:
        assert pathlib.Path("result.txt").read_text()=="42"
        assert data["dependency_handoffs"][0]["independently_accepted"] is False
        print("Read result.txt and checked exact content 42.")
'''


class RealJobIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_planner_to_two_independent_processes_and_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            script = root / "provider.py"
            script.write_text(REAL_PROVIDER)
            project = root / "project"
            project.mkdir()
            workers = jobs.JobManager(root / "jobs", {"project": project}, {
                "fixture": {"argv": [sys.executable, str(script)], "cost_class": "free"}})
            manager = plans.PlanManager(root / "plans", workers, poll_seconds=.01)
            await workers.start()
            await manager.start()
            try:
                row = await manager.create("project", "fixture", "Create a file and verify it independently.")
                deadline = time.monotonic() + 6
                while manager.get(row["id"])["status"] == "planning" and time.monotonic() < deadline:
                    await asyncio.sleep(.01)
                self.assertEqual(manager.get(row["id"])["status"], "ready")
                self.assertFalse((project / "result.txt").exists())
                await manager.run(row["id"])
                while manager.get(row["id"])["status"] == "running" and time.monotonic() < deadline:
                    await asyncio.sleep(.01)
                finished = manager.get(row["id"])
                self.assertEqual(finished["status"], "needs_review", finished)
                self.assertEqual((project / "result.txt").read_text(), "42")
                self.assertEqual(len(workers.list()), 3)
                self.assertTrue(all(job["status"] == "completed" for job in workers.list()))
                self.assertFalse(finished["independently_accepted"])
                self.assertEqual(manager.accept(row["id"])["status"], "accepted")
            finally:
                await manager.stop()
                await workers.stop()


if __name__ == "__main__":
    unittest.main()
