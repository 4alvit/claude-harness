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

### Replace an existing managed uv tool at the same path

Use this procedure when production uses `uv tool install` and other launchers or
services already reference that tool's absolute `bin/python` path. It describes
a maintenance operation; it does not report that an installation has completed.
The target remains FCC **6.16.0**, reviewed commit
`4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b` and the archive digest above, with
**exactly Python 3.14.7**.

First complete steps 1–3 above. Stop every client sharing the pool and every
process using the tool environment, including Workbench and any general FCC
server. Disable the service's automatic restart during maintenance: for example,
a launchd service with `KeepAlive` must be unloaded with its normal service
lifecycle, not merely killed. Record which services were running so that the
upgrade does not start a previously unused service. Retain uncertain jobs and
their evidence; do not replay them to test the replacement.

Make a coherent, private backup outside the tool directory before reinstalling:
the entire old tool environment including `uv-receipt.toml`, the owned executable
links and their targets, the old Python interpreter identity, FCC configuration
and private state, and the harness source/worktree and pool state described in
the [backup procedure](INSTALLATION.md#backups-relocation-and-rollback). Preserve
permissions and symlinks; a supported filesystem clone can avoid duplicating
large logs. Keep the old base Python installed. **Copy** the existing tool
environment into the backup; leave the original in place for uv to recognize its
receipt and owned entrypoints during replacement.

Record `uv tool dir`, `uv tool dir --bin`, the configured `FCC_PYTHON` and the
pool's exact `runner_command`. These are distinct identities: a pool runner can
use a separate stable Python path while workers use the FCC environment. Keep
the production checkout, tool prefix and recorded runner command unchanged.
Do not change `UV_TOOL_DIR`, rewrite pool rows or substitute a candidate checkout
path to make a mismatch disappear.

The following are **operator-supplied absolute path placeholders**. Use the clean
reviewed checkout, an independently validated candidate environment, an existing
private backup directory, and the verified Python 3.14.7 executable. The candidate
must have passed the compatibility checks and required tests before it becomes
the source of dependency constraints.

```bash
FCC_TOOL_PREFIX=/absolute/uv-tool-directory/free-claude-code
FCC_REVIEWED_ROOT=/absolute/reviewed-production-checkout
FCC_CANDIDATE_PYTHON=/absolute/validated-candidate/.venv/bin/python
FCC_EXACT_PYTHON=/absolute/python-3.14.7/bin/python3.14
FCC_BACKUP_ROOT=/absolute/private/completed-maintenance-backup
test "$FCC_TOOL_PREFIX" = "$(uv tool dir)/free-claude-code"
test -f "$FCC_TOOL_PREFIX/uv-receipt.toml"
test -d "$FCC_BACKUP_ROOT"
"$FCC_EXACT_PYTHON" -c 'import sys; assert sys.version_info[:3] == (3, 14, 7)'
```

Generate constraints from installed candidate metadata, not from a fresh
unconstrained resolution. Exclude FCC itself because its requirement must retain
the reviewed source URL and SHA-256. The exclusive file creation below prevents
silently overwriting a previous maintenance record.

```bash
umask 077
"$FCC_CANDIDATE_PYTHON" - "$FCC_BACKUP_ROOT/tested-dependencies.txt" <<'PY'
import importlib.metadata as metadata
import re
import sys

assert sys.version_info[:3] == (3, 14, 7)
assert metadata.version("free-claude-code") == "6.16.0"
assert metadata.version("tokenizers") == "0.22.2"
constraints = {}
for distribution in metadata.distributions():
    name = re.sub(r"[-_.]+", "-", distribution.metadata["Name"]).lower()
    if name != "free-claude-code":
        constraints[name] = distribution.version
with open(sys.argv[1], "x", encoding="utf-8") as output:
    for name, version in sorted(constraints.items()):
        output.write(f"{name}=={version}\n")
print(f"Recorded {len(constraints)} tested dependency versions")
PY
```

Compare the candidate's package inventory with the old tool before proceeding.
[requirements-test.txt](../requirements-test.txt) includes the artifact libraries
and `tokenizers==0.22.2` needed by this harness. Constraints limit versions but do
not install otherwise unrequested packages. If the operator added other packages,
declare them in an additional private requirements file, validate that same
combination in the candidate, and add another `--with-requirements` argument to
the command below. Preserve that file with the maintenance records.

Check that existing FCC executables in `uv tool dir --bin` are owned by this
tool's receipt and point into its prefix. The reviewed release also provides
`_fcc-update-check`, `fcc-doctor`, `fcc-update` and `fcc-update.cmd`; inspect those
names for conflicts first. Resolve ownership conflicts explicitly; do not add
`--force` to overwrite another tool. Do not run the updater commands as part of
this pinned installation.

With clients and services still stopped, reinstall the managed tool:

```bash
SETUPTOOLS_SCM_PRETEND_VERSION=6.16.0 \
  uv tool install --reinstall \
    --python "$FCC_EXACT_PYTHON" \
    --with-requirements "$FCC_REVIEWED_ROOT/requirements-test.txt" \
    --constraints "$FCC_BACKUP_ROOT/tested-dependencies.txt" \
    'free-claude-code @ https://github.com/Alishahryar1/free-claude-code/archive/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b.zip#sha256=f9dc2095e57afe1e05f07c5b4868e442d4625c091e4db6c32798ffcf1c56f5ef'
```

Check each command's result before continuing. Do not use `uv tool upgrade`
against an old receipt that references floating upstream `main`, install into
the old Python 3.14.0 environment while bypassing `Requires-Python`, or copy the
candidate virtual environment into production. Virtual environment launchers
contain absolute paths; uv must build the replacement at the original prefix.

Before restarting, verify the installed Python/FCC identities and source
fingerprints, compare all installed dependency versions with the validated
candidate, and inspect the new receipt for the pinned source. Check every
previously owned entrypoint and each new entrypoint against the unchanged tool
prefix. uv may normalize the URL hash out of its receipt and `direct_url.json`;
retain the original hash-pinned install record or requirements file and independently
verify installed source. The receipt alone is not proof of the archive digest.
Then follow steps 5–6 above, including profile regeneration, the actual
service startup configuration and runtime checks from every reconnected parent.
Compatibility checks alone do not establish live acceptance. Do not start the
general FCC application merely to probe the harness: its configuration migration
and database lifecycle are separate from the inference-only adapter.

For rollback, stop new work and drain/disconnect all clients and services again.
Keep any new evidence and move the failed replacement aside for diagnosis.
Restore the complete old tool environment, including its receipt, to the **same
original absolute prefix**, together with the matching old harness source and
owned executable links. Remove a newly introduced link only after confirming it
was created by this maintenance operation and still targets this tool. Do not
execute the backup environment directly from its backup path. Restore the old
service configuration and regenerate profiles without changing pool identity;
then repeat compatibility and reconnection checks. Retain private FCC state and
job history for inspection: restoring code does not undo actions or safely
reverse a state migration performed by a separately launched FCC application.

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
