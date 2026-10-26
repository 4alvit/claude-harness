# Observe stalled runs and bound a read-only retry

The harness can distinguish an open connection, model output and useful task
evidence. Opt-in watchdogs stop a worker that produces no model output for the
configured interval. A separate controller permits **at most three fresh
retries (four attempts in total)**, and only after proving that the previous
local worker and its local streams have stopped.

These controls do not establish that a model is correct. A thinking delta shows
activity; a heartbeat shows a connection; a verified citation shows which bytes
were read. Independent review still decides whether a proposed change is valid.

![A shared budget permits up to three retries only after verified local closure; uncertainty stops the controller](assets/run-liveness.svg)

For a live terminal display and simpler launch defaults, use
[the console guide](CONSOLE.md). The lower-level commands below preserve
explicit retry opt-in.

## Three different deadlines

Ordinary runs keep their existing behavior unless liveness flags are supplied.
The new flags apply to FCC runs:

```bash
bin/harness run \
  --backend fcc --profile evidence \
  --model "temporary:$LEASE_ID" \
  --workdir "$SOURCE_SNAPSHOT" --task-file "$TASK_FILE" \
  --only-tools mcp__evidence__evidence_index,mcp__evidence__evidence_read,mcp__evidence__evidence_search \
  --timeout 1200 --max-turns 10 \
  --first-output-timeout 300 --idle-output-timeout 300
```

Set `LEASE_ID` to an active, registered [temporary route](TEMPORARY_MODEL_ROUTES.md).
Set `SOURCE_SNAPSHOT` to the absolute path of a reviewed source copy and
`TASK_FILE` to a UTF-8 task file outside that copy. Use the port of the owned
proxy with `--proxy-port` if it differs from the default. Do not put credentials
or private operational data in either input.

- **Total timeout** bounds the run regardless of activity. An absolute
  `--deadline` can shorten it; it cannot extend the timeout.
- **First-output timeout** bounds an active request before its first nonempty
  text, thinking or tool output. It also bounds startup before the first
  request is observed.
- **Idle-output timeout** bounds an active request after output has begun.
  A nonempty thinking delta resets this activity timer. HTTP headers, SSE
  heartbeats and arbitrary bytes do not.

When no provider request is active, the model-idle timer does not label a tool
phase as a stalled model. The total deadline still applies. Continuous thinking
can therefore avoid the idle timeout while consuming the total allowance;
this is not evidence of useful progress.

The proxy's response-header deadline remains separate. For example, the
MiniMax reasoning-capacity lease has a 90-second header limit. A 300-second
first-output timer or a 1,200-second task allowance does not increase it.

## Fresh attempts with one conserved budget

`bin/harness-retry` is a deliberately narrow controller for a frozen read-only
task. It currently requires an explicitly selected active temporary FCC route.
It is not a general retry mode for editing, deployment, native Claude, browser
actions or service writes.

```bash
bin/harness-retry \
  --profile evidence --model "temporary:$LEASE_ID" \
  --workdir "$SOURCE_SNAPSHOT" --task-file "$TASK_FILE" \
  --only-tools mcp__evidence__evidence_index,mcp__evidence__evidence_read,mcp__evidence__evidence_search \
  --timeout 1200 \
  --first-output-timeout 300 --idle-output-timeout 300 \
  --max-retries 1 --max-turns 20 \
  --max-dispatches 20 --max-tool-calls 20 \
  --max-tool-output-bytes 65536 --backoff 2
```

The default `--max-retries 0` observes one attempt without automatically starting
another. Setting it to `1` permits two attempts in total, not two retries. Values `0`
through `3` are accepted; the maximum is four attempts.
Only the exact evidence tool names shown above, or a nonempty subset, are
accepted for the evidence profile. No skills, historical context, alternative
tools or substitute worker command can enlarge that permission.

The total time, dispatch, token-reservation, tool-call and tool-output allowances
cover every attempt. `--max-turns` is divided evenly using integer division:
20 with one retry reserves 10 turns for each attempt; 10 reserves 5 each.
Unused capacity in one attempt does not silently enlarge the other. Backoff,
input verification and cleanup also consume the shared deadline.
The controller clips that deadline to the lease cutoff and reserves 15 seconds
inside it for local cleanup. Each worker receives the earlier deadline; a
second attempt does not receive a new 1,200-second allowance.

Both task and report-completion launchers leave up to 12 seconds inside that
overall deadline for controller-directed cleanup. The runner's own group
cleanup has an eight-second monotonic limit, including process inspection and
reaping. An unavailable process table or an unkillable process is an unverified
cleanup outcome, not permission to retry. The runner records a failed result
when it can finish publication; abrupt termination and storage failures can
still prevent publication. Historical missing results are never reconstructed
as successful cleanup.

New cleanup receipts distinguish `cleanup_complete`, `leader_reaped` and
`owned_group_stopped`. Only verified group closure can authorize a task retry;
reaping the leader alone is insufficient. `cleanup_complete: false` produces
a failed runner result with a bounded diagnostic code while retaining the
original liveness timeout reason. Older receipts may omit the new field;
they still need their original positive closure evidence.
Host workflow checks and delivery evaluation retain their exception-based
failure contract: an unverified cleanup receipt cannot make a check pass.
Main-thread cleanup defers repeated interrupt/termination signals within its
bounded section. Library callers in background threads keep their caller-owned
signal handling; the helper does not install process-wide handlers there.

Token reservations use the configured input and output ceilings per dispatch.
They are conservative exposure bounds, not measured model usage or an invoice.
Reservations are not refunded after uncertain failures. Tool calls are reserved
before work; serialized evidence payload bytes are reserved before publication.
Repeated evidence reads in a second attempt consume the remaining allowance.

Before launching, the controller records the task bytes, the source tree,
selected model/lease, tool subset and relevant harness/configuration/interpreter
identities. These include the worker contract, selected evidence/reporting
entry points, Claude executable and FCC package Python source. It checks them
again before every later launch. Use a bounded,
scrubbed source snapshot: the current source limit is 10,000 files and 64 MiB,
with symlinks rejected. Keep mutable harness state outside the source tree.
These checks do not freeze every external dependency or make the same-user
filesystem an adversarial security boundary.

### Reserve time for a later attempt

Pass `--attempt-timeout 300` to cap each individual attempt while retaining
`--timeout 1200` as the shared overall allowance. Without the attempt flag the
legacy behavior remains: a continuously active worker can consume all the
remaining time, leaving no opportunity to retry. The controller verifies the
actual retained run deadline and positive local closure before treating a
wall-clock timeout as eligible. An explicit cap cannot extend the shared budget
or the promotional cutoff. `--max-retries 3` permits four attempts at most.

The controller records attempt numbers, deadlines, start/finish times and
backoff state for the terminal console. An exhausted retry budget remains a
failure even if intermediate model activity looked promising.

## Conditions for another attempt

All of the following must hold:

1. The preceding attempt ended with `first_output_timeout` or
   `output_idle_timeout`, or an explicit `--attempt-timeout` cap produced a
   verified `wall_clock` timeout. A generic wall timeout without that cap,
   provider error or invalid report is not enough.
2. No worker report is already present. A later failed farewell does not
   justify repeating task actions.
3. The runner positively confirmed that its owned process group stopped.
4. Admission for that run is sealed, and every admitted local request has
   acknowledged stream closure without a close error.
5. Recorded tool use stays inside the exact permitted read-only set and
   reporting tool.
6. The frozen inputs, route and shared remaining allowances still permit the
   new attempt.

When an otherwise eligible, sealed run has stopped but its separate proxy is
still publishing a close receipt, the controller allows up to three seconds
of reconciliation within the shared worker deadline. Receipt-lock waits use
that same remaining allowance. The console displays `closing`; no new worker
starts until closure is positively confirmed. Terminal close errors, missing
or invalid receipts and changed runner evidence stop recovery. The controller
records the elapsed wait, receipt sequence and activity hash without rewriting
the failed attempt's result, status or transcript.

Every attempt has a fresh run ID and private evidence. The controller never
rewrites a former failure into success, resumes an uncertain dispatch or
replaces an existing controller identity. Its successful exit means that a
runner completed; it is not independent acceptance of the task.

Local stream closure does **not** prove that the remote provider stopped
computing, discarded the request or charged nothing. Retain that uncertainty
when comparing cost and outcomes. The transport's existing one-dispatch guard
still prevents an implicit retry of the same request.

For a synthetic reporting-only check, the controller also accepts
`--profile workspace --report-only`. This exposes no task tools and caps the
reserved turns at three per attempt. Use it for reporting/lifecycle fixtures,
not as a substitute for a source review.

## Inspect and cancel

The controller prints a summary with its identity and retained directory when
it finishes. Supply `--retry-id` when an operator needs a known directory name
before completion. Existing identities are never resumed. Inspect:

- `.state/retries/<retry-id>/controller.json`: frozen identities, parent/child
  attempts, remaining shared budget and stop reason.
- `.state/liveness/<retry-id>/liveness.json`: shared reservations.
- `.runs/<run-id>/liveness.json`: bounded content-free request activity and
  local closure evidence.
- `.runs/<run-id>/status.json`, `result.json` and `worker-report.json`, when
  present: runner outcome and the separate model self-report.

Use `bin/harness stop <run-id>` for cooperative cancellation of the active
attempt. A requested stop is not proof of completion; inspect the final
runner/controller state. The owner verifies process identity and terminates
its own worker group. Do not repair a suspected stall by signalling a PID from
an old log or by deleting retained state.

`bin/harness status <run-id>` adds the current `liveness_observation`, including
sequence, sealed state, closure status and per-request observations, without
exposing the nonce. Read the active run ID from the controller's attempt list.

For broader transport evidence, use `bin/models health --run-id "$RUN_ID"`.
Liveness receipts omit model text, thinking text, tool arguments and credentials.
The ordinary run transcript remains separate and private.

The observation boundary is the **FCC-converted response before downstream
send**. Header, body and output timestamps are not raw provider arrival times
or measured token-generation latency. `delivered_bytes` counts successful
returns from the local ASGI send call, not acknowledgment that Claude consumed
those bytes. Empty deltas and signatures do not count as model output.
`local_stream_closed` requires successful awaited cleanup of the owned temporary
request transport and, when present, its response stream;
`remote_completion_verified` remains false. Each temporary-route request owns
its transport, so cancellation while waiting for headers can close that request
without closing another request's connection. Non-success HTTP responses use the
same cleanup accounting. Cleanup failure or interruption remains unverified;
the receipt is not made successful merely because a task was cancelled.

## Optional completion from frozen evidence

The lower-level controller enables this only with `--report-reserve-timeout SEC`.
The [console](CONSOLE.md#finish-a-report-from-evidence-already-read) chooses a
reserve automatically for ordinary evidence reviews. The reserve is subtracted
from the shared task deadline. Three turns and two dispatches are reserved for
one additional reporting run, using the same pinned model, evidence profile,
lineage and overall deadline. At most three task attempts plus one completion
run are allowed; enabling completion together with three retries is rejected.

Verified source text from one safely closed failed attempt is replayed into a
bounded, immutable snapshot. The completion worker receives no task tools and
no earlier assistant narrative. Inputs are checked again before launch and
acceptance. An existing or invalid report, changed inputs, unknown closure or
insufficient budget prevents completion. The controller never retries this
completion stage. The original failure and its artifacts remain unchanged.

The separate completion receipt checks citation JSON against the original
source receipts, not against invented reads in the new run. A completed, cleanly
closed report with validated source citations is represented as `reported`,
with controller exit code 2 and independent
acceptance still false. These structural checks establish provenance, not
correctness, exhaustive review or reproduction of a historical incident.

## Troubleshooting and interpretation

**The connection receives pings but the watchdog stops it.** This is expected:
pings do not satisfy first-output or idle-output deadlines. Check whether any
nonempty model output was observed, then inspect transport diagnostics.

**Thinking continues but no answer appears.** Thinking counts as activity, not
semantic progress. The total timeout still stops the attempt. Increasing time
alone does not demonstrate that the model can finish the task.

**The controller refuses a retry.** Read its stop reason. A report already
present, uncertain group termination, absent stream-close evidence, changed
inputs, expired lease or exhausted shared quota requires inspection. Do not
delete evidence, change the route or loosen tool permissions to bypass it.

**A task completes after a retry.** Review the exact new run and preserve the
old outcome. Compare time to report, final completion, transport anomalies and
semantic accuracy; a second answer is not proof that the original timeout
caused the failure.

**A longer timeout appears to fix a run.** In the recorded 20 October pilot, a
20-minute allowance produced a report and final completion in roughly
102.5 seconds, below the previous 240-second limit. That observation does not
establish a benefit from the longer allowance. A transport anomaly remained
visible despite terminal completion. See [validation evidence](VALIDATION.md)
for the scope and limitations of actual tests.

These commands require a build containing the liveness feature. Changing a
development checkout does not upgrade an installed proxy or parent connection.
Follow the [maintenance procedure](MAINTENANCE.md) and verify the actual running
installation separately. Documentation of the API is not a claim that live
provider acceptance or publication has completed.

Related: [routing observations](MODEL_ROUTING.md), [result semantics](RESULTS.md),
[temporary model offers](TEMPORARY_MODEL_ROUTES.md), and
[maintenance and cancellation](MAINTENANCE.md).
