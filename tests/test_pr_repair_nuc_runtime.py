"""Source-derived NUC admission constraints and actual controller lifecycle."""
import base64
import contextlib
import copy
import hashlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


r = load("nuc_renderer", ROOT / "deployments/pr-repair/render_nuc_runtime.py")
cli = load("nuc_cli", ROOT / "bin/github-pr-repair")
k = cli.sys.modules["pr_repair_kubernetes"]
IMAGE = "ghcr.io/4alvit/harness-pr-repair@sha256:" + "1" * 64


def config(nuc=True):
    result = {"namespace": r.NAMESPACE, "worker_image": IMAGE,
              "proxy_credentials_secret": "harness-pr-repair-provider", "broker_url": "http://harness-pr-repair:8080",
              "worker_image_pull_secrets": ["harness-pr-repair-registry"],
              "worker_runtime_class": r.RUNTIME if nuc else "victron-reserve",
              "worker_node_selector": {"kubernetes.io/hostname": "nuc" if nuc else "mp", "kubernetes.io/arch": "amd64"}}
    if nuc:
        result["worker_serial_domain"] = "nuc-kvm"
    return result


def job(conf=None):
    return k.job_manifest({"task_id": r.TASK, "timeout_seconds": 300}, r.TOKEN, conf or config())


class SerialDomainTests(unittest.TestCase):
    def test_shared_policy_only_changes_the_annotation_guard(self):
        default = r.render(IMAGE)
        self.assertEqual(default, r.render(IMAGE, worker_serial_domain="nuc-kvm"))
        self.assertEqual(hashlib.sha256(r.canonical(default).encode()).hexdigest(),
                         "aa6afbe8473b26d4ce3d6758e9b12dc26dca7ef23510af092ca80f59e3800192")
        validation = default["items"][0]["spec"]["validations"][1]
        self.assertTrue(validation["expression"].startswith(r.pod_annotation_expression() + " && "))
        legacy = "(!has(object.metadata.annotations) || size(object.metadata.annotations) == 0)"
        validation["expression"] = legacy + validation["expression"].removeprefix(r.pod_annotation_expression())
        self.assertEqual(hashlib.sha256(r.canonical(default).encode()).hexdigest(),
                         "ddf29ef7cdafa67cea504334fbc881c4167898f4136efe4790fd8819f35cea4b")

    def test_canonical_cli_accepts_only_the_two_exact_domains(self):
        for domain in ("nuc-kvm", "harness-pr-repair-nuc"):
            out = io.StringIO()
            with mock.patch.object(r.sys, "argv", ["render", "--image", IMAGE, "--source", r.SOURCE,
                                                   "--worker-serial-domain", domain]), contextlib.redirect_stdout(out):
                r.main()
            self.assertEqual(json.loads(out.getvalue()), r.render(IMAGE, worker_serial_domain=domain))
        with mock.patch.object(r.sys, "argv", ["render", "--image", IMAGE, "--source", r.SOURCE,
                                               "--worker-serial-domain", "other"]), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                r.main()
            self.assertEqual(error.exception.code, 2)
        for domain in (None, True, "", "other", "harness-pr-repair-nuc-other", [], {}):
            for operation in (lambda: r.render(IMAGE, worker_serial_domain=domain),
                              lambda: r.templates(IMAGE, worker_serial_domain=domain),
                              lambda: r.accepts({}, IMAGE, worker_serial_domain=domain)):
                with self.subTest(domain=domain), self.assertRaises(ValueError):
                    operation()

    def test_default_mp_manifest_only_adds_node_active_deadline_to_bc68_baseline(self):
        plan = job(config(False))
        self.assertEqual(plan["spec"]["template"]["spec"].pop("activeDeadlineSeconds"), 420)
        self.assertEqual(hashlib.sha256(k.canonical(plan)).hexdigest(), "cf702457b27ba53ac9af24ee9dd8bd256628106b67c5d33e77db4d3661d70bd3")

    def test_nuc_has_same_cross_namespace_domain_as_arc(self):
        plan = job()
        self.assertEqual(plan["metadata"]["labels"][r.SERIAL_LABEL], "nuc-kvm")
        self.assertEqual(plan["spec"]["template"]["metadata"]["labels"][r.SERIAL_LABEL], "nuc-kvm")
        self.assertEqual(plan["spec"]["template"]["spec"]["affinity"], r.SERIAL_AFFINITY)
        self.assertEqual(plan["spec"]["activeDeadlineSeconds"], 420)

    def test_dedicated_domain_changes_only_both_labels_and_own_selector(self):
        legacy = job()
        dedicated = job(dict(config(), worker_serial_domain="harness-pr-repair-nuc"))
        expected = json.loads(json.dumps(legacy))  # Separate the two label dictionaries.
        expected["metadata"]["labels"][r.SERIAL_LABEL] = "harness-pr-repair-nuc"
        expected["spec"]["template"]["metadata"]["labels"][r.SERIAL_LABEL] = "harness-pr-repair-nuc"
        term = expected["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
        term["labelSelector"]["matchLabels"][r.SERIAL_LABEL] = "harness-pr-repair-nuc"
        self.assertEqual(dedicated, expected)
        k.KubernetesDispatch._check_job(copy.deepcopy(dedicated), dedicated)
        # Existing submissions and the qualified legacy VAP cannot adopt a new lane.
        with self.assertRaises(ValueError):
            k.KubernetesDispatch._check_job(dedicated, legacy)
        with self.assertRaises(ValueError):
            k.KubernetesDispatch._check_job(legacy, dedicated)
        self.assertFalse(r.accepts(dedicated["spec"]["template"], IMAGE))

    def test_both_domains_retain_exact_nuc_placement_guards(self):
        for domain in ("nuc-kvm", "harness-pr-repair-nuc"):
            for key, value in [("namespace", "other"),
                               ("worker_runtime_class", "victron-reserve"),
                               ("worker_runtime_class", "other"),
                               ("worker_node_selector", {"kubernetes.io/hostname": "mp", "kubernetes.io/arch": "amd64"}),
                               ("worker_node_selector", {"kubernetes.io/hostname": "nuc", "kubernetes.io/arch": "arm64"}),
                               ("worker_node_selector", {"kubernetes.io/hostname": "nuc"}),
                               ("worker_node_selector", {"kubernetes.io/hostname": "nuc", "kubernetes.io/arch": "amd64", "extra": "value"})]:
                conf = dict(config(), worker_serial_domain=domain); conf[key] = value
                with self.subTest(domain=domain, key=key, value=value), self.assertRaises(ValueError):
                    job(conf)
        for domain in ("harness-pr-repair-nuc-other", "nuc-kvm-other", True, [], {}):
            with self.subTest(domain=domain), self.assertRaises(ValueError):
                job(dict(config(), worker_serial_domain=domain))

    def test_actual_cli_accepts_dedicated_domain_without_changing_runtime(self):
        outer = json.loads((ROOT / "deployments/pr-repair/config.example.json").read_text())
        outer["runtime"] = dict(config(), worker_serial_domain="harness-pr-repair-nuc")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"; path.write_text(json.dumps(outer))
            actual = cli.configuration(path)[1]
        self.assertEqual(actual["worker_serial_domain"], "harness-pr-repair-nuc")
        self.assertEqual(actual["worker_runtime_class"], r.RUNTIME)
        self.assertEqual(actual["worker_node_selector"], config()["worker_node_selector"])

    def test_direct_generator_rejects_missing_unknown_or_misplaced_domain(self):
        for key, value in [("worker_serial_domain", None), ("worker_serial_domain", "other"), ("worker_serial_domain", ""),
                           ("worker_runtime_class", "victron-reserve"), ("namespace", "other"),
                           ("worker_node_selector", {"kubernetes.io/hostname": "nuc"}),
                           ("worker_node_selector", {"kubernetes.io/hostname": "mp", "kubernetes.io/arch": "amd64"})]:
            conf = config(); conf[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                job(conf)
        conf = config(); del conf["worker_serial_domain"]
        with self.assertRaises(ValueError): job(conf)

    def test_domain_not_allowed_on_legacy_runtime_even_null(self):
        conf = config(False); conf["worker_serial_domain"] = None
        with self.assertRaises(ValueError): job(conf)

    def test_actual_cli_accepts_mode_and_rejects_incomplete_pair(self):
        outer = json.loads((ROOT / "deployments/pr-repair/config.example.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            outer["runtime"] = config(); path.write_text(json.dumps(outer))
            self.assertEqual(cli.configuration(path)[1]["worker_serial_domain"], "nuc-kvm")
            del outer["runtime"]["worker_serial_domain"]; path.write_text(json.dumps(outer))
            with self.assertRaises(ValueError): cli.configuration(path)

    def test_lifecycle_accepts_exact_shape_and_unrelated_controller_labels(self):
        plan = job(); current = copy.deepcopy(plan)
        current["spec"]["template"]["metadata"]["labels"]["batch.kubernetes.io/job-name"] = plan["metadata"]["name"]
        k.KubernetesDispatch._check_job(current, plan)

    def test_lifecycle_rejects_both_label_losses_and_affinity_changes(self):
        plan = job()
        for site in ("job", "pod", "affinity", "namespace-scope", "topology"):
            current = json.loads(json.dumps(plan))  # API round trip breaks shared label aliases.
            if site == "job": del current["metadata"]["labels"][r.SERIAL_LABEL]
            elif site == "pod": del current["spec"]["template"]["metadata"]["labels"][r.SERIAL_LABEL]
            elif site == "affinity": del current["spec"]["template"]["spec"]["affinity"]
            else:
                term = current["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
                if site == "namespace-scope": del term["namespaceSelector"]
                else: term["topologyKey"] = "zone"
            with self.subTest(site=site), self.assertRaises(ValueError): k.KubernetesDispatch._check_job(current, plan)

    def test_actual_submit_and_status_refuse_mutated_serialization(self):
        task = {"schema_version": 1, "task_id": r.TASK, "repository": "owner/repo", "base_sha": "b" * 40, "timeout_seconds": 300}
        def download(repository, sha, output):
            output.write_bytes(b"fixture-only-archive")
            return {"sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
        with tempfile.TemporaryDirectory() as tmp:
            kube = mock.Mock(); saved = {}
            def request(endpoint, method="GET", body=None):
                if method == "POST":
                    saved["job"] = json.loads(json.dumps(body))
                    saved["job"]["metadata"]["uid"] = "owned-uid"
                return json.loads(json.dumps(saved["job"]))
            kube.request.side_effect = request
            dispatch = k.KubernetesDispatch(tmp, config(), kube=kube, downloader=download)
            self.assertEqual(dispatch.submit(task), r.TASK)
            self.assertEqual(kube.request.call_count, 1)
            self.assertEqual(kube.request.call_args.kwargs["method"], "POST")
            saved["job"]["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
            k.atomic_json(dispatch.directory(r.TASK) / "result.json", {"status": "completed"})
            del saved["job"]["spec"]["template"]["spec"]["affinity"]
            with self.assertRaisesRegex(ValueError, "serialization changed"): dispatch.status(r.TASK)
            self.assertEqual(kube.request.call_count, 2)
            with self.assertRaisesRegex(ValueError, "serialization changed"): dispatch.submit(task)
            self.assertEqual(kube.request.call_count, 3)
            self.assertEqual(sum(c.kwargs.get("method") == "POST" for c in kube.request.call_args_list), 1)

    def test_actual_create_readback_mutation_stays_uncertain(self):
        task = {"schema_version": 1, "task_id": r.TASK, "repository": "owner/repo", "base_sha": "b" * 40, "timeout_seconds": 300}
        def download(repository, sha, output):
            output.write_bytes(b"fixture")
            return {"sha256": "b" * 64}
        with tempfile.TemporaryDirectory() as tmp:
            kube = mock.Mock()
            def request(endpoint, method, body):
                current = json.loads(json.dumps(body)); current["metadata"]["uid"] = "owned-uid"
                del current["metadata"]["labels"][r.SERIAL_LABEL]
                return current
            kube.request.side_effect = request
            dispatch = k.KubernetesDispatch(tmp, config(), kube=kube, downloader=download)
            with self.assertRaisesRegex(ValueError, "serialization changed"): dispatch.submit(task)
            self.assertEqual(k.read_json(dispatch.directory(r.TASK) / "submission.json")["state"], "uncertain")
            self.assertEqual(kube.request.call_count, 1)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.pod = r.templates(IMAGE)[0]

    def reject(self, mutate):
        pod = copy.deepcopy(self.pod); mutate(pod)
        self.assertFalse(r.accepts(pod, IMAGE))

    def test_actual_source_derived_production_positive(self):
        self.assertTrue(r.accepts(self.pod, IMAGE))
        r.render(IMAGE)

    def test_production_deadline_admits_policy_bounds_pilot_and_fleet_without_queue_time(self):
        for timeout in (30, 300, 600, 1800, 3600):
            for queue in (0, 3600):
                conf = config(); conf["worker_queue_timeout_seconds"] = queue
                plan = k.job_manifest({"task_id": r.TASK, "timeout_seconds": timeout}, r.TOKEN, conf)
                pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {
                    "namespace": r.NAMESPACE, **plan["spec"]["template"]["metadata"]},
                    "spec": plan["spec"]["template"]["spec"]}
                with self.subTest(timeout=timeout, queue=queue):
                    self.assertEqual(pod["spec"]["activeDeadlineSeconds"], timeout + 120)
                    self.assertEqual(plan["spec"]["activeDeadlineSeconds"], queue + timeout + 120)
                    self.assertTrue(r.accepts(pod, IMAGE))

    def test_production_deadline_rejects_missing_invalid_and_oversized_values(self):
        self.reject(lambda p: p["spec"].pop("activeDeadlineSeconds"))
        for value in (None, False, True, "720", 720.0, -1, 0, 149, 3721, 7320):
            with self.subTest(value=value):
                self.reject(lambda p, value=value: p["spec"].update(activeDeadlineSeconds=value))

    def test_production_cel_requires_bounded_deadline_with_unchanged_shape_constraints(self):
        path = ("spec", "activeDeadlineSeconds")
        rules = r.profiles(IMAGE, None)[0]
        self.assertEqual([rule for rule in rules if rule[0] == path], [(path, "integer_range", (150, 3720))])
        expression = r.rule_cel((path, "integer_range", (150, 3720)))
        self.assertEqual(expression, "has(object.spec.activeDeadlineSeconds) && object.spec.activeDeadlineSeconds >= 150 && object.spec.activeDeadlineSeconds <= 3720")
        self.assertIn("(" + expression + ")", r.render(IMAGE)["items"][0]["spec"]["validations"][-1]["expression"])
        without_deadline = [rule for rule in rules if rule[0] != path]
        expected = r.shape_rules(self.pod["spec"])
        expected = [(p, "task", None) if p == ("spec", "containers", 0, "args", 3) else
                    (p, "pattern", "^[A-Za-z0-9_-]{32,256}$") if p == ("spec", "containers", 0, "env", 3, "value") else (p, op, v)
                    for p, op, v in expected if p != path]
        expected.append((("metadata", "labels", "harness-qualification"), "absent", None))
        self.assertEqual(without_deadline, expected)

    def test_dynamic_task_token_are_coupled_and_bounded(self):
        pod = copy.deepcopy(self.pod); pod["metadata"]["labels"]["task-id"] = "b" * 32
        pod["spec"]["containers"][0]["args"][3] = "b" * 32
        pod["spec"]["containers"][0]["env"][-1]["value"] = "C" * 64
        self.assertTrue(r.accepts(pod, IMAGE))
        pod["spec"]["containers"][0]["args"][3] = "c" * 32
        self.assertFalse(r.accepts(pod, IMAGE))
        for token in ("", "A" * 257, "$(command)"):
            self.reject(lambda p: p["spec"]["containers"][0]["env"][-1].update(value=token))

    def test_namespace_runtime_identity_and_old_object_match(self):
        self.reject(lambda p: p["metadata"].update(namespace="other"))
        self.reject(lambda p: p["spec"].pop("runtimeClassName"))
        self.reject(lambda p: p["metadata"]["labels"].pop("app.kubernetes.io/name"))
        guard = r.render(IMAGE)["items"][0]
        match = guard["spec"]["matchConditions"][0]["expression"]
        self.assertIn("oldObject != null", match)
        self.assertIn("oldObject.spec.runtimeClassName", match)
        self.assertIn("oldObject.metadata.labels", match)
        self.assertIn("object.metadata.labels", match)
        self.assertEqual(guard["spec"]["failurePolicy"], "Fail")
        self.assertEqual(r.render(IMAGE)["items"][1]["spec"]["validationActions"], ["Deny"])

    def test_missing_empty_or_wrong_identity_labels_are_rejected(self):
        self.reject(lambda p: p["metadata"].pop("labels"))
        self.reject(lambda p: p["metadata"].update(labels={}))
        for key in ("app.kubernetes.io/name", "task-id", r.SERIAL_LABEL):
            with self.subTest(key=key):
                self.reject(lambda p, key=key: p["metadata"]["labels"].pop(key))
                self.reject(lambda p, key=key: p["metadata"]["labels"].update({key: ""}))
                self.reject(lambda p, key=key: p["metadata"]["labels"].update({key: "foreign"}))

    def test_independent_cel_validations_guard_metadata_maps_and_keys(self):
        validations = r.render(IMAGE)["items"][0]["spec"]["validations"]
        identity, overrides, _, shape = [v["expression"] for v in validations]
        self.assertIn("has(object.metadata.labels) && 'app.kubernetes.io/name' in object.metadata.labels && 'task-id' in object.metadata.labels && object.metadata.labels['app.kubernetes.io/name']", identity)
        self.assertIn("has(object.metadata.labels) && 'private-runners.github.io/serial-domain' in object.metadata.labels && object.metadata.labels['private-runners.github.io/serial-domain']", overrides)
        self.assertTrue(shape.startswith("has(object.metadata.labels) && ("))
        task_rule = r.rule_cel((("spec", "containers", 0, "args", 3), "task", None))
        self.assertTrue(task_rule.startswith("has(object.metadata.labels) && 'task-id' in object.metadata.labels && "))
        self.assertTrue(task_rule.endswith("object.spec.containers[0].args[3] == object.metadata.labels['task-id']"))

    def test_extra_container_init_or_ephemeral_is_rejected(self):
        self.reject(lambda p: p["spec"]["containers"].append(copy.deepcopy(p["spec"]["containers"][0])))
        self.reject(lambda p: p["spec"]["initContainers"].append(copy.deepcopy(p["spec"]["initContainers"][0])))
        self.reject(lambda p: p["spec"].update(ephemeralContainers=[{"name": "debug"}]))

    def test_every_container_command_and_proxy_probe_are_fixed(self):
        for field, index in (("containers", 0), ("initContainers", 0), ("initContainers", 1)):
            self.reject(lambda p, f=field, i=index: p["spec"][f][i].update(command=["sh", "-c", "echo escaped"]))
        self.reject(lambda p: p["spec"]["initContainers"][1]["startupProbe"]["exec"].update(command=["sh"]))

    def test_foreign_args_environment_and_credential_mounts_rejected(self):
        self.reject(lambda p: p["spec"]["containers"][0]["args"].__setitem__(1, "http://evil"))
        self.reject(lambda p: p["spec"]["containers"][0].update(envFrom=[{"secretRef": {"name": "harness-pr-repair-provider"}}]))
        self.reject(lambda p: p["spec"]["initContainers"][1]["envFrom"][0]["secretRef"].update(name="publisher"))
        self.reject(lambda p: p["spec"]["initContainers"][1]["env"].append({"name": "BASH_ENV", "value": "/tmp/a"}))
        self.reject(lambda p: p["spec"]["containers"][0]["volumeMounts"][3].update(subPath="proxy-home"))

    def test_security_host_access_and_runtime_annotations_rejected(self):
        for key in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace", "automountServiceAccountToken"):
            self.reject(lambda p, key=key: p["spec"].update({key: True}))
        for key, value in (("runAsUser", 0), ("runAsGroup", 0), ("runAsNonRoot", False)):
            self.reject(lambda p, key=key, value=value: p["spec"]["securityContext"].update({key: value}))
        self.reject(lambda p: p["metadata"].update(annotations={"dev.gvisor.spec.mount.overlay": "false"}))
        self.reject(lambda p: p["spec"]["containers"][0]["securityContext"].update(privileged=True))
        self.reject(lambda p: p["spec"]["containers"][0]["securityContext"]["capabilities"].update(add=["SYS_ADMIN"]))
        self.reject(lambda p: p["spec"]["containers"][0]["securityContext"].update(readOnlyRootFilesystem=False))

    def test_nuc_capacity_seal_lifecycle(self):
        old = copy.deepcopy(self.pod)
        old["metadata"]["uid"] = "c51b0cfb-f7df-44c7-b71f-e550723caf4d"
        sealed = copy.deepcopy(old)
        seal = {r.CAPACITY_SEAL: old["metadata"]["uid"]}
        sealed["metadata"]["annotations"] = seal
        worker = "system:node:nuc"

        def allows(before, after, actor=worker, subresource="", operation="UPDATE"):
            return r.accepts(after, IMAGE, operation=operation, old_pod=before,
                             username=actor, subresource=subresource)

        self.assertTrue(allows(None, old, operation="CREATE"))
        self.assertTrue(allows(old, old, subresource="status"))
        for actor in (r.CAPACITY_CONTROLLER, worker):
            self.assertFalse(allows(None, sealed, actor, operation="CREATE"))
        self.assertTrue(allows(old, sealed, r.CAPACITY_CONTROLLER))
        self.assertFalse(allows(old, sealed, r.CAPACITY_CONTROLLER + "-other"))
        for subresource in ("status", "ephemeralcontainers"):
            self.assertFalse(allows(old, sealed, r.CAPACITY_CONTROLLER, subresource))
        status = copy.deepcopy(sealed)
        status["status"] = {"phase": "Running"}
        for subresource in ("", "status", "ephemeralcontainers"):
            self.assertTrue(allows(sealed, status, subresource=subresource))

        for annotations in ({}, {r.CAPACITY_SEAL: "wrong"}, {**seal, "runtime/override": "1"}):
            altered = copy.deepcopy(sealed)
            altered["metadata"]["annotations"] = annotations
            for actor in (r.CAPACITY_CONTROLLER, worker):
                self.assertFalse(allows(sealed, altered, actor))
        changed = copy.deepcopy(sealed)
        changed["metadata"]["uid"] = "different-pod"
        changed["metadata"]["annotations"] = {r.CAPACITY_SEAL: "different-pod"}
        self.assertFalse(allows(old, changed, r.CAPACITY_CONTROLLER))
        for mutate in (lambda p: p["spec"].update(activeDeadlineSeconds=999),
                       lambda p: p["metadata"]["labels"].update({"job-name": "different"})):
            changed = copy.deepcopy(sealed)
            mutate(changed)
            self.assertFalse(allows(old, changed, r.CAPACITY_CONTROLLER))

    def test_execution_hooks_and_extra_probes_rejected(self):
        for key in ("lifecycle", "livenessProbe", "readinessProbe"):
            self.reject(lambda p, key=key: p["spec"]["initContainers"][1].update({key: {"exec": {"command": ["sh"]}}}))
        self.reject(lambda p: p["spec"]["containers"][0].update(workingDir="/tmp"))

    def test_exact_resources_and_bounded_workspace(self):
        self.reject(lambda p: p["spec"]["containers"][0]["resources"]["limits"].update(cpu="3"))
        self.reject(lambda p: p["spec"]["initContainers"][1]["resources"]["requests"].update(memory="1Mi"))
        self.reject(lambda p: p["spec"]["volumes"][0]["emptyDir"].update(sizeLimit="6Gi"))
        self.reject(lambda p: p["spec"]["volumes"][0].update(hostPath={"path": "/"}))
        self.reject(lambda p: p["spec"]["volumes"].append({"name": "s", "secret": {"secretName": "publisher"}}))

    def test_serialization_placement_and_scheduler_bypass_rejected(self):
        self.reject(lambda p: p["metadata"]["labels"].pop(r.SERIAL_LABEL))
        self.reject(lambda p: p["spec"].pop("affinity"))
        self.reject(lambda p: p["spec"]["nodeSelector"].update({"kubernetes.io/hostname": "mp"}))
        self.reject(lambda p: p["spec"].update(nodeName="nuc"))
        pod = copy.deepcopy(self.pod); pod["spec"]["nodeName"] = "nuc"
        self.assertTrue(r.accepts(pod, IMAGE, operation="UPDATE"))

    def test_required_empty_namespace_selector_is_not_optional(self):
        path = ("spec", "affinity", "podAntiAffinity", "requiredDuringSchedulingIgnoredDuringExecution", 0)
        self.assertEqual(r.lookup(self.pod, path)["namespaceSelector"], {})
        self.assertTrue(r.accepts(self.pod, IMAGE))
        self.reject(lambda p: r.lookup(p, path).pop("namespaceSelector"))
        for value in (None, [], False, ""):
            with self.subTest(value=value):
                self.reject(lambda p, value=value: r.lookup(p, path).update(namespaceSelector=value))

    def test_required_typed_parent_presence_precedes_child_rules(self):
        rules = r.shape_rules(r.SERIAL_AFFINITY, ("spec", "affinity"), "affinity")
        for path in (("spec", "affinity"), ("spec", "affinity", "podAntiAffinity"),
                     ("spec", "affinity", "podAntiAffinity", "requiredDuringSchedulingIgnoredDuringExecution", 0, "labelSelector"),
                     ("spec", "affinity", "podAntiAffinity", "requiredDuringSchedulingIgnoredDuringExecution", 0, "namespaceSelector")):
            with self.subTest(path=path):
                rule = (path, "object", None)
                self.assertIn(rule, rules)
                self.assertEqual(r.rule_cel(rule), "has(" + r.cel_path(path) + ")")
                self.assertLess(rules.index(rule), min(i for i, (p, _, _) in enumerate(rules)
                                                      if len(p) > len(path) and p[:len(path)] == path))
        expression = r.render(IMAGE)["items"][0]["spec"]["validations"][-1]["expression"]
        self.assertIn("(has(object.spec.affinity.podAntiAffinity.requiredDuringSchedulingIgnoredDuringExecution[0].namespaceSelector))", expression)

    def test_all_required_typed_objects_reject_missing_or_nonobject(self):
        rules = r.profiles(IMAGE, None)[0]
        # The API rejects an invalid root spec before policy evaluation; the
        # offline admission wrapper assumes that API-level shape already holds.
        self.assertFalse(r.rule_passes((("spec",), "object", None), {"spec": None}))
        objects = [path for path, op, _ in rules if op == "object" and len(path) > 1]
        self.assertGreater(len(objects), 10)
        for path in objects:
            pod = copy.deepcopy(self.pod)
            parent = r.lookup(pod, path[:-1])
            with self.subTest(path=path):
                parent[path[-1]] = None
                self.assertFalse(r.accepts(pod, IMAGE))
                if isinstance(path[-1], str):
                    del parent[path[-1]]
                    self.assertFalse(r.accepts(pod, IMAGE))

    def test_list_element_object_presence_uses_no_invalid_has_index(self):
        path = ("spec", "containers", 0)
        self.assertIn((path, "object", None), r.profiles(IMAGE, None)[0])
        self.assertEqual(r.rule_cel((path, "object", None)), "true")
        self.assertTrue(r.rule_passes((path, "object", None), self.pod))
        pod = copy.deepcopy(self.pod); pod["spec"]["containers"][0] = None
        self.assertFalse(r.rule_passes((path, "object", None), pod))

    def test_api_defaults_allowed_but_expanded_tolerations_rejected(self):
        pod = copy.deepcopy(self.pod)
        pod["spec"].update(r.DEFAULTS["pod"]); pod["spec"].pop("nodeName")
        pod["spec"]["tolerations"] = [{"key": "node.kubernetes.io/" + key, "operator": "Exists", "effect": "NoExecute", "tolerationSeconds": 300} for key in ("not-ready", "unreachable")]
        for c in pod["spec"]["containers"] + pod["spec"]["initContainers"]: c.update(r.DEFAULTS["container"])
        self.assertTrue(r.accepts(pod, IMAGE))
        pod["spec"]["tolerations"].append({"operator": "Exists"})
        self.assertFalse(r.accepts(pod, IMAGE))

    def test_only_owned_immutable_nonzero_images(self):
        for image in ("ghcr.io/4alvit/harness:latest", "ghcr.io/other/harness@sha256:" + "1" * 64, IMAGE.replace("1" * 64, "0" * 64)):
            with self.subTest(image=image), self.assertRaises(ValueError): r.render(image)
        self.reject(lambda p: p["spec"]["containers"][0].update(image=IMAGE.replace("1" * 64, "2" * 64)))

    def test_renderer_pin_source_and_actual_handler(self):
        with self.assertRaises(ValueError): r.render(IMAGE, source="0" * 40)
        with mock.patch.object(r, "RENDERER_SHA", "0" * 64), self.assertRaises(ValueError): r.render(IMAGE)
        runtime = r.render(IMAGE)["items"][-1]
        self.assertEqual(runtime["handler"], "victron-private-nuc-kvm")
        self.assertEqual(runtime["overhead"]["podFixed"], {"cpu": "100m", "memory": "128Mi"})

    def test_rendered_cel_has_no_invalid_has_index_macros(self):
        text = json.dumps(r.render(IMAGE))
        self.assertNotRegex(text, r"has\([^()]*\[[0-9]+\]\)")
        self.assertNotIn(".task-id", text)

    def test_only_actual_schema_hidden_quantity_fields_use_dynamic_parent(self):
        expected = {
            ("spec", "containers", 0, "resources", "limits"): "dyn(object.spec.containers[0].resources).limits",
            ("spec", "initContainers", 1, "resources", "requests"): "dyn(object.spec.initContainers[1].resources).requests",
            ("spec", "volumes", 0, "emptyDir", "sizeLimit"): "dyn(object.spec.volumes[0].emptyDir).sizeLimit",
            ("spec", "overhead"): "dyn(object.spec).overhead",
            ("spec", "resources"): "dyn(object.spec).resources",
            ("spec", "containers", 0, "securityContext", "privileged"): "object.spec.containers[0].securityContext.privileged",
        }
        for path, expression in expected.items():
            with self.subTest(path=path): self.assertEqual(r.cel_path(path), expression)
        expression = r.render(IMAGE)["items"][0]["spec"]["validations"][-1]["expression"]
        self.assertIn("has(dyn(object.spec.containers[0].resources).limits)", expression)
        self.assertIn("has(dyn(object.spec.volumes[0].emptyDir).sizeLimit)", expression)
        self.assertNotIn("has(object.spec.overhead)", expression)
        self.assertNotIn("has(object.spec.resources)", expression)


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.task = "b" * 32
        self.contract = {"source_sha": r.SOURCE, "task": {"task_id": self.task}}
        self.cm = {"apiVersion": "v1", "kind": "ConfigMap", "immutable": True,
                   "metadata": {"name": "harness-linux-model-" + self.task, "namespace": r.NAMESPACE},
                   "data": {"entry.py": "# reviewed entry\n", "verify.py": "# reviewed verifier\n", "contract.json": r.canonical(self.contract)},
                   "binaryData": {"fixture.tar.gz": base64.b64encode(b"reviewed-fixture").decode()}}
        self.patches = []
        for name, data in [("ENTRY_SHA", self.cm["data"]["entry.py"].encode()), ("VERIFY_SHA", self.cm["data"]["verify.py"].encode()),
                           ("CONTRACT_SHA", r.canonical(self.contract).encode()), ("FIXTURE_SHA", b"reviewed-fixture")]:
            patch = mock.patch.object(r, name, hashlib.sha256(data).hexdigest()); patch.start(); self.addCleanup(patch.stop)
        self.cm["data"]["admission.json"] = r.canonical({"authorized": False, "build_receipt_sha256": None,
            "contract_sha256": r.CONTRACT_SHA, "image": None, "runtime_smoke_receipt_sha256": None, "schema_version": 1, "task_id": self.task})

    def test_seal_preserves_both_profiles_on_both_serial_domains(self):
        for domain in ("nuc-kvm", "harness-pr-repair-nuc"):
            for pod in r.templates(IMAGE, self.cm, domain):
                with self.subTest(domain=domain, name=pod["metadata"].get("name")):
                    pod["metadata"]["uid"] = "55a10e12-2a51-488b-9d70-c952833f3575"
                    sealed = copy.deepcopy(pod)
                    sealed["metadata"]["annotations"] = {r.CAPACITY_SEAL: pod["metadata"]["uid"]}
                    self.assertTrue(r.accepts(sealed, IMAGE, self.cm, "UPDATE", domain,
                                              old_pod=pod, username=r.CAPACITY_CONTROLLER))
                    self.assertTrue(r.accepts(sealed, IMAGE, self.cm, "UPDATE", domain,
                                              old_pod=sealed, username="system:node:nuc", subresource="status"))
                    self.assertFalse(r.accepts(sealed, IMAGE, self.cm, worker_serial_domain=domain))

    def test_synthetic_profile_only_with_exact_immutable_programs(self):
        objects = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)["items"]
        pod = r.templates(IMAGE, self.cm)[1]
        self.assertTrue(r.accepts(pod, IMAGE, self.cm))
        self.assertFalse(r.accepts(pod, IMAGE))
        self.assertEqual(len(objects), 5)
        self.assertEqual(objects[2]["spec"]["failurePolicy"], "Fail")
        self.assertIn("dyn(object.binaryData)['fixture.tar.gz'] == " + r.canonical(self.cm["binaryData"]["fixture.tar.gz"]), objects[2]["spec"]["validations"][0]["expression"])
        self.assertNotIn("HARNESS_TASK_TOKEN", json.dumps(pod))

    def test_synthetic_deadline_remains_exact_and_cannot_inherit_production_range(self):
        pod = r.templates(IMAGE, self.cm)[1]
        self.assertEqual(pod["spec"]["activeDeadlineSeconds"], 420)
        self.assertTrue(r.accepts(pod, IMAGE, self.cm))
        del pod["spec"]["activeDeadlineSeconds"]
        self.assertFalse(r.accepts(pod, IMAGE, self.cm))
        for value in (None, False, "420", 420.0, 150, 419, 421, 720, 1920, 3720, 7320):
            pod = r.templates(IMAGE, self.cm)[1]
            pod["spec"]["activeDeadlineSeconds"] = value
            with self.subTest(value=value):
                self.assertFalse(r.accepts(pod, IMAGE, self.cm))
        expression = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)["items"][0]["spec"]["validations"][-1]["expression"]
        self.assertIn("has(object.spec.activeDeadlineSeconds) && object.spec.activeDeadlineSeconds >= 420 && object.spec.activeDeadlineSeconds <= 420", expression)

    def test_binary_data_cel_binds_exact_dynamic_base64_and_other_checks(self):
        expression = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)["items"][2]["spec"]["validations"][0]["expression"]
        expected = (f"object.metadata.namespace == '{r.NAMESPACE}' && object.metadata.name == '{self.cm['metadata']['name']}'"
                    f" && has(object.immutable) && object.immutable && has(object.data) && object.data == {r.canonical(self.cm['data'])}"
                    f" && has(object.binaryData) && size(object.binaryData) == 1 && 'fixture.tar.gz' in dyn(object.binaryData) && dyn(object.binaryData)['fixture.tar.gz'] == {r.canonical(self.cm['binaryData']['fixture.tar.gz'])}")
        self.assertEqual(expression, expected)
        self.assertNotIn(" == b'", expression)

    def test_binary_data_literal_uses_canonical_encoding_of_validated_bytes(self):
        # Different base64 padding bits decode to the same byte; the API's
        # JSON representation always re-encodes it canonically.
        self.cm["binaryData"]["fixture.tar.gz"] = "/x=="
        with mock.patch.object(r, "FIXTURE_SHA", hashlib.sha256(b"\xff").hexdigest()):
            expression = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)["items"][2]["spec"]["validations"][0]["expression"]
        self.assertTrue(expression.endswith('dyn(object.binaryData)[\'fixture.tar.gz\'] == "/w=="'))
        self.assertNotIn('/x==', expression)

    def test_missing_extra_wrong_or_invalid_binary_fixture_is_rejected(self):
        for value in ({}, {"other": self.cm["binaryData"]["fixture.tar.gz"]},
                      {**self.cm["binaryData"], "extra": ""}, {"fixture.tar.gz": "not base64!"}):
            changed = copy.deepcopy(self.cm)
            changed["binaryData"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                r.render(IMAGE, qualification=changed, contract_sha256=r.CONTRACT_SHA)

    def test_qualification_key_membership_and_synthetic_labels_are_required(self):
        expression = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)["items"][2]["spec"]["validations"][0]["expression"]
        self.assertIn("has(object.binaryData) && size(object.binaryData) == 1 && 'fixture.tar.gz' in dyn(object.binaryData) && dyn(object.binaryData)['fixture.tar.gz']", expression)
        for key in (None, "task-id", "harness-qualification", r.SERIAL_LABEL):
            pod = r.templates(IMAGE, self.cm)[1]
            if key is None:
                pod["metadata"].pop("labels")
            else:
                pod["metadata"]["labels"].pop(key)
            with self.subTest(key=key):
                self.assertFalse(r.accepts(pod, IMAGE, self.cm))

    def test_synthetic_empty_args_can_be_omitted_after_api_defaulting(self):
        pod = r.templates(IMAGE, self.cm)[1]
        self.assertEqual(pod["spec"]["containers"][0]["args"], [])
        self.assertTrue(r.accepts(pod, IMAGE, self.cm))
        del pod["spec"]["containers"][0]["args"]
        self.assertTrue(r.accepts(pod, IMAGE, self.cm))
        rule = (("spec", "containers", 0, "args"), "default", [])
        self.assertIn(rule, r.profiles(IMAGE, self.cm)[1])
        self.assertEqual(r.rule_cel(rule), "(!has(object.spec.containers[0].args) || (object.spec.containers[0].args == []))")

    def test_synthetic_nonempty_or_wrong_type_args_are_rejected(self):
        for value in (["--unexpected"], [""], {}, None, False, ""):
            pod = r.templates(IMAGE, self.cm)[1]
            pod["spec"]["containers"][0]["args"] = value
            with self.subTest(value=value):
                self.assertFalse(r.accepts(pod, IMAGE, self.cm))

    def test_empty_args_exception_keeps_production_lists_and_selectors_required(self):
        production, synthetic = r.templates(IMAGE, self.cm)
        del production["spec"]["containers"][0]["args"]
        self.assertFalse(r.accepts(production, IMAGE, self.cm))
        for path in (("spec", "affinity", "podAntiAffinity", "requiredDuringSchedulingIgnoredDuringExecution", 0, "namespaceSelector"),
                     ("spec", "containers", 0, "env")):
            pod = copy.deepcopy(synthetic)
            del r.lookup(pod, path[:-1])[path[-1]]
            with self.subTest(path=path):
                self.assertFalse(r.accepts(pod, IMAGE, self.cm))
        synthetic["spec"]["initContainers"][0]["args"] = []
        self.assertFalse(r.accepts(synthetic, IMAGE, self.cm))

    def test_only_synthetic_args_and_typed_deadline_rules_change_and_production_profile_is_equal(self):
        production, synthetic = r.profiles(IMAGE, self.cm)
        self.assertEqual(production, r.profiles(IMAGE, None)[0])
        original = r.shape_rules(r.templates(IMAGE, self.cm)[1]["spec"])
        changed = [(before, after) for before, after in zip(original, synthetic) if before != after]
        self.assertEqual(changed, [((("spec", "containers", 0, "args"), "size", 0),
                                    (("spec", "containers", 0, "args"), "default", [])),
                                  ((("spec", "activeDeadlineSeconds"), "equal", 420),
                                    (("spec", "activeDeadlineSeconds"), "integer_range", (420, 420)))])
        self.assertEqual(len(synthetic), len(original) + 2)  # Exact task/qualification labels.

    def test_changed_entry_verify_contract_or_fixture_rejected(self):
        for key in ("entry.py", "verify.py", "contract.json"):
            changed = copy.deepcopy(self.cm); changed["data"][key] += " "
            if key == "contract.json": changed["data"][key] = r.canonical({**self.contract, "unreviewed": True})
            with self.subTest(key=key), self.assertRaises(ValueError): r.render(IMAGE, qualification=changed, contract_sha256=r.CONTRACT_SHA)
        changed = copy.deepcopy(self.cm); changed["binaryData"]["fixture.tar.gz"] = base64.b64encode(b"other").decode()
        with self.assertRaises(ValueError): r.render(IMAGE, qualification=changed, contract_sha256=r.CONTRACT_SHA)

    def test_mutable_foreign_named_or_extra_configmap_content_rejected(self):
        for field in ("mutable", "name", "namespace", "extra"):
            cm = copy.deepcopy(self.cm)
            if field == "mutable": cm["immutable"] = False
            elif field == "name": cm["metadata"]["name"] = "arbitrary"
            elif field == "namespace": cm["metadata"]["namespace"] = "other"
            else: cm["data"]["extra.sh"] = "shell"
            with self.subTest(field=field), self.assertRaises(ValueError): r.render(IMAGE, qualification=cm, contract_sha256=r.CONTRACT_SHA)

    def test_armed_admission_needs_exact_image_and_receipt_hashes(self):
        admission = json.loads(self.cm["data"]["admission.json"])
        admission.update(authorized=True, image=IMAGE, build_receipt_sha256="a" * 64, runtime_smoke_receipt_sha256="b" * 64)
        self.cm["data"]["admission.json"] = r.canonical(admission)
        r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)
        admission["image"] = IMAGE.replace("1" * 64, "2" * 64)
        self.cm["data"]["admission.json"] = r.canonical(admission)
        with self.assertRaises(ValueError): r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)

    def test_successor_source_requires_explicit_matching_contract_pin(self):
        new_source = "c" * 40
        contract = {**self.contract, "source_sha": new_source}
        contract_sha = hashlib.sha256(r.canonical(contract).encode()).hexdigest()
        self.cm["data"]["contract.json"] = r.canonical(contract)
        admission = json.loads(self.cm["data"]["admission.json"])
        admission["contract_sha256"] = contract_sha
        self.cm["data"]["admission.json"] = r.canonical(admission)
        with self.assertRaises(ValueError): r.render(IMAGE, source=new_source, qualification=self.cm)
        with self.assertRaises(ValueError): r.render(IMAGE, source=new_source, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)
        result = r.render(IMAGE, source=new_source, qualification=self.cm, contract_sha256=contract_sha)
        self.assertEqual(result["items"][0]["metadata"]["annotations"]["harness/source-sha"], new_source)

    def test_qualification_cannot_swap_command_configmap_task_or_proxy_mount(self):
        original = r.templates(IMAGE, self.cm)[1]
        for field in ("command", "cm", "task", "proxy"):
            pod = copy.deepcopy(original)
            if field == "command": pod["spec"]["containers"][0]["command"][-1] = "/qualification/evil.py"
            elif field == "cm": pod["spec"]["volumes"][-1]["configMap"]["name"] = "unreviewed"
            elif field == "task": pod["metadata"]["labels"]["task-id"] = "c" * 32
            else: pod["spec"]["initContainers"][1]["volumeMounts"].append({"name": "qualification", "mountPath": "/qualification"})
            with self.subTest(field=field): self.assertFalse(r.accepts(pod, IMAGE, self.cm))

    def test_actual_synthetic_marker_is_required_only_on_synthetic_profile(self):
        production, synthetic = r.templates(IMAGE, self.cm)
        self.assertEqual(synthetic["metadata"]["labels"]["harness-qualification"], "synthetic-model")
        self.assertTrue(r.accepts(synthetic, IMAGE, self.cm))
        del synthetic["metadata"]["labels"]["harness-qualification"]
        self.assertFalse(r.accepts(synthetic, IMAGE, self.cm))
        production["metadata"]["labels"]["harness-qualification"] = "synthetic-model"
        self.assertFalse(r.accepts(production, IMAGE, self.cm))
        expression = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)["items"][0]["spec"]["validations"][-1]["expression"]
        self.assertIn('!("harness-qualification" in object.metadata.labels)', expression)

    def test_dedicated_policy_changes_only_exact_domain_predicates(self):
        legacy = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA)
        dedicated = r.render(IMAGE, qualification=self.cm, contract_sha256=r.CONTRACT_SHA,
                             worker_serial_domain="harness-pr-repair-nuc")
        expected = copy.deepcopy(legacy)
        for index in (1, 3):
            expression = expected["items"][0]["spec"]["validations"][index]["expression"]
            expected["items"][0]["spec"]["validations"][index]["expression"] = expression.replace(
                "'nuc-kvm'", "'harness-pr-repair-nuc'").replace('"nuc-kvm"', '"harness-pr-repair-nuc"')
        self.assertEqual(dedicated, expected)
        legacy_pods = r.templates(IMAGE, self.cm)
        dedicated_pods = r.templates(IMAGE, self.cm, "harness-pr-repair-nuc")
        for old, new in zip(legacy_pods, dedicated_pods):
            expected = copy.deepcopy(old)
            expected["metadata"]["labels"][r.SERIAL_LABEL] = "harness-pr-repair-nuc"
            expected["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]["labelSelector"]["matchLabels"][r.SERIAL_LABEL] = "harness-pr-repair-nuc"
            self.assertEqual(new, expected)
            self.assertTrue(r.accepts(new, IMAGE, self.cm, worker_serial_domain="harness-pr-repair-nuc"))
            self.assertFalse(r.accepts(new, IMAGE, self.cm))
            self.assertFalse(r.accepts(old, IMAGE, self.cm, worker_serial_domain="harness-pr-repair-nuc"))

    def test_dedicated_production_and_qualification_keep_isolation_guards(self):
        for original in r.templates(IMAGE, self.cm, "harness-pr-repair-nuc"):
            for site in ("label", "selector", "scope", "topology", "runtime", "image", "memory", "namespace"):
                pod = copy.deepcopy(original)
                term = pod["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
                if site == "label": pod["metadata"]["labels"][r.SERIAL_LABEL] = "nuc-kvm"
                elif site == "selector": term["labelSelector"]["matchLabels"][r.SERIAL_LABEL] = "nuc-kvm"
                elif site == "scope": del term["namespaceSelector"]
                elif site == "topology": term["topologyKey"] = "other"
                elif site == "runtime": pod["spec"]["runtimeClassName"] = "victron-private-nuc-kvm"
                elif site == "image": pod["spec"]["containers"][0]["image"] = IMAGE.replace("1" * 64, "2" * 64)
                elif site == "memory": pod["spec"]["containers"][0]["resources"]["limits"]["memory"] = "3Gi"
                else: pod["metadata"]["namespace"] = "other"
                with self.subTest(site=site, profile=original["metadata"]["name"]):
                    self.assertFalse(r.accepts(pod, IMAGE, self.cm, worker_serial_domain="harness-pr-repair-nuc"))


if __name__ == "__main__":
    unittest.main()
