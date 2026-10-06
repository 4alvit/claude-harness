# Prepared workspace and services acceptance

These smoke tests separate a worker's self-report from independently checked
results. Prepare a new fixture for every attempt. The preparation command creates
a private directory and a separate manifest under `.state/smoke-fixtures`.
It prints the exact working directory, manifest, task file, profile, and tool
subset to use. It does not start a model or make a service request.

For the separate outcome-oriented North/Nemotron evaluation, see the
[published prompts and fixtures](examples/delivery-evaluation/README.md).
Its host checks complement these exact-sequence smoke contracts; they do not
replace them or claim general model quality. [Task recipes](TASK_RECIPES.md)
cover other tool subsets, skills and context measurements.

For a simpler installation check, follow the
[post-upgrade MCP walkthrough](examples/post-upgrade/README.md): reconnect the
current chat, read three synthetic rows and check the saved result independently.
For candidate delivery, use the [code workflow walkthrough](examples/code-workflow/README.md)
with a failing baseline, external oracle and candidate-bound receipts. These
examples have their own host checks; do not pass them to `bin/verify-run`, which
expects the specific fixture manifests described below.

## Workspace code fixture

```bash
bin/smoke-fixture prepare workspace
```

The directory initially contains only `records.json`: 19 unpredictable synthetic
records with repeated groups and integer amounts, including possible negative
amounts. The external manifest records its fingerprint and the task fingerprint.
The expected result is not placed in the worker's directory.

Use the printed paths in a bounded launch:

```bash
bin/harness run --profile workspace --model north \
  --workdir /ABSOLUTE/PREPARED/DIRECTORY \
  --task-file /ABSOLUTE/HARNESS/tasks/workspace-smoke.md \
  --only-tools Read,Write,Bash --timeout 180 --max-turns 12
```

The current `workspace-code-readback-v3` contract requires Read once for
`records.json`, Write once for `aggregate.py`, Bash once with exactly
`python3 aggregate.py`, and a final Read once for `summary.json`, in that order.
The Write content is a string
of Python source. The program uses standard-library JSON, collection, and path
operations to calculate counts and sums and write the sorted `summary.json`.
It must not hardcode records or totals, modify the input, access another
directory, use the network, or control desktop applications. After reading back
the complete output with only the Read `file_path` argument, it then publishes
one immutable report through `report_result`. Validation-only correction rules
are described below.

The verifier independently computes the aggregate from the original input and
compares the saved output with strict JSON numeric types. It also checks input
integrity, the script's match to the recorded Write content, its syntax/import
list, the exact Bash command, and the three expected files. The final Read tool
response must contain the complete expected JSON, matching both the saved output
and the independently calculated result. This verifies the
observed fixture result; it is not proof that the generated program handles
every possible input. The verifier does not execute generated code.

The first workspace fixture used direct mental aggregation and a JSON Write.
Its preserved 2026-10-02 run exposed bare-mode native Write suppression and an
incorrect aggregate attempt. The CLI's `--bare` behavior was subsequently
confirmed with a synthetic provider; an earlier Edit/Write alias hypothesis was
not the cause. The maintained contract was changed
to an executable aggregation task. Original task hashes, manifests, and failed
run evidence were retained. The current verifier deliberately requires the
current versioned readback contract and must not turn that historical failure
into a success. A workspace manifest without `workspace-code-readback-v3` is
rejected by the current verifier; old manifests and acceptance records are not
rewritten.

## Offline service fixture

```bash
bin/smoke-fixture prepare services
```

The prepared workdir is empty. Launch using its printed path:

```bash
bin/harness run --profile services --model north \
  --workdir /ABSOLUTE/PREPARED/DIRECTORY \
  --task-file /ABSOLUTE/HARNESS/tasks/services-smoke.md \
  --only-tools mcp__services__services_status --timeout 180 --max-turns 12
```

The worker calls `services_status {}` exactly once and then publishes one report.
New `services-offline-v2` manifests use the validation-only correction rules
below. Preserved `services-offline-v1` evidence keeps its original single-attempt
report contract. Acceptance checks the actual offline response, capability catalog,
per-service unverified authentication/access fields, and absence of any other
task tool calls or created fixture files. It does not probe remote identities,
read workplace content, or send messages. Success establishes only that the
offline adapter summary works through this worker route.

## Verify a completed attempt

Use the run ID printed by the harness and the matching preparation manifest:

```bash
bin/verify-run RUN_ID --manifest /ABSOLUTE/PREPARED/MANIFEST.json
```

Exit 0 means every acceptance check passed; exit 2 means a mismatch, missing
artifact, or failed check. A process exit of 0 or a confident final answer from
the model cannot substitute for acceptance. The verifier is read-only; save
its JSON output separately when retaining an acceptance record.

Both fixtures require a fresh structured reporting artifact and exactly one
successful publication with its paired receipt. Under the current versioned
contracts, up to two preceding report attempts may be corrected only when their
inputs independently fail the report schema with `INVALID_REPORT` and the tool
returns `ok:false`, `code:"INVALID_REPORT"`, `recorded:false`, and an error result.
All report attempts must form the final contiguous tool-call sequence. No task
actions can occur after reporting starts, and no tools can be called after the
successful publication. Other report failures, replay, uncertain publication,
task-tool failures, or additional attempts are rejected. The report schema and
single-assignment report store are unchanged.

The verifier also validates the profile, task fingerprint, working
directory, tool catalog, tool call/result identities and ordering, run IDs,
session IDs, completion status, and pinned requested model across the command,
wrapper environment, model selection, and CLI initialization. Recorded catalog
eligibility must show zero pricing, tool support, and freshness at launch.
These checks establish the requested route; they do not reveal the actual
upstream model/provider selected behind an intermediary.

General Bash and local evidence files are accessible to the same OS user. These
fixtures and checks are not an OS sandbox or an authentication boundary against
that user. The workspace task grants only the exact fixture operations.

A provider 429, failed tool call, mismatched result, or missing report is failed
or blocked evidence. Preserve it. Do not clear provider admission state, repeat
an uncertain external operation, or rewrite an earlier manifest to obtain a
passing result. A deliberate later attempt needs a new prepared fixture and a
recorded reason, such as a concrete implementation fix.

## Recorded live evidence on 2026-10-02

The offline service fixture passed independent acceptance in run
`20261002T210838Z-34e98357` using the explicitly selected North route. Rechecking
that preserved run with the latest verifier also passed. It performed one
offline `services_status` call and one recorded report, without remote identity
probes or workplace content access.

Workspace runs `20261002T210838Z-ae8d77a6` and
`20261002T211154Z-9f59c9e3` were rejected. The latter produced the correct
aggregate but substituted a Bash file write after the unavailable native Write
tool failed, so correct output did not excuse violating the task contract.
Their original inputs, task hashes, transcripts, and acceptance records remain
unchanged.

After the confirmed bare-mode Write fix, fresh run
`20261002T211903Z-ccdb362a` failed with an upstream Cohere HTTP 400 reporting an
empty message in its request. It produced no output or report artifact and was
rejected. No automatic repeat was attempted.

After deployment of the empty-assistant compatibility fix, an explicitly
authorized fresh run `20261002T212329Z-b6e6134a` completed without an API or tool
error. Native Write created the script, the exact execution command succeeded,
and the independently recomputed aggregate matched all 19 records and four
groups. The input, expected file set, pinned requested route, and structured
report checks passed. However, the worker made an extra Read of `summary.json`
to verify its output, so it violated that run's then-current exact one-Read requirement.
Strict acceptance remains rejected; the verifier was not relaxed to turn the
attempt into a pass. This establishes working file creation and computation
while retaining the task-contract failure.

The future contract was intentionally revised to require a final output Read,
which is useful observation in a real coding workflow. The exact allowed sequence
remains bounded; arbitrary extra reads or shell commands are not accepted. The
new manifest identifier and task fingerprint prevent this revision from changing
the historical rejected result.

The fresh v2 run `20261002T212610Z-908201da` followed all four task actions
exactly. Its script, execution command, final Read response, and independently
recomputed aggregate passed validation, including input integrity and the pinned
requested route. Overall strict acceptance was still rejected: the worker first
submitted an invalid report with an empty optional `next_action` field, received
`INVALID_REPORT` with `recorded:false`, and then submitted a valid report. The
then-current exact-once reporting contract counts both calls. The final report was recorded,
but the rejected attempt and its unchanged acceptance record remain part of the
evidence. No automatic live repeat was performed.

The subsequent v3 workspace contract intentionally distinguishes rejected
validation attempts from report publication, matching the runner's existing
documented correction behavior. Its new manifest ID prevents the previous v2
attempt from being reinterpreted as a pass. Task effects, the exact four task
actions, output readback, and independent aggregate checks remain unchanged.

The fresh v3 run `20261002T213102Z-2a6a10b7` passed all 33 independent acceptance
checks using the pinned North route. It performed exactly two Reads, one native
Write, the single `python3 aggregate.py` command, and one successful report
publication. No report correction was needed. The independently recomputed
aggregate matched all 19 input records and four groups; the final Read matched
the saved output, the input remained unchanged, and only the three expected
fixture files existed. The acceptance record is
`.runs/20261002T213102Z-2a6a10b7/acceptance.json`, bound to preparation manifest
`.state/smoke-fixtures/workspace-704d058756a43dec4db032c6.manifest.json`.
This verifies the requested CLI route and the observed coding workflow for this
attempt, while actual upstream model/provider identity remains unverified.

The 22 offline acceptance tests pass, including validation-only report recovery
under workspace v3 and services v2, strict preserved services v1 behavior, and
negative cases for replay, malformed receipts, task errors, and altered output.
An independent read-only review and additional mutation checks found no blocking
acceptance defects. Earlier rejected live records remain unchanged.

Run the no-network acceptance tests with:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_smoke_acceptance.py'
```
