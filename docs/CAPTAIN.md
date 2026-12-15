# Captain: bounded goal decomposition and dispatch

The captain is a host-side supervisor that takes **one goal**, plans a small set
of steps, dispatches the workers for those steps itself, reads their retained
evidence, and decides the next action. It closes the loop that a human parent
performs by hand today: plan, submit, wait, inspect, decide, submit again.

The captain does not accept work on the owner's behalf. It never merges, pushes,
deploys, records verified-memory acceptance or widens its own scope. It stops
for a host decision at every point where the existing tools stop:
`ready_for_review` is not independent acceptance.

Related components stay separate: [code workflows](CODE_WORKFLOWS.md) verify one
candidate, [campaigns](CAMPAIGNS.md) repeat one fixed workflow on a schedule,
[Workbench plans](WORKBENCH_PLANS.md) run one owner-approved graph in the browser,
and the five-tool [coordinator](COORDINATOR.md) serves parent clients. The
captain is a fourth host loop over the same job store, not a new executor.

The delta against Workbench plans is narrow but decisive: no browser, no owner
`Run` click between steps, a decider that may retry or replan, and code steps
that reuse the reviewed workflow pipeline. It does not replace plans or
campaigns. Workbench plans stay owner-gated; a captain's equivalent gate is its
private, pre-reviewed specification. A campaign repeats one immutable workflow;
a captain decomposes an unknown goal. No loop inherits another loop's acceptance.

## Why a captain and not more prompts

The existing loops need a human (or an external parent model) for every
transition: choose the next step, judge a report, decide whether to retry. That
is the main cost of unattended work. The captain automates exactly those
transitions inside the harness, where the limits, leases and evidence already
live, instead of exporting them to an unconstrained chat session.

It reuses what is already reviewed:

| Need | Reused component |
| --- | --- |
| Durable job identity, queue, leases | `lib/coordinator_jobs.py` (`Store`) |
| Bounded read/edit worker per step | `Store.submit`, `Store.wait`, `Store.result` |
| Verified code step | `lib/coordinator_workflows.py` (`WorkflowStore`) |
| Candidate identity | `workflow["candidate_id"]` from the code step |
| Trusted host checks | `lib/workflow_checks.py` |
| Single-driver serialization | per-captain `advance.lock` lease |
| Model routing policy | `lib/model_policy.py`, `lib/execution_backend.py` |

## Roles

1. **Planner worker** — one bounded read-only job. Input: goal, acceptance
   criteria, workdir name, allowed step kinds and limits. Output: one JSON plan.
   It cannot choose argv, tools, models, paths or budgets.
2. **Step workers** — one coordinator job per `read` step, one existing code
   workflow per `code` step. Each gets a fresh context and only its own task.
3. **Decider worker** — one bounded read-only job after each terminal step.
   Input: goal, remaining plan, compact step evidence. Output: one JSON decision.
4. **Captain policy** — deterministic Python in `lib/coordinator_captain.py`. It
   validates every model response, charges jobs, applies budget and stagnation
   rules, and owns every state transition.
5. **Host operator** — the only actor that can accept, publish, or resolve
   uncertainty.

Model text is untrusted input. Planner and decider output is parsed with an exact
schema and rejected on unknown fields, duplicate IDs, cycles, oversized text or
any request outside the saved bounds. No model response becomes a command.

```mermaid
flowchart TD
  H[Host: create captain<br/>goal + limits] --> S[(Captain row<br/>SQLite)]
  S --> P[Planning job]
  P --> V{Validate plan}
  V -- invalid --> N[needs_host]
  V -- valid --> Q{Dispatch ready step}
  Q -- read --> R[Read job]
  Q -- code --> W[Code workflow:<br/>implement, checks, review, repair]
  R --> O[Observe result]
  W --> O
  O --> D[Decider job:<br/>continue, retry, replan, ask_host, finish]
  D --> Q
  Q -- no steps left --> A[ready_for_review<br/>host acceptance required]
  D -- uncertain execution --> U[uncertain<br/>never replayed]
```

Only one step runs at a time. One desktop lock and one queue slot per step keep
an unattended loop explainable; parallel steps would give no extra evidence and
would make an uncertain action harder to attribute.

## Prepare, create, drive

Complete the [installation](INSTALLATION.md) and reuse an existing pool. The
commands below are placeholders with the same shape as the workflow CLI.

```bash
"$COORDINATOR_PYTHON" bin/coordinator-captain --state-dir /ABSOLUTE/PRIVATE/POOL \
  create --spec /ABSOLUTE/PRIVATE/captain.json --key release-readiness-v1
"$COORDINATOR_PYTHON" bin/coordinator-captain --state-dir /ABSOLUTE/PRIVATE/POOL run CAPTAIN_ID
"$COORDINATOR_PYTHON" bin/coordinator-captain --state-dir /ABSOLUTE/PRIVATE/POOL status CAPTAIN_ID
"$COORDINATOR_PYTHON" bin/coordinator-captain --state-dir /ABSOLUTE/PRIVATE/POOL brief CAPTAIN_ID
```

Commands: `create`, `run`, `tick` (one transition), `status`, `brief`, `list`,
`cancel`. `create` persists policy only; no worker starts. `run` drives
transitions until a terminal state or its own `--wait-timeout`, and exits zero
only for `ready_for_review`.

The CLI refuses to operate inside a delegated worker environment
(`HARNESS_RUN_DIR` or `CLAUDE_HARNESS_CURRENT_RUN_ID` is set), and the MCP parent
catalog stays at five tools. `harness_capabilities` gains one discovery string,
not a new tool.

The owner [Workbench](WORKBENCH.md) panel has a **New captain** form for a goal,
acceptance criteria, optional model route and explicit limits. It creates a
read-only captain (`allow_code: false`, no host checks; code steps stay in the
CLI) through this same CLI. The detail view shows state, phase, steps and the
recorded decisions, and has **Run captain** and **Cancel captain** buttons that
call `run` and `cancel`. Workbench reads the coordinator pool from the optional
`coordinator_state_dir` field in its `config.json`; without it the Captains
panel reports that it is off. It lists only captains created in Workbench for
that workspace and requires an owner session and CSRF token. Stopping the
Workbench service terminates its child `run` process; a later **Run captain**
resumes from the saved checkpoint under the same lease.

## Captain specification

Exactly these fields; unknown keys, nonfinite numbers and wrong types are
rejected. The normalized specification is fingerprinted with SHA-256 and bound to
the idempotency key; a changed specification under the same key is a conflict.

```json
{
  "goal": "Find one reproducible defect in the retry path, add a regression test, correct it and prove the correction.",
  "workdir": "/ABSOLUTE/PROJECT",
  "acceptance_criteria": "The regression fails before and passes after; required tests pass; a fresh reviewer checks the diff.",
  "checks": [{"id": "project-tests", "argv": ["/ABSOLUTE/PROJECT_PYTHON", "-m", "unittest", "discover", "-s", "tests"], "timeout_seconds": 300}],
  "allow_code": true,
  "max_steps": 4,
  "max_jobs": 14,
  "max_retries_per_step": 1,
  "max_replans": 1,
  "max_turns": 20,
  "per_job_timeout": 600,
  "total_timeout": 3600
}
```

| Field | Rule |
| --- | --- |
| `goal` | nonempty UTF-8, at most 8 KiB |
| `workdir` | existing directory inside an allowed root |
| `acceptance_criteria` | nonempty UTF-8, at most 2 KiB |
| `checks` | optional when `allow_code` is false; otherwise 1–16 host checks in the [workflow schema](CODE_WORKFLOWS.md) with at least one required `execute` check |
| `allow_code` | boolean, default `false`; without it only `read` steps are planned |
| `planner_model`, `worker_model`, `review_model`, `decider_model` | optional reviewed aliases or exact `:free` catalog routes resolved by the pool's backend policy; an exact route keeps its catalog ID; omitted values use that policy's defaults |
| `max_steps` | integer 1–8, default 5; at most two steps in the whole captain may be `code` |
| `max_jobs` | integer 3–40, default 12; with `allow_code` at least 6 |
| `max_retries_per_step` | integer 0–2, default 1 |
| `max_replans` | integer 0–2, default 1 |
| `max_turns` | integer 1–100 per job, default 20 |
| `per_job_timeout` | 0.1–7,200 seconds, default 600 |
| `total_timeout` | 1–86,400 seconds from creation, default 7,200 |

Job charging is conservative and happens **before** a worker starts: one job for
the planner, one per read step, one per decider call, and four per code step
(inner workflow `max_jobs: 4`, `max_rounds: 2`: implement, review and two
possible repairs). Plan changes are charged before they are applied, so a replan
cannot exceed the saved budget. The captain's `total_timeout` caps every job,
its dispatch deadline and each inner workflow's absolute deadline.

## Plan contract

The planner returns exactly this object in the reporting tool's `summary`:

```json
{
  "title": "Reproduce and fix the retry defect",
  "steps": [
    {"id": "locate", "title": "Locate the retry path", "kind": "read",
     "task": "Read the retry module and its tests. Report the exact files, the failing input and the suspected line.",
     "acceptance": "Names concrete paths and one reproducible input.", "depends_on": []},
    {"id": "fix", "title": "Fix with regression test", "kind": "code",
     "task": "Add the failing regression test, then make the smallest correction and run the project tests.",
     "acceptance": "New test fails before and passes after; suite passes.", "depends_on": ["locate"]}
  ]
}
```

Rejected plans: unknown or missing fields, duplicate JSON keys, duplicate IDs,
unknown dependencies, cycles, a step depending on itself, `kind` outside
`read`/`code`, `code` when `allow_code` is false, more steps than `max_steps`,
more than two `code` steps, an ID that is not `[A-Za-z0-9_.-]{1,40}`, a title over
128 bytes, a task over 768 bytes, an acceptance note over 256 bytes, or a plan
that does not serialize within 3,800 bytes (one report summary carries the whole
plan and the reporter caps it at 4,000 characters). A rejected plan stops the
captain as `needs_host`; it is not silently repaired.

A `code` step's inner workflow starts from the workdir's current clean `HEAD`.
Two code steps therefore cannot build on each other's candidate; each produces a
separate candidate that the host integrates in its own order. Plan them as
independent changes, not as a chain.

## Decision contract

The decider returns exactly one object in its report `summary`:

```json
{"decision": "retry", "reason": "The step timed out before writing any file; the same scoped task is still valid."}
```

`replan` adds a `steps` array with the same step schema; it replaces the
not-yet-started steps and keeps the completed ones as evidence. Validation:

- `continue` — at least one pending step remains.
- `retry` — the last step failed, its retries remain, and the saved step is
  resubmitted under a new attempt ordinal.
- `replan` — replans remain and the new steps pass the plan contract, the
  code-step ceiling and the remaining job charge.
- `finish` — the decider claims the remaining steps are unnecessary. The captain
  records the claim and stops as `needs_host`; a model cannot end a goal as
  review-ready.
- `ask_host` — the captain ends as `needs_host`.

A plan or decision report must have outcome `succeeded`, an exact key set and no
duplicate JSON keys. A malformed, truncated or mismatched response ends the
captain as `needs_host`. The decider never sees full transcripts; it sees at most
4 KiB of compact evidence (step state, job/workflow state, report outcome, host
check status, candidate ID, blocker text). The decider is not started when no
decision can change anything: when every step is done, or when a failed step has
no retry and no replan left.

## States

`running`, `ready_for_review`, `needs_host`, `halted`, `uncertain`, `cancelled`.
`cancelling` is a transient state while a live step is asked to stop.

| Phase | Next transition |
| --- | --- |
| `planning` | Submit the saved planner request, or read its result |
| `dispatching` | Submit the first pending step whose dependencies are done |
| `executing` | Observe the active job or workflow; record evidence when terminal |
| `deciding` | Submit the saved decider request, or apply its validated decision |
| `finished` | Nothing; inspect the evidence |

Stop rules:

- All steps `done` → `ready_for_review`, `independently_accepted: false`.
- Plan/decision invalid, a decider `finish` or `ask_host`, a step that exhausted
  its retries and replans, an unmet dependency, or an exhausted job budget →
  `needs_host`. Two consecutive failures with identical evidence also stop here.
- Total deadline passed → `halted`.
- Any job in `uncertain` state, a workflow that is `uncertain` or reports
  `execution_may_be_live`, a missing report after a live process, or a step that
  cannot be observed → `uncertain`. Uncertain work is inspected and resolved by
  the host operator; the captain never replays it.
- `cancel` sets a durable flag, cancels a queued job and requests cooperative
  cancellation of a live job or workflow. It cannot undo effects that already
  happened.

## Evidence

Everything is private state under `<pool>/captains/<captain_id>/` (directories
0700, files 0600): `plan-<n>.json`, `step-<id>/attempt-<n>/request.json`,
`…/evidence.json` and `decision-<n>.json`. Job records stay in their own
directories, and a code step's checks, review bundles and candidate receipts stay
in its workflow directory (`<pool>/workflows/<workflow_id>/`). The captain
records the workflow's candidate ID; it does not copy or re-run those receipts.

`brief CAPTAIN_ID` prints a resume view from the saved specification and
checkpoint only: goal preview, limits, step table, open decisions, last
observation, next safe action. It loads no transcript and starts no work. It
cannot restore reasoning that existed only in an operator chat.

Report claims remain untrusted even when hashes match. A `done` step means "the
process finished and its report passed the report contract", not "the work is
correct". Only host checks, an independent review of a code candidate, and the
owner's own inspection support acceptance.

## Recovery

The SQLite row is authoritative. Submission intents are written before dispatch,
so a lost acknowledgement is recovered by its idempotency key
(`<id>:plan:<n>`, `<id>:<step>:<attempt>`, `<id>:decide:<n>`) instead of a second
job. A code step recovers the same way: the workflow row is read back by key, so
a lost create acknowledgement never produces a second workflow. A duplicate key
with a different payload is a conflict. The inner workflow's absolute deadline
is capped by the captain's at creation and re-checked on recovery.

A queued step is dispatched by a connected coordinator client, exactly as for
ordinary jobs and workflows. Closing every client leaves queued work waiting;
the captain does not install a service or timer.

A crash between charging a job and starting it resumes the same intent. A job
that disappeared after dispatch is not proof that nothing happened: the captain
records `uncertain` and stops. Never delete the pool database, the retained
worktrees or the run evidence to "retry" a captain; inspect the original target
and start a new captain only with a new key and a narrower goal.

Back up the whole pool as described in
[installation](INSTALLATION.md#backups-relocation-and-rollback).

## Authority boundaries

- The captain cannot publish, merge, deploy, change Git history or record owner
  acceptance. `ready_for_review` is the strongest state it can reach.
- `workdir` comes from the host specification, not from model text; `code` steps
  run in isolated worktrees and produce candidates that are not applied
  automatically.
- Host checks are trusted policy. A checks list is never taken from a planner or
  decider response.
- The captain is not an OS sandbox. Workers run with the local user's access;
  allowed roots select workspaces, they do not confine Bash.
- One captain owns its row and its lease. Two drivers cannot advance it: the
  second advance returns `advance_busy` without changing state. A crashed driver
  releases the lease; a live but stalled driver keeps it until it exits.
- A plan or decision response never selects a model, tool list, workdir, profile,
  budget or host check. Those come only from the saved specification.
- The owner Workbench panel is the only HTTP surface. It wraps the same CLI
  behind the owner session and CSRF checks: it creates read-only captains,
  reads status and calls `run` or `cancel`. It has no accept action and no remote
  trigger. Any other trigger must be the operator's own authorized supervisor.

## Prompt for creating a captain

```text
Use the harness on this machine. Read docs/CAPTAIN.md and the authorized goal at
/ABSOLUTE/PRIVATE/goal.md. Prepare /ABSOLUTE/PRIVATE/captain.json with the exact
workdir, the project's real checks and limits no larger than the goal requires.
Do not put credentials in the file.

Create or recover a captain with key release-readiness-v1, then drive it to
ready_for_review, needs_host, halted, uncertain or cancelled. Inspect each step's
job, candidate and check receipts. Never treat a worker report or a decider
reason as acceptance. Publish only what the charter authorizes, from the exact
reviewed revision. Stop on uncertain execution, an exhausted budget or missing
authorization instead of starting a replacement captain to bypass limits.
```

## Validation scope

`tests/test_workbench_captains.py` covers the Workbench panel validation, pool
availability, session/CSRF checks and one-driver run behavior through the real
CLI against a fixture pool; model dispatch is suppressed there too.
`tests/test_coordinator_captain.py` covers specification and plan validation,
budget charging, dependency order, decision handling, stagnation, cancellation,
recovery of a lost submission, recovery of a lost workflow create, and refusal to
replay uncertain work. Provider dispatch is suppressed in those fixtures.
Passing tests show policy behavior, not the quality of a live plan or an
unattended run.
