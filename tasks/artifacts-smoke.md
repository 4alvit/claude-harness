# Disposable office artifact acceptance task

Use the `artifacts` profile and `office-artifacts` skill. Work only with the new
outputs for this run; do not inspect personal files or reuse an earlier artifact.
The data below is public test data with no account or external side effects.

Goal: prove the published artifact tools can create four file formats, read the
actual generated content, and render a PDF page. Use actual tool calls; writing
a proposed plan or reporting the input spec is not acceptance.

## Create these exact artifacts

Call `mcp__artifacts__artifact_create` once for each format, using the exact
filename and spec below. Retain the absolute paths returned by the tool.

DOCX:

```json
{"format":"docx","filename":"harness-smoke.docx","spec":{"title":"Harness Artifact Check","sections":[{"heading":"Verification","paragraphs":["Harness artifact marker: HARNESS-ARTIFACTS-2026"]}]}}
```

PDF:

```json
{"format":"pdf","filename":"harness-smoke.pdf","spec":{"title":"Harness Artifact Check","sections":[{"heading":"Verification","paragraphs":["Harness artifact marker: HARNESS-ARTIFACTS-2026"]}]}}
```

XLSX:

```json
{"format":"xlsx","filename":"harness-smoke.xlsx","spec":{"sheets":[{"name":"Checks","rows":[["Item","Value"],["Marker","HARNESS-ARTIFACTS-2026"],["Count",37]]}]}}
```

PPTX:

```json
{"format":"pptx","filename":"harness-smoke.pptx","spec":{"slides":[{"title":"Harness Artifact Check","bullets":["Harness artifact marker: HARNESS-ARTIFACTS-2026","Count: 37"]}]}}
```

Do not change these names or values to work around an error. A new run's artifact
directory provides isolation; if an expected filename already exists, report the
conflict instead of overwriting or silently selecting another file.

## Read and render the actual outputs

1. Call `mcp__artifacts__artifact_inspect` separately on all four returned paths.
   Verify the marker `HARNESS-ARTIFACTS-2026` in each. Verify the document title
   and Verification heading in DOCX/PDF and the title and Count: 37 in PPTX.
2. Call `mcp__artifacts__artifact_sheet_read` on the returned XLSX path with
   `sheet: "Checks"`, `range: "A1:B3"`, and `max_cells: 6`. Verify exactly the
   six expected cells, including numeric value 37 in B3 and the marker string in
   B2. A formula or cached formula value is not an acceptable substitute.
3. Call `mcp__artifacts__artifact_render_pdf` on the returned PDF path with
   `page: 1`, `dpi: 100`, and `filename: "harness-smoke-page.png"`. Verify the
   returned image shows the complete title, heading, and marker without clipping
   or missing glyphs. Record its actual path and dimensions. If the image is not
   visible to you, say visual review is unverified; do not claim it from metadata.

The orchestrator will independently run `bin/verify-artifacts` with this run ID
and check the resulting files. Do not create or alter a verifier result, delete
outputs, launch another worker, or use another tool route to replace a failed
artifact operation.

Return only the standard harness JSON object with `outcome`, `summary`,
`evidence`, `changes`, and `blockers`. Evidence must name the five output paths,
the successful readback checks, and the PDF visual result. Use `succeeded` only
when all required calls and checks succeeded. Use `partial` for created outputs
with a failed or unverified check, or `blocked` when a required tool is unavailable.
