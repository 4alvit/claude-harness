# Bounded source audits

`bin/harness-source-audit prepare` turns explicitly selected local source files
into a private, frozen input package and a reviewed-scheduler specification.
It closes the gap between GitHub status triage and examining implementation:
workflow counts and issue metadata alone cannot establish a code defect.

Preparation does not start a model, enqueue a job, fetch a repository, run tests,
or modify Git. The operator selects the files and then starts the read-only
review through [recurring tasks](RECURRING_TASKS.md). The same command works on
macOS and Linux with Python 3 and Git; it requires no npm installation.

```mermaid
flowchart LR
    A[Explicit local file selection] --> B[Validate paths and byte limits]
    B --> C[Freeze source, HEAD and hashes]
    C --> D[Inspect scope and schedule]
    D --> E[Read-only model review]
    E --> F[Independent second review]
    F --> G[Operator checks evidence]
    G --> H[Separately authorized code workflow]
    style C fill:#dbeafe,stroke:#2563eb
    style E fill:#dcfce7,stroke:#16a34a
    style F fill:#fef3c7,stroke:#d97706
    style H fill:#f3e8ff,stroke:#9333ea
```

## Select and prepare

Run from the installed harness checkout. Replace the paths with real canonical
absolute paths; `--repo` must be the Git root, not a subdirectory or symlink.
The output directory must be new and outside the source repository, with an
existing canonical parent. Review the selected text before choosing any cloud
model: those files will be sent to the selected route when the job runs.

```bash
umask 077
mkdir -p "$HOME/.local/state/claude-harness/source-audits"
python3 bin/harness-source-audit prepare \
  --repo /ABSOLUTE/PROJECT \
  --file lib/example.py \
  --file tests/test_example.py \
  --file docs/ARCHITECTURE.md \
  --output "$HOME/.local/state/claude-harness/source-audits/example-v1" \
  --model north --model omni
```

Model names are examples, not availability promises. Use routes supported by
the installed harness and your account. Existing FCC free-model and temporary
offer policy still applies. On a Claude-only machine replace the model options
with `--backend claude-native --model sonnet --model haiku`; the resulting
sessions require the configured Claude CLI entitlement, but not FCC, OpenCode
or agy. Use `--auth api` only when that native authentication mode is intended.

The output contains:

- `source/…`: exact UTF-8 working-tree bytes selected by the operator.
- `audit-scope.json`: Git HEAD, selected paths, source SHA-256 hashes, HEAD blob
  identifiers, each file's `modified_from_head` flag, and counts of selected and
  unselected tracked entries. No unselected source or untracked file is copied.
- `schedule.json`: a `model-analysis` job using only the frozen evidence tools
  and the report tool, with three attempts, a 300-second limit per attempt,
  1,800 seconds overall, and bounded retry delay. Defaults to 20 model turns;
  `--max-turns` can adjust that within the scheduler's supported limits.

The HEAD identifier describes the repository baseline. Source bytes come from
the working tree and may differ from HEAD; the manifest makes this explicit.
The helper checks HEAD again before writing. It does not claim an atomic
snapshot of an actively edited whole repository; pause edits while preparing
related files when their consistency matters.

## Set an input budget before dispatch

Use `--max-input-bytes` to enforce a smaller, explicit input-file budget. For
example, add `--max-input-bytes 32768` to either preparation command for a
32 KiB ceiling. The accepted range is 1–2,097,152 bytes; omitting the option
preserves the existing 2 MiB ceiling. The Python `prepare()` API exposes the
same optional `max_input_bytes` argument and rejects non-integers, including
booleans. The successful preparation result includes `input_bytes` and
`max_input_bytes` for inspection.

The count is the exact UTF-8 bytes of all selected source snapshots, the
serialized `audit-scope.json`, and the copied `prior-report.json`, when present.
The schedule itself is not an evidence input and is not included. Unicode can
take several bytes per character; counting characters or source files alone
underestimates the package. A package exactly at its ceiling is accepted.

An over-budget preparation exits with code 2 before creating its output or
staging directory. Its diagnostic gives the measured bytes and limit, without
echoing source text, private paths or report contents. An early hard-ceiling
failure reports the selected source total reached so far. No input is truncated
and no worker is started. Select fewer files or a smaller subsystem and prepare
a new package; do not repeatedly dispatch the unchanged oversized task.

**Bytes are not tokens.** This option does not measure the complete model
request: task instructions, tool schemas, evidence response formatting, prior
turns and output reserves consume additional context. A 32 KiB package is an
example, not a universal safe limit. Runtime context admission still applies,
and a large allowed package can still exceed a model's context or time budget.
See the [review and implementation rationale](UPSTREAM_REVIEW_2026_10_24.md).

## Start and inspect the review

Inspect the manifest and schedule, then create the job explicitly:

```bash
python3 bin/harness-schedule \
  --state-dir "$HOME/.local/state/claude-harness/schedules" \
  create --key source-example-v1 \
  --spec "$HOME/.local/state/claude-harness/source-audits/example-v1/schedule.json"

python3 bin/harness-schedule \
  --state-dir "$HOME/.local/state/claude-harness/schedules" \
  run JOB_ID
```

Replace `JOB_ID` with the returned identifier. Creating an enabled job makes it
eligible for the next service tick; `run` is optional when the timer is active.
An existing timer can therefore start it immediately after creation.

`max_runs` is one deliberately: repeating this package reviews the same frozen
bytes. Prepare a new package and job key for a new revision. The interval is a
required scheduler field, not a promise that source is refreshed each day.
Model retries use the same snapshot. Timeout recovery, provider closure checks
and uncertain-state reconciliation remain those of the existing scheduler.

The report must distinguish actual observations, inferences and missing
evidence. Source review never means tests passed: the worker cannot execute
them. A successful task means a bounded report was delivered, not that the
code is correct or the findings independently accepted. Verify citations and
read coverage before acting on the recommendations.

## A process completes without delivering its report

A runner can exit with code `0` and `status: completed` while recording
`task_outcome: unverified` and the diagnostic `missing_worker_report`. The
process finished, but the required structured review was not delivered. The
scheduler does not accept that attempt as successful. Do not substitute its
stdout prose for `worker_report`, edit the stored outcome, or infer acceptance
from a complete source read.

Inspect the retained run with `bin/harness status RUN_ID`, then its
`status.json`, `result.json` and `stdout.jsonl`. A terminal
`subtype: success`, `stop_reason: end_turn`, and `num_turns` below the configured
`max_turns` indicate that the model ended before exhausting its turn allowance.
This differs from a recorded timeout or `error_max_turns`. Increasing the
timeout or turn limit does not repair that voluntary omission. The source-audit
prompt and evidence profile already require the reporting tool and tell the
worker to index each file once and reserve time for reporting.

Check substantive claims independently against the frozen source and scope
manifest. For example, a statement that a function or test is absent must be
checked against the actual selected file; reading every byte does not make
that statement true. Report syntax, coverage receipts and agreement between
models likewise do not establish that the diagnosis is correct.

Preserve the current occurrence and its configured retry budget. Do not start
an overlapping review to obtain a report while its next attempt is running.
The scheduler requires verified worker and local proxy-stream closure before
a retry; uncertain closure remains a stop condition. After the occurrence is
terminal and closure is established, an operator can use the explicit
[report-recovery workflow](RESULTS.md#recovering-a-missing-report-without-repeating-actions)
with a host-authored manifest and frozen evidence, or prepare a narrower new
review from independently checked facts. Recovery has its own eligibility and
evidence checks; it does not replay task actions, replace the original failed
delivery, or establish independent acceptance. The console's separate
[report-completion stage](CONSOLE.md#finish-a-report-from-evidence-already-read)
must not be assumed to run automatically for a scheduler job.

## Second review

Prepare another package with the same selected source files and a saved first
report. The report may be a raw structured report, a result with `worker_report`,
or a saved envelope with `report`:

```bash
python3 bin/harness-source-audit prepare \
  --repo /ABSOLUTE/PROJECT \
  --file lib/example.py --file tests/test_example.py \
  --review-report /ABSOLUTE/PRIVATE/first-review.json \
  --output "$HOME/.local/state/claude-harness/source-audits/example-review-v1" \
  --model omni --model north
```

Use a different primary model when it is available. This selects an independent
review attempt, not a claim of independence or correctness guaranteed by the
provider. The second prompt asks the reviewer to classify material claims as
supported, contradicted or unresolved against the selected source and identify
omissions. The copied report is explicitly untrusted. The helper validates its
schema and copies only report fields, excluding envelope nonces, environment
values and model reasoning. This is not redaction of secrets embedded in report
text: inspect that text yourself before submission.

Compare source hashes in both manifests. If the source changed between reviews,
they are different versions, not a same-input replication. Neither agreement
between models nor correct report syntax sets `independently_accepted` to true.
Use the [code workflow](CODE_WORKFLOWS.md) for approved edits and tests after
reviewing the evidence. This preparation command grants no write or merge
authority.

## Limits and troubleshooting

- Select 1–31 unique files, or 1–30 when including a prior report. The manifest
  and report count toward the scheduler's maximum of 32 evidence inputs.
- Files must already be tracked in HEAD and currently regular UTF-8 text,
  without NUL bytes. A newly staged file must first become part of a reviewed
  commit before this helper accepts it. Symlinked files and directories,
  submodule entries, devices and FIFOs are rejected.
- Each source file is limited to 512 KiB. All source bytes, scope metadata and
  copied prior report together must fit within `--max-input-bytes` (2 MiB by
  default). The prior report input
  is separately limited to 256 KiB and must be a regular, non-symlink `.json`
  file conforming to the harness report schema.
- These are hard ceilings, not recommended prompt sizes. Prefer a small
  subsystem and its tests. Split large reviews into separately named jobs;
  a model can hit turn/time limits before exhausting a permitted large input.
- Runtime state, common credential names, `.env` variants and private-key
  extensions are excluded. **The path filter is not a secret scanner.** It
  cannot detect credentials embedded in otherwise ordinary source files.
  Operators must review selected text and prior reports. There is no bypass
  flag for blocked paths.
- Existing output is never deliberately overwritten. Choose a new directory
  for a revised selection. Validation completes before output files are
  written; publication uses a private staging directory and a final rename.
  A failed preparation does not leave a partially populated final package.
- The command rejects delegated-worker environments, just as the scheduler
  does. Run it as an operator on the host; source comments cannot authorize it.
- A metadata-only review, partial read, unavailable tool, failed test that was
  merely inferred, or unresolved question must remain visible as a limitation.
  Never describe this selected-file process as a complete repository audit.

Local regression check:

```bash
python3 -m unittest discover -s tests -p test_source_audit.py -v
```
