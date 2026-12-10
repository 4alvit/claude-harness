# Local artifact tools

This MCP server gives a Claude harness worker six local document and diagram tools. It uses an explicitly selected Python environment (or the bundled fallback) and Poppler; it does not install software, contact a network service, or use credentials. The server supports simple structured documents and bounded inspection. It is not an Office GUI or arbitrary document editor. Explicit conversion and restricted XLSX recalculation use a separately installed LibreOffice executable; ordinary reads and creation never recalculate.

The harness supplies `CLAUDE_HARNESS_WORKDIR` and `CLAUDE_HARNESS_ARTIFACT_DIR` for each run. File calls require both variables to name existing absolute directories. Input files must be regular files below one of those roots; symlinks are rejected. New files go only into the run's artifact directory. Initialization, `tools/list`, and `check` work without file roots.

## Check and direct invocation

```bash
~/victron/claude-harness/artifacts/artifacts-mcp check
```

`check` reports the selected Python executable, required module availability, local PDF renderer, Unicode font, and exact tool names. `compatible: true` requires those base dependencies and the reviewed Pillow 13.0.0 / pypdf 7.1.0 version baseline. The dependency report includes installed and required versions. This is a compatibility and known-advisory baseline, not proof that all packages are vulnerability-free. Document/image operations check it before parsing inputs or creating outputs, including in the isolated worker. Missing, older or unrecognized versions fail clearly. The version parser accepts stable numeric releases and `.post` releases; it conservatively rejects prerelease, development, local and epoch-tagged versions rather than assuming they include the reviewed fixes. Protocol discovery and the stdlib `artifact_diagram` tool remain available without those optional libraries. It does not establish availability of the optional LibreOffice converter; `bin/doctor --profile artifacts` checks that additional default-profile requirement, and `--only-tools` can check a subset without it.

The `artifacts/artifacts-mcp` wrapper defaults to `$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3`; `HARNESS_ARTIFACT_PYTHON` selects another compatible interpreter. Generated FCC profiles use this wrapper: persist the expanded path as `mcpServers.artifacts.env.HARNESS_ARTIFACT_PYTHON` in `mcp.artifacts.json` and `mcp.full.json`. Generated `claude-native` profiles invoke Python directly: set `mcpServers.artifacts.command` in `mcp.artifacts.json` to the qualified interpreter and preserve the `artifacts/artifacts_mcp.py` script argument. The wrapper variable does not change that direct command; `full` is unsupported in native mode. For direct checks, use the same wrapper setting or invoke the selected Python with `artifacts/artifacts_mcp.py check` from the checkout. There is no automatic dependency installation. Updating source pins alone does not patch an existing interpreter; qualify and explicitly select the separate runtime as described below. Prefer an application-owned environment with the reviewed libraries; do not modify the Codex bundle to repair Harness. The doctor probes the selected profile command and environment; start fresh artifact workers to load a changed runtime. See [installation and runtime repair](../docs/INSTALLATION.md#artifacts-research-and-services). The required Python modules are `docx`, `openpyxl`, `pptx`, `reportlab`, `pypdf`, and `PIL` (packages `python-docx`, `openpyxl`, `python-pptx`, `reportlab`, `pypdf`, and `Pillow`).

For a direct call, provide the same explicit roots as the runner:

```bash
export CLAUDE_HARNESS_WORKDIR="$PWD"
mkdir -p "$PWD/artifact-output"
export CLAUDE_HARNESS_ARTIFACT_DIR="$PWD/artifact-output"
~/victron/claude-harness/artifacts/artifacts-mcp call artifact_create \
  --arguments '{"format":"pdf","filename":"check.pdf","spec":{"title":"Artifact check","sections":[{"paragraphs":["A locally generated document."]}]}}'
```

The default command is a newline-delimited JSON-RPC MCP stdio server. `call` prints an MCP tool result and exits with status 2 on an operation error. Each successful result includes a JSON text content block. PDF rendering also returns one PNG image content block.

## Tool schemas

`artifact_create` takes `format`, `filename`, and `spec`. Formats are `docx`, `pdf`, `xlsx`, and `pptx`. A filename must start with an ASCII letter or digit, contain only ASCII letters, digits, dots, underscores, or hyphens, contain no directories, be at most 120 characters, and have the matching extension. Existing files and symlinks are never overwritten.

DOCX and PDF use the same structure:

```json
{
  "format": "docx",
  "filename": "report.docx",
  "spec": {
    "title": "Status report",
    "sections": [{
      "heading": "Measurements",
      "paragraphs": ["Recorded input values."],
      "bullets": ["Verify values against the source."],
      "table": {"headers": ["Item", "Value"], "rows": [["Count", 37]]}
    }]
  }
}
```

`sections` is required and contains 1–50 objects. All fields within a section are optional. A section can contain up to 100 paragraphs and 100 bullets, each at most 5,000 characters. A table requires 1–100 rows with 1–12 scalar cells per row; optional string headers must match the widest row. Titles are at most 200 characters and headings at most 300. PDF creation embeds an available local TrueType font, including Cyrillic support on this Mac, and fails if any requested character is absent from that font. It never silently substitutes unsupported glyphs.

XLSX uses sheets and rows:

```json
{
  "format": "xlsx",
  "filename": "measurements.xlsx",
  "spec": {"sheets": [{"name": "Measurements", "rows": [
    ["Item", "Value"], ["Input A", 120], ["Input B", 80],
    ["Literal example", "=SUM(B2:B3)"]
  ]}]}
}
```

Cells may be finite numbers, booleans, null, or strings. Every string is stored literally, including a leading `=`. Creation never adds formulas or calculates results. A workbook supports 1–10 sheets, up to 1,000 rows and 100 columns per sheet, with at most 5,000 populated cells across all sheets. Sheet names must be valid, distinct ignoring case, and at most 31 characters. The first row receives basic header formatting.

PPTX uses slides:

```json
{
  "format": "pptx",
  "filename": "overview.pptx",
  "spec": {"slides": [{"title": "Status", "bullets": ["Count: 37", "Verify the source."]}]}
}
```

Decks support 1–30 slides in 16:9 format. The default title/bullets layout remains supported. Slides can also contain editable native charts, tables or two text columns, with speaker notes and restrained deck-wide styling. Strict text, cell and geometry budgets reject oversized content. See [native presentations](../docs/NATIVE_PRESENTATIONS.md) for the exact schemas, bounds and examples. For DOCX/PPTX visual review, explicitly convert to PDF with `artifact_office_convert`, then render pages with `artifact_render_pdf`. Text inspection and successful conversion alone do not prove layout quality.

All creation specifications are limited to 200,000 UTF-8 bytes and 100,000 text characters. Successful creation returns `path`, `format`, `size_bytes`, `sha256`, `simple_structure: true`, and `recalculated: false`.

`artifact_inspect` takes `path` and optional `max_chars` (1–24,000, default 12,000). It returns bounded extracted text, format metadata, and `truncated` plus `untrusted_content: true`. PDF text, DOCX paragraphs/tables, PPTX text frames plus bounded native chart/table/notes previews, and a small XLSX preview are supported. DOCX text is extracted as paragraphs followed by tables, not full document order. XLSX inspection previews at most 20 rows and 12 columns per sheet; use `artifact_sheet_read` for a specific range. Images, comments, arbitrary chart types and complex layout are not comprehensively interpreted. Native chart inspection exposes saved values, not independent recalculation; compare them with the supplied inputs.

`artifact_sheet_read` takes `path`, optional `sheet`, required `range`, and optional `max_cells` (1–1,000, default 200). The range must be a single uppercase A1 cell or rectangle such as `A1:D20`. Whole rows, whole columns, named ranges, multiple ranges, and ranges outside Excel bounds are rejected. Omitted `sheet` selects the first sheet. Every requested coordinate is returned across response pages, with null for blank cells.

Literal cells return `coordinate`, `kind: "value"`, and `value`. Existing formula cells return `coordinate`, `kind: "formula"`, `formula`, `cached_value`, and `cached_value_available`. Caches are saved workbook state and may be missing or stale. The tool always reports `recalculated: false` and `cached_values_are_saved_state: true`. It does not evaluate formulas, execute external links, or claim a formula result is current. Individual returned strings are limited to 2,000 characters; truncated source values have `value_truncated: true`. `offset` (0–999, default 0) selects the next position in the range. `max_chars` (4,000–24,000, default 12,000) bounds serialized cell UTF-8 bytes rather than tokens. Follow `next_offset` until null and require the same `source_sha256` on every page. A single large cell may slightly exceed the requested page budget; the response ceiling still applies.

`artifact_render_pdf` takes `path`, 1-based `page`, optional `dpi` (36–180, default 110), and optional new `.png` `filename`. It renders exactly one page with Poppler's `pdftoppm`, discovered in `/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin`, then `/bin`. The same fixed search applies inside workers; `check` reports the selected path and its availability. The result's text block includes `path`, `format`, `size_bytes`, `sha256`, `page`, `width`, `height`, and `dpi`; the next content block contains the same PNG bytes as an MCP image. Use this image for visual verification before claiming a PDF layout is correct.

## Bounds and failure behavior

Input files are limited to 50 MiB. Office ZIP packages are checked before parsing: at most 10,000 distinct entries, 100 MiB expanded total, 20 MiB per entry, and a maximum 1,000:1 expansion ratio. Encrypted entries, path traversal, archive symlinks, XML entity declarations, and macro-enabled packages are rejected. Encrypted PDFs are unsupported. PDF inspection and rendering support up to 300 pages; presentation inspection supports up to 300 slides and workbook inspection up to 100 sheets.

The server pins input files through directory descriptors, rejects symlinks, and copies a bounded private snapshot before a parser or renderer opens the file. A later replacement of the source path cannot redirect parsing outside the allowed roots. Inputs are treated as untrusted content, never instructions. Ordinary creation, inspection, range reads and PDF rendering execute no macros, scripts, formulas or document links. Explicit Office conversion may evaluate only the restricted formula subset documented in [Office delivery](../docs/OFFICE_DELIVERY.md); macros, active objects and external relationships remain rejected.

Generated documents are limited to 20 MiB. PNG output is limited to 5 MiB, 3,000 pixels per edge, and six million pixels total. JSON result text is limited to 32 KiB and incoming requests to 1 MiB. An MCP session has a 128 KiB returned-text budget and reserves room for a maximum-size response before dispatching another operation. A tool operation has a 45-second worker deadline with up to three seconds for termination, CPU limits, and a 25-second PDF renderer deadline. Workers and renderers remain in the harness process group, so runner cancellation also covers them.

Files are created with mode `0600`. Complete bytes are staged privately, flushed, and atomically linked to an unused final filename. A failed or cancelled write cannot expose a partial final artifact. The parent removes its operation's staging file on ordinary worker failure. Abrupt process-group termination or power loss can leave a hidden `.artifact-stage-*` file, but never publishes those bytes under the requested final name.

Errors return `isError: true` with a specific `code`, a description, and `verified: false`. A parse error, blocked operation, missing cache, or failed renderer is not reported as successful verification.

## Validation

```bash
cd ~/victron/claude-harness
"${HARNESS_ARTIFACT_PYTHON:-$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3}" \
  -m unittest discover -s tests -p test_artifacts.py -v
```

The tests cover all four actual output formats, Cyrillic PDF text extraction, real PNG rendering, literal leading-equals spreadsheet cells, deliberately stale saved formula caches, path replacement, symlink rejection, atomic publication, malformed packages, size/range limits, and owned worker/renderer cleanup. They create only disposable fixtures and require no network or GUI access.

## Explicit delivery tools

See [finished documents and diagrams](../docs/OFFICE_DELIVERY.md) for `artifact_office_convert`, `artifact_diagram`, optional LibreOffice installation, paged `artifact_sheet_read` responses, and real-render verification. Ordinary reads still never execute or recalculate formulas.

The diagram tool supports `grid`, `sequence`, `deployment` and `changes` layouts. See [diagram layouts](../docs/DIAGRAM_LAYOUTS.md) for supported fields and examples. Output is static SVG or HTML with no JavaScript.
