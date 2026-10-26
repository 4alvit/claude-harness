"""The optional teaching recipe preserves worker and evidence boundaries."""
import hashlib
import json
from pathlib import Path
import re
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


class ProjectOnboardingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.work = root / "work"
        self.work.mkdir()
        harness = root / "harness"
        self.skill = harness / "skills/project-onboarding/SKILL.md"
        self.skill.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "skills/project-onboarding/SKILL.md", self.skill)
        self.store = coordinator_jobs.Store(root / "state", harness_root=harness,
            allowed_roots=[self.work], backend="claude-native", auth="subscription")
        patch = mock.patch.object(self.store, "_dispatch_queued")
        patch.start()
        self.addCleanup(patch.stop)

    def submit(self, key="lesson", **overrides):
        return self.store.submit(task="Explain the supplied parser and propose one exercise.",
            workdir=self.work, idempotency_key=key, recipe="project-onboarding", **overrides)

    def request(self, job):
        return json.loads(self.store._job(job["job_id"])["request"])

    def test_lazy_discovery_and_native_submission_pin_read_only_lesson(self):
        with mock.patch("model_policy.select_model", side_effect=AssertionError("Unexpected FCC route")):
            registry = build_registry(self.store)
            found = registry.execute("coordinator.capabilities", {"topic": "recipes", "query": "project-onboarding"})
            self.assertEqual([r["name"] for r in found["recipes"]], ["project-onboarding"])
            self.assertFalse(found["automatically_injected"])
            plain = self.store.submit(task="Read the supplied source.", workdir=self.work,
                                      idempotency_key="ordinary", only_tools=["Read"])
            self.assertNotIn("pinned_skills", self.request(plain))
            request = self.request(self.submit())
        self.assertEqual((request["backend"], request["mode"], request["profile"]),
                         ("claude-native", "read", "workspace"))
        self.assertEqual(request["only_tools"], ["Glob", "Grep", "Read"])
        self.assertEqual((request["timeout"], request["max_turns"]), (240, 12))
        loaded = skills.restore(request["pinned_skills"])
        self.assertEqual([r["name"] for r in loaded], ["project-onboarding"])
        self.assertLessEqual(loaded[0]["bytes"], 2048)
        self.assertEqual(loaded[0]["sha256"], hashlib.sha256(self.skill.read_bytes()).hexdigest())

    def test_published_mcp_example_passes_public_submission_contract(self):
        document = (ROOT / "docs/PROJECT_ONBOARDING.md").read_text()
        examples = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", document, re.S)]
        arguments, = [example for example in examples if "idempotency_key" in example]
        arguments["workdir"] = str(self.work)
        with mock.patch("model_policy.select_model", side_effect=AssertionError("Unexpected FCC route")):
            job = build_registry(self.store).execute("coordinator.submit", arguments)
        request = self.request(job)
        self.assertEqual(request["acceptance_criteria"], arguments["acceptance_criteria"])
        self.assertEqual(request["task"], arguments["task"])
        self.assertEqual(request["only_tools"], ["Glob", "Grep", "Read"])
        self.assertEqual((request["mode"], request["timeout"], request["max_turns"]), ("read", 240, 12))

    def test_lesson_cannot_enable_execution_or_extend_budgets(self):
        for i, override in enumerate(({"only_tools": ["Read", "Bash"]}, {"mode": "edit"},
                {"only_tools": ["Write"]}, {"profile": "full"}, {"timeout": 241},
                {"max_turns": 13}, {"skills": ["repository-work"]})):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.submit(key=f"widen-{i}", **override)
        self.assertEqual(self.store.list(), [])
        request = self.request(self.submit(only_tools=["Read"], timeout=60, max_turns=4))
        self.assertEqual(request["only_tools"], ["Read"])
        self.assertEqual(request["timeout"], 60)

    def test_retry_preserves_original_lesson_and_source_identity(self):
        job = self.submit()
        request = self.request(job)
        raw = self.skill.read_bytes()
        self.skill.unlink()
        retried = self.submit()
        self.assertTrue(retried["deduplicated"])
        self.assertEqual(retried["job_id"], job["job_id"])
        self.assertEqual(self.request(retried), request)
        self.assertEqual(skills.restore(request["pinned_skills"])[0]["raw_utf8"], raw.decode())
        with self.assertRaises(ValueError):
            self.submit(key="new-lesson")


if __name__ == "__main__":
    unittest.main()
