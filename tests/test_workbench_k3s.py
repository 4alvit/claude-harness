import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from workbench.config import read_config, validate_native_argv, validate_public_origin

ROOT = Path(__file__).resolve().parents[1]
CONTAINERS = ROOT / "containers" / "workbench"
DEPLOYMENTS = ROOT / "deployments" / "workbench"
IMAGE = "ghcr.io/example/harness-workbench@sha256:0000000000000000000000000000000000000000000000000000000000000000"


def manifest(name):
    return json.loads((DEPLOYMENTS / name).read_text())


class WorkbenchImageTests(unittest.TestCase):
    def test_image_template_has_required_pins_and_nonroot_runtime(self):
        dockerfile = (CONTAINERS / "Dockerfile").read_text()
        for text in ("ARG PYTHON_BASE", "ARG NODE_VERSION", "ARG NODE_ARCH", "ARG NODE_SHA256",
                     "ARG CLAUDE_ARCH", "ARG CLAUDE_PACKAGE_SHA512", "claude-code-linux",
                     "2.1.267", "sha256sum -c -", "sha512sum -c -", "npm run build",
                     "workbench/requirements.txt", "prepare-state.py", "runtime-check.py",
                     "USER 1000:1000", "EXPOSE 18787", "/var/lib/harness-workbench/state",
                     "/etc/harness-workbench/config.json"):
            self.assertIn(text, dockerfile)
        self.assertNotIn("OAUTH_TOKEN", dockerfile)
        self.assertNotIn("PYTHON_BASE=python", dockerfile)

    def test_dockerignore_allowlist_denies_secrets_and_state(self):
        ignore = (CONTAINERS / "Dockerfile.dockerignore").read_text().splitlines()
        for text in ("**", "!bin/**", "!lib/**", "!workbench/**", "!deployments/workbench/prepare-state.py",
                     "!containers/workbench/runtime-check.py", "!CLAUDE.md", "**/.env", "**/.state",
                     "**/.runs", "**/node_modules", "**/dist"):
            self.assertIn(text, ignore)
        self.assertNotIn("!deployments/**", ignore)
        self.assertNotIn("!containers/**", ignore)


class WorkbenchManifestTests(unittest.TestCase):
    def test_manifests_use_restricted_pod_contract_and_persistent_state(self):
        namespace = manifest("namespace.yaml")
        self.assertEqual(namespace["metadata"]["labels"]["pod-security.kubernetes.io/enforce"], "restricted")
        pvc = manifest("state.yaml")
        self.assertEqual(pvc["kind"], "PersistentVolumeClaim")
        self.assertEqual(pvc["spec"]["accessModes"], ["ReadWriteOnce"])
        deployment = manifest("deployment.yaml")
        spec = deployment["spec"]
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"]["type"], "Recreate")
        pod = spec["template"]["spec"]
        self.assertIs(pod["automountServiceAccountToken"], False)
        self.assertEqual(pod["securityContext"]["runAsUser"], 1000)
        self.assertEqual(pod["securityContext"]["runAsGroup"], 1000)
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(pod["securityContext"]["seccompProfile"]["type"], "RuntimeDefault")
        self.assertEqual(len(pod["containers"]), 1)
        container = pod["containers"][0]
        self.assertEqual(container["image"], IMAGE)
        self.assertEqual(pod["initContainers"][0]["image"], IMAGE)
        self.assertIn("/opt/harness/deployments/workbench/prepare-state.py", pod["initContainers"][0]["command"])
        self.assertEqual(pod["initContainers"][0]["volumeMounts"], [{"name": "state", "mountPath": "/state-volume"}])
        for item in (pod["initContainers"][0], container):
            security = item["securityContext"]
            self.assertTrue(security["readOnlyRootFilesystem"])
            self.assertIs(security["allowPrivilegeEscalation"], False)
            self.assertEqual(security["capabilities"]["drop"], ["ALL"])
        mounts = {mount["name"]: mount for mount in container["volumeMounts"]}
        self.assertEqual(mounts["state"]["mountPath"], "/var/lib/harness-workbench")
        self.assertEqual(mounts["config"]["mountPath"], "/etc/harness-workbench")
        self.assertTrue(mounts["config"]["readOnly"])
        self.assertEqual(mounts["tmp"]["mountPath"], "/tmp")
        self.assertEqual(container["command"][-2:], ["--port", "18787"])
        self.assertIn("/var/lib/harness-workbench/state", container["command"])
        self.assertIn("/etc/harness-workbench/config.json", container["command"])
        env = {item["name"]: item for item in container["env"]}
        self.assertEqual(env["HOME"]["value"], "/var/lib/harness-workbench/home")
        self.assertEqual(env["HARNESS_PYTHON"]["value"], "/opt/runtime/bin/python")
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"]["valueFrom"]["secretKeyRef"]["key"], "token")
        self.assertIs(env["CLAUDE_CODE_OAUTH_TOKEN"]["valueFrom"]["secretKeyRef"]["optional"], True)
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            command = " ".join(container[probe]["exec"]["command"])
            self.assertIn("urllib.request.urlopen('http://127.0.0.1:18787/healthz'", command)
        volumes = {volume["name"]: volume for volume in pod["volumes"]}
        self.assertEqual(volumes["state"]["persistentVolumeClaim"]["claimName"], "harness-workbench-state")
        self.assertEqual(volumes["config"]["configMap"]["name"], "harness-workbench-config")
        self.assertIn("emptyDir", volumes["tmp"])
        service = manifest("service.yaml")
        self.assertEqual(service["spec"]["type"], "ClusterIP")
        self.assertEqual(service["spec"]["ports"], [{"name": "http", "port": 80, "targetPort": "http"}])
        ingress = manifest("ingress.example.yaml")
        self.assertEqual(ingress["spec"]["tls"][0]["secretName"], "harness-workbench-tls")
        self.assertEqual(ingress["spec"]["rules"][0]["host"], "workbench.example.com")
        kustomization = manifest("kustomization.yaml")
        self.assertEqual(set(kustomization["resources"]),
                         {"deployment.yaml", "namespace.yaml", "service.yaml", "state.yaml"})
        self.assertEqual(kustomization["configMapGenerator"][0]["files"], ["config.json=config.example.json"])
        self.assertIs(kustomization["generatorOptions"]["disableNameSuffixHash"], True)

    def test_example_config_is_native_subscription_and_valid_public_origin(self):
        example = json.loads((DEPLOYMENTS / "config.example.json").read_text())
        self.assertEqual(example["backend"], "claude-native")
        self.assertEqual(validate_public_origin(example["public_origin"]), "https://workbench.example.com")
        with tempfile.TemporaryDirectory() as directory:
            example["projects"]["workspace"]["path"] = directory
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(example))
            config = read_config(path)
            for provider in config["providers"].values():
                self.assertEqual(provider["cost_class"], "subscription")
                self.assertEqual(provider["prompt_style"], "harness")
                validate_native_argv(provider["argv"], Path("/opt/harness"), "run")
            for name, command in config["commands"].items():
                if name != "shell":
                    validate_native_argv(command["argv"], Path("/opt/harness"), "interactive")


class WorkbenchPrepareStateTests(unittest.TestCase):
    def test_prepare_state_creates_private_children_idempotently(self):
        with tempfile.TemporaryDirectory() as directory:
            for _ in range(2):
                result = subprocess.run(
                    [sys.executable, str(DEPLOYMENTS / "prepare-state.py"), "--root", directory],
                    check=True, capture_output=True, text=True)
                self.assertEqual(json.loads(result.stdout)["prepared"],
                                 ["state", "workspace", "coordinator", "home"])
            for name in ("state", "workspace", "coordinator", "home"):
                info = os.stat(Path(directory) / name)
                self.assertTrue(stat.S_ISDIR(info.st_mode))
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o700)
                self.assertEqual(info.st_uid, os.getuid())

    def test_prepare_state_rejects_symlink_child(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            target.mkdir(mode=0o700)
            (Path(directory) / "state").symlink_to(target, target_is_directory=True)
            result = subprocess.run(
                [sys.executable, str(DEPLOYMENTS / "prepare-state.py"), "--root", directory],
                capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("state", result.stderr)


if __name__ == "__main__":
    unittest.main()
