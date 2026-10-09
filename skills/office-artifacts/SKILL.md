---
name: office-artifacts
description: Read and create bounded local DOCX, PDF, XLSX and PPTX artifacts with structural readback and PDF rendering through the artifacts MCP tools.
---

# Office artifacts

Use `artifacts` for local document work, or `full` when the task also needs other
capabilities. These instructions grant no additional tools. Read current schemas
for `mcp__artifacts__artifact_inspect`, `mcp__artifacts__artifact_create`,
`mcp__artifacts__artifact_sheet_read`, and `mcp__artifacts__artifact_render_pdf`.
Use `mcp__artifacts__artifact_office_convert` only when selected and the task
explicitly requests conversion or recalculation.

## Read the source before choosing the output

Inspect only the file named by the task. Inputs must be within the configured
work directory or this run's artifact directory. If a needed input is outside
that scope, report the missing authorized input instead of traversing personal
files or copying it through an unrelated interface.

`artifact_inspect` extracts bounded text and format metadata. Respect truncation.
For spreadsheet facts, use `artifact_sheet_read` with a named sheet and a small exact range;
increase the range only when the task requires it. Formula expressions and cached
values are different evidence. Ordinary reads do not recalculate workbooks; an
absent or old cache is not a newly computed result. Follow `next_offset` until
null and check that `source_sha256` remains unchanged across pages.

## Create and verify

`artifact_create` accepts `format`, a simple `filename`, and a structured `spec`:

- DOCX/PDF: optional `title` and `sections` containing headings, paragraphs,
  bullets, or a table with headers and scalar rows.
- XLSX: `sheets`, each with a name and scalar rows. Creation treats all strings
  literally, including strings beginning with `=`. Supply computed numeric values
  only when the calculation is justified by the task; never label literal formula
  text as an evaluated formula.
- PPTX: slides containing a title and optional bullets. This creates a basic
  structured deck, not a rendered or visually verified presentation.

Outputs are new files in the run's artifact directory. Use a filename of at most
120 ASCII characters, starting with a letter or digit and containing only letters,
digits, dots, hyphens, or underscores, with the matching extension. Use the exact
returned path for subsequent calls. Existing files are not overwritten. Creation
is not an in-place editor and does not preserve an input document's layout,
comments, revisions, macros, or unsupported objects.

After creation, call `artifact_inspect` on the actual output. For XLSX, independently
read the relevant cells and check types, labels, totals, and literal/formula status.
For PDF, render the relevant one-based page with `artifact_render_pdf`; inspect its returned
image when the model can actually see it. Check clipped text, missing glyphs, table
fit, and the intended reading order. Rendering a PNG alone is not visual review.
For DOCX/PPTX layout review, explicitly convert to PDF and then inspect rendered
pages when those tools and the converter are available. Report unavailable
conversion or rendering. Explicit XLSX recalculation returns a new workbook;
independently check important formula results rather than trusting the presence
of caches. Never execute macros or relax unsupported-content checks.

Keep inputs within the published limits: 50 MiB per source, 100,000 total creation
text characters, 10 sheets/5,000 created cells, 30 slides, and 1,000 cells per read.
PDF rendering accepts 36–180 DPI with at most 3,000 pixels per edge and 6 million
pixels in total; use a lower DPI when a large page exceeds those limits.
Prefer a smaller targeted artifact over silently dropping requested content.
Report format errors, unsupported glyphs, truncated inspection, or unavailable
rendering explicitly. Return output paths, actual readback evidence, and the
remaining unverified requirement in the harness JSON report.
