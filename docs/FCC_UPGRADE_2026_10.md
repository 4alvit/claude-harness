# FCC 6.16.0 compatibility upgrade

This guide describes the harness adapter upgrade from FCC 5.15.2 to the exact
FCC 6.16.0 source below. It is an installation and compatibility change, not a
claim that all running clients have upgraded. Test results and the installed
runtime inventory belong in [validation](VALIDATION.md). For general setup,
client configuration and backup procedures, use [installation](INSTALLATION.md).

## Reviewed dependency identity

The target is upstream tag `v6.16.0`, commit
`4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b`. The exact
[upstream source archive](https://github.com/Alishahryar1/free-claude-code/archive/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b.zip)
has SHA-256:

```text
f9dc2095e57afe1e05f07c5b4868e442d4625c091e4db6c32798ffcf1c56f5ef
```

[requirements-test.txt](../requirements-test.txt) pins this archive and digest.
The upstream [package definition](https://github.com/Alishahryar1/free-claude-code/blob/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b/pyproject.toml)
requires **Python exactly 3.14.7**, declares 30 direct dependency entries and uses
**AGPL-3.0-only**. This is a different upstream license from the old pinned
release; retain the upstream license and review its obligations for the intended
distribution or service deployment. Transitive dependencies are resolved during
installation; the requirements file is not a complete dependency lock.

The archive has no Git metadata for the new `hatch-vcs` build backend. Supply
`SETUPTOOLS_SCM_PRETEND_VERSION=6.16.0` to the installation command only. It supplies
package metadata for the verified source and does not relax its SHA-256 or runtime
fingerprint checks. Do not export that variable globally or use it to disguise an
unreviewed revision as the supported release.

## Why the adapter changed

The old launcher imported `free_claude_code.cli.claude_env` and patched
`get_settings` and `run_client_process` in the old launcher path. Upstream moved
Claude environment construction into its harness modules and replaced that
launch path. The harness adapter must follow the reviewed new implementation
while preserving explicit per-run model routing, exact tools, deadlines and the
existing environment isolation. Copying new hash constants into the old adapter
would not make those interfaces compatible.

The conversion adapter now relies on the target's native image conversion rather
than applying the old image-hoisting patch again. Source fingerprints still fail
closed if the reviewed conversion contract changes. Initial and continued
requests both need regression coverage, including tool-result images and
reasoning replay; successful import or text-only output is insufficient.

The proxy constructs only the upstream inference runtime. It does not construct
FCC's complete application runtime, shared SQLite database, Code service, Admin
UI or messaging integrations. Existing FCC settings are read into memory with
`compose_settings_snapshot`; the harness must not call settings initialization or
migration to prepare a request. The exposed routes are `GET /_harness/status`
for ownership diagnostics, `/health` (GET/HEAD/OPTIONS), and POST
`/v1/messages` and `/v1/messages/count_tokens`. Built-in server web tools are disabled so that a
selected worker catalog remains the authority.

The per-request harness route overrides the root model and Claude aliases;
configured fallback models remain disabled. The upstream default NIM model and
saved general-purpose FCC routes are not permission to change a harness task's
reviewed route. The upstream default output allowance remains 81,920 tokens;
the harness's model-aware admission still reserves output and rejects an
oversized request rather than silently reducing its evidence. UTF-8 byte
estimates are not exact token counts.

## Prepare and verify an isolated environment

Use a reviewed clean source checkout and an unused `.venv` path. The commands
below install packages, but do not start a proxy or change a global FCC service.
They require `uv` to be installed:

```bash
uv python install 3.14.7
uv venv --python 3.14.7 .venv
SETUPTOOLS_SCM_PRETEND_VERSION=6.16.0 \
  uv pip install --python .venv/bin/python -r requirements-test.txt
export FCC_PYTHON="$PWD/.venv/bin/python"
export HARNESS_ARTIFACT_PYTHON="$FCC_PYTHON"
"$FCC_PYTHON" --version
"$FCC_PYTHON" -c 'import importlib.metadata; print(importlib.metadata.version("free-claude-code"))'
bin/fcc-harness-client --harness-check
bin/fcc-vision-server check
```

Expected dependency identities are Python `3.14.7` and FCC `6.16.0`. Read every
compatibility field from both adapter checks. A version string without matching
source fingerprints is not compatibility. Do not edit installed `site-packages`
to satisfy a failing check.

Run focused regressions followed by the required complete offline suite:

```bash
FCC_PYTHON="$PWD/.venv/bin/python" \
  HARNESS_ARTIFACT_PYTHON="$PWD/.venv/bin/python" bash scripts/test.sh -v
```

Launcher changes also require the installed-Claude catalog checks against the
synthetic loopback provider. Replace the example path with the reviewed local
Claude executable:

```bash
FCC_PYTHON="$PWD/.venv/bin/python" \
  HARNESS_ARTIFACT_PYTHON="$PWD/.venv/bin/python" \
  HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude bash scripts/test.sh -v
```

These tests do not make live model calls. Optional runtime skips must be reported
as skips. A separate bounded live task needs independent inspection of actual
reads, writes and retained evidence; process completion and the worker's own
success report do not establish acceptance.

## Upgrade an existing installation

An isolated passing environment is not yet a deployment. Inventory the active
proxy, Workbench service, coordinator source/interpreter paths and **every**
parent MCP process sharing the pool. They may point at different checkouts.
Record their revisions and effective environment before changing anything.

1. Stop new submissions. Let active jobs finish, or explicitly cancel and inspect
   their effects. Inspect uncertain jobs before retrying; an absent process does
   not prove an external action never happened.
2. Disconnect all parent MCP servers for that pool, including idle sessions in
   Codex, OpenCode, agy and Claude CLI. Verify they exited and will not reconnect
   during maintenance. One new connection does not replace old loaded modules.
3. Stop the owned harness proxy and affected Workbench service. Back up the
   private state, evidence, settings references and Git/worktree relationships
   using the [coherent backup procedure](INSTALLATION.md#backups-relocation-and-rollback).
4. Install the reviewed harness source and dependency environment together. Keep
   the old environment available until acceptance. Preserve the pool's recorded
   absolute source and interpreter identity: changing `FCC_PYTHON` to a different
   path is not a supported automatic pool migration. An explicitly separate
   evaluation pool is appropriate for compatibility testing, but never replay an
   old operation there simply because its idempotency key is absent.
5. Regenerate ignored worker profiles with `bin/setup` under the chosen
   interpreter, run both compatibility checks, then restart the proxy. Rebuild
   and restart Workbench only if that installation changed. Preserve unrelated
   FCC routing, account configuration and the general FCC service on port 8082.
6. Reconnect every parent deliberately. In each actual session, request
   `harness_capabilities` with `{"topic":"runtime"}` and verify source/loaded
   hashes, pool compatibility and mutation permission. Record its instance ID,
   PID and revision. Complete the
   [post-upgrade acceptance walkthrough](examples/post-upgrade/README.md).

Do not change source files beneath live shared-pool servers. Keep unused clients
disabled until they can reconnect to the same reviewed installation. There is no
zero-downtime upgrade or automatic conversion of old pool provenance.

## Troubleshooting and rollback

- **Python requirement rejected:** Python 3.14.0 or a newer 3.14 patch is not the
  upstream requirement. Create the isolated environment with exactly 3.14.7;
  do not bypass `Requires-Python`.
- **`setuptools-scm was unable to detect version`:** use the build-only version
  assignment in the installation command. Confirm the archive digest and commit;
  a random checkout plus a forced version is not the reviewed dependency.
- **Missing `cli.claude_env` or launcher symbols:** old harness code is running
  against new FCC. Align both revisions instead of creating compatibility files
  inside the installed package.
- **Fingerprint mismatch:** record the expected and actual hashes and stop the
  upgrade. Reinstall the pinned archive into the intended environment or review
  the new upstream change. Never accept a mismatch because the version matches.
- **A probe works but the parent session fails:** the probe may use a different
  interpreter or process. Check the actual parent's runtime fingerprint and
  reconnect it; a terminal export does not change a running desktop application.
- **Pool policy mismatch:** preserve the old pool and interpreter identity.
  Changing its database rows or deleting the store loses safety and provenance;
  it is not an upgrade procedure.

To roll back, stop new work and fully drain/disconnect again, restore the reviewed
old harness source together with its matching old FCC environment, regenerate
profiles and reconnect all parents. Keep new-run evidence and the coherent backup;
a source rollback does not reverse external actions or guarantee old code can
read new state. Do not replace `~/.fcc`, delete the pool or reset historical jobs
to manufacture a clean startup.
