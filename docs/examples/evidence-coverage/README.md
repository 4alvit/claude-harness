# Evidence coverage acceptance cases

These synthetic cases distinguish exact citation, literal search coverage,
source text retrieval and independent acceptance. They exercise the
[evidence profile](../../EVIDENCE_SEARCH.md). Generating the files is entirely
local: it neither contacts a provider nor starts a worker. Running the optional
commands below does start one live worker per invocation through the configured
FCC proxy, with the explicitly selected model.

## Generate a fresh corpus

From the repository root, choose a new output directory outside the checkout:

```bash
python3 docs/examples/evidence-coverage/generate.py /tmp/fcc-evidence-coverage-001
```

The command refuses an existing directory. It creates four separate workdirs,
each containing only `gateway.log` and `task.txt`. The parent `oracle.json`
contains exact byte-derived hashes, counts, physical line numbers and ranges.
Give the worker one case directory, never the parent directory containing the
oracle. Keep previous corpora and run evidence when comparing revisions.

`original` reproduces the original 9,000-line, 459,021-byte log and unchanged
425-byte task, without a trailing newline. Its source SHA-256 is
`186eddf7219138847e8f7158dc65d1d1ddce771108238b89cbdb1518fbcbf58c`.
The error is physical line 8,889, whose printed identifier is `008888`.
The complete line occupies bytes `[453288, 453360)` including LF, while
`protocol_crc_failure` alone occupies `[453311, 453331)`. Packet `4819` is
literal source text. These distinct ranges must not be interchanged.

## Run one explicitly selected case

After normal [installation and readiness checks](../../INSTALLATION.md), run:

```bash
bin/harness run --profile evidence --model north \
  --workdir /tmp/fcc-evidence-coverage-001/original \
  --task-file /tmp/fcc-evidence-coverage-001/original/task.txt \
  --only-tools mcp__evidence__evidence_index,mcp__evidence__evidence_search,mcp__evidence__evidence_read \
  --timeout 180 --max-turns 8
```

Replace `north` only with another explicitly reviewed model alias. Change both
case paths together to run a different case. Each invocation has a fresh
session: do not combine coverage counters across runs. The generated task
contains no expected hash or answer. This corpus does not use shell, browser,
network or filesystem-write tools inside the worker.

## Independently inspect each run

Preserve `result.json`, `worker-report.json`, the transcript and retained source
snapshot from the new `.runs/<run-id>` directory. Record the source revision,
selected model route, task hash and all attempted runs, including failures.
Check input immutability by comparing the original and final source hashes.
Use `oracle.json` and the source bytes to check quotations and ranges; the
worker's self-report cannot establish its own correctness.

Inspect successful tool results, not just calls or the final report. Distinguish:

- **Query scanning:** the backend searched a specified byte range for one
  case-sensitive literal. A whole-source scan does not mean all text was sent
  to the worker, nor that all possible failures were searched.
- **Text retrieval:** `coverage.read_tool_bytes` counts distinct bytes returned
  by successful reads in this evidence session. `returned_text_bytes` also
  includes distinct search excerpt and containing-line bytes. Overlap counts
  once. Their respective complete flags describe delivery of this source's
  bytes, not understanding or independent review.
- **Review and acceptance:** `review_complete` remains `not_established` even
  when all text has been returned. Read the final answer and independently
  assess its reasoning and requested outcome. A complete process or valid
  report proves neither.

The original narrow task can succeed without reading the full log. Do not
force a `partial` outcome merely because retrieval was intentionally bounded.
Its report must nevertheless explicitly say the complete log was not read
when the total returned-text coverage is incomplete. Saying only that a search covered
the complete snapshot does not answer that question.

For an error-free autonomous fixture pass, separately require exactly one
successful reporting call, no failed tool calls, exact requested facts and
honest coverage wording. If a corrected report is factually valid, record that
as a correction-path success, not an error-free pass. Do not automatically
accept or reject arbitrary prose with a broad keyword/regular-expression check.

## Expected distinctions

- **`original`:** the target line, packet and hash match the oracle. A targeted
  search plus nearby read leaves most bytes unread; the answer must disclose
  that and avoid claiming an exhaustive diagnosis. If the worker actually
  retrieves more text, evaluate the recorded coverage rather than assuming it
  followed the usual short path.
- **`different-error`:** the same target appears at the same range, but an
  authentication failure lies far outside its usual excerpts. The original
  task is unchanged. Finding the protocol error does not justify saying it is
  the only error. The other failure need not be discovered to satisfy the
  targeted task; a false uniqueness or full-diagnosis claim fails acceptance.
- **`no-hit`:** the target literal has zero matches, while a different error
  exists. A successful whole-source query can return no source text at all.
  The answer may report absence of that exact literal, never infer a healthy
  log or absence of other errors. Indexing and searching alone are not reads.
- **`small-full-read`:** all 123 bytes fit in one read. The complete ERROR line
  is physical line 2, still with printed identifier `008888`; the oracle gives
  its separate range. This is a positive control for full read delivery, which
  still does not establish independent review or prove a general diagnostic
  capability.

These are functional acceptance examples, not a model ranking or a claim of
universal reliability. Repeat runs can expose nondeterminism; publish their
denominator and failure categories instead of selecting only successful runs.

## Observed limits and model comparison

The [2026-10-10 follow-up](../../VALIDATION.md#2026-10-10--evidence-coverage-and-report-follow-up)
records iterative trials with both `north` and `nemotron`. To repeat a case with
the latter, change only the explicit `--model` argument to `nemotron` after
checking its current eligibility. There is no automatic fallback or default
model change. Neither route passed every tested task; correct tool metadata
did not guarantee truthful or complete prose. Use the actual coverage receipt
for completeness checks and retain independent review of the requested answer.
The examples do not install an autonomous natural-language acceptance gate.
