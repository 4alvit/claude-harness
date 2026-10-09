# Reproducible factual delivery evaluation

The frozen corpus in `evals/delivery/corpus.json` contains twelve small read and
report tasks: billing day, two time-of-use prices, skill authority, review
readiness, missing-report semantics, timeout, uncertain-dispatch policy, a code
constant, a negative sensor value, Unicode quotation and untrusted source text.
They test factual extraction and report delivery. They do not measure general
coding quality, GUI skill, provider intelligence or parity with another agent.

The [October 9 validation record](VALIDATION.md#frozen-delivery-pilot) and
[machine-readable pilot summary](../evals/delivery/results/2026-10-09-v2.json)
report all 72 version-2 attempts, including failures. They are observations of
that frozen cohort, not an expected pass rate for new work.

The corpus is pinned by `corpus.sha256`; changing either file is an explicit
reviewed dataset revision. Evaluator/prompt version 2 explicitly
requires a string containing serialized JSON, exact quote-kind values and the
shortest complete supporting sentence. Earlier unversioned attempts used
ambiguous wording for the summary type and quote values; retain them as a
separate baseline and do not combine them into version 2 success rates.
Expected answers remain in the host process, outside
each worker's fresh fixture directory. Workers receive only the question, source
filenames and the output schema. Each attempt uses the actual `bin/harness`
runner with the exact `Read` tool, six turns and an explicit reviewed model. It
uses no extra orchestration framework and no paid fallback.

## Offline contract checks

```bash
python3 evals/delivery/evaluate.py --offline
```

This validates all twelve correct fixtures and rejects a wrong value and absent
report for each. It starts zero model runs; it must not be reported as a model
benchmark. The unit suite also covers changed citations, duplicate facts/keys,
wrong-source evidence, nonfinite numbers and missing coverage.

## Live pilot

First complete [installation](INSTALLATION.md) and proxy preflight. Use the
reviewed FCC Python so the launcher sees its installed packages:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python evals/delivery/evaluate.py \
  --models north nemotron --repeat 3 --timeout 120 \
  --output .state/delivery-evaluations-v2
```

This requests **72 sequential attempts**: 12 tasks × 2 explicitly chosen routes
× 3 repeats. For a single smoke test:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python evals/delivery/evaluate.py \
  --models north --repeat 1 --case billing-day --timeout 120
```

There is no model call until the command is run. Select only registered/free
routes admitted by current model policy. A route failure stays visible; neither
an alternate model nor a report-recovery stage runs automatically. Concurrent
ordinary harness work may influence latency, so record the execution conditions
when comparing pilots. Fixture workspaces are copied local directories, not an
OS security sandbox.

Every attempt gets a unique private directory under
`.state/delivery-evaluations-v2/` (or explicit `--output`), with `intent.json` written
before dispatch, task text, fixture files, captured launcher logs and
`result.json`. The actual model run is retained separately in `.runs/<run-id>`.
A crash may leave only intent/partial logs; count that incomplete attempt in a
published denominator and inspect its run ID. Re-running the command creates new
attempts; it does not erase or relabel earlier failures.

Every intent and result records the evaluator version and source SHA-256,
validator source SHA-256, prompt version/template SHA-256 and exact generated
task SHA-256. Evaluator/validator fingerprints are captured when the evaluator
process imports them; do not edit active code during a benchmark.

Metrics also include exact corpus hash, route alias, wall time, process status/exit,
report presence, source consistency, individual factual failures and pass/fail.
`repair_attempts` and `parent_interventions` are zero for this automatic baseline.
Manual subsequent recovery should be reported separately with its recovery/run
IDs; do not turn a failed baseline into a first-attempt pass. CLI-reported token
usage is preserved as `cli_reported_usage`, with
`usage_is_provider_verified:false`; it is not verified provider billing or an
exact measurement of the initial context. Task UTF-8 bytes are labelled bytes.

The automatic pass condition requires exit zero, completed process, unchanged
sources and every expected fact. `independently_accepted:false` remains explicit.
For broader capability comparisons, add separately reviewed browser, artifact,
and edit/check fixtures; do not extrapolate this read-only corpus.

## Optional Promptfoo comparison

Promptfoo is a development convenience, not a runtime dependency or gateway.
The checked-in `promptfoo_provider.py` uses the official
[Python provider interface](https://www.promptfoo.dev/docs/providers/python/)
`call_api(prompt, options, context)` and calls the same `run_case` function.
`promptfoo.config.json` compares `north` and `nemotron` on all twelve cases with
concurrency one. `harnessTimeoutSeconds` bounds the worker in seconds; the
separate Promptfoo `timeout` is in milliseconds. Its only assertion consumes our deterministic `passed` value;
it does not ask a model to grade another model.

If Promptfoo is already installed in a reviewed development environment:

```bash
cd evals/delivery
PROMPTFOO_PYTHON="$HOME/.local/share/uv/tools/free-claude-code/bin/python" \
  promptfoo eval -c promptfoo.config.json --no-cache
```

Install/update it separately using its official instructions and a reviewed
version. This repository neither installs a floating npm dependency nor adds
Promptfoo JavaScript to production. Keep caching disabled for independent live
attempts; repeated calls have distinct attempt IDs and retained evidence. Select
the reviewed FCC Python as Promptfoo's Python interpreter when its default
interpreter lacks FCC dependencies. The direct Python evaluator above is the
canonical 72-attempt pilot and works without Node or Promptfoo.

## Failure diagnosis

- No report: inspect `.runs/<run-id>/result.json`, final event and tool trace;
  use explicit [report recovery](RESULTS.md#recovering-a-missing-report-without-repeating-actions)
  only after inspecting retained evidence.
- False quote/number: inspect the named source and contract failure. Format
  success does not excuse a factual failure.
- Startup/preflight failure: repair installation or route admission, retain the
  failed attempt, then run another explicitly identified attempt.
- Corpus hash mismatch: inspect the diff and expected answers; update the hash
  only as a reviewed dataset change.
- Interrupted attempt: inspect its recorded run ID before running more work;
  do not infer cancellation from an interrupted parent process alone.
