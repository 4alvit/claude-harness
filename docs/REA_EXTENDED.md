# On-demand REA application investigation

The optional `reverse-extended` profile makes the pinned REA operation catalog
available to FCC and native Claude workers when a task needs it. It supports
discovery for native binaries, JavaScript/Electron, Android/managed artifacts,
firmware and runtime investigation through the operations actually present in
REA **6.8.0**. It does not install every analysis engine or prove that every
operation works on the current host.

The maintained [reverse-engineer-anything skill](../skills/reverse-engineer-anything/SKILL.md)
is a short entry point. The bundled upstream skill is version **49**, matched
to the pinned package. The upstream repository's moving `main` may describe
newer operations. A skill is guidance; executable capabilities come from the
installed catalog and engine dependencies, not from copying a Markdown file.
The reviewed contract pins 229 operation names, the complete catalog hash and
eight bundled guide hashes, six prompt names and the prompt catalog/source hashes in `reverse/extended-contract.json`; the large
upstream schemas are retrieved from the installed package on demand.

For a narrower native protocol workflow, use the opt-in
[AceStream study profile](ACESTREAM_PROTOCOL_STUDY.md). It pins Ghidra and adds
an inner operation allowlist for static analysis and offline capture review.
Debugger, process-capture and network operations are excluded from that profile;
the broader `reverse-extended` profile remains action-capable and is not a
filesystem or network sandbox.

The optional runtime explicitly overrides Zod to **4.6.7** to address
[GHSA-mrhx-c7xc-m3w5](https://github.com/advisories/GHSA-mrhx-c7xc-m3w5).
REA is pinned to 6.8.0. Its pinned catalog remains unchanged: nullable primitive
unions use JSON Schema type arrays, and affected timestamps require seconds.
When supplying `compare_web_captures` inputs, use an observed timestamp such as
`2026-10-25T12:30:00Z` or `2026-10-25T12:30:00.123Z`; a minute-only value such as
`2026-10-25T12:30Z` is rejected. Do not invent missing precision in retained
observations. REA's ordinary producers use `Date.toISOString()` and include
seconds. Tool names, descriptions and the six prompt templates are unchanged.
The reviewed contract hash includes these changes; do not disable the catalog
check or replace its hash for an unreviewed dependency tree.

For bounded static JavaScript/Electron work, keep using
[`reverse` and `reverse-javascript`](REVERSE_ENGINEERING.md). That profile still
has four static operations over captured inputs. Neither REA profile is added
to `full`, workspace tasks, or the parent's default MCP catalog.

Renovate keeps `rea-agents` below `6.9.0` pending the [reviewed migration](https://github.com/4alvit/claude-harness/issues/108). Eligible 6.8 patch updates remain available; a security fix available only in 6.9 or later requires explicit manual review. REA 6.9 adds 26 unreviewed operations and retains bundled Zod 4.6.6 despite the declared 4.6.7 override. Zod 4.6.6 is outside the advisory's affected range; the stricter override and expanded capability surface still require review. Keep the existing catalog and allowlists until that review is complete.

## Install and check

From the intended harness checkout, use a compatible Node/npm and the Python
interpreter for that installation:

```bash
bin/setup-rea --direct
python3 bin/setup --profile reverse-extended
python3 bin/doctor --profile reverse-extended
```

`--direct` bypasses proxy variables for the npm command and uses the public npm
registry. Installation remains pinned by the checked-in package lock. When a
private Node runtime is configured with `bin/rea-engines configure --node-path`,
the setup helper prepends that executable's directory to `PATH` before
invoking npm. REA 6.8.0 accepts Node `^22.23.4`, `^24.22.1` or `>=26.12.1`;
versions outside those ranges are rejected. Setup
generates the private `mcp.reverse-extended.json`; it does not download engines,
open targets, register another MCP server in personal clients or switch an
already configured backend. FCC doctor needs its existing proxy/model route;
native doctor uses the native installation and authentication.

A fresh Claude-only installation can configure this profile explicitly:

```bash
python3 bin/setup --backend claude-native --profile reverse-extended
python3 bin/doctor --backend claude-native --profile reverse-extended
```

`npm ci` intentionally uses `--ignore-scripts`. REA 6.8 declares Frida as an
optional dependency, but this setup does not run its native
`frida_binding.node` install step. Frida-backed REA operations therefore
remain unavailable until an operator separately reviews and provisions that
native runtime. The AceStream study profile excludes those operations.

FCC, OpenCode and agy are unnecessary for native workers. The adapter runs on
macOS and Linux; each external engine has its own platform requirements.
Install/configure engines separately for the requested target. Examples include
a full JDK plus the `jadx-headless-mcp` 0.7.1 all-in-one JAR configured through
`REA_JADX_MCP_JAR` for Android inspection, Ghidra for suitable native analyses and
platform-specific runtime tooling. Read the pinned guide and operation schema
before assuming an engine is available. A successful doctor check establishes
adapter/package readiness, not an installed engine matrix or successful target
analysis.

After a source upgrade, follow the existing
[drain and reconnect procedure](INSTALLATION.md#upgrade-an-existing-installation).
Generating worker configuration does not refresh old parent MCP processes.
The parent still connects to the existing harness coordinator.

## Optional operator configuration

The adapter reads the private, operator-owned
`.state/rea-extended.json` in the installation checkout. Absence uses the
reviewed catalog and a 180-second timeout per upstream operation. To narrow
execution, create a JSON object such as this discovery-only policy:

```json
{
  "env": {},
  "allowed_tools": [],
  "timeout_seconds": 180
}
```

An omitted `allowed_tools` permits the pinned 229-operation catalog. A list
permits only its exact reviewed upstream names; an empty list permits no
execution. Populate it from `rea_catalog` results, never wildcard patterns.
`env` accepts only the adapter's reviewed engine-configuration variables as
string values, not arbitrary environment or provider credentials.
`timeout_seconds` is a number from 1 to 1800 and does not extend the worker's
outer task deadline. Store this file privately, outside version control. It is
an operator policy, not a tool argument or a configuration file for the model
to rewrite during a task.

Engine configuration and an operation allowlist do not constrain every path or
network argument accepted by an allowed operation. Use an appropriately
isolated environment when technical containment is required. A changed policy
applies to a newly started adapter; drain existing workers before relying on a
tighter configuration.

The child receives a private `HOME`/temporary directory and the current `PATH`,
with only the explicitly configured engine variables. Per-user REA settings
and inherited provider credentials are not copied. Set an absolute engine
path explicitly if its normal discovery depends on files in your home directory.

`REA_NODE_PATH` selects the absolute Node executable used for both the static
and extended REA adapters. `bin/rea-engines configure --node-path` saves it in
the private settings file. `bin/setup-rea` also prepends that executable's
directory before invoking npm, so the npm launcher resolves the configured
Node first. If the key is absent, adapters use `node` from `PATH`.

The complete accepted environment-key set is:

```text
REA_ANALYSIS_PROVIDER
REA_NODE_PATH
GHIDRA_INSTALL_DIR
JAVA_HOME
HOPPER_LAUNCHER_PATH
REA_IDA_MCP_CONFIG
REA_GHIDRA_STARTUP_TIMEOUT_MS
REA_GHIDRA_LANGUAGE_ID
REA_GHIDRA_COMPILER_SPEC_ID
REA_GHIDRA_SEED_FILE
REA_GHIDRA_NATIVEAOT_JAR
REA_GHIDRA_DISABLED_ANALYZERS
GHIDRA_HEADLESS_MAXMEM
REA_HOPPER_STARTUP_TIMEOUT_MS
HOPPER_TARGET_KIND
REA_KUNA_COMMAND
REA_KUNA_CACHE_DIR
REA_KUNA_CACHE_MAX_BYTES
REA_KUNA_PROJECT_TIMEOUT_MS
REA_KUNA_TIMEOUT_MS
REA_KUNA_JOBS
REA_ILSPY_CMD_PATH
REA_JADX_MCP_JAR
REA_JADX_HEAP_MIB
REA_JADX_ACTIVE_PROCESSOR_COUNT
REA_BROWSER_EXECUTABLE
REA_ADB_PATH
REA_APKTOOL_COMMAND
REA_JEB_MCP_URL
REA_BINWALK_COMMAND
REA_UNBLOB_COMMAND
REA_FIRMWARE_PRLIMIT_COMMAND
REA_MITMDUMP_COMMAND
REA_PWNTOOLS_PYTHON
REA_PWNDBG_GDB
REA_PWNDBG_GDBINIT
REA_PWNDBG_VENV_PATH
REA_EVM_PRLIMIT_COMMAND
REA_JAVASCRIPT_PRLIMIT_COMMAND
REA_WAKARU_COMMAND
```

Every supplied value must be a nonempty string of at most 4096 characters
without NUL characters. Configuration accepts these keys, but the relevant
upstream operation/provider determines their meaning and whether the referenced
tool is usable. Do not put credentials into these values.

For example, after separately installing the required Ghidra distribution and
JDK, an operator may use the following configuration. Replace both paths and
select only operations needed by the actual task; this example allows provider
diagnostics but no target inspection:

```json
{
  "env": {
    "GHIDRA_INSTALL_DIR": "/absolute/path/to/ghidra",
    "JAVA_HOME": "/absolute/path/to/jdk"
  },
  "allowed_tools": ["binary_session"],
  "timeout_seconds": 180
}
```

Discover the `binary_session` schema, then invoke it through `rea_execute` to
inspect provider availability using the documented diagnostic action. This is
still an `act` invocation. Initial upstream connection and catalog retrieval
do not open a target; provider availability remains separate from successfully
analyzing a supplied binary.

## Native binary providers

Use the maintained local helper instead of hand-editing the private settings file:

```bash
bin/rea-kuna install
bin/rea-kuna status
bin/rea-engines status
bin/rea-engines configure --ghidra-dir /absolute/path/to/ghidra \
  --java-home /absolute/path/to/full-jdk \
  --ghidra-language-id AARCH64:LE:64:default \
  --ghidra-compiler-spec-id default \
  --ghidra-timeout-ms 330000 --ghidra-heap 2G
bin/rea-engines configure --ghidra-seed-file /absolute/path/to/approved-seed.json
bin/rea-engines configure --hopper-launcher \
  '/Applications/Hopper Disassembler.app/Contents/MacOS/Hopper'
bin/rea-engines configure --ida-config "$HOME/.config/claude-harness/ida-mcp.json"
bin/rea-engines configure --kuna-command /absolute/path/to/kuna \
  --kuna-cache-dir "$PWD/.state/rea/kuna"
bin/rea-engines status
bin/rea-kuna uninstall
```

`rea-kuna install` fetches the official Kuna **1.833** release for the current
macOS/Linux architecture, verifies the release archive against the checked-in
SHA-256, extracts only the expected executable and license notices, installs it
under the current user's application-data directory, and configures the
owner-private REA cache with one analysis job. It uses GitHub directly and does
not invoke npm or open a target. For an offline installation, provide the exact
official archive with `bin/rea-kuna install --archive /path/to/release.tar.gz`;
the same hash check still applies. `uninstall` removes only this helper's
integrity-checked version, removes its matching executable path from REA, and
keeps the cache. `status` verifies the installed binary hash and reports whether
the path is configured. Supported pinned builds are macOS arm64/x86_64 and
Linux arm64/x86_64.

`status` invokes REA's target-free provider doctor for the four binary providers.
It opens no sample or user target. It passes only these four providers' saved
settings to the doctor, not unrelated tools such as ILSpy or ADB. The doctor may
run bounded local prerequisite probes: inspect Ghidra/JDK, run Kuna's `--version`,
and check Hopper's launcher/runtime (including Linux's private-display
prerequisites). It parses IDA's private registration but does not start the IDA
MCP command or connect to an IDA endpoint. The command prints provider IDs,
readiness booleans, versions and check codes, while omitting configured paths
and IDA registration contents. A complete JSON report may still have a nonzero
process exit when REA reports an unavailable provider; inspect the per-provider
checks and `ready` field. A completed diagnosis does not mean a target was
opened or analyzed.

`rea-engines configure` validates absolute paths and expected file types,
preserves the existing `allowed_tools` and timeout policy, writes
`.state/rea-extended.json` atomically with mode `0600`, and never prints setting
values. It does not accept a product license, start a target, or rewrite MCP
client registration. The Kuna cache directory is created with owner-only
permissions when requested; an existing cache must already be owner-private,
and is rejected rather than silently chmodded. Remove a setting with the exact
upstream key, for example
`bin/rea-engines configure --unset REA_KUNA_COMMAND`.

| Provider | Configuration | Boundaries |
| --- | --- | --- |
| **Ghidra** | `GHIDRA_INSTALL_DIR` is the extracted release root; `JAVA_HOME` is the full JDK root. Set optional controls with `--ghidra-timeout-ms`, `--ghidra-heap`, `--ghidra-disabled-analyzers`, `--ghidra-language-id`, `--ghidra-compiler-spec-id`, `--ghidra-seed-file`, and `--ghidra-nativeaot-jar`. | This package pins REA **6.8.0**, whose Ghidra gate accepts 12.1.x and rejects 12.2. Upstream PR [#6924](https://github.com/morluto/rea/pull/6924) merged after 6.8.0 was released; that change is not present in this pinned package. PR [#7239](https://github.com/morluto/rea/pull/7239) remains a separate proposed compatibility change. Do not bypass the version gate. The verified local pairing is Ghidra 12.1.4 + JDK 21. The official Ghidra 12.1.4 macOS archive does not include the native decompiler binary; this Mac's arm64 `decompile` binary was built from the matching official source using `make ghidra_opt ARCH_TYPE="-arch arm64" OSDIR=mac_arm_64`. REA successfully analyzed a synthetic arm64 Mach-O with this build. Check `bin/rea-engines status` on each host: the presence of `ghidraRun` alone does not establish decompiler readiness. NativeAOT recovery is verified only on Linux; leave its JAR unset on macOS and for ordinary native analysis. Compiler-spec overrides require a language ID; REA may reject a global language override for target types with pinned import profiles. See [REA's Ghidra installation requirements](https://github.com/morluto/rea/blob/main/docs/installation.md), [REA Ghidra provider guidance](https://github.com/morluto/rea/blob/main/docs/ghidra-provider.md), and [Ghidra releases](https://github.com/NationalSecurityAgency/ghidra/releases). |
| **Hopper** | `HOPPER_LAUNCHER_PATH` must be the executable inside the official app bundle; optionally set `REA_HOPPER_STARTUP_TIMEOUT_MS`. | The private REA child `HOME` prevents ordinary per-user app discovery, so configure an explicit launcher path. Demo use is time-limited and disables save/export and debugger features; consult [Hopper's current terms and download page](https://www.hopperapp.com/download). A valid path does not prove license or unattended-analysis readiness. |
| **IDA** | `REA_IDA_MCP_CONFIG` points to a local JSON registration for `ida-pro-mcp` (stdio or loopback HTTP). | The file must be at most 64 KiB and owner-private (`chmod 600`); it may contain command environment values or HTTP headers and is never printed. REA doctor validates the registration but does not start it or prove IDA is open. The pinned `ida-pro-mcp` requires a licensed compatible **IDA Pro** installation; **IDA Free is unsupported** by that bridge. See [the adapter prerequisites](https://github.com/mrexodia/ida-pro-mcp#prerequisites) and [Hex-Rays license matrix](https://hex-rays.com/ida-free). |
| **Kuna** | `REA_KUNA_COMMAND` is an absolute executable path. Optional bounded controls: `REA_KUNA_CACHE_DIR`, `REA_KUNA_CACHE_MAX_BYTES` (minimum 1 MiB; default 4 GiB), project/function timeouts, and `REA_KUNA_JOBS` (1–32; default 1). | `bin/rea-kuna` installs the pinned official **1.833** build and verifies its archive hash. REA 6.8.0 records its upstream real-provider verification on Linux; the local macOS doctor reports the installed provider as available but `version_unverified`, because that upstream real-provider check is host-specific. Kuna is a static provider: it analyzes the selected image without executing it. Keep the default single job unless memory and output behavior are measured on the host. See the [official Kuna project](https://github.com/Noelo-Lab/kuna) and its [1.833 release](https://github.com/Noelo-Lab/kuna/releases/tag/v1.833). |

### Host readiness checked 2026-10-29

On this Apple Silicon Mac, the pinned and installed package is REA **6.8.0**.
The private application-data runtimes are Node **26.12.1**, Eclipse Temurin
JDK **21.0.13+9**, and Ghidra **12.1.4**. Their paths are saved privately in
`.state/rea-extended.json`; the file is not committed. The official Node,
Temurin and Ghidra archives were checked against these SHA-256 digests:

| Component archive | SHA-256 |
| --- | --- |
| Node.js 26.12.1, macOS arm64 | `1901d539912c02afa10d1cc126943a8855a7eedebe830119463470db5e6c59e8` |
| Eclipse Temurin JDK 21.0.13+9, macOS arm64 | `bf036b35b071bfb2f54f2c0af8ee8d88afa95ee6eb3dce02c0f94cfc2524d04a` |
| Ghidra 12.1.4 | `ddac49f903da9d5bac833e5cc79395098b9c33cfd3279be5f31bd00387d2d4db` |

The Ghidra arm64 native decompiler was built from the matching source.
`bin/rea-engines status` reports Ghidra 12.1.4 configured and available; a
synthetic arm64 Mach-O was opened and its `_multiply` function was decompiled
through REA 6.8.0. This is a focused functionality check, not validation of
every binary format or analysis operation. Kuna 1.833 is installed and
available, but its version remains `version_unverified` on macOS. Hopper and
IDA are not installed, so the overall provider matrix is not fully ready.

To reproduce the runtime selection on this Mac after installing the same
official releases, configure the private paths and run the pinned checks:

```bash
bin/rea-engines configure \
  --node-path "$HOME/Library/Application Support/claude-harness/runtime/node-v26.12.1/bin/node" \
  --ghidra-dir "$HOME/Library/Application Support/claude-harness/engines/ghidra/12.1.4" \
  --java-home "$HOME/Library/Application Support/claude-harness/engines/jdk-21.0.13+9/Contents/Home" \
  --ghidra-timeout-ms 330000 --ghidra-heap 2G
bin/setup-rea --direct
bin/rea-engines status
```

`bin/rea-engines status` is a readiness probe only: it does not open an
artifact or imply that analysis has run. Hopper and IDA need their separate app,
license and bridge setup.

Select a provider explicitly in the operation's `provider_id` when more than one
is configured. `REA_ANALYSIS_PROVIDER` is an optional default selector; `auto`
does not silently fail over. Provider capabilities differ, and a provider
identity/version belongs in the retained evidence. `HOPPER_TARGET_PATH` and
arbitrary Hopper loader arguments are deliberately not passed through this
adapter: the target must come from the explicitly schema-validated REA call.
The helper also does not infer permission to inspect a file from an installed
engine.

## Four tools instead of a large startup catalog

The worker receives these exact names:

- `mcp__rea_extended__rea_prompt`: list, render or complete a guided workflow;
  the original result is retained and large text can be paged with `rea_result`.
- `mcp__rea_extended__rea_catalog`: search operation metadata with a specific
  query, request one exact operation's schema, or read selected bundled
  guidance. This is read-only discovery and does not open a target.
- `mcp__rea_extended__rea_execute`: call one permitted upstream operation with
  its arguments. The upstream MCP process is started lazily and retained for
  the worker so related calls can reuse that session's handles.
- `mcp__rea_extended__rea_result`: inspect retained output by result ID and
  JSON Pointer, with pagination instead of injecting entire results.

`rea_catalog` requires exactly one selector: a nonempty `query`, an exact
`name`, or a `guide`. Query results are capped by `limit` (1–10), cannot be
paged, and report when the query needs refinement. Refine the search instead of
enumerating the catalog. Exact names return that operation's description and
complete input schema without paging. Guide text supports `offset` and has a
fixed 4096-Unicode-character page size; omit `limit`. An empty argument object,
selector-free `limit`/`offset`, query offsets, exact-name paging and guide
`limit` are rejected before the upstream REA catalog starts. Available guide
identifiers are `SKILL.md`
and `references/android-applications.md`, `references/connection-and-recovery.md`,
`references/evidence-workflows.md`, `references/javascript-applications.md`,
`references/native-and-artifacts.md`, `references/runtime-observation.md`.

For example, these are **wrapper tool arguments**, not coordinator requests:

```json
{"query":"android","limit":3}
```

```json
{"guide":"references/android-applications.md","offset":0}
```

Then use `{"name":"EXACT_NAME_FROM_DISCOVERY"}` to obtain a schema and pass
`{"tool":"EXACT_NAME_FROM_DISCOVERY","arguments":{}}` to `rea_execute`,
replacing the placeholder name and supplying every argument required by that
schema. An empty arguments object is not valid for operations with required
inputs. The wrapper names do not replace upstream argument field names.

Prompt, catalog and result retrieval can run in coordinator `read` mode. **Any selection
of `rea_execute` requires `act` mode**, including a task intending only static
analysis. Its upstream catalog includes runtime attachment, target execution,
network activity and analysis writes. Selecting execution also reserves the
shared desktop lock conservatively. Catalog-only discovery reserves no desktop.

Prefer `detail: complete` for analyses that support it: the gateway retains the
complete response while showing only a bounded view. The upstream `summary`
mode is a separate projection; its `normalized_result.parent_evidence_id` can
be inspected with `inspect_analysis_view` in the same session. Reading another
encoding of that summary cannot recover omitted details. Start at the returned
`view.pointer` and follow the relevant child pointers.

The four wrapper schemas and short capability instructions replace a large
upfront upstream tool catalog. The skill body loads only through `--skill`,
coordinator `skills`, or a selected recipe. The upstream skill/reference text
is retrieved through `rea_catalog` only when needed. Ordinary runs receive none
of this new context. Result pages and source byte counts are not exact model
token counts; normal model/context admission still applies.

The gateway bounds each request to 128 KiB and each returned view to 16 KiB.
One session permits at most 256 wrapper calls, including at most 32 upstream
executions, 512 KiB of total returned views and 256 MiB of retained JSON
evidence. Upstream operation timeout defaults to 180 seconds; configured
timeouts still fit inside the worker's outer deadline. These are ceilings,
not a reason to retrieve irrelevant material. Narrow the task or start an
explicitly scoped fresh job when a budget is exhausted; never replay an
uncertain mutation to obtain a cleaner result.

## Start with discovery

These direct-runner examples use placeholders: replace the workdir with an
existing allowed directory. They do not install anything or analyze a target.

```bash
python3 bin/harness run --profile reverse-extended \
  --only-tools mcp__rea_extended__rea_catalog \
  --skill reverse-engineer-anything \
  --workdir /absolute/path/to/fixtures --timeout 120 --max-turns 8 \
  --prompt 'Discover the pinned operations for Android APK inspection. Read only relevant schemas or guidance. State required engines and any availability you did not verify. Do not execute operations or inspect an APK.'
```

Use the configured backend, or add `--backend claude-native --model sonnet` for
a direct native run. FCC can select a reviewed text route such as
`--backend fcc --model north`. No fallback backend is selected automatically.

Through the existing coordinator, submit this `harness_submit` request after
replacing the workdir and using a fresh idempotency key:

```json
{
  "idempotency_key": "rea-discovery-example-1",
  "recipe": "reverse-capabilities",
  "workdir": "/absolute/path/to/fixtures",
  "task": "Discover the pinned operations for native binary inspection and the relevant engine requirements. Do not open files or execute operations.",
  "acceptance_criteria": "List exact operation names from the catalog and distinguish prerequisites from checked availability."
}
```

The recipe permits only `rea_catalog`, uses `read` mode and loads the compact
skill. The parent can also discover recipes/skills through
`harness_capabilities` before submission.

## Run a narrowly scoped investigation

For an actual analysis, explicitly name the target and allowed actions. This
example is a request template, not evidence that its placeholder target exists:

```json
{
  "idempotency_key": "rea-local-binary-example-1",
  "recipe": "reverse-engineer-anything",
  "workdir": "/absolute/path/to/fixtures",
  "task": "Investigate only /absolute/path/to/fixtures/sample.bin to identify its format and one supported parser path. Discover the exact schema first. Static inspection is authorized; do not execute the target, attach to processes, access a network or install dependencies. Save analysis output only in this run's artifacts. If the necessary engine is absent, report that blocker.",
  "acceptance_criteria": "Cite retained output hashes and source offsets/locations where available. Separate observed facts from hypotheses and state uninspected regions. Do not claim runtime confirmation."
}
```

The recipe uses `act` because execution capability is broad even when this
task is narrow. Its ceilings are 600 seconds and 20 turns; callers may reduce
them. For a runtime task, replace the task with the exact authorized
application/process/origin, allowed interactions and observable acceptance
criteria. Do not infer authority to inspect arbitrary running applications from
this example or from upstream guidance.

For direct runs, use `--profile reverse-extended --skill
reverse-engineer-anything` and explicit `--only-tools` with the four names
above. Direct runner commands do not take coordinator `mode` or `recipe`
parameters. The coordinator exposes no raw upstream server to the parent or
to unrelated workers.

For a small first JavaScript check, use a known fixture directory and a tighter
task than a general whole-application investigation. Replace the path below:

```text
Inspect the schema for analyze_javascript_application, then call it once with
input_path=/absolute/path/to/fixtures/app, format=directory, detail=complete,
integrity_policy=fail. The path is a directory, not its index.js file.
Read /decoded_content/0/normalized_result/graph/edges through rea_result.
For an exposes relation, follow properties and evidence.location. Stop after
identifying one exported name and its source location. Inspect limitations.
Call the reporting control tool with outcome, summary, evidence, changes and blockers
using its advertised schema. State that this is static inspection, not runtime
or exhaustive verification. Do not execute target code, install dependencies,
contact target URLs or repeat the analysis to repair a report.
```

This tests a bounded extraction, not autonomous comprehension of an entire
application. A missing report, an omitted field in a summary, or a worker claim
about analysis completeness still requires host review.

## Authority, results and review

This profile deliberately provides broader authority than static `reverse`.
The gateway does not capture a target snapshot or rewrite upstream target paths.
It is **not an OS sandbox**. The workdir is not a filesystem boundary, and the
desktop lock does not constrain network access or arbitrary upstream arguments.
Use only tasks whose target access and actions are authorized. For untrusted
applications, use a suitably isolated host or VM and separately reviewed
dependencies before selecting execution. Do not treat a prompt restriction as
technical containment.

The adapter retains JSON responses, receipts and bounded stderr under the run's
`artifacts/rea-extended-*` directory for follow-up reading. It does not silently
forward returned base64 images as model image inputs; request textual analysis
or arrange separate host inspection when visual evidence is necessary. Handles and result
IDs belong to one worker session; a new job must not reuse live upstream handles
from another process. A timed-out or interrupted action may have taken effect.
Inspect retained diagnostics and target state before deciding on another call;
do not replay an uncertain action automatically.

Results are observations from analysis tooling, not automatic acceptance;
responses retain `independent_acceptance: false`.
Every report should identify the inspected target, retained hashes, locations,
limitations and unknowns. Separate static relationships, inferred behavior and
observed runtime effects. A page boundary does not establish full inspection.
An independent reviewer must compare the report with retained evidence.
Reimplementation should be a separate workspace job with behavioral tests;
passing an analysis call does not validate a replacement feature.

## Troubleshooting

- **Profile absent from discovery:** verify the intended checkout/revision and
  refresh all parent coordinator connections after draining work.
- **Missing `mcp.reverse-extended.json`:** run setup for this profile in the
  actual installation; generated absolute paths cannot be copied between hosts.
- **Package/catalog mismatch:** reinstall the pinned dependency with
  `bin/setup-rea --direct`. Do not substitute `rea-agents@latest` to bypass the
  contract. A deliberate upgrade needs catalog/schema and guide review.
- **Engine unavailable:** inspect the relevant schema and bundled guidance,
  provision that engine explicitly, then retry a fresh scoped fixture. Do not
  count adapter readiness as proof that JADX, Ghidra or a runtime is installed.
- **Execution rejected in read mode:** use discovery alone, or submit a new
  explicitly authorized `act` job with `rea_execute`. Do not relabel execution
  as read-only.
- **Large output:** inspect relevant JSON Pointer pages through `rea_result`;
  retain the omitted scope in the report instead of claiming complete review.
- **Task needs tools only in newer upstream documentation:** the pinned 6.8.0
  catalog is authoritative. Report the unavailable operation and review an
  explicit dependency upgrade separately.

See [development and publishing](DEVELOPMENT.md) for signed commits, focused
tests, the full required suite, PR checks and source-versus-installation
verification. Live engine support must be recorded with the actual host,
fixture and operations in [validation](VALIDATION.md); unit tests alone do not
establish it.

## Guided prompts

The six official workflows are available on demand through `rea_prompt` and
standard MCP prompts. See the [complete guide and examples](REA_PROMPTS.md) for
FCC, native Claude, prompt rendering, session completion and troubleshooting.
