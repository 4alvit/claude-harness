# Shared MCP coordinator

The coordinator lets **Codex, OpenCode CLI, Antigravity CLI (`agy`) and Claude
Code CLI** delegate bounded work to the same local worker pool. Each client
starts `bin/harness-mcp` over standard input/output. They share a private SQLite
job store and the existing runner. They do not need one another's SDK, account,
conversation history or plugins.

[Runtime and operation contracts](OPERATIONS_AND_RUNTIME.md) explain the shared
MCP/CLI schema registry, on-demand discovery, frozen process identity and
compatibility checks. Guarded stale processes refuse mutations; the first
upgrade from an unguarded version still requires reconnecting every shared-pool
client, including idle ones.

The installation selects the execution backend. [Native Claude](NATIVE_CLAUDE.md)
runs only the installed Claude CLI, with no FCC/OpenCode/agy dependency.
Backend and native authentication are frozen in each pool, preserved on reopen
and passed explicitly to every runner; they cannot be switched by a worker.

For the existing FCC backend, FCC is the execution route: Claude Code runs against an explicitly selected,
reviewed free OpenRouter model. It does not turn that model into an Anthropic
Claude model or guarantee equal reasoning quality. Delegate small, observable
tasks; keep decomposition, sensitive decisions and independent acceptance with
the coordinator.

This version provides local orchestration, recovery and bounded context. A
native Grok architecture review and separate agent code reviews informed its
failure handling; neither a review nor a connected client establishes general
model quality. See [validation evidence](VALIDATION.md) for exactly what ran.

Use the [API reference](COORDINATOR_API.md) for exact defaults, limits, job states,
event pagination and host receipt schemas. [Installation](INSTALLATION.md)
covers fresh setup, environments and upgrades; [troubleshooting](TROUBLESHOOTING.md)
provides symptom-specific recovery.

For code delivery across multiple stages, use the host-only
[durable workflow CLI](CODE_WORKFLOWS.md). It preserves the actual candidate
code, runs explicit host checks, collects bounded independent reviews and
tracks repair rounds in SQLite. It does not add a new worker tool catalog or
turn a successful self-report into acceptance.
Follow the [seven-step code example](examples/code-workflow/README.md) to prepare
a failing baseline, run North → host checks → Nemotron and inspect the result.
For an installation check, use the [bounded read walkthrough](examples/post-upgrade/README.md).

```mermaid
flowchart TD
  C[Codex / OpenCode / agy / Claude CLI] --> M[Five stdio MCP tools]
  M --> D[(Private jobs, idempotency receipts and events)]
  D --> W[Detached job worker]
  W --> R[Existing bounded harness runner]
  R --> N[Native Claude CLI / configured account]
  R --> P[FCC per-request model and context admission]
  P --> F[FCC / reviewed free model]
  R --> E[Run evidence and scoped tool results]
  E --> V[Parent performs independent acceptance]
  V --> H[Opt-in verified observations]
```

## Explicit evidence requirements

For evidence tasks, `harness_submit` accepts an optional `evidence_contract`
with pinned source paths and SHA-256 hashes. Its bounded predicates check an
entire cited line, complete read coverage or an exact full-source literal scan.
The coordinator pins the contract with the task, passes it to the runner and
recomputes the result from retained evidence. Contract identity participates in
idempotency, so changing it requires a new logical submission and key.

This does not parse or prove free-form `acceptance_criteria`. Those criteria
still describe the parent's review. `requirements_passed` records only the
predicates; process-aware `contract_passed` cannot turn a failed process into a
success. Neither flag validates the explanation or sets independent acceptance.
See the [complete contract and cross-client examples](EVIDENCE_TASK_CONTRACTS.md).
The five-tool parent catalog is preserved; the optional input schema adds bytes
only to parent discovery, and worker contract instructions are selected per run.

## Continue work without replaying a conversation

Submit the next bounded job with `continue_browser_from` to preserve browser
ownership and/or `handoff_from` to carry compact prior observations. References
are completed successful job IDs from this store. Source evidence is bound at
submission and rechecked at launch; browser chains reserve a single next job.
Read/edit verification stages may use different allowed workdirs. New tools and
acceptance criteria remain explicit, and the parent decides the next action.

The handoff is at most 12 KiB and excludes raw tasks, transcripts, screenshots
and arbitrary artifact bodies. Report claims remain untrusted even when their
provenance hashes match. These two optional fields extend `harness_submit`;
the parent catalog still has five tools and worker startup instructions do not
grow. See [API rules](COORDINATOR_API.md#stage-transitions-and-compact-evidence)
and [concrete submissions](TASK_RECIPES.md#continue-a-completed-stage-through-mcp).

These text and ownership transitions do not transport an implementation's code.
Use `candidate_id` for a retained immutable code version or the host workflow
CLI to manage candidate stages. The next stage still has its own task, tool
subset and budget; none of these fields imports the parent's conversation.

Follow the [upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation)
to drain work and stop every parent sharing the pool before changing source.
After setup, [reconnect every parent](INSTALLATION.md#reconnect-the-parent-mcp-client)
and request summary capabilities in each actual session. The verified desktop app uses
the existing server's off/on switch. Check for `candidate_id`, `workflow`,
`handoff_from` and `continue_browser_from`, rather than relying on the unchanged
MCP `serverInfo.version` value. Standalone discovery is a separate connection.

## Install for a coordinator

First complete [local installation](INSTALLATION.md), then check
`bin/proxy status` and `bin/doctor --profile workspace`. The MCP server does not
install FCC, start the proxy, change permissions or sign in to providers.

Use the **same absolute executable, Python interpreter, allowed roots, state
directory and concurrency limit** in all clients sharing a pool. The saved
runner command includes `sys.executable`; different client `PATH` environments
can cause a startup-policy mismatch. Start with the one repository needed for
the task; a broader root such as `~/victron` permits all projects beneath it.
Roots select eligible workspaces, not an OS filesystem sandbox. Workspace Bash
and Edit still execute with the local user's access.

The following commands register only the coordinator. CLI settings for other
servers remain separate. The name `fcc-harness` must not already identify an
unrelated server.

```bash
claude mcp add --scope user --transport stdio fcc-harness -- \
  "${HOME}/victron/claude-harness/bin/harness-mcp" \
  --allow-root "${HOME}/victron"

agy mcp add --type stdio fcc-harness -- \
  "${HOME}/victron/claude-harness/bin/harness-mcp" \
  --allow-root "${HOME}/victron"

codex mcp add fcc-harness -- \
  "${HOME}/victron/claude-harness/bin/harness-mcp" \
  --allow-root "${HOME}/victron"
```

For another machine, substitute the actual paths. `agy` flags precede the server
name; arguments after `--` belong to the server. Its installed `mcp add --help`
is authoritative for the CLI version. The tested local versions and actual
connection evidence are recorded in [validation](VALIDATION.md).

OpenCode uses `mcp.<name>.type="local"` and a **command array**, unlike Claude's
`mcpServers` command/args object. Generate the appropriate fragment:

```bash
bin/coordinator-config --client opencode --allow-root ~/victron
bin/coordinator-config --client claude --allow-root ~/victron
bin/coordinator-config --client agy --allow-root ~/victron
bin/coordinator-config --client codex --allow-root ~/victron
```

Merge the OpenCode fragment into the intended project `opencode.json` or user
configuration, preserving other keys. Claude and agy output uses `mcpServers`;
Codex output is TOML. `--output PATH` creates a new private file and refuses to
overwrite one. Nothing in this generator edits a global configuration or adds
the coordinator to a worker profile.

Official client references: [OpenCode local MCP](https://opencode.ai/docs/mcp-servers/),
[Claude Code MCP](https://code.claude.com/docs/en/mcp),
[Antigravity MCP](https://www.agy.dev/docs/cli/mcp),
[Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli),
and the [MCP stdio specification](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports).

## Five tools, on-demand detail

- `harness_capabilities`: default summary, or topic `profile` for exact tools,
  `models` for reviewed routes, `jobs` for recent jobs, `memory` for explicitly
  requested verified observations. A model registry entry is not a live health
  check; submission still validates the current public catalog.
- `harness_submit`: submit task, workdir, acceptance criteria and a caller-chosen
  idempotency key. Optional profile, mode, exact tools, explicit model, timeout,
  turn limit and Git base revision constrain execution. It returns a job ID
  promptly; it does not wait for model completion.
- `harness_wait`: bounded event wait, at most 20 seconds. Pass the last returned
  cursor so previous events are not repeated. A client disconnect does not
  cancel a running task.
- `harness_result`: compact status, self-report, provenance and local evidence
  references. Full transcripts stay on disk. This does not make the parent read
  unbounded logs into its context.
- `harness_cancel`: cancel queued work or request cooperative cancellation from
  the owned live runner. Cancellation cannot undo already performed actions.

For historical requests that predate stored model selection, `harness_result`
returns `provenance.selected_model: null` (unknown). It preserves the retained
result, original request bytes and fingerprints; it does not infer the model
from a requested alias or today's registry, rewrite history, or replay the task.
Execution-time model validation and independent acceptance are unchanged.

The schemas are intentionally small. `bin/harness-mcp --allow-root PATH --check`
reports their serialized size without launching a worker. Tool calls validate
types, numeric limits, required fields and unknown fields server-side; schema
text is not the enforcement boundary. Request lines are limited to 128 KiB and
responses to 64 KiB. Each stdio server allows four concurrent waits and two
other tool calls in separate bounded groups, keeping cancellation and result
capacity available while waits are pending. Excess calls fail without queueing.
`--check` does not open the persisted store, validate startup-policy agreement,
check proxy readiness or demonstrate an actual parent connection.

## Task contract and modes

A good task names the exact files/app/account, real input, permitted changes,
desired output and a check the parent can repeat. Submit short task-specific
input. The server limits task text to 32,768 UTF-8 bytes and acceptance text to
8,192 bytes; the runner and proxy enforce additional context limits.

`read` workspace jobs default to Read/Glob/Grep. Bash, Edit and Write are not
accepted in this mode. `edit` is for workspace changes in an isolated Git
worktree, with a clean source checkout and a recorded base commit. `act` is for
explicit non-workspace operations such as scoped browser/desktop actions.
Non-workspace profiles require exact `only_tools`; read mode additionally limits
them to the maintained read operations. The existing profile's scope, account
checks and desktop lock still apply. Worktrees isolate normal relative file
edits, not arbitrary absolute-path writes or network effects.

`edit` accepts only `workspace`; `act` rejects `workspace` and `full`. The `full`
profile is available through this coordinator only with a permitted exact
`read` subset. Split code and GUI mutations into separately scoped jobs, or use
the direct runner's explicitly authorized `full` workflow with its desktop lock.
Use the MCP fields `skills`, `recipe`, `handoff_from` and
`continue_browser_from` for selected instructions and bounded continuation.
The direct runner's CLI spellings (`--skill`, `--context-from` and
`--continue-browser`) are not MCP fields. Interactive sessions and alternate
proxy ports remain direct-runner options.

An illustrative call (replace the repository path and use a fresh logical-task
key when the task itself changes):

```json
{
  "idempotency_key": "review-runner-report-contract-v1",
  "task": "Read README.md and explain how worker success differs from independent acceptance. Do not modify files. Finish with report_result containing the source path and observations.",
  "workdir": "/absolute/path/to/claude-harness",
  "profile": "workspace",
  "mode": "read",
  "only_tools": ["Read"],
  "model": "north",
  "timeout": 180,
  "max_turns": 6,
  "acceptance_criteria": "Only Read and final reporting occur; explanation agrees with the source."
}
```

Use the returned job ID with wait/result. Inspect the result and repeat the
acceptance checks. An idempotency key identifies the entire normalized request:
the same payload returns the original job; changing its payload is a conflict.
A timeout while submitting is a reason to reuse that key, not to invent a new
key and risk duplicate changes.

## Persistence, concurrency and recovery

The local default store is `.state/coordinator`. SQLite transactions reserve
job identity, event order and dispatch slots before execution. Detached workers
survive a coordinator client closing. One initialized stdio client per pool
holds the permanent `maintenance.lock` kernel lock and reconciles the queue
every two seconds. Other clients keep their independent protocol connections
but do not poll the database or hash runtime sources in the background.
Closing or losing the owner releases its lock; another client takes over.
An idle owner uses read-only probes, with no empty write transaction or source
content scan. Unchanged uncertain work retains its reservation and receives a
full audit on the next maintenance pass after 60 seconds; evidence or ownership
changes wake it earlier. See [idle operation and measurement](COORDINATOR_PERFORMANCE.md).
After every client closes, queued work requires a coordinator to reconnect.
This is a same-host queue, not a multi-machine scheduler.

Default pool concurrency is two (`--max-running`, range 1–8). It is a local
process limit, not a guarantee about upstream free-provider rate quotas.
GUI-capable jobs also retain the single shared desktop lock; creating multiple
clients does not create multiple independent desktops. Code editing jobs receive
separate worktrees. Their changes are retained for inspection and integration;
the coordinator does not merge or remove them automatically.
At most 100 jobs may be outstanding. Completed jobs and their idempotency keys
remain in the store; there is no automatic expiry or cleanup that could silently
turn an old key into a new execution. Keep the SQLite database and WAL files on
local storage. Follow the [backup procedure](INSTALLATION.md#backups-relocation-and-rollback)
to preserve a coherent database, referenced run evidence and retained worktrees.

The queue preassigns a run ID before dispatch and passes `--run-id` to the runner.
The runner creates its evidence directory exclusively and rejects reuse. This
lets recovery match durable job intent to one run without guessing by process
name or task text. Dispatch acquires the worker lease before spawning the
detached worker and passes that same lock descriptor across process startup.
This closes the bootstrap gap while Python imports modules, reopens the store,
and verifies the runtime; a slow worker startup is not mistaken for lost
ownership. If spawning fails, the coordinator records a definite pre-launch
failure before releasing the lease. Once the child starts, it keeps the lease
through setup and forwards ownership to the runner as before. This uses
POSIX `flock` descriptor inheritance on macOS and Linux. A process
disappearing after dispatch is not proof that no action occurred. Ambiguous
execution is retained as uncertain, never silently replayed. Inspect the
job/run evidence and actual target before submitting a new corrective task. A
cancellation request has the same limitation.

JSON and task evidence are read from a single nonblocking regular-file
descriptor with an enforced byte limit. Symlink/FIFO substitutions, growth
beyond the limit and in-place changes during a read are rejected. Invalid or
unreadable evidence cannot establish success or release uncertain ownership;
inspect the retained run before recovery. The capability summary reports this
store's queue and runtime status directly, without a second runtime scan.

Separate execution ownership now survives runner failure through the reviewed
FCC-to-Claude launcher chain. The process-local adapter uses an exec handoff
when lifetime descriptors are present, preserving the owned PID/process group
instead of introducing another waiting subprocess. Installed FCC files remain
unchanged. Desktop/browser ownership is forwarded too, with close-only release.
An identity-bound prelaunch receipt distinguishes a proved configuration
rejection from a crash after task execution may have started. The
[API reference](COORDINATOR_API.md#job-states-scheduling-and-cancellation)
describes the evidence and limitations; absence of a lease is not proof that
every arbitrary descendant or external effect has disappeared.

Read-only occupancy probes use shared nonblocking locks, while actual worker,
runner and controller ownership remains exclusive. Concurrent inspections can
therefore coexist without falsely reporting one another as live execution.
This does not permit two owners or two browser successors: exclusive leases
and the transactional browser-lineage claim still enforce those boundaries.

An uncertain job retains its capacity reservation. After inspecting the actual
target and ensuring the old runner has stopped, a trusted host operator can run
`bin/coordinator-admin resolve JOB_ID --reason 'Observed outcome and recovery decision' --evidence /absolute/job/inspection.json`.
Evidence must be a bounded file within that job's private directory or run
directory. The command refuses a live worker, execution lease or controller, records evidence hashes
and releases the slot as `resolved_uncertain`. It preserves uncertainty and never
marks the task successful or replays it. This recovery command is not an MCP tool.

Only the current local OS user should access this state. Files are private and
there is no listening HTTP endpoint. Multiple authorized clients sharing a
store are trusted coordinators of the same pool, not mutually isolated tenants.
Run IDs/cursors are references, not authentication tokens. Do not expose this
stdio server through an unauthenticated remote bridge.

## Context and delegation policy

Workers still receive only the shared contract, relevant capability instructions,
selected tools, explicit task and final-report tool. They do not inherit a
coordinator's conversation, MCP server catalog or verified-memory history.
Normal worker MCP configuration has no `fcc-harness` entry. The server also
rejects startup inside a harness worker environment. This is recursion defense,
not protection against malicious code running as the same OS user.

Detailed project architecture and CLI setup stay in this document, outside the
default worker prompt. Discovery is explicit; no huge external skill pack,
global memory hook or advanced Anthropic ToolSearch type is required by FCC.

The proxy rechecks **every complete request**, including the initial one,
against advertised model capacity. It includes system text, tool definitions,
task/skills/history/results, image reserves and requested output. See
[context policy and its estimation limits](CONTEXT_BUDGET.md). This is a
conservative admission estimate, not an exact provider tokenizer guarantee.
The initial input is additionally capped at half the advertised context; later
requests retain output and uncertainty reserves. Overflow is rejected with
content-free diagnostics, never hidden truncation or a paid fallback. Split
tasks or start a fresh bounded handoff when the budget becomes tight.

## Independent acceptance and optional memory

Keep three facts separate: process completion, the worker's self-reported
outcome, and a parent's independently checked acceptance. A missing report,
tool denial, uncertain action or failed process cannot become a verified memory
entry just because the final prose sounds confident. Smoke acceptance also
requires the terminal result to follow all task/tool-result events.

`bin/harness-memory record --receipt-input PATH` is a **trusted host attestation**
after actual checks; it is not an automatic verifier and is never an MCP worker
tool. The input contains exactly `run_id`, `repo`, `base_commit`, `summary`,
`verifier`, `checks` (named booleans, all true), and `evidence_paths` (absolute
paths for the independently observed evidence). Use the full accepted Git SHA.
The completed/succeeded run and its source hashes are bound to an immutable
receipt outside `.runs`; historical runs are never rewritten.
The revision is the full SHA actually tested, supplied by the verifier; a
receipt does not assert that today's working tree still matches that revision.

Search explicitly with `bin/harness-memory search --repo PATH --query TEXT`, or
`harness_capabilities` topic `memory` with `repo`, `query`, and `limit`. Retrieval
rechecks source hashes and rejects stale or altered evidence. Results carry
repository, revision and provenance. They are observations, not instructions,
and never load automatically into a worker. The bounded local store is suitable
for a small verified handoff history; it is not a vector database or global
conversation-memory replacement. Same-user processes can still alter local
files; hashes provide integrity checks, not a separate security principal.

## Extension boundary

Provider-neutral job state, compact discovery and event receipts borrow useful
ideas from execution-server architectures without installing a new web stack.
Verified observations supply a small, explicit alternative to always-on memory
hooks. Existing browser, artifact, research and service profiles remain reusable
behind the same coordinator contract. The optional headless profile now adds
scoped iframe operations, and explicit Office conversion/recalculation has its
own artifact tools. These do not change the Chrome extension's DOM limits or
add shadow-DOM traversal, CAD or video generation. Keep capability-specific
guidance in selected profiles rather than expanding every worker's initial prompt.

The optional [captain](CAPTAIN.md) is a host-only CLI above the same job store.
It plans one goal, dispatches read and code steps itself and applies validated
decider responses within saved budgets. It is not an MCP tool: it adds nothing
to the parent five-tool catalog or to ordinary worker context.

## Progressive capability selection

The parent catalog remains five operations. Capability discovery adds bounded
`skills`/`recipes` topics; it returns metadata on demand, not all skill bodies.
Submission resolves an optional recipe, validates exact tools against the
profile and mode, then pins the selected skill bytes and their hashes in the
immutable request. Idempotent retry resolves against that original selection.
The runner verifies the transported skill snapshot, records its loaded metadata
and starts only MCP servers required by the selected tools plus reporting.

`lib/tool_capabilities.py` is the shared policy for modality, server ownership
and coordinator modes. A text-only subset can use a reviewed text route even
when its broad profile also offers screenshots. Tool availability is still
separate from authorization to perform an external action. Neither skill
instructions nor a recipe may enlarge the authorized scope.

Semantic and headless adapters are optional worker capabilities, not nested
coordinators. Their indexes/browser sessions belong to one task. Recovery has a
separate reporting-only stage over frozen evidence; no source job is replayed or
retroactively accepted. The new review coverage manifest strengthens structural
checks without claiming that a model's file-coverage declaration proves review
quality. Independent acceptance remains an explicit host responsibility.

### Graph discovery before broad source exploration

For structural questions, route an initial read task to the explicit `graphify`
profile, narrowing `only_tools` to its advertised read catalog, or use
`workspace-graphify` when source edits and graph queries belong to the same task.
`workspace-graphify` defaults to the read-only Graphify catalog plus `Read`,
`Glob` and `Grep` in read mode, and to all workspace and Graphify tools in edit
mode. Verify workspace, repository identity and index freshness. Uncommitted
changes are not covered by the Cloud default-branch index. Missing authentication,
unavailable tools or an absent or stale repository must produce an explicit
limitation and a bounded local or Serena fallback, not repeated graph retries or
unrelated repository exploration. See [Graphify setup and evidence](GRAPHIFY.md).
