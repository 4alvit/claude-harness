# Portable skill packs for Claude CLI

These five local packs supply reusable workflow instructions to the harness.
The runner loads only the packs explicitly selected with `--skill`. Their content
enters the worker's user context; the selected profile and optional `--only-tools`
subset continue to determine tool access. A pack cannot enable another tool,
authenticate an account, or expand the task's authorized changes.

For side-by-side tasks with no skill, one skill or combined capabilities, see
[task recipes and context control](TASK_RECIPES.md). That guide also explains
how to measure added context. The current coordinator MCP has no skill-selection
field; use the direct runner for an explicitly selected pack.

Every `run` and `interactive` launch passes an explicit reviewed model through
the local FCC launcher adapter. See [MODELS.md](MODELS.md). Saved model
preferences are not used. The examples below invoke the harness so that model,
profile, limits, and run evidence are supplied together.

## Available packs

- [office-artifacts](../skills/office-artifacts/SKILL.md): read and create basic
  DOCX, PDF, XLSX, and PPTX artifacts with independent content readback and PDF
  rendering. Use `artifacts`, or `full` for a combined task. Spreadsheet formulas
  are not recalculated; created strings remain literal. These tools do not edit
  existing office files in place or render DOCX/PPTX layouts. See the
  [artifact tool reference](../artifacts/README.md) for schemas and limits.
- [web-research](../skills/web-research/SKILL.md): public search, primary-source
  retrieval, source attribution, dates, and explicit retrieval failures. Use
  `research` or `full`; these tools do not share Chrome authentication.
- [browser-workflows](../skills/browser-workflows/SKILL.md): task-owned tabs and
  groups, page permission, fresh snapshots, field/select/check/submit operations,
  and verification of the application result. Use `browser` or `full`.
- [desktop-workflows](../skills/desktop-workflows/SKILL.md): exact-window native
  observation/action/readback, iPhone Mirroring installation boundaries, and IGW
  save/health/transport/telemetry distinctions. Use `observe`, `desktop`, or `full`
  according to the requested operation.
- [repository-work](../skills/repository-work/SKILL.md): scoped code changes,
  preservation of uncommitted work, meaningful checks, and reviewable diffs. Use
  `workspace`, or `full` when GUI work is explicitly part of the task. Publishing
  is not implied by a local code change.

## Select and run

List the local catalog and profile tool names:

```bash
cd ~/victron/claude-harness
bin/harness skills
bin/harness profiles
```

Run the deterministic office acceptance task in a fresh run directory:

```bash
bin/harness run --profile artifacts --skill office-artifacts --task-file tasks/artifacts-smoke.md --timeout 600 --max-turns 20
```

Afterward, run `bin/verify-artifacts` with the actual returned run ID. This reads
the files independently of the worker's final report and emits JSON; it does not
modify the artifacts. The following commands accept the run ID from the terminal:

```bash
read -r RUN_ID
bin/verify-artifacts "$RUN_ID"
```

The smoke task uses only disposable marker data. Its acceptance requires real
creation, separate inspection, spreadsheet cell readback, and rendering of PDF
page 1. A successful worker process or a JSON success claim alone is insufficient.
Structural verification and a human/model visual review of the rendered page
remain distinct evidence.

Other bounded examples:

```bash
bin/harness run --profile research --skill web-research --prompt 'Find the official Chrome tabGroups API documentation. Fetch the relevant source and explain how a group title and color are updated. Cite the exact documentation URL.'
bin/harness run --profile browser --skill browser-workflows --prompt 'Open https://example.com/ in one new owned tab and put it in a blue group named Claude skill demo. Verify the URL and group. Leave the tab open.'
bin/harness run --profile observe --skill desktop-workflows --prompt 'Find the iPhone Mirroring window and report its visible connection state. Inspect only that window, make no changes, and report if it is absent.'
bin/harness run --profile workspace --skill repository-work --workdir ~/victron/inverter-desktop --prompt 'Read the project instructions and package scripts. Report the existing build and check commands. Do not modify files or run a build.'
```

For a combined task, repeat `--skill` and select a profile that actually contains
the required tools. Narrow it further when useful:

```bash
bin/harness run --profile full --skill web-research --skill office-artifacts --only-tools mcp__web__web_fetch,mcp__artifacts__artifact_create,mcp__artifacts__artifact_inspect --prompt 'Fetch https://developer.chrome.com/docs/extensions/reference/api/tabGroups and create chrome-groups-note.docx with a concise explanation of updating a group title and color, including the source URL. Inspect the resulting DOCX before reporting its path.'
```

Appending `--dry-run` validates the command and records the selected instructions
without starting Claude. For an interactive iTerm2 session, selected packs are
supplied in the initial user context and the worker waits for the actual task:

```bash
bin/harness interactive --profile full --skill repository-work --skill desktop-workflows --workdir ~/victron/inverter-desktop
```

These are orchestrator/user commands. A delegated worker should not recursively
launch another worker unless its task expressly requests that behavior.

## What the loader accepts

The catalog reads `skills/NAME/SKILL.md` inside this harness. Names use lowercase
letters and digits separated by single hyphens and are at most 63 characters.
The folder and frontmatter name must match. Symlinked skills, external paths,
duplicate selected names, and malformed metadata are rejected.

Select at most eight unique packs per run. Their combined raw UTF-8 content must
not exceed 65,536 bytes. Frontmatter supports exactly two single-line string
fields, `name` and `description`, followed by a nonempty Markdown body. Use plain
strings without YAML-special punctuation, JSON-compatible double quotes, or YAML
single quotes; quote a description containing a colon-space or comment-like `#`.
Nested metadata, block scalars, `allowed-tools`, and arbitrary frontmatter keys
are outside this deliberately small local format.

Run evidence includes each selected pack's name, description, path, SHA-256, and
byte count, plus `loaded-skills.md` containing the loaded content. This records
which revision the worker received. The files can contain task instructions, so
keep run evidence private alongside the other harness logs.

The `SKILL.md` layout follows the documented skill convention; this harness uses
its own explicit local loader. It does not call the Responses API skill service
or install Codex plugins. See the official
[skill format and instruction handling](https://developers.openai.com/api/docs/guides/tools-skills).

## Add a local pack

Choose an unused safe name and create its directory under `skills/`. Save a
`SKILL.md` with the simple frontmatter and instructions that fit the task. For
example, `skills/release-notes/SKILL.md` could contain:

```markdown
---
name: release-notes
description: Draft release notes from the requested repository revision range without publishing them.
---

Use the workspace profile. Read the requested revision range and relevant
release-note convention. Draft notes for observable user changes, link the
supporting local changes, and identify unverified claims. Save only the requested
output file. A draft does not authorize a tag, release, push, or publication.
```

Use instructions written or reviewed for this project. Do not import arbitrary
web pages or another tool's private prompts as executable guidance. Reference
only tools that the selected profile publishes, include the real verification
step, and state concrete unsupported cases when they affect the task. Do not put
credentials in a pack or use it to enable hooks, shell escapes, security changes,
or interfaces already denied by the environment.

Check the new name with `bin/harness skills`, inspect its content, and perform a
dry run before a real task. A catalog/frontmatter check proves discoverability,
not workflow success. Validate behavior on disposable inputs and retain the actual
tool evidence and independent readback before describing it as tested.

## Local capability boundaries

The supported packs call the local artifact server, public web server, Chrome
extension, Peekaboo, and Claude workspace tools. Their setup and permission
requirements remain in force. iPhone Mirroring still depends on the connected
phone and the legitimate application distribution route. A denied iTerm2 UI
surface or `chrome://extensions` page cannot be accessed through a helper added
by a skill; report the required permitted user step.

Codex sidebar/task management and account-connected tools belong to the installed
Codex environment. This loader does not transfer its private sessions or connector
authentication. A public API/MCP service requires its own supported integration
and authorization. OpenAI's portable Claude Code developer plugin explicitly
excludes the Codex-specific Platform connector.
[Portable developer plugin scope](https://developers.openai.com/learn/developers-codex-plugin).

Image generation also requires a separate service integration. Selecting a skill
or the FCC free model does not supply the Codex image-generation tool or API
credentials. The public OpenAI image API documents its own authentication and
request flow. [Image generation API](https://developers.openai.com/api/docs/guides/image-generation).
