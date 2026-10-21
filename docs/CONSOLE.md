# Follow a task in the terminal

`bin/harness-console` shows what a worker is doing without printing its private
prompt, responses, reasoning, tool arguments or credentials. Its `run` command
starts a bounded, read-only review with automatic retries. Its `watch` command
observes an existing run or retry controller, including native Claude runs.

![A task moves through preflight, a bounded attempt, closure checks and either a report or a limited retry](assets/run-console.svg)

## Try a small review

Run from the actual harness installation. Configure the FCC `evidence` profile
and start its owned proxy as described in [installation](INSTALLATION.md).
Register a currently available [temporary model](TEMPORARY_MODEL_ROUTES.md) and
set `LEASE_ID` to its returned ID. These commands never select a paid fallback:

```bash
cd ~/victron/claude-harness
bin/harness-console run \
  --model "temporary:$LEASE_ID" \
  --workdir "$PWD/docs/examples/console-review/source" \
  --task-file "$PWD/docs/examples/console-review/task.txt"
```

The example contains an intentionally incorrect four-case Boolean predicate,
not production application code. The expected finding is described in the
[example guide](examples/console-review/README.md), so a person can check the
answer. Running it makes a real request to the selected provider. Model
availability and free-promotion expiry remain separate from the test result.

Use `--proxy-port PORT` for an already configured, owned proxy on another port.
The console does not create providers, install dependencies, change billing,
start services, or silently switch models. `run` currently requires the FCC
temporary-route backend; it is not an automatic editing/deployment loop.

## What you see

The terminal displays the model, current attempt, elapsed and remaining time,
request count, thinking/text/tool event counts, final-report status and the
reason for stopping. Events are observations, not token usage, cost, percentage
complete or proof that the model's answer is correct. A model can keep producing
text or thinking while making no useful progress.

An interactive terminal refreshes in place. Redirected output becomes readable
plain-text updates, with a heartbeat every ten seconds. Terminal controls in
metadata are filtered. Large private transcripts are never replayed into the
display. Finished output points to the retained result and controller files.

The stages distinguish preflight, waiting for the provider, model activity,
local-stream closure, waiting for the runner, retry backoff and final status.
An output timer does not label a running local tool as a stalled model. A
received self-report and a completed process are displayed separately from
independent acceptance, which this console cannot grant.

## Retry and time defaults

`run` defaults to a 1,200-second overall allowance, a 300-second attempt cap,
90 seconds before first model output, 120 seconds of output inactivity, and
two retries (at most three attempts). It reserves 24 turns across attempts,
24 model dispatches, 24 evidence-tool calls and 65,536 serialized tool-output
bytes. Startup, backoff and cleanup consume the overall allowance too.

```bash
bin/harness-console run \
  --model "temporary:$LEASE_ID" --workdir "$SOURCE_SNAPSHOT" \
  --task-file "$TASK_FILE" \
  --timeout 1200 --attempt-timeout 240 \
  --first-output-timeout 90 --idle-output-timeout 120 \
  --max-retries 2
```

`SOURCE_SNAPSHOT` and `TASK_FILE` are absolute paths you prepare. Keep the task
file outside the snapshot, and give it exact filenames, the desired result and
acceptance criteria. Freeze a small, relevant source subset from a known Git
commit; do not point retries at a changing working tree, credentials or build
logs. The controller checks source hashes, task bytes, runtime identities and
the pinned route before every attempt. It rejects symlinks and bounds the source
to 10,000 files and 64 MiB. That is an admission ceiling, not a recommended
prompt size. Start with one question and a few files; split a broad audit into
separate tasks before retrying it.

The retry range is zero through three. The lower-level `bin/harness-retry`
retains its opt-in default of zero retries. Only the new console chooses two by
default. Read [liveness and retry rules](RUN_LIVENESS.md) for exact eligibility.

A retry requires an eligible output timeout, or an explicitly capped attempt
that reached its wall-clock deadline, followed by positive local worker and
stream-closure evidence. No existing report may be present, and all recorded
tools must remain in the rooted evidence/reporting set. Unknown closure,
changed inputs, invalid reports, provider errors, expired offers and exhausted
budgets stop the controller. A completed but wrong answer needs review, not an
automatic replay. Existing attempts and their outcomes remain intact.

After an eligible timeout, the controller can wait up to three seconds within
the shared deadline for the separate proxy's local close receipt. The console
shows this as closure pending. A terminal close failure is not polled away;
uncertain closure still prevents a retry.

The cap prevents active but unproductive reasoning from using all available
time. It does not guarantee that the next attempt will reason better. The route,
task and permission scope remain fixed; no paid fallback or broader tools are
introduced. Local closure does not prove remote cancellation or zero billing.

## Watch and cancel

Copy the retry ID printed at startup. In another terminal in the same
installation:

```bash
bin/harness-console watch --retry RETRY_ID
bin/harness-console watch --run RUN_ID
bin/harness-console watch --run RUN_ID --once
```

Replace the uppercase IDs with real retained IDs, never file paths. `watch` is
read-only and can observe ordinary runs without liveness telemetry; it then
reports that telemetry is unavailable instead of inventing activity. Closing
`watch` with Ctrl-C merely detaches the viewer.

Ctrl-C during `run` asks its owned controller to stop and waits for cleanup.
An interrupted/uncertain outcome is not rewritten as successful cancellation.
Cleanup waits are bounded. If the controller still does not acknowledge a stop,
the console tries the authenticated stop command for its recorded run and then
exits with explicit cleanup uncertainty. It does not kill unverified processes;
the retained IDs let you inspect any work that may still be active.
For a run started elsewhere, use the existing cooperative operator command:

```bash
bin/harness stop RUN_ID --wait 30
```

The console does not resume a controller after an uncertain launch or a crash.
Inspect its retained state before starting another job. Restarting `watch` is
safe: it only reopens the view.

## When timeouts continue

If there is no first output, inspect the proxy and exact provider route. If
thinking or text continues with no report, narrow the question and ask for a
short structured result; more time alone may only buy a longer unfinished
response. For example: “Read these two files; report at most one reproducible
defect with a counterexample; no edits or tests; submit the structured report
directly, without a long preamble.” Do not ask a small diagnostic to audit an
entire repository.

The MiniMax M3.1 documentation says reasoning cannot be disabled; lowering
effort reduces requested depth. This harness already requests `low` for its
reviewed temporary MiniMax route. An outgoing request setting does not prove
provider compliance. See the [MiniMax model guide](https://platform.minimax.io/docs/guides/text-generation).

The installed runner, console and proxy must be a coherent revision. Follow
[maintenance](MAINTENANCE.md) before replacing active installation files.
These console flags are CLI controls, not newly added coordinator MCP fields.
