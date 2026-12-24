#!/usr/bin/env python3
"""Render an exact, opt-in Harness NUC admission contract; never contact Kubernetes."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from pr_repair_kubernetes import job_manifest

NAMESPACE = "harness-pr-repair"
RUNTIME = "harness-pr-repair-nuc"
HANDLER = "victron-private-nuc-kvm"  # Existing live handler, not a runsc alias.
APP = "harness-pr-repair-worker"
SOURCE = "bc68c9872faf42e3fc4ac9e9ae3135ff1bb9fc52"
RENDERER_SHA = "8c28d3ebe62cffc3c534e755c50f58411fd25c8d5089706740e0af5a0410ec5d"
ENTRY_SHA = "a51fa4dc1fb6a1deddc3c663dc7f265de14737bf954f934f96f967363271c0c7"
VERIFY_SHA = '317bf523752b6224589373df600551cfc0ab15a395984bcfb122d9486b73813a'
CONTRACT_SHA = "39be995650cb1399bbfddcd1d3f3ae5635d6a97b118a4311f4b2539dc5e4ce83"
FIXTURE_SHA = "7e04231f3428861591f5b065ab49add45de7e2f1595ae37bc46a78ddb346c3b0"
CAPACITY_SEAL = "capacity.victron.dev/nuc-sealed"
CAPACITY_CONTROLLER = "system:serviceaccount:kube-system:nuc-ci-capacity-controller"
SERIAL_LABEL = "private-runners.github.io/serial-domain"
SERIAL_AFFINITY = {"podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
    {"labelSelector": {"matchLabels": {SERIAL_LABEL: "nuc-kvm"}},
     "namespaceSelector": {}, "topologyKey": "kubernetes.io/hostname"}]}}
TASK = "a" * 32
TOKEN = "A" * 43
MISSING = object()

# Explicit Kubernetes fields close execution/credential escape hatches. Unknown
# API fields are still API-schema validated; a new Kubernetes feature needs review.
FIELDS = {
    "pod": "containers initContainers ephemeralContainers volumes nodeSelector nodeName runtimeClassName securityContext serviceAccountName serviceAccount automountServiceAccountToken hostNetwork hostPID hostIPC shareProcessNamespace imagePullSecrets restartPolicy dnsPolicy dnsConfig hostname subdomain hostAliases setHostnameAsFQDN hostUsers schedulerName schedulingGates affinity tolerations topologySpreadConstraints readinessGates priority priorityClassName preemptionPolicy overhead terminationGracePeriodSeconds activeDeadlineSeconds enableServiceLinks os resourceClaims resources".split(),
    "container": "name image command args workingDir ports env envFrom resources resizePolicy volumeMounts volumeDevices securityContext lifecycle livenessProbe readinessProbe startupProbe restartPolicy terminationMessagePath terminationMessagePolicy imagePullPolicy stdin stdinOnce tty".split(),
    "podsecurity": "runAsUser runAsGroup runAsNonRoot fsGroup fsGroupChangePolicy supplementalGroups sysctls seLinuxOptions windowsOptions seccompProfile appArmorProfile".split(),
    "security": "runAsUser runAsGroup runAsNonRoot privileged allowPrivilegeEscalation readOnlyRootFilesystem capabilities procMount seLinuxOptions windowsOptions seccompProfile appArmorProfile".split(),
    "capabilities": ["add", "drop"],
    "seccompProfile": ["type", "localhostProfile"],
    "volume": "name emptyDir configMap secret projected hostPath persistentVolumeClaim csi ephemeral nfs downwardAPI awsElasticBlockStore azureDisk azureFile cephfs cinder fc flexVolume flocker gcePersistentDisk gitRepo glusterfs iscsi photonPersistentDisk portworxVolume quobyte rbd scaleIO storageos vsphereVolume".split(),
    "emptyDir": ["medium", "sizeLimit"],
    "configMap": ["name", "items", "defaultMode", "optional"],
    "mount": ["name", "mountPath", "subPath", "subPathExpr", "readOnly", "mountPropagation", "recursiveReadOnly"],
    "env": ["name", "value", "valueFrom"],
    "valueFrom": ["fieldRef", "resourceFieldRef", "configMapKeyRef", "secretKeyRef"],
    "fieldRef": ["apiVersion", "fieldPath"],
    "envFrom": ["prefix", "configMapRef", "secretRef"],
    "secretRef": ["name", "optional"],
    "pull": ["name"],
    "probe": ["exec", "httpGet", "tcpSocket", "grpc", "initialDelaySeconds", "timeoutSeconds", "periodSeconds", "successThreshold", "failureThreshold", "terminationGracePeriodSeconds"],
    "exec": ["command"],
    "resources": ["limits", "requests", "claims"],
    "affinity": ["nodeAffinity", "podAffinity", "podAntiAffinity"],
    "podAntiAffinity": ["requiredDuringSchedulingIgnoredDuringExecution", "preferredDuringSchedulingIgnoredDuringExecution"],
    "term": ["labelSelector", "namespaceSelector", "namespaces", "topologyKey", "matchLabelKeys", "mismatchLabelKeys"],
    "selector": ["matchLabels", "matchExpressions"],
}
DEFAULTS = {
    "pod": {"dnsPolicy": "ClusterFirst", "schedulerName": "default-scheduler",
            "terminationGracePeriodSeconds": 30, "enableServiceLinks": True,
            "serviceAccount": "default", "priority": 0,
            "preemptionPolicy": "PreemptLowerPriority", "nodeName": "nuc",
            "overhead": {"cpu": "100m", "memory": "128Mi"}},
    "container": {"imagePullPolicy": "IfNotPresent", "terminationMessagePath": "/dev/termination-log",
                  "terminationMessagePolicy": "File", "stdin": False, "stdinOnce": False, "tty": False},
    "mount": {"readOnly": False}, "emptyDir": {"medium": ""},
    "probe": {"initialDelaySeconds": 0}, "secretRef": {"optional": False},
    "configMap": {"optional": False}, "security": {"privileged": False},
}
CHILD = {"containers": "container", "initContainers": "container", "volumes": "volume",
         "volumeMounts": "mount", "env": "env", "envFrom": "envFrom", "imagePullSecrets": "pull",
         "startupProbe": "probe", "resources": "resources", "emptyDir": "emptyDir",
         "configMap": "configMap", "valueFrom": "valueFrom", "fieldRef": "fieldRef",
         "secretRef": "secretRef", "capabilities": "capabilities", "seccompProfile": "seccompProfile",
         "exec": "exec"}
CHILD.update({"affinity": "affinity", "podAntiAffinity": "podAntiAffinity",
              "requiredDuringSchedulingIgnoredDuringExecution": "term",
              "labelSelector": "selector", "namespaceSelector": "selector"})


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def lookup(obj, path):
    try:
        for key in path:
            obj = obj[key]
        return obj
    except (KeyError, IndexError, TypeError):
        return MISSING


def cel_path(path):
    result = "object"
    for i, key in enumerate(path):
        # Kubernetes' typed CEL schema omits these Quantity-bearing fields.
        # Keep all other object fields typed; only cross these proven seams.
        if ((key in {"limits", "requests"} and i and path[i - 1] == "resources")
                or (key == "sizeLimit" and i and path[i - 1] == "emptyDir")
                or (i == 1 and path[0] == "spec" and key in {"overhead", "resources"})):
            result = "dyn(" + result + ")"
        result += f"[{key}]" if isinstance(key, int) else "." + key if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) else "[" + canonical(key) + "]"
    return result


def rule_cel(rule):
    path, op, value = rule
    p = cel_path(path)
    present = "true" if isinstance(path[-1], int) else f"{canonical(path[-1])} in {cel_path(path[:-1])}" if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", path[-1]) else f"has({p})"
    if op == "object":
        return present
    if op == "absent":
        return "!(" + present + ")"
    if op == "size":
        return f"{present} && size({p}) == {value}"
    if op == "pattern":
        return f"{present} && {p}.matches({canonical(value)})"
    if op == "integer_range":
        return f"{present} && {p} >= {value[0]} && {p} <= {value[1]}"
    if op == "task":
        return f"has(object.metadata.labels) && 'task-id' in object.metadata.labels && {present} && {p} == object.metadata.labels['task-id']"
    if op == "tolerations":
        return (f"!{present} || (size({p}) == 2 && {p}.all(t, t.key in ['node.kubernetes.io/not-ready','node.kubernetes.io/unreachable'] && "
                "t.operator == 'Exists' && (!has(t.value) || t.value == '') && t.effect == 'NoExecute' && t.tolerationSeconds == 300) && "
                f"{p}[0].key != {p}[1].key)")
    comparison = f"dyn({p}) == {canonical(value)}" if isinstance(value, dict) else f"{p} == {canonical(value)}"
    return f"(!{present} || ({comparison}))" if op == "default" else f"{present} && ({comparison})"


def rule_passes(rule, obj):
    path, op, expected = rule
    actual = lookup(obj, path)
    if op == "absent":
        return actual is MISSING
    if op in {"default", "tolerations"} and actual is MISSING:
        return True
    if actual is MISSING:
        return False
    if op == "object":
        return isinstance(actual, dict)
    if op == "size":
        return isinstance(actual, list) and len(actual) == expected
    if op == "pattern":
        return isinstance(actual, str) and re.fullmatch(expected, actual) is not None
    if op == "integer_range":
        return type(actual) is int and expected[0] <= actual <= expected[1]
    if op == "task":
        return actual == obj.get("metadata", {}).get("labels", {}).get("task-id")
    if op == "tolerations":
        return isinstance(actual, list) and len(actual) == 2 and {t.get("key") for t in actual} == {"node.kubernetes.io/not-ready", "node.kubernetes.io/unreachable"} and all(t.get("operator") == "Exists" and t.get("effect") == "NoExecute" and t.get("tolerationSeconds") == 300 and not t.get("value") for t in actual)
    return actual == expected


def shape_rules(value, path=("spec",), kind="pod"):
    """One constraint representation drives both CEL and offline negative fixtures."""
    rules = []
    if isinstance(value, list):
        rules.append((path, "size", len(value)))
        for i, item in enumerate(value):
            rules += shape_rules(item, path + (i,), kind)
    elif isinstance(value, dict) and kind in FIELDS:
        # A required typed object must exist, including an empty selector.
        # Its child absence checks alone do not require the parent object.
        rules.append((path, "object", None))
        for key in FIELDS[kind]:
            child = path + (key,)
            if key in value:
                if kind == "pod" and key in {"hostNetwork", "hostPID", "hostIPC"} and value[key] is False:
                    rules.append((child, "default", False))
                    continue
                child_kind = "podsecurity" if key == "securityContext" and kind == "pod" else "security" if key == "securityContext" else CHILD.get(key)
                rules += shape_rules(value[key], child, child_kind)
            elif key == "tolerations" and kind == "pod":
                rules.append((child, "tolerations", None))
            elif key in DEFAULTS.get(kind, {}):
                rules.append((child, "default", DEFAULTS[kind][key]))
            else:
                rules.append((child, "absent", None))
        if set(value) - set(FIELDS[kind]):
            raise ValueError("Unreviewed template field")
    else:
        rules.append((path, "equal", value))
    return rules


def validate_inputs(image, source, qualification, contract_sha256):
    if not re.fullmatch(r"ghcr\.io/4alvit/[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}", image) or image.endswith("0" * 64):
        raise ValueError("An immutable owned private image digest is required")
    if not re.fullmatch(r"[0-9a-f]{40}", source) or source == "0" * 40 or hashlib.sha256((ROOT / "lib/pr_repair_kubernetes.py").read_bytes()).hexdigest() != RENDERER_SHA:
        raise ValueError("Unreviewed runtime source or job renderer")
    if qualification is None:
        return
    if qualification.get("kind") != "ConfigMap" or qualification.get("apiVersion") != "v1" or qualification.get("immutable") is not True:
        raise ValueError("Qualification ConfigMap must be immutable")
    meta, data = qualification.get("metadata", {}), qualification.get("data", {})
    if meta.get("namespace") != NAMESPACE or not re.fullmatch(r"harness-linux-model-[0-9a-f]{32}", meta.get("name", "")):
        raise ValueError("Invalid qualification identity")
    if set(data) != {"entry.py", "verify.py", "contract.json", "admission.json"} or set(qualification.get("binaryData", {})) != {"fixture.tar.gz"}:
        raise ValueError("Unexpected qualification files")
    for name, pin in [("entry.py", ENTRY_SHA), ("verify.py", VERIFY_SHA)]:
        if hashlib.sha256(data[name].encode()).hexdigest() != pin:
            raise ValueError("Unreviewed qualification program")
    contract = json.loads(data["contract.json"])
    if not isinstance(contract_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", contract_sha256) or hashlib.sha256(canonical(contract).encode()).hexdigest() != contract_sha256 or contract.get("source_sha") != source or contract.get("task", {}).get("task_id") != meta["name"].removeprefix("harness-linux-model-"):
        raise ValueError("Qualification source/task mismatch")
    import base64
    if hashlib.sha256(base64.b64decode(qualification["binaryData"]["fixture.tar.gz"], validate=True)).hexdigest() != FIXTURE_SHA:
        raise ValueError("Unreviewed qualification fixture")
    admission = json.loads(data["admission.json"])
    if set(admission) != {"authorized", "build_receipt_sha256", "contract_sha256", "image", "runtime_smoke_receipt_sha256", "schema_version", "task_id"} or admission["schema_version"] != 1 or admission["contract_sha256"] != contract_sha256 or admission["task_id"] != contract["task"]["task_id"]:
        raise ValueError("Qualification admission mismatch")
    if admission["authorized"] is True:
        if admission["image"] != image or any(not isinstance(admission[k], str) or not re.fullmatch(r"[0-9a-f]{64}", admission[k]) for k in ("build_receipt_sha256", "runtime_smoke_receipt_sha256")):
            raise ValueError("Qualification admission lacks bound image/proofs")
    elif admission["authorized"] is not False or any(admission[k] is not None for k in ("image", "build_receipt_sha256", "runtime_smoke_receipt_sha256")):
        raise ValueError("Invalid disarmed admission")


def serial_affinity(worker_serial_domain):
    if worker_serial_domain not in ("nuc-kvm", "harness-pr-repair-nuc"):
        raise ValueError("Invalid NUC worker serial domain")
    affinity = copy.deepcopy(SERIAL_AFFINITY)
    affinity["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]["labelSelector"]["matchLabels"][SERIAL_LABEL] = worker_serial_domain
    return affinity


def templates(image, qualification=None, worker_serial_domain="nuc-kvm"):
    expected_affinity = serial_affinity(worker_serial_domain)
    config = {"worker_image": image, "worker_image_pull_secrets": ["harness-pr-repair-registry"],
              "namespace": NAMESPACE, "broker_url": "http://harness-pr-repair:8080",
              "proxy_credentials_secret": "harness-pr-repair-provider", "worker_runtime_class": RUNTIME, "worker_serial_domain": worker_serial_domain,
              "worker_node_selector": {"kubernetes.io/hostname": "nuc", "kubernetes.io/arch": "amd64"}}
    base = job_manifest({"task_id": TASK, "timeout_seconds": 300}, TOKEN, config)
    production = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "nuc-worker-positive", "namespace": NAMESPACE,
                  **base["spec"]["template"]["metadata"]}, "spec": base["spec"]["template"]["spec"]}
    if production["spec"]["affinity"] != expected_affinity:
        raise ValueError("Job renderer serialization drift")
    result = [production]
    if qualification is not None:
        pod = copy.deepcopy(production)
        task_id = qualification["metadata"]["name"].removeprefix("harness-linux-model-")
        pod["metadata"]["name"] = "nuc-model-positive"
        pod["metadata"]["labels"]["task-id"] = task_id
        pod["metadata"]["labels"]["harness-qualification"] = "synthetic-model"
        worker = pod["spec"]["containers"][0]
        worker["command"] = ["/opt/runtime/bin/python", "/qualification/entry.py"]
        worker["args"] = []
        worker["env"][-1] = {"name": "QUALIFICATION_POD_UID", "valueFrom": {"fieldRef": {"apiVersion": "v1", "fieldPath": "metadata.uid"}}}
        for name in ("entry.py", "verify.py", "contract.json", "admission.json", "fixture.tar.gz"):
            worker["volumeMounts"].append({"name": "qualification", "mountPath": "/qualification/" + name, "subPath": name, "readOnly": True})
        pod["spec"]["volumes"].append({"name": "qualification", "configMap": {"name": qualification["metadata"]["name"], "defaultMode": 0o444}})
        result.append(pod)
    return result


def profiles(image, qualification, worker_serial_domain="nuc-kvm"):
    result = []
    for i, pod in enumerate(templates(image, qualification, worker_serial_domain)):
        rules = shape_rules(pod["spec"])
        # Controller policy permits T=30..3600 seconds; the node-active Pod
        # budget is T+120, independent of the separate Job queue allowance.
        # The reviewed synthetic task retains its exact T=300 budget.
        deadline = (150, 3720) if i == 0 else (420, 420)
        rules = [(p, "integer_range", deadline) if p == ("spec", "activeDeadlineSeconds")
                 else (p, op, v) for p, op, v in rules]
        if i == 0:
            rules = [(p, "task", None) if p == ("spec", "containers", 0, "args", 3) else
                     (p, "pattern", "^[A-Za-z0-9_-]{32,256}$") if p == ("spec", "containers", 0, "env", 3, "value") else (p, op, v)
                     for p, op, v in rules]
            rules.append((("metadata", "labels", "harness-qualification"), "absent", None))
        else:
            # Kubernetes omits an empty Container.args slice on API round-trip.
            # Only this reviewed synthetic command accepts absent or empty args.
            rules = [(p, "default", []) if p == ("spec", "containers", 0, "args") and op == "size" and v == 0
                     else (p, op, v) for p, op, v in rules]
            # Job controller adds ownership labels: constrain task separately.
            rules.append((("metadata", "labels", "task-id"), "equal", pod["metadata"]["labels"]["task-id"]))
            rules.append((("metadata", "labels", "harness-qualification"), "equal", "synthetic-model"))
        result.append(rules)
    return result


def policy(name, resources, expressions, match=None):
    spec = {"failurePolicy": "Fail", "matchConstraints": {"matchPolicy": "Equivalent", "resourceRules": [
        {"apiGroups": [""], "apiVersions": ["v1"], "operations": ["CREATE", "UPDATE"], "resources": resources, "scope": "Namespaced"}]},
        "validations": [{"expression": expr, "message": message} for message, expr in expressions]}
    if match:
        spec["matchConditions"] = [{"name": "owned-contract", "expression": match}]
    return {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingAdmissionPolicy", "metadata": {"name": name}, "spec": spec}


def binding(name):
    return {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingAdmissionPolicyBinding",
            "metadata": {"name": name}, "spec": {"policyName": name, "validationActions": ["Deny"]}}


def identity_expr(obj):
    return (f"(has({obj}.spec.runtimeClassName) && {obj}.spec.runtimeClassName == '{RUNTIME}') || "
            f"({obj}.metadata.namespace == '{NAMESPACE}' && has({obj}.metadata.labels) && "
            f"'app.kubernetes.io/name' in {obj}.metadata.labels && {obj}.metadata.labels['app.kubernetes.io/name'] == '{APP}')")


def pod_annotation_expression():
    after = "object.metadata.?annotations.orValue({})"
    before = "oldObject.metadata.?annotations.orValue({})"
    expected = "{'" + CAPACITY_SEAL + "': object.metadata.uid}"
    return (
        f"((size({after}) == 0 && (oldObject == null || size({before}) == 0)) || "
        "(request.operation == 'UPDATE' && oldObject != null && oldObject.metadata.uid != '' && "
        f"oldObject.metadata.uid == object.metadata.uid && {after} == {expected} && "
        f"({before} == {after} || (size({before}) == 0 && request.?subResource.orValue('') == '' && "
        f"request.userInfo.username == '{CAPACITY_CONTROLLER}' && object.spec == oldObject.spec && "
        "object.metadata.labels == oldObject.metadata.labels))))"
    )


def render(image, source=SOURCE, qualification=None, contract_sha256=None, worker_serial_domain="nuc-kvm"):
    validate_inputs(image, source, qualification, contract_sha256)
    all_profiles = profiles(image, qualification, worker_serial_domain)
    expr = " || ".join("(" + " && ".join("(" + rule_cel(r) + ")" for r in rules) + ")" for rules in all_profiles)
    expr = "has(object.metadata.labels) && (" + expr + ")"
    match = f"({identity_expr('object')}) || (oldObject != null && ({identity_expr('oldObject')}))"
    validations = [
        ("Only the exact Harness namespace and worker identity are admitted", f"request.namespace == '{NAMESPACE}' && object.metadata.namespace == '{NAMESPACE}' && has(object.metadata.labels) && 'app.kubernetes.io/name' in object.metadata.labels && 'task-id' in object.metadata.labels && object.metadata.labels['app.kubernetes.io/name'] == '{APP}' && object.metadata.labels['task-id'].matches('^[0-9a-f]{{32}}$')"),
        ("Runtime overrides and foreign network identities are forbidden", f"{pod_annotation_expression()} && has(object.metadata.labels) && 'private-runners.github.io/serial-domain' in object.metadata.labels && object.metadata.labels['private-runners.github.io/serial-domain'] == '{worker_serial_domain}' && object.metadata.labels.all(k, k in ['app.kubernetes.io/name','task-id','harness-qualification','private-runners.github.io/serial-domain','batch.kubernetes.io/controller-uid','batch.kubernetes.io/job-name','controller-uid','job-name'])"),
        ("Scheduling may not be bypassed", "request.operation != 'CREATE' || !has(object.spec.nodeName) || object.spec.nodeName == ''"),
        ("Only exact reviewed worker, initializer, proxy and qualification shapes are admitted", expr),
    ]
    guard = policy(RUNTIME, ["pods", "pods/ephemeralcontainers", "pods/status"], validations, match)
    objects = [guard, binding(RUNTIME)]
    if qualification:
        name = qualification["metadata"]["name"]
        cm_match = f"(object.metadata.namespace == '{NAMESPACE}' && object.metadata.name == '{name}') || (oldObject != null && oldObject.metadata.namespace == '{NAMESPACE}' && oldObject.metadata.name == '{name}')"
        import base64
        fixture = base64.b64decode(qualification["binaryData"]["fixture.tar.gz"], validate=True)
        # Admission CEL receives binaryData through the unstructured JSON representation.
        literal = canonical(base64.b64encode(fixture).decode("ascii"))
        cm_expr = f"object.metadata.namespace == '{NAMESPACE}' && object.metadata.name == '{name}' && has(object.immutable) && object.immutable && has(object.data) && object.data == {canonical(qualification['data'])} && has(object.binaryData) && size(object.binaryData) == 1 && 'fixture.tar.gz' in dyn(object.binaryData) && dyn(object.binaryData)['fixture.tar.gz'] == {literal}"
        objects += [policy(RUNTIME + "-qualification", ["configmaps"], [("Only the reviewed immutable qualification bytes are allowed", cm_expr)], cm_match), binding(RUNTIME + "-qualification")]
    objects.append({"apiVersion": "node.k8s.io/v1", "kind": "RuntimeClass", "metadata": {"name": RUNTIME}, "handler": HANDLER,
                    "scheduling": {"nodeSelector": {"kubernetes.io/hostname": "nuc", "kubernetes.io/arch": "amd64"}},
                    "overhead": {"podFixed": {"cpu": "100m", "memory": "128Mi"}}})
    for obj in objects:
        obj["metadata"]["annotations"] = {"harness/source-sha": source, "harness/job-renderer-sha256": RENDERER_SHA}
        if qualification:
            obj["metadata"]["annotations"]["harness/qualification-contract-sha256"] = contract_sha256
    return {"apiVersion": "v1", "kind": "List", "items": objects}


def accepts(pod, image, qualification=None, operation="CREATE", worker_serial_domain="nuc-kvm",
            *, old_pod=None, username="", subresource=""):
    """Offline constraint oracle, not API/CEL typechecking or live admission proof."""
    serial_affinity(worker_serial_domain)
    m = pod.get("metadata", {})
    labels = m.get("labels", {})
    if m.get("namespace") != NAMESPACE or labels.get("app.kubernetes.io/name") != APP or not re.fullmatch(r"[0-9a-f]{32}", labels.get("task-id", "")):
        return False
    prior = (old_pod or {}).get("metadata", {})
    before = prior.get("annotations", {})
    after = m.get("annotations", {})
    if before or after:
        uid = m.get("uid")
        if (operation != "UPDATE" or not uid or uid != prior.get("uid") or after != {CAPACITY_SEAL: uid}):
            return False
        if before != after and (before or subresource or username != CAPACITY_CONTROLLER
                                or pod.get("spec") != old_pod.get("spec") or labels != prior.get("labels")):
            return False
    if labels.get(SERIAL_LABEL) != worker_serial_domain or set(labels) - {"app.kubernetes.io/name", "task-id", "harness-qualification", SERIAL_LABEL, "batch.kubernetes.io/controller-uid", "batch.kubernetes.io/job-name", "controller-uid", "job-name"}:
        return False
    if operation == "CREATE" and pod.get("spec", {}).get("nodeName"):
        return False
    return any(all(rule_passes(r, pod) for r in rules) for rules in profiles(image, qualification, worker_serial_domain))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image", required=True)
    p.add_argument("--source", required=True, help="Reviewed immutable image-source commit")
    p.add_argument("--qualification-configmap", type=Path)
    p.add_argument("--qualification-contract-sha256", help="Independently reviewed canonical contract digest")
    p.add_argument("--worker-serial-domain", choices=("nuc-kvm", "harness-pr-repair-nuc"), default="nuc-kvm",
                   help="Exact shared or dedicated Harness NUC serial domain")
    args = p.parse_args()
    cm = json.loads(args.qualification_configmap.read_text()) if args.qualification_configmap else None
    print(json.dumps(render(args.image, source=args.source, qualification=cm, contract_sha256=args.qualification_contract_sha256,
                            worker_serial_domain=args.worker_serial_domain), indent=2))


if __name__ == "__main__":
    main()
