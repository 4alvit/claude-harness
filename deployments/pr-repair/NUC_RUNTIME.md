# Dedicated NUC Harness runtime

This is an opt-in admission profile, not a claim that an image or model has run
successfully. It reuses the already installed `victron-private-nuc-kvm` handler
through a separate `harness-pr-repair-nuc` RuntimeClass. This renderer does not
alter the existing ARC RuntimeClass, worker admission guard, runner budgets or
running jobs.

Deployment has an additional explicit dependency: the existing
`victron-private-nuc-kvm-class` Fail/Deny policy forbids aliases of that handler.
Its canonical generator is `venus-os-ci-toolkit/deploy/arc-private/render.py`
(the class policy is generated near lines 962–976 in the reviewed source).
The ARC owner must independently review and apply a narrow exception for the
exact `harness-pr-repair-nuc` name, identical handler, NUC/amd64 selector,
100m/128Mi overhead and no extra tolerations. The original class, worker policy,
class binding and restrictions on every other name remain unchanged. Do not
disable or replace the class guard, or assume a second allow policy overrides
its Deny. Until this separate canonical change is approved, the new class is
not deployable. A retained server dry-run demonstrated that denial.

The class selects `nuc` / `amd64`, with the existing 100m CPU / 128Mi overhead.
The worker keeps its 2 CPU / 2Gi limits, non-root UID/GID 1000, read-only root,
drop-ALL capabilities, disabled service-account token, exact approved image,
5Gi workspace and model-proxy credential separation. The proxy retains its
500m / 512Mi limits. Requests and all other limits remain source-derived.

Both real workers and the synthetic qualification join the existing
`private-runners.github.io/serial-domain=nuc-kvm` domain. Required anti-affinity
uses an empty namespace selector and hostname topology, serializing them with
ARC heavy KVM jobs across namespaces. Do not cancel an ARC job to create a slot.
Review current capacity and queue occupancy before qualification. A worker may
wait in the ordinary queue only within its admitted total Job deadline; neither
anti-affinity nor extra time guarantees fairness or eventual execution. This is
scheduling isolation, not a RAM-peak guarantee.

## Runtime configuration and image provenance

The explicit opt-in configuration is:

```json
{
  "worker_runtime_class": "harness-pr-repair-nuc",
  "worker_serial_domain": "nuc-kvm",
  "worker_queue_timeout_seconds": 1800,
  "worker_node_selector": {
    "kubernetes.io/hostname": "nuc",
    "kubernetes.io/arch": "amd64"
  }
}
```

It is valid only in `harness-pr-repair`. The shared validator is called by both
the CLI and actual Job generator. Create/readback, status, cancellation and
retirement bind both Job/template serial labels and exact affinity. Absent
placement configuration keeps the previous placement choice. The optional queue
setting defaults to 0, preserving the previous Job duration and authorization
lifetime. Pod templates now include a deadline even at that default; old Job
bytes are not interchangeable. Reconcile and retire existing workers before
upgrading the controller and admission policy. Mismatched Jobs remain rejected;
no runtime mutation or operator monkeypatch is used.

Set `worker_queue_timeout_seconds: 1800` in the reviewed production runtime
configuration to allow 30 additional minutes in the total Job budget. The value
must be an integer in 0–3600, excluding booleans. For task budget `T` and queue
allowance `Q`, Pod `activeDeadlineSeconds` is `T + 120`, while the Job deadline
is `Q + T + 120`. Broker authorization is persisted once with expiry
`creation_time + Q + T + 300`; reconnecting, rereading status or resubmitting
the same task never renews it. The worker's `T`, transport's `T + 30`, round
count, resources and backoff zero remain unchanged.

The Pod clock begins at kubelet acknowledgement, before image pulls and init
containers, rather than at model start. Queue wait consumes the Job clock;
a late-scheduled Pod may have less than its full allowance left. Expiry retains
the existing failed/held outcome and does not grant another same-head attempt.
See [queue and execution budgets](../../docs/PR_REPAIR.md#queue-and-execution-budgets).

This feature changes `bin/github-pr-repair` and
`lib/pr_repair_kubernetes.py`, both image COPY inputs. A reviewed successor
controller image is required; the old bc68 image cannot emit the new real Job
shape. The new renderer, this document and test file are not image COPY inputs.
Qualification metadata must separately bind the final source/archive/image;
adding source annotations does not prove an image's contents.

## Render and review

Use an independently qualified, private immutable `ghcr.io/4alvit/...@sha256:...`
image and its reviewed source commit. The renderer only writes JSON to stdout:

```sh
python3 deployments/pr-repair/render_nuc_runtime.py \
  --image "$REVIEWED_PRIVATE_IMAGE" --source "$REVIEWED_SOURCE_SHA" \
  > /path/to/owned/production-admission.json
```

For the separately reviewed synthetic qualification, also supply its immutable
ConfigMap and independently reviewed canonical contract SHA-256:

```sh
python3 deployments/pr-repair/render_nuc_runtime.py \
  --image "$REVIEWED_PRIVATE_IMAGE" --source "$REVIEWED_SOURCE_SHA" \
  --qualification-configmap /path/to/reviewed/qualification.json \
  --qualification-contract-sha256 "$REVIEWED_CONTRACT_SHA256" \
  > /path/to/owned/qualification-admission.json
```

The renderer pins the actual Job-generator bytes, exact entry/verifier program
hashes and fixed fixture. It verifies contract source/task/digest and admission
image/receipt fields. Caller-supplied source and contract pins are review inputs,
not a mechanism for auto-discovering trusted programs. A successor contract may
change source pins only after independent review. The emitted ConfigMap guard
requires exact immutable data and binary fixture bytes, including the reviewed
admission values. It must be installed before creating that ConfigMap; first
confirm no same-name object already exists with different bytes. No generic
`/qualification` command, arbitrary ConfigMap or shell exception is admitted.

## Admission order and bounded qualification

1. Independently review image/source/private visibility, namespace RBAC and the
   existing default-deny/worker NetworkPolicies. A Pod policy cannot inspect
   NetworkPolicy contents. Keep publisher credentials out of the namespace
   worker shape; provider credentials are available only to the fixed proxy.
2. Install the Fail/Deny policies and bindings before the new RuntimeClass or
   qualification ConfigMap. Check policy `status.typeChecking` and accepted
   generation. The old ARC worker guard remains byte-identical; the separate
   class-guard exception above must already be reviewed. Merely accepting
   policy definitions in server dry-run is not CEL typechecking or Pod
   evaluation proof.
3. With explicit `kubectl --context k3s-heaven`, use server-side dry-run for the
   two positive Pods and reviewed negative fixtures: wrong namespace, missing
   runtime/identity/serial label, extra container/ephemeral container, foreign
   env/Secret/mount, changed command/probe/resources, host access and runtime
   override annotations. These are admission checks, not runtime tests.
4. Freshly verify NUC capacity, queue occupancy, immutable image and required
   secrets/network policy before one explicitly admitted synthetic model Job.
   Preserve its existing model, check, deadline and closure acceptance gates.
   A production queue allowance does not enlarge a separately pinned synthetic
   qualification deadline or authorize another attempt.
   No real fleet worker is authorized merely because admission passed.

The NUC capacity controller can add the single `capacity.victron.dev/nuc-sealed`
annotation to an existing Harness Pod through a normal Pod update. Its value is
the Pod UID. Only `system:serviceaccount:kube-system:nuc-ci-capacity-controller`
can introduce it, with the Pod spec and labels unchanged. Pod creation still
requires empty annotations. Subsequent ordinary and status updates preserve
the exact seal. The cluster's capacity policy also checks pending placement
and freezes the reserved resource demand while the Pod is waiting.

The Pod guard matches the dedicated RuntimeClass globally and the Harness worker
label inside its namespace, including the old object on updates. Other
namespaces cannot use this class, and removing a matched runtime/label during
an update does not evade validation. Controller Pods are a distinct trusted
administrative boundary; this policy does not grant namespace users permission
to create arbitrary Pods. RBAC remains essential.

The admission policy validates Pod deadlines: production requires an integer
from 150 through 3720 seconds (`T + 120` for `T` in 30–3600), and the reviewed
synthetic profile requires exactly 420 seconds. Missing or invalid deadlines
are rejected. The queue setting affects the Job and broker, so the Pod-policy
renderer needs no queue flag. Exact task-specific Pod and Job deadlines, Job
backoff and owner references remain bound by the trusted Job generator and
`_check_job`. The threat boundary is untrusted PR code inside a worker without
a Kubernetes credential, not a claim to constrain a malicious namespace
administrator.

All runtime override annotations are denied. The only accepted API defaults
are explicitly enumerated, including the two standard 300-second NoExecute
tolerations. Unknown schema/default changes may fail closed and require review.
Offline constraint tests are not a CEL interpreter or API typecheck; actual
server-side validation is a required deployment gate. The renderer performs
no Kubernetes, image, SSH, credential or model operations.

References: [Kubernetes admission policies](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
and [CEL field semantics](https://kubernetes.io/docs/reference/using-api/cel/).
