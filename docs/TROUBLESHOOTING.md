# Troubleshooting and recovery

For optional Ollama inference, use [local-model troubleshooting](LOCAL_MODELS.md#stop-restart-and-troubleshoot).
`--model local` needs its own verified model server and `bin/proxy start --local-only`;
restarting the cloud proxy cannot repair missing local weights or a changed digest.

For expiring cloud offers, use the [temporary-model guide](TEMPORARY_MODEL_ROUTES.md#troubleshooting).
An Ollama cloud route is separate from local/offline inference and direct native
Claude authentication.

For new review/scheduling features, see [campaign recovery](CAMPAIGNS.md#pause-resume-cancel-and-failure-recovery),
[comparison troubleshooting](WORKBENCH_COMPARISONS.md#installation-and-troubleshooting)
and [background-result troubleshooting](WORKBENCH_DELIVERIES.md#installation-and-troubleshooting).

For `claude-native` installations, start with [native troubleshooting](NATIVE_CLAUDE.md#troubleshooting-and-upgrades).
No FCC proxy, OpenCode or agy is required. Check native CLI compatibility and
local authentication with `python3 bin/doctor --profile workspace`; use
`harness_capabilities` summary to confirm the pool's execution backend.
Subscription mode rejects saved API-key authentication instead of silently
spending an API balance. An old multi-provider Workbench state requires a
separate native configuration; do not erase it to bypass policy checks.

For a failing Workbench browser CI scenario or `failed running after hook`, use
[browser and cleanup diagnostics](BROWSER_COMPATIBILITY.md#diagnose-browser-and-cleanup-failures).
Inspect the nested cause and the scenario trace before changing network policy
or repeating CI; a navigation-time WebKit access-control message alone does not
establish a CORS defect.

For optional static application analysis, see the [REA installation and
troubleshooting guide](REVERSE_ENGINEERING.md#troubleshooting-and-verification),
including direct npm installation, Node requirements, capture limits, result
handles and retained diagnostics.

Use this guide from the harness repository root. Commands with `JOB_ID`,
`RUN_ID`, `PATH` or a sample absolute path require the real value from the
current job. The examples describe operator actions; they are not instructions
to put in every worker's prompt.

For stale runtime fingerprints, incompatible pool epochs, missing result
chunks or rejected artifact previews, see the explicit recovery steps and
limits in [Operation contracts and runtime identity](OPERATIONS_AND_RUNTIME.md).
Preserve the original job ID and evidence before retrying.

For installation and upgrades, start with [INSTALLATION.md](INSTALLATION.md)
and [coordinator setup](COORDINATOR.md#install-for-a-coordinator). The
[API reference](COORDINATOR_API.md) lists exact fields, defaults and bounds. For the
execution contract, see [maintenance](MAINTENANCE.md),
[result semantics](RESULTS.md) and [known capability gaps](CONTROL_GAPS.md).

## A model keeps thinking or a task repeatedly times out

Use [the terminal console](CONSOLE.md) to distinguish waiting for a provider,
model activity, a retained report and runner completion. Active thinking/text
is not proof of useful progress. `harness-console run` caps individual attempts
inside one total budget and permits only bounded, verified read-only retries.
It stops on uncertain cleanup, existing reports, changed inputs, invalid
reports or ineligible failures instead of replaying task actions.

If every attempt emits long text without a report, reduce the source subset and
ask one concrete question with a concise structured answer. Raising the timeout
alone does not repair a nonconverging task. Keep failed run IDs for diagnosis.
Do not turn an expired promotion or provider failure into a paid fallback.

For MiniMax M3.1, an output limit also includes reasoning. The official
[MiniMax API reference](https://platform.minimax.io/docs/api-reference/text-openai-api)
explains that exhausting this allowance can produce a length-limited response
without answer text. The model does not support disabling thinking. A requested
low effort is not a guarantee that the answer will fit; do not infer the exact
cause of an old run unless its retained response records establish it. Preserve
both the source-reading evidence and the missing-report outcome.

If the console stops with `completion_failed`, open the result path it prints.
That file describes the separate report-only attempt; the controller retains
the original attempt too. For example, `status: timeout` and
`liveness.timeout_reason: wall_clock` mean the reserved report stage also ran
out of time. A successful cleanup is not a recovered answer. Preserve both runs,
narrow the next question or explicitly select another eligible model, and start
a new task only after inspecting the failure. The controller deliberately does
not repeat a failed completion stage indefinitely. The
[October 21 live record](VALIDATION.md#installed-candidate-and-bounded-live-outcome)
demonstrates this outcome and its verified resource cleanup.

If the console instead says **finalization is unverified**, a terminal result
is missing, unreadable or inconsistent with its retained run status. Follow the
existing status, launcher and controller log paths shown by the console. A
historical `TimeoutExpired` may mean the controller's wait for runner cleanup
expired; it does not identify a provider outage. Process inspection can fail or
time out independently of the model request.

1. Keep the original controller, run directory and logs intact. Do not change
   `running` to `completed` by hand or copy another run's result.
2. Use `bin/harness status RUN_ID` and, if the authenticated owner is still
   active, `bin/harness stop RUN_ID --wait 30`. Replace `RUN_ID` with the retained
   ID. `stop_pending` is an acknowledgement of the request, not proof of cleanup.
3. Check the network and worker cleanup evidence separately. Closed streams or
   an absent leader PID do not prove that every owned child stopped. Avoid
   signalling a stale PID from a log; it may have been reused.
4. Keep the run unaccepted when cleanup cannot be established. Fix or diagnose
   the local finalization error before deliberately starting a new task. A
   failed completion stage must not trigger an unlimited model retry loop.

New runner cleanup failures retain a failed result and explicit unverified
cleanup evidence when that evidence can be written. This does not repair an
older missing receipt, and abrupt process termination or disk errors can still
prevent a final file from being written.


## A temporary model is missing, expired or ignored

Run `python3 bin/temporary-model status` from the correct installation and use
the returned `temporary:LEASE_ID` selector. Confirm the profile and private
`CLAUDE_HARNESS_TEMPORARY_MODELS` path match the worker and proxy. The management
command's `--config` option alone does not configure those running processes.
Do not edit expiry, model or profile fields by hand: the lease ID binds the
immutable contract, and a changed contract invalidates the old selector.

Register a lease before starting the owned FCC proxy. If the proxy was already
running, drain active work and use the documented
[proxy readiness procedure](TEMPORARY_MODEL_ROUTES.md#provider-credentials-and-proxy-readiness);
check the loaded lease IDs afterward. Source publication does not upgrade a
live process. Temporary preferences apply to omitted models in selected FCC
profiles. New FCC workflows resolve each omitted `implement_model` or
`review_model` using the active `workspace` preference; omitting both can select
the temporary route for both roles. Explicit role fields and saved workflow
specifications keep their pinned routes. The separate PR-repair service uses
its configured `policy.model` and `policy.review_model`, without inheriting the
profile preference.

An expired or disabled explicit selector stops; it does not silently fall back
or replay partial work. Preserve the affected run and inspect its state before
starting a separate job on a currently eligible route. New jobs with no
explicit model return to the normal route only when no other active lease
applies to that profile. See [expiry and return](TEMPORARY_MODEL_ROUTES.md#expiry-and-return-to-the-normal-route)
for cutoff, stream and billing limitations.

## Private CI is queued, rejected or using the wrong Python environment

The [runner contract](DEVELOPMENT.md#private-ci-runner-contract) admits only
same-repository PRs and default-branch push/manual-dispatch jobs for private
`4alvit/claude-harness`. Skipped jobs on a fork PR or a manual dispatch from a
different branch do not establish that the tests passed.

For a runner-selection error, inspect repository Actions variables:
`CI_RUNNER_MODE` must be `self-hosted` or `k3s`, and `CI_RUNNER_LABELS` must be a
nonempty valid JSON array matching the approved pool's registered selector.
For a queued job, confirm that the selected runner is online, available to this
repository, and has capacity. An organization's variables or runners do not
automatically cover a personal-account repository. Confirm actual k3s node
placement with the infrastructure owner: **`syn` is not permitted**. Labels
alone cannot establish that exclusion or job isolation.

For an ARC scale set, zero registered runners can be normal when
`minRunners: 0` allows scaling to zero. Inspect the scale set and listener,
not just GitHub's runner list. An explicit `maxRunners: 0` parks the pool;
a healthy listener does not undo that hold or establish worker capacity.
Have the infrastructure owner confirm why it was parked before changing it.
Compare the desired and observed configuration, pending-pod scheduling
conditions, namespace `ResourceQuota`, and node **resource requests**, including
RuntimeClass overhead. Low measured CPU usage alone does not mean a pod fits.
Other repositories' pending workers may already reserve shared quota, and
serial placement rules still apply after CPU and memory become available.

If a parked pool cannot fit, agree on a bounded capacity window with its owner
and resolve existing reservations before enabling the exact approved pool.
Do not delete another repository's jobs, reduce isolation, lower requests,
raise quota or change node placement merely to make the queue move. A different
automation pool will not consume jobs targeting the CI pool. After recovery,
rerun cancelled or expired checks for the current commit; old queued summaries
do not replace those checks, including checks on stacked PR dependencies.

A large shared profile is not evidence of this application's minimum memory.
The October 24 audit traced 13/16 GiB to a shared runner/Docker allowance; an
older harness revision completed three jobs at 2/4 GiB with Docker disabled.
That historical run does not qualify today's gVisor and browser lanes. The
agreed first **unqualified measurement candidate** is the existing standard
3 GiB request / 6 GiB limit, with a 2 GiB guest tmpfs cap and one worker.
Keep the current pool/defaults unchanged until the owner prepares the image,
rechecks capacity and approves the bounded qualification window.

Measure cold and warm runs of both native Python versions, the full fixture
lane, and every required browser engine. Record source/image digests, job and
Pod/container identity, cgroup usage and event deltas, restarts and tmpfs
occupancy. Include runtime overhead and a host reserve in admission; for the
reviewed 6 GiB candidate, 128 MiB overhead plus 2 GiB reserve requires 8.125 GiB
of available headroom. The tmpfs cap is not preallocated RAM, but occupied
pages count toward the worker's memory. If the kernel lacks `memory.peak`,
describe the maximum sampled usage as a sample, not an exact peak. An OOM,
pressure event, missing lane or failed test with an unknown cause is not a
successful qualification. See the [validation record](VALIDATION.md).

Do not repair queuing by adding `ubuntu-latest`, selecting an unapproved
machine, changing to `CI_RUNNER_MODE=github`, or widening runner visibility.
This workflow intentionally has no hosted fallback. After correcting approved
configuration or capacity, start a fresh eligible run and inspect its runner
identity and exact source revision. Missing preinstalled system packages,
Python/Node setup access, Chromium dependencies or fixture packages are
runner-readiness failures; repair the image instead of adding sudo. Do not
count skipped or unexecuted fixtures as acceptance.

If the native job fails its `free_claude_code` absence assertion, inspect the
selected interpreter and temporary environment. The job must use its fresh
`RUNNER_TEMP/harness-python.*` virtual environment, with user-site imports
disabled and inherited `PYTHONPATH`/`PYTHONHOME` cleared. Recreate the isolated
job environment rather than uninstalling packages from a shared interpreter.
The FCC fixture lane needs its own environment and must not populate the
native one. Failed or interrupted cleanup also needs runner-side inspection;
an `always()` workflow step does not guarantee execution after a host crash.

## Worker MCP configuration is rejected

For a `Worker MCP configuration` or `Worker MCP server` validation error, inspect
the selected generated profile locally. Only the documented local-stdio fields
are accepted; duplicate keys, remote transport fields and nonregular/symlinked
files fail before a worker starts. Regenerate the affected profile and reconcile
reviewed overrides using [the configuration guide](WORKER_CONFIG.md). Do not
copy secrets into diagnostics or weaken validation to accept a parent-client
configuration as a worker profile.

## FCC 6.16.0 upgrade errors

The [upgrade guide](FCC_UPGRADE_2026_10.md) covers the exact Python/runtime pin,
archive build metadata, compatibility checks and all-parent reconnection.
An `INCOMPATIBLE_SOURCE` response, converter fingerprint mismatch or missing
`free_claude_code.harnesses` import normally means the source and selected
`FCC_PYTHON` belong to different reviewed generations. Keep the fingerprint
check intact and select the environment built for this checkout. Updating a
Python package does not replace code already loaded in an MCP parent or proxy.

The isolated proxy intentionally rejects interactive FCC routes, `/v1/models`
and WebSockets. Use the normal FCC service for interactive administration;
worker model selection is explicit and does not need gateway discovery.

## Start with the layer that failed

There are separate boundaries: the parent CLI loads the coordinator, the
coordinator reserves a job, the runner prepares a worker, the dedicated proxy
admits each model request, and the selected tools perform the task. Success at
one boundary does not prove success at the next.

For `context_budget_exceeded`, inspect `result.json` and the run's entries in
`.state/models/health.jsonl`. A harness admission rejection measures conservative
input units; it does not establish provider context exhaustion. Do not label
byte-based `input_token_estimate` as actual tokens. Optional tokenizer fields
measure serialized JSON, also not exact provider usage. Never raise the guard
just to replay a failed job. Identify the last large read/search, inspect prior
effects, and submit a deliberately narrower task with a new idempotency key.
Reserve the old key for reconnecting to the original unchanged submission.

For `missing_worker_report`, normal process completion supplied only prose or
invalid legacy output. Inspect `result.unverified_output` and the referenced
`unverified-output.json` sidecar when available. The response is bounded and
marked untrusted; independently check every claim and keep the task unverified
unless those checks establish acceptance. The runner exposes the report control
tool separately from read-only task tools, so this status means the worker did
not publish a valid report, not that the reporting tool was excluded.
Do not replay changes solely to obtain a report. Failed or unverified jobs are
not eligible `handoff_from` sources: prepare a new task from independently checked
facts and exact remaining ranges instead. See the
[bounded review recipe](TASK_RECIPES.md#bounded-source-review-after-a-failed-audit).

Begin with these diagnostics:

```bash
bin/harness-mcp --allow-root "$PWD" --check
bin/proxy status
bin/harness list --limit 10
bin/doctor --profile workspace
```

`--check` only prints static protocol versions, tool names and catalog size. It
does not open the shared job store, validate its startup policy, start the proxy,
check a client connection or exercise a model. `doctor` performs readiness
checks and can fetch public catalog metadata, but makes no inference request,
grants no OS permissions and does not establish task success. Its exit status
applies to the selected profile; inspect that profile's model/configuration
checks before interpreting failures in other profiles.

For a submitted job, call `harness_result` with its **job ID** and inspect
`state`, `reason`, `provenance`, `result` and `evidence_directory`. Use the
returned **run ID** with the direct runner:

```bash
bin/harness status RUN_ID
```

These identifiers are different. `harness_result` accepts `job-...`; runner
commands accept `YYYYMMDDTHHMMSSZ-xxxxxxxx`. A job may fail during preparation
before its `.runs/RUN_ID` directory exists. Its coordinator evidence directory
is still the first place to inspect. Do not substitute an unrelated recent run.

## MCP tools are missing or the client cannot connect

**Symptoms:** the parent cannot see `harness_submit`, reports a server startup
error, or still shows the pre-upgrade tool catalog.

1. Verify that the parent client, rather than an FCC worker profile, contains
   the `fcc-harness` registration. The server intentionally rejects startup
   when `HARNESS_RUN_DIR` or `CLAUDE_HARNESS_CURRENT_RUN_ID` identifies a worker.
   It is not inherited by normal worker sessions.
2. Verify the absolute executable path, executable permission, existing allowed
   roots and the Python interpreter found by that client's `PATH`. A desktop
   application and a terminal can have different environments.
3. Generate a fresh fragment with `bin/coordinator-config --client CLIENT
   --allow-root PATH`, where `CLIENT` is `codex`, `opencode`, `agy` or `claude`.
   Compare the intended entry with the installed one, preserving unrelated
   settings. OpenCode requires a `mcp` entry with `type: "local"` and a command
   array. Claude/agy use `mcpServers`; Codex uses TOML. These formats are not
   interchangeable. `--output PATH` refuses to overwrite an existing file.
4. Reconnect that MCP server. In the verified desktop interface, switch the
   existing `fcc-harness` entry off and on; there was no Restart button. Other
   clients may require reopening the parent CLI session. Updating a config
   file or checking the executable does not refresh the current connection.
5. Request `harness_capabilities` with `{"topic":"summary"}` from the parent.
   Then request `{"topic":"profile","profile":"workspace"}` to discover
   exact worker tools. This establishes connection and discovery, not execution.

The coordinator is a newline-delimited JSON-RPC **stdio** server, with no HTTP
endpoint. Do not configure an HTTP/SSE transport or put a shell banner on its
stdout. It advertises exactly five coordinator tools, not the entire worker
tool catalog. Unsupported JSON fields and misspelled tool names are rejected;
inspect [the documented MCP contract](COORDINATOR.md#five-tools-on-demand-detail)
instead of copying another client's private tool schema.

The server has separate capacity for four in-flight waits and two other tool
calls per connection. A busy wait group does not block cancel/result capacity;
a saturated group rejects excess requests instead of queueing them. Keep
`harness_wait` at or below 20 seconds and the client timeout above that interval
(generated OpenCode/Codex configurations use 30 seconds). Preserve the returned
cursor. A timed-out wait or disconnected client does not cancel its worker.

### The current chat reports `Transport closed` after an upgrade

Check the connection from the **same chat** after toggling the existing entry.
`harness_capabilities` with `{"topic":"summary"}` should expose `candidate_id`,
`workflow`, `handoff_from`, `continue_browser_from` and the 12,288-byte handoff
limit. Then retrieve the original `job_id` with `harness_result`. Keep its saved
event cursor when waiting again. Do not delete/re-add the pool or change the
idempotency key to repair a closed transport.

Separate the evidence: `bin/proxy status` verifies the proxy; `--check` describes
the static MCP catalog; a separately launched client verifies its own transport;
only a successful tool call in the original chat verifies that connection.
See the [reconnection steps](INSTALLATION.md#reconnect-the-parent-mcp-client) and
[complete read example](examples/post-upgrade/README.md). If UI automation is
blocked from controlling the parent app, the user must perform its switch;
do not route around the application restriction.

## Shared clients report a different startup policy

**Error:** `This state directory already has different coordinator startup policy`.

The first opener records the pool's resolved harness root, allowed roots,
concurrency limit and **runner command** in SQLite. Every subsequent opener of
that state directory must match. The default runner command includes
`sys.executable`; two clients launching the same `#!/usr/bin/env python3` script
through different Python installations can therefore disagree even when their
visible MCP arguments are identical.

Compare the executable, resolved paths, `--state-dir`, all `--allow-root`
arguments and `--max-running` in every client. To inspect only the recorded
policy without printing task contents, use this read-only query; change the
path for a nondefault store:

```bash
python3 - <<'PY'
import json
import sqlite3
from pathlib import Path
path = Path('.state/coordinator/jobs.sqlite3').resolve(strict=True)
with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
    row = db.execute('SELECT value FROM configuration WHERE id=1').fetchone()
print(json.dumps(json.loads(row[0]), indent=2))
PY
```

Use the recorded, reviewed Python consistently in all client environments. If
necessary, explicitly configure that absolute Python executable as the MCP
command and the absolute `bin/harness-mcp` path as its first argument, followed
by identical pool arguments. The configuration generator emits the script
directly; it does not pin an interpreter for the parent application.

Do not edit the configuration row, delete the database or change paths under
active jobs to silence this check. A deliberately different policy needs a
separate state directory and coordinated migration after existing work is
finished or resolved. A new store has its own queue and idempotency history;
opening one is not a recovery of the old queue. Preserve the old store and
retained worktrees. There is no automatic coordinator-state migration command.

## Proxy is stopped, unready or missing context admission

**Symptoms:** connection refused; `context_admission` is false in doctor; or
preflight requires routing protocol 1, context admission policy 1 and no
configured fallbacks.

```bash
bin/proxy status
bin/proxy check
```

If stopped, start the dedicated service with `bin/proxy start`. Before changing
source, let active runs finish or cooperatively cancel and inspect them, then
stop all parent connections sharing the pool. Follow the
[upgrade order](INSTALLATION.md#upgrade-an-existing-installation), stopping the
proxy before the source update and starting it again after setup. For a restart
without a source update, finish active runs before these commands:

```bash
bin/proxy stop
bin/proxy start
bin/doctor --profile workspace
```

`start` preserves an already-running owned proxy; it does not hot-reload its
Python code. An old process can still answer HTTP while lacking the new policy.
The default harness proxy is on `127.0.0.1:18082`, separate from a global FCC
service. Direct runner/doctor commands support `--proxy-port`; the current MCP
submission schema does not expose a port override. Keep the default coordinator
deployment on the documented dedicated port.

If status is `unready`, inspect `runs/vision-server/console.log` privately.
Errors about a live recorded process, unavailable HTTP identity or an occupied
port are ownership checks. The controller verifies nonce, PID, process start
and command before signalling. Do not erase `proxy.json`, kill a guessed PID or
adopt an unrelated listener to bypass that protection. Diagnose the retained
state and the actual process first. A proxy restart does not replay interrupted
model/tool actions or reconcile their effects automatically.

## A reviewed model is unavailable, no longer free or rate limited

**Symptoms:** model catalog unavailable/stale; selected model absent or
ambiguous; unknown/nonzero prices; missing tools/image support; HTTP 429.

```bash
bin/models refresh
bin/models list
bin/models select --profile workspace --model north
```

These commands inspect public metadata without inference. `--offline` is only
a structural plan and cannot authorize a request. The route must appear exactly
once in a fresh catalog, advertise the required capabilities and have every
advertised price equal to zero. A free suffix alone is insufficient. Cached
metadata older than the policy's six-hour limit cannot authorize inference.

On October 5, 2026, the default visual alias `qwen` was missing from the live
catalog. This is dated evidence, not a permanent availability claim. The
reviewed visual alternatives include `omni` and `dots`; validate a candidate
explicitly before selecting it:

```bash
bin/models select --profile desktop --model omni
bin/doctor --profile desktop --model omni
```

If eligible for the current task, supply `model: "omni"` in a **new** MCP task
or `--model omni` to the direct runner. Changing a task's model changes its
idempotency payload. A registry entry, successful doctor check or requested
route does not prove the upstream provider identity or task quality.

For rate limiting, Harness can try up to three other exact zero-priced models
for that one OpenRouter chat request, if the response has not yet been returned
to FCC and the transport confirms closure. It never changes to a paid model or
replays the task/tool action. Inspect the request's failover fields with
`bin/models health --run-id RUN_ID`; after the bounded pool is exhausted, reduce
concurrency and allow providers to recover.
`bin/models health --model north` reads recent local transport observations
without inference. Use `--run-id RUN_ID` for a task or `--model gateway:nemotron`
for the separate gateway route. It distinguishes HTTP start, complete response,
truncation and observed retry guidance; expired guidance is not proof of quota
recovery. See [routing diagnostics and gateway recovery](MODEL_ROUTING.md).
Do not invent an unreviewed route, falsify cache timestamps or change prices.
`bin/models probe --model ALIAS` performs live model inference and consumes
provider quota; it is a separate explicit diagnostic, not part of ordinary
metadata refresh. See [model policy and probes](MODELS.md).

## Context capacity is unknown or a request exceeds its budget

For retained CLI logs, run `python3 bin/context-observation --run-dir /absolute/path/to/.runs/RUN_ID`. Its `unknown` or `historical` result is not a
provider failure: the log may lack a completed response, may contain later input
or compaction, or may be incomplete. Inspect `reason`, `scan_complete` and the
source line in `--json` output. Exit code 2 means the source could not be read
or the bounded scan was incomplete. Preserve the log; do not replace missing
counts with zero or cumulative final-result totals. See [observation semantics](LEARNHARNESS_ADOPTION.md#retained-context-observations).

**Symptoms:** `Verified model context capacity is unavailable`, an invalid
catalog-capacity error, `Requested output exceeds the advertised model
completion limit`, or `Complete request exceeds the harness context budget`.

Refresh metadata and reselect the reviewed route first when capacity is
unknown. If the fresh catalog still lacks a valid limit, that route cannot be
used until trustworthy capacity metadata is available or an explicitly selected
reviewed alternative passes validation.

For overflow, inspect the content-free `error.context_budget` diagnostics from
the proxy and aggregate entries in `.state/models/health.jsonl`. They identify
initial/continued stage, text bytes, image reservation, output reservation,
advertised capacity and input allowance. Not every configuration/image failure
has a completed metrics object. The estimator is conservative; UTF-8 bytes and
image reserves are **not exact model tokens**.

On continued requests, the proxy attempts an evidence-only report before the
budget is exhausted. A health entry with `context_pressure_mode: report_only`
means the model saw only the existing reporting tool; `final_response_only`
means a report had already been recorded and the model was limited to a short
closing message. Neither mode verifies the report. If the reduced request cannot
fit, the original admission error remains and the run must be narrowed from its
retained evidence rather than replayed unchanged.

Reduce the actual input at its source:

- Select the smallest exact tool subset and only relevant skills.
- Give a short task with file/line targets and observable acceptance criteria.
- Read bounded sections, search narrowly and return compact observations rather
  than whole repositories or accumulated transcripts.
- Split work before large histories or repeated screenshots exhaust the budget.
- For a direct-runner follow-up, use bounded `--context-from RUN_ID` only after
  the source run finishes. It creates a fresh session. Through MCP, use
  `handoff_from` with a completed successful job ID for a bounded 12 KiB
  historical projection; `continue_browser_from` independently preserves browser
  ownership. These fields do not resume a full model conversation.

For a stage-source error, inspect the source job and its evidence rather than
editing saved receipts. Live ownership, cancellation, stale evidence or a consumed
browser predecessor must be resolved explicitly. Queued cancellation before any
launch intent restores the predecessor; cancellation after dispatch does not.
See [stage transitions](COORDINATOR_API.md#stage-transitions-and-compact-evidence).

Optional tokenizer diagnostics can be checked with `bin/tokenizers status north`
or `nemotron`. `asset_missing`, `backend_unavailable`, `route_mismatch`, `busy`,
`input_limit` and `timeout` describe unavailable diagnostics, not an admission
bypass. Install/fetch only through the documented explicit setup and inspect a
saved request with `bin/context-count`; it does not authorize inference.

The proxy checks every request, including FCC's converted request shape.
Initial input is capped at half the advertised context, and every inference
reserves requested output plus uncertainty. Initial admission does not guarantee
the next large tool result will fit. Static 32 KiB MCP task, 8 KiB acceptance,
64 KiB skill and 24 MiB HTTP body caps are different limits.

The CLI normally requests 32,000 output tokens; omitted/null/zero `max_tokens`
at the reviewed FCC boundary reserves 81,920. The public runner/MCP interfaces
do not expose a `max_tokens` override. Do not add an undocumented flag because
the underlying proxy error mentions lowering output. Select a reviewed route
with sufficient completion capacity, or make a separately reviewed launcher
change if output control is required.

Remote/animated images and unbounded dimensions are rejected by the estimator.
Provide supported bounded inline still PNG, JPEG or WebP input through the
appropriate tool; the admission gate never fetches a remote image. It does not
silently truncate messages, reduce output, discard rules or retry actions.
Inspect partial effects before starting a new run after a continued-request
failure. Full policy: [context budget](CONTEXT_BUDGET.md).

## Jobs stay queued, cancellation is pending or the desktop is busy

**Symptoms:** `queued` does not advance; capacity is exhausted; a GUI run
reports `another harness run holds the desktop lock`.

Use `harness_capabilities` with `{"topic":"jobs","limit":10}`, then
`harness_result` for the relevant jobs. The default pool permits two active
jobs; the configured range is 1–8. `dispatching`, `running`, `cancelling` and
`uncertain` all reserve capacity. At most 100 jobs may be outstanding.

At least one connected MCP server is needed to dispatch queued work and perform
background reconciliation, normally every two seconds. Already detached
workers can survive all clients closing, but the remaining queue requires a
coordinator to reconnect with the **same** state directory/policy. There is no
standalone scheduler daemon or cross-machine queue. An individual
`harness_wait` call only observes events; it is not a forced dispatch command.

One initialized client holds the pool's `maintenance.lock`; the other clients
wait without polling SQLite. Never delete that file to force a new owner:
ownership belongs to its kernel lock, not its existence or a recorded PID.
For high CPU or battery use while no jobs are active, follow
[idle coordinator diagnosis](COORDINATOR_PERFORMANCE.md#stop-an-unused-installation).

`Coordinator job reconciliation deferred; inspect local job evidence.` means that
maintenance could not safely inspect one or more retained jobs. Those jobs keep
their reservations while unrelated work continues; repeated warnings are
limited to once per minute. Inspect the original job's evidence directory and
ownership files. Do not delete locks or replay an uncertain job to clear the
warning. See [ownership and progress](COORDINATOR_PERFORMANCE.md#ownership-and-progress).

The pool serializes `observe`, `desktop`, `browser` and `full` jobs. The runner
also uses `~/.local/state/claude-harness/desktop.lock`, so direct runs outside
the queue can occupy the same desktop. Use `bin/harness list --limit 10` and the
reported `controller_live` state to find active runs; finish the owner or
request cancellation through its own interface. Do not remove lock files or
override `--lock-file` to make two jobs control the same desktop. A stale file
by itself is not a live OS lock.

Use `harness_cancel` for coordinator jobs, then wait for their updated state.
For a known direct run, use:

```bash
bin/harness stop RUN_ID --wait 10
bin/harness status RUN_ID
```

Queued cancellation prevents dispatch; a started task can already have changed
files or the target application. Cancellation requests are cooperative and do
not roll back those changes. Disconnecting the client is not cancellation.
An uncertain cancellation remains uncertain until inspected and resolved.

## Tool selection or mode is rejected

**Symptoms:** `read mode cannot select mutation-capable tools`, exact-tool
validation errors, or `Workspace mutations require edit mode`.

- `workspace` + `read` defaults to `Read`, `Glob`, `Grep`. `Bash`, `Edit` and
  `Write` are prohibited even if the task describes a harmless command.
- `workspace` + `edit` requires a clean Git source and creates an isolated
  worktree. It is the MCP route for workspace mutations.
- Non-workspace profiles require a nonempty explicit `only_tools` list.
  `read` permits only maintained read operations; `act` permits the selected
  scoped non-workspace actions subject to the profile and task authorization.
- `edit` is only supported for `workspace`. `act` rejects `workspace` and
  `full`. Through MCP, `full` is therefore usable only with a permitted read
  subset; it is not a way to combine arbitrary shell and UI mutations. Split
  such tasks into scoped jobs or use the explicitly managed direct runner.

Discover exact names with `bin/harness profiles` or the MCP `profile` topic.
Do not use wildcards, mix raw server names with `mcp__SERVER__TOOL` names, or
repeat a name. The runner supplies the reporting tool separately; do not add
it to the coordinator's action `only_tools` list. A task prompt cannot grant a
tool omitted from the catalog. Allowed roots and worktrees constrain ordinary
operation but are not filesystem, network or Bash sandboxes.

## Idempotency conflict or uncertain submission outcome

**Error:** `idempotency_key already identifies a different task payload`.

Reuse the original key with the **same logical payload** after a submission
timeout or lost response. The normalized payload includes task, acceptance
criteria, workdir, profile, tools, model, time/turn limits, mode and supplied
base revision. A changed payload requires a new key. Reordering an identical
tool set is normalized, but editing task text or selecting another model is a
different request.

Before creating a replacement task, inspect the original job and target for
partial effects. Completed job keys persist; they do not expire after a client
restarts. Deleting a database or switching state directories loses that
deduplication history and can cause a duplicate execution. An omitted
`base_commit` is resolved once for a new edit job; retrying the same payload
retrieves that job even if the source checkout subsequently changes.

## A job is uncertain or final evidence cannot be verified

**Symptoms:** `Dispatch ownership was lost`, `Runner evidence could not be
verified`, supervision failure after launch, or `uncertain` state.

The coordinator does not assume a vanished supervisor means nothing happened.
It retains the reservation and never automatically replays the job. Inspect:

1. `harness_result`, including its run ID and execution workdir.
2. The job's private `worker.log`, `runner.stdout`, `runner.stderr` and any
   `runner-exit.json`, `launch-contract.json` and `prelaunch-failure.json`.
3. The corresponding run's `status.json`, `result.json`, `stdout.jsonl` and
   report, if they exist.
4. The actual files/app/service affected by the task, independently of its prose.

### After an upgrade: old and new coordinators share a pool

A running parent stdio server retains its imported Python code after the checkout
is updated. Even an idle connection can reconcile shared-pool jobs. One newly
connected parent does not replace older readers of the same pool, and matching
paths/startup policy do not establish matching loaded code.

One reproducible failure is `Runner task evidence does not match the submitted
task`: an older task builder reconstructs the task without
the recipe acceptance floor, while the new run's retained task correctly
includes it. The old comparison can mark an otherwise valid run `uncertain`.
The observed upgrade case had a 160-character recipe acceptance addition; its
length is specific to that recipe, not a fixed limit. Compare the saved request,
both retained task files and the old/new `_task_text` implementations before
attributing a mismatch to this cause. Events do not record the writing server's
PID, so the event alone cannot identify which old process wrote it.

Pause new submissions and follow the
[all-client disconnection checks](INSTALLATION.md#step-2-disconnect-stop-and-back-up).
Reconnect every client sharing the pool against the upgraded source, keeping the
same state directory and policy. Retrieve `harness_result` for the **same job ID**
and inspect its existing run ID, report and event history. A current coordinator
can reconcile the already-completed run without executing the task again; the
earlier uncertainty event remains part of its history. This is not a guarantee
that every uncertain job will complete. If the mismatch persists with consistent
loaded versions, continue the evidence inspection and host resolution below.

Do not submit a replacement job, change its idempotency key, replay the original
action or edit evidence to resolve this symptom. A fresh standalone MCP check
does not establish that the original chat or every other pool reader refreshed.
If UI access to a parent is denied, its owner must reconnect it manually; keep
that connection's status unverified until a call succeeds from the same chat.

### Resolve remaining uncertainty after inspection

After establishing that the old runner/controller and relevant task descendants
are no longer active, inspect any partial effects and record a
bounded inspection file **inside that job's evidence directory or run directory**.
Then use the trusted host-only recovery command:

```bash
bin/coordinator-admin --state-dir /absolute/harness/.state/coordinator \
  resolve JOB_ID \
  --reason 'Inspected the target and retained evidence; recorded observed effects and recovery decision' \
  --evidence /absolute/harness/.state/coordinator/jobs/JOB_ID/inspection.json
```

Substitute an actual inspection and reason. The command accepts 1–8 regular
evidence files, each at most 1 MiB, and refuses a live worker/execution lease or controller
or unverifiable runner status. It records hashes and releases the slot as
`resolved_uncertain`; it does **not** mark the task successful, erase uncertainty
or resume it. It is deliberately not an MCP tool. Do not fabricate a success
report or manually update SQLite to free a slot.

`Runner exited without verified final evidence` now retains `uncertain` and its
reservation. Surviving Claude ownership prevents host resolution; lock release
alone still cannot establish the absence of arbitrary descendants or external
effects. Never delete a lock/state file or signal a saved PID to free capacity.

A verified `prelaunch_failed` result is different: its run/request-bound receipt
confirms no task process launch was attempted, the runner exited unsuccessfully,
and execution ownership is released. Fix the specific configuration error in
the retained runner output before submitting a deliberately new task/key. A
prepared worktree may already exist. Blank, missing, stale or contradictory
receipts are not proof of prelaunch failure and must not be repaired by hand.

## Git source is dirty, changed or missing from the selected revision

**Symptoms:** dirty source checkout, repository changed before dispatch,
invalid base commit, or job setup failure before the runner starts.

```bash
git status --short
git rev-parse --show-toplevel
git rev-parse HEAD
git worktree list --porcelain
```

Edit jobs require the entire repository inside an allowed root and no tracked
or untracked source changes. Commit intentional changes through the normal
review workflow or select a separate clean checkout. Do not discard another
person's modifications to satisfy the preflight. The coordinator checks source
HEAD and cleanliness again at dispatch; edits made while a job is queued can
invalidate its preparation.

An explicit `base_commit` must be an exact local 40-character Git commit ID.
Branches, abbreviated hashes and remote-only commits are not accepted by this
API. If the submitted workdir is a subdirectory, it must exist in the selected
base revision too. A directory present only in a later revision will not appear
in the detached worktree; choose the correct revision or repository root.

The coordinator creates worktrees below the selected state directory's
`worktrees/JOB_ID`. They persist after success, failure or cancellation. The
source checkout is not automatically updated, merged or cleaned. Use the
result's `provenance.execution_workdir` and inspect its Git diff/tests before
integrating changes. Preserve wanted files and evidence before any ordinary
Git worktree removal; do not run broad cleanup over the state directory.

Generic `Job setup failed before runner launch: ValueError` is intentionally
not a complete Git diagnostic. Check roots, current source status, base commit,
subdirectory and any retained worktree in that order. Git validation suppresses
arbitrary repository output in the MCP response. A worktree may exist even if
the later runner launch failed.

## Process succeeded, but the result or memory is not accepted

**Symptoms:** missing/invalid `worker-report.json`, `blocked` or
`invalid_output`, or `independently_accepted: false` after a completed task.

Process completion, self-reported task success and independent acceptance are
separate. Check exit status, terminal event order, tool errors/denials and the
actual requested output. A report cannot turn a failed process into success.
`harness_result` deliberately keeps `independently_accepted: false`; it does not
run the parent's checks. The [result contract](RESULTS.md) explains the exact
report schema and [smoke tests](SMOKE_TESTS.md) describe repeatable acceptance.

If a tool is absent in the installed CLI despite being selected, consult the
next section before broadening permissions. If the worker omitted the final
report, preserve its evidence and issue a scoped correction only after checking
what already happened. Do not rewrite historical `.runs` to create acceptance.

Verified memory is optional. `bin/harness-memory record --receipt-input PATH`
records a trusted host attestation after real independent checks; it is not an
automatic test runner. It accepts only completed successful runs, explicit
passed checks, the full tested revision and bounded evidence in the repository
or selected run. A worker cannot attest its own acceptance.

```bash
bin/harness-memory search --repo /absolute/repository --query 'report contract' --limit 5
```

If a search excludes an earlier record, inspect its `invalid` and
`validation_limit_reached` counts. Receipt identity and every source hash are
rechecked; moved, missing or edited evidence makes the record stale. Limits on
candidate count and total evidence can bound a search before every candidate is
validated. Narrow the query when appropriate. The store holds at most 512
receipts; archive old receipts deliberately when needed, preserving their
provenance. There is no automatic expiry or archive command.

Do not edit receipt hashes to make a stale result valid. Reperform the relevant
checks against the intended revision and record new acceptance. Search results
are historical observations, never a claim that today's checkout still matches
the tested commit; they are not injected automatically into worker context.

## A code workflow stopped or says ready without host acceptance

Use the saved workflow ID, state directory and recorded coordinator Python.
Start with `bin/coordinator-workflow --state-dir PATH status WORKFLOW_ID`.
See the [complete recovery example](examples/code-workflow/README.md#7-resume-cancel-or-investigate-an-interrupted-workflow)
for executable commands with those variables.

- **No driver is running:** there is no workflow daemon. After inspecting the
  nonterminal checkpoint, `run WORKFLOW_ID` continues the same workflow. A
  disconnected parent or stopped driver does not imply its workers stopped.
- **Driver wait expired:** inspect the checkpoint. `--wait-timeout` bounds the
  local driver only; it neither cancels work nor renews the persisted deadline.
- **Checks failed:** inspect the candidate-bound receipt and referenced log.
  A missing executable/setup error is different from detecting the target bug.
  Required manual/skipped checks cannot stand in for passing executed checks.
- **Review failed or reporting is missing:** inspect the retained report and
  job evidence. A completed review can request changes; a model's prose without
  the required structured report cannot approve a candidate. Preserve failed
  attempts rather than rewriting their evidence.
- **Cancellation is pending:** inspect `execution_may_be_live` and
  `host_checks_may_be_live`; reconcile with `advance` or `run` and inspect actual
  partial effects. Do not delete a worktree while its check/worker may own it.
- **Outcome is uncertain or deadline exhausted:** inspect evidence before any
  deliberately new campaign. Reconnecting cannot reset the deadline or justify
  replaying a check launch with an unknown outcome.
- **State is ready:** the configured checks passed and candidate-bound review
  approved. `independently_accepted: false` remains correct. Inspect the whole
  candidate diff, check coverage and receipts before accepting or publishing.

If startup policy differs, use the interpreter recorded by that pool; the FCC
package interpreter can be different. The examples' `COORDINATOR_PYTHON` is a
shell variable used as the command, not an environment override read by the
harness. Do not change the production pool to match a disposable example.

## Installed CLI or FCC compatibility changed

**Symptoms:** `Write`, `Glob` or `Grep` absent; compatibility/fingerprint failure;
`Only client-executed custom tools are supported`; complete-request FCC
projection failure.

```bash
bin/fcc-harness-client --harness-check
bin/fcc-vision-server check
```

The reviewed Claude Code 2.1.267 bare mode omits `Write`, `Glob` and `Grep`. The
runner selects isolated standard mode when those tools are needed. Do not force
bare mode or use a raw `fcc-claude` command as an equivalent replacement for the
managed launcher. The installed CLI's real catalog must be tested after a CLI
upgrade; fake runner tests cannot prove it.

```bash
HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude \
  bash scripts/test.sh -v
```

Use the actual executable under review. These optional catalog tests use
synthetic loopback requests, temporary configuration and files, not a live
model. If the variable is unset, the installed-CLI checks are skipped. See
[CLI compatibility](CLI_COMPATIBILITY.md) and
[repository testing](REPOSITORY.md).

FCC is pinned and its converter is fingerprint checked. Investigate version or
source changes and update adapters, tests and evidence together. Do not patch
the installed FCC package in place or bypass the compatibility gate. The proxy
supports client-executed custom tools; advanced Anthropic tool types and a new
SDK feature are not automatically compatible with a free OpenRouter route.
Projection failures are sanitized because their original exception may contain
request content. Inspect structure and local compatibility rather than logging
entire private payloads.

## A discovered provider cannot be selected as a worker model

`provider-candidates` is a discovery command. A row marked `candidate_only`
cannot be passed to the runner merely because it appears in that catalog.
Check the [qualification steps](PROVIDER_CANDIDATES.md): exact protocol, account
access, current pricing and quotas, tool handling and independently verified task
results. A source-registry match is not a current availability check.

If the bundled catalog fails its hash check, restore the matching data and source
metadata from the same reviewed revision. Do not bypass the digest check or edit
the digest to accept unexplained changes. For an intentional upstream update,
follow the pinned-fetch procedure in the candidate guide. A stale source date is
not repaired by changing a timestamp; review the affected provider's current
official documentation and account limits.

## Browser target changed, covered or not ready

A matching URL or CSS selector does not prove that the observed element survived.
Headless actions reject identical node replacements and same-URL document/frame
reloads; observe the current frame again and reassess the intended target.
Chrome additionally checks relevant local context and whether a target is
covered or offscreen. Inspect an overlay or scroll within the authorized task,
then take a fresh snapshot. Do not bypass the guard through arbitrary script.

An interactive snapshot is a bounded viewport view, not proof that the entire
page was reviewed. Use full reading or scoped headless pagination for broader
evidence. If `contextTruncated` is true, refreshing the same oversized scope does not
resolve it; report the limit or use an application-provided narrower view within
the authorized workflow. A combobox readiness timeout means that suggestions were not observed
within the bounded wait; inspect the returned state without repeating the fill
or submission automatically. See [browser efficiency](BROWSER_EFFICIENCY.md).

If `mode` is unsupported or capabilities are absent, check both the loaded
extension version and MCP source. Reloading the extension and reconnecting a
client are separate operations; see [Chrome setup](../browser/README.md).

## Browser, desktop, artifact or service readiness fails

Use `bin/doctor --profile PROFILE --model ALIAS` for the actual selected profile
and reviewed route. A missing visual model must not be mistaken for a macOS
permission failure. The relevant subsystem guides contain targeted recovery:

- [Chrome bridge](../browser/README.md): extension/native-host installation,
  per-site permissions, owned tabs and stale snapshots. A new extension catalog
  requires reloading the extension in `chrome://extensions`; reconnecting an old
  loaded version is insufficient. A moved checkout requires generated paths
  and native-host launchers to be updated deliberately. Iframes, Shadow DOM,
  uploads and trusted-input operations remain documented capability gaps.
- [Native access](NATIVE_ACCESS.md): macOS Screen Recording, Accessibility and
  event-synthesis readiness. Doctor does not grant permissions or establish
  successful control of the target app.
- [Artifacts](../artifacts/README.md): `artifacts/artifacts-mcp check`, explicit
  Python runtime, Poppler, scoped file roots and exclusive output filenames.
  Missing formula caches are not calculation failures: the tools do not
  recalculate workbooks. DOCX/PPTX text inspection does not validate layout.
- [Services](SERVICES.md), [Git hosts](GIT_HOSTS.md),
  [messaging](MESSAGING.md) and [work services](WORK_SERVICES.md): configured
  credentials/accounts/targets and separate read/write capabilities. Parent CLI
  credentials, plugins and service sessions do not transfer automatically.
- [Public research](RESEARCH.md): public-address restrictions, provider failures,
  bounded responses and source evidence. Saved browser cookies are not a
  workaround for an unavailable public research endpoint.

Do not rerun installers, reset permissions or add a broader profile on every
failure. Repair the specific dependency, then repeat a scoped observable task.

## Source requirements are patched but the runtime is not

Updating Git or a lockfile does not replace packages already installed, and
updating packages does not replace modules already loaded by a running process.
Treat source revision, selected interpreter and running process as three separate
checks. An older environment may pass ordinary functional tests while still
matching published security advisory ranges.

For the artifact adapter's FCC wrapper, inspect `artifacts/artifacts-mcp check`
using the intended `HARNESS_ARTIFACT_PYTHON`. Generated native profiles invoke
Python directly: use their `mcpServers.artifacts.command` with
`artifacts/artifacts_mcp.py check` from the checkout. Compare the executable and
dependency report with the selected profile's command and environment.
The reviewed baseline is Pillow 13.0.0 and pypdf 7.4.0; missing, older or
unrecognized versions cannot establish compatibility. The previous pypdf 6.21.4 baseline is within the affected range of [GHSA-59jv-x5x2-gg4c](https://github.com/py-pdf/pypdf/security/advisories/GHSA-59jv-x5x2-gg4c); it must not be reused as a qualified document runtime for this source. Initialization and tool
discovery do not establish document-processing readiness. The stdlib diagram
tool does not parse documents or images.

Use an explicitly selected, application-owned patched environment if the
default Codex bundle is older. Do not patch the Codex bundle or remove the
version guard. Persist the expanded interpreter path in the FCC wrapper's
environment or the native profile's direct Python command. Changing only the
wrapper variable cannot repair a native command. Start fresh artifact workers,
then repeat diagnostics and a small synthetic document task. See
[installation](INSTALLATION.md#artifacts-research-and-services).

For a shared FCC environment, identify and drain all consumers before replacing
packages. Preserve its exact pre-upgrade contents for recovery and label any
known vulnerable versions in the restore notes. Validate dependencies, restart
the stopped consumers, and repeat a bounded functional check. Do not count a
healthy HTTP endpoint as proof that a different artifact interpreter was used.

The optional ARTEMIS helper has its own pinned upstream lock and interpreter.
Changing the main FCC environment does not patch it; a changed version constant
alone does not update its lock. Review and qualify that environment separately
before using it. No hardware probe is needed to compare installed versions.

## Collect diagnostics without publishing private state

Keep full evidence local. A useful issue or PR can include the Git revision,
tested CLI/FCC versions, profile, reviewed model alias, sanitized error text,
relevant boolean/numeric diagnostics and a minimal synthetic reproduction.
Explain whether the result came from static inspection, local fixtures,
readiness checks or a live task. See [validation](VALIDATION.md) for that
distinction and [repository workflow](REPOSITORY.md) before pushing.

Do not publish `.runs/`, `.state/`, `runs/`, `.vendor/`, generated MCP configs,
task files, full model/tool transcripts, screenshots, cookies, tokens, account
details or service payloads. Coordinator SQLite/WAL files contain tasks and
acceptance text; logs can contain sensitive failures. The proxy state file also
contains a private control nonce. Even configuration fragments and generated
commands disclose local filesystem paths; sanitize them when sharing outside
the intended audience.

Back up SQLite using SQLite-aware procedures with its WAL state intact; copying
only `jobs.sqlite3` while it is live is not a complete backup. Preserve job/run
identity, worktrees and immutable acceptance evidence together when recovering.
Historical evidence must remain distinguishable from a new run or a new
independent check.


## A Workbench plan stops, waits or lacks a result

Open the [plan details](WORKBENCH_PLANS.md) and the linked original job first.
`ready` means the proposed steps are waiting for **Run reviewed plan**; it is not
an execution failure. `needs_review` means the step processes completed and the
owner must inspect files and checks before accepting the result.

- `invalid_plan`: the planner returned malformed JSON, unknown fields, invalid
  dependencies, too many steps, or an oversized prompt. No execution steps are
  launched. Create a narrower objective after inspecting the planner job.
- `invalid_step_result`: a process completed but its report is missing, empty or
  invalid. A placeholder report cannot advance the graph. Inspect the original
  job and output; do not accept an exit code as evidence of correctness.
- `budget_exhausted`: the root job or active wall-clock allowance was consumed.
  Queue and cooldown time count, while the owner's ready-plan review wait does
  not. Failed attempts do not replenish the allowance.
- `configuration_changed`: the reviewed provider, project or execution target
  no longer matches. Inspect the change and create a new reviewed plan instead
  of forcing old steps onto a different route.
- `dispatch_uncertain`, `missing_job`, or an uncertain step: inspect the original
  process and project effects. Resolve an uncertain job only after that
  inspection. Resolution releases the project queue; it never resumes the
  blocked plan or replays its step.

A blocked plan is terminal. Narrow the remaining objective and create a new
plan only after understanding any partial effects. There is no automatic
recursive splitting, retry loop or continuation from an unverified result.
Full transcripts are retained in jobs rather than copied into every dashboard
refresh or subsequent agent context.

## A Workbench virtual environment is unavailable

See [the VM guide](WORKBENCH_VM.md) for setup and the exact isolation boundary.
The backend needs macOS VZ and a `limactl` executable visible to the Workbench
service. Restart the service after installing Lima if its PATH did not include
that executable. A long state directory can exceed macOS's Unix-socket path
limit; choose a shorter path for a new instance instead of moving a running VM
registry without its matching private Lima namespace.

A source import uses committed `HEAD`, not current uncommitted files. It rejects
snapshots over 20 MiB or 10,000 entries, all symlinks and special files, unsafe
paths and `.git` entries. Reduce the committed source or select a smaller
repository; do not remove those checks to get past an import failure.

During `creating` or `starting`, allow the existing operation to finish. A
server interruption or failed first provisioning needs inspection of the
stored error and actual private Lima state. **Start VM** is for an already
provisioned guest; it does not recreate or repair failed provisioning.

Before **Stop VM**, finish or cancel queued/running work, inspect and resolve
uncertain jobs, and end the VM's terminals. A failed SSH connection does not
prove guest code stopped: the original job remains uncertain until termination
can be confirmed. An ordinary stopped VM retains its disk but loses live shell
and job processes. Guest files are not automatically copied to the host.

## Workbench reports no recent output or old work needing attention

Open the [task progress view](WORKBENCH_TASK_FLOW.md) for the host-observed
stage and next action. An unavailable observation means the displayed state
cannot be treated as current. A quiet overview refreshes every fifteen seconds;
active work and open inspectors use three seconds after a completed state read.
Hidden tabs pause polling, and failed reads back off up to thirty seconds.
Returning to the tab requests fresh state without replaying a job. A persistent
terminal streams through its WebSocket and does not force rapid state polling.

The [Attention panel](WORKBENCH_ATTENTION.md) reports host observations. A quiet
provider may buffer its output; silence does not establish a hung process or a
failed task. Inspect the queue reason, raw output and retained run evidence.
Older records may lack receipt timing. Completed work remains pending review
until explicitly accepted, and unresolved jobs remain visible beyond the recent
history window. An absent panel usually means the running service or its built
UI still comes from an older checkout; follow the Workbench upgrade procedure.

Viewing a failed or timed-out job does not acknowledge its failure. After checking
the output and effects, choose **Review failure**, enter an inspection note and
submit **Record failure review**. The item leaves Attention but retains its
original status and evidence in history. A blocked parent plan remains a separate
item. Do not use failure review to resolve an uncertain execution: inspect its
effects and use its distinct **Record inspection** action.

## Workbench asks for an access token again

Run `bin/workbench open` from the Workbench checkout to connect the host's browser
without copying the token. A remembered login lasts 30 days and survives service
restarts; temporary logins last at most 12 hours and do not survive restart.
After upgrading from Workbench 0.2, reconnect once: its in-memory sessions could
not be migrated. Existing v0.3 remembered sessions migrate to v0.4 with their
cookie and expiration intact; **Remembered browser** is their initial label.
Clearing cookies, signing out, revocation from another browser, rotating the
owner token or exceeding the 16-session limit also requires a new connection.
Preserve the job and terminal databases. See
[access and LAN recovery](WORKBENCH_ACCESS.md).

Open **Access** from a connected browser to inspect sessions and their expiry.
**Sign out** beside a session revokes only that browser; **Sign out other
browsers** preserves the current session. Revocation closes the affected
WebSocket attachments while terminals and jobs keep running. Browser/platform
labels are coarse descriptions, not verified device identities.

## Workbench cannot save or load browser access

If login or revocation reports that browser sessions could not be saved, inspect
free disk space and ownership/write access in the instance's state directory.
Session changes are persisted atomically before live access changes, so a failed
save leaves the previous sessions active. Fix the storage issue and retry; do
not assume a failed sign-out removed access.

A malformed `browser-sessions.json` fails startup and is preserved for
inspection. Stop the service, preserve the file privately, then restore a valid
backup or move that file aside to forget remembered browsers. Moving it aside
requires those browsers to reconnect. Restoring an old token and old session
backup can restore revoked access; do not use an old access backup after
revocation. Keep job, plan and terminal databases intact.

## The Workbench Mac app does not open a ready instance

Run these commands from the intended Workbench checkout:

```bash
bin/workbench doctor
bin/workbench doctor --json
bin/workbench-service status
```

`doctor` checks configuration, built UI files, the local health endpoint and
whether its PID holds the selected state's owner lock. A healthy HTTP response
from another state directory is reported as a mismatch. These checks do not
start the service, change access, or probe provider account readiness or quota.
Use the appropriate `--state-dir`, `--config` and `--port` for a custom instance.

The Mac shortcut is created by `bin/workbench-service install-app` at
`~/Applications/Harness Workbench.app`. It requires a previously installed
service with the same checkout and state directory. If no service is installed,
follow [background service setup](WORKBENCH.md#keep-it-running-in-the-background)
first. If a different checkout is installed, inspect it and finish active work
before deliberately uninstalling and installing the intended service. The
launcher does not replace a mismatched installation.

Open the app or run `bin/workbench-service launch` to start a stopped matching
service and open the browser. An already-running service is left running. If
readiness fails, the launcher opens a local error page. Inspect
`service.stderr.log` in the selected state directory and resolve the reported
problem. A source update or rebuilt UI does not prove that an existing process
has loaded it; compare the running version in `doctor --json` and follow the
normal upgrade/restart procedure after active work finishes.

## Workbench startup reports an owned state directory or a bind failure

Only one HTTP process may use a state directory, including when callers choose
different ports. Check `bin/workbench doctor --json` and the service status for
the current owner. Do not delete `http-owner.lock` while a process holds it:
the lock file is not a stale PID marker to remove. Open the existing instance,
or stop it deliberately before starting another process for that state.

If a port is occupied or the configured LAN address is no longer assigned to
the host, startup fails before job or plan recovery and dispatch. Both listeners
are reserved before the application starts background work. Resolve the port
conflict or correct the LAN setup; do not clear queues or job databases to make
the server start. TLS validation failures similarly need certificate recovery
before serving can begin.

## Workbench LAN access has a certificate or connection error

```bash
bin/workbench lan-status
```

This read-only JSON report shows saved LAN configuration, origin, allowed
subnet, certificate dates and SHA-256 fingerprints. It does not test client
trust, firewall reachability or whether a running process has loaded the latest
configuration. Check the actual host address, the client's subnet, the host's
awake state and client CA trust. Do not bypass the browser's certificate warning.

For an expired or damaged leaf on an enabled LAN configuration, run
`bin/workbench lan-renew`. This retains the CA and stages a complete new
certificate/key pair in `tls-<address>/leaf-<id>/` before atomically selecting it.
Finish active work, then stop and start Workbench to load the new certificate.
Clients do not need a replacement CA for this operation. Do not move the entire
TLS directory aside for routine leaf renewal.

Repeated `lan-setup` with an unchanged healthy configuration reuses it. After
LAN is disabled, explicitly re-enabling the same address reuses its healthy
leaf or repairs a missing, expired or damaged leaf under the retained CA. Failed
new generation leaves its staged work inactive; an old partial setup can recover
when the original CA certificate and private key remain intact. Restore the
original CA pair if it is missing or mismatched. An expired CA requires a
deliberate new trust setup rather than leaf renewal.

Unsafe permissions, non-regular files or links are rejected. Preserve the files
and repair ownership or owner-only permissions after inspection; private keys
stay on the host. If another LAN operation holds the configuration lock, let it
finish and retry. See [the LAN recovery procedure](WORKBENCH_ACCESS.md#5-disable-lan-or-recover-access)
for disabling access and handling address changes.

## Scoped capabilities and delivery recovery

- **MCP rejects `skills` or `recipe`:** check whether the source or a loaded
  coordinator connection is old. If source needs updating, follow the
  [all-client upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation).
  If source is already current, reconnect every old parent sharing the pool;
  see [mixed-version recovery](#after-an-upgrade-old-and-new-coordinators-share-a-pool).
  Do not create a second pool as a workaround. Use `harness_capabilities` topics
  `skills` and `recipes` in each actual parent to verify discovery. Queued jobs
  retain their pinned skill content after a source edit.
- **A text task is rejected for vision:** inspect the exact selected tools and
  `requires_image` discovery metadata. A screenshot/PDF-image tool still needs
  an image-capable route. Use a narrower text subset when appropriate; never
  silently change the requested model.
- **Evidence is missing or the manual check differs from worker readiness:**
  follow [retained evidence troubleshooting](EVIDENCE_SEARCH.md#troubleshooting-and-verification).
  `HARNESS_EVIDENCE_PYTHON` affects only `evidence/evidence-mcp`; an invalid
  explicit override fails without fallback. Generated profiles instead pin the
  setup-time `FCC_PYTHON` or setup interpreter. Check that command and regenerate
  profiles after an intentional installation change. A manual wrapper check
  cannot establish that the generated worker command is valid.
- **Evidence returns no matches, an offset error or a snapshot failure:** a
  zero-match result is a valid literal, case-sensitive search, not a tool error.
  Use returned byte offsets rather than character counts; copied IDs from other
  runs are not authorization to their stores. Smaller scoped inputs/pages are
  required for size limits. Preserve suspect snapshots on tamper/integrity
  errors rather than rewriting hashes. An indexed log or matching excerpt is
  not independent acceptance; the [evidence guide](EVIDENCE_SEARCH.md) documents
  completeness flags, retention and every recovery category.
- **The quote is correct, but the worker claims to have read the whole log:**
  compare the latest `coverage` object with the actual tool sequence. A full
  literal search, all matches returned, a complete containing line or a page
  reaching EOF does not establish whole-file reading. `read_tool_bytes` counts
  unique read-page bytes; `returned_text_bytes` also counts search excerpts.
  Both are scoped to this source and evidence-server process. Even complete
  text delivery leaves review/diagnosis unestablished. Preserve the original
  failed report and use the [coverage fixtures](examples/evidence-coverage/README.md)
  to verify a correction. Do not mark independent acceptance from the worker's
  `succeeded` outcome alone.
- **Reporting rejects `next_action`:** omit this optional field when there is
  no concrete follow-up. Null, empty and whitespace-only values are invalid.
  Correct only the report; do not repeat task actions to fix its schema.
- **Reporting rejects `evidence_claims`:** new evidence-selected runs require
  one claim per observed source. Use `coverage.read_tool_complete` for
  `read_complete`, and returned byte ranges for quotations. Omit optional
  `quote` to let the host supply exact text, including newlines. Printed record IDs
  are not physical line numbers; omit both optional line fields when unknown.
  Correct report arguments only. Missing/corrupt receipts or multiple evidence
  sessions cannot be repaired by editing hashes or trusting prose. Preserve the
  run and follow the [verification walkthrough](examples/evidence-verification/README.md).
  A non-succeeded report may have an empty claim list, but that verifies nothing.
- **Claims were verified, but the answer is wrong:** `claims_verified` covers
  structured coverage and citations only. It does not certify free text,
  query counts, causal reasoning or task completeness. Inspect canonical facts
  in `result.json`; apply the task's acceptance criteria separately. A process
  failure always retains an unverified effective task outcome.
- **A correct citation fails a host evidence requirement:** a truthful word
  match is not a complete physical line; include the returned whole-line range
  and its terminator. Read completion requires `evidence_read`, while a literal
  search requirement needs the exact case-sensitive query from offset zero.
  Inspect failed IDs/codes under `task_verification.requirements` and the
  [contract troubleshooting guide](EVIDENCE_TASK_CONTRACTS.md#troubleshooting-and-verification).
  Correct only reporting arguments from already admitted evidence, or report
  partial/blocked; do not replay task actions after a report rejection.
- **`requirements_passed` is true but the run is not successful:** this flag
  checks canonical evidence predicates only. `contract_passed` also requires
  normal process completion and a valid succeeded report. Timeout, cancellation,
  a turn limit or a late nonzero exit takes precedence. Neither flag validates
  prose or grants independent acceptance.
- **The parent rejects `evidence_contract`:** inspect the schema through the
  actual connected parent, not only a separate CLI process. Upgrade all
  cooperating components and reconnect the parent; the [installation guide](INSTALLATION.md#upgrade-an-existing-installation)
  describes how to preserve existing jobs and evidence.
- **Reporting says required fields are missing:** include `evidence`, `changes`
  and `blockers` as arrays, using `[]` when empty. They are required even in a
  read-only task; a succeeded report still needs observed evidence. A rejected
  submission is not recorded. Correct only its arguments. Instructions request
  at most two corrections; `max_turns` and timeout enforce the hard run bounds,
  without a separate reporting-call counter. Do not replay the task.
- **Semantic tool cannot start or says source changed:** follow [SEMANTIC.md](SEMANTIC.md).
  Check the installed executable and language server paths. New source requires
  a fresh session; do not patch the private snapshot or reuse stale query pages.
- **Headless startup, origin, stale-target or upload failure:** follow
  [HEADLESS_BROWSER.md](HEADLESS_BROWSER.md). Check the pinned browser runtime,
  exact origin allowlist, a fresh snapshot and workdir-contained regular files.
  The adapter cannot bypass authentication/CAPTCHA or attach to personal Chrome.
- **Office conversion unavailable, unsafe or timed out:** see
  [OFFICE_DELIVERY.md](OFFICE_DELIVERY.md). Check `HARNESS_SOFFICE`, unsupported
  active content/formulas and the explicit 25-second conversion limit. Use the
  original intact file; do not disable package checks or silently omit formulas.
- **Native PPTX creation or inspection does not establish visual quality:**
  [native presentations](NATIVE_PRESENTATIONS.md) require the artifact runtime's
  existing `pptx` and `openpyxl` modules. Compare embedded chart data, categories
  and table cells against the supplied inputs; a two-decimal display format
  does not replace exact tariff values. Split over-dense slides, including text
  with trailing line breaks. For visual delivery, select conversion/rendering
  explicitly and review the result. The `native-presentation` recipe includes
  only creation and inspection, so adding a renderer requires a different
  explicitly scoped submission, not a hidden fallback.
- **A structured diagram is rejected or arrows overlap:** check the selected
  layout's fields, node/edge limits, IDs and phase membership in
  [diagram layouts](DIAGRAM_LAYOUTS.md#verification-and-troubleshooting).
  Rewiring uses removed/added edges; changing a label does not change endpoints.
  Self-messages belong to `sequence`. Split a crowded view rather than claiming
  a crossing is a connection or requesting an uninstalled external renderer.
  Structural success still leaves visual review pending.
- **Specification review is incomplete or a recipe override is rejected:**
  `review-spec` fixes a read-only workspace catalog and the
  [`spec-conformance` skill](../skills/spec-conformance/SKILL.md). Supply numbered
  requirements, an exact candidate and the relevant providers. Mark absent
  runtime evidence `not verified`; source inspection cannot claim tests were
  run. Recipe overrides can narrow tools, skills and budgets but cannot add
  Bash, another skill or more time. Use a separate authorized task for execution
  or repair; keep the original review evidence. See
  [focused recipes](TASK_RECIPES.md#focused-evidence-review-and-document-recipes).
- **Missing report after completed actions:** inspect the original run before
  retrying anything. [Report recovery](RESULTS.md) has an explicit frozen-evidence
  workflow. Its worker has only the reporting tool; the recovery receipt neither
  changes the original outcome nor independently accepts the task.
- **Review coverage rejected:** all changed file IDs must appear exactly once in
  the hashed manifest, and findings must cite actual changed hunks. Narrow an
  oversized candidate instead of truncating away unreviewed files. Existing
  legacy workflow records retain their original report schema.
- **Evaluation fails with `false_citation`:** inspect the actual quote and the
  contract. This strict corpus requires the specified exact excerpt; a longer
  true quote can fail the contract too. Do not describe every mismatch as a
  fabricated fact. All attempts, including process/report errors, remain in the
  evaluation output directory.

## Recurring task or Telegram delivery stops

Inspect the exact alert with `harness-schedule --state-dir
/ABSOLUTE/PRIVATE/schedules inspect OCCURRENCE_ID`, then compare its attempt
records with the referenced runner's `result.json`, `status.json` and service
logs. This is a local history read and does not launch another review.
A retry wait preserves its original deadline; an uncertain occurrence deliberately
disables new work until inspected. An idle timer does not mean a model is running.

- `worker_closure_unverified`: inspect the runner's `cleanup`. The process may
  have exited while group inspection or liveness sealing failed. New receipts
  retain a specific `inspection_error` or `seal_error` and
  `result_before_cleanup_override`; old generic receipts may not establish the
  precise cause. Do not treat a completed report as closure evidence.
- `proxy_stream_closure_unverified`: inspect sealing and every request's local
  closure receipt. A terminal response, elapsed time or absent worker PID alone
  does not prove that all local resources closed.
- `attempts_or_time_exhausted`: inspect `final_attempt_reason` and the attempt
  history. Only verified closed read-only failures use the bounded model chain;
  neither another route nor a larger budget resolves uncertain cleanup.

Each runner process-group check allows at most three inspection attempts within
the existing cleanup deadline; a contended liveness seal can be retried once. These
checks do not replay task actions. For an already uncertain historical result,
follow [stopped-model reconciliation](RECURRING_TASKS.md#reconcile-a-stopped-model-occurrence)
after independently establishing local worker and proxy closure. An upgrade
does not change that result, renew its expired deadline or resume its schedule.

New version 3 review notices show the reason, attempt count and recovery action.
Matching recognized lifecycle failures across repositories may share one notice
per hour; all occurrences remain locally inspectable. Successful reviews and
intermediate retries do not generate redundant review notices.

Telegram delivery is separate: a confirmed message ID establishes receipt by the
Telegram API; a timeout does not establish failure. Reconcile the original outbox
entry instead of repeating the task. See [recurring tasks](RECURRING_TASKS.md) and
[Telegram recovery](TELEGRAM.md).

## Model reviews succeed but GitHub observations are old

A successful model run can faithfully summarize an old file. Check the source
schedule named by `github_job_id`, its last occurrence and the paired
`SCHEDULE_ID/github/snapshot.json` and `report.json`. Compare `observed_at` with
the configured `max_inventory_age_seconds`; inspect `observed_repositories`,
`observed_code_scanning` and errors before calling any section current.

The recurring service now defers dependent reviews when the source is stopped
or its evidence is expired/unpaired. It emits one source incident instead of
per-repository warnings. Restoring the source does not override an operator's
manual pause of a review. If the uncertain source permits mutations, inspect
its action journal and exact GitHub PR/revision before planning new work.
For an immutable read-only source, verify collector and child-process closure,
correct the failure and use
[read-only inventory reconciliation](RECURRING_TASKS.md#reconcile-a-stopped-read-only-inventory).
Do not edit SQLite history, mark an unknown result successful or use the
model-only reconciliation command on a GitHub maintenance occurrence.
See the [audit procedure](CRON_AUDIT.md) for independent observation and repair.

### Inventory completed but the scheduler reports `database is locked`

Retain the traceback and paired inventory files before retrying. A scheduler
selection cursor that stopped early on a high-priority inventory could retain
a SQLite read lock across execution, then block the completion commit on a
second connection. The fix closes that cursor before execution; increasing
SQLite timeouts does not repair this self-lock. Upgrade through the normal
drained installation procedure, then inspect and reconcile only the verified
stopped read-only occurrence. The old occurrence remains uncertain. If its
immutable policy allowed writes, this recovery command must reject it.

## Visual assets and optional cloud jobs

For stale assets, revision conflicts or rejected SVG syntax, see
[local recovery](VISUAL_ASSETS.md#recovery). For expired approval, response
mapping changes or uncertain paid submission, see
[Higgsfield recovery](HIGGSFIELD.md#recovery). Do not delete a dispatch record
to force a retry. Source verification and visual acceptance remain separate.
