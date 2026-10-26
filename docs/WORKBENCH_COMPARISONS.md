# Compare existing Workbench results

Workbench comparisons present two existing results as **A** and **B**, record an
owner preference against an explicit criterion, and reveal the saved job and
provider identities only after that vote. They launch no jobs and make no model
requests. This is a review aid for matching-task results, not a controlled
benchmark, automatic acceptance system or claim that one model is generally
better.

For new trials against a fixed source revision and workflow contract, use the
separate host-side [harness experiment controller](HARNESS_EXPERIMENTS.md).
Its finite plan retains a baseline and accounts for workflow reservations.
The Workbench comparison panel continues to review existing results; it does
not launch or control those experiments.

## Choose comparable results

Select exactly two different jobs that finished with a successful process exit.
They must have exactly the same project ID, recorded working directory, task
text and timeout. Each job's saved provider-policy hash must still match that
provider's configured policy when creating the comparison. A missing provider
or changed configuration rejects a new comparison; it does not silently read
results using a replacement provider configuration.

These checks do **not** establish that the jobs used identical repository
revisions, initial files, tools, models, permissions, environments or external
services. In particular, jobs in the same working directory may have run in
sequence and changed that directory. Do not describe the result as a controlled
A/B experiment without separately preparing and verifying those conditions.

The comparison also does not hide identifying text inside task or result
content. A result may name its provider, include paths, repeat a job ID or have
a recognizable writing style. Existing Workbench job pages remain available to
the owner. Randomized labels reduce presentation bias; they do not provide
anonymity, access control between owners or a guarantee of an unbiased vote.

## Owner workflow

Open a workspace and choose **Compare results**. Select two completed source
jobs and enter the criterion. **Hide sources and compare** opens the frozen
candidates; choose A, B or tie, explain the choice, then select **Save vote and
reveal sources**. No choice is selected by default. **Saved comparisons** reopens
retained votes and unvoted snapshots. **Open source job** exposes its normal
evidence and separate acceptance controls after reveal.

1. Finish the two jobs and inspect any execution failures before considering a
   comparison. Failed, pending, cancelled, uncertain and timed-out jobs cannot
   be added to make a successful result look better.
2. Enter the criterion before viewing A/B, for example: “Correctly explains the
   boundary condition, cites the supplied code, and states checks not run.”
3. Create the comparison. The service reads both results, freezes their text
   and evidence hashes, and randomly assigns A/B once.
4. Read both candidates. The displayed process check means only that a
   successful process result was observed. **Task correctness remains not
   assessed by this comparison**, even if a source job had a separate owner
   acceptance recorded previously.
5. Choose A, B or tie and provide a nonempty explanation tied to the criterion.
   The vote reveals each label's original job, provider and evidence hashes.
6. Use the result as one review observation. Perform the task's actual checks
   and separate acceptance workflow before treating work as delivered.

A recorded vote cannot be edited. Retrying exactly the same choice and note
returns the original vote and timestamp. A tie is a preference outcome, not a
statement that both answers are correct. Creating many comparisons from the
same jobs is not a collection of independent model trials.

## Service API and embedding

The service is [`workbench/comparisons.py`](../workbench/comparisons.py). It uses
the existing `JobManager` and a trusted synchronous result reader. The
Workbench server must enforce its normal owner authentication and mutation
protections when exposing creation or voting; this Python service does not
authenticate an HTTP request.

```python
from workbench.comparisons import ComparisonManager
from workbench.results import read_result

comparisons = ComparisonManager(
    state_dir / "comparisons",
    jobs,
    result_reader=lambda job: read_result(job, providers),
)
await comparisons.start()
try:
    comparison = await comparisons.create(
        [first_finished_job_id, second_finished_job_id],
        criterion="Correctness, source evidence, and explicit verification limits",
        idempotency_key="parser-review-001",
    )
    # Present only this response to the owner before the vote.
    pending = comparisons.get(comparison["id"])
    # These values must come from an explicit owner action, not an automatic
    # default or a model deciding which provider should win.
    revealed = await comparisons.vote(comparison["id"], owner_choice, owner_note)
finally:
    await comparisons.stop()
```

Start both stores before serving requests. Workbench validates comparison state
before starting the job scheduler, so a corrupt review store cannot cause a
partial startup that dispatches work. Invoke the manager from one event-loop
owner. `start`, `stop`, `create` and `vote` are asynchronous; `get`, `list` and
`summaries` are synchronous. No polling worker or background execution is
created. `summaries()` excludes candidate text, task text and revealed mappings
for compact dashboard polling. `list()` returns full detail views, still hiding
the mapping of every unvoted comparison.

Before a vote, a detail view contains:

```json
{
  "id": "comparison-<generated-id>",
  "comparison_id": "comparison-<generated-id>",
  "status": "awaiting_vote",
  "project_id": "selected-project",
  "task": "The identical recorded task",
  "timeout_seconds": 60,
  "criterion": "Correctness and source evidence",
  "created_at": 1791910000.0,
  "voted_at": null,
  "vote": null,
  "candidates": [
    {"label": "A", "text": "First frozen result", "checks": [
      {"name": "Process completion", "status": "passed"},
      {"name": "Task correctness", "status": "not_assessed"}
    ]},
    {"label": "B", "text": "Second frozen result", "checks": [
      {"name": "Process completion", "status": "passed"},
      {"name": "Task correctness", "status": "not_assessed"}
    ]}
  ],
  "independently_accepted": false,
  "limitations": "Blind presentation only; see the returned full explanation."
}
```

After the vote, `status` is `voted`, `vote` contains `choice` and `note`, and
`voted_at` records the timestamp. `reveal.A` and `reveal.B` contain `job_id`,
`provider_id`, `provider_policy_sha256`, `result_sha256`, `stdout_sha256`,
`stderr_sha256`, `source_status`, `finished_at` and
`independently_accepted_at_capture`. The comparison's own
`independently_accepted` remains `false`. The result hash covers exactly the
displayed UTF-8 text, without trimming or silent truncation. The stdout/stderr
hashes cover the captured job streams; stream contents are not repeated in the
reveal response. The provider hash is the original job's matched policy hash;
provider configuration and credentials are not copied into the comparison.

`evidence_sha256`, revealed after voting, covers the saved comparison context
and its ordered candidate evidence. These hashes detect inconsistent stored
data; they are not signatures, execution attestations or protection against an
owner who can rewrite the private database and recalculate them.

## Persistence, recovery and limits

State is private local SQLite in `comparisons.sqlite3`, with an exclusive owner
lock. The state directory is mode 0700 and database mode 0600. Final symlinks,
non-regular database/lock files and concurrent managers for the same state are
rejected. Preserve this directory with the other Workbench state in backups.

Creation is all-or-nothing: both trusted result reads and validation must
succeed before any comparison is saved. If the second result cannot be read,
the first does not become a partial comparison. Fix the underlying evidence
problem and retry the same create request/key. A successful request retried
with the same key returns the original frozen comparison, even if jobs or
provider configuration have since changed or disappeared. Reusing a key for
different jobs or a different criterion is rejected. Reversing the two job IDs
does not create a different request.

After creation, opening or voting on a comparison uses its captured evidence;
it does not re-read mutable source output. Restarts preserve labels, results
and votes. This makes it a historical snapshot, not a live assertion that the
original files still exist or have unchanged contents. Corrupt stored evidence
fails startup rather than being dropped, repaired silently or recollected from
different output. Inspect and restore the private state before continuing.

Bounds are 100 comparisons, 32 KiB of UTF-8 text per candidate, 512 bytes for the
criterion, 2,048 bytes for the vote note and 128 KiB per stored row. A database
larger than 32 MiB is rejected on startup. Oversized output is rejected instead
of showing an undisclosed excerpt. There is no automatic deletion or vote
overwrite to make room; archive the state deliberately before beginning a new
history. Idempotent retries still work at the history limit.

[`tests/test_workbench_comparisons.py`](../tests/test_workbench_comparisons.py)
checks hidden mappings, exact hashes, reader failure recovery, immutable votes,
source changes and restart behavior, bounds, lock cleanup, state corruption,
and comparison of two real local fixture processes. These tests establish the
service behavior; they do not measure model quality or reviewer accuracy.

## HTTP interface

These implemented routes use the normal owner session, Origin/Host validation
and CSRF token for mutations. Unknown mutation fields are rejected.

- `POST /api/comparisons`: `job_ids` (two strings), `criterion`, and optional
  `idempotency_key`; returns 201 with the frozen comparison.
- `GET /api/comparisons`: summaries without candidate text or mappings.
- `GET /api/comparisons/{id}`: the current public detail view.
- `POST /api/comparisons/{id}/vote`: `choice` (`A`, `B`, `tie`) and `note`;
  returns the recorded vote and reveal.

The browser retains an unresolved create request's key when the dialog closes
and reopens. After a page reload or ambiguous network failure, inspect Saved
comparisons before deliberately starting another one. The service guarantees
idempotency for a reused key, not deduplication of every equivalent new request.

## Installation and troubleshooting

Use the normal [Workbench installation and upgrade](WORKBENCH.md) and rebuild
the UI after source changes. This module adds no packages or model calls. Its
script loads only when the panel opens. Back up its private state with the jobs
and other Workbench state while the service is stopped.

If a job is not selectable, inspect its process status first. If creation fails,
check identical full task text and timeout, unchanged provider policy, successful
retained evidence and the byte bounds above. The job list can shorten task text;
the service compares full stored text. An oversized answer is rejected rather
than silently shortened. If a new button is absent, rebuild assets, restart the
service and reload the page. Never clear history just to retry a lost response.
