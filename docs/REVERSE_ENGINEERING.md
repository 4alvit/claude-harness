# Static application investigation with REA

For the broader upstream catalog, including native binaries, APKs and runtime
workflows, see the separate opt-in [reverse-extended profile](REA_EXTENDED.md).
This static profile retains its captured-input boundary and four-tool catalog.

The optional `reverse` profile connects harness workers to **REA 6.8.0** for static
JavaScript/Electron directory and ASAR analysis. Four reviewed operations
analyze captured inputs, inspect saved results, trace features and compare
versions. It does not launch applications, browsers, native decompilers,
debuggers, devices or network captures. Prefer ordinary source tools when the
maintained source already answers the question.

## Installation

For a [native Claude installation](NATIVE_CLAUDE.md), use `python3 bin/setup --profile reverse`
and `python3 bin/doctor --profile reverse` after installing REA. Replace FCC
model `north` in examples below with `sonnet` or omit the model; no FCC proxy is
needed. The same evidence and static-analysis limits apply.

Use a reviewed checkout on macOS or Linux with Node.js **22.23.4 or newer in
the 22.x line, 24.22.1 or newer in the 24.x line, or 26.12.1+**, and npm. REA
6.8.0 rejects versions outside those ranges. To select an absolute
Node executable for both npm installation and REA runtime, configure it first:

```bash
bin/rea-engines configure --node-path /absolute/path/to/node
```

The private path is saved in `.state/rea-extended.json`; `bin/setup-rea` then
prepends its directory before invoking npm. The optional [package lock](../reverse/package-lock.json)
pins REA and its complete resolved dependency graph.

```bash
bin/setup-rea
# Use this instead when npm must bypass the configured proxy:
bin/setup-rea --direct
```

Direct mode removes HTTP/HTTPS/ALL proxy environment variables in both cases
for the npm child, sets `NO_PROXY`/`no_proxy` and npm `noproxy` to `*`, and uses
`https://registry.npmjs.org`. It does not change system proxy or npm settings.
Installation uses `npm ci --ignore-scripts --no-audit --no-fund`; it never calls
REA's interactive setup, installs Hopper, changes agent registrations, or runs
a floating package version.

Run `bin/setup` to generate `mcp.reverse.json` with the same interpreter rules
as other Python adapters. Existing installations must follow the
[coherent upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation):
finish active work, disconnect parents, update source and dependencies,
generate profiles, then reconnect. Do not change source beneath a live shared
coordinator.

```bash
python3 reverse/reverse_mcp.py check
bin/doctor --profile reverse --model north
bin/harness profiles
```

The adapter check establishes package/version, lock and Node compatibility,
not live model acceptance or an audit of every installed file. npm verifies
package integrity during installation. The expected REA 6.8.0 tarball integrity is
`sha512-9QDeRnGqEDzABZyr04eLnBXBv/c6I9/TWu/6M0MD4pEfkySI/BIgwTODIbAReX3C1x6hjw9+Jlx4A2yUSPZ9ww==`.
REA is MIT-licensed; external tools and dependencies retain their own licenses.
See the [reviewed release](https://github.com/morluto/rea/releases/tag/rea-agents-6.8.0).

## Architecture and limits

Codex, OpenCode, agy and Claude CLI parents use the existing five harness MCP
tools. Discover `reverse` or the `reverse-javascript` recipe through
`harness_capabilities`. The coordinator selects the FCC route and exact tools.
The existing `full` catalog and its default instructions remain unchanged.

`reverse/reverse_mcp.py` validates arguments, captures the allowed target, runs
the pinned CLI with fixed argument vectors, and retains complete JSON inside
the current run's artifacts. The child environment excludes inherited
credentials, REA provider configuration and caller `NODE_OPTIONS`. There is
no shell or worker-supplied CLI command.

Capture opens directories and files without following symlinks, records every
regular file and directory, hashes the contents and hashes the manifest.
Special files, traversal, detected concurrent changes and input containing
the current output directory are rejected. No dependency folder is silently
omitted. A capture is a set of checked reads, not an atomic filesystem snapshot.
The original application is not modified.

Per-process limits are 2,000 captured entries, 16 MiB of source bytes, 32 directory
levels, eight analysis/trace/comparison attempts and 128 validated tool calls. Each REA
operation has 90 seconds and a 32 MiB per-file output limit. Successful tool
payloads have a 16 KiB limit and a 256 KiB session budget. A read returns at most
ten object/array children or 2,048 Unicode characters.

The child uses a 512 MiB JavaScript heap setting and a file-size resource limit.
These controls are not an OS sandbox or a total memory guarantee. Timeout,
interruption and normal exit clean the owned process group. Static commands do
not intentionally use the network; this adapter is not a firewall.

## Tools and evidence

- `rea_analyze(path)` accepts a directory or regular `.asar` inside the task
  workdir. It returns a process-local `result_id`, capture/result hashes, retained
  path, evidence ID and compact structural view.
- `rea_read_result(result_id, pointer, offset, limit)` traverses the saved JSON.
  Follow returned JSON Pointers; large children return explicit descriptors.
  Strings report continuation offsets in Unicode characters.
- `rea_trace(result_id, kind, value, match, direction)` follows a literal module,
  IPC `channel`, route, string, API, node ID or native-export seed through an
  existing analysis. It never starts a native analysis engine.
- `rea_compare(left_id, right_id)` compares two retained analyses. Unknowns,
  coverage limitations and ambiguous mappings remain in the full result.

Start with `/normalized_result`, then relevant `summary`, `graph`, `coverage`,
`items` or `limitations` pointers. Page boundaries describe delivery, not
analysis completeness. Handles expire with the server process; preserve the
entire run to retain its evidence.

Each successful operation saves `receipt.json`, `result.json` and `stderr.txt`.
Analysis also saves `capture.json` and captured input. Derived results record
parent IDs. The result hash is rechecked before reuse. Failed operations can
leave partial output for diagnosis and are never automatically replayed.

Every result remains `independent_acceptance: false`. REA's Evidence format
is not the harness `evidence_read` receipt protocol and does not automatically
satisfy `evidence_contract`. Static relationships do not prove execution,
causality, exhaustive recovery or a correct replacement. Inspect relevant facts
and coverage; implementations need a separately scoped workspace job and
independent behavioral tests.

## Example calls and context control

Replace the following absolute workdir with the parent-approved directory
containing `app/`. Use a new idempotency key for each new task.

Minimal inspection, without a skill body:

```json
{
  "idempotency_key": "inspect-app-example-1",
  "profile": "reverse",
  "mode": "read",
  "workdir": "/absolute/path/to/approved/inputs",
  "task": "Call rea_analyze with path exactly app (the existing subdirectory, not the workdir itself). Inspect the summary and limitations. Identify observed JavaScript modules and cite the result hash.",
  "only_tools": ["mcp__rea__rea_analyze", "mcp__rea__rea_read_result"],
  "skills": [],
  "model": "north",
  "timeout": 240,
  "max_turns": 10,
  "acceptance_criteria": "Name observed modules and retained hash; state coverage limits and that no application was executed."
}
```

Feature investigation with the compact skill:

```json
{
  "idempotency_key": "trace-app-example-1",
  "recipe": "reverse-javascript",
  "workdir": "/absolute/path/to/approved/inputs",
  "task": "Call rea_analyze once with path exactly app (the existing subdirectory, not the workdir itself). Trace the exact tariff:estimate channel, inspect relevant nodes and source locations, and explain the path and uncertainties.",
  "only_tools": ["mcp__rea__rea_analyze", "mcp__rea__rea_read_result", "mcp__rea__rea_trace"],
  "model": "north",
  "timeout": 360,
  "max_turns": 16,
  "acceptance_criteria": "Cite the matching channel and source locations with hashes; distinguish observed syntax from inferred behavior and list unknowns."
}
```

For comparison, use the recipe's four-tool selection and a task such as:
“Analyze `before/` and `after/` once each. Compare their saved graphs, inspect
changed items and ambiguities, and explain only supported differences.”
Do not put the REA manual, entire catalog or raw graphs into the initial prompt.
The static instructions load only for selected REA tools; the skill loads only
when explicitly selected or supplied by this recipe.

A direct-runner example uses the checked-in synthetic fixture:

```bash
bin/harness run --profile reverse --model north \
  --workdir "$PWD/tests/fixtures" --skill reverse-javascript \
  --only-tools mcp__rea__rea_analyze,mcp__rea__rea_read_result,mcp__rea__rea_trace \
  --timeout 360 --max-turns 16 \
  --prompt 'Analyze rea-app, trace the exact tariff:estimate channel, and report linked modules, source locations, hashes and coverage limits.'
```

The fixture deliberately throws if executed and needs no Electron installation.

For strict acceptance, state the exact target path and permitted call sequence,
retain a host-side input hash before dispatch, and compare the reported facts
against saved results afterward. A successful report is not proof that the
worker selected the requested directory or inspected every relevant field.
The [validation record](VALIDATION.md) distinguishes synthetic fixture checks,
live direct-runner checks and current-parent MCP acceptance.

## Troubleshooting and verification

- Missing package, wrong version or lock: rerun `bin/setup-rea` in this checkout.
  Use `--direct` for npm proxy failures; do not disable TLS verification.
- Unsupported Node: select a supported installed Node in the service PATH.
- Missing profile: reconnect the parent after a coherent source upgrade.
- Oversized or linked input: choose a smaller extracted application directory;
  do not silently omit files and claim whole-application coverage.
- Timeout or failed REA: inspect saved output/stderr and narrow the input or
  question. Exit zero is not proof of a complete investigation.
- Unknown result ID: the server restarted or the ID belongs to another task.
  The parent can inspect the retained files; handles are not cross-session.
- No trace match: inspect matching mode and source coverage before concluding
  that a feature is absent.

The boundary suite requires no REA installation. Enable the real pinned static
fixture after installation:

```bash
HARNESS_TEST_REA=1 python3 -m unittest discover -s tests -p test_reverse.py -v
HARNESS_TEST_REA=1 bash scripts/test.sh -v
```

CI installs the optional runtime and enables its fixture. Tests cover capture,
scope, result drift, bounded views, process cleanup, a real IPC trace and a
changed version. They do not call a model or execute a target application.

To upgrade REA, review CLI contracts, update the exact dependency/lock and the
adapter's version/integrity check, then rerun real fixtures before a signed PR.
Follow [development and publishing](DEVELOPMENT.md). Do not run `rea update` in
this managed runtime. Native, APK and firmware adapters remain separate future
capabilities, not implied features of this profile.
