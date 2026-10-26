# Native editable presentations

`artifact_create` with `format: "pptx"` creates actual PowerPoint text, tables and
category charts. A chart retains its numeric data in an embedded XLSX workbook;
it is not a screenshot. A recipient can edit the chart data or table cells in an
Office editor. The existing `{slides:[{title,bullets}]}` interface still works.

This is a deterministic document capability inside the existing `artifacts`
profile, not another agent framework or a downloaded template collection. It
adds no browser JavaScript and no new Python dependency. The implementation uses
the already required `python-pptx` and `openpyxl` libraries. The parent can give a
worker only creation and inspection tools, and add conversion/rendering tools
only when visual delivery is part of the task.

## Installation and quick checks

Use the existing [artifact runtime selection](INSTALLATION.md#artifacts-research-and-services):
`HARNESS_ARTIFACT_PYTHON` for the FCC wrapper, or `mcpServers.artifacts.command`
for native Claude. Do not install a second unpinned Office stack. Check the
selected FCC wrapper runtime:

```bash
artifacts/artifacts-mcp check
```

For a generated native profile, invoke its selected Python directly instead:
`/absolute/path/to/qualified/python artifacts/artifacts_mcp.py check`.
Run either check from the checkout; the wrapper variable does not change a
native profile's direct Python command.

`modules.pptx` and `modules.openpyxl` must be true. Creation does not require
LibreOffice. For PDF delivery and visual review, configure `HARNESS_SOFFICE` as
described in [Office delivery](OFFICE_DELIVERY.md#optional-libreoffice-installation).
Poppler is required for `artifact_render_pdf` and remains part of the artifact
readiness check, together with a supported font, even for a text-only subset.
Setting a converter path does not install the program or prove conversion works.
After an upgrade, restart the artifact MCP process or start a fresh worker so
it loads the new source.

## Input contract

The top-level `spec` contains `slides` and optional `style`. Every object rejects
unknown keys. There are 1–30 slides, at most 200,000 UTF-8 bytes in the serialized
specification, 100,000 characters of supplied text and 2,000 combined table/chart
workbook cells. These are safety ceilings, not recommended slide sizes.

Every slide requires `title` (at most 100 characters and two estimated lines).
Optional `notes` contains up to 2,000 characters of speaker notes. Notes do not
appear in the normal slide/PDF view and are not an evidence substitute. `layout`
is one of the following; omitting it selects `bullets`:

- `bullets`: optional `bullets` string array, at most eight paragraphs of 300
  characters, with a combined estimate of at most 16 lines.
- `chart`: required `chart` object, described below.
- `table`: required `table` object with `headers` and rectangular `rows`.
  There are 1–6 headers and 1–10 data rows. Headers allow 60 characters, string
  cells allow 120 characters; finite numbers with magnitude at most 1e12,
  booleans and null cells are also accepted.
  Null becomes an empty cell. Dense tables are rejected using a conservative
  row-height estimate; split them across slides.
- `two_column`: required `columns` array containing exactly two objects. Each
  has optional `heading` (60 characters, at most two estimated lines) and required
  `bullets` (at most six strings of 200 characters, at most 12 estimated lines
  per column). The layout cannot be combined with a chart or table on the same
  slide.

The content field must match the selected layout. For example, a chart with no
`layout: "chart"` is rejected instead of silently disappearing. Line estimates
count explicit newlines; they cannot guarantee font metrics in every viewer.

`chart` accepts exactly:

```json
{
  "type": "column",
  "categories": ["Off-peak", "Partial-peak", "Peak"],
  "series": [{"name": "Energy charge", "values": [0.2256, 0.4276, 0.5381]}],
  "number_format": "usd"
}
```

Supported types are `column` (clustered), `bar` (horizontal clustered) and `line`
(with markers). Supply 1–12 nonempty category strings of at most 40 characters
and two estimated lines each, and 1–4 uniquely named series. A series name allows
60 characters on one line.
Each series must provide exactly one finite number per category; missing values,
booleans, NaN, infinity and magnitudes above 1e12 are rejected. Negative values
are supported, for example net export versus import.

`number_format` is `number`, `decimal` (the default), `percent`, `usd` or `kwh`.
These are predefined display formats, not arbitrary Excel format expressions.
Percent input is a fraction: `0.42` displays as 42%. Formats do not convert units,
round the stored source values, recalculate a bill or convert currencies. The
USD axis uses two decimal places; use a companion table when four-decimal tariff
values matter. Values such as `0.2256` remain exact inputs in the chart cache and
the workbook, subject to the normal numeric representation of Office software.

Optional style:

```json
{"accent":"#205781","font":"Arial","footer":"Victron — example data"}
```

`accent` is a six-digit `#RRGGBB` color. `font` is `Arial` (default), `Calibri` or
`Aptos`; this selects a name and never fetches a font. The recipient's editor may
substitute missing fonts. `footer` is a single line of up to 120 characters.
Slides use a white 16:9 canvas, fixed margins, automatic page numbers and a
contrast-selected table header text color. Review the chosen accent for chart
readability, especially unusually light colors.

No input template paths, images, HTML, OOXML, macros, external chart sources,
URLs to fetch, formulas or user-selected output coordinates are accepted.
Formula-looking text and URLs in category/series names remain literal string
cells in the embedded workbook. They do not become spreadsheet formulas or
hyperlinks. The chart XML itself includes ordinary internal cell-range
references; these refer to its own literal workbook data.

## Example: tariffs with independent evidence

Pass this object to the `mcp__artifacts__artifact_create` worker tool:

```json
{
  "format": "pptx",
  "filename": "tariff-review.pptx",
  "spec": {
    "style": {"accent":"#205781","footer":"Illustrative rates; verify the current utility plan"},
    "slides": [
      {
        "title": "Time-of-use plan review",
        "bullets": ["Example summer energy charges in USD/kWh.","Billing cycle starts on day 17."],
        "notes": "Rates and billing day are provided examples. Season dates and time windows must be verified separately; this is not a bill calculation."
      },
      {
        "title": "Summer energy charge by period",
        "layout": "chart",
        "chart": {
          "type": "column",
          "categories": ["Off-peak","Partial-peak","Peak"],
          "series": [{"name":"USD/kWh","values":[0.2256,0.4276,0.5381]}],
          "number_format": "usd"
        }
      },
      {
        "title": "Exact rates supplied for this example",
        "layout": "table",
        "table": {
          "headers": ["Period","USD/kWh","Fees USD/kWh"],
          "rows": [["Off-peak",0.2256,0],["Partial-peak",0.4276,0],["Peak",0.5381,0]]
        }
      }
    ]
  }
}
```

Do not infer that these historical example rates are today's tariff. A real
energy report needs the actual plan, season/time-of-use schedule, billing-cycle
boundaries, timezone and measured interval consumption. Keep supplied facts,
calculated values and synthetic illustrations clearly distinguishable.

For direct local use, save the full arguments object above as `tariff-deck.json`
in an existing work directory and select a separate existing output directory:

```bash
export CLAUDE_HARNESS_WORKDIR=/absolute/path/to/work
export CLAUDE_HARNESS_ARTIFACT_DIR=/absolute/path/to/run-artifacts
artifacts/artifacts-mcp call artifact_create \
  --arguments "$(cat /absolute/path/to/work/tariff-deck.json)"
```

The normal runner provides these roots automatically. The adapter exclusively
creates the new filename inside the current run's artifact directory; it never
overwrites the source or an existing output. A deterministic layout does not
promise byte-identical ZIP files: package timestamps/metadata can differ.

## Scoped worker prompts and visual delivery

For an editable source only, select the smallest tool subset:

```bash
bin/harness run --profile artifacts --workdir /absolute/path/to/work \
  --only-tools mcp__artifacts__artifact_create,mcp__artifacts__artifact_inspect \
  --task-file /absolute/path/to/tasks/native-deck.txt --timeout 180 --max-turns 8
```

Suggested task text:

> Create `tariff-review.pptx` using three supplied rates, 0.2256, 0.4276 and
> 0.5381 USD/kWh, labelled off-peak, partial-peak and peak. Add one native column
> chart and one native table containing the exact rates. State that these are
> example values. Use day 17 only as the supplied billing-start example; do not
> invent time windows or calculate a bill. Inspect the PPTX and compare every
> chart category/value and table cell with the input. Report the output path,
> checks actually performed, and that PDF visual review was not requested.

To deliver a reviewed PDF too, include
`mcp__artifacts__artifact_office_convert,mcp__artifacts__artifact_render_pdf` in
the exact tool subset, increase the turn/time limit as needed, and use a reviewed
image-capable model. Add this instruction:

> Convert the deck to `tariff-review.pdf`, render each slide and inspect the
> images for clipped titles, chart labels, legend overlap, missing characters
> and unreadable tables. Verify the PDF page count. Compare the underlying PPTX
> data separately; a plausible chart image does not establish numeric accuracy.
> If a correction is needed, create revised outputs under new filenames.

This leaves most task-specific material in a short task file. It does not add a
large presentation skill pack to every worker's initial context. The output is
evidence for the parent, not automatic independent acceptance.

## Safety, conversion and troubleshooting

The generator validates every slide before constructing any document. The
adapter still enforces the request/output size limits, subprocess budget, path
roots and exclusive writes. The only embedded object created here is a native
chart's internal, literal-data XLSX workbook. Conversion must validate that
relationship and the nested workbook; ordinary arbitrary embedded packages,
external relationships and macros remain unsupported. Do not weaken package
validation just because an Office editor can open a file.

The conversion exception accepts only a single `Sheet1` worksheet per chart,
inside `A1:E13`, with known passive package parts and internal relationships.
It checks actual XML cell coordinates as well as the declared dimensions, so a
small declared range cannot conceal extra data. Duplicate relationship IDs,
formulas, defined names, hyperlinks, unknown binaries and foreign chart range
references are rejected. A chart workbook shared by multiple chart parts is
outside this intentionally narrow subset; regenerate separate literal data for
each chart instead of broadening the exception.

- `INVALID_SPEC`: inspect the exact layout and content field, series lengths,
  finite numeric values and density limits. Split dense slides. Do not remove
  validation or silently truncate source data.
- `OUTPUT_EXISTS`: use a new output filename; creation is intentionally
  non-overwriting.
- Missing Python module: check the launcher runtime, not an unrelated shell
  interpreter. Follow the pinned installation procedure.
- `UNSAFE_CONVERSION` for an externally edited deck: the editor may have added
  links, another embedded object or unsupported package content. Keep the source
  intact and reproduce the minimal literal-data deck rather than bypassing the
  guard. The presence of an `.xlsx` suffix alone never makes an embedding safe.
- `CONVERTER_UNAVAILABLE`: set the real installed `HARNESS_SOFFICE` executable;
  creation and native-data inspection still work without it.
- A chart rounds its labels: that is display formatting. Verify the embedded
  source values and add a table for full precision. Percent values must be
  fractions, and units must already match the requested display format.
- A font or label looks different in PDF: review the actual host's font
  substitution and shorten/split content. Passing structural tests is not a
  visual guarantee across Office, LibreOffice and Keynote.

## Regression checks and implementation notes

Run the focused suite in the selected artifact interpreter:

```bash
"${HARNESS_ARTIFACT_PYTHON:-$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3}" \
  -m unittest discover -s tests -p 'test_native_presentations.py' -v
"${HARNESS_ARTIFACT_PYTHON:-$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3}" \
  -m unittest discover -s tests -p 'test_chart_workbooks.py' -v
"${HARNESS_ARTIFACT_PYTHON:-$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3}" \
  -m unittest discover -s tests -p 'test_native_artifact_integration.py' -v
```

The suite checks native chart object types, category and series values, native
table cells, speaker notes, all three chart types, signed numbers, shape bounds,
malformed nested input, density/text budgets and formula-looking/URL strings in
the embedded workbook. Native-object tests explicitly skip if their libraries
are unavailable; a skip is not evidence of a working artifact runtime. The
synthetic five-slide Victron fixture includes the sample tariff, invented daily
consumption and a two-column acceptance slide. Its test helper is not a bill
calculator or a production tariff source.

The chart-workbook suite exercises unsafe nested package variants and the
conversion exception. Its real public create/convert/render test runs only when
`HARNESS_TEST_SOFFICE` names the installed converter. Without that variable,
conversion is explicitly skipped; structural checks alone do not prove a
working LibreOffice installation or acceptable rendering.

The public artifact integration suite verifies creation and inspection through
the launcher, exact text-budget truncation, chart/table/notes values, rejection
before output creation, and bounded previews of imported chart data. It does
not require LibreOffice and skips only when the selected artifact interpreter
is unavailable.

`artifacts/presentation.py` has a small adapter-facing API:

- `validate_presentation(spec)` raises `PresentationError` with
  `code == "INVALID_SPEC"` for rejected input.
- `create_presentation(spec)` validates again and returns PPTX bytes. The caller
  owns filesystem scope and exclusive publication.

The chart writer overrides the `CategoryChartData.xlsx_blob` property to build
the same `Sheet1` cell layout with explicitly literal strings in `openpyxl`.
This avoids automatic formula/hyperlink inference while retaining the standard
`python-pptx` chart and data-cache generation. Recheck the embedded workbook and
internal range references when upgrading either pinned Office library. Native
charts are standard PowerPoint objects, but editability in every recipient app
still requires testing that app.
