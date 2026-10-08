# Bounded plans in Workbench

Workbench can turn a larger objective into a small dependency graph, then run
its steps through the existing job queue. A plan uses one planning job and at
most eight execution jobs. Each job has a fresh native CLI session; only bounded
reports from direct dependencies are carried forward. This reduces accumulated
conversation context without pretending that byte limits are exact model tokens.

The parent application drives the graph. Worker output cannot choose executable
arguments, a provider, a project directory or a larger budget. It also cannot
record owner acceptance, add unlimited steps or retry a failed job. The scheduler
does not publish code; the original CLI's tool permissions still apply, and
workers receive an explicit instruction against publication or deployment.
This feature is separate from the existing [candidate review workflow](CODE_WORKFLOWS.md)
and does not replace its candidate snapshots or host verification receipts.

## First run, step by step

1. Open [Workbench](WORKBENCH.md), select a small project, and create a separate
   **New worktree** if you want changes isolated from the source checkout. For
   an OS boundary instead, create a [virtual environment](WORKBENCH_VM.md).
2. Choose **New plan**. Select the explicitly configured worker and planner
   routes. Host projects use FCC, OpenCode or agy; VM projects use **VM · OpenCode
   MiMo free** for both roles. A route must be available in the selected execution
   environment. Workbench does not rotate accounts or silently switch models.
   Fresh configurations offer **FCC planner · Nemotron free (read-only)** as the
   default host planner. It exposes native `Read` plus the required reporting
   tool, with no native shell or file-writing tools. The default worker remains
   FCC North; choosing a planner does not silently change the worker's route.
3. Enter a concrete objective with observable checks. For a minimal example:

   > Create `backoff.py` with `retry_delay(attempt)`. Accept only integers from
   > 0 through 1000, excluding booleans. Return `min(60, 2 ** attempt)`.
   > Add standard-library unittest cases for 0, 3, 10 and 1000, and rejection of
   > negative values, booleans, floats and strings. Run the focused tests and
   > review the resulting diff. Do not install dependencies or publish anything.

4. Keep the initial limits of six steps, nine total jobs, 600 seconds per job
   and 3600 seconds for the whole active plan, or lower them for this small
   example. Select **Propose steps**. This immediately creates a durable plan
   and queues one model call; it is not a free preview.
5. Inspect the generated steps, dependencies and acceptance criteria. The
   planner is instructed to plan only. The dedicated FCC planner restricts its
   tool catalog, but runs with the host account and is not an OS sandbox. Other
   configured planner routes, including the VM's OpenCode route, retain their
   ordinary CLI tool permissions. A planning instruction alone does not enforce
   read-only behavior. Inspect its job if unexpected effects occur.
6. Select **Run reviewed plan** only after the proposed scope is appropriate. Execution
   advances automatically after each successful dependency. No per-step owner
   confirmation is required. One step per plan runs at a time; other projects
   can use the queue's remaining global capacity.
7. Open each linked job to inspect full output. A compact step report is only
   the worker's account of what happened. In the terminal, independently inspect
   `backoff.py`, its tests and the actual test result. If the plan reaches
   **Needs review**, select **Accept reviewed result** only when those checks support it.
   Acceptance records the owner's decision; it does not run tests, push, merge
   or deploy.

If the generated plan is unsuitable, cancel it and create a narrower objective.
There is no in-place plan editor or automatic replanning loop. A failed attempt
may have changed files: inspect those effects before making a new plan.

### Add the planner preset to an existing instance

`init` preserves existing configuration. To add only this named preset, stop
Workbench, run the following from the updated checkout with its Python
environment, and start the service again. Adjust the state path for a separate
instance. `setdefault` preserves an existing owner-configured `fcc-planner`.

```bash
bin/workbench-service stop
python - <<'PY'
import json
from pathlib import Path
from workbench.config import planner_provider, write_private
path = Path.home() / '.local/state/harness-workbench/config.json'
config = json.loads(path.read_text())
config['providers'].setdefault('fcc-planner', planner_provider(Path.cwd()))
write_private(path, json.dumps(config, indent=2) + '\n')
PY
bin/workbench-service start
```

This adds a free Nemotron route with six turns and `--only-tools Read`; it does
not rewrite the existing FCC, OpenCode or agy entries. The installed harness
must be set up in the referenced checkout. Use the absolute installed harness
path instead of `Path.cwd()` when Workbench and the harness use different checkouts.

## Limits and context handling

- Objective: at most 4096 UTF-8 bytes.
- Steps: 1–8, default maximum six. The planner may return fewer. Each step has a
  unique ID, a title of at most 128 bytes, a task of at most 1536 bytes, acceptance
  criteria of at most 512 bytes and dependencies on other steps.
- Jobs: 2–9 total, default nine, including the planning job and every reserved
  dispatch attempt. The plan cannot contain more than `max_jobs - 1` steps.
- Job timeout: 1–3600 seconds, default 600. The remaining plan allowance can
  shorten a job's timeout.
- Total active allowance: 1–28,800 seconds, default 3600. It includes planning,
  execution and time waiting in the queue or in provider cooldown. It pauses
  while a ready plan waits for the owner to choose Run. Cancellation cleanup
  may take additional time to establish whether a process actually stopped.
- Reports: at most 512 UTF-8 bytes per stored step summary. Dependency handoffs
  include at most 3072 bytes of serialized metadata and text in total. They
  shrink further if needed to keep the complete submitted prompt within the
  queue's 12,000-byte cap. Full job output remains in the original job record.
- Each step inherits the original objective and a snapshot of the host
  constraints. Reports are marked as untrusted evidence, with no inherited
  acceptance. Grandparent transcripts are not copied into each new context.
- One plan has at most one queued or running execution step. JobManager also
  serializes the project and enforces its global limit, two jobs by default.
  Independent projects can progress in parallel; browser terminals are separate
  from this scheduling boundary.
- State is bounded to 100 plans, including at most ten planning, ready or running
  plans. State lives in the private `plans/plans.sqlite3` file. The dashboard
  retrieves compact progress records; full objectives and reports are fetched
  only when opening a plan.

A fresh context does not remove the CLI's native instructions, MCP catalogs or
provider overhead. A step can still hit model admission or account limits. The
supervisor currently stops that plan; it does not compact a running provider
conversation, split the failed step automatically, or expand its original budget.

## States and restart behavior

A successful path is `planning` → `ready` → `running` → `needs_review` → `accepted`.
The transition out of `ready` is the owner's Run action. The transition out of
`needs_review` is a separate explicit owner acceptance. `blocked` and `cancelled`
are terminal for this plan.

Before submitting any job, Workbench persists its dispatch intent and charges
its job allowance. The job has a stable idempotency key derived from its plan
and step ID. After a lost acknowledgement or restart, the supervisor reconnects
to the existing job. If an intent has no corresponding durable job, it records
uncertainty rather than submitting another possible copy. A missing recorded
job, an uncertain job, a failed step or a timeout prevents further execution.

A queued job can continue after a restart. A job that was running when its owner
was lost remains uncertain under the queue's normal recovery rules. Resolving
that original job releases the project queue after inspection; it does not
restart its blocked plan. Create a new, appropriately narrowed objective only
when you understand the existing effects.

Provider policy, project path, execution environment and original instructions
are bound to the plan. Changing a provider's command, model or environment does
not silently reroute a previously reviewed plan. Configuration changes require
creating and reviewing another plan. Results reclassified as failures during
recovery cannot remain successful ancestors for later steps.

## JSON contract and API

The planner returns exactly this shape; unknown fields, duplicate JSON keys,
unknown dependencies, repeated IDs and cycles are rejected:

```json
{
  "title": "Implement and verify retry delay",
  "steps": [
    {
      "id": "implement",
      "title": "Implement retry delay",
      "task": "Add the requested validation and capped delay function.",
      "depends_on": [],
      "acceptance": "The function rejects invalid inputs and returns the specified values."
    },
    {
      "id": "verify",
      "title": "Check boundary cases",
      "task": "Add and run focused unittest cases and inspect the diff.",
      "depends_on": ["implement"],
      "acceptance": "Report the exact test command and observed result, including any failure."
    }
  ]
}
```

For FCC, this JSON goes in the normal `report_result` summary with outcome
`succeeded`; the complete summary must also fit the reporter's 4000-character
limit. The report includes empty `changes` and `blockers` arrays and nonempty,
truthful `evidence` about checking the plan's dependencies and bounds. Success
means the planning assignment finished, not that the objective was implemented.
It does not bypass FCC's required completion report. OpenCode text events
and agy response envelopes are normalized before validating the same schema.

Authenticated browser clients use these endpoints with the normal session and
`X-CSRF-Token` header for mutations:

- `POST /api/plans`: `project_id`, `provider_id`, `objective`; optional
  `planner_provider_id`, `max_steps`, `max_jobs`, `timeout_seconds`,
  `total_timeout_seconds`, `idempotency_key`. An identical repeated key returns
  its existing plan; changing the request with the same key is rejected.
- `GET /api/plans`: compact progress records.
- `GET /api/plans/{id}`: full plan, step prompts, bounded reports and job IDs.
- `POST /api/plans/{id}/run`: approve execution of a ready plan.
- `POST /api/plans/{id}/cancel`: stop an active plan and cancel its live job.
- `POST /api/plans/{id}/accept`: record independent acceptance of a plan needing review.

The private database and original job records are operational evidence, not
repository content. Do not publish them to explain a failure; share a redacted
summary and the specific error code instead.
