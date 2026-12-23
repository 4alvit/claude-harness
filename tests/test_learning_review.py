"""Learning review uses bounded read access and the existing frozen skill path."""
import copy
import hashlib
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
import coordinator_jobs
from coordinator_operations import build_registry
import skills
from test_native_runner import FIXTURE


class LearningReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.harness = self.root / "harness"
        self.skill = self.harness / "skills/learning-review/SKILL.md"
        self.skill.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "skills/learning-review/SKILL.md", self.skill)
        self.work = self.root / "work"
        self.work.mkdir()
        self.store = coordinator_jobs.Store(
            self.root / "state", harness_root=self.harness, allowed_roots=[self.work],
            backend="claude-native", auth="subscription")
        patch = mock.patch.object(self.store, "_dispatch_queued")
        patch.start()
        self.addCleanup(patch.stop)

    def submit(self, key="review", **overrides):
        return self.store.submit(task="Review the supplied observations and comparison guidance.",
                                 workdir=self.work, idempotency_key=key,
                                 recipe="learning-review", **overrides)

    def request(self, job):
        return json.loads(self.store._job(job["job_id"])["request"])

    def test_native_discovery_is_metadata_only_and_selection_is_explicit(self):
        registry = build_registry(self.store)
        with mock.patch("model_policy.select_model", side_effect=AssertionError("FCC selected")):
            found = registry.execute("coordinator.capabilities", {"topic": "skills", "query": "learning-review"})
            self.assertEqual([item["name"] for item in found["skills"]], ["learning-review"])
            self.assertIn("description", found["skills"][0])
            self.assertNotIn("body", found["skills"][0])
            self.assertNotIn("raw_utf8", found["skills"][0])
            self.assertFalse(found["automatically_injected"])
            recipes = registry.execute("coordinator.capabilities", {"topic": "recipes", "query": "learning-review"})
            self.assertEqual([item["name"] for item in recipes["recipes"]], ["learning-review"])
            plain = self.store.submit(task="Read the supplied file.", workdir=self.work,
                                      idempotency_key="plain", only_tools=["Read"])
            self.assertNotIn("pinned_skills", self.request(plain))
            request = self.request(self.submit())
        self.assertEqual((request["backend"], request["selected_model"]), ("claude-native", "sonnet"))
        self.assertEqual((request["profile"], request["mode"]), ("workspace", "read"))
        self.assertEqual(request["only_tools"], ["Glob", "Grep", "Read"])
        self.assertEqual((request["timeout"], request["max_turns"]), (240, 12))
        loaded = skills.restore(request["pinned_skills"])
        self.assertEqual([item["name"] for item in loaded], ["learning-review"])
        self.assertLessEqual(loaded[0]["bytes"], 2048)

    def test_recipe_rejects_widening_before_queueing_but_permits_narrowing(self):
        for number, override in enumerate((
                {"only_tools": ["Read", "Bash"]}, {"only_tools": ["Write"]},
                {"mode": "edit"}, {"profile": "full"}, {"skills": ["repository-work"]},
                {"timeout": 241}, {"max_turns": 13})):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.submit(key=f"widen-{number}", **override)
        self.assertEqual(self.store.list(), [])
        request = self.request(self.submit(only_tools=["Read"], timeout=90, max_turns=5))
        self.assertEqual(request["only_tools"], ["Read"])
        self.assertEqual((request["timeout"], request["max_turns"]), (90, 5))

    def test_pinned_draft_guidance_survives_source_removal_and_rejects_tampering(self):
        job = self.submit()
        request = self.request(job)
        raw = self.skill.read_bytes()
        self.skill.unlink()
        duplicate = self.submit()
        self.assertTrue(duplicate["deduplicated"])
        self.assertEqual(duplicate["job_id"], job["job_id"])
        self.assertEqual(self.request(duplicate), request)
        loaded = skills.restore(request["pinned_skills"])
        self.assertEqual(loaded[0]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(loaded[0]["raw_utf8"], raw.decode())
        changed = copy.deepcopy(request["pinned_skills"])
        changed[0]["raw_utf8"] += "\nDifferent guidance."
        with self.assertRaises(ValueError):
            skills.restore(changed)
        with self.assertRaises(ValueError):
            self.submit(key="new-review")

    def test_native_runner_uses_frozen_skill_without_fcc_or_implicit_acceptance(self):
        request = self.request(self.submit())
        frozen = self.root / "frozen-skills.json"
        frozen.write_text(json.dumps(request["pinned_skills"]))
        self.skill.unlink()
        (self.harness / "bin").mkdir()
        shutil.copy2(ROOT / "bin/harness", self.harness / "bin/harness")
        for name in ("lib", "reporting", "instructions", "integrations"):
            shutil.copytree(ROOT / name, self.harness / name, ignore=shutil.ignore_patterns("__pycache__"))
        (self.harness / "WORKER_CONTRACT.md").write_text("Follow the selected capabilities.\n")
        (self.harness / "mcp.workspace.json").write_text('{"mcpServers":{}}')
        executable = self.harness / "claude"
        executable.write_text(FIXTURE)
        executable.chmod(0o700)
        env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG") if key in os.environ}
        env["FCC_PYTHON"] = "/does-not-exist"
        command = [sys.executable, str(self.harness / "bin/harness"), "run",
                   "--backend", "claude-native", "--auth", "subscription",
                   "--executable", str(executable), "--workdir", str(self.work),
                   "--profile", request["profile"], "--only-tools", ",".join(request["only_tools"]),
                   "--skills-file", str(frozen), "--prompt", "Review the supplied observations."]
        process = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        status = json.loads(process.stdout)
        self.assertEqual(status["status"], "completed")
        self.assertFalse(status["independently_accepted"])
        self.assertIsNone(status["proxy_preflight"])
        self.assertEqual(status["loaded_skills"], skills.metadata(skills.restore(request["pinned_skills"])))
        received = json.loads((self.work / "received.json").read_text())
        argv = received["argv"]
        self.assertEqual(sorted(argv[argv.index("--tools") + 1].split(",")), ["Glob", "Grep", "Read"])
        body = skills.restore(request["pinned_skills"])[0]["body"]
        self.assertIn(body, received["task"])
        self.assertNotIn(body, argv[argv.index("--append-system-prompt") + 1])
        self.assertFalse((self.harness / ".state/verified-results").exists())


if __name__ == "__main__":
    unittest.main()
