"""Deterministic comparisons using real SQLite workflows and synthetic workers."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import coordinator_experiments as experiments
import coordinator_campaigns as campaigns
import coordinator_workflows as workflows
import coordinator_jobs as jobs
from test_coordinator_workflows import FixtureStore


class ExperimentFixture(FixtureStore):
    def __init__(self, root):
        super().__init__(root)
        self.harness_root = root
        self.assert_runtime_current = self.real.assert_runtime_current
        self.fail_edits = set()

    def submit(self, **request):
        result = super().submit(**request)
        with self._db() as db:
            row = db.execute("SELECT result FROM jobs WHERE job_id=?", (result["job_id"],)).fetchone()
            value = json.loads(row[0])
            if request["mode"] == "read":
                review = json.loads(value["worker_report"]["summary"])
                review.update(verdict="approve", findings=[], resolved_findings=[])
                value["worker_report"]["summary"] = jobs._json(review)
            elif any(text in request["task"] for text in self.fail_edits):
                value["task_outcome"] = "blocked"
                value["worker_report"]["outcome"] = "blocked"
            db.execute("UPDATE jobs SET result=? WHERE job_id=?", (jobs._json(value), result["job_id"]))
        return result


class CoordinatorExperimentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = ExperimentFixture(self.root)
        for arguments in (["init", "-q"], ["config", "user.name", "Fixture"], ["config", "user.email", "fixture@example.test"]):
            self.git(*arguments)
        (self.store.workspace / "app.py").write_text("value = 1\n")
        self.git("add", "app.py")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.engine = experiments.ExperimentStore(self.store)
        self.spec = {
            "workflow": {"task": "Add a validated input", "workdir": str(self.store.workspace),
                         "acceptance_criteria": "Invalid input is rejected",
                         "max_rounds": 1, "max_jobs": 2, "total_timeout": 30,
                         "checks": [{"id": "test", "kind": "unit", "argv": [sys.executable, "-c", "pass"],
                                     "timeout_seconds": 1, "required": True, "mode": "execute"}]},
            "variants": [{"id": "focused", "instructions": "Inspect the input boundary before editing."}],
            "repetitions": 1, "max_jobs": 4, "total_timeout": 120,
        }
        self.check_calls = 0

        def checks(directory, candidate, manifest, **kwargs):
            self.check_calls += 1
            kwargs["receipts_dir"].mkdir(parents=True, exist_ok=True)
            (kwargs["receipts_dir"] / "intent.json").touch()
            (kwargs["receipts_dir"] / "receipt.json").touch()
            return {"receipt_id": "receipt-" + candidate["candidate_id"], "status": "passed", "all_required_passed": True,
                    "checks": [{"id": "test", "kind": "unit", "required": True, "status": "passed"}]}

        patches = [
            mock.patch.object(experiments.workflow_checks, "run_checks", side_effect=checks),
            mock.patch.object(workflows.WorkflowStore, "_review_diff", return_value={"path": "/fixture.diff", "sha256": "1" * 64, "bytes": 12}),
            mock.patch.object(workflows.review_coverage, "build", return_value={"sha256": "2" * 64, "manifest": {}}),
            mock.patch.object(workflows.review_coverage, "validate"),
            mock.patch.object(experiments.code_candidates, "materialize", side_effect=lambda candidate, path: path.mkdir()),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def git(self, *arguments):
        return subprocess.check_output(["git", "-C", str(self.store.workspace), *arguments], stderr=subprocess.DEVNULL).decode().strip()

    def create(self, **changes):
        return self.engine.create({**self.spec, **changes}, "fixture")["experiment_id"]

    def finish(self, identifier):
        for _ in range(100):
            status = self.engine.advance(identifier)
            if status["state"] in experiments.TERMINAL | {"awaiting_selection"}:
                return status
        self.fail("Experiment did not finish")

    def test_baseline_and_variant_use_real_workflows_same_source_and_checks(self):
        identifier = self.create()
        result = self.finish(identifier)
        self.assertEqual(result["state"], "awaiting_selection", result)
        self.assertEqual(result["jobs_used"], 4)
        self.assertEqual(result["jobs_reserved"], 4)
        self.assertFalse(result["independently_accepted"])
        self.assertEqual([trial["variant_id"] for trial in result["trials"]], ["baseline", "focused"])
        with self.store._db() as db:
            requests = [json.loads(row[0]) for row in db.execute("SELECT request FROM jobs ORDER BY job_id")]
            children = [json.loads(row[0]) for row in db.execute("SELECT spec FROM workflows ORDER BY created_at")]
        self.assertEqual(requests[0]["base_commit"], result["source"]["commit"])
        self.assertEqual(requests[2]["base_commit"], result["source"]["commit"])
        self.assertNotIn("base_commit", requests[1])  # Candidate review cannot override its base.
        self.assertEqual(children[0]["checks"], children[1]["checks"])
        self.assertEqual(children[0]["implement_model"], children[1]["implement_model"])
        self.assertEqual(children[0]["total_timeout"], children[1]["total_timeout"])
        self.assertNotIn("strategy guidance", requests[0]["task"])
        self.assertIn("strategy guidance", requests[2]["task"])

    def test_host_selection_revalidates_checks_and_does_not_accept_or_install(self):
        identifier = self.create()
        result = self.finish(identifier)
        before = self.check_calls
        selected = self.engine.select(identifier, "select_variant", "focused", "Both checks passed; focused changes are smaller.", ["trial-1", "trial-2"])
        self.assertEqual(selected["state"], "selected")
        self.assertEqual(selected["selection"]["variant_id"], "focused")
        self.assertEqual(self.check_calls, before + 2)
        self.assertFalse(selected["selection"]["independently_accepted"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        retry = self.engine.select(identifier, "select_variant", "focused", "Both checks passed; focused changes are smaller.", ["trial-2", "trial-1"])
        self.assertEqual(selected["selection"], retry["selection"])
        self.assertEqual(len(result["trials"]), 2)

    def test_failed_variant_is_retained_and_baseline_can_be_kept(self):
        self.store.fail_edits.add("strategy guidance")
        identifier = self.create()
        result = self.finish(identifier)
        self.assertEqual(result["state"], "awaiting_selection", result)
        self.assertEqual(result["jobs_used"], 3)
        self.assertEqual(result["trials"][1]["workflow_state"], "halted")
        with self.assertRaisesRegex(ValueError, "every planned repetition"):
            self.engine.select(identifier, "select_variant", "focused", "Cannot hide its failure", ["trial-1", "trial-2"])
        selected = self.engine.select(identifier, "keep_baseline", rationale="The alternative failed its task.", evidence_ids=["trial-1", "trial-2"])
        self.assertEqual(selected["selection"]["variant_id"], "baseline")
        self.assertFalse(selected["independently_accepted"])

    def test_repetition_and_composition_receive_separate_equal_trials(self):
        variants = self.spec["variants"] + [{"id": "combined", "instructions": "Inspect inputs, then add a boundary test.",
                                             "parents": ["baseline", "focused"]}]
        identifier = self.create(variants=variants, repetitions=2, max_jobs=12)
        result = self.finish(identifier)
        self.assertEqual(result["state"], "awaiting_selection", result)
        self.assertEqual(result["jobs_reserved"], 12)
        self.assertEqual([(trial["variant_id"], trial["repetition"]) for trial in result["trials"]],
                         [("baseline", 1), ("focused", 1), ("combined", 1), ("baseline", 2), ("focused", 2), ("combined", 2)])
        self.assertEqual(len({trial["candidate_id"] for trial in result["trials"]}), 6)
        selected = self.engine.select(identifier, "insufficient_evidence", rationale="Equal outcomes; no demonstrated benefit.",
                                      evidence_ids=[trial["trial_id"] for trial in result["trials"]])
        self.assertIsNone(selected["selection"]["variant_id"])

    def test_uncertain_worker_is_not_replaced_by_a_fresh_trial(self):
        self.store.uncertain = True
        identifier = self.create()
        result = self.finish(identifier)
        self.assertEqual(result["state"], "uncertain", result)
        self.assertEqual(len(result["trials"]), 1)
        self.assertEqual(result["jobs_used"], 1)
        self.assertEqual(self.engine.advance(identifier)["jobs_reserved"], 2)

    def test_retry_retains_source_pin_after_head_moves(self):
        identifier = self.create()
        source = self.engine.status(identifier)["source"]["commit"]
        (self.store.workspace / "app.py").write_text("value = 2\n")
        self.git("add", "app.py")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "moved")
        result = self.engine.create(self.spec, "fixture")
        self.assertTrue(result["deduplicated"])
        self.assertEqual(result["source"]["commit"], source)
        self.assertEqual(self.finish(identifier)["state"], "awaiting_selection")

    def test_removed_check_receipt_never_reexecutes_during_selection(self):
        identifier = self.create()
        status = self.finish(identifier)
        child_id = status["trials"][0]["workflow_id"]
        (self.engine.workflows.directory / child_id / "round-1" / "checks" / "intent.json").unlink()
        before = self.check_calls
        with self.assertRaisesRegex(ValueError, "evidence missing"):
            self.engine.select(identifier, "keep_baseline", rationale="Inspect evidence", evidence_ids=["trial-1", "trial-2"])
        self.assertEqual(before, self.check_calls)

    def test_selected_skill_bytes_are_small_frozen_and_subsets_only(self):
        path = self.root / "skills" / "boundary-check" / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text("---\nname: boundary-check\ndescription: Inspect input boundaries.\n---\nRead before editing.\n")
        workflow = {**self.spec["workflow"], "implement_skills": ["boundary-check"]}
        identifier = self.create(workflow=workflow, variants=[
            {"id": "focused", "instructions": "Read the boundary.", "skills": []}])
        with self.store._db() as db:
            spec = json.loads(self.engine._row(identifier, db)["spec"])
        self.assertEqual(spec["workflow"]["expected_skill_hashes"],
                         {"boundary-check": hashlib.sha256(path.read_bytes()).hexdigest()})
        self.assertGreater(spec["variants"][0]["strategy_context_utf8_bytes"], 0)
        self.assertEqual(spec["variants"][1]["strategy_context_utf8_bytes"], len("Read the boundary."))
        with self.assertRaisesRegex(ValueError, "subset"):
            self.engine.create({**self.spec, "workflow": workflow, "variants": [
                {"id": "extra", "instructions": "Read.", "skills": ["unapproved"]}]}, "extra")

    def test_composed_task_is_rejected_before_baseline_dispatch(self):
        with self.assertRaisesRegex(ValueError, "task"):
            self.create(workflow={**self.spec["workflow"], "task": "x" * 16384})
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)


class PinnedSkillDispatchTests(unittest.TestCase):
    def test_dispatch_checks_exact_skill_bytes_and_idempotent_retry_uses_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            workspace = root / "workspace"
            workspace.mkdir()
            path = root / "skills" / "boundary-check" / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text("---\nname: boundary-check\ndescription: Inspect inputs.\n---\nRead before editing.\n")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            store = jobs.Store(root / "state", harness_root=root, allowed_roots=[workspace], backend="claude-native")
            request = dict(task="Inspect input code", workdir=workspace, profile="workspace", mode="read",
                           only_tools=["Read"], model="sonnet", timeout=10, max_turns=2,
                           skills=["boundary-check"], expected_skill_hashes={"boundary-check": digest})
            first = store.submit(**request, idempotency_key="first")
            path.write_text("---\nname: boundary-check\ndescription: Changed instructions.\n---\nUse new instructions.\n")
            retry = store.submit(**request, idempotency_key="first")
            self.assertTrue(retry["deduplicated"])
            self.assertEqual(retry["job_id"], first["job_id"])
            with self.assertRaisesRegex(ValueError, "skill bytes changed"):
                store.submit(**request, idempotency_key="second")
            with store._db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)
                pinned = json.loads(db.execute("SELECT request FROM jobs").fetchone()[0])["pinned_skills"]
            self.assertEqual(pinned[0]["sha256"], digest)


class WorkflowExtensionCompatibilityTests(unittest.TestCase):
    """Old persisted canonical specs keep their identity after an upgrade."""
    setUp = CoordinatorExperimentTests.setUp
    git = CoordinatorExperimentTests.git

    @staticmethod
    def legacy_spec(spec):
        result = dict(spec)
        for key in ("base_commit", "implement_skills", "expected_skill_hashes"):
            result.pop(key, None)
        return result

    def persist_old_workflow(self, identifier):
        with self.store._db() as db:
            row = self.engine.workflows._row(identifier, db)
            legacy = self.legacy_spec(json.loads(row["spec"]))
            db.execute("UPDATE workflows SET spec=?,fingerprint=? WHERE workflow_id=?",
                       (jobs._json(legacy), workflows._digest(legacy), identifier))

    def old_campaign(self):
        engine = campaigns.CampaignStore(self.store)
        spec = {"workflow": self.spec["workflow"], "max_attempts": 2, "max_jobs": 4,
                "total_timeout": 120, "interval_seconds": 0}
        identifier = engine.create(spec, "old-campaign")["campaign_id"]
        with self.store._db() as db:
            row = engine._row(identifier, db)
            legacy = json.loads(row["spec"])
            legacy["workflow"] = self.legacy_spec(legacy["workflow"])
            db.execute("UPDATE campaigns SET spec=?,fingerprint=? WHERE campaign_id=?",
                       (jobs._json(legacy), workflows._digest(legacy), identifier))
        return engine, identifier, spec

    def test_existing_workflow_retry_keeps_legacy_fingerprint(self):
        engine = self.engine.workflows
        created = engine.create(self.spec["workflow"], "old-workflow")
        self.persist_old_workflow(created["workflow_id"])
        before = engine._row(created["workflow_id"])["fingerprint"]
        retry = engine.create(self.spec["workflow"], "old-workflow")
        self.assertTrue(retry["deduplicated"])
        self.assertEqual(retry["workflow_id"], created["workflow_id"])
        self.assertEqual(retry["spec_sha256"], before)
        normalized = engine._spec({**self.spec["workflow"], "base_commit": None,
                                  "implement_skills": [], "expected_skill_hashes": None})
        self.assertEqual(normalized, self.legacy_spec(normalized))

    def test_existing_campaign_retry_keeps_legacy_fingerprint(self):
        engine, identifier, spec = self.old_campaign()
        before = engine._row(identifier)["fingerprint"]
        retry = engine.create(spec, "old-campaign")
        self.assertTrue(retry["deduplicated"])
        self.assertEqual(retry["campaign_id"], identifier)
        self.assertEqual(retry["spec_sha256"], before)

    def test_old_campaign_pending_child_creation_preserves_reserved_contract(self):
        engine, identifier, _ = self.old_campaign()
        reserved = engine.tick(identifier)
        self.assertEqual(reserved["state"], "starting")
        result = engine.tick(identifier)
        self.assertEqual(result["state"], "running", result)
        self.assertEqual(result["jobs_reserved"], 2)
        self.assertEqual(result["attempts_started"], 1)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    def test_old_campaign_lost_child_ack_recovers_without_new_workflow_or_job(self):
        engine, identifier, _ = self.old_campaign()
        engine.tick(identifier)
        state = json.loads(engine._row(identifier)["checkpoint"])
        pending = state["pending_workflow"]
        child = engine.workflows.create(pending["spec"], pending["key"])
        self.persist_old_workflow(child["workflow_id"])
        recovered = campaigns.CampaignStore(self.store).tick(identifier)
        self.assertEqual(recovered["state"], "running", recovered)
        self.assertEqual(recovered["workflow_id"], child["workflow_id"])
        self.assertEqual(recovered["jobs_reserved"], 2)
        self.assertEqual(recovered["attempts_started"], 1)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workflows").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
