# Retained evidence and richer delivery

These extensions address two practical gaps: long tool results can conceal a
relevant failure after truncation, and a basic title/bullets presentation is not
enough for a finished data report. They reuse the current coordinator, report
contract and independent acceptance rather than installing a second agent
framework. All four parent clients use the same five coordinator MCP tools.

## Architecture and context

1. The parent discovers a recipe or exact tool subset with
   `harness_capabilities`. Discovery returns bounded metadata, not every manual.
2. The coordinator freezes the chosen skills and task contract. Its profile and
   exact allowlist determine worker access; the skill does not add permissions.
3. The `evidence` backend snapshots only explicitly requested local UTF-8 text
   into the current run's private artifact directory. Search and read operations
   return exact source ranges and hashes, with separately labelled query spans
   and complete short-line citations. Search is deterministic literal
   matching, not semantic search, generated summaries or a vector database.
   Session coverage separately counts unique read-page bytes and returned text
   (including search excerpts). A full query scan does not imply full reading;
   even complete text delivery does not establish review or diagnosis. See
   [coverage semantics](EVIDENCE_SEARCH.md#coverage-without-overclaiming).
4. The existing artifact backend produces native PPTX objects or bounded static
   diagrams from structured data. Conversion and inspection remain separate
   operations; neither alone proves a correct visual result.
5. The worker submits a structured report; selected evidence tools add required
   source claims checked against retained response receipts. The parent verifies
   task-specific values, files and rendering before acceptance. Retrieved
   text does not become trusted instructions or accepted memory.

No external hooks intercept other clients. No automatic log capture, arbitrary
code executor or cross-project index is added. A web page must first be saved
through an appropriate authorized tool before this local evidence backend can
index it. Existing output limits and admission checks remain active.

Runs without selected evidence tools load no evidence server. Its instructions
are selected with those tools; the existing `full` + Bash exception deliberately
retains every capability guard. The evidence profile is text-only and requires
no desktop lock. Native PPTX creation and inspection
also work with a text-only route; PDF image review requires an image-capable
route. No frontend JavaScript or new dependency is added. Detailed schemas and
examples stay in these manuals and only selected skills enter worker context.

## Install or upgrade

Follow [installation](INSTALLATION.md#upgrade-an-existing-installation) to drain
jobs, stop all parents sharing the pool, back up state and upgrade the checkout.
Run `bin/setup` using the reviewed Python environment. It creates
`mcp.evidence.json` and adds the optional server to `mcp.full.json`. The runner
still filters out every unselected MCP server. Do not copy absolute generated
configuration paths between checkouts.

Evidence uses the Python standard library. Its standalone launcher accepts
`HARNESS_EVIDENCE_PYTHON`; generated configuration uses the setup interpreter
or explicit `FCC_PYTHON`. Office delivery uses the selected artifact runtime:
the [FCC wrapper environment or native Python command](INSTALLATION.md#artifacts-research-and-services).
`HARNESS_SOFFICE` is needed only for conversion
or explicit spreadsheet recalculation. Poppler performs PDF rendering; the
artifact readiness check still requires it and a supported font even for a
text-only artifact subset. See [native presentations](NATIVE_PRESENTATIONS.md).

```bash
evidence/evidence-mcp check
artifacts/artifacts-mcp check
bin/harness profiles
bin/harness skills
bin/doctor --profile evidence --model north
```

`north` is an example reviewed text route: check the current catalog before a
live run. Readiness does not prove task acceptance. Reconnect each parent MCP
session after upgrading and verify that its discovery includes `evidence` and
the recipes below. An old process must not share the pool with the new runtime.

## Calls from Claude, OpenCode, agy or Codex

Use the existing [client configuration guide](COORDINATOR.md). These are objects
passed to `harness_submit`, not terminal commands. Replace the example absolute
path and task filenames with actual authorized inputs. Recipe constraints may
be narrowed, not widened.

```json
{
  "recipe": "evidence-diagnosis",
  "task": "Index gateway.log. Find disconnects and protocol failures, retrieve their surrounding lines, and cite source hashes and exact ranges. Distinguish observations from hypotheses and disclose incomplete coverage.",
  "workdir": "/absolute/path/to/diagnostic-inputs",
  "idempotency_key": "gateway-diagnosis-001"
}
```

```json
{
  "recipe": "native-presentation",
  "task": "Create a two-slide editable PPTX. Chart categories are Off-peak, Partial-peak, Peak; USD/kWh values are 0.2256, 0.4276, 0.5381. These are synthetic example inputs, not a current tariff lookup. Add a table with the exact numbers. Inspect the saved chart values and table. Do not claim visual review.",
  "workdir": "/absolute/path/to/diagnostic-inputs",
  "idempotency_key": "native-tariff-deck-001"
}
```

```json
{
  "recipe": "structured-diagram",
  "task": "Create delegation.svg with layout sequence, participants parent and worker, and ordered messages parent to worker labelled Task then worker to parent labelled Evidence. Preserve direction and order; disclose that rendering has not been independently reviewed.",
  "workdir": "/absolute/path/to/diagnostic-inputs",
  "idempotency_key": "delegation-sequence-001"
}
```

```json
{
  "recipe": "review-spec",
  "task": "Read requirements.md and review the supplied candidate revision. Report every requirement ID as satisfied, violated or not verified, with current source evidence. Follow affected behavior through all providers listed in requirements.md. Do not edit files or claim tests were run.",
  "workdir": "/absolute/path/to/repository",
  "idempotency_key": "spec-review-001"
}
```

Poll/collect with the returned job ID through the existing coordinator contract.
Retain the same idempotency key when reconciling an uncertain submit; use a new
key for genuinely new work. A successful submission is not completion.

For a direct runner, place the actual task text in a file:

```bash
bin/harness run --profile evidence --model north \
  --only-tools mcp__evidence__evidence_index,mcp__evidence__evidence_search,mcp__evidence__evidence_read \
  --skill engineering-diagnosis --workdir /absolute/path/to/diagnostic-inputs \
  --task-file /absolute/path/to/task.txt --timeout 240 --max-turns 12
```

The runner does not accept `--recipe`; recipes belong to coordinator submission.
For a narrower already-indexed snapshot, the three backend tools can be selected
individually, but a new run cannot reuse another run's source ID. Index that
run's explicitly provided input again. Do not remove source provenance to reduce
context. For visual deck delivery, submit a separate artifact job with the
actual existing PPTX in its authorized working directory and exact conversion,
inspection and rendering tools; use a reviewed image-capable model.

## Acceptance and troubleshooting

New evidence-selected runs require structured source claims backed by private
admitted-response receipts. The reporting adapter checks them before storage;
the runner checks again at completion, and the coordinator recomputes its
compact verification. The canonical result supplies coverage and physical
citation lines independently of the worker's prose. A passed claim check is
not general task acceptance: source relevance, query-count conclusions and
diagnosis still need their own criteria. See the
[verification architecture and examples](examples/evidence-verification/README.md).

- **Missing tool/profile:** regenerate configuration and reconnect the actual
  parent. Check `harness_capabilities` in that session, not just a standalone CLI.
- **Evidence not found:** source IDs belong to a run. Preserve the source file
  and create a new snapshot in the new run; do not copy private store entries.
- **No search hits:** matching is literal and case-sensitive. Read the relevant
  range or query the actual source spelling. This is not proof of no failures.
- **Incomplete text:** follow returned offsets and report coverage honestly.
  Both search and read have strict per-response and session budgets.
- **PPTX rejected:** keep chart data within the documented native subset. A
  generic workbook/OLE attachment is not equivalent to passive chart data.
  Do not disable the conversion validator. Split dense content into more slides.
- **Diagram rejected:** check layout-specific fields, known node IDs and
  before/after endpoint membership. A removed endpoint cannot support an
  after-phase edge. Sequence order is the supplied edge order.
- **Specification lacks evidence:** return `not verified`, not `satisfied`.
  The `review-spec` recipe cannot run shell tests; host checks are separate.

Run the required suite and the artifact-runtime tests documented in
[native presentations](NATIVE_PRESENTATIONS.md) and [evidence search](EVIDENCE_SEARCH.md).
For a realistic evaluation, plant a known failure near the end of a long log,
verify a deck's chart cache and literal workbook against its inputs, inspect the
rendered output, and check an intentionally violated provider requirement.
Measure whole-run context, time, all attempts and host intervention. Upstream
percentage claims are not measurements of this harness.

## Publishing and upstream relationship

Use the existing [signed commit and PR procedure](DEVELOPMENT.md), wait for checks
on the pushed revision, and distinguish published source from deployment.
Changes here are original bounded implementations informed by the reviewed
ideas in `mksglu/context-mode`, `hugohe3/ppt-master`,
`cathrynlavery/diagram-design` and `mattpocock/skills`. No upstream code, entire
skill pack, model route or global client configuration is installed. Evidence
search uses literal matching rather than copying the upstream indexing engine.
No claim of equivalent model quality follows from expanded tool coverage.
