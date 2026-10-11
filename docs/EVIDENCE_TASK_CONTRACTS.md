# Host-authored evidence task contracts

A correct quotation can still be an incomplete answer. A worker may cite only a
matching word when the task requires its complete log line. An optional evidence
contract makes a small set of such requirements machine-checkable before a run
can report effective success. The host writes the requirements before dispatch;
the worker continues to publish ordinary `evidence_claims`.

This is a check of selected source facts, not a general judge of an answer.
Free-form `acceptance_criteria`, summaries, reasoning, diagnosis, source relevance,
and application behavior still require independent review. The contract does
not execute arbitrary assertions, regular expressions or shell commands. Even a passing
contract leaves `narrative_verified` and `independently_accepted` false.
See [source claims and receipts](EVIDENCE_SEARCH.md) and
[structured result semantics](RESULTS.md) for the underlying verification.

## Installation and discovery

The implementation uses the existing Python runtime and evidence adapter. It
adds no package, service, JavaScript dependency, or worker tool. Update the
runner, coordinator, reporting/evidence adapters and `lib/` together using the
[coherent upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation).
Drain existing work, reconnect every parent sharing the pool, and regenerate
worker configuration through the documented setup steps. A pushed commit does
not update a running proxy, parent MCP connection, or another checkout.

From the updated checkout, these commands inspect local support without
starting a model:

```bash
bin/harness run --help
bin/coordinator-operations describe coordinator.submit
evidence/evidence-mcp check
```

The runner help must include `--evidence-contract`; the operation's input schema
must include `evidence_contract`. In each actual connected parent, call
`harness_capabilities` with these arguments:

```json
{"topic":"operations","name":"coordinator.submit"}
```

Confirm that the returned input schema includes the contract. This checks the
live parent connection, unlike a separate terminal discovery process. Then use
`bin/doctor --profile evidence --model north` to inspect readiness; readiness
and schema discovery do not demonstrate task acceptance. Select an available
reviewed model deliberately if `north` is unavailable. No automatic replacement
or paid fallback is introduced.

## What can be required

The version 1 object contains exactly `version: 1` and a nonempty `requirements`
array. All requirements must pass. Every requirement has:

- `id`: a unique identifier of 1–64 ASCII letters, digits, underscores, periods,
  or hyphens. Results retain this identifier so a parent can name the failed check.
- `kind`: one of the three predicates below.
- `source_path`: the exact absolute, normalized source path inside the declared
  workdir. Use a resolved path; paths with `..`, redundant components, or a
  leading double slash are invalid. It is limited to 4,096 UTF-8 bytes.
- `source_sha256`: the expected 64-character lowercase hexadecimal SHA-256 of
  the source bytes. The host obtains it independently before dispatch. Matching
  a path alone is insufficient.

`complete_line` additionally requires `contains`, a nonempty case-sensitive
literal without CR or LF. At least one verified citation must cover exactly one
physical line containing that literal. The range includes the trailing LF or
CRLF when present; a final line without a terminator ends at EOF. A matching word,
a line missing its terminator, or a larger excerpt containing adjacent lines
does not pass. It does not require every matching line and does not infer which
line best answers a question. Choose a sufficiently specific literal.

`read_complete` has no additional field. It requires cumulative
`evidence_read` coverage of the complete retained source. Indexing, a complete
search, or search excerpts that happen to return every byte cannot substitute
for a read. It proves admitted read coverage, not that the model understood or
reviewed the whole file.

`literal_search` additionally requires `query`, a nonempty case-sensitive
literal. A recorded search for that exact query must scan from byte offset zero
through the entire retained snapshot. The host replays that scan and returns its
non-overlapping literal-match count and scan range. A complete scan can pass
while the returned match/excerpt list is truncated. Zero matches is a valid
canonical result, not a diagnosis that no errors exist. There is no
`expected_count` field: comparing the count with a task's desired value remains
a separate host check.

`contains` and `query` each fit 512 UTF-8 bytes. There are at most 24 requirements
and 16 KiB of canonical UTF-8 JSON per contract; the direct CLI input file must
also fit 16 KiB before parsing. Unknown fields, duplicate IDs, invalid types and
unsupported predicate names are rejected. The CLI reader also rejects duplicate
JSON keys and a symlink as its input file. Existing source, receipt, report,
citation and export bounds continue to apply. In particular, a full-line
requirement is unsatisfiable if its line exceeds the 2,048-character citation
limit; narrow the
task or report the limitation rather than claiming success.

## A runnable synthetic example

Run these commands from the intended installed harness checkout after setup.
They create a small disposable input and host control files outside the repo;
no production file or secret is needed. The Python step resolves the temporary
path, hashes the exact input bytes and produces both direct-runner and MCP
inputs. Keep the printed directory and resulting run evidence for inspection.

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/harness-contract.XXXXXX")"
python3 - "$demo_dir" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
workdir = root / "input"
workdir.mkdir()
source = workdir / "gateway.log"
data = b"INFO startup\nERROR packet=4819 checksum mismatch\nINFO stopped\n"
source.write_bytes(data)
common = {
    "source_path": str(source),
    "source_sha256": hashlib.sha256(data).hexdigest(),
}
contract = {
    "version": 1,
    "requirements": [
        {**common, "id": "error-line", "kind": "complete_line", "contains": "packet=4819"},
        {**common, "id": "whole-read", "kind": "read_complete"},
        {**common, "id": "error-scan", "kind": "literal_search", "query": "ERROR"},
    ],
}
task = (
    f"Use evidence tools only on {source}. Index the source, read it completely, "
    "and search for the exact literal ERROR from offset 0. Cite exactly the "
    "complete physical line containing packet=4819, including its newline. "
    "Use its returned byte range in evidence_claims; do not retype the quote. "
    "Report the observed search count without claiming a complete diagnosis. "
    "Finish the task actions before publishing one report."
)
(root / "evidence-contract.json").write_text(json.dumps(contract, indent=2) + "\n")
(root / "task.md").write_text(task + "\n")
request = {
    "idempotency_key": "contract-demo-" + root.name,
    "task": task,
    "workdir": str(workdir),
    "profile": "evidence",
    "mode": "read",
    "model": "north",
    "only_tools": [
        "mcp__evidence__evidence_index",
        "mcp__evidence__evidence_read",
        "mcp__evidence__evidence_search",
    ],
    "timeout": 180,
    "max_turns": 8,
    "acceptance_criteria": (
        "Inspect the canonical full-line citation and count of one ERROR. "
        "Independently check that the prose does not claim an exhaustive diagnosis."
    ),
    "evidence_contract": contract,
}
(root / "submit.json").write_text(json.dumps(request, indent=2) + "\n")
print(root)
PY
```

For a direct run, first inspect the prepared request without model execution:

```bash
bin/harness run --profile evidence --model north \
  --workdir "$demo_dir/input" --task-file "$demo_dir/task.md" \
  --evidence-contract "$demo_dir/evidence-contract.json" \
  --only-tools mcp__evidence__evidence_index,mcp__evidence__evidence_read,mcp__evidence__evidence_search \
  --timeout 180 --max-turns 8 --dry-run
```

Remove `--dry-run` to make the live provider calls and retain a real run. A dry
run validates preparation, not retrieval, report quality or contract completion.
The explicit whole-read predicate is appropriate for this tiny fixture. Omit
it for a narrow lookup in a large file unless a complete read is actually part
of the task; requiring it can consume the intended context savings.

When a task needs both a full read and an exact line citation, select all three
evidence tools as in this example. Read the source, then perform a narrow literal
search for the requested line before publishing the first report. Copy the
matching `containing_line.byte_start` and `containing_line.byte_end` only when
`containing_line.complete` is true. The match's own byte range covers just the
query text. A read page may contain the entire line without providing that
line's individual bounds; avoid asking the model to calculate UTF-8 offsets
from character counts, printed record labels, or a retyped quote.

For example, a task can say: “Read the complete small source, search literally
for `billing_day=17` with offset 0 and limit 1, and cite the complete containing
line using the returned byte bounds. Preserve `read_complete` from the final
coverage.” This adds one bounded search to the chosen task, without increasing
every worker's runtime or startup instructions. For a large-file lookup that
does not require full reading, select only index and search. If a report has
already been rejected, correct it from retained results; do not replay actions
to obtain a better report. Preserve a partial outcome when the required evidence
was not collected.

For MCP, first ensure the existing pool allows the generated workdir. Use the
normal [parent setup](COORDINATOR.md) with an appropriate allowed root if it does
not; do not modify or erase a populated pool's policy to run this example.
Pass the complete contents of generated `submit.json` as the JSON arguments to
`harness_submit` in Codex, OpenCode, agy or Claude CLI. The file contains real
paths and the computed hash, not template placeholders. Preserve the returned
job ID, then call `harness_wait` and `harness_result` as usual. A retry of the
same submission uses the same idempotency key and unchanged payload. Changing
the contract means a different logical task and requires a new key.

The host CLI can submit those same arguments to an already configured pool:

```bash
bin/coordinator-operations --state-dir /absolute/existing/pool \
  execute coordinator.submit --input-file "$demo_dir/submit.json"
```

`/absolute/existing/pool` is an explicit placeholder: replace it with the current
pool's actual state directory and use the same interpreter/environment as its
parent clients. This alternative also launches a real job; do not run both the
direct-runner and coordinator examples unless two experiments are intended.
No extra reporting or coordinator tool belongs in `only_tools`.

## Publication, results and failure precedence

Before launching a model, the host validates the contract, source scope and
required tool selection. All contracts need `evidence_index`; `read_complete`
needs `evidence_read`, `literal_search` needs `evidence_search`, and
`complete_line` needs either read or search as well. Contracts neither grant
missing tools nor override source access policy. Direct `interactive` sessions
and `--report-only` recovery do not accept a contract.

The coordinator pins a copy in the submitted request and includes it in
idempotency identity. The runner creates its private `evidence-contract.json`
and binds the canonical contract digest in `report-context.json`. It adds only
the selected predicate instructions and requirement projections to worker
context. Expected source hashes are not repeated in that instruction projection;
the host checks them against the source snapshot's hash.

Report publication validates claims and predicates against one coherent replay
of retained receipts and snapshots. A worker claiming `succeeded` with an unmet
predicate receives `INVALID_REPORT` and no report is written. Its error names
failed requirement IDs and codes, capped to the first eight failures with a
remaining count. The worker may correct reporting arguments using already
returned evidence or truthfully publish `partial`/`blocked` as appropriate.
It must not replay task actions to repair a report. The existing instruction
permits at most two report corrections; max-turns and timeout are the hard run
bounds, not a new per-report attempt counter.

A non-succeeded report can be stored with unmet predicates; this preserves the
real failure. Missing claims cannot become a pass. Once published, reports are
single-assignment. Runner finalization and coordinator reconciliation recompute
the check instead of trusting saved success flags. Changing the private pinned
contract or its context fails validation; modifying the original input contract
file cannot change a run already pinned from it. Original reports and historical
runs are not rewritten or retroactively required to carry contracts.

Direct `status.json` and `result.json` add `evidence_contract_sha256` and
`task_verification`. The latter contains:

- `contract_sha256`: identity of the checked host contract.
- `requirements_passed`: whether all selected predicates passed over canonical
  source evidence, independently of process success.
- `requirements`: ordered results with `id`, `kind`, `passed` and either
  canonical detail or a failure `code`. Successful full-line results carry the
  source ID, byte range and physical line numbers; read results carry the source
  ID and `read_complete: true`; search results carry the exact query, scan range
  and count. Detailed byte coverage remains in the canonical evidence claims.
- `contract_passed`: the runner's process-aware result, requiring a normally
  completed zero-exit process, a valid `succeeded` report and all predicates.
- `narrative_verified: false` and `independently_accepted: false`.

The nested `evidence_verification.task_verification` is the predicate-only
replay result; it does not independently assert process success. Use the
process-aware top-level result when deciding whether the configured contract
passed. `evidence_verification.claims_verified: true` alone is insufficient:
a truthful substring citation can have an unmet full-line requirement.

Coordinator `harness_result` exposes a compact `result.task_verification`
containing those flags and requirement IDs/kinds/pass/failure codes. Full source
paths, search details and citation ranges stay in the runner's retained result.
No contract produces no positive contract assertion. Process failure, timeout,
cancellation, or a subsequently observed nonzero runner exit cannot be promoted
to success by passing evidence predicates. A valid legacy final report also
undergoes the checks; an unmet contract can leave process status `completed`
while downgrading effective `task_outcome` from `succeeded` to `unverified`.

Even `contract_passed: true` does not mean the free-form answer is complete. A
worker can supply the required line and still draw a false conclusion in prose.
The host must assess that conclusion and any requirements outside these three
predicates before independent acceptance.

## Context and storage cost

The parent catalog still contains five tools. Its tool-definition array,
serialized with Python's default `json.dumps` separators and encoded as UTF-8,
is 5,718 bytes, compared with 4,118 before the optional contract schema: an
increase of 1,600 bytes. This excludes protocol wrappers and is a measured JSON
byte count, not a token count or every client's provider-facing request size.

The ordinary worker report schema and no-contract startup context do not gain
the contract text. Contract runs append bounded requirement projections and
only the instructions for kinds actually selected; the exact cost depends on
paths and literals. No new worker tool or upstream skill is loaded. Existing
complete-request admission still counts the resulting instructions, task,
selected schemas, history and tool results. The maximum contract size is a
validation ceiling, not a recommendation to send 24 long requirements.

Retain the private contract, reporting context, receipts, immutable snapshots,
report and terminal evidence together. The combined canonical verification
export, including task verification, remains within 256 KiB. A hash identifies
bytes; it is not authentication against another process running as the same
OS user or a worker with arbitrary filesystem-writing tools. Choose a narrowly
scoped evidence profile for this workflow.

## Troubleshooting and verification

- **Unknown `evidence_contract` or `--evidence-contract`:** inspect the loaded
  operation schema and actual executable path, then follow the coherent upgrade
  and parent reconnection procedure. A terminal and an existing parent may be
  using different revisions.
- **Contract rejected before dispatch:** inspect version, unique IDs, exact
  fields, normalized in-workdir paths, lowercase hashes, byte limits and selected
  tools. Hash the intended file's bytes, not an encoded path or normalized text.
- **`source_not_observed` / `source_claim_missing`:** the specified source was not
  indexed or not included in the final claims. Check the requested path and
  every observed source in the retained evidence. Do not fabricate a source ID.
- **`source_hash_mismatch`:** the retained source differs from the host's expected
  bytes. Preserve the failed run; inspect which input changed before preparing
  a new contract and task. Do not relax the pinned hash to obtain a pass.
- **`complete_line_not_cited`:** use the exact complete-line range returned by
  search's complete `containing_line`, including its terminator. A word match,
  neighboring lines or a synthesized range outside admitted text cannot pass.
  For future tasks requiring both full reads and exact lines, select read and
  search together and collect both results before reporting.
- **`read_incomplete`:** search results do not count as `evidence_read` coverage.
  If the required read was not done before reporting, publish an honest partial
  outcome and let the host decide the next task.
- **`complete_literal_search_missing`:** inspect exact query spelling, case and
  start offset. A suffix scan or a full read is not the required full scan.
- **`evidence_session_unverified` / `ambiguous_source`:** preserve the run and
  inspect receipt/session identity. Verification is deliberately conservative
  about combining separate evidence-server sessions.
- **Valid predicates, unsuccessful run:** inspect process and report status.
  A max-turns failure or cancelled run stays unsuccessful even if its previously
  observed bytes satisfy every predicate.
- **Correct evidence, wrong prose:** this is outside the automatic predicate
  check. Reject the conclusion through independent review; keep the canonical
  facts and failed answer for regression evaluation.

For implementation checks, run the focused suites, then the repository's
[required full validation](DEVELOPMENT.md#tests-and-acceptance):

```bash
python3 -m unittest discover -s tests -p 'test_evidence_task_contracts.py' -v
python3 -m unittest discover -s tests -p 'test_coordinator_evidence_contracts.py' -v
```

Record actual test counts, explicit skips and live outcomes in
[validation evidence](VALIDATION.md). A runnable example is not a claim that a
particular model passed it. Publish only the intended source and documentation
through the [signed commit and PR procedure](DEVELOPMENT.md#create-and-verify-a-signed-commit);
keep generated control files and private run evidence outside version control.
