# Review evidence for reusable lessons

The `learning-review` recipe asks a worker to compare supplied task evidence
with existing guidance and return one reusable workflow draft, or explain why
the evidence does not justify one. It is a read-only review using `workspace`
with exactly `Read`, `Glob` and `Grep`, a 240-second timeout ceiling and at most
12 turns. It selects only the [learning-review skill](../skills/learning-review/SKILL.md).
Both the native Claude and FCC backends use the existing recipe and frozen-skill
path; this workflow adds no service, model call outside the selected run,
memory store or dependency.

Bounded [harness strategy experiments](HARNESS_EXPERIMENTS.md) can provide
another source of observations. Supply the fixed task and revision, baseline
and variant records, actual checks and failed trials. A selected strategy is
not automatically a reusable lesson; inspect overlap and applicability with
this workflow before persisting new guidance.

A [repeatable synthetic exercise](examples/learning-review/README.md) supplies
the task, input files and separate host checks for either backend.

## Prepare bounded inputs

Name the observations, relevant source ranges and comparison guidance. Supply
only what the worker needs to judge one lesson. Evidence can include a failed
attempt, a successful correction, contradictory checks and a current workflow;
do not turn repeated behavior into proof of correctness. Include the repository,
tested revision, backend/version limits and which checks were actually performed.

When using verified observations, the parent first calls
`bin/harness-memory search --repo /absolute/path/to/project --query TEXT`, or
`harness_capabilities` with `topic: "memory"`, `repo` and `query`. Replace the
path and query with real values. Inspect `invalid` and `validation_limit_reached`
before selecting results. Then pass the selected compact observations and exact
evidence paths in the task. Do not give the worker an entire transcript or ask it
to browse every `.runs` directory. See the [memory API](COORDINATOR_API.md#host-acceptance-receipts-and-verified-memory-search)
for evidence validation and search limits.

A worker claim, a text copy of an acceptance receipt and a fresh hash-validated
search result have different provenance. The review preserves those distinctions;
it neither revalidates receipts by reading them nor creates independent acceptance.
Verified historical evidence does not prove that the current checkout has the
same behavior.

## Submit a review

This MCP example is a template. Replace its path, key and task inputs with real
scoped files before submitting through `harness_submit`:

```json
{
  "idempotency_key": "learning-review-example-001",
  "recipe": "learning-review",
  "workdir": "/absolute/path/to/project",
  "task": "Review notes/observations.md and notes/checks.json against skills/parser-work/SKILL.md for a reusable lesson. These are the complete comparison scope; read only these files. The notes identify the tested revision and validation status. Return your review without writing files.",
  "acceptance_criteria": "Cite the evidence and compared guidance, preserve validation and applicability limits, and return one justified verdict with at most one draft. Report missing or contradictory evidence."
}
```

The configured coordinator backend chooses the model using its existing policy.
`learning-review` is available in native pools because it requires only the
workspace profile. Callers may narrow tools or budgets; they cannot add write
tools, another skill, a different profile/mode or larger budgets to this recipe.

For direct native CLI use, select the same skill and limits explicitly. The
runner does not have a `--recipe` flag:

```bash
python3 bin/harness run --backend claude-native --profile workspace \
  --skill learning-review --only-tools Read,Glob,Grep \
  --timeout 240 --max-turns 12 \
  --workdir /absolute/path/to/project \
  --task-file /absolute/path/to/review-task.txt
```

The paths above are placeholders. Complete setup and authentication for the
selected backend before running. Appending `--dry-run` checks construction and
records context without asking a model to perform the review.

## Interpret the result

The worker returns a `propose-new`, `absorb-existing` or `drop` verdict with its
reasoning. A proposed draft identifies its trigger, action, applicability limits,
source evidence and suggested project-local target. An absorption identifies the
existing compared target and only the suggested addition. A missing comparison
file limits any uniqueness claim; weak or contradictory evidence remains visible.

The draft travels through the normal report, so the worker needs no write tool.
The parent independently inspects its claims and proposed scope. A later edit
may persist an accepted proposal when authorized; use the ordinary repository
workflow, the [skill format](SKILLS.md#what-the-loader-accepts) and appropriate
checks. A learning-review result never installs a skill, grants tools, changes
future prompts or creates a verified-memory receipt by itself. Selection remains
explicit, with source bytes pinned when the next job is submitted.

Automated tests cover recipe admission, frozen source integrity, native runner
construction and the absence of implicit acceptance. They do not establish the
quality of a model's lesson selection; that requires inspecting a real review
against its supplied evidence. The [recorded FCC trials](VALIDATION.md#2026-10-13--selective-ecc-workflows-and-strict-worker-configuration)
illustrate incomplete reviews despite a successful process or worker report.

## Design provenance

The workflow uses original harness instructions informed by ECC v2.2.3, commit
`c05b2d6614f62f6db0047669aa4eefb223d478f9`:

- [Continuous learning v2](https://github.com/affaan-m/ECC/blob/c05b2d6614f62f6db0047669aa4eefb223d478f9/skills/continuous-learning-v2/SKILL.md)
  describes atomic trigger/action/evidence observations and project scope.
- [Learn evaluation](https://github.com/affaan-m/ECC/blob/c05b2d6614f62f6db0047669aa4eefb223d478f9/commands/learn-eval.md)
  motivates overlap checks, extending existing guidance and dropping weak lessons.

The harness retains its own explicit retrieval and independent acceptance model.
It does not import ECC scripts, automatic observation hooks, confidence scoring,
global promotion, background observers or automatic instruction injection.
