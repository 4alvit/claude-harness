# Workbench in a Kubernetes pod

This is a deployment procedure and template, not a claim that an image has been
published or that a cluster has been deployed. It runs one single-owner Workbench
and the native Claude Harness CLI in one Pod, with a persistent state volume and
either a `kubectl port-forward` or an HTTPS reverse proxy. It does not provide
multi-user accounts, public-internet hardening or a multi-replica service.

## Plan and files

1. **Image** — [`containers/workbench/Dockerfile`](../containers/workbench/Dockerfile)
   builds the Workbench UI in a Node stage, installs Python `aiohttp`, Git, tmux
   and the pinned Claude Code 2.1.267 CLI, and runs as UID/GID 1000. Build
   arguments require digest/checksum pins; there are no defaults. The image
   carries no provider token, SSH key, login token or workspace data.
2. **State** — [`deployments/workbench/state.yaml`](../deployments/workbench/state.yaml)
   is a `ReadWriteOnce` PVC mounted at `/var/lib/harness-workbench`. The
   `prepare-state` init container creates private `state`, `workspace`,
   `coordinator` and `home` directories. `state` is the Workbench `--state-dir`
   and keeps `login-token`, browser sessions, job/plan/captain/terminal databases
   and the tmux socket. `workspace` is the persistent project example; mount or
   add your repository paths as needed.
3. **Configuration** — [`deployments/workbench/config.example.json`](../deployments/workbench/config.example.json)
   is rendered into the read-only `harness-workbench-config` ConfigMap. It uses
   the native Claude backend and `claude-native` provider/command routes. Edit
   the project path and `public_origin` before applying, or keep the ConfigMap
   as a template and manage your own approved configuration Secret/ConfigMap.
4. **Access** — the Service is `ClusterIP` and exposes port 80 to the Pod's
   loopback Workbench port 18787. Port-forward works without a public origin.
   HTTPS reverse-proxy mode uses the optional `public_origin` setting; see below.

## Build and apply

Build from a trusted git archive with explicit platform values:

```bash
docker build -f containers/workbench/Dockerfile \
  --build-arg PYTHON_BASE='<python:3.13-slim@sha256:...>' \
  --build-arg NODE_VERSION=24.x.y \
  --build-arg NODE_ARCH=arm64 \
  --build-arg NODE_SHA256='<64 hex>' \
  --build-arg CLAUDE_ARCH=arm64 \
  --build-arg CLAUDE_PACKAGE_SHA512='<128 hex>' \
  -t registry.example/harness-workbench:local .
```

The base must be a digest-pinned Linux Python 3.11+ image. Supply the official
Node 24 tarball checksum and the official Claude platform package checksum; the
build verifies them before use. The UI is built in a separate stage and the
build runs a bounded runtime smoke check. Push the image to your private registry and replace the two
placeholder digests in [`deployments/workbench/deployment.yaml`](../deployments/workbench/deployment.yaml)
with the resolved image digest. Then apply the bundle:

```bash
kubectl apply -k deployments/workbench
```

The Deployment uses `replicas: 1`, strategy `Recreate`, a read-only root
filesystem, no service-account token and a restricted Pod security context. Do
not scale it above one replica: the state directory has a single-instance lock.
The Pod runs no Kubernetes API operations.

## Claude authentication

The image contains the `claude` binary but no subscription credential. Either
provide a `CLAUDE_CODE_OAUTH_TOKEN` from a private Secret or complete Claude
login into the persistent `HOME=/var/lib/harness-workbench/home` directory. The
Deployment reads the optional Secret key `token` from `harness-workbench-claude`:

```bash
kubectl -n harness-workbench create secret generic harness-workbench-claude \
  --from-file=token=/path/to/private/oauth-token
```

Do not put the token in `config.json`, the image, a ConfigMap or a log. The
Workbench login token is a different secret, created in the persistent state
directory.

## Port-forward access

Keep the local port equal to `18787`; the default Host and Origin checks expect
`127.0.0.1:18787` or `localhost:18787`:

```bash
kubectl -n harness-workbench port-forward deploy/harness-workbench 18787:18787
kubectl -n harness-workbench exec deploy/harness-workbench -- \
  bin/workbench token --state-dir /var/lib/harness-workbench/state
```

Open `http://127.0.0.1:18787` and enter the token once. A remembered browser
session survives Pod restarts through the state PVC. For port-forward-only
deployment, remove `public_origin` from the configuration; Workbench then binds
only loopback inside the Pod. `svc/harness-workbench 18787:80` is equivalent.

## HTTPS reverse proxying

Set `public_origin` in `config.json` to the exact HTTPS origin, for example
`https://workbench.example.com`. It has no path, query, fragment, credentials or
trailing slash. With a public origin, Workbench listens on `0.0.0.0` inside the
Pod so the Service or reverse proxy can reach it. Proxy requests must have:

- `Host` exactly equal to the public origin host (and non-default port, if any);
- `X-Forwarded-Proto: https`;
- browser `Origin` exactly equal to `public_origin`.

Loopback `Host` (`127.0.0.1:18787` or `localhost:18787`) stays accepted for the
Pod probes and `kubectl port-forward`; other foreign `Host` values get
`403 Unrecognized host`.

The reverse proxy must terminate TLS, preserve the original `Host` header, set
`X-Forwarded-Proto: https`, and support WebSocket upgrades for terminals. An
Nginx, Traefik or other ingress that rewrites `Host` to the Service name gets
`403 Unrecognized host`. [`deployments/workbench/ingress.example.yaml`](../deployments/workbench/ingress.example.yaml)
is an optional Ingress template; edit its host and TLS Secret and apply it
separately after the main bundle.

Proxy sessions use the Secure `__Host-harness_workbench` cookie with the public
origin as audience. They do not authenticate the local HTTP listener, and
single-use `/api/open-ticket` links are refused through the public proxy. Sign
in at the HTTPS origin with the token from `bin/workbench token` (run inside the
Pod). HTTPS protects the connection; the Workbench login remains mandatory and
is still a single-owner shared token, not per-user access control. Restrict Pod
ingress with a NetworkPolicy, VPN or authenticated gateway; do not expose the
Pod interface directly to the public Internet.

## State, restart and recovery

The PVC preserves configuration-driven state, login sessions, job/plan/captain
records and files under `workspace`. A Pod restart stops its tmux server and
running child processes; jobs that were in flight must be inspected as uncertain
rather than replayed blindly. Do not delete the state directory or databases to
fix a login problem: rotate `state/login-token` only after stopping the Pod
(expected sessions become invalid), then restart and sign in with the new token.
Back up the PVC before upgrades or destructive changes. The provided manifests
and image template are not qualified against a live cluster or model account;
run your own Pod, restart, login, terminal and reverse-proxy checks before use.
