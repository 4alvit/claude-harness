# Coordinator API and evidence reference

This reference describes the implemented local coordinator contract. Read
[COORDINATOR.md](COORDINATOR.md) for architecture and delegation policy,
[INSTALLATION.md](INSTALLATION.md) for client registration and upgrades, and
[TROUBLESHOOTING.md](TROUBLESHOOTING.md) for operational recovery. The authoritative
schemas are in [coordinator_operations.py](../lib/coordinator_operations.py),
shared validation in [operation_contracts.py](../lib/operation_contracts.py),
and the MCP adapter in [coordinator_mcp.py](../lib/coordinator_mcp.py);
job policy and persistence are in [coordinator_jobs.py](../lib/coordinator_jobs.py).

See [operation/runtime reference](OPERATIONS_AND_RUNTIME.md) for host CLI usage,
`harness_capabilities` topics `operations` and `runtime`, exact schema discovery
and compatibility diagnostics. The parent MCP surface remains five tools.

Use [task recipes](TASK_RECIPES.md) for parent prompts and concrete submissions,
and [portable evaluation examples](examples/delivery-evaluation/README.md) for
synthetic inputs and generated read/edit payloads. Direct-runner skill and
continuation flags are intentionally distinguished from this API.

These tools belong to a trusted parent client. Ordinary workers receive
their selected task tools and reporting tool, not this coordinator catalog.
They do not automatically receive this document, other clients' conversations,
or verified-memory records.

## Startup, transport and configuration identity

[bin/harness-mcp](../bin/harness-mcp) accepts:

- `--allow-root PATH`: required and repeatable. Every root must resolve to an
  existing directory when the store opens. Resolved, deduplicated roots are
  sorted before recording the configuration.
- `--state-dir PATH`: defaults to `.state/coordinator` under this harness
  checkout. The state directory must be owned by the current OS user and must
  not itself be a symlink; it is made private. The SQLite database must not be a
  symlink. Use local storage.
- `--max-running N`: integer from 1 through 8, default 2. This counts reserved
  dispatching, running, cancelling and uncertain jobs, not just live processes.
- `--backend fcc|claude-native`: trusted startup selection; defaults to the saved
  installation, or legacy FCC when none exists.
- `--auth subscription|api`: native-only authentication policy, defaulting to the
  installation. API mode must be explicit; workers cannot change it.
- `--check`: prints tool names, serialized catalog bytes, supported protocol
  versions, transport and worker-inheritance metadata, then exits. It does not
  open the store, validate its saved policy, resolve allowed roots, start workers,
  check the proxy, or demonstrate a client connection.

The persisted startup identity contains a configuration version, the absolute
harness root, resolved allowed roots, concurrency limit and exact runner command.
Native pools additionally persist backend/auth; legacy pools without those
fields remain FCC. Reopening a pool preserves its original execution choice,
even if the checkout installation default later changes.
The runner command includes `sys.executable`, the Python interpreter executing
the MCP server. Clients sharing a pool must therefore resolve the same interpreter
as well as the same checkout and options. Different client `PATH` environments
can produce a policy mismatch even when their visible `harness-mcp` command is
identical. A changed identity is rejected; there is no in-place policy migration
command. Do not edit SQLite configuration or erase the job store to bypass this
check. Follow the installation and troubleshooting guides.

Startup is refused when `HARNESS_RUN_DIR` or `CLAUDE_HARNESS_CURRENT_RUN_ID` marks
the process as a delegated worker. This prevents accidental recursive delegation;
it is not a security boundary against code running as the same local user.
Allowed roots constrain eligible workspaces, not Bash filesystem permissions.

The server uses newline-delimited JSON-RPC over stdio. Supported MCP protocol
versions are `2024-11-05`, `2025-03-26`, `2025-06-18` and `2025-11-25`. It implements
`initialize`, `ping`, `tools/list` and `tools/call`; this version has no resources,
prompts, HTTP listener or streaming log subscription. Stdout is reserved for
protocol responses. Notifications receive no response; transport-level request
cancellation is not a substitute for `harness_cancel`.

Input lines are limited to 128 KiB, including their JSON envelope. Tool payloads
and complete response envelopes are each capped at 64 KiB. Oversized responses
produce an error instead of a partial JSON document. Duplicate JSON keys,
nonfinite numbers, NUL-containing strings, unknown tool fields and invalid types
are rejected. A Boolean is not accepted as an integer. String schema bounds are
character counts; task, acceptance and memory validation also enforce the UTF-8
byte bounds stated below. These limits do not represent model tokens.

Each server process admits at most four `harness_wait` calls and, separately,
two other tool calls at once. Each group has its own bounded executor; saturation
returns a busy error for that group without queueing another request. Waiting
does not consume cancellation/result capacity. Responses may finish out of order, so clients must
match JSON-RPC IDs. A tool validation error normally has `isError: true` and a
JSON text content block containing `ok: false` and `error`. Protocol errors use
JSON-RPC `error`. Successful tool results also appear as JSON in a text content
block. Neither a successful transport response nor a connected client proves
that the delegated task succeeded.

## `harness_capabilities`

All arguments are optional:

- `topic`: `summary` by default; also `profile`, `models`, `jobs`, `memory`, `skills`, `recipes`, `operations` or `runtime`.
- `profile`: at most 40 characters; defaults to `workspace` for topic `profile`.
- `repo`: at most 4,096 characters. Required for topic `memory`; must resolve to
  an existing repository directory within an allowed root.
- `query`: at most 256 characters and, for memory search, at most 512 UTF-8 bytes.
  If supplied through MCP it must be nonempty; omit it to retrieve recent records
  without a text filter.
- `limit`: integer from 1 through 10. Defaults to 10 for jobs/skills/recipes/operations, 5 for memory.
- `offset`: integer from 0 through 10,000, used for skills/recipes/operations metadata pagination; default 0.
- `name`: at most 120 characters; with topic `operations`, describe that exact
  operation's input/output schemas instead of listing metadata.

`summary` returns pool policy (including `execution.backend` and `execution.auth`), supported profiles/modes, current limits and
acceptance boundaries. `profile` returns the exact profile tool catalog and
its per-tool modes, read-only/image requirements and server mapping. The
profile-wide desktop lock describes the full catalog; actual runs derive it
from their selected subset. Submission mode can narrow that catalog further. `models` returns the reviewed registry, not live availability
or provider health. The runner and proxy validate fresh model metadata before
inference for FCC mode. Native `models` returns Claude aliases; its default is
`sonnet`, and account/model availability is not inferred from a catalog. Native
profile discovery omits the FCC-specific `research`/`full` profiles and reports
standard CLI mode. `jobs` returns recent job summaries; it is not a complete paginated
history API. `memory` performs the bounded, hash-validated search described below.
`skills` returns names, descriptions and path/hash/size metadata without skill
bodies; `recipes` returns bounded task
shapes and hashes. Both accept query/limit/offset and return `next_offset`, with
null marking the last page. They do not inject worker context automatically.
See [exact capabilities](CAPABILITIES.md) for recipe semantics and examples.
`operations` discovers the shared CLI/MCP contracts without expanding the initial
tool catalog. `runtime` reports the loaded process identity and pool compatibility;
`summary` includes the same runtime metadata. See [runtime diagnostics](OPERATIONS_AND_RUNTIME.md#runtime-compatibility-and-safe-upgrades).

After upgrading, use `{"topic":"summary"}` from the actual parent chat. The
deployed feature descriptors include `continue_browser_from`, `handoff_from`,
`max_handoff_utf8_bytes: 12288`, `candidate_id` and `workflow`. The latter points
to the host CLI; it is not a sixth MCP tool or permission to submit a workflow
manifest through `harness_submit`. See [client reconnection](INSTALLATION.md#reconnect-the-parent-mcp-client)
and the [complete connection/read check](examples/post-upgrade/README.md).

Example arguments to `harness_capabilities`:

```json
{"topic": "profile", "profile": "workspace"}
```

## `harness_submit`

Required arguments:

- `idempotency_key`: 1–128 ASCII characters matching `[A-Za-z0-9_.:-]`. Choose a
  stable identifier for one logical task and retain it across submission retries.
- `task`: nonblank text, at most 32,768 UTF-8 bytes. Name real inputs, scope,
  permitted effects and expected output rather than pasting a whole conversation.
- `workdir`: an existing directory inside an allowed root; at most 4,096
  characters. It is resolved before execution. Use an absolute path.
- `acceptance_criteria`: nonempty text, at most 8,192 UTF-8 bytes. These criteria
  are appended to the worker task, but the parent must actually perform the checks.
  Their prose is not parsed or machine-verified by `evidence_contract`.

Optional arguments:

- `profile`: default `workspace`, at most 40 characters. Supported profiles are
  `observe`, `desktop`, `workspace`, `browser`, `research`, `artifacts`, `services`,
  `services-write`, `semantic`, `headless`, `evidence`, `reverse` and `full`.
  Native Claude excludes `research` and `full`; discover the current pool's
  supported list with `harness_capabilities`.
- `mode`: default `read`; alternatives are `edit` and `act`, with the restrictions
  below.
- `only_tools`: 1–32 unique exact tool names from the selected profile, each at
  most 120 characters. Workspace read defaults to `Read`, `Glob`, `Grep`;
  workspace edit defaults to the workspace catalog. Every non-workspace profile
  requires an explicit list unless supplied by the selected recipe. Automated runs additionally retain the mandatory
  reporting tool; excluding it from this list does not disable reporting.
- `model`: for FCC, a reviewed alias, exact catalog ID, supported FCC route, or
  the explicit `auto-free` round-robin policy,
  at most 160 characters. Omission selects the exact-tool modality/profile
  default; the runner checks the live catalog. The optional `local` route checks
  the pinned local Ollama inventory instead and automatically uses the separate
  local-only proxy on port 18083. `auto-free` fetches fresh catalog metadata at
  submission, assigns one eligible exact route, and returns both requested
  policy and `selected_model`; it never runs the full pool against one task.
  For FCC `auto-free`, the coordinator defaults the per-response output cap to
  32,768 tokens to admit a wider set of eligible routes. Override it with
  `max_output_tokens` when needed. See [model selection](MODELS.md#distribute-independent-runs-across-the-eligible-pool)
  and [local setup and limits](LOCAL_MODELS.md).
  For native Claude, use `sonnet`
  (default), `opus`, `haiku` or an exact `claude-*` ID, at most 128 characters.
  Native availability is determined by the installed CLI and account, without
  an FCC catalog check. There is no silent provider or payment-mode fallback.
  See [MODELS.md](MODELS.md) and [native models](NATIVE_CLAUDE.md#authentication-and-model-selection).
- `timeout`: execution timeout in seconds, from 1 through 7,200, default 600.
  Fractional values are allowed within this range. This is not a queue expiry.
- `max_turns`: integer from 1 through 100, default 20.
- `max_output_tokens`: optional integer from 1,024 through 81,920. This is a
  per-response cap, not a whole-run budget. It is available for FCC `auto-free`
  and exact `:free` catalog routes only; it participates in model eligibility,
  submission identity, dispatch and runner-evidence checks. For coordinator
  jobs with `model="auto-free"`, omission selects 32,768 automatically.
- `evidence_contract`: optional version 1 host-authored object, at most 24
  requirements and 16 KiB of canonical UTF-8 JSON. Each requirement pins an
  absolute normalized in-workdir source path and lowercase SHA-256, with kind
  `complete_line`, `read_complete` or `literal_search`. Exact fields, byte limits
  and executable examples are in [evidence task contracts](EVIDENCE_TASK_CONTRACTS.md).
  This object requires the matching selected evidence tools and becomes part of
  submission identity. It is distinct from the direct runner's file-path flag
  `--evidence-contract`; a file path is not accepted in this MCP field.
- `candidate_id`: an immutable code candidate captured by this store, at most
  80 characters. Workspace `read` and `edit` stages materialize that version in
  a fresh worktree; they must use its original repository and subdirectory.
  It cannot be combined with `base_commit`. Capture and inspect candidates with
  the host [workflow CLI](CODE_WORKFLOWS.md); no candidate-capture tool is added
  to workers or the five-tool parent MCP catalog.
- `continue_browser_from`: completed successful predecessor **job ID in this
  store**, at most 80 characters. Continues owned browser tabs, not a model
  conversation. Requires browser/full profile and selected Chrome tools.
- `handoff_from`: completed successful source **job ID in this store**, at most
  80 characters. Appends bounded, explicitly untrusted prior observations.
  Independent of browser continuation; either or both fields may be used.
- `base_commit`: edit mode only. The current engine requires an exact,
  locally resolvable 40-character Git commit ID, not a branch name or abbreviated
  SHA. Defaults to the source checkout's `HEAD`; uppercase hex is normalized.

These are the public MCP bounds. Some internal Python methods have broader
bounds, such as a 30-second wait; they do not expand the MCP API.

### Modes and worktree isolation

`read` accepts only the maintained read-tool subset. Workspace read cannot select
Bash, Edit or Write. Other profiles still require an exact tool list and each
tool must pass read-mode validation. Discovery of a tool in a profile does not
mean every mode can use it.

`edit` accepts only `workspace`. The whole Git repository must be within an
allowed root, with a clean source checkout including untracked files. The source
`HEAD` and cleanliness are checked again at dispatch. A detached worktree is
created at the selected base under `<state-dir>/worktrees/<job-id>`; a submitted
repository subdirectory is preserved within it. Worktree creation does not copy
ignored environments or untracked dependencies. The coordinator retains the
worktree and does not automatically commit, merge, push or remove its changes.
Relative edits are isolated; absolute-path writes and network effects are not.

`act` accepts scoped non-workspace profiles and exact tools for authorized
operations. It rejects both `workspace` and `full`. `full` is therefore available
through this coordinator only with a permitted `read` subset; its full mutation
catalog remains a direct-runner capability, not a coordinator shortcut.

The MCP API has no singular `skill`, `context_from`, `continue_browser`, `executable`,
`proxy_port`, `lock_file`, shell-command or arbitrary environment argument.
Their direct-runner equivalents are not forwarded by this server; use the
plural `skills` array for explicit local workflow selection. Unknown fields
are rejected. Use `handoff_from` for compact observations and
`continue_browser_from` for browser ownership. Neither resumes the previous
model conversation; submit an explicit, independently scoped new task.

### Optional skills and recipes

`skills` accepts zero to eight unique safe local names, each 1–63 characters.
Selected raw files together must fit 64 KiB. Their exact UTF-8 bytes and hashes
are frozen in the resolved job request; queued dispatch never looks them up
again by name. An empty array or no selection contributes no body. These
instructions remain user context and cannot expand tools or authorization.

`recipe` names a maintained task shape discovered through topic `recipes`.
It supplies profile, mode, tools, skills, timeout and turns when omitted. Explicit
profile/mode must match it; explicit tools/skills must be subsets; explicit time
and turns cannot exceed its ceilings. The recipe's acceptance floor supplements
the caller's concrete `acceptance_criteria`. Invalid overrides fail before queue
reservation. Without a recipe, existing defaults remain workspace/read,
600 seconds and 20 turns. Explicit model selection is preserved in both cases.

Recipe content and selected skill hashes are included in result provenance.
Reusing the same key and original payload returns the pinned job after local
recipes or skills change. A new key selects the current installed versions.
The private frozen skill transport does not add a sixth coordinator tool.

### Stage transitions and compact evidence

The two job references below carry browser ownership and bounded observations.
For actual code changes, use the separately captured `candidate_id`; an old
worker's textual description is not a code snapshot. The
[code workflow example](examples/code-workflow/README.md) shows capture, fresh
candidate worktrees, host checks and read-only review as one bounded sequence.

Both references must identify jobs from this store with completed/succeeded,
matching final runner evidence and released execution, worker and controller
ownership. Cancelled, live, failed, uncertain and host-resolved uncertain sources
are rejected. The original workspace must retain its allowed identity; an edit
source must still use its exact store-owned worktree. Files, source job/request
identity and execution workspace are snapshotted at submission and revalidated
immediately before launching the next runner. A stale, replaced, symlinked or
inconsistent source fails before that launch. This is same-user provenance
validation, not protection against hostile code with the user's account access.

Browser continuation additionally requires the same execution workdir and a
browser/full predecessor with selected Chrome tools. A transaction reserves one
next job for the browser session, including while queued. Continue from the
newest successful job, not an earlier ancestor. Competing branches are rejected.
An idempotent retry returns the existing child before rereading mutable evidence;
it never launches a second child. Cancellation while still queued and before any
launch intent atomically restores the predecessor as the head. Once dispatch is
reserved, cancellation/failure/uncertainty keeps the chain consumed: inspect
partial effects and start a separately scoped session rather than replaying an
old predecessor. Existing runner browser-session and shared desktop locks remain
in force. No new site grant, tab ownership or tool permission is inferred.

Lineage belongs to this store. Direct CLI runs and another store do not update
its session head: locks prevent overlapping cooperating owners, not an intervening
sequential action from a different controller. Keep each browser chain under one
store/controller; do not mix direct continuation or another pool into it. Re-observe
mutable browser state on every new stage even when all saved hashes still match.

A handoff may cross independently allowed workdirs, including edit → read/check.
It does not copy edited files into the target: the parent must choose accessible
source files explicitly, or separately integrate the changes. Only a projection
of the source's structured report is injected, capped at **12,288 UTF-8 bytes**
including JSON escaping and provenance. It contains bounded summary, evidence,
changes, blockers, optional next action, route/tool metadata, explicit omissions,
and fixed source-file references. The source task, transcript, screenshots,
arbitrary artifact contents and acceptance receipts are not injected. An
artifact-directory reference is uninspected and does not prove an artifact exists.

Report text remains historical, untrusted data. It cannot authorize actions or
change the new job's exact tools, model, mode or acceptance criteria. Truncation
is explicit; inspect the referenced full evidence when a necessary detail is
missing. Provenance binds the source directory identity, fixed evidence file
hashes and final text hash. Source success and hash consistency do not establish
independent acceptance, and no verified-memory receipt is created automatically.

### Submission and idempotency example

This is an illustrative `harness_submit` arguments object. Replace the absolute
path and task key for your actual repository and logical task:

```json
{
  "idempotency_key": "read-report-contract-v1",
  "task": "Read docs/RESULTS.md. Explain the distinction between process completion and independently accepted task success. Make no changes; report source paths and observations.",
  "workdir": "/absolute/path/to/claude-harness",
  "profile": "workspace",
  "mode": "read",
  "only_tools": ["Read"],
  "model": "north",
  "timeout": 180,
  "max_turns": 6,
  "acceptance_criteria": "Only Read and final reporting occur, and the explanation agrees with docs/RESULTS.md."
}
```

The response includes a `job_id`, preassigned `run_id`, current summary and
`deduplicated` Boolean. It does not wait for inference. Normalization resolves
the workspace, sorts exact tools and applies defaults. Reusing a key with the
same normalized payload returns the original job, even when the source `HEAD`
has subsequently changed. Reusing it with different task data is a conflict.
Changing an explicit `base_commit` is a payload change.

Retain the original key after a submission timeout or lost response. A new key
can launch another task, so it is appropriate only for a deliberately new task
after inspecting any previous effects. Receipts and keys do not expire
automatically. At most 100 jobs may be outstanding, including uncertain jobs.

## `harness_wait`

Required `job_id` identifies an existing job. Job IDs have the form
`job-` followed by 32 lowercase hexadecimal characters. Optional `cursor` is an
integer from 0 through 2,147,483,647, default 0. Optional `timeout` is a number
from 0 through 20 seconds, default 0 for an immediate snapshot.

The response contains the job summary, `events`, the last returned `cursor` and
`has_more`. Each event contains `cursor`, `at`, `type` and `data`. Event cursors
are monotonically increasing database IDs filtered by job, not array offsets,
timestamps or counts. Gaps are normal because other jobs share the event store.

At most 50 events are returned per page. Keep the returned cursor and supply it
on the next wait. If `has_more` is true, continue paging even when the job is
already terminal. An empty page retains the supplied cursor. Wait returns when
events exist, the job is terminal or uncertain, or the deadline expires. A wait
timeout does not cancel a job. Calls read events; they do not stream the model's
transcript or synchronously reconcile other jobs.

For example, use the real returned job ID and cursor in place of these
illustrative values:

```json
{"job_id": "job-0123456789abcdef0123456789abcdef", "cursor": 0, "timeout": 20}
```

## Job states, scheduling and cancellation

Normal progression is `queued` → `dispatching` → `running` → a terminal state.
Events also identify worker and runner startup; an event type need not equal the
current job state.

- `queued`: intent and idempotency receipt are saved; no execution slot is held.
- `dispatching`: a slot is reserved while the detached worker and runner start.
- `running`: the runner was started; the worker's task is not yet independently
  accepted.
- `cancelling`: cancellation is requested and reconciliation is waiting for the
  owned runner to stop or expose a final outcome.
- `uncertain`: ownership or evidence cannot establish the outcome. This is not
  terminal, retains its slot and returns immediately from wait. Reconciliation
  can still establish a terminal outcome if valid evidence becomes available.
- `completed`: matching runner evidence reports process completion and exit 0.
  Check `task_outcome` separately; completion is not independent acceptance.
- `failed`: setup, execution or evidence failed. It does not assert that the
  target was left unchanged.
- `cancelled`: queued work was cancelled or the runner reported cancellation.
  Prepared worktrees and completed effects may remain.
- `resolved_uncertain`: a trusted host operator recorded inspection and released
  the slot. The outcome remains uncertain and unverified; this is terminal.

One elected, initialized MCP server per pool reconciles and dispatches on a
two-second tick. Other clients retain their protocol connections without
duplicating background maintenance; another client takes over when the owner exits.
Detached workers can outlive a parent client. If every client disconnects, queued
dispatch requires one to reconnect; this is not an always-running daemon.
The pool reserves only one job with selected Chrome/Peekaboo tools (or `full`
with `Bash`) at once and also preserves the runner's shared desktop lock.
A text-only `full` subset and isolated headless sessions do not take that lock. Other
authorized desktop automation and the human user are outside that lock.

Each dispatch now separates supervisor ownership (`worker.lock`) from workload
ownership (`execution.lock`). Private descriptor identities bind inherited
leases to the assigned run. The runner forwards execution and applicable
desktop/browser leases through the process-local FCC launcher into the actual
Claude process. A finished-looking result cannot release capacity while workload
ownership remains live, even after the runner exits. Host resolution also refuses
live execution ownership. Descriptors are closed rather than explicitly unlocked
so another inheriting process keeps its ownership.

Before runner launch, the job records `launch-contract.json`, binding its run ID,
submitted/resolved request hashes and a fresh nonce. A private receipt descriptor
lets the runner record `prelaunch-failure.json` for a configuration failure before
it attempts to start a task process. The descriptor is closed before that attempt
and is not forwarded into the task. A matching receipt, observed nonzero runner
exit and released workload ownership establish `failed` with
`process_status: prelaunch_failed` and `worker_launch_attempted: false`.
Missing, contradictory or invalid proof retains uncertainty; an exit code alone
cannot establish that no task started. Any prepared worktree is retained.

These leases cover the reviewed launcher/Claude chain. They are not an OS-wide
process tree sandbox: arbitrary descendants can close inherited descriptors,
and lock release does not prove rollback or absence of external effects. Abrupt
unverified exits retain their reservation until evidence or a truthful host
inspection resolves them. Do not signal a stored PID to bypass that recovery.

`harness_cancel` takes only the required `job_id`. It returns a summary promptly,
not proof that all actions have stopped. Queued jobs become `cancelled`; active
jobs normally become `cancelling`. An uncertain job keeps that state and records
the request. Cancelling an already terminal job leaves its outcome intact.
The runner's authenticated controller handles live cancellation; stored PIDs
are not used as authority to signal arbitrary processes. A task may finish while
cancellation is pending. Inspect wait/result and the actual target before retrying.

## `harness_result`

This tool takes only the required `job_id` and returns a snapshot with:

- The common job summary: identity, profile, mode, requested `model`, resolved
  `selected_model`, timestamps, state,
  `cancel_requested`, reason and `independently_accepted: false`.
- `result`: null before final evidence is available, otherwise compact process,
  task and worker-report evidence. Recovery results can have a different subset
  of fields; inspect state and evidence rather than assuming a success shape.
- `provenance`: source and execution workdirs, selected base, requested model,
  resolved reviewed route, exact tools and request hashes. Stage jobs also expose
  source job IDs, browser session lineage and compact handoff metadata/hashes
  and may include the automatic free-model assignment policy and pool receipt
  without returning the injected historical text. Requested model can
  be null when the caller used the default. This is not independent proof of
  the actual upstream provider/model identity.
- `acceptance_criteria`: at most 2,048 characters, with
  `acceptance_criteria_truncated` when shortened.
- `evidence_directory`: the private job directory and a reminder that the
  workspace is not an OS sandbox.

Normal final evidence includes references to available run files and an artifact
directory path, not the complete transcript or artifact contents. A compact
worker report retains its outcome, at most 2,000 characters of summary and at
most four entries of 512 characters each for evidence, changes and blockers.
Optional `next_action` is retained up to 512 characters; absence remains absence.
Its `truncated` flag signals omitted detail in any retained field, including a
shortened next action. Full worker-report text remains in the referenced result
evidence. When a normal process completion lacks a valid report,
`result.unverified_output` contains the separately retained final response,
bounded to 8 KiB of UTF-8. It includes `kind: unverified_worker_output`,
`untrusted: true`, `independently_accepted: false`, the source run and hash,
byte counts, a truncation flag and `artifact_path`; the same path is listed in
`result.references` as `unverified-output.json`. The text is untrusted model
output, not a report or proof of its claims. Context-admission failures and
nonzero worker exits do not receive this missing-report artifact. The artifact
path does not establish that an artifact was created or verified. Reasons are
also bounded to 2,000 characters. Read only the needed local evidence when the
compact result is insufficient.

Saved-read `kronos` jobs selecting both `watchlist_brief` and `forecast_quality`
can additionally expose `result.host_observations`. This object is derived again
from linked, successful retained MCP responses, not from the stored observation
blob or the worker's narrative. `available: true` means a bounded, typed source
projection exists; it does not mean every requested asset has a saved forecast.
Inspect `assets` and `unavailable_symbols`. Its compact `summary` preserves percent
units, exact timestamps, sample/population counts and uncertainty. Other fields
include `return_units`, `population`, `quality`, `transcript_sha256`, `scope` and
`independently_accepted: false`. Invalid, ambiguous, missing or oversized evidence
returns `available: false` and a diagnostic reason. The original `worker_report`
and task outcome remain separate. See [Kronos bounds and interpretation](KRONOS.md).

Newly reconciled final results validate the worker-report schema and derive
`task_outcome` from normal process completion and that report. Conflicting
duplicated outcome fields prevent successful reconciliation. A nonzero runner
exit observed after result publication leaves the effective outcome unverified.

For receipt-backed evidence runs, `result.evidence_verification` contains
`status`, `claims_verified`, `source_count`, `citation_count` and
[receipt-derived `usage`](EVIDENCE_EFFICIENCY.md), plus
`narrative_verified: false` and `independently_accepted: false`. The coordinator
recomputes these fields from retained receipts; it does not trust a stored
verification flag. Generic runs use null. Full canonical source/citation facts
remain in the referenced `result.json`; compact worker reports omit
`evidence_claims` and set `truncated: true` when nonempty claims are omitted.
Legacy runs without the new pinned reporting contract are not retroactively
required to produce receipts. See [evidence reporting](RESULTS.md#evidence-selected-reports).

For jobs with a selected evidence contract, `result.task_verification` contains
`contract_sha256`, `requirements_passed`, process-aware `contract_passed`, and
an ordered `requirements` list of `id`, `kind`, `passed` and failure `code` when
applicable. It also retains `narrative_verified: false` and
`independently_accepted: false`. Canonical citation/search detail remains in the
runner result; the compact projection omits it. No selected contract yields no
positive contract assertion. A failed process or unmet predicate prevents a
claimed success, and a late nonzero runner exit clears `contract_passed`.
The coordinator binds the stored request, runner metadata and private contract
before replaying evidence; it does not trust a worker-supplied verification flag.

Newly reconciled final results include `result.diagnostic`: null or a compact
`code`, `source`, `retryable_unchanged: false`, and `next_action`. Known codes are
`context_budget_exceeded`, `max_turns_exceeded`, `invalid_worker_report`, and
`missing_worker_report`; see [result semantics](RESULTS.md). These observations
do not authorize replay, acceptance or publication. Older finalized database
results may lack this field; inspect their retained run evidence as needed.

`independently_accepted` remains false in the coordinator result even after a
separate host attestation is recorded. Verified-memory receipts are a separate
provenance surface; they never rewrite historical runner or coordinator outcomes.
See [RESULTS.md](RESULTS.md) for worker reporting semantics.

## Host acceptance receipts and verified-memory search

[bin/harness-memory](../bin/harness-memory) calls
[verified_memory.py](../lib/verified_memory.py). Recording is a trusted host
attestation after real checks, not an automated verifier or an MCP worker tool.
The recorder refuses an environment marked as a delegated worker. The selected
run must have consistent completed/succeeded status and result evidence, with
exit 0 in its status. This prerequisite alone does not establish acceptance.

`record --receipt-input PATH` reads at most 32 KiB of JSON containing exactly
these seven caller fields:

- `run_id`: the actual finished harness run ID, not its coordinator job ID.
- `repo`: the existing directory whose accepted revision and evidence are being
  recorded. Use its absolute path.
- `base_commit`: the full, lowercase 40- or 64-character hexadecimal revision
  actually tested. This value is supplied by the verifier; the recorder does
  not prove the current checkout matches that revision.
- `summary`: nonblank text of at most 2,000 UTF-8 bytes.
- `verifier`: nonblank identity/description of at most 200 UTF-8 bytes.
- `checks`: 1–64 named Boolean entries, all exactly `true`. Check names must be
  nonblank and at most 160 UTF-8 bytes. Name checks that were actually performed.
- `evidence_paths`: 1–12 distinct independent evidence files. Use existing
  absolute regular-file paths inside the recorded repository or selected run
  directory. Arbitrary `/tmp` evidence is not accepted. Paths containing `..`
  or disallowed symbolic-link access are rejected.

The recorder additionally hashes the run's `status.json`, `result.json`,
`task.md` and `stdout.jsonl`. All run and independent evidence together must fit
within 64 MiB; the generated receipt must fit within 32 KiB. Store checks do not
run tests or inspect the application on the caller's behalf.

The following JSON shows the shape only. Its run ID, SHA, path, verifier and
passed checks are placeholders, not an attestation to submit unchanged:

```json
{
  "run_id": "20261005T120000Z-0123abcd",
  "repo": "/absolute/path/to/repository",
  "base_commit": "0123456789abcdef0123456789abcdef01234567",
  "summary": "Verified the delegated report against the named source files.",
  "verifier": "REPLACE with the person or trusted parent performing these checks",
  "checks": {
    "exact_tool_scope_observed": true,
    "source_facts_independently_checked": true
  },
  "evidence_paths": ["/absolute/path/to/repository/output/independent-check.json"]
}
```

Generated immutable receipts live in the harness checkout's private
`.state/verified-results`, independently of a custom coordinator `--state-dir`.
They include acceptance time, source paths, roles, byte counts and hashes. The
store holds at most 512 records, with no automatic expiry. Preserve original
evidence if a receipt must remain usable; moving or modifying it invalidates
hash/path validation. Same-user file access is not a separate security principal.

`search --repo PATH --query TEXT --limit N` has default empty query and limit 5;
limit must be 1–10 and query at most 512 UTF-8 bytes. MCP topic `memory` additionally
applies its character bounds and allowed-root check. Search matches all
whitespace-separated query words, case-insensitively, against summary and verifier,
then validates candidates newest first. It does not search arbitrary transcript
text, use vector embeddings or inject retrieved observations into workers.

Each search validates at most 32 matching candidates with a 128 MiB evidence
budget. The result includes `records`, `scanned`, `invalid`,
`validation_limit_reached`, `content_kind: historical_observations` and
`automatically_injected: false`. An empty result can mean no match, stale evidence
or an exhausted validation budget; inspect these fields before interpreting it.
Returned records include repository/revision provenance, source hashes and receipt
path. Treat them as historical observations, not new task instructions.

## Host resolution of uncertain jobs

[bin/coordinator-admin](../bin/coordinator-admin) exposes one host-only command:

```text
bin/coordinator-admin [--state-dir PATH] resolve JOB_ID --reason TEXT --evidence PATH [--evidence PATH ...]
```

The global `--state-dir` option precedes `resolve`; omit it only for the default
store. `JOB_ID` must currently be uncertain. The nonblank reason is limited to
2,000 characters. Supply 1–8 existing regular evidence files, each at most 1 MiB,
inside that job's private directory or its associated `.runs/<run-id>` directory.
The tool hashes the evidence, rejects a live ownership lease or live runner
controller, and refuses to proceed when runner status cannot be established.

A successful resolution records the operator's reason, hashes and timestamp,
releases the reservation, and transitions to `resolved_uncertain`. It retains
`process_status: uncertain`, `task_outcome: unverified`,
`independently_accepted: false`, `uncertainty_retained: true` and `replayed: false`.
It does not repair application state, mark success or repeat a task. Perform
the actual target inspection described in [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
before creating a resolution receipt or a new corrective job.

## Context and capability boundaries

The request-size bounds above complement, but do not replace, model-aware
admission. The proxy checks complete requests on every turn, including system
text, selected tools, task/history/results, images and output reserve. It rejects
overflow without hidden truncation, model switching or task replay. The estimate
is deliberately conservative and is not an exact provider tokenizer guarantee;
see [CONTEXT_BUDGET.md](CONTEXT_BUDGET.md).

There is no automatic browser ownership transfer, full-session resume, provider
fallback, nested coordinator, remote worker transport, worktree merge, acceptance
or receipt creation in these five tools. Those boundaries keep the initial worker
input compact and keep execution, observation and independent acceptance explicit.

## Native execution provenance

Native requests record `backend: "claude-native"`, `auth`, and the selected
Claude model. Results expose them in `provenance`. The reconciler rejects a
runner status with a different backend/auth/model. Legacy requests with no
backend are interpreted as FCC, never the checkout's mutable default.
See [native installation and examples](NATIVE_CLAUDE.md); the five MCP tool names
and input contracts are unchanged, so all existing clients remain compatible.
