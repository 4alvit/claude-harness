# REA guided investigations: six workflows, loaded on demand

The “REA creator” poster is a rendering of the official
[`morluto/rea` MCP prompts](https://github.com/morluto/rea/blob/rea-agents-6.8.0/docs/mcp-prompts.md).
It names `rea-agents` 6.5.0; this integration pins the published **6.8.0** release,
its 255-operation catalog and bundled skill version 62. The prompts are useful
investigation plans. They do not add decompilers, unlock paid software, recover
original source automatically, or prove complete behavioral equivalence.

The harness exposes all six prompts, their argument descriptions, rendered
text and session-aware completion. Ordinary workspace runs load none of them.
The optional `reverse-extended` profile now has four compact wrapper tools;
only `rea_execute` can run the suggested analysis operations.

```mermaid
flowchart LR
  task[Scoped task] --> list[rea_prompt: list]
  list --> one[Get one selected workflow]
  one --> scope[Check target and permitted actions]
  scope --> execute[rea_catalog schema then rea_execute]
  execute --> evidence[Retained evidence and unknowns]
  evidence --> review[Independent review and finite tests]
```

## Install and verify

In the intended harness checkout, follow the
[coherent upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation)
for existing installations, then install the optional pinned package:

```bash
bin/setup-rea --direct
python3 bin/setup --profile reverse-extended
python3 reverse/extended_mcp.py check
```

`--direct` bypasses inherited HTTP proxies for npm. The package lock fixes the
release and integrity. Installation uses `--ignore-scripts`, does not download
analysis engines, and does not register REA globally in other AI clients.
`check` verifies the package, guides and prompt source hashes; it does not prove
that Ghidra, JADX, Hopper or any target-specific engine is installed.

For a Claude-only installation, use
`python3 bin/setup --backend claude-native --profile reverse-extended`.
No FCC, OpenCode or agy installation is required. The optional REA package still
requires compatible Node.js. macOS and Linux support the harness adapter;
individual analysis engines have their own host restrictions.

## Choose one workflow

Call `mcp__rea_extended__rea_prompt` with `{"action":"list"}`. Optional `query`,
`offset` and `limit` narrow discovery; each entry includes its required and
optional string arguments. The complete inventory is:

- **`investigate_feature`** — trace a feature using artifact and function
  evidence. Required argument: `feature`. Example: `{"feature":"offline search"}`.
- **`compare_application_versions`** — compare two shipped artifacts, preserving
  unknown and unmatched areas. Required: `left_target_path`, `right_target_path`.
- **`verify_reconstruction`** — evaluate finite claims against comparison
  evidence. Required: `reconstruction_goal`. A pass applies to those claims,
  not to the entire replacement application.
- **`trace_crash`** — correlate a symptom with static paths and available runtime
  evidence. Required: `crash_signal`. Static reachability alone is not causality.
- **`audit_residual_unknowns`** — review unresolved questions and evidence needed
  to resolve them. Required: `audit_scope`.
- **`prepare_bounded_process_capture`** — plan a controlled runtime experiment.
  Required: `behavior_question`, `executable`, `working_directory`. Fetching this
  prompt does not execute the process or authorize its execution.

Render a selected prompt through the wrapper:

```json
{
  "action": "get",
  "name": "investigate_feature",
  "arguments": {"feature": "offline search"}
}
```

Argument keys must come from that prompt's catalog entry. Values are strings,
limited to 4,096 characters each; missing required, extra or non-string arguments
are rejected. Supplied paths are selection data, not authority to read or run
them. Rendered text preserves upstream messages. The wrapper supplies a separate
notice explaining how to invoke suggested tools through the harness.

Small responses appear under `response`. Every rendered prompt and completion
also has a retained result ID, SHA-256 and JSON file. For a large response, use
`rea_result` with the returned ID and a pointer such as
`/upstream_result/messages/0/content/text`; follow `next_offset` to continue.
Do not render again just to recover an omitted page.

## Use through FCC or native Claude

This direct run retrieves guidance only. Replace the workdir with an existing
directory; it does not need a target application:

```bash
python3 bin/harness run --backend fcc --profile reverse-extended \
  --only-tools mcp__rea_extended__rea_prompt,mcp__rea_extended__rea_result \
  --workdir /absolute/path/to/work --timeout 120 --max-turns 8 \
  --prompt 'Use rea_prompt to render investigate_feature with feature="offline search". Return the workflow, version and retained hash. Do not investigate an application or run any suggested tool.'
```

For native Claude, replace `--backend fcc` with
`--backend claude-native --model sonnet`. Native model selection follows that
installation's authenticated Claude CLI; it does not route through FCC.

The existing coordinator works for any supported parent client. Submit through
`harness_submit` after replacing the workdir and choosing a fresh idempotency key:

```json
{
  "idempotency_key": "rea-guidance-example-1",
  "recipe": "reverse-prompts",
  "workdir": "/absolute/path/to/work",
  "task": "Render compare_application_versions for two synthetic target paths /fixtures/old.app and /fixtures/new.app. Return guidance only; do not open either path.",
  "acceptance_criteria": "Name the pinned workflow and required arguments, retain its hash, and distinguish suggested work from completed analysis."
}
```

The `reverse-prompts` recipe selects `read` mode, only prompt/result tools and
no skill body. An actual investigation uses the separate
[`reverse-engineer-anything` recipe](REA_EXTENDED.md#run-a-narrowly-scoped-investigation),
explicit targets/actions and `act` mode. The short maintained skill may load one
relevant prompt; it does not paste all six into every job.

## Native MCP prompt clients and completion

Clients connected directly to the generated `rea_extended` server can use
`prompts/list`, `prompts/get` and `completion/complete`. The harness coordinator
does not expose its workers' prompt catalog as a new global parent server;
parent clients use the recipe above. No additional personal MCP registration
is needed for normal harness operation.

```json
{"method":"prompts/get","params":{"name":"trace_crash","arguments":{"crash_signal":"synthetic parser exception"}}}
```

Native retrieval adds a separate routing notice before the unchanged upstream
messages. The catalog is pinned for the life of the process; the gateway does
not advertise hot prompt changes. Restart the appropriate adapter after a
coherent source/package upgrade.

Session-aware completion is also available through the wrapper:

```json
{"action":"complete","name":"investigate_feature","argument":"document","value":"fix","arguments":{"feature":"offline search"}}
```

The native equivalent uses `ref: {"type":"ref/prompt","name":...}`,
`argument: {"name":"document","value":"fix"}` and optional
`context: {"arguments":...}`. It shares the same upstream session as analysis.
It may read an already-ready provider; it does not launch an engine or select a
new target. Cold or unavailable sessions can legitimately return no suggestions.
An empty list is not proof that the target has no functions or evidence.

## Platform limits and troubleshooting

- **Android:** static APK inspection requires the appropriate JADX/JDK or
  resource tooling. An APK is not automatically a live device session.
- **iPhone/macOS:** inspect supplied Apple bundles, resources and available
  native binaries with suitable engines. A prompt does not decrypt protected
  packages, supply missing binaries or grant device access.
- **Windows executables:** format/provider support and engine host support must
  be checked separately. The harness itself remains a macOS/Linux application.
- **Firmware:** firmware extraction tools in REA have Linux-specific
  requirements. The macOS installation does not imply this toolchain is ready.
- **No prompt tool in a job:** select `reverse-extended` and include `rea_prompt`,
  or use the `reverse-prompts` recipe. Existing worker configurations and MCP
  processes may need the documented upgrade/reconnect procedure.
- **Hash/version mismatch:** reinstall with `bin/setup-rea --direct` from the
  matching source checkout. Do not replace one package with `@latest` inside a
  running installation or bypass the contract.
- **Large prompt:** page the retained result. Output limits apply equally to
  guidance and analysis, including native MCP prompt requests.
- **Failed upstream session:** retain results and diagnose it; the adapter does
  not automatically reconnect or replay. Prompt retrieval never justifies a
  second execution of an uncertain analysis action.

## Validation scope

The regression suite exercises all six real packaged prompt renders,
target-free completion, native stdio discovery/get/completion, exact retention,
pagination, catalog/source drift, malformed arguments/results, output budgets
and failure without replay. Static JavaScript fixtures verify the existing
analysis path without executing the fixture application. These checks do not
certify every one of the 255 operations, proprietary engines or paid targets.
