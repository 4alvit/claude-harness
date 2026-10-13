"""Native research recipe boundaries and immutable workflow selection."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_jobs
from coordinator_operations import build_registry
import skills
import task_recipes


class RepositoryResearchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.harness = self.root / "harness"
        self.harness.mkdir()
        shutil.copytree(ROOT / "skills", self.harness / "skills")
        self.work = self.root / "repository"
        self.work.mkdir()
        self.store = coordinator_jobs.Store(
            self.root / "pool", harness_root=self.harness,
            allowed_roots=[self.work], backend="claude-native", auth="subscription")
        dispatch = mock.patch.object(self.store, "_dispatch_queued")
        self.dispatch = dispatch.start()
        self.addCleanup(dispatch.stop)
        self.registry = build_registry(self.store)

    def submit(self, key="research-1", **extra):
        return self.registry.execute("coordinator.submit", {
            "task": "Inspect existing record validation before proposing an importer change.",
            "workdir": str(self.work), "idempotency_key": key,
            "recipe": "repository-research",
            "acceptance_criteria": "Cite reusable source and proposed behavior checks.",
            **extra})

    def request(self, job):
        return json.loads(self.store._job(job["job_id"])["request"])

    def test_native_discovery_and_submission_use_only_the_selected_workflow(self):
        catalog = self.registry.execute("coordinator.capabilities", {
            "topic": "recipes", "query": "repository-research"})
        self.assertFalse(catalog["automatically_injected"])
        self.assertEqual([entry["name"] for entry in catalog["recipes"]], ["repository-research"])
        skill_page = self.registry.execute("coordinator.capabilities", {
            "topic": "skills", "query": "repository-research"})
        self.assertFalse(skill_page["automatically_injected"])
        self.assertEqual([entry["name"] for entry in skill_page["skills"]], ["repository-research"])
        for entry in skill_page["skills"]:
            self.assertNotIn("body", entry)
            self.assertNotIn("raw_utf8", entry)
        with mock.patch("model_policy.select_model", side_effect=AssertionError("FCC route used")):
            request = self.request(self.submit())
        self.assertEqual(request["selected_model"], "sonnet")
        self.assertEqual(request["profile"], "workspace")
        self.assertEqual(request["mode"], "read")
        self.assertEqual(request["only_tools"], ["Glob", "Grep", "Read"])
        self.assertEqual((request["timeout"], request["max_turns"]), (240, 12))
        self.assertEqual(request["skills"], ["repository-research"])
        restored = skills.restore(request["pinned_skills"])
        self.assertEqual([entry["name"] for entry in restored], ["repository-research"])
        expected = (self.harness / "skills/repository-research/SKILL.md").read_bytes()
        self.assertEqual(restored[0]["sha256"], hashlib.sha256(expected).hexdigest())
        self.assertIn(request["recipe_snapshot"]["acceptance"], self.store._task_text(request))

    def test_recipe_can_narrow_tools_budgets_and_skill_context(self):
        request = self.request(self.submit(only_tools=["Read"], skills=[], timeout=60, max_turns=3))
        self.assertEqual(request["only_tools"], ["Read"])
        self.assertEqual((request["timeout"], request["max_turns"]), (60, 3))
        self.assertEqual(request.get("skills", []), [])
        self.assertNotIn("pinned_skills", request)
        self.assertEqual(skills.context(skills.restore(request.get("pinned_skills", []))), "")
        self.assertIn(request["recipe_snapshot"]["acceptance"], self.store._task_text(request))

    def test_recipe_rejects_widening_before_queueing(self):
        attempts = [
            {"only_tools": ["Read", "Bash"]}, {"only_tools": ["Write"]},
            {"mode": "edit"}, {"profile": "full"},
            {"skills": ["repository-work"]}, {"timeout": 241}, {"max_turns": 13}]
        for index, extra in enumerate(attempts):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.submit(key=f"widen-{index}", **extra)
        self.assertEqual(self.store.list(), [])
        self.dispatch.assert_not_called()

    def test_queued_retry_keeps_original_skill_and_recipe_after_source_changes(self):
        first = self.submit()
        request = self.request(first)
        source = self.harness / "skills/repository-research/SKILL.md"
        original = source.read_bytes()
        source.unlink()
        with mock.patch.dict(task_recipes.RECIPES, {}, clear=True):
            retry = self.submit()
        self.assertTrue(retry["deduplicated"])
        self.assertEqual(retry["job_id"], first["job_id"])
        self.assertEqual(self.request(retry), request)
        self.assertEqual(skills.restore(request["pinned_skills"])[0]["raw_utf8"], original.decode("utf-8"))

        changed = original + b"\nAdditional fixture guidance.\n"
        source.write_bytes(changed)
        next_request = self.request(self.submit(key="research-2"))
        self.assertNotEqual(next_request["pinned_skills"][0]["sha256"], request["pinned_skills"][0]["sha256"])
        self.assertEqual(skills.restore(next_request["pinned_skills"])[0]["raw_utf8"], changed.decode("utf-8"))
        tampered = copy.deepcopy(request["pinned_skills"])
        tampered[0]["raw_utf8"] += "An unrecorded change."
        with self.assertRaisesRegex(ValueError, "hash"):
            skills.restore(tampered)


if __name__ == "__main__":
    unittest.main()
