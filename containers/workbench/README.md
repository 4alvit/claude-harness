# Workbench Harness image

This directory contains the build template and startup files for the private
k3s Workbench image: Harness Workbench, its FCC server sidecar and the native
Claude CLI in one Pod. See
[Workbench in a Kubernetes pod](../../docs/WORKBENCH_K3S.md) for the state
volume, configuration and HTTPS reverse-proxy procedure.

The image installs the reviewed Free Claude Code (FCC) 6.19.72 package with
`fcc-server` and `fcc-claude`, Claude Code 2.1.346 and pinned `kubectl`
3.14.10 exactly; there are no default pins. The image carries no provider token,
OAuth token, SSH key, login token or workspace data. The Pod supplies the FCC
managed environment Secret and the persistent state directory.

Build from a trusted git archive with explicit platform values:

```bash
docker build -f containers/workbench/Dockerfile \
  --build-arg PYTHON_BASE='<python:3.14.10-slim@sha256:...>' \
  --build-arg NODE_VERSION=24.x.y \
  --build-arg NODE_ARCH=arm64 \
  --build-arg NODE_SHA256='<64 hex>' \
  --build-arg CLAUDE_ARCH=arm64 \
  --build-arg CLAUDE_PACKAGE_SHA512='<128 hex>' \
  --build-arg KUBECTL_VERSION='1.37.2' \
  --build-arg KUBECTL_SHA256='<64 hex>' \
  -t harness-workbench:local .
```

Supply a digest-pinned Linux Python 3.14.10 base, the exact reviewed Node 24
tarball checksum, the official Claude Code 2.1.346 platform package checksum
and the official `kubectl` binary checksum from
`https://dl.k8s.io/release/v1.37.2/bin/linux/{amd64,arm64}/kubectl.sha256`.
The build verifies the checksums and the pinned FCC archive SHA-256 before use,
builds the Workbench UI in a separate stage, and runs a bounded smoke check as
UID/GID 1000 without model calls. `containers/workbench/start.py` installs the
mounted `~/.fcc/.env` from the Pod Secret before starting either `fcc-server` or
Workbench, and the Workbench container waits for the FCC health endpoint. A
public origin requires a TLS proxy that preserves `Host` and sends
`X-Forwarded-Proto: https`.
