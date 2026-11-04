# Compare working strategies without changing the goal

For source-reading tasks, use [read-only strategy feedback](STRATEGY_FEEDBACK.md).
It runs baseline/development/proposal/holdout comparisons through the same
coordinator without linked worktrees. The code-edit workflow described below
still requires worktrees; select the read-only workflow when checkout mutation
or new worktrees are outside the task's scope.

Harness experiments compare a baseline with small changes to how an agent
approaches the same task. They are optional, bounded, host-operated comparisons.
The task, acceptance conditions and permission limits remain the reference
point. A promising report is a reason to inspect a result, not evidence that the
task has been completed correctly.

This is an independent adaptation of the experimental method in
[Google Research Harness²](https://github.com/google-research/harness2).
It uses the existing coordinator and workflow machinery rather than installing
the upstream project. See [design provenance](#design-provenance) for the
reviewed sources and important differences.

The current implementation runs a fixed, host-reviewed plan. It does not ask
a model to generate a new strategy after each result or run an unbounded
self-improvement loop. The parent may use an agent to propose that plan, then
inspect and submit it explicitly.

![Fixed task and baseline, separate strategy trials, explicit selection and learning review](assets/harness-experiments.svg)

## When an experiment is useful

Use an experiment when a repeated failure has a testable explanation: an agent
starts editing before tracing callers, overlooks existing tests, spends too
much context on irrelevant files, or reports a complete review after reading
only selected passages. Write a short candidate strategy addressing that
specific behavior, then compare the resulting work and independently observed
checks.

Keep ordinary bounded execution for tasks where another round of planning and
comparison would cost more than it could recover. Do not equate more agents,
longer instructions or repeated refinement with better results. A strategy
that reliably fixes a parser can be unhelpful for document evidence or an
interactive application.

For example, these are different task contracts:

- Find and quote the line containing a named error. Focused search and reading
  may meet the requirement with little returned data.
- Review every line and identify all instances of that error. Finding one
  correct quotation does not satisfy complete coverage.

The candidate may change how it searches. It may not silently replace the
second contract with the first to appear faster. See
[evidence contracts](EVIDENCE_TASK_CONTRACTS.md) and
[measured evidence output](EVIDENCE_EFFICIENCY.md).

## Keep the comparison interpretable

Start every strategy from the same retained source revision and fixed task.
Keep test commands, acceptance conditions, models, tool ceilings and per-run
limits constant when measuring a change in working instructions. Use fresh
candidate worktrees rather than asking the second strategy to continue from
the first strategy's edited directory.

The retained model setting is the requested model identifier or alias. It does
not prove that the provider served identical weights, routing or infrastructure
for every trial. Record actual model observations when available and keep that
limitation in comparisons made through aliases.

For FCC comparisons, choose a specific approved model alias. The `free` alias
can select different routes, so this small cohort cannot separate the effect
of a strategy from the effect of changing models when using that alias.

The pinned check manifest fixes command arguments, not the bytes of external
checker files, interpreters, installed dependencies or services. The host must
keep those inputs stable and record their versions or hashes when needed;
pinning the candidate's source commit alone does not freeze the test environment.

The unchanged baseline remains a possible outcome. Failure to improve is a
valid result; a successful experiment need not produce a new default strategy.
If two individually useful changes are combined, the combined strategy must
run as its own candidate before selection. Separate successes do not prove that
their combination works.

A model may propose instructions, compare reports or explain a suspected
failure. Those observations do not replace the host's checks or independent
review. Do not allow a candidate to alter the goal, grant itself tools, remove a
required check, lower a coverage gate, edit the comparison's control state or
approve its own promotion.

Git worktrees isolate file changes; they do not sandbox the operating-system
user, credentials, network or external services. Repository instructions and
candidate prompts are still untrusted input. The coordinator's allowed roots
and tools preserve their existing scope and limitations.

## Prepare a native pool and a bounded plan

Complete [native installation](NATIVE_CLAUDE.md) first. Use the reviewed Python
interpreter and an existing coordinator pool whose allowed roots contain the
target repository. If a new pool is needed, initialize it explicitly:

```bash
python3 bin/coordinator-workflow --state-dir /ABSOLUTE/PRIVATE/POOL init \
  --backend claude-native --auth subscription \
  --allow-root /ABSOLUTE/PROJECT --max-running 2
```

All `/ABSOLUTE/...` paths below are placeholders. Substitute a real clean Git
repository and a trusted test interpreter. Save the reviewed plan in a private
file outside worker-editable paths, for example `experiment.json`:

```json
{
  "workflow": {
    "task": "Fix the reproducible empty-record parsing defect in src/parser.py. Preserve the public API and add a regression test. Do not modify Git history, CI protections or the acceptance conditions. Report exactly what was checked.",
    "workdir": "/ABSOLUTE/PROJECT",
    "acceptance_criteria": "An empty record is rejected with the documented exception. Existing valid records still parse. The regression and existing tests pass. Independently review every changed file and report unresolved findings.",
    "implement_model": "sonnet",
    "review_model": "sonnet",
    "implement_tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"],
    "review_tools": ["Read", "Glob", "Grep"],
    "implement_skills": [],
    "max_rounds": 1,
    "max_jobs": 2,
    "max_turns": 12,
    "per_job_timeout": 240,
    "total_timeout": 600,
    "checks": [{
      "id": "parser-tests",
      "argv": ["/ABSOLUTE/PROJECT_PYTHON", "-B", "-m", "unittest", "discover", "-s", "tests"],
      "timeout_seconds": 120,
      "required": true
    }]
  },
  "variants": [{
    "id": "trace-before-edit",
    "instructions": "Before editing, trace the parser's callers and exception contract, then write a regression for the empty-record case. Reuse existing validation helpers where they match the required behavior."
  }],
  "repetitions": 2,
  "max_jobs": 8,
  "total_timeout": 2400
}
```

This is an example for a Python repository with an actual empty-record defect
and unittest tests, not a universal task or coverage policy. Replace the task,
paths and checks together. Required check commands are trusted host policy;
do not execute a command copied blindly from an agent report or an external
repository. Use the normal [strict coverage gate](examples/repository-maintenance/README.md)
if it is part of the project's acceptance requirements.

The plan adds the unchanged baseline automatically. With one variant and two
repetitions, the example schedules four workflows. Each workflow reserves up to
two jobs, so the outer limit is eight jobs. These include implementation and
independent review; larger inner limits also account for allowed repair work.
They are maximum reservations, not a promise that every job will run.

The schema contains:

- `workflow`: the normal [workflow specification](CODE_WORKFLOWS.md), including
  optional `implement_skills` for the baseline's allowed skill selection.
- `variants`: one to five named strategies. Each has `id` and short
  `instructions`; optional `skills` and `only_tools` must remain within the
  workflow's selected skills and implementation-tool ceiling. IDs start with
  a lowercase letter and contain only lowercase letters, digits and hyphens,
  up to 40 characters. `baseline` is reserved.
- `parents`: an optional field on a variant naming earlier variants that
  motivated a composition. The composition still needs its own instructions
  and full trial; it is not inferred to have passed from its parents. At most
  two distinct existing parent IDs are allowed.
- `repetitions`: one to three trials of each strategy, including the baseline.
- `max_jobs`: two to 180 total reserved workflow jobs. It must accommodate
  `(variant count + 1) × repetitions × workflow.max_jobs` at creation.
- `total_timeout`: one to 86,400 seconds from experiment creation.

Each variant's instructions must be nonempty and at most 2,048 UTF-8 bytes.
Instructions plus selected skill context must fit 16 KiB per strategy, including
the baseline's skill context. These are not aggregate limits across trials.
Reducing a variant's tools or selected skills changes that part of its
working strategy; it never expands the baseline's authority. The task, checks,
models and workflow budget remain shared. A permitted tools list cannot prove
that arbitrary free-form instructions are semantically harmless; review the
plan before creation.

The source checkout must be clean. Creation pins its repository identity,
commit and tree; an optional workflow `base_commit` chooses an exact local
commit instead of current `HEAD`. The backend configuration and selected skill
hashes are retained too. A changed source object, backend or skill does not
silently update the experiment to use new bytes.

An agent can propose a compact plan using a prompt such as:

> Read the fixed task and the supplied failure evidence. Propose at most two
> short alternative working instructions. Keep the goal, acceptance criteria,
> models, tests, permissions and resource ceilings unchanged. Identify which
> observation motivates each change. Do not run work, edit policy, claim a
> winner or include the whole transcript. Return proposals for host review.

Proposal generation remains outside the experiment controller. Count its
resource use separately; do not describe it as a free step.

## Create, run, inspect and select

Run commands from this harness checkout:

```bash
python3 bin/coordinator-experiment --state-dir /ABSOLUTE/PRIVATE/POOL create \
  --spec /ABSOLUTE/PRIVATE/experiment.json --key parser-strategy-v1
python3 bin/coordinator-experiment --state-dir /ABSOLUTE/PRIVATE/POOL status \
  EXPERIMENT_ID
python3 bin/coordinator-experiment --state-dir /ABSOLUTE/PRIVATE/POOL run \
  EXPERIMENT_ID --wait-timeout 2400 --poll-interval 1
```

Replace `EXPERIMENT_ID` with the returned identifier. `create` records the plan;
it does not execute a model task. `run` drives the fixed plan. For a host that
already has its own event loop, `advance EXPERIMENT_ID` performs the next
transition and returns control. `list --limit 20` lists recent experiments.
The list limit is one to 20.

Trial order is deterministic: baseline, each variant in plan order, then the
same sequence for the next repetition. Workflows run sequentially within the
experiment. This avoids sharing edited source between strategies but is not
randomized or blinded evaluation; time-varying provider behavior can still
confound a comparison.

Creation with the same key and same input recovers the existing experiment.
Reusing the key with different input is rejected. The manifest must be a
regular UTF-8 JSON file of at most 128 KiB; symlinks and duplicate JSON keys are
rejected. Keep private evidence and control state outside the project.

The controller stops at `awaiting_selection` after the planned trials.
Inspect the trial and workflow records, retained source, checks and reviews.
A completed process, a ready workflow and a preferable strategy are different
conclusions. Keep failed, timed-out and incomplete trials in the comparison.
Status includes source identity, strategy context bytes, limits, reservations,
observed job use and per-trial workflow/candidate references. It does not put
full transcripts into the summary.

Record a host decision naming every observed trial, including failed ones.
For the complete four-trial example above:

```bash
python3 bin/coordinator-experiment --state-dir /ABSOLUTE/PRIVATE/POOL select \
  EXPERIMENT_ID --decision keep_baseline \
  --rationale "Both strategies passed the required checks; the variant did not show a repeatable advantage." \
  --evidence-id trial-1 --evidence-id trial-2 \
  --evidence-id trial-3 --evidence-id trial-4
```

The other decisions are `insufficient_evidence` and `select_variant`. The latter
also requires `--variant VARIANT_ID`, and every planned repetition of that
variant must be `ready`. Selection verifies retained child contracts and check
evidence; missing or changed evidence is not repaired by replaying checks.
`keep_baseline` means no strategy promotion, not that the baseline solved the
task. These are explicit host conclusions,
not a model-computed score or an automatic best-strategy function. Evidence
identifiers establish the decision's references; they do not make prose in the
rationale true or turn the selection into independent acceptance.

The selection is retained once. Retrying identical arguments returns it;
changing the decision or rationale is rejected. An incomplete, cancelled,
halted or uncertain experiment cannot be selected as though it had completed
all planned trials.

Stop further progress when needed:

```bash
python3 bin/coordinator-experiment --state-dir /ABSOLUTE/PRIVATE/POOL cancel \
  EXPERIMENT_ID
```

Cancellation follows existing workflow and job semantics. It cannot undo an
external effect that already occurred. Reuse the original experiment and
inspect its state after an uncertain response instead of creating another one
with a different key.

`run` exits 0 at `awaiting_selection` or `selected`; this is not a successful
delivery assertion. Other stopping states and invalid operations exit 2.
Interrupting the driver exits 130 and can leave work live: inspect the same ID
before resuming or cancelling. A driver `--wait-timeout` expiration also does
not cancel a trial or extend the saved experiment deadline. `run` writes
progress changes to stderr and its final JSON status to stdout.

The controller neither installs the selected strategy nor commits, pushes,
merges or deploys code. Inspect the result and follow the existing
[delivery workflow](DELIVERY_WALKTHROUGH.md) for separately authorized
publication and installation.

## Reproduce the synthetic tariff-window pilot

First configure and check the native workspace profile **in the harness
checkout from which you will run this pilot**:

```bash
python3 bin/setup --backend claude-native --auth subscription --profile workspace
python3 bin/doctor --backend claude-native --auth subscription --profile workspace
```

Setup creates the checkout's private `mcp.workspace.json` and native
installation record. A fresh clone or worktree does not inherit these files
from another installation. Continue only when the workspace doctor passes,
including its isolated native authentication check. See
[native authentication](NATIVE_CLAUDE.md#authentication-and-model-selection)
if an ordinary `claude auth status` succeeds but doctor does not.

The checked-in [fixture builder](../evals/strategies/prepare.py) creates a tiny
Git repository with a function that mishandles windows crossing midnight, a
separate host checker and an experiment specification. It uses only Python and
Git. Choose a new output directory whose parent already exists:

```bash
python3 evals/strategies/prepare.py \
  --output /ABSOLUTE/PRIVATE/tariff-strategy-pilot \
  --model sonnet --repetitions 2
```

Preparation makes **no model calls** and refuses to overwrite an existing
cohort. It returns the exact repository, specification and state-directory
paths. Use those returned paths in the next commands:

```bash
python3 bin/coordinator-workflow \
  --state-dir /ABSOLUTE/PRIVATE/tariff-strategy-pilot/pool init \
  --backend claude-native --auth subscription \
  --allow-root /ABSOLUTE/PRIVATE/tariff-strategy-pilot/repo
python3 bin/coordinator-experiment \
  --state-dir /ABSOLUTE/PRIVATE/tariff-strategy-pilot/pool create \
  --spec /ABSOLUTE/PRIVATE/tariff-strategy-pilot/experiment.json \
  --key tariff-strategy-pilot-v1
python3 bin/coordinator-experiment \
  --state-dir /ABSOLUTE/PRIVATE/tariff-strategy-pilot/pool run \
  EXPERIMENT_ID --wait-timeout 1800
```

The final command makes real model requests using the configured native Claude
account. It is not a dry run. The default pilot plans four workflows, with up
to eight implementation/review jobs: two baseline trials and two
`boundary-first` trials. It adds no adaptive proposer call. To use a different
approved native model alias, pass `--model opus` or `--model haiku` during
preparation; it is held constant across all trials.

The checker evaluates all 13,824 combinations of integer hour, start and end
within 0–23. Windows include their start and exclude their end; equal endpoints
mean an empty window. The checker is outside the candidate repository, so an
ordinary candidate edit does not alter its expected results. This placement
does not sandbox a worker with the same operating-system account.

Inspect the candidate and independent review as well as the exhaustive check.
The checker establishes behavior for this explicitly bounded input domain;
it does not assess arbitrary Python code, unseen input types or general
strategy quality. Record the observations using `select` only after reviewing
all four trials. A small synthetic pilot cannot establish that the variant is
better than the baseline or replace the broader evaluation described below.
The [dated validation record](VALIDATION.md#2026-10-20--bounded-strategy-experiments)
separates deterministic fixture checks, prelaunch failures and any live model
evaluation actually completed.

## Native Claude, FCC and initial context

A native-only installation can use one Claude Code CLI parent to operate the
host-side comparison while separate Claude Code CLI sessions execute and
review work. It uses the existing Python coordinator on macOS or Linux.
Neither FCC, OpenCode, agy, Workbench nor another model provider is required for
that installation. Follow [native setup](NATIVE_CLAUDE.md) for supported Python
versions, process-control features and Claude authentication.

An FCC pool uses its existing selected backend and model admission rules.
An experiment does not install a provider, change the default route, start a
local model or silently switch an account when a run fails.

Keep candidate instructions short and concrete. Pass source paths and the
particular observations that motivate a change; do not insert this manual,
the upstream research paper or an entire prior transcript into every worker.
The existing [context policy](CONTEXT_BUDGET.md) and explicitly selected
[skills](SKILLS.md) still apply. A byte limit on custom instructions is not a
claim about total model tokens, tool schemas or the provider's hidden context.

## Account for the whole experiment

Count the baseline, unsuccessful candidates, repair attempts, reviews and any
model calls used to propose or compare strategies. A timeout or rejected result
is still an attempted use of resources. Missing token or monetary measurements
mean unknown, not zero.

When a parent uses separate model calls outside the experiment controller to
draft instructions or reflect on results, include those calls in the broader
evaluation ledger. A controller cannot measure calls it never observes. A
saved job limit is an execution bound, not a complete billing report or an
estimate of how many internal provider requests occurred.

Inspect uncertain execution before trying another candidate. A new strategy
name or idempotency key does not make an unresolved launch safe to repeat.
Use the normal [workflow recovery rules](CODE_WORKFLOWS.md) for incomplete
acknowledgements, cancellation and retained evidence.

## Retain useful lessons without inflating every prompt

The result of an experiment is local evidence about a particular task,
revision, environment and strategy. Reusing it on another task is a hypothesis.
Preserve the baseline, candidate instructions, actual checks, failures and
limitations when considering a lesson.

Use the existing [learning-review workflow](LEARNING_REVIEW.md) to inspect a
small set of those observations against relevant existing guidance. Ask for
one of its existing outcomes: propose a new scoped lesson, absorb a useful
addition into existing guidance, or drop a weak or redundant observation.

For example:

> Compare the supplied baseline and candidate records for this fixed parser
> task with the existing parser-work skill. Identify the exact behavior that
> changed and which independent checks support it. Include failed attempts and
> applicability limits. Propose at most one short lesson, extend an existing
> lesson if appropriate, or explain why no reusable change is justified. Do
> not edit instructions or treat a worker's self-report as verified evidence.

A useful retained lesson identifies its trigger, action, source revision,
supporting checks and cases where it does not apply. Do not turn one good
example into a universal confidence score. Verification of historical receipts
does not prove current behavior.

Learning review produces a draft. It does not install a skill, alter future
prompts, create a verified-memory receipt, accept a candidate or publish a
change. The parent independently reviews the proposed lesson and uses the
ordinary authorized repository workflow to persist it. Later tasks explicitly
select only the relevant guidance.

## Evaluate the method before making it routine

Compare at least three approaches on a fixed task set:

1. The current bounded workflow with its existing review.
2. Additional ordinary attempts with review, under the same overall allowance.
3. Strategy adaptation, including the baseline and all proposal, execution,
   repair, comparison and review calls.

Reserve a separate task set before writing strategy changes. Do not repeatedly
tune against those held-out tasks and then describe their scores as an
independent test. Include more than one task family, such as a reproducible code
defect, a constrained refactor, a documentation correction and a source-evidence
task. Keep task goals and host check definitions unchanged throughout a
comparison.

Record successful deliveries, failed checks, unsupported verification claims,
elapsed time and whatever resource measurements are actually available.
Measure at comparable total budgets; matching the number of worker runs while
omitting editor and reviewer calls is not an equal-cost comparison. Repeat
trials when feasible because model outputs can vary. Report missing runs and
errors rather than selecting only favorable examples.

Distinguish controller tests from model evaluations. Deterministic tests can
show that a goal stays fixed, a failed candidate remains visible, a budget is
enforced and a baseline can be retained. They do not demonstrate that a live
model writes better code or that adaptation is more effective than another
ordinary attempt.

## Troubleshooting

**The pilot fails before contacting a model.** Run the native workspace setup
and doctor commands above in the exact harness checkout and process
environment used by the pilot. A missing `mcp.workspace.json` is an
installation/configuration failure, not a poor strategy or model answer.
Retain those failed attempts in the execution record without assigning a model
quality score to them.

**Ordinary Claude reports a login, but native doctor rejects authentication.**
Personal or project Claude settings may supply an alternate endpoint or token.
The native harness deliberately ignores those routing settings and checks
first-party authentication in its isolated worker environment. Follow the
[direct native login instructions](NATIVE_CLAUDE.md#authentication-and-model-selection)
and repeat doctor. Do not copy a routing token into an experiment manifest or
present it as a native subscription credential.

**The workdir or pool is rejected.** Use an existing coordinator pool, the same
reviewed interpreter and a project inside its allowed roots. Check that the
source repository and requested revision are available. Do not point a new
pool at an active installation's database with different runtime settings.

**The plan is rejected.** Check field names, variant identifiers, earlier
parent references, instruction sizes and numeric bounds. A variant may narrow
selected tools and skills but cannot add capabilities outside the common
workflow. Check both the outer job limit and each workflow's reservation.

**A run reaches its budget or deadline.** Inspect all retained trials, including
failures. A larger waiting timeout cannot expand the saved experiment budget.
If another experiment is justified, record a new reviewed plan and include the
earlier failed or incomplete work when assessing total cost.

**A trial passes, but its report overstates verification.** Keep factual checks,
review coverage and the worker's narrative separate. Do not accept the whole
report because one quotation or one test is correct. Preserve the discrepancy
as evidence when reviewing the strategy.

**A combination looks better on paper.** It remains an untested proposal until
its own full trial runs. Parent links describe provenance; they are not inherited
test results.

**A lesson is not appearing automatically on the next task.** This is expected.
Use learning review, inspect the draft and explicitly select approved guidance
for later work. There is no global automatic instruction injection.

**Results vary or all variants fail.** `insufficient_evidence` is a useful
outcome. Investigate the shared task, fixture, environment and checks before
attributing a difference to the strategy. Preserve the original acceptance
conditions when deciding what to try next.

## Design provenance

The reviewed upstream source is Google Research
[Harness² at commit `1cfe254e8d25b15f37048c3730134686abe60335`](https://github.com/google-research/harness2/tree/1cfe254e8d25b15f37048c3730134686abe60335),
with the [research paper, version 1](https://arxiv.org/html/2610.14224v1).
Its local refinement loop proposes harness edits, compares executions and
composes improvements without updating model weights. Reflection carries
experience between tasks.

“Grader-free” refers to the refinement mechanism's comparison of executions;
it is not a guarantee of factual correctness or complete task coverage.
The paper reports a selection failure where a 55-point result was chosen even
though a 95-point result was available. Reported aggregate benchmark gains
therefore do not establish improvement for every task or unlimited improvement
through additional rounds.

The upstream
[`k=1` refinement path](https://github.com/google-research/harness2/blob/1cfe254e8d25b15f37048c3730134686abe60335/harness2/core/recursion.py)
already involves four task executions and three editor sessions, with reflection
in addition. Its
[final selection](https://github.com/google-research/harness2/blob/1cfe254e8d25b15f37048c3730134686abe60335/harness2/core/selection.py)
does not guarantee that the original execution remains among the final
candidates. This harness preserves baseline eligibility and retains independent
acceptance as a separate step.

We reuse the experimental idea, not the upstream runtime, broad self-editing
authority or benchmark claims. No upstream package, background optimizer,
automatic global memory promotion or new browser JavaScript is needed.
