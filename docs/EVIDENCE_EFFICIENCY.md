# Evidence output efficiency

The host can now measure how much retained evidence was returned by a worker's
successful evidence calls. This helps choose between complete reading and
focused retrieval using observed bytes instead of a model's estimate of its
own context consumption.

![Measured full reading and focused retrieval](assets/evidence-output.svg)

## Read the metrics

Canonical evidence verification and the existing coordinator `harness_result`
response expose `evidence_verification.usage`. The coordinator recomputes it from
retained receipts; editing a saved result's claimed counters does not change
verified usage. No new MCP tool or worker startup instruction is required.

- `admitted_responses`: successfully admitted, persisted response receipts.
  Failed calls, admission refusals and failed receipt writes are excluded.
- `responses_by_tool`: counts for the evidence tools that actually returned an
  admitted response. An index call has payload cost even when it returns no text.
- `canonical_payload_utf8_bytes`: sum of the exact canonical JSON response bytes,
  with UTF-8 encoding and JSON escaping. Repeated reads count each response.
- `unique_returned_source_bytes`: union of returned text ranges for each immutable
  source identity. Repeated/overlapping excerpts count only once here; distinct
  source identities count separately even when their text is identical.
- `source_identity_count` and `session_count`: scope of the verified observations.
  Cross-session usage aggregation does not combine their claim-verification
  authority. Claims still require one valid evidence session.
- `repetition`: consecutive admitted responses with the same tool, canonical
  saved JSON arguments (including normalized defaults), immutable source identity
  and verified result digest.
  `repeated_response_count` excludes the first response in each chain;
  `longest_identical_run` includes it. A chain of three or more sets
  `advisory: "inspect_repeated_evidence"`. Different arguments, sources or results
  break the chain, as does any other admitted evidence call. Sessions never join
  a chain. Failed/unpersisted attempts and non-evidence tools are outside this
  observation and neither increment nor reset it.
- `delivery_acknowledged: false` and `model_tokens_measured: false`: this is
  admitted payload accounting, not proof the client/model consumed a response.

Unavailable or invalid receipts return `usage: null`. An empty, unverified store
is not a verified zero-cost run. Canonical inspection includes its own status;
failed runs do not become successful merely because some usage can be measured.
The existing receipt format, source ranges and acceptance predicates are unchanged.

These numbers exclude JSON-RPC framing, error responses, other tools, system
instructions, provider history replay, images and model tokenization. They are
neither total context usage nor billing. Use [context admission](CONTEXT_BUDGET.md)
for the separate whole-request guard.

## Inspect repeated evidence in the terminal

From the installation that owns a retained run:

```bash
bin/harness-console evidence --run RUN_ID
```

Replace `RUN_ID` with its retained ID, not a directory path. This opt-in command
recomputes the counters from verified receipts and prints a bounded summary.
It does not print source text, queries, arguments or source paths. It ignores
claimed counters in saved result JSON. Normal `watch` refreshes do not replay
the evidence store, and the command does not launch a model or retry a task.

An advisory invites a parent or operator to inspect earlier evidence and decide
whether a narrower follow-up would help. Repeated results can be legitimate;
`task_progress_inferred` is always false. No response is suppressed, no task is
cancelled, and no model receives an automatic reminder. A nonrepeating run can
still be unproductive. Missing/invalid receipts remain unavailable/invalid, not
zero usage; the inspection exits 2 when verified usage is unavailable. Exit 0
means this inspection succeeded, not that the reviewed task passed.

This diagnostic adapts one small idea from DeepSeek Harness. The
[pinned-source assessment](DEEPSEEK_ADOPTION.md) explains its intentionally
narrower scope and the existing features we kept.

## Reproduce the offline comparison

From a checkout, using a supported Python interpreter:

```bash
python3 evals/evidence_output/benchmark.py
```

It creates temporary local snapshots and receipts, compares two strategies,
verifies the same exact line with the host's source contract, prints a compact
JSON result and removes its temporary data. No provider, credential, CLI agent,
network service or optional package is required. No global state is initialized.

The fixed 1,200-line multilingual log contains 92,419 UTF-8 bytes. The recorded
macOS run on 19 October 2026 produced:

| Strategy | Admitted calls | Canonical payload bytes | Unique returned source bytes | Complete read |
| --- | ---: | ---: | ---: | --- |
| Complete paged reading | 13 | 105,085 | 92,419 | Yes |
| Search plus focused reading | 3 | 3,237 | 207 | No |

Both satisfy the same exact-line requirement. The second strategy uses **96.92%
fewer canonical payload bytes in this fixture**. Source paths are included in
provenance, so host temporary-path lengths can change the precise byte totals.
The corpus hash, measured counters and comparison are returned by the script.
This does not measure model quality, latency, token savings or arbitrary tasks.

A request to inspect every byte must still use complete reading. Finding one
correct line cannot satisfy a complete-read requirement. This comparison uses
a line requirement deliberately and does not relax that distinction.

## Use the observation in real work

Give the parent a narrow objective, for example:

> Use the evidence profile with index, search and read only. Find the complete
> line containing `protocol_crc_failure` in the named log. Return its exact
> quotation and source range. Do not claim a complete read unless all source
> bytes were actually returned through evidence_read. After completion inspect
> the verified usage and task result before deciding whether a follow-up is needed.

Use [evidence task contracts](EVIDENCE_TASK_CONTRACTS.md) when the line/read/search
predicate must be enforced by the host. Compare runs with the same source,
objective and contract. Include failures and unavailable measurements; do not
select only cheap successful attempts.

For comparisons of actual model answers, use the separate
[delivery evaluator](DELIVERY_EVALUATION.md). Its `--plan` mode validates a native
or FCC matrix without starting a model. Running the planned matrix is explicit
and uses the selected account; this offline byte comparison is not such a run.

## Troubleshooting and upgrades

If usage is missing, the run may predate the change or may not have selected
an evidence tool. Inspect it with the updated host after following the normal
[upgrade steps](INSTALLATION.md#upgrade-an-existing-installation). Existing valid
version-1 receipts can be replayed; do not replay task actions merely to create
metrics. Invalid or incomplete receipts need investigation, not guessed counters.

A small usage value can coexist with a failed task. A large value can be required
by complete-read acceptance. Keep payload efficiency, factual correctness,
process completion and independent review as separate observations.
