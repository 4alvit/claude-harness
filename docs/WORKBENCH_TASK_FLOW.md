# Follow a task from request to reviewed result

Workbench's task view separates the requested goal, host-observed execution,
the next useful action, and the worker's result. It does not ask another model
to guess whether the first model is making progress.

![Task view separates the goal, observed execution, next action and independent review](assets/task-flow.svg)

## Use the task view

Open a job from the workspace or Attention. **Task progress** shows its current
stage and **Next step** explains what to do. The original task stays visible.
The configured execution limit, elapsed time and output observations help you
decide whether to wait or inspect the output. They are not a percentage complete,
token count, cost estimate or guarantee of when process cleanup will finish.

- **Queued:** wait for a worker, provider cooldown or the current workspace
  job. If a previous job left uncertain effects, open that blocking job and
  inspect it before releasing the queue.
- **Executing:** the host has started the worker. A quiet output stream can
  justify looking at the retained output; it does not prove the worker is stuck.
- **Stopping:** cancellation has been requested, but termination is not yet
  confirmed. Closing the view does not cancel the job.
- **Review:** the process completed. Inspect the report, evidence, changes and
  relevant tests before using **Accept reviewed result**.
- **Inspection:** a failed, timed-out or uncertain outcome needs attention.
  **Review failure** records a failure inspection; **Record inspection** handles
  uncertain effects. Neither action retries the task or changes failure into
  success.
- **Finished:** no further workflow action is currently requested. Read the
  original status: a cancelled job or reviewed failure is not an accepted result.

No-report jobs no longer carry a premature independent-review badge. The report
area distinguishes waiting, unavailable evidence, a received report and actual
owner acceptance. Retained raw output from an unsuccessful run remains available
for inspection without erasing that outcome; it does not become a verified report.
On a failed detail refresh or a browser offline event, the panel immediately
marks its observation unavailable instead of presenting an old next step as
current. A state or detail response started before that offline event cannot
restore the old guidance. Opening a cached task while the host is disconnected
also starts with unavailable guidance until a fresh detail response succeeds.

The blocker button and parent/child links only open another retained job.
They do not run commands, wake agents or grant approval. **Background follow-up**
still opens an editable task form: give the child a self-contained assignment,
scope, limits and a definition of done. It does not inherit this conversation.
Use the existing [plan workflow](WORKBENCH_PLANS.md) for ordered dependencies,
and inspect child evidence before accepting the parent result.

## Quiet observation, responsive active work

The browser reads state without model requests. It refreshes approximately
three seconds after the previous state request completes while jobs or plans
are active, an environment reports `creating`, `starting` or `stopping`, a terminal is
starting, or a job/plan inspector is open. An idle
overview waits fifteen seconds. Failed reads back off through six, twelve and
twenty-four seconds, capped at thirty seconds; a successful read restores the
normal interval. Hidden tabs stop scheduling reads and refresh immediately when
visible again. Already-issued requests can finish while the tab is hidden.

An established terminal or an idle running VM does not keep metadata polling
busy; terminal content uses the existing WebSocket. Jobs running in that VM
still select the active cadence. These intervals are not new execution deadlines. Browser throttling and network
latency can delay observations. Reconnection reads state; it never resubmits a job whose result was
lost. See [terminal retries](CONSOLE.md) for the separate, opt-in bounded
read-only recovery mechanism.

## Host contract and implementation

`workbench/jobs.py` adds the computed `observation.guidance` object to existing
job summaries and detail responses. Version 1 has `schema_version`, `phase`,
`next_action` and, when applicable, a checked `related_job_id` from the same
workspace's blocking job. It is derived from lifecycle records and cancellation
state, not the text of stdout, a report or a model's self-assessment. The object
is neither persisted nor an authorization token. Existing action endpoints
continue to validate status, ownership, session authentication and CSRF.

The phases are `queued`, `executing`, `stopping`, `review`, `inspection`,
`finished` and `unknown`. Actions are `wait`, `inspect_output`, `review_result`,
`inspect_effects`, `review_failure` and `none`. Unknown or unsupported guidance
uses a conservative display; it does not invent progress. Explicit host
acceptance needs a valid acceptance flag and timestamp. A recorded failure
inspection preserves the original unsuccessful status.

The task panel and optional locale catalogs remain lazy-loaded. Polling policy
is a small shared-free module; no framework, daemon, dependency, arbitrary
command watcher or worker prompt is added. EN/RU/DE/ES/FR translate interface
guidance only; user tasks, model output, paths, IDs and evidence remain verbatim.

## What we adopted from Harness Studio

The source review used [Harness Studio commit
`c5bce41966303b010a97fc88ecf677ee2893e20f`](https://github.com/vigneshv1cky/harness-studio/tree/c5bce41966303b010a97fc88ecf677ee2893e20f)
on 21 October 2026. Its
[session cards and parent/child links](https://github.com/vigneshv1cky/harness-studio/blob/c5bce41966303b010a97fc88ecf677ee2893e20f/plugins/sessions/client.js)
informed the visible task/action separation; its
[bounded change watches](https://github.com/vigneshv1cky/harness-studio/blob/c5bce41966303b010a97fc88ecf677ee2893e20f/plugins/watch/logic.js)
informed quiet observation. This is an independent implementation on our
existing Python/DOM architecture; no upstream source or dependency is vendored.

We retained our existing durable child deliveries, explicit acceptance and
scoped worker instructions. We did not add its Electron shell, a second
orchestrator, automatic parent wakeups or arbitrary shell watches. Its
[turn guard](https://github.com/vigneshv1cky/harness-studio/blob/c5bce41966303b010a97fc88ecf677ee2893e20f/plugins/compact/turn-guard.js)
counts recurring result hashes, but cumulative repeats are not necessarily
consecutive repetition. We therefore do not infer a reasoning loop from output
counts or copy that heuristic. A source review is not runtime qualification of
the upstream application.

## Install, verify and troubleshoot

Follow the existing [coherent Workbench upgrade](WORKBENCH.md) and
[installation procedure](INSTALLATION.md). Build the UI from the same revision
as the server; a source push does not update a running service. Keep existing
state, provider settings and authentication. A native-Claude installation still
needs only its native provider; this feature does not introduce FCC or another
CLI requirement.

From `workbench/ui`, run `npm run check`, `npm run build` and
`npm run test:browser` using the reviewed local Playwright runtime. Run the
Python observation tests and required repository suite as described in
[development](DEVELOPMENT.md). Tests use synthetic jobs and loopback fixtures;
they do not establish better live model answers.

- **Unknown stage:** check that server and browser assets match. Historical
  servers without versioned guidance remain readable but cannot supply the new
  next-action contract.
- **A stage looks stale:** check the connection banner and observation notice;
  return to the tab to request fresh state. Do not interpret browser silence as
  worker termination.
- **A failed task says Finished:** its inspection has been recorded. Its failed
  status and evidence are unchanged; it has not been accepted or retried.
- **A blocker remains:** open the linked job and inspect its effects. Changing
  a visual status cannot release the scheduler's uncertainty boundary.

See [validation](VALIDATION.md) for the exact checks performed and
[UI performance](UI_PERFORMANCE.md) for measured bundle changes.
