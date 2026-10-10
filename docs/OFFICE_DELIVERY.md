# Finished documents and static diagrams

The `artifacts` profile now distinguishes creation, structural inspection,
explicit conversion/recalculation, and visual review. None of these steps
implicitly overwrites the source. All generated outputs use exclusive filenames
inside the run's artifact directory.

## Optional LibreOffice installation

Install a trusted LibreOffice distribution for the host, then supply its actual
executable as `HARNESS_SOFFICE` in the runner/coordinator environment. For example:

```bash
# macOS, after installing LibreOffice:
export HARNESS_SOFFICE=/Applications/LibreOffice.app/Contents/MacOS/soffice
# Linux, after installing the distribution's libreoffice package:
export HARNESS_SOFFICE=/usr/bin/soffice
```

Choose the command for the actual host; do not run both assignments. The adapter
never downloads a converter during a task. Missing or nonexecutable paths return
`CONVERTER_UNAVAILABLE`. Existing create/inspect/PDF tools remain usable without
LibreOffice. `artifact_render_pdf` still requires Poppler and an image-capable
model; text-only creation, inspection and conversion do not require vision.

## Worker operations

```json
{"path":"/input/report.docx","operation":"pdf","filename":"report-review.pdf"}
```

Pass this object to `mcp__artifacts__artifact_office_convert`, then call
`artifact_inspect` on the generated PDF and `artifact_render_pdf` for the pages
that need visual checking. DOCX, PPTX and XLSX may be converted to PDF. The
converter verifies a readable PDF with 1–200 pages, but does not claim that its
layout is acceptable. Review clipping, fonts, pagination and source fidelity.

For spreadsheets, explicitly request recalculation:

```json
{"path":"/input/prices.xlsx","operation":"recalculate","filename":"prices-calculated.xlsx"}
```

The adapter invokes a fresh LibreOffice profile, verifies that formula
expressions remain unchanged and checks that every formula has a saved non-error
cached value. Read relevant ranges from the returned XLSX and independently
check important numbers. This is not a guarantee that every financial formula
is correct. Ordinary `artifact_sheet_read` never recalculates anything.

The conversion subset refuses macros, embedded executable objects, external
relationships and active document content. The validator joins fragmented Word
field instructions before rejecting DDE and external include/link fields. It
also refuses embedded SVG/HTML parts (including renamed parts identified by
content type), active-object relationships, and external URI targets even when
a package omits `TargetMode`. A narrow exception permits passive, internally referenced chart XLSX data in PPTX: one bounded literal worksheet, no formulas, names, external links or arbitrary embedded objects. See [native presentations](NATIVE_PRESENTATIONS.md). Flatten unsupported content into a reviewed raster image
or remove the active part before conversion. Spreadsheet conversion is bounded to
20,000 cells. Supported formula functions are `SUM`, `AVERAGE`, `MIN`, `MAX`,
`COUNT`, `COUNTA`, `ROUND`, `ABS`, `IF`, `AND`, `OR`, and `NOT`, plus ordinary
operators and explicit cell/range references. Named/dynamic/external references
and unreviewed functions are rejected. Input parsing and the trusted native
converter run with time/resource bounds; this is not an OS sandbox.

`artifact_sheet_read` now returns `offset`, `next_offset` and `source_sha256`.
Follow pages until `next_offset:null`; reject a hash change between pages. The
requested range is still limited to 1,000 cells. `max_chars` is a UTF-8 byte
budget for serialized cells (4,000–24,000; default 12,000), not model tokens.
One cell can require slightly more than the page budget. Responses have a 32 KiB
ceiling, and the MCP process stops dispatching more operations when its 128 KiB
text allowance cannot accommodate another maximum response. Use a bounded
follow-up instead of asking for entire workbooks.

## Native PowerPoint delivery

`artifact_create` retains the existing title/bullets PPTX input and adds native editable charts, tables, two-column text, notes and bounded style settings. `artifact_inspect` reports bounded chart series/category values, table text and notes; truncation remains explicit. See [complete schema and examples](NATIVE_PRESENTATIONS.md). Rendering is a separate verification step.

## Static diagrams

`mcp__artifacts__artifact_diagram` accepts a structured diagram:

```json
{
  "filename":"delegation.svg",
  "title":"Delegation and verification",
  "nodes":[{"id":"parent","label":"Coordinator"},{"id":"worker","label":"Scoped worker"},{"id":"check","label":"Independent verification"}],
  "edges":[{"from":"parent","to":"worker","label":"Task"},{"from":"worker","to":"check","label":"Evidence"}]
}
```

Choose `.svg` or `.html`. The output contains no JavaScript or remote resources;
labels are escaped as text. The default `grid` layout keeps the 1–12 node and 24-edge limits. Optional `sequence` (up to six participants), `deployment` (up to four groups), and `changes` (before/after membership) layouts use the same bounded tool. See [layout schemas and examples](DIAGRAM_LAYOUTS.md). Complex graphs may still require a custom diagram. Always inspect the saved
visual before accepting it; structure validation cannot prove a good layout.

The maintained `document-delivery` and `static-diagrams` skills are original,
small workflow instructions inspired by selective knowledge-work and diagram
patterns, not installations of external plugin packs. Select skills on demand;
see [skills](SKILLS.md) and [task recipes](TASK_RECIPES.md).

## Repeatable verification

```bash
HARNESS_TEST_SOFFICE="$HARNESS_SOFFICE" scripts/test.sh -v
```

`tests/test_office_delivery.py` exercises real DOCX/PPTX conversion, PDF rendering,
XLSX formula-cache verification, pagination and diagram escaping when the
optional runtime is configured. Offline boundary fixtures also cover split Word
field instructions, active or renamed embedded parts, and safe page-number
fields. Without that variable the converter fixtures
are explicitly skipped; a passing offline suite does not prove LibreOffice
availability. The converter's timeout is 25 seconds within the artifact worker's
45-second limit. A timeout or changed formula withholds the output; inspect the
original and use a new filename after correcting the actual problem.
