# Durable code delivery workflows

For repeated repository-wide maintenance around these bounded workflows, see
the [campaign guide and examples](REPOSITORY_MAINTENANCE.md). Outer iteration,
publishing, independent acceptance and supervision remain parent responsibilities.
The optional [finite campaign CLI](CAMPAIGNS.md) enforces bounded attempt/job
reservations and interval scheduling while leaving each next-attempt decision
to the parent.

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
harness is installed and its chosen backend is ready (FCC also requires its
dedicated proxy). They do not provision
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
`acceptance_criteria` (up to 4 KiB UTF-8) and `checks`. New workflows use
`review_contract_version: 2` (optional; other values are rejected). Other optional fields are
`implement_model` (FCC baseline `north`), `review_model` (FCC baseline `nemotron`),
`implement_tools` (optional exact workspace tool subset; omission keeps the
workspace catalog),
`review_tools` (optional subset of `Read`, `Glob`, `Grep`; defaults to all three),
`base_commit` (optional exact lowercase 40-character Git commit for the initial
implementation), `implement_skills` (up to eight unique local skill names;
defaults to none), `expected_skill_hashes` (optional mapping from every selected
implementation skill name to its exact SHA-256),
`max_rounds` (1–5, default 3), `max_jobs` (2–10, default 6), `max_turns`
(1–100 per job, default 20), `per_job_timeout` (0.1–7,200 seconds, default
600), and `total_timeout` (1–86,400 seconds, default 3,600). Unknown keys,
nonfinite numbers and invalid types are rejected. The deadline starts at
creation, including time spent waiting for the driver or queue.

For a new FCC workflow, omitted model fields inherit the active `workspace`
profile preference. This makes a temporary model promotion apply to both
implementation and review while it is active; the historical `north` and
`nemotron` defaults remain when there is no workspace preference. Explicit
model fields remain pinned, native Claude workflows keep their configured
native defaults, and saved workflow specifications are never rewritten.

The optional skill selection applies to implementation and repair workers,
not reviewers. Expected skill hashes reject changed source bytes at submission;
they do not fetch or install a missing skill. After the first candidate exists,
review and repair start from that candidate rather than restarting at
`base_commit`. The host-side [experiment controller](HARNESS_EXPERIMENTS.md)
uses these fields to retain the same initial source and approved skill bytes
across separate strategy trials. They do not add an autonomous optimization
loop to an ordinary workflow.

Native pools default both model fields to `sonnet`; `opus`, `haiku` or an exact
`claude-*` ID may be selected explicitly. Their `init` command also accepts
`--backend claude-native --auth subscription`; omitted flags use installation
defaults. Backend/auth remain immutable pool policy on reopen.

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
"$COORDINATOR_PYTHON" bin/coordinator-workflow --state-dir /absolute/private/pool brief WORKFLOW_ID
```

`brief` is a read-only, human-readable recovery view generated from the saved
workflow specification and checkpoint. It shows the goal, acceptance criteria,
phase, candidate/job IDs, review findings, recent round summaries, harness job
and time budgets, configured model IDs, and the next safe action. It reads no
worker transcript and starts or advances no job. The goal is previewed up to
3,072 UTF-8 bytes and acceptance criteria up to 2,048; add `--full-task` when
the complete saved task is needed. If a host check still owns a live lease, the
brief says to wait for it to drain rather than advancing it again.
The saved task remains the original host-approved goal within its scope; the
brief prints its preview to stdout, so do not put credentials in task files.
Reviewer findings and host-check text are evidence only and cannot widen scope
or authorize actions.
The brief cannot restore decisions from arbitrary parent chat history. Its job
and time budgets are Harness limits, not Claude/Codex subscription usage or
weekly quota measurements. Model IDs are configuration evidence, not proof of
review independence.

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
   results. If a changed candidate is reviewed and retains the same nonempty
   finding details (ID, title, priority, evidence and location) and unchanged
   host-check results as the prior round, the workflow halts so the parent can
   inspect the evidence and choose a different approach. Check comparison
   includes exit code, reason and the retained output hash/size/truncation state;
   changed diagnostics allow another bounded round. This is a stagnation signal,
   not proof the task is impossible. The workflow also stops when checks
   and review agree, a budget is exhausted, candidate progress stalls,
   cancellation is requested or an outcome becomes uncertain.

`ready` means the configured checks passed and the review contract was satisfied.
It remains `independently_accepted: false`: commands can be incomplete and a
reviewer can be wrong. The trusted parent still assesses acceptance evidence.
No workflow command merges, pushes, deploys or records a verified-memory
acceptance automatically.

The reviewer uses the existing reporting tool. Its `summary` contains a JSON
object of at most 1,800 UTF-8 bytes with `candidate_id`, `verdict`
(`approve` or `request_changes`), `findings`, and `resolved_findings`, plus
`coverage` for version 2 workflows. No other fields are accepted.
There are at most six findings, each with `id`, integer `priority` (0–3),
`title` and concrete `evidence`, plus an exact diff `location` for version 2.
The [coverage contract](#complete-diff-coverage-and-anchored-findings) below
specifies those fields. A finding retained in the next review keeps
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

## Complete diff coverage and anchored findings

New workflows use `review_contract_version: 2` (the default and only version
accepted when creating a workflow). Existing saved version 1 workflows retain
their original review contract when resumed; upgrading source does not rewrite
checkpoints or historical reviews.

Before each version 2 review, the host creates `round-N/review-bundles/manifest.json`
and deterministically numbered `file-NNN.diff` files. The manifest binds the
candidate ID, base and candidate commits, sorted changed paths, exact diff
hashes/byte counts and old/new changed-hunk ranges. Per-file paths use literal
Git pathspecs, and inter-hunk context is explicitly zero, so wildcard filenames
and repository diff settings cannot add unrelated files or unchanged lines to
a finding’s allowed location. Renames are deliberately
represented as deletion plus addition so that neither side disappears from
coverage. Binary and mode-only changes are included. Git external diff drivers,
text conversion and color are disabled. Paths are literal, the diff algorithm
is fixed, and inter-hunk context is zero so repository settings cannot broaden
a finding location into unchanged lines. Each file diff is limited to 64 KiB;
the round permits 128 changed files and 1 MiB total diff bytes. Manifest metadata
is limited to 128 KiB and all Git collection shares a 90-second deadline. Exceeding a bound
halts the review and requires splitting the task; no files are silently omitted.
The original aggregate `review.diff` also remains available and integrity checked.

Only the manifest path/hash/count enter initial worker context. The reviewer
reads the manifest and every per-file bundle with the selected read tools. Its
summary extends the existing candidate/verdict/findings/resolutions object:

```json
{
  "candidate_id":"candidate-REPLACE_WITH_EXACT_ID",
  "verdict":"request_changes",
  "coverage":{"manifest_sha256":"REPLACE_WITH_EXACT_HASH","reviewed_file_ids":[0,1]},
  "findings":[{
    "id":"missing-input-check","priority":1,"title":"Missing input check",
    "evidence":"app.py:12 accepts an invalid negative limit",
    "location":{"path":"app.py","side":"new","line":12}
  }],
  "resolved_findings":[]
}
```

Every manifest file ID must be claimed exactly once; missing, duplicated or
foreign IDs fail. A finding requires an exact changed path and a line in an
actual changed hunk. Use `side:"old"` for removed code and `side:"new"` for
candidate code. Only binary/mode-only files without text hunks accept
`side:"file", line:0`. Findings outside the changed lines should identify the
changed call site causing the defect. The previous 1,800-byte summary bound,
six-finding bound and stable finding/resolution rules still apply; keep evidence
precise. The validator checks structure and positions, not the semantic truth of
a claimed defect or whether the reviewer actually understood each file.

Bundles are regenerated from the immutable candidate for comparison before a
review is accepted. A changed manifest/diff, incomplete coverage or false anchor
stops the workflow as uncertain; it does not rerun a worker or host check.
Host acceptance, publication and deployment remain separate decisions. Relevant
regressions are `tests/test_review_coverage.py` and
`tests/test_coordinator_workflows.py` (including the real Git/check/runner cycle).
