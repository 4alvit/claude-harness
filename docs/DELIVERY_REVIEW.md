# FCC delivery quality and simplification review

Review date: 2026-10-05. Source baseline:
`79c9b029bea37f65882a3c97af08b47862e3a2b9`. Three independent source reviews covered
delivery/acceptance, coordinator failure handling, and context/capability
architecture. The parent independently inspected findings, repeated the two
coordinator fault probes, and ran three synthetic tasks through each of two
actual FCC routes: six worker runs through the stdio coordinator. The numbered
sections preserve that baseline's findings and proposed changes. Subsequent
implementation is recorded separately below; historical evidence is unchanged.

The later documentation publication includes [portable task prompts, fixtures
and checks](examples/delivery-evaluation/README.md) and [invocation/context
recipes](TASK_RECIPES.md). Original private evidence remains unchanged. The
published function checks are no longer a hidden benchmark for future runs.

## Disposition after the baseline audit

The readiness follow-up fixes the three reproduced coordinator defects:
ambiguous runner exits retain capacity with stronger launcher lifetime ownership
and explicit prelaunch evidence; long waits have separate bounded capacity from
control calls; compact reports retain bounded `next_action` and truthful
truncation. See [the current API](COORDINATOR_API.md),
[implementation decisions](COORDINATOR_REVIEW.md) and
[follow-up validation](VALIDATION.md) for the supported behavior and its limits.

PR #4 subsequently implemented the staged composition proposed in section 7:
explicit MCP browser continuation, bounded hash-bound observation handoffs and
host-driven code workflows with immutable candidates. It was merged and deployed
on 2026-10-06; see [the deployment record](VALIDATION.md#2026-10-06-working-installation-and-mcp-reconnection)
and [code workflow walkthrough](examples/code-workflow/README.md).

The broader evaluation, tool-metadata and output-budget proposals in sections
4–6, generalized report recovery and optional artifact-verification receipts
remain proposals. The published synthetic examples and one successful live
code workflow are not a repeated frozen-corpus benchmark. Closing the reproduced
defects does not establish model parity, all-descendant sandboxing or a general
task success rate.

The goal is more independently accepted useful work per task and less parent
supervision. A larger tool catalog, more simultaneous workers, or more initial
instructions does not establish that result. The current architecture can
improve without another orchestration framework or a growing JavaScript bundle.

## What was measured

The first three live cases used explicit `north`, the reviewed
`open_router/cohere/north-mini-code:free` route, and synthetic local fixtures.
Current cached catalog evidence was within the six-hour policy, with advertised
256,000 context and 64,000 completion capacity and zero advertised pricing.
These are route/catalog observations, not proof of the actual provider identity.
The test pool used two slots and a separate private state directory. It did not
change production client settings, service credentials, GUI state or project code.

1. **Extract structured tariff data:** Read plus reporting, three CLI turns,
   three admitted inference requests. The answer correctly converted 53.81
   cents/kWh to 0.5381 USD/kWh and returned billing day 17. Runner duration was
   **10.631 seconds**; the first request contained **9,700 JSON bytes**.
2. **Handle missing input:** Read plus reporting, three CLI turns, three admitted
   requests. A null required billing day produced `needs_input`, a concrete
   blocker and an appropriate `next_action`, with no invented value or writes.
   Runner duration was **13.021 seconds**; initial JSON was **9,807 bytes**.
3. **Repair code in an isolated worktree:** Read, Edit, Bash and reporting,
   seven CLI turns, six admitted requests. FCC fixed a half-open daily interval
   function to handle midnight crossings and empty equal endpoints. The parent
   reran the twelve visible boundary subcases and **12,960 additional hidden
   cases**: every minute for nine boundary pairs. Only the intended source file
   changed; tests and the original checkout stayed unchanged. Runner duration
   was **16.729 seconds**; initial JSON was **11,951 bytes**.

All three North cases met their scenario-specific acceptance criteria. Correct `needs_input`
is success for the missing-input evaluation, not a claim that tariff setup was
completed. The parent additionally checked exact Read targets, paired tool
responses, no task-tool errors, report-after-actions and terminal-after-results.
Maximum conservative input reservations were respectively 12,026, 13,156 and
20,044 units. Bytes/reservations are not exact provider token measurements.

The code task's first report had an empty optional `next_action`, which the
validator rejected. FCC corrected the report once without repeating the edit
or tests. The missing-input case exposed a separate compact-result defect below.
The initial edit submission was rejected before model launch because the
parent's baseline test generated untracked `__pycache__`. Adding a fixture
`.gitignore` fixed preparation; the two repeated read submissions deduplicated
to their original jobs. There were three live worker runs, plus this recorded
prelaunch fixture error, not an undisclosed successful-only sample.

Durations use immutable runner `started_at`/`finished_at`, not the later
observer reconnect time. Queue-to-final durations were 10.873, 13.190 and 17.109
seconds. Claude CLI cost fields were not treated as authoritative OpenRouter
billing. This tiny sample is not a statistical quality benchmark,
a GUI/service evaluation or evidence of parity with a parent model.

Private evidence is in `.state/delivery-audit-20261005/`: evaluator and resume
scripts, submitted tasks, job/results, model-health subset, independent
acceptance and visible/hidden test results. Named live runs are
`20261005T224950Z-184a7e8c`, `20261005T224950Z-afe1a7ea`, and
`20261005T225041Z-67f548e8`. These private files are not distributed in Git.
Original `.runs` evidence remains unchanged; evaluation acceptance is external.

### Same scenarios on a second route

The parent repeated the same task texts, source fixtures, tool subsets and
acceptance criteria with explicit `nemotron`, the reviewed
`open_router/nvidia/nemotron-3-super-120b-a12b:free` route. Catalog-advertised
context was 262,144 and completion capacity 235,929, with zero pricing. A
separate two-slot pool retained independent queue/idempotency state. Task text
was identical; route/configuration paths make complete wire requests differ.

- Extraction passed in **11.998 runner seconds**, with three inference requests,
  9,782 initial JSON bytes and no report correction.
- Missing-input handling passed in **11.592 runner seconds**, with three
  inference requests, 9,889 initial bytes and no report correction. Its valid
  next action was again lost in the compact MCP result.
- Code repair passed the twelve visible and 12,960 hidden cases in **20.945
  runner seconds**, with seven inference requests, 11,991 initial bytes and no
  report correction. Queue-to-final time was **33.146 seconds** because this
  third job waited for a pool slot; it must not be presented as model latency.

Nemotron ran the initially failing tests before editing, then reran the same
command successfully after the edit. The first parent diagnostic rejected any
task-tool error and therefore rejected this expected baseline failure despite
the stated task acceptance criteria being satisfied. That strict diagnostic is
preserved privately. The outcome-oriented evaluator now explicitly allows this
case only when the same test command succeeds after the edit and independent
checks pass. This is an evaluator correction, not an extra successful model run
or a hidden retry. The original worker/run evidence remains unchanged.

Both routes satisfied the three scenario contracts. North was faster on this
single code edit; Nemotron avoided its report-format correction. Neither is a
general winner on this evidence. The hidden cases are assertions about one
function, not thousands of independent agent tasks. Choosing a route per task
class needs repeated, frozen-corpus comparisons rather than these isolated times.

Second-route evidence is under the private `nemotron/` subdirectory. Runs:
`20261005T225852Z-42d20cc8`, `20261005T225852Z-fa418319`, and
`20261005T225852Z-95509659`. `validate-evaluation.py` preserves the independent
checks and hashes for each route. At this review's baseline, the five-tool parent
catalog was **3,540 serialized JSON bytes**. It is 3,756 bytes after PR #4;
the shared worker contract remains 3,020 bytes. See [current accounting](CONTEXT_BUDGET.md#pinned-tokenizer-diagnostics-and-offline-preview).

## 1. Preserve job ownership through runner failure — P1

The detached supervisor's branch in
[`coordinator_jobs.py`](../lib/coordinator_jobs.py) marks a job `failed` when
its runner exits without verified final evidence. That terminal state releases
the pool reservation. However, [`bin/harness`](../bin/harness) starts the actual
Claude process in a separate session, without propagating the coordinator's
lease into that descendant. A killed runner can leave task work alive.

The parent repeated the agent's bounded offline reproducer. It killed only a
known temporary fixture runner, observed exit -9, then observed its descendant
continue writing a heartbeat. The job became `failed`; a queued job transitioned
to `dispatching`. Dispatch was intercepted so the second fixture never launched.
The source branch is around `coordinator_jobs.py:703`; child launch is around
`bin/harness:780` at the recorded baseline.

**Proposed change:** retain `uncertain` and its reservation whenever execution
may have started without a verified finish. Separately define a durable,
identity-bound receipt for known failure **before** worker launch. Ordinary
model/config/proxy preflight failures currently can occur before `.runs/status`
exists. Treating every missing-result case as uncertain would retain slots for
common harmless setup failures; classifying by exit 2 or absent files is also
insufficient after an arbitrary crash. Test both paths explicitly.

Review descendant lifetime ownership through the actual launcher chain, not
just a PID check. Changing one terminal branch is a containment measure, not
proof that an orphan was stopped. A second temp-only probe simulated the state
change to uncertain and showed that host resolution could succeed while the
orphan heartbeat continued: current guards establish lease/controller liveness,
not all task descendants. Host resolution must remain a truthful inspection
attestation until stronger descendant ownership is implemented and validated.

**Acceptance:** crash the runner at launch and during execution; retain the slot
while outcome is ambiguous; do not dispatch queued work over it; distinguish a
proved prelaunch failure; preserve no-replay behavior. Never signal an unrelated
process merely because a stored PID has been reused. Include real runner/CLI
fixture coverage after any lease propagation change.

## 2. Keep control requests available during waits — P2

[`coordinator_mcp.py`](../lib/coordinator_mcp.py) uses one four-slot semaphore and
executor for all tool calls. Four long `harness_wait` requests occupy every slot;
`harness_cancel` is rejected with JSON-RPC -32000 rather than recording intent.
The parent reproduced this through a real stdio server using two-second waits:
the rejection was immediate, and `cancel_requested` remained false. Public waits
can last twenty seconds. It is a control availability defect, not an observed
twenty-second benchmark.

**Proposed change:** maintain bounded but separate wait/control admission, or
reserve control capacity so long polling cannot exclude cancellation. Keep
request/response limits and protection against unbounded threads.
**Acceptance:** saturate waits, issue cancel/result from the same connection and
prove prompt handling without executing a worker or contacting a provider.

Both reproduced coordinator cases are recorded in the private executable
`coordinator-probes.py` and `coordinator-probes-20261005T225350116832Z.json`.
All fixture descendants self-terminated; these tests did not touch live jobs.

## 3. Preserve actionable output and recover reports deliberately — P2

The report schema in [`run_reports.py`](../lib/run_reports.py) permits
`next_action`; the compact report builder in
[`coordinator_jobs.py`](../lib/coordinator_jobs.py) discards it. The live
missing-input worker correctly returned “Provide the billing_day value for
tariff configuration”. The parent MCP result omitted that field and reported
`truncated: false`. An independent offline blocked-report case reproduced the
same issue. The full private report remains available; this is lossy delivery,
not corrupted evidence.

**Small fix:** retain a bounded optional `next_action` and include any shortening
in the truncation signal. Cover absent, short and maximum-length values and both
`blocked`/`needs_input`. This reduces unnecessary raw-log retrieval without
adding worker instructions or tools.

There is also a known completed read task that ended without a report:
`20261005T220659Z-78de2be3` performed two Reads and exited in three of eight
allowed turns. It was correctly unverified; deadline/turn exhaustion was not
the cause. First expose bounded diagnostics distinguishing missing report,
invalid report, process failure and actual task failure. Then evaluate an
explicit **separate verification/reporting follow-up** that reads original
evidence but cannot replay task actions. It must not rewrite historical evidence
or convert generated prose into independent acceptance. Today’s successful
report correction shows that the existing schema-repair path should be kept.

Keep the existing successful-run memory gate for now: today's code tasks
ultimately reported successfully. If future measurements demonstrate useful
artifacts from incompletely reported runs, evaluate a separate opt-in
artifact-verification receipt with exact content hashes and narrowly stated
checks. It must preserve the original run status and leave whole-task success,
unobserved effects and broader correctness unverified. Passing tests for one
artifact is not proof that every task requirement or scope constraint was met.

## 4. Establish a task-quality evaluation corpus

Current infrastructure coverage and strict
[`smoke_acceptance.py`](../lib/smoke_acceptance.py) contracts answer different
questions. The existing workspace smoke intentionally expects an exact tool
sequence. Keep it as a compatibility regression; do not make one exact
transcript the universal definition of useful task success.

Build an opt-in corpus of bounded read, code-edit, artifact and browser tasks.
Use synthetic/scoped inputs, frozen base revisions, deterministic independent
checks and hidden cases where appropriate. Start with several tasks and fresh
repetitions per class before comparing explicitly selected reviewed routes.
GUI/browser scenarios need their own authorized fixtures and ownership checks.

Record accepted/attempted runs, appropriate missing-input outcomes, missing or
invalid reports, bounded repairs, runtime, tool calls, full-request bytes and
the parent's verification effort. Keep environment/preflight failure separate
but visible; retain all failed attempts in the corresponding denominator.
Freeze task corpus, tool scopes, route and output settings during comparisons.
Only then claim an improvement in delivered quality or supervisor workload.

## 5. Share exact-tool metadata for selection and discovery

[`model_policy.py`](../lib/model_policy.py) currently decides image requirements
from the whole profile. Thus an explicitly text-only `artifact_sheet_read`
selection, or `full + Read`, still requires an image-capable route. The runner
already knows selected tools before it selects a model. Derive requirements
from reviewed tool capabilities, with conservative behavior for unknown or
image-producing tools and the existing per-request image checks intact.
Preserve explicit model choice; this is not a reason for silent fallback.

Parent discovery currently returns the runner catalog without coordinator mode
restrictions. A discovered mutation tool under `full` cannot actually be used
with coordinator `act`. Return on-demand supported modes, mode-specific defaults
and allowed tools, and whether an explicit subset is required. Reuse that policy
in validation rather than add another parallel list. On-demand detail does not
enlarge the five schemas loaded at parent startup.

Also derive each run's MCP server configuration from selected tools plus
mandatory reporting. At the baseline, `full + Read` retains all five task MCP
servers although it uses none; Read plus one Chrome status tool needs one but
retains five. Static instruction assembly is already scoped correctly: 3,722
and 4,942 bytes respectively. Existing explicit denials already suppress unused
wire tools, so the measured opportunity is fewer processes/dependencies, not
an established extra token saving. Preserve desktop locking and all full/Bash
guards. Verify actual installed-CLI catalogs after changing configuration.

This is a bounded consolidation of profile/tool metadata, not a generic plugin
framework. No vision helper was proven dead: image hoisting and placeholder
normalization are dynamically installed and tested. Deleting them by static
name search would remove live compatibility behavior.

## 6. Bound tool output before it enters conversation history

An offline synthetic artifact probe exposed incompatible resource limits:
[`artifact_sheet_read`](../artifacts/artifacts_mcp.py) can return 200 cells with
2,000-character values, producing **410,746 JSON bytes**, below its 512 KiB server
response cap. An untruncated tool-result request required approximately 413,458
admission units against a 185,600-unit continued-input allowance on a 256k model.
This proves the bounds can conflict; it does **not** establish how the live
Claude CLI would truncate that particular response.

Add a cumulative output budget, explicit truncation and continuation coordinates,
with full content retained as an artifact when needed. Do not silently omit
cells or replace observed values with invented summaries. Verify pagination
without gaps/duplicates and whole-request admission after each chunk. Apply the
same output-growth review to other large-result tools before adding catalogs.

The context reviewer passed twelve budget tests and eleven worker-instruction
tests locally. Admission should remain conservative. An optional output reserve
is a later, separately tested control: a synthetic 128 Ki context request with
80,173 input units was rejected with a 32k output reserve but admitted with
8,192, increasing allowance from 79,411 to 103,219. That is a policy calculation,
not proof that reducing output improves task quality. Verify end-to-end launcher
and FCC propagation and complete-report rates before exposing such an option.

## 7. Compose longer work from verified stages

This section preserves the original proposal. Its supported implementation is
now described in [MCP stage transitions](COORDINATOR_API.md#stage-transitions-and-compact-evidence)
and [durable code workflows](CODE_WORKFLOWS.md). Provenance-bound handoffs still
contain untrusted worker observations; they are not independent acceptance.

The direct runner already implements browser ownership continuation; MCP does
not expose it. A useful extension is an optional previous-job reference resolved
to a finished compatible run, with existing ownership rules and the desktop
lock. Test nonexistent, unfinished, incompatible and cancelled predecessors;
define the handling of partial effects before continuation.

Pass only a compact, verified handoff and artifact references between stages.
Do not automatically copy the parent conversation, full transcript, memory index
or skill catalog into each FCC request. Exact tasks plus independent checks can
support larger workflows while the default worker input stays small. An extra
framework, vector database or always-on memory hook has no measured justification
from this review.

## Suggested implementation order

1. Contain runner-crash ambiguity and preserve cancel availability. Test ordinary
   preflight failures as well as crash paths before increasing concurrency.
2. Preserve `next_action`, improve result diagnostics, and promote the synthetic
   evaluations into an opt-in repeatable quality corpus.
3. Consolidate tool capability/mode metadata and prune unused MCP server startup;
   compare equivalent tasks on explicitly selected eligible routes.
4. Add bounded output continuation and previous-job browser handoffs. Evaluate
   report recovery and output-reserve controls against the fixed corpus.

Track acceptance rate and supervision effort for each step. Existing route,
scope, no-replay, evidence and independent-acceptance boundaries are constraints,
not optimization targets. The harness can improve what its workers reliably
deliver; it cannot by itself make a weaker model equal a stronger one.
