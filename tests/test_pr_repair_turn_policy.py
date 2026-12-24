"""Optional implementation budgets preserve legacy identities and bind new Tasks."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import github_pr_repair as repair
from pr_repair_kubernetes import KubernetesDispatch, atomic_json, canonical, job_manifest
import test_github_pr_repair as fixtures


class TurnPolicyTests(unittest.TestCase):
    def policy(self, **extra):
        return repair.validate_config(dict(
            owners=["owner"],
            checks={"*": [{"id": "unit", "argv": ["python3", "-m", "unittest"],
                             "timeout_seconds": 60}]},
            trusted_workflows={"*": [".github/workflows/ci.yml"]},
            required_policy_known={"*": True}, apply=True, **extra))

    def task(self, policy):
        observation = dict(repository="owner/repo", pull_request=1,
                           head_sha="a" * 40, target_sha="b" * 40,
                           head_ref="renovate/test")
        episode = dict(round=1, policy_sha256=repair._policy_digest(policy))
        return repair._task(observation, policy, episode, [{"log": "fixture"}])

    def test_absent_option_preserves_frozen_legacy_policy_and_Task_bytes(self):
        # Policy digest is recorded from actual main54189 before this change, not a
        # reconstructed expected implementation. Omission must not insert an execution
        # default. The Task digest changes only because the prompt description gained
        # untrusted change context and evidence-discipline instructions.
        policy = self.policy()
        task = self.task(policy)
        self.assertNotIn("implementation_max_turns", policy)
        self.assertNotIn("implementation_max_turns", task)
        self.assertEqual(repair._digest(policy),
                         "4d8399eb449e97a69ce175d145ae2f32ecff3b3c1b18f191d8c688c6000d0469")
        self.assertEqual(repair._policy_digest(policy),
                         "83abf814d6727f3433ff86afc67dabfb5c5ebe750ac173ed9eabd256243f8581")
        self.assertEqual(repair._digest(task),
                         "d836ab0de8ea1f39252956f3d1e645f9e87e2713ab39777ffd74d570f3b11910")
        self.assertEqual(task["task_id"], "bcf95bdc49139986e200bc65182b4a84")

    def test_explicit_bounds_and64_80_are_policy_and_Task_inputs(self):
        legacy = self.policy()
        digests, identities = {repair._policy_digest(legacy)}, {self.task(legacy)["task_id"]}
        for turns in (1, 40, 64, 80):
            with self.subTest(turns=turns):
                policy = self.policy(implementation_max_turns=turns)
                task = self.task(policy)
                self.assertEqual(policy, dict(legacy, implementation_max_turns=turns))
                self.assertEqual(task["implementation_max_turns"], turns)
                self.assertEqual(task["task_id"], repair._digest(dict(
                    repository="owner/repo", pr=1, head="a" * 40, target="b" * 40,
                    round=1, policy=repair._policy_digest(policy)))[:32])
                digests.add(repair._policy_digest(policy))
                identities.add(task["task_id"])
        self.assertEqual(len(digests), 5)
        self.assertEqual(len(identities), 5)

    def test_graphify_option_is_an_explicit_policy_and_Task_input(self):
        legacy = self.policy()
        self.assertNotIn("graphify", legacy)
        for value in (True, False):
            with self.subTest(value=value):
                policy = self.policy(graphify=value)
                task = self.task(policy)
                self.assertEqual(policy, dict(legacy, graphify=value))
                if value:
                    self.assertIs(task.get("graphify"), True)
                else:
                    self.assertNotIn("graphify", task)
        for value in (1, 0, "true", None, [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(repair.RepairError, "graphify"):
                self.policy(graphify=value)

    def test_invalid_optional_values_refused_without_mutating_input(self):
        for value in (False, True, 0, -1, 81, 100, 40.0, "64", None, [], {}):
            with self.subTest(value=value):
                raw = dict(owners=["owner"], implementation_max_turns=value)
                before = copy.deepcopy(raw)
                with self.assertRaisesRegex(repair.RepairError, "implementation_max_turns"):
                    repair.validate_config(raw)
                self.assertEqual(raw, before)

    def test_Task_binding_rejects_unvalidated_boolean_or_excessive_budget(self):
        for value in (True, 0, 81):
            with self.subTest(value=value), self.assertRaises(repair.RepairError):
                self.task(dict(self.policy(), implementation_max_turns=value))

    def test_entire_Task_is_bound_in_immutable_Job_manifest_without_resource_changes(self):
        config = dict(namespace="repair", broker_url="http://broker:8080",
                      worker_image="registry/worker@sha256:" + "c" * 64,
                      proxy_credentials_secret="provider", worker_queue_timeout_seconds=1800)
        legacy_task = self.task(self.policy())
        legacy = job_manifest(legacy_task, "synthetic-token", config)
        for turns in (64, 80):
            task = self.task(self.policy(implementation_max_turns=turns))
            manifest = job_manifest(task, "synthetic-token", config)
            self.assertEqual(manifest["metadata"]["annotations"]["harness/task-sha256"],
                             hashlib.sha256(canonical(task)).hexdigest())
            self.assertNotEqual(manifest["metadata"]["annotations"], legacy["metadata"]["annotations"])
            self.assertEqual(manifest["spec"]["activeDeadlineSeconds"],
                             legacy["spec"]["activeDeadlineSeconds"])
            pod = manifest["spec"]["template"]["spec"]
            old = legacy["spec"]["template"]["spec"]
            self.assertEqual(pod, dict(old, containers=[dict(
                old["containers"][0], args=["--broker", config["broker_url"],
                                           "--task-id", task["task_id"]])]))
            tampered = copy.deepcopy(manifest)
            tampered["metadata"]["annotations"] = legacy["metadata"]["annotations"]
            with self.assertRaises(ValueError):
                KubernetesDispatch._check_job(tampered, manifest)

    def test_persisted_Task_cannot_adopt_another_budget_under_same_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            kube = Mock()
            dispatch = KubernetesDispatch(temporary, {}, kube=kube)
            task = self.task(self.policy(implementation_max_turns=64))
            path = dispatch.directory(task["task_id"])
            path.mkdir(mode=0o700)
            saved = dict(task, source_archive_sha256="e" * 64)
            atomic_json(path / "task.json", saved)
            with self.assertRaisesRegex(ValueError, "Task identity reused"):
                dispatch.submit(dict(task, implementation_max_turns=80))
            self.assertEqual(json.loads((path / "task.json").read_text()), saved)
            kube.request.assert_not_called()

    def test_policy_opt_in_does_not_rearm_a_held_used_episode(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = repair.RepairStore(Path(temporary) / "state")
            self.addCleanup(store.close)
            old = fixtures.config()
            episode = dict(repository=fixtures.REPO, pull_request=1,
                           origin_head=fixtures.HEAD, current_head=fixtures.HEAD,
                           round=1, status="held", reason="implementation_failed",
                           policy_sha256=repair._policy_digest(old), next_at=0,
                           worker_open=False)
            store.save(episode, 100, "fixture_held")
            api = fixtures.StubRepair(fixtures.config(implementation_max_turns=80))
            dispatch = fixtures.Dispatch()
            report = repair.reconcile(api, store, dispatch, api.config, 1000)
            self.assertEqual(store.get(fixtures.REPO, 1), episode)
            self.assertEqual(dispatch.tasks, [])
            self.assertEqual(dispatch.retired, [])
            self.assertTrue(any(e["reason"] == "policy_changed_requires_new_review"
                                for e in report["errors"]))


if __name__ == "__main__":
    unittest.main()
