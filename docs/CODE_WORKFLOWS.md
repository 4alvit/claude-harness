# Durable code delivery workflows

Code workflows compose the existing coordinator's isolated workers into
implementation, verification, review and repair stages. Each stage starts with
a fresh model context and an explicit code version. The workflow record keeps
the current phase, job identities, candidates, outstanding review findings and
remaining budget in the coordinator's SQLite database.

Use the host-only [coordinator-workflow CLI](../bin/coordinator-workflow).
Workflow manifests contain executable verification commands and therefore
belong to the trusted parent. Do not generate and execute a manifest from an
untrusted worker response. Ordinary workers cannot invoke this CLI through
their inherited run environment. This guard and the workspace roots are scope
controls, not a sandbox against programs running as the same OS user.

## Prepare and start a workflow

Use a clean Git checkout and the reviewed Python interpreter. Replace every
example path with an existing absolute path. The commands below assume the
harness is installed and its dedicated proxy is ready. They do not provision
accounts or install services. The complete [seven-step walkthrough](examples/code-workflow/README.md)
resolves a checked-in manifest template, establishes an expected failure, and
shows the exact evidence to inspect after a live run.

```bash
COORDINATOR_PYTHON="$(command -v python3)"
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool init \
  --allow-root /absolute/project
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool create \
  --spec /absolute/private/workflow.json --key fix-intervals-v1
```

`init` records the pool's absolute harness/interpreter paths and workspace roots.
The shell variable `COORDINATOR_PYTHON` selects an executable for the new pool;
it is not a harness environment setting. For an existing pool, use its recorded
runner interpreter, which can differ from the FCC environment selected by
`FCC_PYTHON`. Never delete state or reinitialize with a different Python to
bypass a configuration mismatch; inspect the [startup policy](TROUBLESHOOTING.md#shared-clients-report-a-different-startup-policy).
`create` saves the specification without starting a worker. Identical retries
reuse the same workflow ID; a different specification
under the same key is rejected.

The JSON object requires `task` (up to 16 KiB UTF-8), `workdir`,
`acceptance_criteria` (up to 4 KiB UTF-8) and `checks`. Optional fields are
`implement_model` (default `north`), `review_model` (default `nemotron`),
`implement_tools` (optional exact workspace tool subset; omission keeps the
workspace catalog),
`review_tools` (optional subset of `Read`, `Glob`, `Grep`; defaults to all three),
`max_rounds` (1–5, default 3), `max_jobs` (2–10, default 6), `max_turns`
(1–100 per job, default 20), `per_job_timeout` (0.1–7,200 seconds, default
600), and `total_timeout` (1–86,400 seconds, default 3,600). Unknown keys,
nonfinite numbers and invalid types are rejected. The deadline starts at
creation, including time spent waiting for the driver or queue.

`checks` contains 1–16 objects, at most 32 KiB combined after normalization:

- `id`: unique identifier, 1–64 ASCII letters/digits/underscore/dot/hyphen,
  starting with a letter or digit.
- `kind`: descriptive identifier with the same syntax; defaults to `cli`.
- `mode`: `execute` (default), `manual` or `skip`.
- `argv`: 1–128 nonempty strings for `execute`; absent or empty otherwise.
  Arguments are passed directly to a process without implicit shell expansion.
- `timeout_seconds`: greater than zero and at most 3,600; default 60.
- `required`: Boolean, default `true`.

At least one required executed check is necessary. Total captured stdout and
stderr is limited to 256 KiB across a stage's checks; exceeding the allowance
fails the command and stops its process group. Use assertions in the configured
commands, not a successful process launch, as the actual task checks. A full
[synthetic example](examples/code-workflow/README.md) includes an independent
oracle and an expected failing baseline.

Use the returned ID in place of `WORKFLOW_ID`:

```bash
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool run WORKFLOW_ID
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool status WORKFLOW_ID
```

`run` drives transitions and prints compact progress to stderr and its final
JSON checkpoint to stdout. It exits zero only for `ready`; other terminal
results and an expired local wait return 2. Its `--wait-timeout` defaults to
3,600 seconds and limits how long the driver waits; it does not extend the
persisted workflow deadline. A check already executing in `advance` has its own
bounded timeout. `--poll-interval` defaults to one second. Interrupting the
driver preserves saved jobs; explicitly `cancel` the workflow to request their
cancellation.

## Stages and evidence

1. An implementation worker edits an isolated Git worktree. Process completion
   and a successful report make its output eligible for inspection, not accepted.
2. The host captures a code candidate containing the actual file changes and a
   Git commit/tree identity. Review and repair stages use fresh worktrees of
   that candidate. They do not accidentally return to the original base commit.
3. Host-configured commands check that candidate in a separate checkout. Each
   receipt records command identity, candidate identity, outcome and bounded
   output evidence. A command that changes the candidate cannot validate the
   original version.
4. A separate read-only worker reviews the candidate and returns a bounded
   structured verdict. Findings have stable IDs; a later approval must account
   for prior findings. Malformed, truncated or mismatched reports cannot approve
   the candidate.
5. Necessary repairs receive the candidate, current findings and compact check
   results. The workflow stops when checks and review agree, a budget is
   exhausted, progress stalls, cancellation is requested or an outcome becomes
   uncertain.

`ready` means the configured checks passed and the review contract was satisfied.
It remains `independently_accepted: false`: commands can be incomplete and a
reviewer can be wrong. The trusted parent still assesses acceptance evidence.
No workflow command merges, pushes, deploys or records a verified-memory
acceptance automatically.

The reviewer uses the existing reporting tool. Its `summary` contains a JSON
object of at most 1,800 UTF-8 bytes with exactly `candidate_id`, `verdict`
(`approve` or `request_changes`), `findings`, and `resolved_findings`.
There are at most six findings, each with `id`, integer `priority` (0–3),
`title` and concrete `evidence`. A finding retained in the next review keeps
its ID and title; every previous finding must remain open or appear in
`resolved_findings` as an object with `id` and concrete correction `evidence`.
Approval requires zero open findings. The normal report's
`outcome` describes completion of the review itself; `succeeded` can accompany
`request_changes`.

Choose checks for the actual task. For a CLI change, exercise its real process,
exit code and output files. For a UI change, use an authorized browser fixture
and check relevant viewport boundaries. For a regression, establish that the
check detects the original defect. A manifest's descriptive check kind does
not create those assertions or prove their coverage. A manual or skipped check
is never a passing executed check.

## Recovery and cancellation

Individual stages can also consume a captured candidate without a complete
workflow. Run `capture JOB_ID` on a completed successful workspace edit, then
`candidate CANDIDATE_ID` to inspect and revalidate the returned ID. Pass it as
`candidate_id` to `harness_submit`, retaining the original allowed `workdir`.
Both read and edit stages receive fresh worktrees. Text-only `handoff_from`
continues to transfer observations separately; it does not copy code.

Candidates support owned regular files, additions and deletions. Limits are
10,000 files, 8 MiB per file, 64 MiB total, and a 90-second nested snapshot or
materialization operation budget. Symlinks, hard links, submodules, unresolved
index conflicts and tracked private runtime/account files are rejected.
Ignored files and untracked private runtime paths are not transported. A job
scoped to a repository subdirectory cannot capture changes in sibling paths.

The original allowed checkout may advance after capture. The retained completed
edit worktree, its run evidence, repository identity and snapshot objects must
remain intact. Git refs under `refs/harness/candidates/` keep private transport
commits reachable; these commits are intentionally unsigned and must not be
pushed as delivery history. Integrate the reviewed file changes explicitly and
create normal signed commits through the project's publishing procedure.

```bash
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool list
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool advance WORKFLOW_ID
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool cancel WORKFLOW_ID
```

`advance` performs one durable transition. After a parent or driver restart,
use `status` and then `run` on the same ID. Saved job IDs and idempotency keys
recover the existing work rather than launching it again. A persisted check
launch intent without a trustworthy terminal receipt is uncertain and cannot
be replayed automatically. Inspect retained evidence and external state before
starting a deliberately new workflow.

There is no installed workflow daemon. A running CLI driver advances the
workflow; existing MCP clients continue servicing the underlying job queue.
Restarting a model conversation does not erase the durable workflow record.
Preserve the whole coordinator state directory, retained job worktrees, Git
objects and run evidence together when backing up or relocating an installation.

## Context and cost boundaries

Use `implement_tools` to limit each implementation/fix worker to the actual
task. An existing-file patch often needs only `Read`, `Edit` and `Bash`; a task
creating new files may also need `Write`. Review workers retain the read-only
workspace tools. The host check manifest cannot expand either worker's tools.
When the diff and file paths identify all relevant code, `review_tools: ["Read"]`
can keep a small review focused. The reviewer uses host receipts for historical
command execution and checks the resulting code against functional criteria.

The parent MCP catalog retains five tools. Only an optional `candidate_id`
field is added to `harness_submit`; workflow manifests and schemas are loaded
through the host CLI when needed. The shared `CLAUDE.md` is unchanged. No worker
inherits a coordinator's full conversation, all skill packs or historical logs.

Workflow budgets bound rounds, submitted jobs, per-job turns, per-job timeout
and total elapsed time. The host propagates the persisted absolute deadline to
queued jobs and the runner's `run --deadline UNIX_TIMESTAMP` option. An expired
job cannot launch, preflight cannot reset the budget, and the actual worker
timeout is capped by the remaining time. This option accepts a finite positive
Unix timestamp and is available only for noninteractive runs. Run status records
the configured timeout, `dispatch_deadline` and `worker_timeout_seconds`.
Host checks recheck cancellation and the same deadline after candidate
verification and immediately before process creation; a saved timeout receipt
cannot be replayed as a new check.

Integrity snapshots and process cleanup have separate
finite bounds; the deadline is not a hard real-time termination guarantee.
Job/turn budgets are not exact provider request counts
or aggregate token quotas. Existing per-request context admission, explicit
reviewed routes and the no-paid-fallback policy remain enforced. The optional
tokenizer diagnostics retain their documented provider-encoding limitations.
Different implementation and review routes improve separation, but do not
prove reviewer independence or a general quality advantage for a model.
