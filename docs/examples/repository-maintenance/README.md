# Worked example: a repository maintenance campaign

Use this pack with the [native Claude installation](../../NATIVE_CLAUDE.md) and
the [campaign guide](../../REPOSITORY_MAINTENANCE.md). It covers a GitHub or
GitLab repository from investigation through verified merge, including repeat
modes. It does not launch a campaign merely by being present in the repository.

## Files and ownership

- [PROMPT.md](PROMPT.md): copyable parent-coordinator instructions.
- [campaign.example.json](campaign.example.json): operator contract template;
  goal, scope, authority, gates and aggregate budgets.
- [checkpoint.example.json](checkpoint.example.json): operator-maintained
  resumable state; references evidence rather than copying transcripts.
- [RESUME.md](RESUME.md): fresh-parent recovery instructions.
- [workflow.native.example.json](workflow.native.example.json): one real
  workflow manifest template for native implementation/check/review/repair.
- [check_coverage.py](check_coverage.py): optional standard-library gate for
  raw coverage.py line and branch counts, each strictly greater than 80%.
- [FORGES.md](FORGES.md): gated GitHub/GitLab publishing and CI commands.

Only the resolved workflow JSON is input to `coordinator-workflow create`.
The contract and checkpoint are **not runtime configuration** and have no
automatic schema enforcement, counters, locking, scheduling or acceptance
behavior. Their `REPLACE_...` and `/ABSOLUTE/...` values are deliberately
unusable placeholders. Review every field before starting.

For enforced finite scheduling, use the separate
[campaign CLI schema](../../CAMPAIGNS.md) around a resolved workflow manifest.
The example contract/checkpoint here still describe the broader parent policy;
do not pass them as campaign CLI configuration.

## Prepare a native parent

Complete native setup/login and the small smoke test in the native guide first.
Use a separate pool from an FCC installation. The example assumes Bash, Git,
the reviewed Python interpreter and Claude CLI; `gh` or `glab` is needed only
for the chosen forge. Install target-repository dependencies through its normal
pinned process. If npm is involved, use direct access as documented in the
[native guide](../../NATIVE_CLAUDE.md#optional-tools-and-workbench).

Copy the contract, checkpoint and resolved per-attempt manifests to a private
campaign directory outside the target checkout. Keep its trusted policy and
evidence outside ordinary worker edit scopes. Fill the contract and record a
trusted SHA-256 digest alongside it, then place that digest in the checkpoint.
Supply this launch instruction to the native Claude parent:

```text
Read /ABSOLUTE/HARNESS/docs/examples/repository-maintenance/PROMPT.md and
/ABSOLUTE/HARNESS/docs/REPOSITORY_MAINTENANCE.md.
Use /ABSOLUTE/PRIVATE/CAMPAIGN/campaign.json as the agreed operator contract
and /ABSOLUTE/PRIVATE/CAMPAIGN/checkpoint.json as the checkpoint.
Verify the charter against its separately retained trusted SHA-256 digest.
Perform the bounded campaign within that authority; save actual evidence.
Use only native Claude workers through the configured harness coordinator.
```

The parent needs access to the existing coordinator MCP configuration and
host CLI commands; use the [native MCP walkthrough](../../NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions).
Do not paste this entire pack into every worker. An investigator can use the
optional `repository-research` recipe; the parent can request `learning-review`
on retained evidence after completion. Neither recipe publishes, accepts work
or automatically changes learned rules.

## Resolve one workflow and its checks

The example check is for **one Python component** using unittest and coverage.py.
It is not a universal build system. For another language/test runner, replace
the host check with the project's trusted equivalent; for multiple components,
add distinct checks. Include the actual lint/type/build and required behavioral
checks as additional manifest entries (maximum 16 total).

Before running, resolve the manifest placeholders, replace task/acceptance text
with one specific change and narrow its tool list. Set the absolute project
Python to an environment containing the project's pinned test dependencies and
coverage.py. Set the checker path to this reviewed file. Create the private
`reports` directory. The check creates a unique child directory per invocation,
prints its path, runs tests, writes JSON and applies the strict gate. Failure
at any step stops that check. Reports from previous candidates are not reused.

For a component whose production package is the `src` directory relative to
the candidate checkout, a minimal **trusted** coverage configuration is:

```ini
[run]
branch = True
source = src
relative_files = True

[report]
fail_under = 0
```

Save it at the resolved private `trusted.coveragerc` path. Adapt `source` to the
complete owned production inventory; ensure never-imported modules appear in
the measured file list. The gate implements the two separate strict thresholds;
`fail_under = 0` prevents coverage.py's combined percentage from being mistaken
for that policy. Record tool defaults/exclusions and any explicit exceptions
before workers edit code. Compare measured files with the trusted inventory.
Configuration and checker hashes must still match before running them.

The check inherits the candidate as its working directory. Dependencies ignored
by Git are not copied into that checkout: use the resolved external environment
and arrange imports/build prerequisites for the candidate. A command that
modifies tracked candidate files invalidates verification. Ignored temporary
build files may be appropriate; never silently accept source modifications by
formatters or generators. Bound test logs to the workflow's output allowance.

Run from the actual harness checkout with filled absolute paths:

```bash
campaign_python=/ABSOLUTE/HARNESS_PYTHON
campaign_pool=/ABSOLUTE/PRIVATE/NATIVE_POOL
campaign_source=/ABSOLUTE/TARGET
campaign_spec=/ABSOLUTE/PRIVATE/CAMPAIGN/attempt-001.json
"$campaign_python" bin/coordinator-workflow --state-dir "$campaign_pool" init \
  --allow-root "$campaign_source" --max-running 2 \
  --backend claude-native --auth subscription
"$campaign_python" bin/coordinator-workflow --state-dir "$campaign_pool" create \
  --spec "$campaign_spec" --key maintenance-attempt-001
```

Use the existing pool's exact interpreter/policy when resuming. Select `api`
instead of `subscription` only if that is the installation's agreed auth mode.
Copy the returned ID into the checkpoint; then run the same workflow:

```bash
campaign_workflow=REPLACE_RETURNED_WORKFLOW_ID
"$campaign_python" bin/coordinator-workflow --state-dir "$campaign_pool" run "$campaign_workflow"
"$campaign_python" bin/coordinator-workflow --state-dir "$campaign_pool" status "$campaign_workflow"
```

These commands stop at readiness or a terminal failure; they do not perform
independent acceptance or publication. Inspect candidate/check/review evidence
before following [FORGES.md](FORGES.md). The workflow's time budget starts at
creation, not at the subsequent `run` command. A new outer attempt gets a new
manifest/key; a resumed or uncertain attempt keeps its existing identity.

## Launch variants

These are example operator limits, not performance estimates. Set a concrete
UTC deadline for every finite campaign/epoch before starting. Retain the
common inner workflow limits: 3 repair rounds, at most 6 jobs, 20 turns per job,
600 seconds per job and 3,600 seconds per workflow. Reserve aggregate jobs for
investigation and extra review; insufficient remaining allowance means stop.
Before each workflow, reserve its maximum jobs plus auxiliary sessions and cap
its `total_timeout` to the remaining campaign/epoch deadline and non-idle
wall-clock allowance. These inner limits are ceilings, not fixed allocations;
lower them when needed or stop if a valid workflow no longer fits. The runtime
does not read or enforce the outer contract. Recheck limits before resuming.

**Two attempts:** use the template's `mode: finite`, `max_attempts: 2`,
`batch_size: 2`, `goal_audit_every_attempts: 2`, `max_agent_sessions: 16`,
`max_active_hours: 8`. Stop sooner on convergence, uncertainty or a blocker.

**Five attempts:** set `max_attempts: 5`, `batch_size: 5`,
`goal_audit_every_attempts: 5`, `max_agent_sessions: 40`,
`max_active_hours: 20`. Checkpoint after every attempt, not only at the end.

**Three hundred attempts:** set `max_attempts: 300`, `batch_size: 5`,
`goal_audit_every_attempts: 20`, `max_agent_sessions: 2400`,
`max_active_hours: 1200`. These are maximum allowances, not a direction to
consume them; choose smaller values for actual risk and resources. A concrete
calendar deadline still takes precedence. All batches share consumed counters.

**Continuous supervision:** set `mode: continuous`, `max_attempts: null` and
provide a real `supervisor` record describing the owner/lock, wakeup trigger,
pause/cancel control and durable store. Add `epoch_max_attempts: 5`,
`epoch_max_agent_sessions: 40`, `epoch_max_active_hours: 8` and an explicit
epoch deadline. Keep lifetime counters and an explicit policy for renewed
resource allowances; renewal must never be inferred from a context reset.
Record each epoch's deadline and starting lifetime totals for attempts, agents
and active seconds in the checkpoint. Derive epoch use from current totals
minus those baselines; do not reset the lifetime counters.
Do not retain the finite campaign's `max_agent_sessions`/`max_active_hours` as
ambiguous epoch values: rename them to explicit lifetime ceilings if wanted,
or state that lifetime ceilings are absent while epoch limits remain mandatory.
Without such supervision, run one bounded epoch and stop. This pack installs
no daemon, timer or background monitoring.

For any variant, a useful final result can be "no justified change", "waiting
for required review" or "budget exhausted". Report the evidence and next action;
do not force a merge or a cosmetic commit to satisfy a numeric target.

## Verification and limitations

The gate returns 0 for passing counts, 1 for insufficient/unmeasured coverage,
and 2 for missing/malformed input or incorrect usage. Its focused tests are:

```bash
python3 -m unittest discover -s tests -p test_maintenance_coverage_example.py -v
```

The tests exercise the gate, not the quality of an arbitrary repository or an
autonomous maintenance campaign. A JSON report is not independent evidence
without the host measurement and candidate identity. No 300-cycle or indefinite
run is claimed. See the guide's [process assessment](../../REPOSITORY_MAINTENANCE.md#improve-the-process-without-moving-the-goal)
for trial design, failure cases and honest limits.
