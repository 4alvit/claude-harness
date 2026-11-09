"""Bind private image pull credentials to the admitted worker Job boundary."""
import copy
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pr_repair_kubernetes import (
    KubernetesDispatch, atomic_json, job_manifest, validate_image_pull_secrets,
    validate_worker_queue_timeout,
)


class ImagePullSecretsTests(unittest.TestCase):
    def setUp(self):
        self.task = {"schema_version": 1, "task_id": "a" * 32,
                     "repository": "owner/repo", "base_sha": "b" * 40,
                     "timeout_seconds": 600}
        self.config = {"namespace": "pr-repair", "broker_url": "http://broker:8080",
                       "worker_image": "registry/worker@sha256:" + "c" * 64,
                       "proxy_credentials_secret": "provider-only"}

    def plan(self, names):
        return job_manifest(self.task, "synthetic-token",
                            dict(self.config, worker_image_pull_secrets=names))

    def test_default_and_explicit_empty_preserve_no_secret_manifest(self):
        default = job_manifest(self.task, "synthetic-token", self.config)
        self.assertEqual(default, self.plan([]))
        self.assertNotIn("imagePullSecrets", default["spec"]["template"]["spec"])
        readback = copy.deepcopy(default)
        readback["spec"]["template"]["spec"]["imagePullSecrets"] = []
        KubernetesDispatch._check_job(readback, default)

    def test_exact_ordered_references_do_not_mount_credentials_into_containers(self):
        names = ["registry.example", "2nd-registry"]
        plan = self.plan(names)
        pod = plan["spec"]["template"]["spec"]
        self.assertEqual(pod["imagePullSecrets"], [{"name": name} for name in names])
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertNotIn("envFrom", pod["containers"][0])
        self.assertTrue(all("secret" not in volume for volume in pod["volumes"]))
        self.assertEqual(pod["initContainers"][1]["envFrom"],
                         [{"secretRef": {"name": "provider-only"}}])
        KubernetesDispatch._check_job(copy.deepcopy(plan), plan)
        names.append("later-config-mutation")
        self.assertEqual(pod["imagePullSecrets"],
                         [{"name": "registry.example"}, {"name": "2nd-registry"}])

    def test_unrequested_secret_fails_closed_on_default_plan(self):
        plan = self.plan([])
        readback = copy.deepcopy(plan)
        readback["spec"]["template"]["spec"]["imagePullSecrets"] = [{"name": "injected"}]
        with self.assertRaisesRegex(ValueError, "image pull secrets changed"):
            KubernetesDispatch._check_job(readback, plan)

    def test_missing_changed_extra_reordered_or_malformed_references_are_rejected(self):
        plan = self.plan(["approved-a", "approved-b"])
        cases = [None, [], [{"name": "other"}, {"name": "approved-b"}],
                 [{"name": "approved-a"}, {"name": "approved-b"}, {"name": "extra"}],
                 [{"name": "approved-b"}, {"name": "approved-a"}],
                 [{"name": "approved-a", "namespace": "other"}, {"name": "approved-b"}],
                 ["approved-a", "approved-b"]]
        for references in cases:
            with self.subTest(references=references):
                readback = copy.deepcopy(plan)
                readback["spec"]["template"]["spec"]["imagePullSecrets"] = references
                with self.assertRaisesRegex(ValueError, "image pull secrets changed"):
                    KubernetesDispatch._check_job(readback, plan)
        del readback["spec"]["template"]["spec"]["imagePullSecrets"]
        with self.assertRaisesRegex(ValueError, "image pull secrets changed"):
            KubernetesDispatch._check_job(readback, plan)

    def test_invalid_configuration_is_rejected_by_renderer_and_shared_validator(self):
        cases = [None, "registry", {}, (), True, [None], [1], [{}], [""],
                 ["Upper"], ["under_score"], ["a/b"], ["-a"], ["a-"], ["a..b"],
                 [".a"], ["a."], ["a.-b"], ["a-.b"], ["a\n"], ["é"],
                 ["a" * 254], ["duplicate", "duplicate"]]
        for names in cases:
            with self.subTest(names=names):
                with self.assertRaises(ValueError):
                    validate_image_pull_secrets(names)
                with self.assertRaises(ValueError):
                    self.plan(names)

    def test_dns_subdomains_and_total_length_boundary_are_valid(self):
        maximum = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
        self.assertEqual(len(maximum), 253)
        names = ["a", "0", "registry-0", "registry.example", maximum]
        validated = validate_image_pull_secrets(names)
        self.assertEqual(validated, names)
        self.assertIsNot(validated, names)
        self.plan(names)

    def test_status_and_cancel_reject_changed_secrets_before_result_or_delete(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = dict(self.config, worker_image_pull_secrets=["approved"])
            kube = Mock()
            dispatch = KubernetesDispatch(temporary, config, kube=kube)
            path = dispatch.directory(self.task["task_id"])
            path.mkdir()
            atomic_json(path / "task.json", self.task)
            atomic_json(path / "authorization.json", {"token": "synthetic-token"})
            atomic_json(path / "submission.json", {"uid": "owned-uid"})
            atomic_json(path / "result.json", {"status": "completed"})
            readback = self.plan(["approved"])
            readback["metadata"]["uid"] = "owned-uid"
            readback["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
            readback["spec"]["template"]["spec"]["imagePullSecrets"] = [{"name": "foreign"}]
            kube.request.return_value = readback
            for operation in (dispatch.status, dispatch.cancel):
                kube.reset_mock()
                with self.assertRaisesRegex(ValueError, "image pull secrets changed"):
                    operation(self.task["task_id"])
                kube.request.assert_called_once_with(dispatch.endpoint(self.task["task_id"]))
            self.assertFalse((path / "cancel-intent.json").exists())


class QueueBudgetTests(unittest.TestCase):
    def setUp(self):
        self.task = {"task_id": "a" * 32, "timeout_seconds": 600}
        self.config = {"namespace": "pr-repair", "broker_url": "http://broker:8080",
                       "worker_image": "registry/worker@sha256:" + "c" * 64,
                       "proxy_credentials_secret": "provider-only"}

    def test_queue_time_extends_only_outer_deadline_not_pod_or_worker_inputs(self):
        original = copy.deepcopy(self.task)
        default = job_manifest(self.task, "token", self.config)
        explicit_zero = job_manifest(self.task, "token", dict(self.config, worker_queue_timeout_seconds=0))
        queued = job_manifest(self.task, "token", dict(self.config, worker_queue_timeout_seconds=1800))
        self.assertEqual(default, explicit_zero)
        self.assertEqual(default["spec"]["activeDeadlineSeconds"], 720)
        self.assertEqual(queued["spec"]["activeDeadlineSeconds"], 2520)
        self.assertEqual(queued["spec"]["template"]["spec"]["activeDeadlineSeconds"], 720)
        self.assertEqual(queued["spec"]["backoffLimit"], 0)
        queued["spec"]["activeDeadlineSeconds"] = 720
        self.assertEqual(queued, default)
        self.assertEqual(self.task, original)

    def test_invalid_queue_values_rejected_before_state_or_client_creation(self):
        invalid = [None, True, False, -1, 3601, 1.0, "600", [], {}]
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "unused-state"
            for value in invalid:
                config = dict(self.config, worker_queue_timeout_seconds=value)
                with self.subTest(value=value), patch("pr_repair_kubernetes.KubernetesClient") as client:
                    for operation in (lambda: validate_worker_queue_timeout(config),
                                      lambda: job_manifest(self.task, "token", config),
                                      lambda: KubernetesDispatch(state, config)):
                        with self.assertRaisesRegex(ValueError, "queue timeout"):
                            operation()
                    client.assert_not_called()
                    self.assertFalse(state.exists())
        self.assertEqual(validate_worker_queue_timeout({}), 0)
        for value in (0, 1, 1800, 3600):
            self.assertEqual(validate_worker_queue_timeout({"worker_queue_timeout_seconds": value}), value)

    def test_cli_accepts_finite_queue_budget_and_rejects_bad_values(self):
        root = Path(__file__).resolve().parents[1]
        configuration = runpy.run_path(str(root / "bin/github-pr-repair"))["configuration"]
        config = json.loads((root / "deployments/pr-repair/config.example.json").read_text())
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            config["runtime"].pop("worker_queue_timeout_seconds", None)
            path.write_text(json.dumps(config))
            configuration(path)
            for value in (0, 1800, 3600, -1, 3601, True, None, "1800", 1.5):
                config["runtime"]["worker_queue_timeout_seconds"] = value
                path.write_text(json.dumps(config))
                with self.subTest(value=value):
                    if type(value) is int and 0 <= value <= 3600:
                        self.assertEqual(configuration(path)[1]["worker_queue_timeout_seconds"], value)
                    else:
                        with self.assertRaisesRegex(ValueError, "queue timeout"):
                            configuration(path)

    def test_status_cancel_and_submission_reconcile_reject_missing_or_changed_pod_limit(self):
        config = dict(self.config, worker_queue_timeout_seconds=1800)
        plan = job_manifest(self.task, "token", config)
        with tempfile.TemporaryDirectory() as temporary:
            kube = Mock()
            dispatch = KubernetesDispatch(temporary, config, kube=kube)
            path = dispatch.directory(self.task["task_id"])
            path.mkdir()
            atomic_json(path / "task.json", self.task)
            atomic_json(path / "authorization.json", {"token": "token", "expires_at": 9000,
                                                       "worker_queue_timeout_seconds": 1800})
            atomic_json(path / "submission.json", {"uid": "owned", "state": "submitted"})
            for limit in (None, 721, 2520):
                current = copy.deepcopy(plan)
                current["metadata"]["uid"] = "owned"
                pod = current["spec"]["template"]["spec"]
                if limit is None:
                    pod.pop("activeDeadlineSeconds")
                else:
                    pod["activeDeadlineSeconds"] = limit
                kube.request.return_value = current
                for operation in (lambda: dispatch.status(self.task["task_id"]),
                                  lambda: dispatch.cancel(self.task["task_id"]),
                                  lambda: dispatch.submit(self.task)):
                    with self.subTest(limit=limit, operation=operation), self.assertRaisesRegex(ValueError, "boundary"):
                        kube.reset_mock()
                        operation()
                    kube.request.assert_called_once_with(dispatch.endpoint(self.task["task_id"]))
                self.assertFalse((path / "cancel-intent.json").exists())


if __name__ == "__main__":
    unittest.main()
