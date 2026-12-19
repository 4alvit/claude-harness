# Workbench in a Kubernetes pod

This is the single-owner Workbench deployment for the `nuc` node in `k3s-heaven`.
It runs Workbench together with `fcc-server` and `fcc-claude` in one Pod, keeps
its state on a persistent volume and serves HTTPS at
`https://workbench.2560801.xyz` through Traefik and cert-manager. It does not
provide multi-user accounts, public-internet hardening or a multi-replica
service.

## Plan and files

1. **Image** — [`containers/workbench/Dockerfile`](../containers/workbench/Dockerfile)
   builds the Workbench UI in a Node stage, installs Python `aiohttp`, Git, tmux,
   the pinned Claude Code 2.1.346 CLI, the pinned `kubectl` 1.37.2 client and the pinned Free Claude Code (FCC)
   6.19.81 package, and runs as UID/GID 1000. FCC requires Python 3.14.10, so
   the image base is a digest-pinned Python 3.14.10 Slim image. Build arguments
   require digest/checksum pins; there are no defaults. The image carries no
   provider token, API key, SSH key, login token or workspace data.
2. **State** — [`deployments/workbench/state.yaml`](../deployments/workbench/state.yaml)
   is a `ReadWriteOnce` 5 GiB PVC with explicit `storageClassName: nfs-synology`.
   Do not rely on the cluster default `local-path`: the `nuc` capacity policy
   blocks it. The `prepare-state` init container creates private `state`,
   `workspace`, `coordinator`, `home`, `runs`, `models` and `runtime` directories. `state` is the Workbench
   `--state-dir` and keeps `login-token`, browser sessions, job/plan/captain/
   terminal databases and the tmux socket. `workspace` is the persistent project
   example.
3. **FCC configuration** — [`deployments/workbench/config.example.json`](../deployments/workbench/config.example.json)
   is rendered into the read-only `harness-workbench-config` ConfigMap. It uses
   the FCC backend and `fcc-claude` routes that talk to the local `fcc-server`
   sidecar on `127.0.0.1:8082`. It sets `public_origin` to
   `https://workbench.2560801.xyz`. It contains no credentials.
4. **Access** — the Service is `ClusterIP` and exposes port 80 to the Pod's
   Workbench port 18787. [`deployments/workbench/ingress.yaml`](../deployments/workbench/ingress.yaml)
   publishes it at `https://workbench.2560801.xyz` with IngressClass
   `traefik-nuc`, cert-manager issuer `letsencrypt-cloudflare`, TLS Secret
   `harness-workbench-tls` and external-dns annotations. The `traefik-nuc`
   controller must also be allowed to watch this namespace and reach the Pod:
   [`deployments/workbench/ingress-rbac.yaml`](../deployments/workbench/ingress-rbac.yaml)
   creates the Role/RoleBinding, and the cluster NetworkPolicy requires an
   egress rule for port 18787. Port-forward remains available for local
   diagnostics.

## Build and apply

`.github/workflows/images.yml` publishes the reviewed `linux/amd64` image to the
public `ghcr.io/4alvit/harness-workbench` repository on `main` and manual
dispatch. The workflow supplies the pinned build arguments and no credentials;
the Pod reaches provider credentials only through the `harness-workbench-fcc`
Secret. Pin the deployed `deployment.yaml` to the digest reported in the
workflow job summary, or build locally from a trusted git archive with the same
explicit platform values:

```bash
docker build -f containers/workbench/Dockerfile \
  --build-arg PYTHON_BASE='python:3.14.10-slim@sha256:<digest>' \
  --build-arg NODE_VERSION=24.x.y \
  --build-arg NODE_ARCH=arm64 \
  --build-arg NODE_SHA256='<64 hex>' \
  --build-arg CLAUDE_ARCH=arm64 \
  --build-arg CLAUDE_PACKAGE_SHA512='<128 hex>' \
  --build-arg KUBECTL_VERSION=1.37.2 \
  --build-arg KUBECTL_SHA256='<64 hex>' \
  -t registry.example/harness-workbench:local .
```

The base must be a digest-pinned Linux Python 3.14.10 image. Supply the official
Node 24 tarball checksum, the official Claude platform package SHA-512 and the
official `kubectl` SHA-256 (`dl.k8s.io/release/v1.37.2/bin/linux/{amd64,arm64}/kubectl.sha256`);
the build verifies them before use. FCC is installed from the reviewed upstream
archive with its SHA-256 and version pin. The UI is built in a separate stage
and the build runs a bounded runtime smoke check that confirms `fcc-server`,
`claude` and the Workbench package are available without making model calls.
Push the image to your private registry and update the image digest in
[`deployments/workbench/deployment.yaml`](../deployments/workbench/deployment.yaml)
if it changed. Create the namespace first, then the FCC Secret from the local
`~/.fcc/.env` configuration, then apply the bundle and the Traefik egress
policy:

```bash
kubectl apply -f deployments/workbench/namespace.yaml
kubectl -n harness-workbench create secret generic harness-workbench-fcc \
  --from-file=fcc.env="$HOME/.fcc/.env"
kubectl apply -k deployments/workbench
kubectl apply -f deployments/workbench/traefik-nuc-egress.yaml
```

The Secret holds the FCC provider API keys and saved model selection
(`MODEL=open_router/openrouter/free` in the reviewed local configuration). Do
not commit it, put its values in `config.json`, the image or a ConfigMap, or log
them. Keep the local `~/.fcc/.env` private. The Deployment reads only the
`fcc.env` item and mounts it read-only; the startup script copies it to a
private `0600` file under the container's writable home before starting the
process.

The Deployment uses `replicas: 1`, strategy `Recreate`, a read-only root
filesystem and a restricted Pod security context. It runs three containers:
`workbench`, a loopback-only `fcc-server` sidecar and a loopback-only
`model-proxy` sidecar on `127.0.0.1:18082` for Harness model routing. The first init container
creates the persistent state directories; the second initializes the coordinator
pool (`jobs.sqlite3`) on a new PVC with `workspace` as the allowed root, so
`New captain` is available without manual setup.
The `fcc-server` sidecar listens on `127.0.0.1:8082` and the `model-proxy`
sidecar listens on `127.0.0.1:18082`; the Pod exposes only Workbench port
18787 through the Service. `model-proxy` mounts `home` for managed FCC
settings, `models` for the OpenRouter catalog and health evidence, and
`runtime` for its log under `/opt/harness/runs`. Do not scale it above one replica: the state
directory has a single-instance lock. The Pod runs no Kubernetes API operations.

## FCC authentication and model routing

The image contains the `claude` CLI and `fcc-server`/`fcc-claude` but no
credentials. The `fcc-server` sidecar reads the mounted `harness-workbench-fcc`
Secret and provides model/provider routing for `fcc-claude` exactly as configured
without the harness on the workstation. The Workbench container's `start.py`
waits for the sidecar health endpoint before serving and copies the same managed
FCC env into its home for `fcc-claude`. The Workbench providers run
`fcc-claude --print ... --model sonnet`; FCC maps that alias through its saved
`MODEL` selection (`open_router/openrouter/free`). The planner route is
read-only (`--permission-mode plan --allowedTools Read`). No
`CLAUDE_CODE_OAUTH_TOKEN` is required or accepted.

Claude Code 2.1.346 matches the workstation configuration. Version 2.1.267
receives FCC's `MID_CONVERSATION_SYSTEM_NOT_SUPPORTED` rejection as a hard
failure because that build does not retry after a `system` turn appears in
`messages`.

The Workbench login token is a different secret, created in the persistent state
directory. Read it from inside the Pod:

```bash
kubectl -n harness-workbench exec deploy/harness-workbench -c workbench -- \
  bin/workbench token --state-dir /var/lib/harness-workbench/state
```

## HTTPS access

The included Ingress serves `https://workbench.2560801.xyz` through
`traefik-nuc` (load balancer `192.168.160.58`). cert-manager obtains the
certificate with the DNS-01 `letsencrypt-cloudflare` issuer. DNS points to
`harness.nuc.2560801.xyz`; the external-dns annotations record the intended
hostname/target for the cluster DNS controller. If the cluster's external-dns
domain filter does not include `workbench`, create or verify the Cloudflare
CNAME `workbench.2560801.xyz -> harness.nuc.2560801.xyz` (unproxied) so the
record resolves to `192.168.160.58`.

The cluster must allow `traefik-nuc` to route this Ingress:

- its Deployment argument `--providers.kubernetesingress.namespaces` must include
  `harness-workbench`;
- the `traefik-nuc` ServiceAccount needs read access to Ingresses, Services,
  Endpoints and TLS Secrets plus Ingress status updates in `harness-workbench`;
  [`deployments/workbench/ingress-rbac.yaml`](../deployments/workbench/ingress-rbac.yaml)
  provides that Role and RoleBinding;
- the `NetworkPolicy` `traefik-nuc/traefik-nuc` restricts egress to named
  Services. [`deployments/workbench/traefik-nuc-egress.yaml`](../deployments/workbench/traefik-nuc-egress.yaml)
  adds the egress rule for TCP port 18787 to Pods labelled
  `app.kubernetes.io/name: harness-workbench` in namespace `harness-workbench`;
  without it Traefik returns `502 Bad Gateway` with `connection refused`.
  Apply this standalone policy after the namespace bundle because the parent
  kustomization sets its own namespace.

After adding RBAC or changing the NetworkPolicy, restart `traefik-nuc` if its
configuration did not refresh. The Cloudflare CNAME
`workbench.2560801.xyz -> harness.nuc.2560801.xyz` is unproxied and resolves to
`192.168.160.58`.

With `public_origin` set, Workbench listens on `0.0.0.0` inside the Pod. Proxy
requests must have:

- `Host` exactly equal to the public origin host (and non-default port, if any);
- `X-Forwarded-Proto: https`, or `X-Forwarded-Proto: wss` on a WebSocket
  upgrade (Traefik uses `wss` for WebSocket handshakes);
- browser `Origin` exactly equal to `public_origin`.

Loopback `Host` (`127.0.0.1:18787` or `localhost:18787`) stays accepted for the
Pod probes and `kubectl port-forward`; other foreign `Host` values get
`403 Unrecognized host`. Traefik preserves the original Host and supports
WebSocket upgrades for terminals. An
ingress class that rewrites `Host` to the Service name gets `403 Unrecognized
host`.

Proxy sessions use the Secure `__Host-harness_workbench` cookie with the public
origin as audience. Sign in at the HTTPS origin with the token from
`bin/workbench token` (run inside the Pod). HTTPS protects the connection; the
Workbench login remains mandatory and is still a single-owner shared token, not
per-user access control.

## PR repair sessions

Workbench shows PR-repair attempts only after the private controller feed is
configured. The controller image must include `lib/pr_repair_dashboard.py` and
the updated worker/transport modules, and its network policy must allow the
Workbench Pod into TCP 8080 (the repository manifest
`deployments/pr-repair/network-controller.yaml` includes that ingress rule from
namespace `harness-workbench`, Pod label `app.kubernetes.io/name:
harness-workbench`). The controller creates a private dashboard token on first
`serve` startup at `/var/lib/harness-pr-repair/dashboard-token`; it is not
written to logs. Read it and create the optional Workbench Secret:

```bash
umask 077
kubectl -n harness-pr-repair exec deploy/harness-pr-repair -- \
  cat /var/lib/harness-pr-repair/dashboard-token > "$HOME/.harness-pr-repair-dashboard-token"
kubectl -n harness-workbench create secret generic harness-workbench-pr-repair \
  --from-file=token="$HOME/.harness-pr-repair-dashboard-token"
rm "$HOME/.harness-pr-repair-dashboard-token"
```

The Workbench Deployment mounts that Secret read-only as
`/run/secrets/pr-repair/token` and `deployments/workbench/config.example.json`
sets the internal Service origin:

```json
"pr_repair": {
  "url": "http://harness-pr-repair.harness-pr-repair.svc.cluster.local:8080",
  "token_file": "/run/secrets/pr-repair/token"
}
```

The Secret mount is optional so Workbench still starts when the Secret does not
exist; the PR repair panel then reports that the session feed is unavailable.
The token is read from the file for each controller request, so updating the
Secret is enough after the kubelet refreshes the mount; no browser session or
Workbench login token changes. Do not put the dashboard token into the
ConfigMap, image or browser. If the cluster adds a default-deny egress policy
to `harness-workbench`, allow Workbench egress to namespace `harness-pr-repair`,
Pod `app.kubernetes.io/name: harness-pr-repair`, TCP port 8080. Retained
session contents and their 2 MiB raw / 16 MiB scan bounds are documented in
[PR repair](PR_REPAIR.md#retained-sessions-and-workbench-dashboard-feed);
never treat displayed transcripts as acceptance evidence.

## Optional port-forward access

Keep the local port equal to `18787`; the default Host and Origin checks expect
`127.0.0.1:18787` or `localhost:18787`:

```bash
kubectl -n harness-workbench port-forward deploy/harness-workbench 18787:18787
```

Open `http://127.0.0.1:18787` and enter the token once. A remembered browser
session survives Pod restarts through the state PVC. `svc/harness-workbench
18787:80` is equivalent.

## Read-only Kubernetes access for agents

`deployments/workbench/reader-rbac.yaml` creates ServiceAccount `workbench-reader`,
a namespace-scoped Role/RoleBinding in `harness-workbench`, and the Pod mounts a
short-lived projected ServiceAccount token plus `kube-root-ca.crt` at
`/run/secrets/kubernetes` in the `workbench` container. `start.py` writes a
private `~/.kube/config` that uses `tokenFile` for automatic token rotation.

The Role allows only `get/list/watch` on Pods, Pod logs, Services, Endpoints,
ConfigMaps, PVCs, Events, Deployments/ReplicaSets/StatefulSets/DaemonSets,
Jobs/CronJobs and Ingresses in `harness-workbench`. It has no access to Secrets,
RBAC, nodes, other namespaces, `pods/exec` or write verbs. Agent commands:

```bash
kubectl get pods -n harness-workbench
kubectl get deployments -n harness-workbench
kubectl logs deployment/harness-workbench -c workbench --tail=100
kubectl describe pod -l app.kubernetes.io/name=harness-workbench
```

The default kubeconfig context already selects `harness-workbench`. Extending
agent access to writes or other namespaces must be a separate reviewed RBAC
change; deploy updates to Workbench itself from outside its own Pod.

## State, restart and recovery

The PVC preserves configuration-driven state, login sessions, job/plan/captain
records and files under `workspace`. A Pod restart stops its tmux server and
running child processes; jobs that were in flight must be inspected as uncertain
rather than replayed blindly. Do not delete the state directory or databases to
fix a login problem: rotate `state/login-token` only after stopping the Pod
(expected sessions become invalid), then restart and sign in with the new token.
Back up the PVC before upgrades or destructive changes. Rotate an FCC provider
key by updating `~/.fcc/.env`, recreating the `harness-workbench-fcc` Secret and
restarting the Deployment; never edit the ConfigMap to add credentials.
