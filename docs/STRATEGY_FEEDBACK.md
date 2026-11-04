# Evaluate and improve read-only working instructions

`bin/strategy-eval` compares small instruction changes using the existing
coordinator's native/FCC workers. It provides the read-only counterpart to
[code strategy experiments](HARNESS_EXPERIMENTS.md): every worker receives only
Read, Glob and Grep, and the driver never creates Git worktrees or modifies a
source checkout.

The loop is finite: run a baseline on development cases, ask one fresh worker
for one instruction change, then compare baseline and candidate on held-out
cases. A proposal changes only the instruction text. Task, model, input hashes,
expected answers, tool list and run limits remain fixed. Nothing installs or
promotes a strategy automatically. An unchanged baseline is a valid outcome.

## Prepare and run the complete fixture

Use an installed native workspace profile and an authenticated native Claude
CLI. These commands use the configured account for real model calls; preparation
itself uses only Python and creates no Git repository.

```bash
python3 evals/strategy-feedback/prepare.py --output /ABSOLUTE/PRIVATE/feedback-demo
python3 bin/coordinator-workflow --state-dir /ABSOLUTE/PRIVATE/feedback-demo/pool init \
  --backend claude-native --auth subscription \
  --allow-root /ABSOLUTE/PRIVATE/feedback-demo
python3 bin/strategy-eval --state-dir /ABSOLUTE/PRIVATE/feedback-demo/pool run \
  --spec /ABSOLUTE/PRIVATE/feedback-demo/spec.json --split development \
  --output /ABSOLUTE/PRIVATE/feedback-demo/development
python3 bin/strategy-eval --state-dir /ABSOLUTE/PRIVATE/feedback-demo/pool propose \
  --spec /ABSOLUTE/PRIVATE/feedback-demo/spec.json \
  --report /ABSOLUTE/PRIVATE/feedback-demo/development/report.json \
  --output /ABSOLUTE/PRIVATE/feedback-demo/proposal
```

Inspect `proposal/proposal.json`. To compare that exact instruction:

```bash
python3 bin/strategy-eval --state-dir /ABSOLUTE/PRIVATE/feedback-demo/pool run \
  --spec /ABSOLUTE/PRIVATE/feedback-demo/spec.json --split holdout \
  --proposal /ABSOLUTE/PRIVATE/feedback-demo/proposal/proposal.json \
  --output /ABSOLUTE/PRIVATE/feedback-demo/comparison
```

The default fixture makes six calls: one development baseline, one proposer,
then baseline and candidate for each of two holdout cases. It deliberately uses
simple synthetic release notes. Passing demonstrates the plumbing and evidence
checks, not improved general engineering performance. Do not weaken the baseline
just to make a candidate look better.

An existing FCC installation can run the same workflow: prepare the fixture
with `--model` set to one fixed supported route and initialize the pool with
`--backend fcc`. Use that installation's Python environment for coordinator
commands. This does not change the workspace's default backend. Native and FCC
results are separate cohorts and must not be combined as a single comparison.

Use a fresh output directory for a new experiment. Resume an interrupted command
with the same directory: deterministic job keys recover the original jobs rather
than submitting replacements. An uncertain job stops the driver. A total deadline
requests cancellation of the active job; inspect its coordinator status before
starting other work. Stored deadlines are not extended on resume. The commands
return 0 for a completed comparison even when every answer is wrong; read the
grades and recommendation, not only the exit code.

## Create useful cases

The generated `spec.json` is an example of the full schema. Each case identifies
an existing canonical source directory, relative UTF-8 source files and their
SHA-256 hashes. Sources must be regular files without symlinks, at most 128 KiB
each. Expected answers contain a typed JSON scalar, source filename and exact
supporting quote. Every answer must have both the correct value and a matching
source excerpt to pass. Invalid output and failed workers remain in the score's
denominator. Unknown manifest fields are rejected.
Workers put the requested JSON payload in the mandatory harness report's
`summary` string, with `outcome=succeeded` for successful work. The complete
payload must fit the harness's 4000-character summary limit; split larger cases.
The driver verifies and snapshots the full retained report, so the coordinator's
2000-character preview does not truncate evaluation evidence. A missing successful report is recorded as
`worker_or_reporting_failure`; a malformed payload is `invalid_payload`.
Neither is evidence that the worker chose the wrong source value, and the
proposer is instructed to preserve that distinction.

Keep manifests and output directories outside source directories. No expected
answer or supporting quote is included in the evaluation worker prompt. The
proposer receives development expectations and grades only, in an empty working
directory; it never receives holdout cases. This separation is a protocol, not an
operating-system sandbox. Do not put secrets in fixtures, and treat all source
text as untrusted. A worker with broad filesystem access is not prevented by the
operating system from finding other local files.

Holdout data should stay unused during iteration. Repeatedly inspecting scores
and editing a candidate against the same holdout turns it into development data;
reserve a fresh final set. Record model aliases as aliases: the same string does
not prove identical provider weights across dates.

Reports retain each job ID, grade, result hash, backend, requested model and
coordinator result/provenance. Elapsed time comes from coordinator timestamps
when available and includes queue time. Provider token/cost data, when present,
stays in the original trial result; missing usage is not reported as zero cost.
`candidate_improved` requires higher aggregate holdout accuracy without a
per-case regression. Ties and regressions keep the baseline. This describes the
observed fixture set only and never asserts independent production acceptance.

## Relation to ATLAS

This adapts the idea of one scored instruction change from
[ATLAS autoresearch](https://github.com/chrisworsey55/atlas-gic/blob/cf4349f15c9d68a67042f792973372f2e0231088/architecture/autoresearch.md).
It does not copy its trading score, five-day before/after comparison, automatic
agent weighting or future-outcome disclosure. The existing coordinator remains
the sole worker executor. Deterministic grounded-answer checks replace a model's
claim that its own output improved.
