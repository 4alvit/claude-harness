# Installation, upgrades and removal

This guide installs the local harness and connects parent clients. For ordinary
operation see [maintenance](MAINTENANCE.md); for failures see
[troubleshooting](TROUBLESHOOTING.md). Commands assume Bash on the target Mac.
Replace sample paths with real absolute paths. Never put account keys in task
files, prompts, screenshots, versioned configuration or published diagnostics.

## Supported and reviewed environment

The complete local installation is supported and exercised on **Apple Silicon
macOS**. `bin/setup` rejects other operating systems and CPU architectures.
Linux CI runs synthetic fixtures; it does not establish Linux desktop support.
The coordinator uses POSIX process/file-lock behavior and is not a supported
Windows service or remote, multi-host scheduler.

The reviewed components are Claude Code **2.1.267**, FCC **5.15.2**, and Peekaboo
**4.5.0**. FCC requires **Python 3.14 or newer**; use 3.14 for the reviewed
environment. Git and an authorized SSH identity are needed to clone this private
repository. Node.js is needed for browser fixtures (CI uses Node 24). Chrome,
macOS screen/accessibility permissions, office libraries and service credentials
are capability-specific requirements described below.

The compatibility adapters check installed FCC code fingerprints. A matching
package version alone is insufficient. Updating FCC or Claude is a separate
review and validation task, not an automatic installation repair. Dependencies
are pinned in [requirements-test.txt](../requirements-test.txt), including the
FCC source archive and its SHA-256; transitive packages are not fully locked.

## 1. Obtain the intended source revision

For a new installation, clone into an unused directory:

```bash
mkdir -p "$HOME/victron"
git clone git@github.com:4alvit/claude-harness.git "$HOME/victron/claude-harness"
cd "$HOME/victron/claude-harness"
git status --short --branch
git log -1 --format='%H %s'
```

The coordinator was introduced by [PR #3](https://github.com/4alvit/claude-harness/pull/3).
PR #3 is merged; use the approved `main` revision or explicitly check out the
feature PR being evaluated, and record its full commit SHA. A pushed branch is not an installed release. See the
[changelog](../CHANGELOG.md) and [publishing workflow](DEVELOPMENT.md).

Keep the checkout at a stable path. Generated profiles, coordinator policy,
worktrees and historical evidence contain absolute paths. Moving an existing
installation needs the migration precautions below.

## 2. Provision Python, FCC and Claude Code

If the reviewed FCC installation already exists, reuse its interpreter:

```bash
export FCC_PYTHON="$HOME/.local/share/uv/tools/free-claude-code/bin/python"
"$FCC_PYTHON" --version
```

For a fresh, isolated environment, first provision Python 3.14 through your
normal package manager, then run this **alternative** recipe from the checkout:

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
export FCC_PYTHON="$PWD/.venv/bin/python"
export HARNESS_ARTIFACT_PYTHON="$FCC_PYTHON"
export PATH="$PWD/.venv/bin:$HOME/.local/bin:/opt/homebrew/bin:$PATH"
```

This installs the pinned FCC package and artifact libraries; it does not create
accounts, install Claude Code or grant macOS permissions. `FCC_PYTHON` selects
the interpreter for the FCC client/proxy adapters. It does **not** select the
interpreter of an independently launched `#!/usr/bin/env python3` coordinator.
Parent desktop applications may not inherit terminal exports; persist the
intended environment in each parent MCP entry as described in step 5.

Install the reviewed Claude Code version using its
[official version-specific installer](https://code.claude.com/docs/en/setup#install-a-specific-version).
For a native installation on this Mac platform:

```bash
curl -fsSL https://claude.ai/install.sh | bash -s 2.1.267
claude --version
```

If an existing installation already reports 2.1.267, do not reinstall it.
Manage updates deliberately: native installations can auto-update, so check
the effective binary/version before validation and use the documented update
controls for a pinned deployment. The harness launches Claude through its
local FCC adapter; the parent's account is not copied into workers.

Configure OpenRouter access in FCC's own trusted local configuration workflow.
For a new pip environment, `.venv/bin/fcc-server` starts FCC's normal server and
Admin UI; reuse the existing FCC application if one is already running. Follow
the reviewed upstream [provider setup](https://github.com/Alishahryar1/free-claude-code/blob/af59bc08b1f9265cee941aaa703fe6280aa69274/README.md#choose-a-provider):
configure `OPENROUTER_API_KEY`. On a **new** FCC installation, also select an
eligible reviewed OpenRouter model (for example,
`open_router/cohere/north-mini-code:free`) before Validate/Apply; the fresh FCC
default is an unrelated NVIDIA NIM route. Leave fallbacks empty for this new
configuration. Preserve unrelated general routing on an existing shared FCC
installation. FCC keeps its managed settings in `~/.fcc/.env`.
The harness reads existing settings without migrating
them; keep this file private. Parent-client login is a separate configuration.

The harness proxy binds to **18082**, independently of the normal FCC service
on **8082**. Its Admin endpoints are disabled. Its per-run reviewed route and
empty fallback list override saved general-purpose FCC routing for harness
requests only. Do not change a shared FCC service to troubleshoot one worker.

### Optional offline model tokenizers

Conservative request admission works without a tokenizer. To add text-token
measurements, install the pinned optional backend into the **selected proxy's
Python environment**, then explicitly fetch the reviewed public assets:

```bash
"$FCC_PYTHON" -m pip install -r requirements-tokenizers.txt
FCC_PYTHON="$FCC_PYTHON" bin/tokenizers fetch north
FCC_PYTHON="$FCC_PYTHON" bin/tokenizers fetch nemotron
FCC_PYTHON="$FCC_PYTHON" bin/tokenizers status north
```

For a uv-managed existing FCC environment, prefer the isolated `.venv` recipe
above and select that interpreter consistently rather than modifying installed
FCC packages in place. `requirements-test.txt` includes the optional backend for
fixtures, but does not download model assets. Asset fetches are explicit network
operations; inference/preview never fetches them. Files stay under ignored
`.state/tokenizers/` and are size/hash checked on every measurement. No model
weights, remote model code or hosted tokenizer service is required.

North and Nemotron are the reviewed mappings. Other routes expose an unsupported
status. Missing backend/assets, mismatched catalog identity and timeouts produce
explicit diagnostic fallback while retaining the conservative gate. These counts
measure serialized request text, not provider usage or image tokens. See the
[accounting contract and preview](CONTEXT_BUDGET.md#pinned-tokenizer-diagnostics-and-offline-preview).
Finish active work before restarting the proxy with a changed interpreter; all
clients sharing a coordinator pool must retain a consistent runner identity.

## 3. Generate profiles and check the dedicated proxy

```bash
bin/setup
bin/fcc-harness-client --harness-check
bin/fcc-vision-server check
bin/proxy start
bin/proxy status
bin/models list
bin/doctor --profile workspace --model north
```

`setup` verifies the downloaded Peekaboo archive, installs it under `.vendor/`,
writes `.state/peekaboo.json`, and generates nine ignored `mcp*.json` files for
this checkout. It does not install Python/FCC/Claude/Chrome, sign in to services,
grant permissions or install a login service. Do not substitute an unreviewed
Homebrew Peekaboo build for the pinned local binary.

`proxy start` starts a separate harness-owned process. Run it again after a
reboot; there is no automatic startup daemon. `proxy stop` uses ownership
metadata and refuses to stop an unrelated listener. A current proxy advertises
both `model_routing_protocol: 1` and `context_admission_policy: 1`.

`doctor` can refresh public model metadata but performs no inference or GUI
actions. Exit 0 means prerequisites for the **selected** profile passed, not
that a task succeeded. Missing default Qwen was observed on 2026-10-05; visual
examples use the explicit reviewed `omni` route. Current catalog availability,
zero pricing, tool/image support and capacity must still pass before each run.
Do not assume a dated availability observation is a permanent guarantee.

## 4. Enable only the capabilities needed

### Native desktop and observation

Grant required Screen Recording, Accessibility and event-synthesis permissions
through macOS to the actual launcher/application as indicated by diagnostics.
Changing the launching app may change the permission context. Use:

```bash
bin/doctor --profile observe --model omni
```

The shared desktop lock serializes cooperating harness workers; it cannot stop
the human user or unrelated applications. iPhone Mirroring additionally needs
its normal pairing/unlock/setup. See [native access](NATIVE_ACCESS.md).

### Chrome

```bash
browser/chrome-bridge install-host
browser/chrome-bridge info
```

In `chrome://extensions`, enable Developer mode and load the checkout's
`browser/extension` directory. Confirm **Claude Harness Browser**, ID
`opnbpgebbeleegjdoocpgefbiimmkago`, and reconnect through its popup if needed.
Use `bin/doctor --profile browser --model north` to check connection/catalog
readiness. Page access still requires the relevant site grant or user
`activeTab` gesture. Reload the extension after extension-code updates; existing
task ownership does not survive every reconnect/reload. See
[browser installation and scope](../browser/README.md).

### Artifacts, research and services

For artifacts, persist `HARNESS_ARTIFACT_PYTHON` if using the isolated environment
above. Otherwise the launcher defaults to the user's bundled Codex Python under
`~/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3`.
PDF rendering additionally needs Poppler's `pdftoppm` in a supported standard
directory and a supported Unicode font. `artifacts/artifacts-mcp check` diagnoses
these prerequisites. Read the [artifact limits](../artifacts/README.md): PDF page
rendering does not imply DOCX/PPTX rendering or spreadsheet recalculation.

Public research uses the [web adapter](../web/README.md); it does not reuse a
signed-in browser. Configure service providers with the scoped mechanisms in
[service setup](SERVICES.md) and [work services](WORK_SERVICES.md).
`bin/services status` diagnoses local configuration; `--probe` additionally
contacts configured services. An installed adapter does not establish account
access. `services-write` tasks require an explicit operation and destination.

## 5. Connect the four parent clients

Register **only in parent clients**, never in generated worker MCP profiles.
Each parent starts its own stdio server process. They share a pool only when
their canonical harness path, allowed roots, state directory, concurrency and
runner Python command agree. The default pool is `.state/coordinator`, with two
concurrent jobs. Choose the narrowest existing project roots; repeat
`--allow-root` when necessary. The roots are not a filesystem sandbox.

Generate configuration in the format expected by each installed client:

```bash
bin/coordinator-config --client claude --allow-root "$HOME/victron"
bin/coordinator-config --client agy --allow-root "$HOME/victron"
bin/coordinator-config --client opencode --allow-root "$HOME/victron"
bin/coordinator-config --client codex --allow-root "$HOME/victron"
```

The generator prints a fragment; it does **not** install it. Optional
`--output PATH` creates a private new file and refuses overwrites. Merge only
the intended entry, preserving unrelated settings and checking project/user
precedence. Typical user destinations for the reviewed clients are:

- Claude: `~/.claude.json`, `mcpServers.fcc-harness`, string `command` plus `args`.
- agy: `~/.gemini/config/mcp_config.json`, the same command/args object format.
- OpenCode: `~/.config/opencode/opencode.json` or `.jsonc`, `mcp.fcc-harness`,
  `type: "local"` and a **command array**. Project `opencode.json` can override it.
- Codex: `~/.codex/config.toml`, `[mcp_servers.fcc-harness]`, command plus args.

The [coordinator guide](COORDINATOR.md#install-for-a-coordinator) also gives
`mcp add` commands for Claude, agy and Codex. Consult each installed CLI's help
before replacing an existing definition. Source formats are documented by
[Claude](https://code.claude.com/docs/en/mcp),
[agy](https://www.agy.dev/docs/cli/mcp),
[OpenCode](https://opencode.ai/docs/mcp-servers/) and
[Codex](https://developers.openai.com/codex/mcp).

For the `.venv` installation, explicitly select the **same absolute Python** in
every entry: make the executable `/absolute/claude-harness/.venv/bin/python`
and place `/absolute/claude-harness/bin/harness-mcp` first in its arguments,
followed by the generated pool arguments. In OpenCode these all form one command
array. Preserve the pool's recorded interpreter when updating an existing pool;
switching interpreters is a policy change, not a transparent reconnect.

Also set these non-secret environment values in each entry:

- `FCC_PYTHON`: absolute path to the reviewed FCC interpreter.
- `HARNESS_ARTIFACT_PYTHON`: absolute path to the artifact-capable interpreter.
- `PATH`: the actual required executable directories, including the selected
  Python and Claude installations and ordinary system tools. Use real absolute
  values, not a literal `$PATH` string in JSON/TOML.

Claude/agy use the entry's `env` object, OpenCode uses `environment`, and Codex
uses `[mcp_servers.fcc-harness.env]`. The generator does not add these overrides.
Do not copy the entire environment or credential values into MCP configuration.
The proxy also needs the intended `FCC_PYTHON` in the environment from which
`bin/proxy start` is run.

After reloading the parent MCP connection, inspect the definition/status with
`claude mcp get fcc-harness`, `agy mcp list`, `opencode mcp list`, or
`codex mcp get fcc-harness`. Then call `harness_capabilities` with
`{"topic":"summary"}` in that parent and discover the `workspace` profile.
`bin/harness-mcp --allow-root "$PWD" --check` only inspects the static catalog;
it does not establish a connection, validate persisted pool policy or run a task.

## 6. Run a bounded acceptance check

Start with a small, explicitly authorized read of this repository:

```bash
bin/harness run --profile workspace --model north --workdir "$PWD" \
  --only-tools Read \
  --prompt 'Read README.md. Report the distinction between worker success and independent acceptance, citing the file. Do not modify files.' \
  --timeout 180 --max-turns 6
```

This makes live provider requests and writes private run evidence. Inspect the
returned run's status, result and tool evidence, then compare its answer with
the source. A `--dry-run` checks preparation and writes a dry-run record; it
does not validate live model behavior. To test a parent's full integration, use
the [MCP submission example](COORDINATOR.md#task-contract-and-modes), retain its
job ID and idempotency key, wait with cursors, read the result, and perform the
same independent checks. Successful discovery alone is not this acceptance test.

Only record verified memory after performing actual checks. Its
[receipt contract](COORDINATOR_API.md#host-acceptance-receipts-and-verified-memory-search) is a host
attestation, not an automatic verifier. Keep logs/receipts private.

## Upgrade an existing installation

1. Record the installed Git SHA, CLI/FCC versions and parent pool configuration.
   Inspect `harness_capabilities` topic `jobs` and `bin/harness list --limit 10`.
   Stop submitting new work. Cancel queued work explicitly or let it drain;
   wait for live workers to finish. Disconnecting all parents does not cancel
   workers and leaves queued work waiting for a future connection.
2. Resolve any uncertain jobs by inspecting their targets/evidence using the
   [recovery procedure](TROUBLESHOOTING.md). Do not erase state to free a slot.
   Disconnect parent MCP processes and prevent client auto-reconnection while
   changing shared startup policy or backing up a quiescent installation.
3. Back up private state as described below. Stop the dedicated harness proxy
   with `bin/proxy stop` after runs finish; leave other FCC services alone.
4. Review `git status --short --branch` and preserve local changes. On a clean
   installation tracking approved `main`, use `git fetch origin` then
   `git pull --ff-only origin main`. Do not use this recipe on a feature branch
   to simulate merging its PR. Select the explicitly reviewed branch/revision
   when testing an unmerged build.
5. Recreate/update isolated dependencies only if their reviewed requirements
   changed. Run `bin/setup` to regenerate local paths/configurations. Repeat
   both FCC compatibility checks, start the proxy and run `doctor` for the
   selected profile/model. An old running proxy does not acquire new admission
   code merely because files changed.
6. Reload parent MCP connections with their existing matching pool policy.
   Verify discovery, one bounded task and its independent acceptance. Check
   queued jobs before allowing new submissions. Record new validation separately
   from historical results; do not rewrite `.runs`.

## Backups, relocation and rollback

Use private, access-controlled backups. Preserve `.state/coordinator` (or the
configured pool directory), `.runs`, `.state/verified-results`, referenced
acceptance files and retained edit worktrees. Worktrees depend on their source
repository's common Git metadata. Preserve source revisions/local changes and
that relationship, not just a worktree's visible files. Generated profiles and
downloaded tools can be regenerated; accounts and provider secrets need their
own protected backup process, never a Git commit.

For a complete filesystem copy, first quiesce **all** clients and workers so
neither SQLite nor evidence changes during the copy. Include any SQLite WAL and
SHM files present with the store. For a database-only online snapshot, use
SQLite's backup API or `.backup`, not a plain copy of a live `jobs.sqlite3`.
That database snapshot alone is not a restorable installation: worktree changes
and referenced evidence also need a coherent backup. Inspect the actual store
filenames before invoking external SQLite commands.

There is no automatic relocation, policy migration or state downgrade command.
The store binds the original harness path and runner interpreter; evidence also
refers to absolute paths. Running `bin/setup` after moving source fixes generated
profiles, **not** old job provenance. Preserve old paths/stores/worktrees until
their jobs are resolved and evidence retained. Reinstall the Chrome native host
for the new checkout; preserve the existing compatibility symlink until it is
no longer referenced. Deliberately creating a new pool starts a new idempotency
namespace: never replay an old operation merely because its key is absent there.

For source rollback, stop new work and quiesce first, then restore an approved
revision through the normal Git review workflow. A source revert does not undo
external actions, revert edited worktrees or guarantee old code can open new
state. Keep the backup and old installation available until compatibility has
been established; do not edit SQLite rows, delete evidence or use `git reset
--hard` as an operational recovery shortcut.

## Remove the integration

Stop new submissions, finish/cancel and inspect existing jobs, disconnect the
parent MCP servers, then remove only their `fcc-harness` definitions. Stop the
harness-owned proxy. Disabling a server entry is not worker cancellation.
If no longer needed, remove the Chrome extension/native-host registration using
its documented client/OS procedures, preserving unrelated native hosts and FCC
applications. Archive the private state and retained worktrees before deleting
a checkout; no harness uninstall command cleans up these dependencies for you.
