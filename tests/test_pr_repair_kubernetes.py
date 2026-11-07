"""Bind private image pull credentials to the admitted worker Job boundary."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pr_repair_kubernetes import (
    KubernetesDispatch, atomic_json, job_manifest, validate_image_pull_secrets,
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


if __name__ == "__main__":
    unittest.main()
