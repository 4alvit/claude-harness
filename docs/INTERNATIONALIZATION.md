# Internationalization and translated documentation

The maintained locales are **English (`en`)**, **Russian (`ru`)**, **German (`de`)**,
**Spanish (`es`)** and **French (`fr`)**. This covers the Workbench interface,
five root READMEs, and practical operator entry points.
It does not claim that every historical validation record, third-party response
or technical reference has been translated.

English is the canonical language for technical specifications, source comments,
API contracts, task templates and evidence interpretation. Translations are
maintained documentation, not generated worker instructions. Adding a language
does not add its README or string catalog to model prompts.

## Documentation entry points

- [English README](../README.md): project overview, native/FCC quick starts,
  delegation, capabilities, context, evidence, upgrades and development.
- [Русский README](../README.ru.md): the same top-level coverage in Russian.
- [Deutsch README](../README.de.md), [Español README](../README.es.md) and
  [Français README](../README.fr.md): the same top-level scope in those languages.
- [Установка](i18n/ru/INSTALLATION.md): practical native/FCC installation,
  Claude-to-Claude setup, optional components and upgrades.
- [Эксплуатация](i18n/ru/OPERATIONS.md): scoped prompts, independent acceptance,
  iteration, diagnosis and publication.
- Deutsch: [Installation](i18n/de/INSTALLATION.md) and [Betrieb](i18n/de/OPERATIONS.md).
- Español: [Instalación](i18n/es/INSTALLATION.md) and [Operación](i18n/es/OPERATIONS.md).
- Français: [Installation](i18n/fr/INSTALLATION.md) and [Exploitation](i18n/fr/OPERATIONS.md).
- [Full English index](INDEX.md), [architecture](ARCHITECTURE.md) and
  [versioned wiki source](wiki/Home.md): detailed references for all maintained languages.

The machine-readable [language manifest](i18n/languages.json) declares the default
locale, maintained languages, root READMEs and guide paths. All paths are relative
to the repository root. The localized guides are curated adaptations of several
English manuals, not claims of line-for-line coverage. Their first paragraphs
link to the corresponding English references.

## Workbench language selection

Workbench provides a language selector on both the login screen and the main
application toolbar. It changes interface language in place and updates the
page's `lang` attribute. Language selection does not submit a task, change a
model or reload a terminal.

Selection order is:

1. A supported choice saved in this browser's `localStorage` under
   `harness-workbench.locale`.
2. A supported language from the browser's `navigator.languages` preferences.
3. English.

Regional preferences resolve to their supported base language, such as `de-DE`
to German; unsupported languages fall back to English. Storage is local to the
browser/origin, not an account
setting or server policy. Private sessions or blocked browser storage may not
retain the choice; selection still works for the current page.

English source strings are the fallback rather than a duplicated English
catalog. Non-English catalogs are imported on demand when needed. A failed load
keeps the previously active language and asks to refresh the page and retry; during startup,
English remains available. There is no remote translation service and no new
translation package dependency.

## What is translated

Workbench-owned interface labels, navigation, form help, accessible labels,
empty states, confirmations and interface-authored errors are localized across
the main panels, including plans, VM operations, access, results and comparisons.
Translations preserve interpolation placeholders and render parameter values
as plain text.

The following stay in their original form:

- User/project names, repository paths, task prompts and task content.
- Model answers, source evidence, retained logs and terminal output.
- Backend diagnostic prose, API errors returned by services and third-party text.
- Provider/model identifiers, cost-policy identifiers and protocol status values.
- CLI flags, environment variables, executable commands, JSON keys and schemas.

An English backend error inside a localized screen is therefore possible. Preserve
that error when reporting a defect so it remains searchable against the source.
Do not translate an API identifier and submit the translated word as its value.
User tasks can ask for an answer in any language the selected model supports;
that is independent of the Workbench locale and is not a guarantee from the UI.

## Keep translations synchronized

For each user-visible change:

1. Change the English behavior/reference first and identify affected UI labels,
   README sections, guide examples and navigation links.
2. Update the maintained catalogs and corresponding prose in the same change. Keep
   root README sections in the same semantic order and with matching level-two
   section counts. A matching count is a structural check, not proof of meaning.
3. Preserve command flags, exact API keys, example semantics and explicit safety
   boundaries. Translate explanatory comments and prose, not machine tokens.
4. Retain the distinctions between native and FCC, readiness and successful
   inference, a model report and independent acceptance, source publication and
   installation. Do not convert an English limitation into a localized promise.
5. Check every local link, diagram reference, code fence and shell example.
   Run the documentation and UI checks described below; review translation
   meaning separately from automated coverage.

If a complete guide translation is not maintained, link the English original
and state the available coverage. Do not create an empty localized README that
suggests full support. Do not copy the large historical validation archive merely
to make file counts match. Dated test reports remain authoritative as recorded.

A source or schema discrepancy is a defect to fix in all affected documents;
translations do not override runtime behavior. The [changelog](../CHANGELOG.md)
should describe changes to supported locales and operator-visible behavior.

## Add another language

1. Choose a stable locale code and human-readable name. Register support in
   `workbench/ui/src/i18n.js` (supported locales and loaders), add the option to
   both language selectors in `workbench/ui/src/index.html`, and add a lazily
   loaded `workbench/ui/src/locales/<locale>.js` catalog with the same required
   interface keys and placeholders. Extend `workbench/ui/tests/i18n.mjs` coverage.
2. Add `README.<locale>.md` with the English README's complete top-level scope.
   Add reciprocal language links in every maintained README.
3. Add practical operator guides under `docs/i18n/<locale>/`, or explicitly link
   the English reference and declare the narrower translated scope.
4. Register the README and guide paths in `docs/i18n/languages.json`. Update
   [INDEX.md](INDEX.md), this guide and relevant wiki navigation.
5. Test saved/browser/default selection, unsupported locales, storage failures,
   catalog load failures, in-place switching, form values and all lazy panels.
   Confirm that API payloads, terminal output and retained evidence are unchanged.
6. Review meaning, accessibility and layout with long labels. Measure the main
   bundle separately from optional locale chunks so translations do not silently
   inflate every initial load.

A manifest entry alone does not implement a Workbench language. The UI selector,
loader, catalog, tests and maintained documentation must agree before advertising
support. New translations must not add network translation calls or automatic
prompt injection.

## Initial-load cost

English labels remain the fallback source strings. Each non-English catalog is
an optional separate chunk; selecting one language must not fetch every other
catalog. Existing result/comparison panels remain lazy. The measured baseline,
final initial-import graph, individual locale sizes and chart are maintained
in [UI performance](UI_PERFORMANCE.md) so this guide does not duplicate figures
that can drift when a catalog changes.

These are build measurements, not network-speed benchmarks or promises about
future edits. There is no translation runtime dependency and no worker-context
addition. Rebuild both revisions and measure the initial import graph when
comparing future changes; summing every optional asset misstates initial load.

## Verification and publishing

Run the repository's documentation validator and the Workbench checks from the
source checkout. See [DEVELOPMENT.md](DEVELOPMENT.md) for the publication sequence:

```bash
python3 scripts/docs.py check
cd workbench/ui
npm run check
npm run build
npm run test:browser
```

These use existing dependencies; follow the documented DIRECT installation
procedure if packages are absent. Build before the browser tests so their fixture
loads the current assets. A successful build is not a visual review:
open each maintained language, switch while a form has input, and inspect narrow/long-label
layouts as well as the login screen. Review the rendered SVGs and Markdown.

Documentation validation checks registered paths, translated README structure,
links and other repository-specific constraints. Interface tests check locale
selection, catalog coverage and behavior. Neither automatically proves the
quality of a translation or the truth of a model-generated answer.

Publish the sources, catalog and documentation together using the project's
signed-commit/CI workflow. Installing UI changes still requires rebuilding and
serving the new Workbench assets; updating a README does not deploy them.
