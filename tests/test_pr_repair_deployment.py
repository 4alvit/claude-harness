"""Offline deployment trust boundaries; no Kubernetes or provider calls."""
import ipaddress
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import stat
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "deployments" / "pr-repair"
sys.path.insert(0, str(ROOT / "lib"))
import pr_repair_kubernetes
_spec = importlib.util.spec_from_file_location("pr_repair_prepare_state", BUNDLE / "prepare-state.py")
prepare_state = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prepare_state)


def read(name):
    return json.loads((BUNDLE / name).read_text())


class RuntimeCheckTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "pr_repair_runtime_check", ROOT / "containers/pr-repair/runtime-check.py")
        self.runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runtime)
        self.now = 0.0
        self.calls = []
        self.durations = [1] * 8
        self.outputs = ["2.1.267 (Claude Code)\n", "v24.22.2\n", "11.0.0\n",
                        "gh version 2.103.3 (fixture)\n", "git version 2.50.0\n",
                        "123\n", '{"compatible":true}\n', '{}\n']
        self.error_stage = None

    def run_smoke(self):
        def probe(argv, **kwargs):
            index = len(self.calls)
            self.calls.append((argv, kwargs))
            self.now += self.durations[index]
            if index == self.error_stage:
                raise self.runtime.subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return self.outputs[index]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(self.runtime.platform, "system", return_value="Linux"), \
             mock.patch.object(self.runtime.platform, "python_version", return_value="3.14.10"), \
             mock.patch.object(self.runtime.os, "getuid", return_value=1000), \
             mock.patch.object(self.runtime.os, "getgid", return_value=1000), \
             mock.patch.dict(self.runtime.os.environ, {"PR_REPAIR_NODE_VERSION": "24.22.2",
                                                       "PR_REPAIR_GH_VERSION": "2.103.3"}), \
             mock.patch.object(self.runtime.time, "monotonic", side_effect=lambda: self.now), \
             mock.patch.object(self.runtime.subprocess, "check_output", side_effect=probe), \
             contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            self.runtime.main()

    def test_cold_fcc_import_can_exceed30_with_same_quiet_success_contract(self):
        self.durations[6] = 45
        self.run_smoke()
        self.assertEqual(json.loads(self.stdout.getvalue()),
                         {"runtime": "qualified_local_smoke", "live_model_verified": False,
                          "fcc_compatible": True})
        self.assertEqual(self.stderr.getvalue(), "")
        self.assertEqual(len(self.stdout.getvalue().splitlines()), 1)
        self.assertEqual(len(self.calls), 8)
        self.assertEqual([kwargs["timeout"] for _, kwargs in self.calls], [30] * 6 + [120, 30])
        self.assertEqual(self.calls[6][0], [self.runtime.sys.executable,
                         "/opt/harness/lib/fcc_vision_server.py", "check"])
        self.assertEqual(self.calls[7][0], [self.runtime.sys.executable,
                         "/opt/harness/bin/harness", "profiles", "--backend", "fcc"])
        self.assertTrue(all(kwargs["text"] is True and kwargs["stderr"] == self.runtime.subprocess.STDOUT
                            for _, kwargs in self.calls))

    def test_incompatible_fcc_cannot_emit_success_or_run_profiles(self):
        self.outputs[6] = '{"compatible":false}'
        with self.assertRaises(AssertionError):
            self.run_smoke()
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.stdout.getvalue(), "")

    def test_malformed_compatibility_cannot_emit_success(self):
        self.outputs[6] = 'not-json'
        with self.assertRaises(json.JSONDecodeError):
            self.run_smoke()
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.stdout.getvalue(), "")

    def test_fcc_timeout_has_fixed_stage_and_no_retry(self):
        self.error_stage = 6
        self.durations[6] = 120
        with self.assertRaisesRegex(TimeoutError, r"fcc_compatibility: timed out after 120\.000s"):
            self.run_smoke()
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.stdout.getvalue(), "")

    def test_late_return_at_fcc_deadline_is_rejected(self):
        self.durations[6] = 120
        with self.assertRaisesRegex(TimeoutError, "fcc_compatibility: late result"):
            self.run_smoke()
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.stdout.getvalue(), "")

    def test_other_probe_keeps30_second_limit(self):
        self.durations[0] = 30
        with self.assertRaisesRegex(TimeoutError, "claude: late result"):
            self.run_smoke()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1]["timeout"], 30)

    def test_one180_second_deadline_clips_later_probes_without_renewal(self):
        self.durations = [20] * 6 + [50, 9]
        self.run_smoke()
        self.assertEqual(self.calls[6][1]["timeout"], 60)
        self.assertEqual(self.calls[7][1]["timeout"], 10)
        self.assertEqual(self.now, 179)

    def test_shared_deadline_exhaustion_prevents_remaining_probes(self):
        self.durations = [29] * 6 + [6, 0]
        with self.assertRaisesRegex(TimeoutError, "fcc_compatibility: late result"):
            self.run_smoke()
        self.assertEqual(self.calls[6][1]["timeout"], 6)
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.stdout.getvalue(), "")

    def test_version_mismatch_still_fails_before_fcc(self):
        self.outputs[1] = 'v24.0.0'
        with self.assertRaises(AssertionError):
            self.run_smoke()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.stdout.getvalue(), "")


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.deployment = read("controller.yaml")
        self.pod = self.deployment["spec"]["template"]["spec"]
        self.container = self.pod["containers"][0]

    def test_bundle_is_complete_local_and_disarmed(self):
        k = read("kustomization.yaml")
        self.assertEqual(set(k["resources"]),
                         {p.name for p in BUNDLE.glob("*.yaml") if p.name != "kustomization.yaml"})
        self.assertTrue(all("/" not in p and read(p)["kind"] for p in k["resources"]))
        self.assertEqual(self.deployment["spec"]["replicas"], 0)
        self.assertIs(read("config.example.json")["policy"]["apply"], False)
        self.assertNotIn("include_archived", read("config.example.json")["policy"])
        self.assertEqual(k["namespace"], "harness-pr-repair")
        self.assertNotIn("Secret", {read(p)["kind"] for p in k["resources"]})

    def test_single_controller_private_state_and_direct_entrypoint(self):
        self.assertEqual(self.deployment["spec"]["strategy"], {"type": "Recreate"})
        self.assertEqual(read("state.yaml")["spec"]["accessModes"], ["ReadWriteOnce"])
        self.assertEqual(len(self.pod["containers"]), 1)
        self.assertEqual(self.container["command"], ["python3", "/opt/harness/bin/github-pr-repair"])
        self.assertEqual(self.container["args"], ["--config", "/etc/harness-pr-repair/config.json",
            "--state-dir", "/var/lib/harness-pr-repair", "serve", "--port", "8080"])
        self.assertEqual(self.container["readinessProbe"]["httpGet"]["path"], "/healthz")

    def test_example_passes_actual_controller_configuration_without_activation(self):
        loader = runpy.run_path(str(ROOT / "bin" / "github-pr-repair"))
        policy, runtime = loader["configuration"](BUNDLE / "config.example.json")
        self.assertIs(policy["apply"], False)
        self.assertEqual(policy["publisher_login"], "4alvit")
        self.assertEqual(policy["holds"], read("config.example.json")["policy"]["holds"])
        self.assertEqual(runtime["worker_node_selector"], self.pod["nodeSelector"])

    def test_nonroot_restricted_resources_and_no_host_mounts(self):
        s = self.pod["securityContext"]
        self.assertEqual((s["runAsUser"], s["runAsGroup"], s["fsGroup"]), (1000, 1000, 1000))
        self.assertIs(s["runAsNonRoot"], True)
        self.assertEqual(s["seccompProfile"], {"type": "RuntimeDefault"})
        c = self.container["securityContext"]
        self.assertIs(c["allowPrivilegeEscalation"], False)
        self.assertIs(c["readOnlyRootFilesystem"], True)
        self.assertEqual(c["capabilities"], {"drop": ["ALL"]})
        for field in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace"):
            self.assertFalse(self.pod.get(field, False))
        self.assertFalse(any("hostPath" in v for v in self.pod["volumes"]))
        self.assertEqual(self.pod["nodeSelector"], {"harness-pr-repair-enabled": "true"})
        for kind in ("requests", "limits"):
            self.assertEqual(set(self.container["resources"][kind]), {"cpu", "memory", "ephemeral-storage"})
        self.assertEqual(read("namespace.yaml")["metadata"]["labels"]["pod-security.kubernetes.io/enforce"], "restricted")

    def test_token_is_file_only_controller_mount(self):
        env = {x["name"]: x for x in self.container["env"]}
        self.assertEqual(env["GH_TOKEN_FILE"], {"name": "GH_TOKEN_FILE", "value": "/var/run/credentials/github-token"})
        self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN", "OPENROUTER_API_KEY"} & set(env))
        self.assertNotIn("envFrom", self.container)
        secrets = [v["secret"] for v in self.pod["volumes"] if "secret" in v]
        self.assertEqual(secrets, [{"secretName": "harness-pr-repair-github", "defaultMode": 288,
                                   "items": [{"key": "token", "path": "github-token"}]}])
        self.assertIs(read("service-account.yaml")["automountServiceAccountToken"], False)
        self.assertIs(self.pod["automountServiceAccountToken"], True)

    def test_rbac_never_grants_secret_or_mutable_configuration_access(self):
        rules = read("role.yaml")["rules"]
        self.assertEqual(rules, [
            {"apiGroups": ["batch"], "resources": ["jobs"], "verbs": ["get", "list", "create", "delete"]}])
        binding = read("role-binding.yaml")
        self.assertEqual(binding["roleRef"]["kind"], "Role")
        self.assertEqual(binding["subjects"], [{"kind": "ServiceAccount", "name": "harness-pr-repair",
                                               "namespace": "harness-pr-repair"}])

    def test_service_and_network_cannot_expose_public_broker(self):
        svc = read("service.yaml")["spec"]
        self.assertEqual(svc["type"], "ClusterIP")
        self.assertEqual(svc["ports"], [{"name": "broker", "port": 8080, "targetPort": "broker"}])
        default = read("network-default.yaml")["spec"]
        self.assertEqual(default, {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]})
        controller = read("network-controller.yaml")["spec"]
        self.assertEqual(controller["ingress"], [{"from": [
            {"podSelector": {"matchLabels": {"app.kubernetes.io/name": "harness-pr-repair-worker"}}},
            {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "harness-workbench"}},
             "podSelector": {"matchLabels": {"app.kubernetes.io/name": "harness-workbench"}}}],
            "ports": [{"protocol": "TCP", "port": 8080}]}])
        self.assertEqual(read("network-worker.yaml")["spec"]["ingress"], [])

    def test_public_https_excludes_internal_networks(self):
        for name in ("network-controller.yaml", "network-release-rerun.yaml", "network-worker.yaml"):
            policy = read(name)["spec"]
            public = [r for r in policy["egress"] if any(x.get("ipBlock", {}).get("cidr") == "0.0.0.0/0" for x in r["to"])]
            self.assertEqual(len(public), 1)
            self.assertEqual(public[0]["ports"], [{"protocol": "TCP", "port": 443}])
            ranges = [ipaddress.ip_network(s) for s in public[0]["to"][0]["ipBlock"]["except"]]
            for value in ("10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "127.0.0.1", "100.64.0.1"):
                self.assertTrue(any(ipaddress.ip_address(value) in n for n in ranges), value)
        kube = read("network-controller.yaml")["spec"]["egress"][-1]
        self.assertEqual(kube["to"], [{"ipBlock": {"cidr": "192.0.2.1/32"}}])

    def test_worker_only_has_broker_dns_and_public_https_routes(self):
        worker = read("network-worker.yaml")["spec"]
        self.assertEqual(len(worker["egress"]), 3)
        dns, _, broker = worker["egress"]
        self.assertEqual(dns["to"], [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                                     "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}])
        self.assertEqual(broker, {"to": [{"podSelector": {"matchLabels": {
            "app.kubernetes.io/name": "harness-pr-repair"}}}], "ports": [{"protocol": "TCP", "port": 8080}]})

    def test_actual_job_renderer_keeps_worker_outside_publisher_boundary(self):
        runtime = read("config.example.json")["runtime"]
        job = pr_repair_kubernetes.job_manifest({"task_id": "a" * 32, "timeout_seconds": 1800},
                                               "ephemeral-fixture-token", runtime)
        self.assertEqual(job["metadata"]["namespace"], read("kustomization.yaml")["namespace"])
        spec = job["spec"]
        self.assertEqual(spec["backoffLimit"], 0)
        self.assertEqual(runtime["worker_queue_timeout_seconds"], 1800)
        self.assertEqual(spec["activeDeadlineSeconds"], 3720)
        pod = spec["template"]["spec"]
        self.assertEqual(pod["activeDeadlineSeconds"], 1920)
        self.assertIs(pod["automountServiceAccountToken"], False)
        self.assertEqual(pod["nodeSelector"], self.pod["nodeSelector"])
        self.assertFalse(pod.get("shareProcessNamespace", False))
        self.assertFalse(any("hostPath" in v or "secret" in v or "persistentVolumeClaim" in v
                             for v in pod["volumes"]))
        worker = pod["containers"][0]
        self.assertNotIn("envFrom", worker)
        self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN", "GH_TOKEN_FILE", "OPENROUTER_API_KEY"}
                         & {e["name"] for e in worker["env"]})
        self.assertEqual([e for e in worker["env"] if e["name"] == "HARNESS_TASK_TOKEN"],
                         [{"name": "HARNESS_TASK_TOKEN", "value": "ephemeral-fixture-token"}])
        proxy = next(c for c in pod["initContainers"] if c["name"] == "model-proxy")
        self.assertEqual(proxy["envFrom"], [{"secretRef": {"name": runtime["proxy_credentials_secret"]}}])
        self.assertNotEqual(runtime["proxy_credentials_secret"], "harness-pr-repair-github")
        self.assertFalse(any(e["name"] == "HARNESS_TASK_TOKEN" for e in proxy["env"]))
        for container in (worker, proxy):
            self.assertIs(container["securityContext"]["allowPrivilegeEscalation"], False)
            self.assertEqual(container["securityContext"]["capabilities"], {"drop": ["ALL"]})
            self.assertTrue(container["resources"]["requests"])
            self.assertTrue(container["resources"]["limits"])

    def test_actual_state_preparation_creates_private_children_without_chown(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prepare_state.prepare(root)
            prepare_state.prepare(root)
            for path in (root / "controller", root / "controller/home",
                         root / "release-rerun", root / "release-rerun/home"):
                self.assertEqual(path.stat().st_uid, os.getuid())
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        init = self.pod["initContainers"][0]
        self.assertEqual(init["command"], ["python3", "/opt/harness/deployments/pr-repair/prepare-state.py",
                                           "--root", "/state-volume"])
        self.assertEqual(init["volumeMounts"], [{"name": "state", "mountPath": "/state-volume"}])
        state = next(m for m in self.container["volumeMounts"] if m["name"] == "state")
        self.assertEqual(state["subPath"], "controller")

    def test_state_preparation_rejects_links_and_non_directory_without_following(self):
        for target in ("controller", "controller/home", "release-rerun", "release-rerun/home"):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                outside = root / "outside"
                outside.mkdir(mode=0o755)
                outside.chmod(0o755)
                candidate = root / target
                candidate.parent.mkdir(exist_ok=True)
                candidate.symlink_to(outside, target_is_directory=True)
                with self.assertRaises(OSError):
                    prepare_state.prepare(root)
                self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o755)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "controller").write_text("unrelated")
            with self.assertRaises(OSError):
                prepare_state.prepare(root)
            self.assertEqual((root / "controller").read_text(), "unrelated")

    def test_existing_foreign_owner_is_rejected_without_permission_change(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            child = root / "controller"
            child.mkdir()
            child.chmod(0o755)
            foreign = list(child.stat())
            foreign[4] = os.getuid() + 1
            with mock.patch.object(prepare_state.os, "fstat", return_value=os.stat_result(foreign)):
                with self.assertRaisesRegex(ValueError, "different owner"):
                    prepare_state.prepare(root)
            self.assertEqual(stat.S_IMODE(child.stat().st_mode), 0o755)

    def test_release_rerun_watcher_is_disarmed_private_and_file_token_only(self):
        deployment = read("release-rerun.yaml")
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        self.assertEqual(deployment["spec"]["replicas"], 0)
        self.assertEqual(deployment["spec"]["strategy"], {"type": "Recreate"})
        self.assertEqual(len(pod["containers"]), 1)
        self.assertEqual(container["command"], ["python3", "/opt/harness/bin/github-release-rerun"])
        self.assertEqual(container["args"], [
            "--config", "/etc/harness-pr-repair/release-rerun.json",
            "--state-dir", "/var/lib/harness-pr-repair", "serve", "--interval", "60"])
        self.assertNotIn("--apply", container["args"])
        config = json.loads((BUNDLE / "release-rerun.example.json").read_text())
        self.assertIs(config["apply"], False)
        self.assertIs(pod["automountServiceAccountToken"], False)
        s = pod["securityContext"]
        self.assertEqual((s["runAsUser"], s["runAsGroup"], s["fsGroup"]), (1000, 1000, 1000))
        self.assertIs(s["runAsNonRoot"], True)
        self.assertEqual(s["seccompProfile"], {"type": "RuntimeDefault"})
        c = container["securityContext"]
        self.assertIs(c["allowPrivilegeEscalation"], False)
        self.assertIs(c["readOnlyRootFilesystem"], True)
        self.assertEqual(c["capabilities"], {"drop": ["ALL"]})
        for field in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace"):
            self.assertFalse(pod.get(field, False))
        self.assertFalse(any("hostPath" in v for v in pod["volumes"]))
        self.assertEqual(pod["nodeSelector"], {"harness-pr-repair-enabled": "true"})
        for kind in ("requests", "limits"):
            self.assertEqual(set(container["resources"][kind]), {"cpu", "memory", "ephemeral-storage"})
        env = {x["name"]: x for x in container["env"]}
        self.assertEqual(env["GH_TOKEN_FILE"], {"name": "GH_TOKEN_FILE",
                                                "value": "/var/run/credentials/github-token"})
        self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN", "OPENROUTER_API_KEY"} & set(env))
        self.assertNotIn("envFrom", container)
        secrets = [v["secret"] for v in pod["volumes"] if "secret" in v]
        self.assertEqual(secrets, [{"secretName": "harness-pr-repair-github", "defaultMode": 288,
                                   "items": [{"key": "token", "path": "github-token"}]}])
        state = next(m for m in container["volumeMounts"] if m["name"] == "state")
        self.assertEqual(state["subPath"], "release-rerun")
        self.assertEqual(pod["initContainers"][0]["command"],
                         self.pod["initContainers"][0]["command"])
        self.assertIn("release-rerun.json=release-rerun.example.json",
                      read("kustomization.yaml")["configMapGenerator"][0]["files"])

    def test_release_rerun_network_has_no_ingress_and_only_dns_public_https(self):
        policy = read("network-release-rerun.yaml")["spec"]
        self.assertEqual(policy["podSelector"], {"matchLabels": {
            "app.kubernetes.io/name": "harness-release-rerun"}})
        self.assertEqual(policy["policyTypes"], ["Ingress", "Egress"])
        self.assertEqual(policy["ingress"], [])
        self.assertEqual(len(policy["egress"]), 2)
        dns, public = policy["egress"]
        self.assertEqual(dns["to"], [{"namespaceSelector": {"matchLabels": {
            "kubernetes.io/metadata.name": "kube-system"}},
            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}])
        self.assertEqual(dns["ports"], [{"protocol": "UDP", "port": 53},
                                        {"protocol": "TCP", "port": 53}])
        self.assertEqual(public["ports"], [{"protocol": "TCP", "port": 443}])
        self.assertNotIn("6443", json.dumps(policy))
        self.assertNotIn("192.0.2.1", json.dumps(policy))

    def test_image_packages_the_initializer_invoked_by_deployment(self):
        target = self.pod["initContainers"][0]["command"][1]
        relative = Path(target).relative_to("/opt/harness").as_posix()
        dockerfile = (ROOT / "containers/pr-repair/Dockerfile").read_text().splitlines()
        self.assertIn(["COPY", relative, target], [line.split() for line in dockerfile])
        ignored = (ROOT / "containers/pr-repair/Dockerfile.dockerignore").read_text().splitlines()
        self.assertIn("**", ignored)
        for allowed in ("!deployments/", "!deployments/pr-repair/", "!" + relative):
            self.assertIn(allowed, ignored)

    def test_runtime_requirements_are_only_the_reviewed_fcc_archive(self):
        trusted = [line.strip() for line in (ROOT / "requirements-test.txt").read_text().splitlines()
                   if line.startswith("free-claude-code @ ")]
        self.assertEqual(len(trusted), 1)
        self.assertRegex(trusted[0],
            r"^free-claude-code @ https://github\.com/Alishahryar1/free-claude-code/archive/"
            r"[0-9a-f]{40}\.zip#sha256=[0-9a-f]{64}$")
        runtime = [line.strip() for line in
                   (ROOT / "containers/pr-repair/requirements-runtime.txt").read_text().splitlines()
                   if line.strip() and not line.lstrip().startswith("#")]
        # Exact equality also rejects test extras, nested requirement files,
        # unpinned replacements and install flags that bypass dependency checks.
        self.assertEqual(runtime, trusted)

    def test_image_installs_runtime_manifest_with_dependencies_and_bytecode(self):
        dockerfile = (ROOT / "containers/pr-repair/Dockerfile").read_text().splitlines()
        self.assertIn("COPY containers/pr-repair/requirements-runtime.txt /opt/harness/requirements-runtime.txt",
                      dockerfile)
        installs = [line for line in dockerfile if "/opt/runtime/bin/pip install" in line]
        self.assertEqual(installs, ["RUN python3 -m venv /opt/runtime && "
            "SETUPTOOLS_SCM_PRETEND_VERSION=6.19.81 /opt/runtime/bin/pip install "
            "--no-cache-dir -r requirements-runtime.txt"])
        self.assertFalse(any(name in line for line in dockerfile
                             for name in ("requirements-test.txt", "requirements-tokenizers.txt", "--no-deps", "--no-compile")))
        smoke = "RUN /opt/runtime/bin/python /opt/harness/containers/pr-repair/runtime-check.py"
        self.assertLess(dockerfile.index("USER 1000:1000"), dockerfile.index(smoke))

    def test_image_context_admits_runtime_manifest_but_not_test_requirements(self):
        ignored = (ROOT / "containers/pr-repair/Dockerfile.dockerignore").read_text().splitlines()
        self.assertEqual(ignored[0], "**")
        self.assertIn("!containers/pr-repair/requirements-runtime.txt", ignored)
        self.assertNotIn("!requirements-test.txt", ignored)
        self.assertNotIn("!requirements-tokenizers.txt", ignored)


if __name__ == "__main__":
    unittest.main()
