# Workbench Harness image template

This directory is an **unqualified build template** for running Harness Workbench
and the native Claude CLI in one Pod. It is not a published image and does not
claim a Kubernetes deployment. See [Workbench in a Kubernetes pod](../../docs/WORKBENCH_K3S.md)
for the state volume, configuration, port-forward and HTTPS reverse-proxy
procedure.

Build from a trusted git archive with explicit platform values:

```bash
docker build -f containers/workbench/Dockerfile \
  --build-arg PYTHON_BASE='<python:3.13-slim@sha256:...>' \
  --build-arg NODE_VERSION=24.x.y \
  --build-arg NODE_ARCH=arm64 \
  --build-arg NODE_SHA256='<64 hex>' \
  --build-arg CLAUDE_ARCH=arm64 \
  --build-arg CLAUDE_PACKAGE_SHA512='<128 hex>' \
  -t harness-workbench:local .
```

There are no default pins. Supply a digest-pinned Linux Python 3.11+ base, the
exact reviewed Node 24 tarball checksum and the official Claude Code 2.1.267
platform package checksum. The build verifies the checksums before use, builds
the Workbench UI in a separate stage, and runs a bounded smoke check as UID/GID
1000. The runtime image contains no provider token, no SSH key, no login token
and no workspace data. The Pod supplies credentials and the persistent state
directory. `workbench` alone serves loopback HTTP, HTTPS LAN or the configured
public reverse-proxy origin; a public origin requires a TLS proxy that preserves
`Host` and sends `X-Forwarded-Proto: https`.
