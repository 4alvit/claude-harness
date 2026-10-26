# Approved visual assets

The local visual-asset workflow keeps approved styling consistent across
release cards, documentation illustrations and diagrams. It uses Python
standard-library code, makes no network requests and adds no Workbench
JavaScript. It is independent of the selected native Claude or FCC model.

![Approved inputs, dependency tracking, source checks and separate visual review](assets/visual-assets.svg)

## Scope and design

The workflow borrows approved slots and selective invalidation from
[Higgsfield Brandkit](https://github.com/higgsfield-ai/skills/blob/f83af0bc1d937c8119099a11f8ebbf5e6fb99819/higgsfield-brandkit/SKILL.md).
This is an independent implementation. No upstream skill bundle, generated
brand identity, model weights or CLI binary is bundled.

Three slots describe approved inputs: `palette`, `typography` and `logo`.
Changes are explicit, revision-checked operator actions. An artifact records
only the slots it actually uses. Changing typography therefore does not make
a symbol-only logo stale unless typography was declared as a dependency.
Registration and successful source checks do not grant final acceptance.

State belongs to the selected project, under `.state/visual-assets/`.
Keep that private generated directory out of version control; commit reviewed
source assets and input specifications when appropriate. The local operator
can edit state, so approval names and receipts are records, not independent
proof of authorization or tamper-proof attestations.

## Installation and a local example

Use a checkout containing `bin/visual-assets` and Python 3.11 or later on macOS
or Linux. No FCC, Higgsfield account or additional package is needed. These
operator commands do not require reconnecting an existing MCP server. Selecting
the new skill in an installed harness requires the normal
[source upgrade](INSTALLATION.md#upgrade-an-existing-installation).

The [example directory](examples/visual-assets/README.md) contains editable SVG
sources and JSON inputs. Copy it to a disposable project, then follow its
commands. Running a local example is not a cloud-generation test.

## Worker use and context

Select `--skill visual-assets` only for tasks that need it. The skill does not
change the tool profile. For example, from the harness checkout:

```bash
bin/harness run --backend claude-native --auth subscription --model sonnet --profile workspace \
  --workdir /absolute/path/to/project --skill visual-assets \
  --task-file /absolute/path/to/visual-task.md --timeout 600 --max-turns 12
```

Replace both paths with real paths. The [native runner](NATIVE_CLAUDE.md)
additionally requires an authenticated Claude CLI and Python 3.13+ on macOS
(3.11+ on Linux); the standalone visual-asset commands only need Python 3.11+.
This example explicitly selects subscription authentication. A suitable task is:

> Use the existing approved palette and typography. Update only the release
> card with the supplied release title. Preserve the symbol-only logo. Register
> the card's actual dependencies, verify the saved SVG and report its hash and
> remaining visual-review requirements. Do not approve new branding, install
> tools, upload files or request cloud generation.

Native or FCC workers still require the exact tools selected for their task.
The host can run approval and verification commands itself when the worker
only edits files. Never expose paid submission as an automatic worker action.

The upstream eight entry-point skills measured 93,838 bytes at `f83af0b`,
before references. Only the selected compact skill enters initial context;
detailed guidance is read on demand. The existing 64 KiB combined skill limit
and five-tool parent coordinator catalog remain unchanged. Bytes are not tokens.

## Command contract

`bin/visual-assets --project ROOT` accepts `init`, `status`, `approve`,
`register` and `verify`. ROOT must be an existing absolute directory without
symlink components. Input files are relative to ROOT; dot/parent components,
symlinks and state-directory inputs are rejected. Resolve your own temporary
root first on macOS, where `/tmp` is a symlink.

`approve` requires `--slot`, `--value-file`, `--expected-revision` and
`--approved-by`. Palette values are named six-digit hex colors; typography
values are named font-family strings; logo input is `{"path":"relative.svg"}`.
First approval expects revision 0. `register` requires `--id`, `--path`,
`--depends` and `--checks-file`; replacement also requires the current
`--expected-revision`. Registration records dependencies and content without
approving the resulting appearance. `verify --id ID` exits 2 on failed checks.

Checks files contain `width`, `height`, `text`, `colors` and `fonts`. Text is a
complete list of text-element contents, compared as a multiset; colors and
fonts are exact sets of explicit source declarations, not partial matching.
Colors/fonts must belong to the selected approved slots when those slots are
dependencies. See the runnable example for complete input files.

Bounds: input JSON 64 KiB, SVG 1 MiB / 5,000 elements / depth 64, logo source
20 MiB, state 2 MiB / 128 artifacts. Status distinguishes `unverified`,
`current`, `failed`, `stale` and `changed`; `current` never means visually
accepted. File and slot changes remain observable after previous verification.

## What verification means

Checks concern the saved SVG source and registered input revisions: dimensions,
exact text nodes, declared colors/fonts, structure and file hash. The supported
self-contained subset rejects active or external content and unsupported
styling rather than guessing its meaning.

Source checks do not prove rendered font availability, glyph coverage, contrast,
absence of overlap, correct diagrams or product claims. Review a rendered result
separately with an authorized viewer; record what was actually inspected.
Changing an approved logo or artifact after registration is a changed input,
not acceptance under its previous hash.

## Recovery

- A stale artifact needs review and selective editing against current inputs,
  then fresh registration with `--expected-revision` set to the current
  artifact revision, and verification. Do not rewrite every artifact
  merely because one slot changed.
- A revision conflict means someone changed a slot since it was inspected.
  Read current state and review that change before approving again.
- Unsupported SVG needs a simpler source or a separate appropriate validator.
  Do not describe a rejected file as verified.
- Missing or corrupt state is an error. Preserve it for diagnosis; never reset
  approval history automatically.

Optional generation has a separate cost/recovery contract in
[Higgsfield jobs](HIGGSFIELD.md). See also [local artifacts](../artifacts/README.md),
[skills](SKILLS.md) and [validation records](VALIDATION.md).
