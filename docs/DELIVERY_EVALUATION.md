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
reviewed dataset revision. Evaluator **version 3** adds explicit FCC/native
backend selection, a side-effect-free plan and bounded controller cleanup.
The corpus remains version 1 and the prompt remains version 2. Prompt version 2 explicitly
requires a string containing serialized JSON, exact quote-kind values and the
shortest complete supporting sentence. Earlier unversioned attempts used
ambiguous wording for the summary type and quote values; retain them as a
separate baseline and do not combine them into version 2 success rates.
Keep version-3 cohorts separate from historical version-2 results as well;
an unchanged prompt does not make different evaluators interchangeable.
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

## Plan before dispatch

Validate the complete requested matrix before any model is called:

```bash
python3 evals/delivery/evaluate.py --plan \
  --backend fcc --models north nemotron --repeat 3 --timeout 120

python3 evals/delivery/evaluate.py --plan \
  --backend claude-native --auth subscription --models sonnet \
  --repeat 1 --case billing-day --timeout 120
```

The first plan contains 72 attempts; the second contains one. Both report
`model_attempts: 0`. Planning reads and checks the frozen corpus and request
syntax, prints the selected tools, hashes and bounds, and creates no attempt
directory. It needs only standard-library Python; it does not import FCC,
launch Claude, verify credentials, resolve the installed model catalog or
check provider availability. `--offline` instead tests the deterministic
validator and cannot be combined with `--plan`.

Select 1–16 unique models, 1–10 repeats and a finite timeout of 1–600 seconds.
Each repeated `--case` must name a distinct frozen case. The CLI validates the
whole selection before dispatching its first attempt. FCC defaults to `north`
and `nemotron`; native defaults to `sonnet` with subscription authentication.
The backend defaults explicitly to `fcc`, independent of the installation's
default. For planning and live runs, `--auth` is accepted only with
`claude-native`; choose `api` explicitly for an API installation. Planning is
not a price or quota check.

## Live pilot

First complete [installation](INSTALLATION.md) and proxy preflight. Use the
reviewed FCC Python so the launcher sees its installed packages:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python evals/delivery/evaluate.py \
  --backend fcc --models north nemotron --repeat 3 --timeout 120 \
  --output .state/delivery-evaluations-v3
```

This requests **72 sequential attempts**: 12 tasks × 2 explicitly chosen routes
× 3 repeats. For a single smoke test:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python evals/delivery/evaluate.py \
  --backend fcc --models north --repeat 1 --case billing-day --timeout 120
```

For a configured [native-only installation](NATIVE_CLAUDE.md), use its Python
and installed Claude CLI; no FCC, OpenCode or agy installation is required:

```bash
.venv/bin/python evals/delivery/evaluate.py \
  --backend claude-native --auth subscription --models sonnet \
  --repeat 1 --case billing-day --timeout 120 \
  --output .state/delivery-evaluations-v3-native
```

Removing `--case billing-day` selects all twelve cases. Native calls use the
selected authenticated account and its normal usage limits; they are not free
FCC routes. Use `--auth api` only for an intentionally configured API account.
Live runs require Python with `waitid`/`WNOWAIT` (3.13+ on macOS, 3.11+ on
Linux, as in the native setup guide). A missing primitive is rejected before
an attempt directory or worker is created. The same corpus, prompt, `Read`
restriction and six-turn limit apply to both backends.

Commands without `--plan` or `--offline` make model calls. For FCC, select only
registered/free routes admitted by current model policy. A route failure stays visible; neither
an alternate model nor a report-recovery stage runs automatically. Concurrent
ordinary harness work may influence latency, so record the execution conditions
when comparing pilots. Fixture workspaces are copied local directories, not an
OS security sandbox.

Every attempt gets a unique private directory under
`.state/delivery-evaluations-v3/` (or explicit `--output`), with `intent.json` written
before dispatch, task text, fixture files, captured launcher logs and
`result.json`. The actual model run is retained separately in `.runs/<run-id>`.
A crash may leave only intent/partial logs; count that incomplete attempt in a
published denominator and inspect its run ID. Re-running the command creates new
attempts; it does not erase or relabel earlier failures.

Every intent and result records the evaluator version and source SHA-256,
validator source SHA-256, prompt version/template SHA-256 and exact generated
task SHA-256. Evaluator/validator fingerprints are captured when the evaluator
process imports them; do not edit active code during a benchmark.

Metrics also include requested backend/authentication, exact corpus hash, model
name or route alias, wall time, process status/exit,
report presence, source consistency, individual factual failures and pass/fail.
`repair_attempts` and `parent_interventions` are zero for this automatic baseline.
Manual subsequent recovery should be reported separately with its recovery/run
IDs; do not turn a failed baseline into a first-attempt pass. CLI-reported token
usage is preserved as `cli_reported_usage`, with
`usage_is_provider_verified:false`; it is not verified provider billing or an
exact measurement of the initial context. Task UTF-8 bytes are labelled bytes.

The automatic pass condition requires no recorded error, exit zero, completed process, unchanged
sources and every expected fact. `independently_accepted:false` remains explicit.
For broader capability comparisons, add separately reviewed browser, artifact,
and edit/check fixtures; do not extrapolate this read-only corpus.

## Optional Promptfoo comparison

Promptfoo is a development convenience, not a runtime dependency or gateway.
The checked-in `promptfoo_provider.py` uses the official
[Python provider interface](https://www.promptfoo.dev/docs/providers/python/)
`call_api(prompt, options, context)` and calls the same `run_case` function.
`promptfoo.config.json` compares `north` and `nemotron` on all twelve cases with
concurrency one. That adapter retains its FCC backend; use the direct Python
CLI for native comparisons. `harnessTimeoutSeconds` bounds the worker in seconds; the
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
- Malformed result: a non-object result, non-object `claude_result` or rejected
  JSON is retained as a failed attempt, not silently omitted from the denominator.
- Timeout, Ctrl-C or SIGTERM in the direct CLI: the evaluator allows the harness
  controller a bounded ten-second cooperative shutdown before final process-group
  cleanup. It observes the child without reaping it before signalling. This gives
  the controller time to stop its separately grouped worker. An in-flight SIGTERM
  interruption is recorded as `error: "SIGTERM"` and `termination_signal: 15`; the
  CLI exits with status 143 after preserving the failed-attempt receipt.
  Repeated SIGTERM during cleanup does not restart or
  interrupt that cleanup. The previous signal handler is restored afterward.
  If SIGTERM arrives while an already computed final result is being persisted,
  that attempt can retain its completed outcome while the CLI exits 143 and stops
  the matrix. A late termination does not rewrite a completed attempt's receipt.
- Library callers: main-thread `run_case` calls use the same scoped SIGTERM
  handling, recorded as `sigterm_handling: "scoped_main_thread"`. Calls from other
  threads retain their existing API behavior and record
  `sigterm_handling: "caller_owned_non_main_thread"`; Python delivers process
  signals to the main thread, so the embedding application must manage shutdown.
  Do not assume a threaded Promptfoo/library call has the direct CLI's SIGTERM
  receipt guarantee.
- SIGKILL, arbitrary detached descendants and uninterruptible OS processes are
  outside cooperative shutdown guarantees. Inspect retained logs and the recorded
  run ID before deciding whether a fresh attempt is safe.
- A failure while creating the attempt directory or writing evidence can leave
  only partial records, including no final receipt. Check the original I/O error
  and any retained intent/logs; absence of a receipt is not a successful result.

For a model-free comparison of returned source volume, run the separate
[evidence output benchmark](EVIDENCE_EFFICIENCY.md#reproduce-the-offline-comparison).
Its payload bytes are a different measurement from factual delivery success.
