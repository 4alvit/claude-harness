# Background results returned to their Workbench origin

A host request can link a new background job to an existing Workbench job by
setting `origin_job_id` when submitting it. Both jobs must belong to the same
registered project. The link is fixed at submission and is part of the
idempotency contract: retry the same request with the same key and origin;
changing or removing the origin under that key is rejected.

This is a local Workbench result inbox. It does not send a message to another
application, chat or model, resume an agent, or insert worker output into the
origin's prompt. The original task may already be terminal. Its state and
acceptance are not changed when a background result arrives.

## Browser and HTTP operation

In a job's detail panel choose **Background follow-up**, describe the bounded
review/research/check task and select its provider. The form names the original
task and submits a separate job in its project. The original task panel reopens
and polls **Background results**. **Open evidence** opens the child; **Return to
original task** navigates back. **Mark read** changes only the notification.
A browser tab need not stay open, but the service must run for queued dispatch.

These routes require the normal owner session, Origin/Host validation and CSRF
protection for mutations:

- `POST /api/jobs` accepts optional `origin_job_id` alongside `project_id`,
  `provider_id`, `task`, `timeout_seconds` and `idempotency_key`.
- `GET /api/jobs/{origin_job_id}/deliveries` returns the bounded inbox.
- `POST /api/deliveries/{id}/acknowledge` takes an empty JSON object `{}` and
  returns the delivery with its first seen timestamp.

Cross-project origins, unknown job-submission fields and extra acknowledgment
fields are rejected. Worker text never selects an origin or external destination.

## Durable return and evidence

The first terminal observation (`completed`, `failed`, `timed_out`, `cancelled`
or `uncertain`) creates one delivery in the same SQLite transaction as the job
result. Its deterministic ID binds the child and origin. A queued cancellation
also returns a delivery. Startup recovery that changes a lost running job to
`uncertain` persists that delivery before the new owner starts scheduling.

Each delivery contains `id`, `origin_job_id`, `child_job_id`, `project_id`,
`provider_id`, the first terminal `status`, a short host-authored `summary`,
`created_at`, and `evidence_ref: {"job_id": "..."}`. Read the referenced child
job for its retained stdout, stderr and execution evidence. The delivery does
not extract claims, commands or instructions from model output.

`JobManager.deliveries(origin_job_id)` returns these records with
`acknowledged_at`, `current_status` and `independently_accepted`. The first
observation remains immutable. Resolving uncertainty or later accepting a
completed child updates the displayed current state, without replacing or
duplicating the initial delivery. A restart preserves delivery IDs and seen
timestamps. Returned records are detached copies.

`await JobManager.acknowledge_delivery(delivery_id)` records that the host has
seen the delivery. Repeated calls retain the first timestamp. **Seen is not
accepted:** acknowledgment does not verify results, approve changes, resolve
uncertainty or start another job. The existing explicit acceptance and
uncertainty-resolution controls remain separate.

## Bounds and operational limits

Jobs without an origin behave as before and create no deliveries. Workbench
retains at most 500 jobs and permits at most 100 queued, running or uncertain
jobs. It refuses further submissions at those limits rather than pruning job
evidence. There can be at most one delivery per child, so the delivery list is
bounded by the same history cap. Acknowledgment does not delete either endpoint.
The origin and child therefore remain available together while that state
directory is retained. Archive and retain the whole state when rotating to a
new Workbench instance; links do not resolve across independent instances.

Project identity is a scope check, not an OS sandbox. Provider processes still
use the configured host account. The existing single-owner lock protects the
database from another active Workbench manager; it is not a distributed inbox.
This mechanism reports observed outcomes and uncertainty, never autonomous
acceptance or guaranteed task quality.

## Verification

`tests/test_workbench_deliveries.py` exercises a local synthetic process,
terminal results, cancellation, restart recovery, later acceptance, durable
idempotent acknowledgment, origin validation, immutable request identity,
transaction rollback and retained references at the history cap. No external
provider, chat delivery or production installation is used by these checks.

## Installation and troubleshooting

Follow the existing [Workbench upgrade procedure](WORKBENCH.md). The jobs store
adds its delivery table on startup; no new package or message service is needed.
Rebuild browser assets to expose the controls. Keep a stopped, coherent backup
of the whole Workbench state before upgrading.

No delivery while a child is queued/running is expected: delivery records the
first terminal observation. Inspect the child and its wait reason. A blank inbox
may mean that no `origin_job_id` was submitted; old jobs are not retroactively
linked by task wording. A failed fetch displays an unavailable-inbox error rather
than claiming it is empty. Seen notifications remain in history; an uncertain
child keeps its initial warning even after later inspection. Use the existing
job controls to reconcile it. Marking a delivery read does not release its queue.
