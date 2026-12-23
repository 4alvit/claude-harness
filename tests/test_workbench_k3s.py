import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from workbench.config import read_config, validate_public_origin

ROOT = Path(__file__).resolve().parents[1]
CONTAINERS = ROOT / "containers" / "workbench"
DEPLOYMENTS = ROOT / "deployments" / "workbench"
IMAGE = "192.168.167.25:5050/harness-workbench@sha256:4d5c43a03dad468187986a561ef4ed66d8d6061640e2d5ab876e0514bbcb799b"
WORKBENCH_PYTHON = "/opt/runtime/bin/python"
START_SCRIPT = "/opt/harness/containers/workbench/start.py"
FCC_CLAUDE = "/opt/runtime/bin/fcc-claude"


def manifest(name):
    return json.loads((DEPLOYMENTS / name).read_text())


class WorkbenchImageTests(unittest.TestCase):
    def test_image_template_has_required_pins_and_nonroot_runtime(self):
        dockerfile = (CONTAINERS / "Dockerfile").read_text()
        for text in ("ARG PYTHON_BASE", "ARG NODE_VERSION", "ARG NODE_ARCH", "ARG NODE_SHA256",
                     "ARG CLAUDE_ARCH", "ARG CLAUDE_PACKAGE_SHA512", "claude-code-linux",
                     "ARG KUBECTL_VERSION", "ARG KUBECTL_SHA256", "dl.k8s.io/release", "kubectl",
                     "2.1.346", "sha256sum -c -", "sha512sum -c -", "npm run build",
                     "free-claude-code", "6.19.81", "start.py",
                     "workbench/requirements.txt", "prepare-state.py", "runtime-check.py",
                     "USER 1000:1000", "EXPOSE 18787", "/var/lib/harness-workbench/state",
                     "/etc/harness-workbench/config.json", "COPY reporting/ /opt/harness/reporting/"):
            self.assertIn(text, dockerfile)
        self.assertIn("report_result", (CONTAINERS / "runtime-check.py").read_text())
        self.assertNotIn("OAUTH_TOKEN", dockerfile)
        self.assertNotIn("PYTHON_BASE=python", dockerfile)

    def test_dockerignore_allowlist_denies_secrets_and_state(self):
        ignore = (CONTAINERS / "Dockerfile.dockerignore").read_text().splitlines()
        for text in ("**", "!bin/**", "!lib/**", "!reporting/", "!reporting/**", "!workbench/**", "!deployments/workbench/prepare-state.py",
                     "!containers/workbench/start.py", "!containers/workbench/runtime-check.py",
                     "!WORKER_CONTRACT.md", "**/.env", "**/.state",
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
        self.assertEqual(pvc["spec"]["storageClassName"], "nfs-synology")
        self.assertEqual(pvc["spec"]["resources"]["requests"]["storage"], "5Gi")
        deployment = manifest("deployment.yaml")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", json.dumps(deployment))
        self.assertNotIn("harness-workbench-claude", json.dumps(deployment))
        spec = deployment["spec"]
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"]["type"], "Recreate")
        pod = spec["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "workbench-reader")
        self.assertIs(pod["automountServiceAccountToken"], False)
        self.assertEqual(pod["securityContext"]["runAsUser"], 1000)
        self.assertEqual(pod["securityContext"]["runAsGroup"], 1000)
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(pod["securityContext"]["seccompProfile"]["type"], "RuntimeDefault")
        self.assertEqual([item["name"] for item in pod["containers"]], ["workbench", "fcc-server", "model-proxy"])
        containers = {item["name"]: item for item in pod["containers"]}
        container = containers["workbench"]
        sidecar = containers["fcc-server"]
        proxy = containers["model-proxy"]
        self.assertEqual(container["image"], IMAGE)
        self.assertEqual(sidecar["image"], IMAGE)
        self.assertEqual([item["name"] for item in pod["initContainers"]],
                         ["prepare-state", "prepare-coordinator", "prepare-claude"])
        for item in pod["initContainers"]:
            self.assertEqual(item["image"], IMAGE)
        prepare, coordinator, claude = pod["initContainers"]
        self.assertIn("/opt/harness/deployments/workbench/prepare-state.py", prepare["command"])
        self.assertEqual(prepare["volumeMounts"], [{"name": "state", "mountPath": "/state-volume"}])
        coordinator_command = " ".join(coordinator["command"])
        self.assertIn("/opt/harness/bin/coordinator-workflow", coordinator_command)
        self.assertIn("/state-volume/coordinator", coordinator_command)
        self.assertIn("--allow-root /state-volume/workspace", coordinator_command)
        self.assertIn("--backend fcc", coordinator_command)
        self.assertIn("jobs.sqlite3", coordinator_command)
        self.assertIn({"name": "state", "mountPath": "/state-volume"}, coordinator["volumeMounts"])
        self.assertIn({"name": "tmp", "mountPath": "/tmp"}, coordinator["volumeMounts"])
        self.assertEqual(claude["command"], [
            "/opt/runtime/bin/python", "/etc/harness-workbench/prepare-claude.py",
            "/state-volume/home", "/state-volume/workspace", "/opt/harness/skills",
            "/etc/harness-workbench/AGENTS.md",
        ])
        self.assertEqual(claude["volumeMounts"], [
            {"name": "state", "mountPath": "/state-volume"},
            {"name": "config", "mountPath": "/etc/harness-workbench", "readOnly": True},
        ])
        prepare_claude = (DEPLOYMENTS / "prepare-claude.py").read_text()
        for text in ("hasCompletedOnboarding", "lastOnboardingVersion", "hasTrustDialogAccepted",
                     "hasSeenAutoModeEntryWarning", "hasSeenAutoDefaultNotice", "skills", "AGENTS.md"):
            self.assertIn(text, prepare_claude)
        for item in (prepare, coordinator, claude, container, sidecar):
            security = item["securityContext"]
            self.assertTrue(security["readOnlyRootFilesystem"])
            self.assertIs(security["allowPrivilegeEscalation"], False)
            self.assertEqual(security["capabilities"]["drop"], ["ALL"])
        self.assertEqual(container["command"][:3], [WORKBENCH_PYTHON, START_SCRIPT, "--"])
        self.assertIn("workbench.server", container["command"])
        self.assertEqual(container["command"][-2:], ["--port", "18787"])
        self.assertIn("/var/lib/harness-workbench/state", container["command"])
        self.assertIn("/etc/harness-workbench/config.json", container["command"])
        state_mounts = [mount for mount in container["volumeMounts"] if mount["name"] == "state"]
        self.assertIn({"name": "state", "mountPath": "/var/lib/harness-workbench"}, state_mounts)
        self.assertIn({"name": "state", "mountPath": "/home/alvit", "subPath": "home"}, state_mounts)
        self.assertIn({"name": "state", "mountPath": "/opt/harness/.runs", "subPath": "runs"}, state_mounts)
        self.assertIn({"name": "state", "mountPath": "/opt/harness/.state/models", "subPath": "models"}, state_mounts)
        mounts = {mount["name"]: mount for mount in container["volumeMounts"] if mount["name"] != "state"}
        self.assertEqual(mounts["config"]["mountPath"], "/etc/harness-workbench")
        self.assertTrue(mounts["config"]["readOnly"])
        self.assertEqual(mounts["tmp"]["mountPath"], "/tmp")
        self.assertEqual(mounts["fcc-env"]["mountPath"], "/run/secrets/fcc")
        self.assertTrue(mounts["fcc-env"]["readOnly"])
        self.assertEqual(mounts["pr-repair-token"]["mountPath"], "/run/secrets/pr-repair")
        self.assertTrue(mounts["pr-repair-token"]["readOnly"])
        self.assertEqual(mounts["kube-api"]["mountPath"], "/run/secrets/kubernetes")
        self.assertTrue(mounts["kube-api"]["readOnly"])
        self.assertNotIn("kube-api", {mount["name"] for mount in sidecar["volumeMounts"]})
        env = {item["name"]: item for item in container["env"]}
        self.assertEqual(env["HOME"]["value"], "/var/lib/harness-workbench/home")
        self.assertEqual(env["HARNESS_PYTHON"]["value"], WORKBENCH_PYTHON)
        self.assertEqual(env["FCC_PYTHON"]["value"], WORKBENCH_PYTHON)
        self.assertEqual(env["FCC_ENV_SOURCE"]["value"], "/run/secrets/fcc/fcc.env")
        self.assertEqual(env["FCC_WAIT_URL"]["value"], "http://127.0.0.1:8082/health")
        self.assertEqual(env["KUBE_API_DIR"]["value"], "/run/secrets/kubernetes")
        self.assertEqual(env["KUBE_API_SERVER"]["value"], "https://kubernetes.default.svc")
        self.assertEqual(env["KUBE_NAMESPACE"]["value"], "harness-workbench")
        for probe in ("readinessProbe", "livenessProbe"):
            command = " ".join(container[probe]["exec"]["command"])
            self.assertIn("urllib.request.urlopen('http://127.0.0.1:18787/healthz'", command)
        self.assertEqual(sidecar["command"], [WORKBENCH_PYTHON, START_SCRIPT, "--", "/opt/runtime/bin/fcc-server"])
        self.assertEqual(proxy["image"], IMAGE)
        self.assertEqual(proxy["command"], [WORKBENCH_PYTHON, START_SCRIPT, "--", WORKBENCH_PYTHON,
                                            "/opt/harness/lib/fcc_vision_server.py", "run", "--port", "18082"])
        proxy_env = {item["name"]: item for item in proxy["env"]}
        self.assertEqual(proxy_env["HOME"]["value"], "/var/lib/harness-workbench/home")
        self.assertEqual(proxy_env["FCC_ENV_SOURCE"]["value"], "/run/secrets/fcc/fcc.env")
        self.assertEqual(proxy_env["FCC_WAIT_URL"]["value"], "http://127.0.0.1:8082/health")
        self.assertEqual(proxy_env["TMPDIR"]["value"], "/tmp")
        proxy_mounts = proxy["volumeMounts"]
        self.assertIn({"name": "state", "mountPath": "/var/lib/harness-workbench/home", "subPath": "home"}, proxy_mounts)
        self.assertIn({"name": "state", "mountPath": "/opt/harness/.state/models", "subPath": "models"}, proxy_mounts)
        self.assertIn({"name": "state", "mountPath": "/opt/harness/runs", "subPath": "runtime"}, proxy_mounts)
        self.assertIn({"name": "tmp", "mountPath": "/tmp"}, proxy_mounts)
        self.assertIn({"name": "fcc-env", "mountPath": "/run/secrets/fcc", "readOnly": True}, proxy_mounts)
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            command = " ".join(proxy[probe]["exec"]["command"])
            self.assertIn("urllib.request.urlopen('http://127.0.0.1:18082/_harness/status'", command)
        sidecar_env = {item["name"]: item for item in sidecar["env"]}
        self.assertEqual(sidecar_env["HOME"]["value"], "/var/lib/harness-workbench/fcc-home")
        self.assertEqual(sidecar_env["HOST"]["value"], "127.0.0.1")
        self.assertEqual(sidecar_env["PORT"]["value"], "8082")
        self.assertEqual(sidecar_env["FCC_OPEN_BROWSER"]["value"], "0")
        self.assertEqual(sidecar_env["FCC_ENV_SOURCE"]["value"], "/run/secrets/fcc/fcc.env")
        self.assertEqual(sidecar_env["TMPDIR"]["value"], "/tmp")
        sidecar_mounts = {mount["name"]: mount for mount in sidecar["volumeMounts"]}
        self.assertEqual(sidecar_mounts["fcc-home"]["mountPath"], "/var/lib/harness-workbench/fcc-home")
        self.assertEqual(sidecar_mounts["tmp"]["mountPath"], "/tmp")
        self.assertEqual(sidecar_mounts["fcc-env"]["mountPath"], "/run/secrets/fcc")
        self.assertTrue(sidecar_mounts["fcc-env"]["readOnly"])
        for probe in ("readinessProbe", "livenessProbe"):
            command = " ".join(sidecar[probe]["exec"]["command"])
            self.assertIn("urllib.request.urlopen('http://127.0.0.1:8082/health'", command)
        volumes = {volume["name"]: volume for volume in pod["volumes"]}
        self.assertEqual(volumes["state"]["persistentVolumeClaim"]["claimName"], "harness-workbench-state")
        self.assertEqual(volumes["config"]["configMap"]["name"], "harness-workbench-config")
        self.assertIn("emptyDir", volumes["tmp"])
        self.assertIn("emptyDir", volumes["fcc-home"])
        self.assertEqual(volumes["fcc-env"]["secret"]["secretName"], "harness-workbench-fcc")
        self.assertEqual(volumes["fcc-env"]["secret"]["defaultMode"], 292)
        self.assertEqual(volumes["fcc-env"]["secret"]["items"], [{"key": "fcc.env", "path": "fcc.env"}])
        self.assertEqual(volumes["pr-repair-token"]["secret"]["secretName"], "harness-workbench-pr-repair")
        self.assertEqual(volumes["pr-repair-token"]["secret"]["defaultMode"], 288)
        self.assertIs(volumes["pr-repair-token"]["secret"]["optional"], True)
        self.assertEqual(volumes["pr-repair-token"]["secret"]["items"], [{"key": "token", "path": "token"}])
        projected = volumes["kube-api"]["projected"]
        self.assertEqual(projected["defaultMode"], 292)
        self.assertEqual(projected["sources"][0]["serviceAccountToken"], {
            "expirationSeconds": 3600, "path": "token"
        })
        self.assertEqual(projected["sources"][1]["configMap"], {
            "name": "kube-root-ca.crt", "items": [{"key": "ca.crt", "path": "ca.crt"}]
        })
        service = manifest("service.yaml")
        self.assertEqual(service["spec"]["type"], "ClusterIP")
        self.assertEqual(service["spec"]["ports"], [{"name": "http", "port": 80, "targetPort": "http"}])
        ingress = manifest("ingress.yaml")
        annotations = ingress["metadata"]["annotations"]
        self.assertEqual(annotations["cert-manager.io/cluster-issuer"], "letsencrypt-cloudflare")
        self.assertEqual(annotations["external-dns.alpha.kubernetes.io/hostname"], "workbench.2560801.xyz")
        self.assertEqual(annotations["external-dns.alpha.kubernetes.io/target"], "harness.nuc.2560801.xyz")
        self.assertEqual(annotations["k3s.2560801.xyz/dns-managed"], "true")
        self.assertEqual(annotations["traefik.ingress.kubernetes.io/router.entrypoints"], "websecure")
        self.assertEqual(annotations["traefik.ingress.kubernetes.io/router.tls"], "true")
        self.assertEqual(ingress["spec"]["ingressClassName"], "traefik-nuc")
        self.assertEqual(ingress["spec"]["tls"], [{"hosts": ["workbench.2560801.xyz"], "secretName": "harness-workbench-tls"}])
        rule = ingress["spec"]["rules"][0]
        self.assertEqual(rule["host"], "workbench.2560801.xyz")
        path = rule["http"]["paths"][0]
        self.assertEqual((path["path"], path["pathType"]), ("/", "Prefix"))
        self.assertEqual(path["backend"]["service"], {"name": "harness-workbench", "port": {"name": "http"}})
        rbac = manifest("ingress-rbac.yaml")
        self.assertEqual([item["kind"] for item in rbac["items"]], ["Role", "RoleBinding"])
        role, binding = rbac["items"]
        self.assertEqual(role["metadata"]["namespace"], "harness-workbench")
        self.assertEqual(binding["roleRef"]["name"], role["metadata"]["name"])
        self.assertEqual(binding["subjects"], [
            {"kind": "ServiceAccount", "name": "traefik-nuc", "namespace": "traefik-nuc"}
        ])
        reader = manifest("reader-rbac.yaml")
        self.assertEqual([item["kind"] for item in reader["items"]],
                         ["ServiceAccount", "Role", "RoleBinding"])
        service_account, reader_role, reader_binding = reader["items"]
        self.assertEqual(service_account["metadata"]["name"], "workbench-reader")
        self.assertIs(service_account["automountServiceAccountToken"], False)
        self.assertEqual(reader_role["metadata"]["namespace"], "harness-workbench")
        self.assertEqual(reader_binding["roleRef"]["name"], reader_role["metadata"]["name"])
        self.assertEqual(reader_binding["subjects"],
                         [{"kind": "ServiceAccount", "name": "workbench-reader", "namespace": "harness-workbench"}])
        allowed = set()
        for rule in reader_role["rules"]:
            self.assertEqual(set(rule["verbs"]), {"get", "list", "watch"})
            self.assertNotIn("secrets", rule["resources"])
            self.assertNotIn("pods/exec", rule["resources"])
            allowed.update(rule["resources"])
        for resource in ("pods", "pods/log", "deployments", "replicasets", "services", "configmaps",
                         "persistentvolumeclaims", "events", "jobs", "cronjobs", "ingresses"):
            self.assertIn(resource, allowed)
        egress = manifest("traefik-nuc-egress.yaml")
        self.assertEqual((egress["kind"], egress["metadata"]["namespace"]), ("NetworkPolicy", "traefik-nuc"))
        self.assertEqual(egress["spec"]["podSelector"]["matchLabels"], {"app.kubernetes.io/name": "traefik-nuc"})
        self.assertEqual(egress["spec"]["policyTypes"], ["Egress"])
        rule = egress["spec"]["egress"][0]
        self.assertEqual(rule["ports"], [{"protocol": "TCP", "port": 18787}])
        peer = rule["to"][0]
        self.assertEqual(peer["namespaceSelector"]["matchLabels"], {"kubernetes.io/metadata.name": "harness-workbench"})
        self.assertEqual(peer["podSelector"]["matchLabels"], {"app.kubernetes.io/name": "harness-workbench"})
        kustomization = manifest("kustomization.yaml")
        self.assertEqual(set(kustomization["resources"]),
                         {"deployment.yaml", "ingress-rbac.yaml", "ingress.yaml", "namespace.yaml",
                          "reader-rbac.yaml", "service.yaml", "state.yaml"})
        self.assertEqual(kustomization["configMapGenerator"][0]["files"],
                         ["config.json=config.example.json", "AGENTS.md=workspace-AGENTS.md",
                          "prepare-claude.py=prepare-claude.py"])
        self.assertTrue((DEPLOYMENTS / "workspace-AGENTS.md").is_file())
        self.assertIs(kustomization["generatorOptions"]["disableNameSuffixHash"], True)

    def test_example_config_is_fcc_and_valid_public_origin(self):
        example = json.loads((DEPLOYMENTS / "config.example.json").read_text())
        self.assertEqual(example["backend"], "fcc")
        self.assertEqual(validate_public_origin(example["public_origin"]), "https://workbench.2560801.xyz")
        self.assertNotIn("OAUTH_TOKEN", json.dumps(example))
        with tempfile.TemporaryDirectory() as directory:
            example["projects"]["workspace"]["path"] = directory
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(example))
            config = read_config(path)
            self.assertEqual(set(config["providers"]), {"fcc", "fcc-planner"})
            self.assertEqual(config["pr_repair"], {
                "url": "http://harness-pr-repair.harness-pr-repair.svc.cluster.local:8080",
                "token_file": "/run/secrets/pr-repair/token"})
            worker = config["providers"]["fcc"]
            planner = config["providers"]["fcc-planner"]
            self.assertEqual(worker["role"], "worker")
            self.assertEqual(planner["role"], "planner")
            for provider in (worker, planner):
                self.assertEqual(provider["cost_class"], "free")
                self.assertEqual(provider["prompt_style"], "arg")
                self.assertEqual(provider["argv"][0], FCC_CLAUDE)
                self.assertIn("--print", provider["argv"])
                self.assertEqual(provider["model"], "open_router/openrouter/free")
                self.assertEqual(provider["required_executable"], "fcc-claude")
            self.assertIn("acceptEdits", worker["argv"])
            self.assertIn("Read,Write,Edit,Bash", worker["argv"])
            self.assertIn("plan", planner["argv"])
            self.assertIn("Read", planner["argv"])
            self.assertEqual(config["commands"]["shell"]["argv"], ["/bin/bash"])
            self.assertEqual(config["commands"]["fcc"], {
                "name": "Free Claude",
                "argv": [
                    "/bin/sh", "-c",
                    "umask 077; mkdir -p $HOME/.claude/run; chmod 700 $HOME/.claude/run; "
                    "exec /opt/runtime/bin/fcc-claude --model sonnet "
                    "--messaging-socket-path $HOME/.claude/run/m$$.sock",
                ],
            })


class WorkbenchPrepareClaudeTests(unittest.TestCase):
    def test_prepare_claude_links_skills_and_copies_agents_idempotently(self):
        script = DEPLOYMENTS / "prepare-claude.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            home.mkdir(mode=0o700)
            workspace = root / "workspace"
            workspace.mkdir(mode=0o700)
            skills = root / "skills"
            skills.mkdir(mode=0o700)
            for name in ("code-review", "web-research"):
                skill = skills / name
                skill.mkdir()
                (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\nbody\n")
            (skills / "not-a-skill").mkdir()
            agents = root / "AGENTS.md"
            agents.write_text("# Agents\n")
            args = [sys.executable, str(script), str(home), str(workspace), str(skills), str(agents)]
            for _ in range(2):
                result = subprocess.run(args, check=True, capture_output=True, text=True)
                self.assertEqual(json.loads(result.stdout)["skills"], 2)
            links = home / ".claude" / "skills"
            self.assertEqual(sorted(path.name for path in links.iterdir()), ["code-review", "web-research"])
            for name in ("code-review", "web-research"):
                self.assertTrue((links / name).is_symlink())
                self.assertEqual((links / name).resolve(), (skills / name).resolve())
            self.assertEqual((workspace / "AGENTS.md").read_text(), "# Agents\n")
            self.assertEqual(stat.S_IMODE((workspace / "AGENTS.md").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((home / ".claude").stat().st_mode), 0o700)
            config = json.loads((home / ".claude.json").read_text())
            self.assertTrue(config["hasCompletedOnboarding"])
            self.assertEqual(config["lastOnboardingVersion"], "2.1.346")
            self.assertTrue(config["projects"]["/var/lib/harness-workbench/workspace"]["hasTrustDialogAccepted"])
            self.assertEqual(stat.S_IMODE((home / ".claude.json").stat().st_mode), 0o600)


class WorkbenchPrepareStateTests(unittest.TestCase):
    def test_prepare_state_creates_private_children_idempotently(self):
        with tempfile.TemporaryDirectory() as directory:
            for _ in range(2):
                result = subprocess.run(
                    [sys.executable, str(DEPLOYMENTS / "prepare-state.py"), "--root", directory],
                    check=True, capture_output=True, text=True)
                self.assertEqual(json.loads(result.stdout)["prepared"],
                                 ["state", "workspace", "coordinator", "home", "runs", "models", "runtime"])
            for name in ("state", "workspace", "coordinator", "home", "runs", "models", "runtime"):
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


class WorkbenchStartScriptTests(unittest.TestCase):
    def test_start_script_copies_fcc_env_privately_and_execs_target(self):
        start = CONTAINERS / "start.py"
        self.assertTrue(start.is_file())
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir(mode=0o700)
            source = Path(directory) / "fcc.env"
            source.write_text("FCC_CONFIG_SCHEMA=2\nMODEL=open_router/openrouter/free\n")
            env = dict(os.environ, HOME=str(home), FCC_ENV_SOURCE=str(source), TMPDIR=directory)
            result = subprocess.run(
                [sys.executable, str(start), "--", sys.executable, "-c",
                 "import os; print(open(os.path.expanduser('~/.fcc/.env')).read(), end='')"],
                env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, source.read_text())
            target = home / ".fcc" / ".env"
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)

    def test_start_script_follows_symlinked_secret_source(self):
        start = CONTAINERS / "start.py"
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir(mode=0o700)
            real = Path(directory) / "real.env"
            real.write_text("FCC_CONFIG_SCHEMA=2\nMODEL=open_router/openrouter/free\n")
            link = Path(directory) / "fcc.env"
            link.symlink_to(real)
            env = dict(os.environ, HOME=str(home), FCC_ENV_SOURCE=str(link), TMPDIR=directory)
            result = subprocess.run(
                [sys.executable, str(start), "--", sys.executable, "-c",
                 "import os; print(open(os.path.expanduser('~/.fcc/.env')).read(), end='')"],
                env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, real.read_text())
            self.assertEqual(stat.S_IMODE((home / ".fcc" / ".env").stat().st_mode), 0o600)

    def test_start_script_writes_private_kubeconfig_from_projected_token(self):
        start = CONTAINERS / "start.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            home.mkdir(mode=0o700)
            fcc = root / "fcc.env"
            fcc.write_text("FCC_CONFIG_SCHEMA=2\nMODEL=open_router/openrouter/free\n")
            api = root / "kube"
            api.mkdir(mode=0o700)
            (api / "token").write_text("projected-token-value\n")
            (api / "ca.crt").write_text("-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----\n")
            env = dict(os.environ, HOME=str(home), FCC_ENV_SOURCE=str(fcc), TMPDIR=directory,
                       KUBE_API_DIR=str(api), KUBE_API_SERVER="https://kubernetes.default.svc",
                       KUBE_NAMESPACE="harness-workbench")
            result = subprocess.run(
                [sys.executable, str(start), "--", sys.executable, "-c", "print('ok')"],
                env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "ok")
            kube_dir = home / ".kube"
            config = kube_dir / "config"
            self.assertEqual(stat.S_IMODE(kube_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
            text = config.read_text()
            self.assertIn("certificate-authority: " + json.dumps(str(api / "ca.crt")), text)
            self.assertIn("tokenFile: " + json.dumps(str(api / "token")), text)
            self.assertIn("server: " + json.dumps("https://kubernetes.default.svc"), text)
            self.assertIn("namespace: harness-workbench", text)
            self.assertNotIn("projected-token-value", text)

    def test_start_script_fails_when_projected_kube_files_are_missing(self):
        start = CONTAINERS / "start.py"
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir(mode=0o700)
            source = Path(directory) / "fcc.env"
            source.write_text("FCC_CONFIG_SCHEMA=2\n")
            env = dict(os.environ, HOME=str(home), FCC_ENV_SOURCE=str(source), TMPDIR=directory,
                       KUBE_API_DIR=str(Path(directory) / "missing-kube"))
            result = subprocess.run(
                [sys.executable, str(start), "--", sys.executable, "-c", "print('unexpected')"],
                env=env, capture_output=True, text=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("unexpected", result.stdout)

    def test_start_script_fails_when_required_fcc_env_is_missing(self):
        start = CONTAINERS / "start.py"
        self.assertTrue(start.is_file())
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir(mode=0o700)
            env = dict(os.environ, HOME=str(home), TMPDIR=directory,
                       FCC_ENV_SOURCE=str(Path(directory) / "missing.env"))
            result = subprocess.run(
                [sys.executable, str(start), "--", sys.executable, "-c", "print('unexpected')"],
                env=env, capture_output=True, text=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("unexpected", result.stdout)


if __name__ == "__main__":
    unittest.main()
