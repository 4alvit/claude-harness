# Structured worker results

Automated `bin/harness run` tasks receive a dedicated control tool:
`mcp__reporting__report_result`. It records the worker's final self-report without
requiring the model to serialize its final conversational response correctly.
The runner still inspects the CLI result event and process exit. Neither a tool
receipt, a successful process exit, nor a worker's `succeeded` claim independently
proves that the application task met its acceptance criteria.

The opt-in [liveness and read-only retry controller](RUN_LIVENESS.md) retains
every attempt separately. An existing report blocks automatic replay, even if
the worker later fails to finish its farewell. Activity or successful local
cleanup never upgrades a self-report to independent acceptance.

## Worker contract

Finish all task actions and checks, then publish one report through `report_result`. Use these
fields, without additional properties:

```json
{
  "outcome": "succeeded",
  "summary": "The fixture's display name was updated and read back.",
  "evidence": ["A fresh fixture snapshot displayed the requested name."],
  "changes": ["Updated the display name in the task-owned fixture."],
  "blockers": [],
  "next_action": "Orchestrator: review the saved fixture evidence."
}
```

`outcome`, `summary`, `evidence`, `changes`, and `blockers` are required.
`next_action` is optional. Persistent reports use English unless the task
explicitly requests a different response language. Project documentation remains
English.

- `succeeded` requires nonempty evidence and no unresolved blockers.
- `partial` means some requested work remains or a dispatched action has an
  uncertain outcome. Describe that uncertainty and the relevant observations.
- `blocked` requires a concrete blocker, such as a denied permission or failed
  prerequisite.
- `needs_input` requires a concrete missing input. Never ask for passwords,
  tokens, or other secrets in the report.

`summary` is limited to 4,000 characters. Each list permits at most 64 nonempty
strings, each at most 2,048 characters. `next_action` permits 2,000 characters.
Whitespace-only strings and NUL characters are rejected. The complete encoded
report is limited to 96 KiB. Credential fields and arbitrary output-path fields
are not part of the schema. Do not include credentials inside any prose field;
free-text validation cannot reliably identify all secrets.

A successful call returns `recorded: true` and `independently_verified: false`.
It records what the worker claims and does not inspect the application's state.
After a successful call, end the task with a brief final response. Calling the
tool again returns `REPORT_EXISTS`; the existing record is not replaced.
A schema error before any record is created may be corrected and submitted
again. The worker contract permits at most two validation-only corrections for
`INVALID_REPORT` with `recorded:false`. No task action is repeated or inserted
between reporting attempts. Omit `next_action` when no next step is needed;
empty strings and null remain invalid. A reporting error never justifies
repeating an application mutation.

### Bounded correction hints

For recognized report-argument errors, the unsuccessful tool response also
contains a compact `correction` object. For example, claiming success without
observed evidence returns:

```json
{
  "field": "/evidence",
  "rule": "observed_evidence_required",
  "scope": "report_arguments_only",
  "repeat_task_actions": false,
  "preserve_observed_facts": true
}
```

`field` is a fixed schema path; the empty string means the whole report.
`rule` names the failed condition, such as `required_fields`, `bounded_text_list`
or `source_citation_schema`. These values never echo submitted property names,
source text or model prose. They are hints for the existing limited correction
attempts, not a new automatic retry loop or additional permission.

Preserve the observations while correcting their representation. If evidence
was not obtained, choose an accurate non-success outcome; do not invent
evidence. If blockers remain, do not remove them to make `succeeded` validate.
Only arguments change between these attempts; task actions are not replayed.

Missing required evidence claims receive a field hint, but receipt integrity,
context identity and existing-report errors do not. A missing hint is not
permission to keep retrying. Successful responses and report schemas are
unchanged, so the extra metadata consumes context only on an applicable error.
It improves error localization; it does not establish that a model will repair
its report, or that a valid report is factually correct. The guidance flags are
not an enforcement mechanism for revised prose or otherwise permitted tool
calls; existing host acceptance and tool permissions still govern those checks.

## Runner behavior and review

Every non-interactive run exposes `mcp__reporting__report_result` as a separate
completion control tool, including when the selected task tools are read-only.
It is outside the task-tool permission set and grants no task capability. The
runner prompt names this exception and supplies the exact report fields; a
plain final response still does not satisfy the report contract.

When a process exits normally without a valid report, the runner preserves its
final response in a separate private `unverified-output.json` sidecar, bounded
to 8 KiB of UTF-8. The sidecar identifies the source run, includes the full
response hash and byte counts, and marks the text untrusted and not independently
accepted. The coordinator verifies it against the exact retained terminal
event before exposing `result.unverified_output` and its path in
`result.references`. This is context for human review, not a worker report,
evidence of correctness, or permission to repeat task actions. Existing raw
run evidence remains unchanged. No sidecar is made for context-admission
failures, nonzero worker exits, or invalid structured reports.

### Evidence-selected reports

When any retained-evidence tool is selected, a new run pins
`evidence_required: true` in its private reporting context. Only that run's
reporting catalog adds the required `evidence_claims` array. Each observed
source has one `{source_id, read_complete, citations}` claim. `read_complete`
means cumulative `evidence_read` coverage, not a full search or complete search
excerpts. Each citation supplies `byte_start` and `byte_end`; the host derives
the exact quotation and physical line numbers from the retained bytes.
Optional `quote` and the optional pair `line_start`/`line_end` are additional
assertions and must match exactly if supplied. Prefer range-only citations to
avoid retyping source text. There are at most 32 sources, 16 citations
per source and 2,048 characters per quotation; the existing 96 KiB report limit
also applies. The canonical inspection plus checked claims is capped at 256 KiB
of UTF-8 JSON, including text generated from range-only references. Repeating a
large range cannot bypass this output bound. See the [complete contract](EVIDENCE_SEARCH.md) and
[runnable walkthrough](examples/evidence-verification/README.md).

The reporting adapter verifies these claims against private response receipts
and retained source bytes before its exclusive report write. False, missing,
unreturned or stale claims return `INVALID_REPORT`, `recorded: false`; correct
only report arguments. The instructions permit at most two corrections; the
hard execution bounds are the configured max-turns and timeout, not a separate
per-report attempt counter. A non-succeeded report
may use `evidence_claims: []`, for example when input retrieval was blocked.
That exception never produces a verified-claims result. No whole-file read is
required merely to report a narrow lookup accurately.

Finalization repeats the check against the latest receipts, including for
legacy final JSON, so that neither a fallback nor reads after publication can
bypass the contract. If a supplied report fails final verification, a normally
completed process becomes `invalid_output`; an existing process failure remains
a failure. A process ending without any valid stored or fallback report remains
`completed` with an `unverified` task outcome and the missing-report diagnostic. Original
stored reports are never rewritten. Ordinary profiles keep their original
catalog and historical runs without the new context are not migrated.

`result.json` and status metadata expose `evidence_verification`. Its `status`
describes receipt inspection (`verified`, `unavailable` or `invalid`), while
`claims_verified` separately records a successful structured claim check. These
are distinct from the worker's task outcome. Canonical `claims` include source
hashes, coverage and exact citation locations. The coordinator recomputes a
compact result rather than trusting a stored verification flag. Full evidence
remains in the referenced run files.

`narrative_verified` and `independently_accepted` remain false. In particular,
an accurate structured claim does not validate contradictory free text, a
prose query-count assertion, the absence of other errors or a causal diagnosis.
Consumers should use canonical checked facts for coverage/citations and apply
a separate task-specific acceptance check to conclusions. Receipts attest
locally admitted responses, not acknowledgement by the model, and are not an
authentication boundary against the same OS user or a worker with arbitrary
filesystem-writing tools. Multiple evidence-server sessions remain separate;
claim verification rejects a combined session history.

### Optional host-authored evidence requirements

`bin/harness run --evidence-contract PATH` and the parent's `harness_submit`
`evidence_contract` object pin explicit requirements before dispatch. Version 1
supports a complete physical-line citation, complete `evidence_read` coverage,
and an exact full-source literal search with a canonical match count. The
[task-contract guide](EVIDENCE_TASK_CONTRACTS.md) specifies each predicate, limits,
examples and recovery. Free-form `acceptance_criteria` are still not evaluated
by this mechanism.

The worker report schema does not gain a task-verification field: the host
checks ordinary evidence claims. Report publication rejects `succeeded` when
required predicates fail. A truthful partial/blocked report may preserve the
failure. Finalization rechecks the pinned contract and canonical evidence,
including a legacy final-JSON report. An unmet contract prevents an effective
`succeeded` outcome even if a process completed normally.

Run results add `evidence_contract_sha256` and `task_verification` only when a
contract was selected. `requirements_passed` describes the evidence predicates;
`contract_passed` also requires normal successful process completion and a valid
`succeeded` report. Their distinction matters when evidence was collected before
a timeout or turn-limit failure. The predicate-only result nested under
`evidence_verification.task_verification` does not assert process success.
Coordinator results expose a compact recomputed view. All views retain
`narrative_verified: false` and `independently_accepted: false`: even complete
required evidence can accompany a wrong explanation.

### Common result lifecycle

Automated runs add a `reporting` server to their private `mcp.run.json`; static
profile configurations remain unchanged. `--only-tools` continues to constrain
task actions. The reporting control tool is added separately, recorded in
`control_tools`, and grants no app, browser, network, shell, or arbitrary file
operation. `permitted_tools` and `selected_tools` describe the task-action set.
`omitted_tools` records all omitted profile tools. `disallowed_tools` records
only the omitted MCP tools passed to `--disallowedTools`; omitted native tools
are enforced through the CLI's `--tools` catalog narrowing. Explicit native
denials are unnecessary. In Claude Code 2.1.267, `--bare` removes `Write`, `Glob`,
and `Grep` from the available catalog even when selected. A run selecting any of
these therefore uses standard mode with explicit instruction, memory, hook, and MCP isolation;
other runs retain bare mode. See [CLI compatibility checks](CLI_COMPATIBILITY.md)
for the synthetic installed-CLI evidence and its limits.

At completion the runner uses the following precedence:

1. Read and validate this run's stored structured report.
2. If no stored report exists, accept a valid legacy final JSON object as a
   compatibility fallback. The same bounded schema validation applies.
3. If a stored report or its context is invalid, reject it and do not fall back
   to apparently successful final text. A normally completed process becomes
   `invalid_output` in this case.
4. Process failure, timeout, cancellation, permission denial, or an invalid CLI
   result event still prevents the task outcome from becoming `succeeded`.

The result records `report_source` as `report_result`, `legacy_final_json`, or
null. `report_error` identifies invalid structured evidence without including
raw private inputs. `task_outcome` preserves a valid report's outcome only after
normal process completion. A claimed success additionally requires any selected
evidence task contract to pass; otherwise that success becomes `unverified`.
Partial or blocked reports may truthfully retain unmet requirements.
`independently_accepted` remains false. A normal exit with ordinary prose and no
valid report is `completed` with an `unverified` task outcome.

New runner results also include `diagnostic`, either null or a bounded object
with `code`, `source`, `retryable_unchanged: false`, and `next_action`:

- `context_budget_exceeded`: the CLI's error event identifies the harness's
  complete-request admission rejection. It is not proof of provider overflow.
- `max_turns_exceeded`: the CLI reports its turn limit.
- `invalid_worker_report`: stored report validation failed.
- `missing_worker_report`: normal process completion supplied neither a valid
  stored report nor valid legacy final JSON; task outcome stays `unverified`.
  A separately retained, bounded `unverified-output.json` may be available for
  review; its contents are untrusted and never promoted to a worker report.

These codes use terminal/report evidence, never a keyword in successful prose.
Unknown provider errors remain unclassified. Diagnostic text does not echo raw
provider errors or task contents. Timeout, cancellation and uncertain execution
retain their existing semantics. There is no automatic retry or model switch.
The coordinator includes the diagnostic when reconciling new final results,
including runs whose runner predates this field. Already finalized database
results and historical run files are not migrated or rewritten.

Generic structured reporting validates format and run identity, not factual
correctness. Evidence-selected reporting additionally checks canonical source
claims and any selected host-authored predicates, within the limits above.
A cited historical size increase is not a future allowance; independently read
the configured limits and measured build output. Likewise, a model training or
preflight result is not authorization to publish. Verify the actual gate and
negative paths. Correct formatting cannot replace these source-specific checks.

Review the original task, tool observations, resulting files or application
state, and concrete acceptance checks before accepting a run. For example,
creating a document is separate from verifying its contents and rendered pages;
clicking Submit is separate from observing a server's accepted result. Keep
independent acceptance evidence separate from the worker's assertions.

For a complete read/report/host-check sequence, follow the
[post-upgrade walkthrough](examples/post-upgrade/README.md). For multi-stage
code delivery, the [code example](examples/code-workflow/README.md) shows
candidate-bound checks and review. A workflow's `ready` means those configured
contracts passed; `independently_accepted: false` remains intentional until the
host assesses the actual diff and evidence. Neither readiness nor the walkthrough
automatically publishes an accepted-memory receipt.

Interactive sessions retain their existing terminal workflow. They do not
receive this single-assignment control tool: one interactive session may contain
multiple user tasks, and the runner does not capture its terminal transcript or
claim an overall task outcome. Use a bounded automated run for a retained
structured completion report.

## Stored evidence and integrity

The runner creates `report-context.json` exclusively in its new private
`.runs/<run-id>` directory. The context contains the run ID, a fresh random
nonce, and the directory's device/inode identity. The runner retains the nonce
in memory and exports only `HARNESS_RUN_DIR` for the MCP process. The tool accepts
no run ID, nonce, output path, credentials, or other destination argument.

The server writes `worker-report.json` once, with the run identity, context
nonce, UTC reporting timestamp, canonical report fingerprint, and report body.
It atomically publishes a complete file without replacing an existing path.
Files have mode `0600`; the containing run directory must be private and owned
by the current OS user. Readers and writers pin directory descriptors and reject
symlink components, symlink files, hardlinked files, FIFOs, malformed JSON,
duplicate JSON keys, oversized records, and contexts copied from another run.
The in-memory expected nonce prevents a replaced old context from silently
becoming the current run's context.

These checks detect accidental corruption, stale-run contamination, and
unsupported replay. They are not an authentication boundary against the same OS
user. A workspace worker with Bash, or another same-user process, can access
local files. The fingerprint establishes content consistency, not truth or
independent acceptance. A copied report, a valid fingerprint, or a matching
nonce is never a substitute for reviewing actual task evidence.

All artifacts remain local under `.runs`; do not publish them with source code.
The context nonce is correlation data, not an API credential. Report evidence
and task content may contain private data and must be handled accordingly.

## Worker instruction provenance

`command.json`, `status.json` and emitted run metadata include `worker_instructions` for
new runs. Its `sections` list identifies selected capability rules; `sources`
records each trusted file's path, UTF-8 byte count and SHA-256. Top-level
`utf8_bytes` and `sha256` describe the assembled static contract, including its
separators. `system_prompt_file`, `system_prompt_utf8_bytes` and
`system_prompt_sha256` describe the final harness append prompt after dynamic run
instructions, including automated reporting rules where applicable.

That exact prompt is saved as private `system-prompt.md` (mode `0600`). The
recorded command points to the snapshot instead of duplicating it inline.
This is the harness's `--append-system-prompt`, not Claude's complete provider
request: native system instructions, tool schemas, skills, task and history are
separate. Hashes establish consistency with saved inputs, not instruction
authenticity against same-user edits or successful task execution. Older run
records do not have this additive metadata and are not rewritten.

## Maintainer API and checks

`lib/run_reports.py` exposes:

- `TOOL_NAME`: the exact CLI name `mcp__reporting__report_result`.
- `server_config(root)`: the local server entry for a `reporting` MCP key.
- `prepare_run(directory, run_id)`: create exclusive context and return its nonce.
- `store_report(directory, report)`: the MCP-side single-assignment operation.
- `read_report(directory, run_id, nonce)`: return a normalized report, return
  `None` when no report was submitted, or raise `ReportError` for invalid data.
- `validate_report(value)`: validate a parsed structured or legacy report.

The server is standard-library-only. `reporting/reporting-mcp` prefers the FCC
Python interpreter, accepts `HARNESS_REPORTING_PYTHON` as an explicit interpreter
override, and otherwise uses `python3`. `reporting/reporting-mcp --check` returns
the exact tool catalog without creating a report or making network requests.

Run the offline reporting tests from the project directory:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_*report*.py'
```

The tests exercise the actual stdio protocol and local file operations, including
schema limits, duplicate submissions, malformed requests, private file modes,
symlink/FIFO/hardlink rejection, record fingerprints, and cross-run/context
contamination. They do not establish live model quality or application-task
acceptance.

## Source-bound fact contracts

`lib/delivery_acceptance.py` adds deterministic checks for bounded factual tasks.
A host supplies named source excerpts and a version 1 contract. Each claim has
`id`, `source`, `kind` (`quote` or `number`), `quote`, and `value`. The expected
quote must occur verbatim in the named source. A numeric value is finite decimal
text and must occur as a number in that quote; a quotation's value equals its
quote. At most 24 claims and 64 KiB of source text are admitted. The expected
complete facts summary must also fit the existing 4,000-character report limit;
impossible output contracts are rejected before dispatch. The canonical
correct facts payload must also fit the existing report summary limit; split
a large contract or shorten its exact excerpts before dispatch.

The worker's ordinary report schema is unchanged. Its `summary` is a string containing serialized JSON (pass the string to the
reporting tool, not a nested object). The serialized value has this shape:

```json
{"facts":[{"id":"billing-day","source":"plan","quote":"Billing starts on day 17.","value":"17"}]}
```

Every requested fact must appear exactly once. Unknown facts, missing reports,
duplicate JSON keys, altered citations, wrong numbers and non-successful reports
fail the contract. Numeric comparison uses decimal arithmetic, not binary float
rounding. This validates the host's explicit facts against the supplied source;
it does not establish that the source is current, complete or trustworthy, nor
validate unrelated prose. The result always keeps `independently_accepted:false`.

## Recovering a missing report without repeating actions

`bin/recover-report` is a host-only, explicit recovery path. It never edits an
original `.runs/<run-id>` directory or promotes its status. Preparation requires
a finished automated run, consistent terminal status/result evidence and no
live run control lock. A failed original remains failed even if its evidence
can be described correctly. The operator chooses the historical evidence;
there is no automatic selection of arbitrary files or new live observations.

Create a private manifest whose source paths are relative to the original run:

```json
{
  "sources": [
    {"id":"plan","path":"stdout.jsonl","start_byte":0,"max_bytes":4096}
  ],
  "questions": {
    "billing-day":"What day does billing start? Quote only the shortest complete supporting sentence."
  },
  "contract": {
    "version":1,
    "claims":[
      {"id":"billing-day","source":"plan","kind":"number",
       "quote":"Billing starts on day 17.","value":"17"}
    ]
  }
}
```

Replace the example with an actual retained excerpt and host-checked facts.
Every new manifest must include a host-authored question for each contract claim
ID, with no missing or additional IDs. Questions must be nonempty UTF-8 text,
at most 2 KiB each and 8 KiB combined. Describe exactly which fact and quote extent
is needed, without giving the expected answer. A claim ID alone is not a question:
an ID such as `c1` cannot distinguish a billing day from a retry interval in the
same excerpt. Questions are instructions to extract a report from frozen evidence,
never permission to perform the original task again. The model receives the
questions and claim IDs/source IDs/kinds; expected quotes and values stay in the
host's contract. The host remains responsible for making each question precise
enough to identify its pinned quote and value.

Byte slices must begin/end at UTF-8 boundaries. Source files are bounded at 32 MiB,
selected source text at 64 KiB and the complete frozen snapshot at 96 KiB. A
larger transcript needs a smaller retained artifact or a narrower task, not an
unbounded retry. Credentials must not be included in excerpts.

```bash
bin/recover-report prepare --run-id 20261009T120000Z-12345678 \
  --manifest .state/recovery-manifest.json
# Use the recovery_id returned by prepare:
bin/recover-report run recovery-REPLACE_WITH_RETURNED_SHA256 --model north --timeout 120
```

Preparation rejects changed content when the same source file supplies multiple
excerpts. It freezes selected text, source-file hashes, the contract, questions, source
status and process exit in `.state/report-recovery/<recovery-id>/snapshot.json`.
Its content hash is the recovery ID. New schema-3 snapshots include the questions
and their digest in the reconstructed prompt and task hash. Shared reporting
instructions retain their separate `prompt_version:2`. Existing schema-2 snapshots
remain readable and render exactly their original prompt; questions are never
silently added to historical snapshots. Inspect a legacy snapshot before using it:
if its fact request is ambiguous, prepare a new schema-3 snapshot with explicit
questions and retain the old evidence. A snapshot without versioned prompt
evidence cannot be dispatched; prepare a new snapshot from the same unchanged
source and retain the old one. `run` starts at most one new harness run
with `--report-only --profile workspace --max-turns 3`: it has the reporting
control tool and **zero task tools**. No skill, previous conversation, browser
session or live workspace context is inherited. The model sees only the bounded
frozen excerpts and the fact questions; it cannot reread a changed source or
repeat an application action. The generated task file is not trusted as a new
input: it is constructed from the pinned snapshot at dispatch.

`dispatch.json` records the preassigned recovery run ID before launch. If the
host is interrupted, another `run` call may collect that same terminal run; it
never starts a replacement. A dispatch without terminal evidence needs human
inspection. Every stage remains inspectable in its own `.runs` directory.
`receipt.json` records the recovered report, factual failures, both run IDs,
original status and `delivery_contract_passed`. It is single-assignment. Collected
recovery runs must have matching terminal status/result records, a finish time,
and the bound report-only task, workdir and empty task-tool catalog. A consistent
failed recovery produces a false receipt; contradictory state is rejected. Source
changes after preparation, snapshot changes, symlinks, hard links and duplicate
receipt writes fail closed. These checks detect drift; they are not protection
against a malicious process running as the same OS user.

For an independently prepared report, record it without starting any worker:

```bash
bin/recover-report record recovery-REPLACE_WITH_RETURNED_SHA256 \
  --report .state/proposed-report.json
```

This also checks the frozen fact contract and leaves independent acceptance
false. `delivery_contract_passed` requires factual checks, a completed recovery
stage (when dispatched) and a normally completed original process. It never
changes the original task outcome, coordinator job, candidate or accepted-memory
receipt. A recovery is evidence for a host decision, not that decision itself.

Troubleshooting: an absent/false report yields a retained failed receipt rather
than another model attempt; reduce or correct the host's evidence/contract and
prepare a new explicit recovery only after inspecting the failure. An active
source, changed evidence or uncertain recovery dispatch must be investigated
before proceeding. Never rerun the original action to fix report formatting.
See [delivery evaluation](DELIVERY_EVALUATION.md) for the frozen regression set.
