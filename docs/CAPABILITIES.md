# Exact capabilities and compact delegation

The parent discovers five coordinator tools, then requests only the metadata it
needs through `harness_capabilities`. Worker catalogs are built from the selected
profile and exact `only_tools`; a recipe or skill never grants an omitted tool.
The execution path is shared by Codex, OpenCode, agy and Claude CLI parent clients.
Client registration remains in [installation](INSTALLATION.md). Detailed native
operations, Chrome permission semantics, CLI examples, prior observed limits and
application integration guidance are preserved in
[native and Chrome capability details](CAPABILITY_DETAILS.md).

## One source of operational requirements

`lib/tool_capabilities.py` describes image requirements, server ownership,
coordinator modes and desktop coordination. `bin/harness` still owns the reviewed
exact profile catalog. Every published tool must have capability and trusted
instruction mappings. Unknown server mappings fail before launch.

At run preparation, the runner computes requirements from the actual selected
tools and records `capability_requirements` in `command.json` and `status.json`.
It loads one [strictly validated local profile configuration](WORKER_CONFIG.md), then writes private
`mcp.run.json` with only selected servers. Automated runs additionally include
the single reporting server. Interactive sessions use the same server filtering.
Omitted native tools are removed with `--tools`; omitted MCP tools are explicitly
denied. No broad server permission, fallback model or new account is introduced.

For example, `full` with only `Read` starts no task MCP servers, uses a text route
by default and does not reserve the desktop. `artifacts` with only
`artifact_sheet_read` likewise has no image requirement. Selecting
`artifact_render_pdf`, `headless_screenshot`, or Peekaboo `see`/`image` requires
an image-capable reviewed model. Native `Read` is classified as text retrieval;
if a task intentionally reads image files through it, explicitly select a
reviewed image-capable model. Tool metadata cannot infer the type of a future
path argument.

In FCC mode the default route is `qwen` for an image requirement, `nemotron` for text-only
research/services, and `north` for other text-only work. An explicit route is
never replaced: incompatible or unavailable routes fail with evidence. Every
real run still validates a fresh public catalog and zero pricing; offline
planning is not live availability. See [model policy](MODELS.md).

On the FCC backend, native `Write`, `Glob` or `Grep` selects standard CLI mode with existing isolation
guards, because the reviewed CLI omits those tools in bare mode. Other subsets
retain bare mode. Actual CLI loopback tests, not only fake runner tests, establish
this compatibility behavior. The `claude-native` backend always uses standard
CLI mode and native model selection, without the FCC catalog or proxy.

The optional `reverse` profile adds four static REA operations for captured JavaScript/Electron applications. It is deliberately absent from `full` and requires an explicit selection. See [installation, limits and prompts](REVERSE_ENGINEERING.md).

The separate [`reverse-extended` profile](REA_EXTENDED.md) exposes four wrapper
tools for the pinned full REA catalog: `rea_catalog`, `rea_execute`,
`rea_result` and `rea_prompt`. Schemas, guides and the [six official workflows](REA_PROMPTS.md)
are retrieved on demand. Prompt/catalog/result reads
support `read`; `rea_execute` requires `act` and reserves the desktop because
upstream operations can execute or attach to applications. This optional
profile is absent from `full`, has no native Bash tool and is not a sandbox.

The optional [`browsentic` profile](BROWSENTIC.md) provides seven text-only tools through a filtered local MCP adapter. It is absent from default setup and `full`, works with native/FCC workers, and reserves the shared desktop lock. It does not provide the Chrome bridge's per-task tab ownership or headless origin isolation.

## Read, edit and act

The optional [ARTEMIS profiles](ARTEMIS.md) add two device observation tools in
`mobile-observe` and thirteen atomic tools in `mobile`. Both are available to
native and FCC workers, and excluded from default setup and `full`.
`mcp__artemis__get_ui_hierarchy` is text-only; `mcp__artemis__take_screenshot`
requires an image-capable route. Both can be selected in `read` mode. Device
actions require `act`; a separate device-session lock serializes cooperating
workers without reserving the Mac desktop. Offline discovery does not contact
the device. Local readiness and explicit target probing remain separate checks.

Profile discovery returns each tool's `coordinator_modes`, `read_only`,
`requires_image` and server, alongside the exact names. These describe admission,
not an assertion that a specific task succeeded.

- `read` permits only reviewed read operations. Workspace defaults are
  `Read,Glob,Grep`; every other profile requires explicit names unless supplied
  by an opted-in recipe.
- `edit` is restricted to workspace tools in an isolated clean Git worktree.
- `act` supports explicit scoped non-workspace operations. `workspace` and
  `full` cannot use `act`; full-profile tasks that need mutations require an
  appropriately scoped direct runner or distinct coordinator stages.

Peekaboo's `observe` server restricts arguments as well as names. A tool name
such as `app` in the broader desktop profile does not inherit that read guarantee.
Chrome/Peekaboo selections reserve the shared desktop; `full` with `Bash` retains
that reservation conservatively. Headless sessions do not reserve the desktop.
Locks coordinate cooperating harness processes; they are not an OS sandbox.

The optional `semantic` profile exposes only outline, definition and reference
retrieval. Its server snapshots the authorized source scope. The `headless`
profile exposes scoped task-owned browser operations; its isolated session must
be opened through an action before snapshot inspection. See the respective
[semantic](SEMANTIC.md) and [headless](HEADLESS_BROWSER.md) references
for local prerequisites and operational limits. Headless origin scope comes from
host configuration, not worker arguments; a selected headless server records
its canonical origin allowlist in run requirements and freezes it in the private
MCP configuration. No configured origin means operations cannot start.

## Skills and recipes through the existing MCP catalog

Discover metadata only when relevant:

```json
{"topic":"skills","query":"review","limit":3}
```

```json
{"topic":"recipes","limit":3}
```

Use `next_offset` as the next request's `offset`; a null value ends pagination.
Skill discovery returns names and short descriptions, never Markdown bodies.
Recipes return their exact profile/mode/tools, skill names, timeout/turn ceilings,
acceptance floor and source hash. None of this metadata is injected into workers
unless the parent selects it. The initial five-tool catalog remains below
5,000 serialized JSON bytes in the regression suite; byte counts are not tokens.

A recipe supplies defaults and ceilings. Explicit tool and skill arrays may
narrow it, but cannot add entries; explicit timeout and turns may only decrease.
The profile and mode cannot change. To perform a different task, submit a
separately scoped request without that recipe. The task's concrete acceptance
criteria remain required through MCP and are supplemented by the recipe floor.

```json
{
  "idempotency_key":"diagnose-widget-1",
  "recipe":"repository-diagnosis",
  "task":"Read src/widget.py and its direct callers. Explain why empty input produces an exception. Do not change files.",
  "workdir":"/absolute/path/to/project",
  "only_tools":["Read"],
  "timeout":90,
  "max_turns":5,
  "acceptance_criteria":"Identify the observed failing path and cite the current source locations; separate assumptions from evidence."
}
```

Maintained recipes are `repository-diagnosis`, `review-code`, `simplify-code`,
`public-research`, `document-draft` and `static-diagram`. They are intentionally
small task shapes, not a second workflow engine. The durable implementation →
checks → review workflow remains [coordinator-workflow](CODE_WORKFLOWS.md).

Without a recipe, select zero to eight skill names using `skills`. Omission and
an empty array inject no skill body. Selected files together must fit 64 KiB,
which is a hard input bound rather than a recommended context target. The new
engineering/document/diagram skills are short original instructions, not copies
of complete third-party plugin catalogs.

Submission stores the exact UTF-8 skill source and SHA-256 in the resolved job
request. The worker receives a private frozen selection, never a fresh lookup of
a queued name. The runner validates each hash and parses those bytes; final
coordinator evidence must match the resulting skill metadata. Recipe content and
hash are also persisted. Reusing an idempotency key returns that original job
even after local skills/recipes change. A new job key deliberately selects the
currently installed versions. See [skill loading](SKILLS.md).

## Diagnosis and upgrade checks

Before upgrading or moving the checkout, drain existing work and verify that
all parent MCP servers sharing the pool have stopped. Follow the
[upgrade](INSTALLATION.md#upgrade-an-existing-installation) or
[relocation procedure](INSTALLATION.md#backups-relocation-and-rollback),
run `bin/setup` after the source change, then reconnect every parent using the
preserved pool policy. Source updates alone do not refresh running processes.
Verify profile discovery from each actual parent and run
`bin/harness-mcp --allow-root /absolute/workspace --check` from the intended
installation before a scoped task.

If an exact tool is rejected, inspect the selected profile and mode. If a recipe
rejects an override, narrow the override or submit an explicitly scoped request
without it; do not edit the recipe merely to bypass its ceiling. Missing optional
semantic/browser dependencies should be fixed only when that adapter is needed.
Unused adapters do not start in a narrow run.

For a context admission rejection, reduce selected tools/skills and use bounded
retrieval or a fresh handoff. A recipe's turn/time ceiling is not a provider token
budget. For missing reports, inspect preserved evidence and use the separate
[report recovery workflow](RESULTS.md); never repeat task actions just to obtain
a report. A process completion or a structurally valid report is still not
independent acceptance.
