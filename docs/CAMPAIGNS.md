# Finite campaign scheduling

`bin/coordinator-campaign` schedules repeated [code workflows](CODE_WORKFLOWS.md)
in an existing local coordinator pool. It is a small host-side state machine,
not a new model provider or a general cron service. A native Claude parent can
operate it while the same installed Claude CLI runs separate worker sessions
on that Mac or Linux host. The scheduler uses Python's standard library and
adds no FCC, web server or npm dependency to the native path.

Each attempt runs implementation, explicit host checks, independent read-only
review and bounded repair through the existing workflow engine. **Every
terminal attempt requires an explicit host decision before another starts.**
Neither a ready workflow nor that decision constitutes independent acceptance.
The scheduler never applies a candidate, commits, pushes, merges or deploys.
Use the broader [repository maintenance protocol](REPOSITORY_MAINTENANCE.md)
for those separately authorized operations.

## Prepare a pool and specification

Complete the [native installation](NATIVE_CLAUDE.md) first. Use the same reviewed
Python interpreter, local state directory and allowed workspace roots as the
existing pool. If a pool is needed, initialize it explicitly:

```bash
python3 bin/coordinator-workflow --state-dir /ABSOLUTE/PRIVATE/POOL init \
  --backend claude-native --auth subscription \
  --allow-root /ABSOLUTE/PROJECT --max-running 2
```

All absolute paths below are placeholders. Replace them with an existing clean
Git repository and its reviewed test interpreter. Save the following JSON in a
private file outside worker-editable paths, for example `campaign.json`:

```json
{
  "workflow": {
    "task": "Inspect src/ and tests/ for one reproducible input-validation defect. Add a regression test, make the smallest correction and update affected English documentation. Preserve existing public APIs. Do not modify Git history, remote state, coverage thresholds or CI protections. Report exactly what was checked.",
    "workdir": "/ABSOLUTE/PROJECT",
    "acceptance_criteria": "The regression fails on the original behavior and passes on the candidate. Existing required tests pass. Review every changed file and report unresolved findings. The parent independently checks acceptance.",
    "implement_model": "sonnet",
    "review_model": "sonnet",
    "implement_tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"],
    "review_tools": ["Read", "Glob", "Grep"],
    "max_rounds": 3,
    "max_jobs": 6,
    "max_turns": 20,
    "per_job_timeout": 600,
    "total_timeout": 3600,
    "checks": [{
      "id": "project-tests",
      "argv": ["/ABSOLUTE/PROJECT_PYTHON", "-B", "-m", "unittest", "discover", "-s", "tests"],
      "timeout_seconds": 300,
      "required": true
    }]
  },
  "max_attempts": 2,
  "max_jobs": 12,
  "total_timeout": 28800,
  "interval_seconds": 300
}
```

This is a syntactically complete example for a Python project using unittest,
not a universal test or coverage policy. Adapt `src/`, test commands, constraints
and acceptance criteria to the actual repository. Add the project's other
required checks, including the [strict coverage gate](examples/repository-maintenance/README.md)
when that is the agreed policy. A passing command does not establish test quality
or 80% coverage by itself. Executable checks are trusted host policy; do not run
a manifest copied blindly from a worker's report or an external repository.

The top-level schema requires exactly five fields:

- `workflow`: one valid workflow specification, normalized and frozen at creation.
- `max_attempts`: integer 1–300. Reservations, including failed attempts, count.
- `max_jobs`: integer 2–3,000; it must fit at least one inner `max_jobs` reservation.
- `total_timeout`: 1–2,678,400 seconds (31 days), starting at campaign creation.
- `interval_seconds`: 0–86,400 seconds between a host `continue` decision and
  the next attempt becoming due.

The task, checks, models, tools and outer limits are immutable. The saved
normalized specification has a SHA-256 fingerprint. Reusing a key with the same
specification retrieves the campaign; a changed specification is rejected.
Do not reuse a key to change a goal or to replay uncertain work.

## Run one attempt, inspect, then decide

```bash
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL create \
  --spec /ABSOLUTE/PRIVATE/campaign.json --key validation-maintenance-v1
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL run CAMPAIGN_ID
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL status CAMPAIGN_ID
```

Replace `CAMPAIGN_ID` with the returned ID. `create` only persists policy; it
does not launch a worker. `run` drives transitions until `awaiting_review`, a
pause, a terminal campaign state, or its own wait timeout. Progress goes to
stderr and the final status to stdout. Exit 0 means `awaiting_review` or
`finished`, not that code was accepted or delivered. Other stopping states
return 2. `--wait-timeout` defaults to 3,600 seconds and `--poll-interval` to one
second; neither extends the persisted campaign or workflow deadline.

Inspect the returned workflow, candidate, host command receipts, review findings
and actual changed code. Integrate and publish only through the normal authorized
process. When the current attempt has been inspected, record a host decision:

```bash
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL review CAMPAIGN_ID \
  --workflow-id WORKFLOW_ID --decision continue \
  --notes 'Inspected the candidate and checks; the next attempt is justified.' \
  --evidence /ABSOLUTE/PRIVATE/inspection.json
```

Use `--decision finish` to end the campaign instead. Notes must be nonempty and
at most 1,024 UTF-8 bytes. Provide 1–8 `--evidence` references, each nonempty and
at most 1,024 bytes. References and notes are retained host assertions, not
automatically opened, verified or promoted to accepted memory. Each decision is
bound to the exact workflow ID. Repeating the identical decision is idempotent;
a different replacement decision is rejected.

After `continue`, run again to wait for the next due attempt, or call `tick
CAMPAIGN_ID` from an already authorized external supervisor. `tick` performs a
bounded transition and may execute a workflow's bounded check command. At most
one attempt exists at a time. A late tick starts at most one due attempt;
missed intervals never accumulate or cause catch-up bursts. Every subsequent
attempt still requires another explicit review decision.

## State, budgets and source identity

Campaign state and review history live in the existing pool's SQLite database;
the per-campaign lease lives under its private `campaigns/` directory. A crash
after reserving an attempt or creating its workflow resumes the same persisted
intent/key. A lost workflow-creation acknowledgement cannot create a second
workflow. A lock serializes competing campaign drivers. Keep the whole pool,
retained worktrees and run evidence together when backing up.

The full inner `max_jobs` is charged **before each attempt is created**. Unused
slots are not recycled. For example, two attempts with inner `max_jobs:6`
reserve 12 jobs even if each uses only two. Status separately exposes the actual
workflow `jobs_used`. This deliberately conservative policy prevents restarts or
incomplete evidence from replenishing the lifetime allowance. It counts only
workflows owned by this campaign; separate investigator jobs or other campaigns
need their own outer accounting.

Each workflow deadline is capped by both its reservation window and the fixed
campaign deadline, including after delayed creation/recovery. Pauses, review
time, queue delays and driver downtime consume elapsed time. No active-time,
currency, token or machine-wide resource quota is claimed. Cleanup has finite
overhead; these deadlines are not hard real-time termination guarantees.

The immutable task is repeated against the source checkout's current clean
`HEAD` when the workflow submits its first edit job. A recorded
`observed_source_head` is the earlier reservation-time observation, not a promise
that dispatch used that commit. The actual worker request and candidate bind
the base, commit and tree used. Repairs/reviews within an attempt use that
attempt's retained candidate. Serialize source updates with the parent and
inspect these identities; do not concurrently move the checkout underneath
dispatch. No candidate is automatically applied before the next attempt, and
the scheduler does not invent new tasks or detect that a repository is perfect.
Choose `finish` when there is no justified work.

Status returns the last five attempt records plus a truncation flag; older
history remains in SQLite and the workflows remain inspectable by their IDs.
`list --limit 20` returns compact campaign summaries. No task/check body is added
to every status response or to ordinary worker startup.

## Pause, resume, cancel and failure recovery

```bash
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL pause CAMPAIGN_ID
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL resume CAMPAIGN_ID
python3 bin/coordinator-campaign --state-dir /ABSOLUTE/PRIVATE/POOL cancel CAMPAIGN_ID
```

Pause prevents later campaign transitions and new attempts. It does not kill a
worker/check already executing, recall a submitted job, or stop another connected
coordinator from dispatching that submitted job. Use `cancel` to request active
workflow cancellation, then inspect status until its ownership is reconciled.
Neither command rolls back effects. Resume clears pause without changing any
deadline, counters or task. Terminal campaigns cannot be resumed.

`uncertain` is terminal and cannot be reviewed into success or automatic retry.
Inspect the saved workflow/run and actual target; cancellation can still be
requested while preserving uncertainty. Never drive a campaign-owned workflow
with a second independent host workflow driver. Unexpected advance during
create recovery fails closed. A stale/mixed harness version must be handled
through the normal [upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation).

No timer, service or daemon is installed. Closing the driver preserves state and
already dispatched work, but does not promise future campaign ticks. To operate
for longer than one finite campaign, explicitly authorize a new finite campaign
only after inspecting the previous outcome; this does not erase old budgets or
evidence and must not be used to evade an exhausted authorization.

## Prompt for a native Claude parent

Use this after configuring the pool and reviewing the private specification.
Replace the absolute paths. This is a parent prompt, not worker startup context:

```text
Use the native Claude harness on this machine. Read docs/CAMPAIGNS.md and the
authorized maintenance charter at /ABSOLUTE/PRIVATE/charter.md. Inspect the
reviewed specification at /ABSOLUTE/PRIVATE/campaign.json; do not enlarge its
scope, tools, attempt count, job budget or deadline. Use the existing pool at
/ABSOLUTE/PRIVATE/POOL with its recorded Python interpreter.

Create or recover the campaign with key validation-maintenance-v1. Retain the
campaign ID outside worker-editable paths. Drive the same campaign to its next
review boundary. Inspect the exact workflow, candidate, changed files, required
test receipts and independent review. Never treat a worker's success report as
acceptance. Perform only publication steps authorized in the charter, using
signed commits and the exact candidate revision's required CI and reviews.

Record the evidence and decide continue or finish against the original goal.
If continuing, integrate only independently accepted work before the next
attempt, then drive the same campaign again. Stop for exhausted limits,
uncertain execution, absent authorization or no justified improvement. Never
reset counters, create a fresh campaign to bypass limits, or replay an uncertain
operation. Report completed work, checks not run and outstanding decisions.
```

For an inner `max_jobs: 6`, two attempts need at least 12 reserved slots, five
need 30, and 300 need 1,800. These are ceilings, not promised numbers of merges.
The 31-day maximum deadline still applies. Continuous operation requires an
explicitly authorized outer supervisor and new finite epochs; this CLI does not
renew its own budget or create that supervisor.

## Validation scope

`tests/test_coordinator_campaigns.py` exercises real SQLite/Git state, native job
construction, concurrent ticks, restart/lost-ack recovery, deadlines, reservations,
pause/cancel, review identity and refusal to replay uncertain work. Provider
dispatch is suppressed in these fixtures. Passing them demonstrates scheduler
behavior, not the quality of a live model or a long unattended maintenance run.
