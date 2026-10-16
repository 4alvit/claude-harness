# Workbench payload and localization measurements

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
