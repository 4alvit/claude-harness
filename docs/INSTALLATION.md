# Installation, upgrades and removal

This guide installs the local harness and connects parent clients. For ordinary
operation see [maintenance](MAINTENANCE.md); for failures see
[troubleshooting](TROUBLESHOOTING.md). Commands assume Bash on the target Mac.
Replace sample paths with real absolute paths. Never put account keys in task
files, prompts, screenshots, versioned configuration or published diagnostics.

For the optional campaign CLI and Workbench comparison/background-result features,
see [selected Odysseus ideas](ODYSSEUS_ADOPTION.md#install-upgrade-and-publish).
They add no package dependency; use the same coordinated source upgrade below
and rebuild Workbench assets when that optional UI is installed.

The [runtime/operations guide](OPERATIONS_AND_RUNTIME.md) covers the bundled
host CLIs, result-panel build, per-client runtime verification and the first
upgrade to compatibility fencing. No PhreshOS dependency is installed.

The [provider candidate catalog](PROVIDER_CANDIDATES.md) is a standalone Python
host command included with the source. It needs no provider package, API key or
FCC installation. Keep its bundled catalog and source metadata with the checkout;
candidate discovery does not configure an inference backend.

## Choose the execution backend

For an optional, separate OmniRoute experiment in FCC mode, follow
[Routing observations and gateway installation](MODEL_ROUTING.md#install-and-operate-the-isolated-pilot).
It uses an explicit private binding and a gateway-only proxy on port 18084.
Ordinary setup does not download or enable it. `claude-native` does not need it.

For optional offline text/tool inference on an Apple Silicon Mac, follow
[Local models](LOCAL_MODELS.md). It adds an explicitly downloaded, pinned
Ollama runtime and model plus a separate local-only FCC proxy. It does not
change the installation backend or replace the normal cloud model.

For a machine with only Claude Code, use [native Claude installation](NATIVE_CLAUDE.md):
`python3 bin/setup --backend claude-native --auth subscription`, followed by
`python3 bin/doctor --profile workspace`. The core requires Python 3.13+ on macOS or 3.11+ on Linux, Git
and the native CLI on macOS or Linux; do not install FCC, OpenCode or agy for
this mode. Optional Workbench initialization creates only Claude worker/planner
routes. Native `research`/`full` profiles are unavailable because their current
web adapter depends on FCC. Other optional profiles retain their own dependencies.
The same standalone guide includes the complete
[native update sequence](NATIVE_CLAUDE.md#update-or-move-a-native-installation).

The remaining full installation recipe below describes **FCC mode**. In that
mode the reviewed FCC/Python/Peekaboo requirements still apply. Native-only
upgrades still require draining/reconnecting the coordinator, but never require
starting an FCC proxy. Do not convert an existing pool's frozen backend/auth
policy in place; preserve its history and initialize a separate state directory.

## Supported and reviewed FCC environment

The complete local installation is supported and exercised on **Apple Silicon
macOS**. `bin/setup` rejects other operating systems and CPU architectures.
Linux CI runs synthetic fixtures; it does not establish Linux desktop support.
The coordinator uses POSIX process/file-lock behavior and is not a supported
Windows service or remote, multi-host scheduler.

The reviewed components are Claude Code **2.1.267**, FCC **6.19.81**, and Peekaboo
**4.5.0**. This FCC revision requires **Python exactly 3.14.10**, not any 3.14
release. The [FCC upgrade guide](FCC_UPGRADE_2026_10.md) describes the pinned
source, adapter changes, installation boundary and rollback. Git and an
authorized SSH identity are needed to clone this private repository. Node.js is
needed for browser fixtures (CI uses Node 24). Chrome,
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
[PR #4](https://github.com/4alvit/claude-harness/pull/4) added durable code
workflows, explicit stage handoffs and optional tokenizer diagnostics. Both are
merged; use the approved `main` revision, or explicitly select a reviewed
feature revision for evaluation. A pushed branch is not an installed release. See the
[changelog](../CHANGELOG.md) and [publishing workflow](DEVELOPMENT.md).

Keep the checkout at a stable path. Generated profiles, coordinator policy,
worktrees and historical evidence contain absolute paths. Moving an existing
installation needs the migration precautions below.

### Installation and development directories

Choose a stable installation path, for example `~/victron/claude-harness`,
and track the reviewed `main` revision. Keep development worktrees separate from
that installation. Preserve any existing compatibility symlinks during a
planned migration; do not infer an installation path from a worktree name.

Run operator commands from the working installation unless deliberately testing
a separate checkout. Confirm the path, branch and revision before an upgrade:

```bash
cd "$HOME/victron/claude-harness"
pwd -P
git status --short --branch
git log -1 --format='%H %s'
bin/proxy status
```

Merging a PR changes GitHub. Updating this checkout changes source files.
Restarting its proxy and reconnecting parent MCP clients loads those files into
their processes. All three are separate steps. See the
[October 6 deployment record](VALIDATION.md#2026-10-06-working-installation-and-mcp-reconnection)
for the verified revision and limits of that deployment.

## 2. Provision Python, FCC and Claude Code

If an installation already has the exact reviewed FCC source and Python 3.14.10,
check its installed dependency versions before reusing its interpreter. A source
checkout with updated requirements does not update an existing environment.
The old FCC 5.15.2 environment is not compatible with the
updated adapters; create a separate environment rather than modifying it in place.
This path is an example of an existing installation, not a version guarantee:

```bash
export FCC_PYTHON="$HOME/.local/share/uv/tools/free-claude-code/bin/python"
"$FCC_PYTHON" --version
```

For a fresh, isolated environment with `uv` installed, run this **alternative**
recipe from the checkout. Use an unused `.venv` path; do not replace the Python
environment of live workers:

```bash
uv python install 3.14.10
uv venv --python 3.14.10 .venv
SETUPTOOLS_SCM_PRETEND_VERSION=6.19.81 \
  uv pip install --python .venv/bin/python -r requirements-test.txt
export FCC_PYTHON="$PWD/.venv/bin/python"
export HARNESS_ARTIFACT_PYTHON="$FCC_PYTHON"
export PATH="$PWD/.venv/bin:$HOME/.local/bin:/opt/homebrew/bin:$PATH"
```

The build-only `SETUPTOOLS_SCM_PRETEND_VERSION` value supplies the version
metadata absent from GitHub source archives. It does not bypass the archive
SHA-256 or runtime source checks. Do not export it globally. A standard venv
created with Python 3.14.10 can use the same temporary assignment before
`.venv/bin/python -m pip install -r requirements-test.txt` instead.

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
the reviewed upstream [provider setup](https://github.com/Alishahryar1/free-claude-code/blob/fd1879d08f12abce3dfb5d7e0a1372feca2497af/README.md#choose-a-provider):
configure `OPENROUTER_API_KEY`. On a **new** FCC installation, also select an
eligible reviewed OpenRouter model (for example,
`open_router/cohere/north-mini-code:free`) before Validate/Apply; the fresh FCC
default is an unrelated NVIDIA NIM route. Leave fallbacks empty for this new
configuration. Preserve unrelated general routing on an existing shared FCC
installation. FCC keeps its managed settings in `~/.fcc/.env`.
The harness reads existing settings without migrating
them; keep this file private. Parent-client login is a separate configuration.

The harness proxy binds to **18082**, independently of the normal FCC service
on **8082**. It constructs only the inference runtime; it does not start FCC
Code, an Admin UI, messaging services or the shared FCC database. It exposes
`GET /_harness/status` for ownership diagnostics, `/health` (GET/HEAD/OPTIONS),
and POST `/v1/messages` and `/v1/messages/count_tokens`. The adapter reads
existing managed settings without migrating or writing them. Its per-run reviewed
route and empty fallback list override saved general-purpose FCC routing for harness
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

When deliberately preserving an existing uv-managed FCC environment, inspect
an additive dependency plan before installing the optional backend:

```bash
uv pip install --python "$FCC_PYTHON" --dry-run -r requirements-tokenizers.txt
uv pip install --python "$FCC_PYTHON" -r requirements-tokenizers.txt
bin/fcc-harness-client --harness-check
bin/fcc-vision-server check
```

Run the second command only after inspecting the plan. The verified October 6
upgrade added the pinned backend and six missing dependencies without replacing
existing package versions; both FCC fingerprint checks still passed. This is
an observed additive installation, not permission to upgrade FCC or ignore a
different dependency plan. Follow the explicit asset fetch/status commands above
and restart the drained proxy afterward. Both tokenizer statuses should be
`ready`, with `tokenizer_exact_request: false`.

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
writes `.state/peekaboo.json`, and generates ignored `mcp*.json` files for the
selected profiles in this checkout. It does not install Python/FCC/Claude/Chrome, sign in to services,
grant permissions or install a login service. Do not substitute an unreviewed
Homebrew Peekaboo build for the pinned local binary.

Worker MCP files use a [strict local-stdio format](WORKER_CONFIG.md). The runner
and doctor use one validated snapshot per operation; unexpected fields, remote
transports, duplicate JSON keys and unsafe file types are rejected. Parent
client registrations have their own format and are not worker profile files.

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

For artifacts using the FCC wrapper, persist `HARNESS_ARTIFACT_PYTHON` with the
absolute path of the qualified interpreter above. Otherwise that wrapper defaults to the user's bundled Codex Python under
`~/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3`.
That fallback is a location, not a guarantee of current dependencies. Do not
modify Codex's bundled environment to repair Harness. Select a separate
application-owned environment with the reviewed libraries instead. The artifact
adapter reports the selected executable and dependency versions; document/image
operations reject versions below the reviewed Pillow 13.0.0 and pypdf 7.4.0
baseline. Passing that baseline is not a claim that every dependency is free of
vulnerabilities.

The pypdf 7.1.0 release includes the object-stream offset fix documented in
[GHSA-59jv-x5x2-gg4c](https://github.com/py-pdf/pypdf/security/advisories/GHSA-59jv-x5x2-gg4c)
(affected: below 7.0.0; upstream also documents a backport). This adapter's
reviewed baseline is 7.4.0, rather than a claim that every 7.x release has been
tested. ReportLab remains at the separately reviewed 4.5.1 test pin; its major
migration requires its own compatibility review.

**Source updates do not upgrade an installed artifact interpreter.** Prepare a
separate application-owned environment, install the reviewed document packages
(the exact package names and versions are in `requirements-test.txt`), and
qualify it before selecting it in profiles. That requirements file also contains
FCC/test-only dependencies; it is not a minimal artifact-runtime installer.
Do not update the PR-repair container's FCC manifest as a substitute: it does
not install the document runtime. Keep previous PDF fixtures and run, using the
new interpreter with `HARNESS_ARTIFACT_PYTHON` set to that same absolute path:

```sh
/absolute/path/to/qualified/python -m unittest discover -s tests -p 'test_artifact_runtime.py' -v
/absolute/path/to/qualified/python -m unittest discover -s tests -p 'test_dependency_compatibility.py' -v
/absolute/path/to/qualified/python -m unittest discover -s tests -p 'test_pdf_security_compatibility.py' -v
/absolute/path/to/qualified/python -m unittest discover -s tests -p 'test_artifacts.py' -v
```

These use local synthetic files, not production PDFs or provider requests. The
security fixture has only two compressed objects, is below 2 KiB and exercises
valid, repeated and decreasing offsets; it does not reproduce a large-memory
attack. The parser cases run in time/CPU-bounded children (and address-space
bounded children on Linux). A skipped optional dependency test is not evidence
of compatibility. Confirm the chosen interpreter reports `compatible: true`,
then restart only the consumers deliberately selected for that environment.
A source merge, passing CI or an old image receipt is not runtime rollout proof.

For a durable FCC worker-specific setting, set
`mcpServers.artifacts.env.HARNESS_ARTIFACT_PYTHON` in each generated profile that
contains artifacts (`mcp.artifacts.json` and `mcp.full.json`). Use the same
absolute path in the parent MCP environment for diagnostics and direct CLI
calls.

Generated `claude-native` profiles invoke Python directly. Set
`mcpServers.artifacts.command` in `mcp.artifacts.json` to the qualified
interpreter and preserve the `artifacts/artifacts_mcp.py` script argument.
Setting only `HARNESS_ARTIFACT_PYTHON` cannot change that direct command;
native mode does not support `full`. From the checkout, check this runtime with
`/absolute/path/to/qualified/python artifacts/artifacts_mcp.py check`.

JSON values must contain expanded paths, not `$HOME` or `~`. The doctor checks
the selected profile's command and environment; start fresh artifact workers
to load a changed runtime. Keep these local
configuration files private; record and reapply this deliberate override if
setup regenerates them. Do not regenerate an existing coordinator pool to
change the artifact interpreter.

Before replacing packages in a shared FCC environment, stop submissions and
drain **every** process using it, including its proxy children, Workbench and
parent MCP clients. Capture the environment itself for rollback, not only a
package list. Qualify the patched environment with dependency validation and
synthetic PDF/PNG fixtures, then restart consumers. An old backup may restore
known vulnerable dependencies; it is recovery material, not an approved runtime
for processing new inputs. See [dependency troubleshooting](TROUBLESHOOTING.md#source-requirements-are-patched-but-the-runtime-is-not).

PDF rendering additionally needs Poppler's `pdftoppm` in a supported standard
directory and a supported Unicode font. `artifacts/artifacts-mcp check` diagnoses
these base prerequisites. Read the [artifact limits](../artifacts/README.md).
Explicit DOCX/PPTX-to-PDF conversion and XLSX recalculation additionally require
[LibreOffice configuration](OFFICE_DELIVERY.md); they are not performed by an
ordinary inspection or range read.

[Native editable presentations](NATIVE_PRESENTATIONS.md) use the same artifact
runtime and its existing `python-pptx`/`openpyxl` libraries. Charts retain an
embedded literal-data workbook; tables and text remain editable. No template
download, Office GUI automation or new package is required. Creation and data
inspection can use a text-only model; adding `artifact_render_pdf` requires an
image-capable route. Conversion/rendering and actual visual acceptance remain
separate from creating a valid PPTX.

[Structured diagrams](DIAGRAM_LAYOUTS.md) extend the existing `artifact_diagram`
tool with `grid`, `sequence`, `deployment` and `changes` layouts. They produce
static SVG/HTML from supplied relationships using local Python code. Do not
install Graphviz, Inkscape or a remote renderer for these layouts. A saved
artifact's structural metadata does not establish that its layout was reviewed.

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

Keep the two Python roles distinct. `FCC_PYTHON` selects the installed FCC
package for the worker launcher/proxy. The Python that starts `harness-mcp`
becomes part of the coordinator's recorded runner command. They may be
different executables. `COORDINATOR_PYTHON` in these guides is only a shell
variable naming that recorded executable; the harness does not read it as an
environment setting. Use it explicitly when invoking host coordinator CLIs.
Inspect the existing [pool policy](TROUBLESHOOTING.md#shared-clients-report-a-different-startup-policy)
before choosing it. Do not run a fresh `init` against an existing pool to change
its interpreter or erase a mismatch.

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

### Move selected services to an isolated Python environment

Create and qualify the new environment before changing live selectors. A fresh
installation from the reviewed requirements is different from an offline copy
of an existing package tree with selected verified wheels applied: record which
method was used. For an offline copy, preserve package data and `.dist-info`,
use independent files, verify dependency consistency and import origins, and
do not copy old console-script shebangs or use `--system-site-packages`.
Keep the underlying Python installation required by the new environment.

Inventory all persisted selectors; changing a shell export alone is insufficient:

- Set `FCC_PYTHON` for the owned proxy and every FCC worker launcher. Reporting
  has its own `HARNESS_REPORTING_PYTHON` selector and must be reviewed too.
- Select the artifact interpreter through its wrapper's `HARNESS_ARTIFACT_PYTHON`
  or its direct Python `command`, as described above. Generated evidence,
  semantic and REA profiles may also have an explicit Python `command`; review those
  commands and the corresponding entries in `mcp.full.json` individually.
- Workbench provider jobs inherit a deliberately small environment. Put the
  intended selectors in the explicit `providers.fcc.env` and
  `providers.fcc-planner.env`; service-level exports alone are discarded by the
  job launcher. Terminal commands need their own reviewed launcher environment.
- An installed Workbench service and desktop launcher capture an absolute
  interpreter. Update those deliberately if moving the Workbench process;
  `HARNESS_PYTHON` only affects launches which actually read that setting.
- Preserve the coordinator's recorded `runner_command` identity, state paths,
  task history and pools. The coordinator interpreter, FCC package interpreter
  and artifact interpreter are separate roles; migrating one does not require
  reinitializing the others. Review saved scheduler and parent MCP environments.

Drain the services being migrated, preserve their configuration for rollback,
apply only the reviewed selector changes, then restart and check actual import
origins plus a bounded synthetic task. Leave unrelated users of the old shared
environment untouched and record any unresolved advisories there. A successful
Harness migration does not make that old environment patched.

After reloading the parent MCP connection, inspect the definition/status with
`claude mcp get fcc-harness`, `agy mcp list`, `opencode mcp list`, or
`codex mcp get fcc-harness`. Then call `harness_capabilities` with
`{"topic":"summary"}` in that parent and discover the `workspace` profile.
`bin/harness-mcp --allow-root "$PWD" --check` only inspects the static catalog;
it does not establish a connection, validate persisted pool policy or run a task.

### Reconnect the parent MCP client

Use this sequence after installing the server, changing its source or seeing
`Transport closed`. First let active work finish or inspect/cancel it explicitly;
disconnecting a parent does not stop detached workers.

1. In the Codex desktop app, open **Settings → MCP servers** and locate
   the existing **fcc-harness** entry.
2. Switch that entry **off**, then **on**. Keep its command, allowed roots,
   state directory and interpreter unchanged. Do not delete and re-add it.
3. In the same chat, call `harness_capabilities` with this argument object:

   ```json
   {"topic": "summary"}
   ```

4. Confirm a successful tool reply containing `continue_browser_from`,
   `handoff_from`, `max_handoff_utf8_bytes: 12288`, `candidate_id` and `workflow`.
   These fields distinguish this implementation from the earlier catalog;
   the unchanged server version string alone does not prove a refresh.
5. If a job already exists, call `harness_result` with its saved job ID before
   considering another submission. The job/result should remain available.
   For first-use acceptance, follow the [three-row MCP walkthrough](examples/post-upgrade/README.md).

The off/on sequence was verified on this Mac on 2026-10-06. Its interface had
**no Restart button**. Some app versions or
[official configuration instructions](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)
mention Restart; do not require that label when the server toggle is available.
Success is the new tool response, not the switch position or an assumed menu.

For Claude CLI, agy and OpenCode, reconnect the server using that client's
available controls or reopen the parent CLI session, then perform the same
discovery/result checks. This deployment did not establish their GUI labels.
If the tool controlling the desktop refuses access to the parent application,
ask the user to perform the off/on step; do not try another UI channel to bypass
the restriction. A fresh standalone MCP test proves server readiness, but does
not prove that an already-open chat has reconnected.

## 6. Run a bounded acceptance check

Start with a small, explicitly authorized read of this repository:

```bash
bin/harness run --profile workspace --model north --workdir "$PWD" \
  --only-tools Read \
  --prompt 'Read README.md. Explain worker success versus independent acceptance, citing the file. Do not modify files. Finish by calling mcp__reporting__report_result with the observed outcome, evidence, changes and blockers.' \
  --timeout 180 --max-turns 6
```

This makes live provider requests and writes private run evidence. Inspect the
returned run's status, result and tool evidence, then compare its answer with
the source. A `--dry-run` checks preparation and writes a dry-run record; it
does not validate live model behavior. To test a parent's full integration, use
the [MCP submission example](COORDINATOR.md#task-contract-and-modes), retain its
job ID and idempotency key, wait with cursors, read the result, and perform the
same independent checks. Successful discovery alone is not this acceptance test.
For a small result the host can calculate independently, use the
[step-by-step post-upgrade MCP example](examples/post-upgrade/README.md).

Only record verified memory after performing actual checks. Its
[receipt contract](COORDINATOR_API.md#host-acceptance-receipts-and-verified-memory-search) is a host
attestation, not an automatic verifier. Keep logs/receipts private.

## Upgrade an existing installation

### Step 1: record identity and finish existing work

Use the working installation path above. Record its Git SHA, CLI/FCC versions
and [recorded pool policy](TROUBLESHOOTING.md#shared-clients-report-a-different-startup-policy).
Inspect `harness_capabilities` topic `jobs` and `bin/harness list --limit 10`.
These are bounded recent lists, not proof that the whole store is idle: inspect
all active/queued work in each configured pool before maintenance. Stop new
submissions and wait for workers to finish, or explicitly cancel and inspect
them. Resolve uncertainty through the documented recovery procedure.

If a workflow driver is active, retain its workflow ID, stop driving new stages
and inspect `execution_may_be_live` and `host_checks_may_be_live`. A driver
interrupt is not worker cancellation. Never infer that a missing process means
an external action did not happen, or rewrite historical evidence to mark it done.

If Workbench is installed, also record its service's checkout, Python interpreter
and state directory, and the Mac app's launcher path. They can point to a different
worktree from the current shell. Use the [Workbench inventory and relocation
procedure](WORKBENCH.md#upgrade-or-relocate-an-existing-macos-service). Stop new
Workbench submissions and inspect its active/queued jobs and plans separately.

### Step 2: disconnect, stop and back up

Disable `fcc-harness` in every connected parent and prevent automatic
reconnection during maintenance. Verify this precondition before changing source:
an idle parent still has a live stdio server that can reconcile jobs in its shared
pool. Updating checkout files or connecting one fresh client does not replace
those already-loaded processes. This procedure requires a maintenance window;
it does not provide a zero-downtime upgrade.

Inventory the coordinator processes and their parent PIDs before disconnection,
then repeat the inventory after disabling the entries:

```bash
ps -axo pid=,ppid=,lstart=,command= | rg '[/]bin/harness-mcp([[:space:]]|$)'
```

Match each process's installation path, parent client and configured state
directory to the pool being upgraded, including entries that use its default
state directory. Adapt the filter if a configured launcher uses a different
command; an empty match by itself does not establish a clean stop. Every matching
old server must have exited, and no parent must recreate it while maintenance is
in progress. This inventory is not a
loaded-code version check: a process can still run old Python modules from a
path whose files have changed. If you cannot account for all pool readers or
verify that they stopped, record that the precondition is unmet and complete
disconnection before proceeding. Do not infer a clean stop from an empty job
queue, a UI toggle alone or one successful new connection.

Only after work is quiescent and all relevant parent servers have stopped:

```bash
bin/proxy stop
```

This stops only the owned proxy on 18082. Follow the
[backup procedure](#backups-relocation-and-rollback) for state, evidence and
Git/worktree relationships. Keep the backup outside the checkout and private.
Do not copy a live SQLite database as if it were a coherent backup.

For an installed Workbench service, also stop it through its existing checkout
before changing that checkout's source or UI assets. Set `workbench_state` to
its recorded state directory; the value below is the default, not a new instance:

```bash
workbench_state="$HOME/.local/state/harness-workbench"
/absolute/current/workbench-checkout/bin/workbench-service stop --state-dir "$workbench_state"
```

Replace the checkout path before running the command. The macOS helper controls
one fixed per-user service; `--state-dir` does not select a second service label.
Stopping disables launchd's automatic restart and preserves state and tmux
sessions. Graceful shutdown cancels running supervised jobs; finish or explicitly
cancel and inspect them first. Queued work remains eligible on the next start.
Back up the existing Workbench state, including `config.json`, while stopped.
For a foreground or Linux installation, use its existing service lifecycle instead.

### Step 3: install the approved main revision

Confirm that local source is clean and the intended PR is merged. For a clean
checkout on `main`:

```bash
git status --short --branch
git fetch origin
git merge --ff-only origin/main
git log -1 --format='%H %s'
```

Stop if the branch has diverged; do not force-reset it. If this installation is
still on an old feature branch whose PR has merged, preserve its branch and
private state, verify `git status` is clean, then select `main` with
`git switch main` before the fast-forward. If `main` does not yet exist locally,
use `git switch --track -c main origin/main`. If another worktree owns `main`,
inspect that checkout rather than overriding the ownership guard. The October 6
upgrade moved from the merged coordinator feature branch to `main` this way.

### Step 4: prepare dependencies and restart services

Review changed requirements. FCC 6.19.81 requires a separate Python 3.14.10
environment and the build-only version metadata shown in Step 2 above. Read the
[FCC upgrade guide](FCC_UPGRADE_2026_10.md) before switching from FCC 5.15.2.
Preserve the coordinator's interpreter identity.
Install only the intended optional tokenizer backend/assets using the
[tokenizer setup](#optional-offline-model-tokenizers), if desired. Reusing an
already configured FCC installation does not require replacing its package,
credentials or unrelated routing.

```bash
bin/setup
bin/fcc-harness-client --harness-check
bin/fcc-vision-server check
bin/tokenizers status north
bin/tokenizers status nemotron
bin/proxy start
bin/proxy status
bin/doctor --profile workspace --model north
```

The tokenizer status commands apply when that optional feature was installed;
otherwise record the explicit fallback. Both FCC checks must remain compatible.
`proxy start` preserves an already-running owned process, so it cannot replace
the preceding stop/start sequence. `doctor` must report `profile_ready: true`
for the selected profile. Readiness of unrelated default profiles is separate.

If Workbench's installed service already points to this upgraded checkout,
rebuild its UI while it is stopped, then start the existing service with the same
state directory recorded in Step 2:

```bash
(
  set -e
  cd workbench/ui
  npm ci --ignore-scripts
  npm run check
  npm run build
)
```

After the build succeeds:

```bash
bin/workbench-service start --state-dir "$workbench_state"
bin/workbench doctor --state-dir "$workbench_state" --json
```

Run the start command only after a successful build. `start` does not replace an
already-running service; the earlier stop is required. If the service or Mac app
points to another checkout, follow [deliberate relocation](WORKBENCH.md#upgrade-or-relocate-an-existing-macos-service)
instead of assuming these commands retarget it. Reload browser tabs after startup
and inspect the result panels. Workbench health and built assets do not prove that
parent MCP connections have refreshed.

### Step 5: reconnect and verify actual execution

Re-enable every parent entry sharing the pool and follow
[off/on reconnection](#reconnect-the-parent-mcp-client). Account for all of the
entries disabled in Step 2 before resuming submissions; leave unused clients
disabled until they can reconnect to the upgraded installation. In **each actual
parent session**, call `harness_capabilities` with `{"topic":"runtime"}`. Require
`runtime.source_matches_loaded`, `runtime.pool_compatible` and
`runtime.mutation_allowed` to be true, and `compatibility_version` and
`pool_compatibility_version` to match the reviewed epoch (currently `1`). Compare
`source_root`, `source_revision` and `loaded_source_sha256` with the intended
installation; record each connection's `instance_id`, `pid` and `started_at`.
`current_source_sha256` must equal `loaded_source_sha256`. Old summary fields
alone cannot establish that the runtime guard is loaded, and
`legacy_participants_fenced: false` is expected: old processes are not fenced
retroactively. Retrieve retained jobs, then perform the
[three-row acceptance example](examples/post-upgrade/README.md), which includes
the installation fingerprint baseline and bounded operation discovery.
Inspect the observed reads, structured report, arithmetic and unchanged input.
For code delivery, follow the [complete workflow example](examples/code-workflow/README.md).
Neither example is run merely by upgrading source.

Record the installed SHA, preserved pool policy, proxy readiness, current-chat
discovery and acceptance evidence separately from historical `.runs`. A passing
standalone server check followed by `Transport closed` in the chat means the
installation is ready but that chat still needs reconnection.
If desktop automation is denied access to the parent app, its owner must perform
the off/on step manually. Report that connection as unverified until a tool call
succeeds in the same chat. For mixed-version symptoms, see
[task-evidence mismatch after an upgrade](TROUBLESHOOTING.md#after-an-upgrade-old-and-new-coordinators-share-a-pool).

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

Do not archive `.state` blindly: it can contain tens of gigabytes of downloaded
model weights, a complete gateway checkout, and tokenizer caches. Keep these
reproducible assets separate from irreplaceable state. `bin/harness-backup-plan`
prints a manifest without changing files, stopping services, downloading assets,
or contacting a provider. It excludes only:

- GGUF weight blobs for which you explicitly supply a retained copy **outside**
  the backed-up clone. Both copies must match the full supplied SHA-256. Custom
  imported models need their original GGUF or another verified retained copy;
  their filename or a former download URL alone is insufficient.
- The pinned OmniRoute checkout, only if its origin/revision match and it has no
  edited, untracked, ignored, hidden-index, custom-ref/config/hook, unreachable
  Git-object, or linked-worktree state to preserve. An installed build inside
  that checkout makes it ineligible; it is kept, not silently discarded.
- The exact tokenizer files whose hashes and sizes match the pinned registry.
  Unknown or changed files in the same directory remain included.

The tool keeps model configuration, small manifest/metadata blobs, coordinator
databases, `.runs`, evidence, Git metadata/stashes, and other state. It does not
classify arbitrary large files as disposable. When a model lacks a verified
restore copy, planning identifies it and verification blocks the archive. Use
`--include-model-weights` only when you deliberately want those weights in this
backup. This explicit exception prevents silently creating another huge copy.

For a quiescent, clean primary clone with a real `.git` directory, the following
Bash procedure creates a reviewed manifest, verifies it again immediately before
archiving, and consumes its exact exclusions. It does not establish quiescence
for you. Preserve uncommitted/untracked source separately and complete Step 2
first, including the scheduler, Workbench, external pools, and all their writers.
Adjust the external-state paths to the actual installation; omit a flag only if
that component is not configured. A missing configured directory fails final
verification. Add one `--model-copy` argument per model weight before running:

```text
--model-copy FULL_64_CHARACTER_SHA256=/absolute/path/to/retained-model.gguf
```

The retained copy must remain available after the upgrade. This is a compact
upgrade-state backup, not a self-contained disaster-recovery backup of models.
Hashing large weights takes time but does not make another copy.

```bash
(
  set -euo pipefail
  umask 077
  test -d .git
  test -z "$(git status --porcelain)"
  mkdir -p "$HOME/.local/state/claude-harness/backups"
  backup_dir="$(mktemp -d "$HOME/.local/state/claude-harness/backups/upgrade.XXXXXX")"
  # Add the --model-copy arguments described above to this command.
  bin/harness-backup-plan create --root "$PWD" \
    --external-state workbench="$HOME/.local/state/harness-workbench" \
    --external-state schedules="$HOME/.local/state/claude-harness/schedules" \
    --external-state schedule-config="$HOME/.config/claude-harness/schedules" \
    --external-state telegram="$HOME/.config/claude-harness/telegram" \
    > "$backup_dir/EXCLUDED-REPRODUCIBLE-DATA.json"
  # Review excluded, retained, and external_state in this JSON first.
  # Stop here if the declared restore sources or state paths are wrong.
  bin/harness-backup-plan verify "$backup_dir/EXCLUDED-REPRODUCIBLE-DATA.json" \
    --output-dir "$backup_dir" \
    > "$backup_dir/exclusions.txt"
  python3 - "$backup_dir" <<'PY'
import json, pathlib, subprocess, sys
directory = pathlib.Path(sys.argv[1])
plan = json.loads((directory / "EXCLUDED-REPRODUCIBLE-DATA.json").read_text())
subprocess.run([
    "tar", "--exclude-from=" + str(directory / "exclusions.txt"),
    "-czf", str(directory / "private-state.tar.gz"), *plan["archive_roots"],
], cwd=plan["root"], check=True)
for name, state in plan["external_state"].items():
    subprocess.run([
        "tar", "-czf", str(directory / (name + "-state.tar.gz")),
        "-C", state["path"], ".",
    ], check=True)
PY
  git archive --output="$backup_dir/source.tar" HEAD
  git rev-parse HEAD > "$backup_dir/source-commit.txt"
  printf 'Private backup: %s\n' "$backup_dir"
)
```

Run `create` as a separate read-only preview first if you need to choose restore
copies. The final `verify` rehashes files and rechecks source/Git state; a stale
or edited manifest fails instead of silently enlarging or weakening the backup.
Keep the manifest with the archives. Never treat its
`quiescence_verified: false` or `complete_installation_backup: false` fields as
successful backup certification. Check archive exit statuses and contents, and
exercise restoration into an isolated location before relying on them.

Preserve the external scheduler's database, occurrences, evidence snapshots,
reconciliation receipts, Telegram outbox/cursor, and schedule configuration as
one coherent stopped-state capture. Preserve Telegram configuration/token files
privately as well. A backup made before these components were installed cannot
restore their later queues or delivery history. Clearing either store to make an
old snapshot appear current can replay actions or send duplicate messages.

The October 24, 2026 cleanup removed only verified model copies, the pinned
gateway source, and tokenizer copies from one old upgrade backup; it preserved
the restore manifest and irreplaceable state. Its logical size fell from about
38.2 GB to 136 MB. APFS clones share storage blocks, so the actual free-space gain
can be much smaller. Measure available disk space separately; archive file sizes
are not a promise of reclaimed physical space.

An external pool, external source repository or linked worktree needs its
referenced files and common Git directory backed up too. A worktree's `.git`
file alone is insufficient. Credentials outside this checkout remain subject
to their own private backup process; do not print them or add them to source.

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

## Optional browser interface

After installing the harness, see [Harness Workbench](WORKBENCH.md) for persistent
browser terminals, separate Git workspaces, supervised native CLI jobs and the
optional macOS background service. This interface is separate from the MCP
coordinator; installing it does not reconnect or replace an existing MCP server.

The optional [plan workflow](WORKBENCH_PLANS.md) uses the existing configured
providers; it does not add an MCP server to worker startup. After installing
these source changes, rebuild the browser assets and restart the Workbench
HTTP service. Existing native jobs must finish or be cancelled and inspected
before upgrading; restarting this UI does not refresh the separate harness
proxy or a parent's MCP connection.

For [virtual environments](WORKBENCH_VM.md), install Lima separately on macOS:

```bash
brew install lima
limactl --version
```

The reviewed local version is 2.2.0. Creating the first VM downloads a pinned
Ubuntu image, guest packages and OpenCode; installing Lima alone does not create
one. VMs use a private Workbench namespace, not existing Lima/Colima instances,
and do not receive the owner's FCC/agy credentials. The source repository must
have a committed `HEAD` and pass the 20 MiB snapshot limits. The Linux SSH
procedure remains a host deployment and does not install the Mac VZ backend.

## Optional scoped capabilities

The bundled [project-onboarding recipe and skill](PROJECT_ONBOARDING.md) need no
additional package or provider. Select them explicitly after the normal source
upgrade and coordinator reconnection. `python3 bin/context-observation --run-dir /absolute/path/to/.runs/RUN_ID` is a separate read-only host command for retained
usage observations; it also needs no installation beyond the supported Python
runtime. See [usage and limits](LEARNHARNESS_ADOPTION.md).

The optional `reverse` profile uses pinned REA 6.9.0 for static JavaScript/Electron analysis. It requires Node.js 22.23.4+ in the 22.x line, 24.22.1+ in the 24.x line, or 26.12.1+. Run `bin/setup-rea` (or `bin/setup-rea --direct` when npm must bypass proxy settings), then regenerate profile files with `bin/setup`. To use a private Node installation, first save its absolute executable path with `bin/rea-engines configure --node-path /absolute/path/to/node`; the helper places that executable's directory first in `PATH` while running npm, and the REA adapters use the same configured Node binary. Existing installations require the coherent coordinator restart described above. See [REA installation, architecture, test prompts and troubleshooting](REVERSE_ENGINEERING.md).

For the broader pinned REA catalog, select the separate `reverse-extended`
profile with `python3 bin/setup --profile reverse-extended`, then run
`python3 bin/doctor --profile reverse-extended`. It shares the pinned npm package
but loads schemas and upstream guides only when requested. Its execution tool
requires an `act` job and may operate on applications, processes and networks;
it is not the static profile's captured-input boundary. Engine installation
remains separate. The [extended REA guide](REA_EXTENDED.md) covers native-only
setup, private operator configuration, recipes and troubleshooting.

After upgrading, run `bin/setup` to generate `mcp.semantic.json`,
`mcp.headless.json` and `mcp.evidence.json` as well as the existing profiles. They
are local absolute paths, not portable files to commit. Restart parent MCP connections after
upgrading the coordinator so its new `skills`/`recipe` fields are discovered.
The coordinator still has five tools and uses the same durable state/pool.

[Retained evidence search](EVIDENCE_SEARCH.md) requires no additional package.
Its `evidence` profile exposes three text-only tools for bounded UTF-8 snapshot
indexing, literal search and byte-page retrieval. The runner supplies the task
workdir and current run artifact directory; the private store remains with that
run. It does not intercept every tool response or load whole logs into the
initial prompt. Check the manual adapter and generated worker environment:

```bash
evidence/evidence-mcp check
bin/doctor --profile evidence --model north
```

Generated evidence commands pin `FCC_PYTHON` from setup, or setup's interpreter
when that variable is absent. `HARNESS_EVIDENCE_PYTHON` applies only to the manual
wrapper: an invalid explicit override fails, and fallback is available only
when it is unset. See the [interpreter rules](EVIDENCE_SEARCH.md#installation-and-capability-selection)
before diagnosing a difference between a manual check and a worker launch.

Coverage-aware responses require the updated evidence adapter and selected
`instructions/evidence.md` from the same checkout. After the normal upgrade,
start a new worker and run the [coverage fixtures](examples/evidence-coverage/README.md).
No package or snapshot migration is needed. Existing snapshots remain readable,
but a new evidence-server process starts new coverage counters; old transcripts
do not gain coverage fields retroactively. A published commit does not update
an already running worker or coordinator.

Receipt-backed report verification additionally requires the updated runner,
`lib/run_reports.py`, `lib/evidence_receipts.py` and reporting adapter from that
same revision. New evidence-selected runs retain `.evidence-receipts` alongside
snapshots and advertise required `evidence_claims` in the reporting tool.
Preserve both stores, the reporting context and original transcripts together
in backups. No new package or daemon is required; historical runs are not
backfilled. Follow the [verification walkthrough](examples/evidence-verification/README.md)
after a coherent upgrade and record live acceptance separately from readiness.

Optional [evidence task contracts](EVIDENCE_TASK_CONTRACTS.md) also require
`lib/evidence_task_contracts.py` and the updated coordinator operation schema
from that same revision. They add no dependency or setup service. After
reconnecting, inspect `coordinator.submit` through the actual parent's
`harness_capabilities` operation discovery and confirm `evidence_contract` is
present. Direct runner help must show `--evidence-contract`. Preserve each run's
private `evidence-contract.json` together with its reporting context, snapshots
and receipts; do not attach a new contract to historical runs. The guide includes
a small generated input and matching hash for a fresh bounded acceptance check.

The maintained `evidence-diagnosis`, `native-presentation`, `structured-diagram`
and `review-spec` recipes need no additional parent MCP tools. Discover them
with `harness_capabilities` using `{"topic":"recipes","limit":10}` after
reconnecting existing clients. The `review-spec` recipe loads the local
[`spec-conformance` skill](../skills/spec-conformance/SKILL.md) only for the
selected task. It compares numbered requirements and declared provider behavior
against an explicit candidate; it does not automatically discover every
requirement, run tests with a read-only catalog, or accept its own findings.
See [focused delivery recipes](TASK_RECIPES.md#focused-evidence-review-and-document-recipes)
for complete submission examples and smaller tool subsets.

The [ARTEMIS Android adapter](ARTEMIS.md) is separately installed and configured for one explicit target. It is excluded from default setup and `full`; choose `--profile mobile-observe` or `--profile mobile` only when needed. Its lifecycle never changes global MCP registrations or automatically provisions an Android device.

Install only the optional runtimes you intend to use:

- [Serena and language servers](SEMANTIC.md#install): set `SERENA_EXECUTABLE`
  and `SERENA_LANGUAGE_PATH` in the coordinator process environment.
- [Headless Playwright](HEADLESS_BROWSER.md): install the pinned package and
  Chromium shell before use; configure exact allowed origins in
  `CLAUDE_HARNESS_HEADLESS_ORIGINS`. Do not supply a personal browser profile.
- [LibreOffice](OFFICE_DELIVERY.md#optional-libreoffice-installation): set
  `HARNESS_SOFFICE` to the installed executable for explicit conversion and
  recalculation. Existing artifact operations still work without it.

These variables belong in the host/client launch environment, never in prompts,
skills or arbitrary worker arguments. Reuse the same environment across clients
sharing one coordinator pool. Generated MCP config does not install runtimes or
copy authentication. Run the relevant fixture before claiming live readiness.

Persist the variables on each existing parent entry:

- Codex: `[mcp_servers.fcc-harness.env]` in `~/.codex/config.toml`.
- Claude CLI and AGY: the `env` object of `mcpServers["fcc-harness"]`.
- OpenCode: the `environment` object of `mcp["fcc-harness"]`.

Use the absolute paths from the component installation guides and the same
values in every client. Preserve the entry's command, arguments, `PATH`, state
directory and concurrency settings: changing the interpreter can conflict with
the pool's recorded runner identity. Reconnect already-running clients after
editing; a terminal export does not update a running desktop process. Per-server
`env` in generated worker profiles is supported by the runner and `doctor`, but
`bin/setup` regenerates those files, so parent configuration is the persistent
location. Leave headless origins unconfigured until selecting an authorized
application, then configure only its required exact origins before using that
profile.

`bin/doctor --profile full --only-tools Read --model north` checks the selected
text task's requirements; selecting a broad profile alone does not imply that a
narrow task needs every optional backend. `doctor` continues to report the
existing profile diagnostics separately. Full-profile readiness without a tool
subset includes the new optional backend requirements.

## Terminal task console

The source checkout includes `bin/harness-console`; it needs no JavaScript
bundle or separate terminal package. `watch` can inspect native or FCC runs.
The read-only `run` workflow needs the FCC evidence profile, a current explicit
temporary-model lease and a matching running proxy. See [console setup and
examples](CONSOLE.md). For existing installations, install the runner, console,
retry controller and liveness store from one tested revision using the normal
upgrade procedure; copying only the launcher is insufficient.

## Optional recurring task service

[Recurring tasks](RECURRING_TASKS.md) adds a separate host store and optional
macOS launchd/Linux user-systemd timer. Create a reviewed job, test one occurrence,
and then install the timer with explicit store and optional Telegram config paths.
Keep credentials in private files, not service environment blocks. Stop this timer
as well as Workbench and MCP clients before changing its recorded checkout.

## Optional visual-asset commands

[Visual assets](VISUAL_ASSETS.md) use Python 3.11+ without extra packages.
[Higgsfield jobs](HIGGSFIELD.md) are a separate experimental operator adapter.
Setup does not install its CLI, authenticate, upload assets or spend credits.
