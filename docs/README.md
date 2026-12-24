# Documentation

The harness runs bounded workers over local projects and returns checked
results; this directory holds its engineering guides, operator manuals, worked
examples and the translated entry points.

## The full index

- [Documentation index](INDEX.md) — the complete grouped index of every guide in this directory; start there.

## Security and pull-request repair

- [Security policy](SECURITY.md) — private reporting, supported versions, scope and secret handling.
- [Bounded pull-request repair](PR_REPAIR.md) — separating trusted GitHub observation from code changes.
- [Explicit optional metadata cancellation policy](PR_REPAIR_OPTIONAL_METADATA.md) — why a cancelled check is never read as success.

## Wiki source

The wiki pages are committed here and published from this tree.

- [Claude Harness wiki](wiki/Home.md) — the wiki home page.
- [Architecture](wiki/Architecture.md) — the short wiki architecture page, pointing at the full manual.
- [Getting started](wiki/Getting-started.md) — choosing one backend for a new installation.
- [Operations and recovery](wiki/Operations.md) — the routine commands, pointing at maintenance.
- [Development and delivery](wiki/Development.md) — the publishing process in brief.
- [Process and results](wiki/Process-and-results.md) — one delivery followed end to end.
- [Frequently asked questions](wiki/FAQ.md) — questions that come up before installing.
- [Languages and translations](wiki/Languages.md) — which pages are maintained per language.
- [Wiki Claude Harness](wiki/Home-ru.md) — Russian wiki home.
- [Claude-Harness-Wiki](wiki/Home-de.md) — German wiki home.
- [Wiki de Claude Harness](wiki/Home-es.md) — Spanish wiki home.
- [Wiki de Claude Harness](wiki/Home-fr.md) — French wiki home.
- [Wiki sidebar](wiki/_Sidebar.md) — the navigation links shared by every wiki page.
- [Wiki footer](wiki/_Footer.md) — the footer text and the link back to this index.

## Worked examples

- [Reproduce a bounded code workflow](examples/code-workflow/README.md) — implementation, host checks, read-only review and repair in sequence.
- [A small console acceptance task](examples/console-review/README.md) — a deliberately flawed small source file to review.
- [Portable delivery-evaluation examples](examples/delivery-evaluation/README.md) — three synthetic tasks with their acceptance criteria.
- [Evidence coverage acceptance cases](examples/evidence-coverage/README.md) — cases that separate exact citation from literal search coverage.
- [Verify an evidence report against retained tool receipts](examples/evidence-verification/README.md) — adding a machine check to an evidence report.
- [Repeatable learning-review exercise](examples/learning-review/README.md) — synthetic inputs for comparing what a worker learned.
- [Import maintenance notes](examples/learning-review/observations.md) — the synthetic records the learning review works from.
- [Review these four regular files](examples/learning-review/TASK.md) — the task text for the learning review.
- [text-import skill](examples/learning-review/skills/text-import/SKILL.md) — the skill pack used by that exercise.
- [Verify an upgraded installation through its parent MCP client](examples/post-upgrade/README.md) — what to check after an upgrade.
- [Worked example: a repository maintenance campaign](examples/repository-maintenance/README.md) — the full campaign pack.
- [Parent prompt: maintain one repository](examples/repository-maintenance/PROMPT.md) — the prompt to use once the contract is filled in.
- [Publish a maintenance iteration to GitHub or GitLab](examples/repository-maintenance/FORGES.md) — the operator appendix for publishing.
- [Resume a repository maintenance campaign](examples/repository-maintenance/RESUME.md) — the parent prompt for resuming.
- [Local visual-asset walkthrough](examples/visual-assets/README.md) — registering assets and running the deterministic checks.

## Translations

- [Установка: Claude native, FCC и необязательные компоненты](i18n/ru/INSTALLATION.md) — Russian installation guide.
- [Эксплуатация, проверка результатов и устранение ошибок](i18n/ru/OPERATIONS.md) — Russian operation and troubleshooting.
- [Ручная передача задачи Freebuff](i18n/ru/FREEBUFF_HANDOFF.md) — the manual Freebuff handoff, in Russian.
- [Installation und Aktualisierung](i18n/de/INSTALLATION.md) — German installation guide.
- [Betrieb, Ergebnisprüfung und Fehlerbehebung](i18n/de/OPERATIONS.md) — German operation and troubleshooting.
- [Instalación y actualización](i18n/es/INSTALLATION.md) — Spanish installation guide.
- [Operación, comprobación de resultados y diagnóstico](i18n/es/OPERATIONS.md) — Spanish operation and troubleshooting.
- [Installation et mise à jour](i18n/fr/INSTALLATION.md) — French installation guide.
- [Exploitation, vérification des résultats et dépannage](i18n/fr/OPERATIONS.md) — French operation and troubleshooting.

## Release records

- [0.1.0-beta.4 source preview: operator guide](releases/0.1.0-beta.4.md) — what the source preview is for and its isolation rules.
- [Workbench screenshot](screenshots/README.md) — the real UI capture, its source commit and how the rendering was made.
