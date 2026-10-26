# Workbench payload and localization measurements

## Task progress view — 21 October 2026

The follow-up review of `8c3ec33` adds offline-state protection and stops rapid
polling for idle running VMs. With the same measurement method, initial static
JavaScript is **343,280 bytes** (**89,323 bytes gzip**): a further **170 bytes**
uncompressed and **60 bytes gzip**. All JavaScript together is **554,532 bytes**
(**159,177 bytes gzip**), a further 208 and 81 bytes respectively. Against the
console baseline below, the final initial growth is **952 bytes (0.28%)**, or
323 bytes gzip. The earlier measurement remains below for traceability.

Against console baseline `c6958a2c7d6c007303d3fd8a2696165f4684e786`, the
[task progress view](WORKBENCH_TASK_FLOW.md) increases the English initial
static JavaScript graph from **342,328 to 343,110 bytes**: **782 bytes (0.23%)**.
Gzip level 9 with the same Node zlib runtime changes from **89,000 to 89,263
bytes**: **263 bytes**. The existing pinned dependencies and build options are
identical. These gzip figures are a separate measurement from the historical
Python gzip figures below.

All generated JavaScript together, including every optional language and panel,
changes from **541,868 to 554,324 bytes**: **12,456 bytes (2.30%)**. Their gzip
sum changes from **155,300 to 159,096 bytes**. A normal page does not fetch all
these optional chunks; the larger total includes four translated catalogs and
the lazy task panel. No dependency or worker-startup text was added.

The measurement traverses esbuild's output imports from `app.js`, excluding
dynamic imports, and sums each asset once. The full total sums every JavaScript
output. This measures generated file sizes, not model tokens, memory use or
observed network latency. Source and final verification are recorded in
[validation](VALIDATION.md).

## Five-language interface — 15 October 2026

![Measured initial JavaScript gzip size before and after localization](assets/bundle-size.svg)

On 15 October 2026, the English/Russian/German/Spanish/French interface increased
initial JavaScript from **338,733 to 342,328 bytes**: 3,595 bytes, or 1.06%.
Compressing each initial asset with gzip level 9 increased their sum from
**87,093 to 89,001 bytes**: 1,908 bytes, or 2.19%.

Each optional catalog is loaded only when its language is selected:

- Russian: **53,458 bytes**, or **15,991 bytes gzip**.
- German: **42,246 bytes**, or **14,453 bytes gzip**.
- Spanish: **42,214 bytes**, or **14,085 bytes gzip**.
- French: **42,524 bytes**, or **14,131 bytes gzip**.

A browser preferring a supported non-English language loads that catalog at
startup; it is not part of the initial English import graph. Previously selected
catalogs may remain cached. The browser does not fetch all languages to select
one. Result and comparison panels retain their separate lazy chunks. No
translation framework or CDN dependency was added.

## 2026-10-25 — working-screen clarity

The [interface review changes](APP_INTERFACE_REVIEW.md) increased the initial
JavaScript import graph from **342,328 to 344,039 bytes**, a difference of
**1,711 bytes (0.50%)**. Per-file gzip level 9 totals increased from **89,003 to
89,629 bytes**, or **626 bytes (0.70%)**. These totals include the follow-up
snapshot rollback and plan-session fixes. Both builds used Node 26.8.2 and the
same existing pinned dependencies. Baseline source was `e750a74`; the
[machine-readable capture](assets/taste-ui-metrics.json) records the complete
revision and individual static assets. These independent captures do not
rewrite the older localization measurements above.

The optional interface-review skill is **1,958 UTF-8 bytes** before the loader's
wrapper and is loaded only when selected. It is not a browser asset. The detailed
design reference, SVG and upstream inspector do not enter the production bundle
or default worker prompt. No production dependency was added.

## Method and interpretation

The baseline is source commit
`1ce53905e8e0911023401dc7203039b6085c4c31`. Its UI sources were rebuilt with the
same existing pinned dependencies and build command as the candidate. The
candidate is the five-language implementation described in
[internationalization](INTERNATIONALIZATION.md). The measurements include
`app.js` and every static shared import needed by it. They exclude dynamic
result/comparison/locale chunks, CSS and HTML. Gzip is calculated separately
per file using level 9 with timestamp zero, then summed.

These are file-size measurements, not measured browser memory, model context,
network transfer or latency. A server might serve a different encoding or no
compression. A warm browser cache can also change the bytes actually transferred.
The [machine-readable snapshot](assets/bundle-metrics.json) records the values
used by `python3 scripts/docs.py render` to draw the chart.

To repeat the comparison, build both source versions using `npm run build` in
`workbench/ui`, identify `app.js` and its static import closure in each `dist`,
and sum their byte lengths. For the gzip sum, use
`len(gzip.compress(path.read_bytes(), compresslevel=9, mtime=0))` per file in
Python. Count lazy imports separately; do not compare only `app.js` after a
shared module has moved into another chunk. Keep the lockfile, Node and esbuild
versions equal between builds and record any differences.

## Preserve the boundary

Translations render interface-owned labels. They do not translate or copy
terminal output, API payloads, model reports or user data. Documentation, wiki
pages and SVGs remain repository assets; the UI build does not import them.
Neither UI locale data nor the documentation set is injected into worker prompts.
Keep this separation when adding a language or a new panel.
