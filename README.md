# claude-harness

Install on a machine with **only native Claude Code** using the
[standalone claude-native operator guide](docs/NATIVE_CLAUDE.md). It covers fresh
setup, Claude-to-Claude delegation, bounded workflows, upgrades and troubleshooting.
This opt-in backend needs no FCC,
OpenCode or agy; it preserves bounded tasks, MCP coordination, evidence and
optional tool profiles. Existing FCC installations keep their current default.

The [repository maintenance campaign](docs/REPOSITORY_MAINTENANCE.md) provides
a copyable native-parent prompt, GitHub/GitLab delivery steps, strict coverage
checks and bounded 2/5/300-attempt or supervised continuous variants.

Private source: [4alvit/claude-harness](https://github.com/4alvit/claude-harness).
See [repository setup and testing](docs/REPOSITORY.md) for Terraform ownership,
the directory migration, reproducible dependencies, and CI scope.

Start with [installation and upgrades](docs/INSTALLATION.md),
[troubleshooting](docs/TROUBLESHOOTING.md), or the
[complete documentation index](docs/INDEX.md). The
[changelog](CHANGELOG.md) records changes and operator impact;
[development and publishing](docs/DEVELOPMENT.md) covers signed commits, push
and PR verification.

[Harness Workbench](docs/WORKBENCH.md) adds a local browser interface with
persistent tmux terminals, separate Git workspaces and bounded jobs. Native
installations use only Claude; FCC installations can also configure OpenCode/agy
routes. [Reviewed plans](docs/WORKBENCH_PLANS.md) automatically run small steps with
fresh contexts and compact handoffs. Optional [Lima VMs](docs/WORKBENCH_VM.md)
provide separate Linux environments with an anonymous free OpenCode route.
Ordinary host worktrees still share the host account. The guide covers local
installation, background operation and an SSH-based Linux deployment.
The [access guide](docs/WORKBENCH_ACCESS.md) covers opening without copying a
token, remembering browsers across restarts and optional HTTPS access on a LAN.

[Task recipes and context control](docs/TASK_RECIPES.md) provides copyable CLI
and MCP calls with exact tool subsets and optional skills. The
[portable evaluation examples](docs/examples/delivery-evaluation/README.md)
publish the synthetic test prompts, input fixtures and independent code checks.
The optional [research and learning workflows](docs/ECC_ADOPTION.md) help inspect
existing solutions and review reusable lessons. Skill discovery reports exact
source/context bytes without loading the skill body into a model.
For complete step-by-step runs, use [post-upgrade MCP acceptance](docs/examples/post-upgrade/README.md)
or [implementation, host checks and review](docs/examples/code-workflow/README.md).
Each guide explains what starts a model, what success looks like and how to
recover without replaying an uncertain action.

The working installation on this Mac is `~/victron/claude-harness`.
Development worktrees are separate checkouts; inspect `git worktree list` for current paths. Merging a PR
does not update either a running proxy or an existing parent MCP connection;
follow the [upgrade procedure](docs/INSTALLATION.md#upgrade-an-existing-installation).

A local worker pool for Codex, OpenCode, agy and Claude CLI coordination,
and direct use from iTerm2. The existing FCC installation uses this route:
`fcc-claude` → dedicated FCC proxy → OpenRouter. Peekaboo controls macOS and
iPhone Mirroring, Chrome MCP controls tabs and pages, and Claude's built-in
tools handle files and shell commands. A public web MCP provides search and
bounded page retrieval without borrowing a browser login.
An artifact MCP reads and creates PDF, DOCX, XLSX, and PPTX files. Local skill
packs supply reusable workflows selected explicitly with `--skill` or the coordinator's `skills` field. Discover compact recipes on demand with `harness_capabilities`.

Optional [host-authored evidence task contracts](docs/EVIDENCE_TASK_CONTRACTS.md)
check full-line citations, complete reads and exact full-source literal searches
against pinned input hashes. These checks supplement source-claim verification;
free-form conclusions still need independent review.

Optional [retained evidence search](docs/EVIDENCE_SEARCH.md), [native editable presentations](docs/NATIVE_PRESENTATIONS.md), [sequence/deployment/change diagrams](docs/DIAGRAM_LAYOUTS.md), and [specification checks](docs/EVIDENCE_AND_DELIVERY.md) extend bounded delivery. See [complete recipes and acceptance](docs/EVIDENCE_AND_DELIVERY.md) for cross-client calls and upgrade checks.

Optional [semantic source queries](docs/SEMANTIC.md), a [task-owned headless browser](docs/HEADLESS_BROWSER.md), [static REA application analysis](docs/REVERSE_ENGINEERING.md), and [Office conversion, recalculation and static diagrams](docs/OFFICE_DELIVERY.md) extend those tools without enlarging every worker's context. [Frozen delivery evaluations](docs/DELIVERY_EVALUATION.md) and [report-only recovery](docs/RESULTS.md) preserve evidence and keep independent acceptance separate.

For broader application investigation, the optional [on-demand REA profile](docs/REA_EXTENDED.md)
exposes the pinned native, package and runtime catalog through three compact
tools. Load the `reverse-engineer-anything` skill only for that task; engine
dependencies and permitted actions remain explicit.

**Every FCC harness launch explicitly pins a reviewed free model for the exact selected tools.**
The default policy uses Qwen for selected image-returning tools, Nemotron for research/service tasks, and North for other text-only tasks, including REA. Use `--model ALIAS` to select
another reviewed route. The public catalog must show current availability,
required capabilities, and zero pricing. Per-run headers pin auxiliary Claude
aliases to the same route without changing concurrent runs. Saved FCC fallbacks
are disabled. See [model selection and checks](docs/MODELS.md).

On October 5 the default Qwen route is absent from the live catalog. Visual jobs
need an explicit available reviewed alternative such as `--model omni`; the
harness does not silently replace a selected model. Workspace North is available.

All project documentation and task templates are maintained in English.
[CLAUDE.md](CLAUDE.md) defines the shared worker contract. The runner adds only
the relevant [capability instructions](instructions/) for the selected tools.
Harness maintainers also read [MAINTENANCE.md](docs/MAINTENANCE.md).
The [shared MCP coordinator guide](docs/COORDINATOR.md) covers client setup,
durable jobs, isolated editing worktrees, cancellation, independent acceptance,
verified handoffs and complete-request context limits. Ordinary workers do not
inherit the coordinator tools or its conversation history.
Use [durable code workflows](docs/CODE_WORKFLOWS.md) for an implementation,
host-check and independent-review loop that preserves the candidate code and
can resume from a saved checkpoint. The host CLI loads its manifest on demand.
See the [native Grok context review](docs/CONTEXT_REVIEW.md) for independently
checked savings, remaining limits and the next validation priorities.

On 2026-10-02, fresh end-to-end checks passed for workspace code with
`--model north`, native desktop control with `--model omni`, and offline service
diagnostics with `--model north`. Qwen encountered an upstream rate limit during
this check. See [validation evidence and limits](docs/VALIDATION.md) and
[repeatable workspace/services tests](docs/SMOKE_TESTS.md).

## Quick start

These FCC commands assume the reviewed dependencies and provider configuration are
already installed. For a fresh Mac, follow [installation](docs/INSTALLATION.md)
first; `setup` alone does not provision FCC or Claude Code.

```bash
cd ~/victron/claude-harness
bin/setup
bin/proxy start
bin/models list
bin/doctor --profile observe --model omni
bin/harness run --task-file tasks/observe.md --profile observe --model omni --timeout 180 --max-turns 8
bin/harness status
```

For cross-CLI delegation, connect `bin/harness-mcp --allow-root /absolute/project`
as a stdio MCP server in the parent client. Generate the matching format with
`bin/coordinator-config --client opencode --allow-root /absolute/project`
(also `claude`, `agy`, `codex`). See the [complete setup](docs/COORDINATOR.md).
The [operation/runtime guide](docs/OPERATIONS_AND_RUNTIME.md) documents the
shared CLI/MCP contracts, on-demand discovery, stale-process checks and lazy
Workbench result panels. The parent catalog remains five tools; detailed schemas
are loaded only when requested.
Before changing an existing installation, follow the
[upgrade procedure](docs/INSTALLATION.md#upgrade-an-existing-installation): drain
work, stop every parent connection sharing the pool, stop the proxy, then update
source and run setup. Restart the proxy and reconnect every parent before
resuming work. The runner requires context admission policy 1 and per-run model
routing. In the verified desktop interface, switch the existing `fcc-harness`
entry off and on; there was no Restart button. Confirm the new fields with
`harness_capabilities` in each actual parent session before submitting work.
See [client reconnection](docs/INSTALLATION.md#reconnect-the-parent-mcp-client).

`setup` installs the tested Peekaboo 4.5.0 locally in `.vendor`, verifies the
archive SHA-256, and generates MCP configurations with absolute paths.
Requirements: Apple Silicon macOS, Python exactly 3.14.7 for the pinned FCC
6.16.0, and working FCC credentials plus Claude Code. The reviewed Claude
version is 2.1.267. Use the [FCC upgrade guide](docs/FCC_UPGRADE_2026_10.md)
before changing an existing installation; a source update does not replace live
MCP or proxy processes. Homebrew Peekaboo 4.6.0 crashes here because of an
incompatible Swift runtime; keep the tested local version until a replacement is validated.

`proxy start` runs a separate service at `127.0.0.1:18082`. Existing FCC sessions
on port 8082 remain separate. `bin/proxy status` checks the service;
`bin/proxy stop` stops only the process owned by this harness. No login service
is installed: run `start` again after reboot. For foreground diagnostics, use
`bin/fcc-vision-server run --port 18082`.

`doctor` neither clicks the UI nor calls the model. It may refresh public model
catalog metadata and checks both the launcher and per-run proxy routing protocol. Exit 0 means the selected
profile's prerequisites and permissions are available; exit 2 identifies a
readiness issue in its JSON output. Select `--profile workspace`, `browser`, `research`, `artifacts`, or
`services`, `services-write`, or `full` for those checks. A disconnected Chrome extension does not prevent
workspace or desktop readiness. A Chrome connection permits tab operations;
the loaded extension must also match the local version and tool catalog.
Page content still needs a site grant or a user `activeTab` gesture. Web readiness
checks the adapter/catalog, not external provider availability. Readiness
is not proof that a particular application task will succeed.

## Interactive Claude in iTerm2

```bash
~/victron/claude-harness/bin/proxy start
~/victron/claude-harness/bin/harness interactive --profile full --model omni --workdir ~/victron/inverter-desktop
```

Enter tasks in the normal Claude CLI interface. The runner supplies the model,
MCP configuration, and proxy settings. `full` includes Chrome after the one-time
extension setup below. Use `workspace` for repository work or `desktop` for
native GUI work. Interactive sessions default to a two-hour limit (`--timeout`),
hold the desktop lock for GUI profiles, and return control to the terminal when
they end. The harness does not capture the interactive transcript; Claude CLI
may retain its own local history. Use `run` for reproducible orchestration reports.

## Submit a task

List reusable workflows with `bin/harness skills`. Add one or more skills to an
automated or interactive session:

```bash
bin/harness interactive --profile full --model omni --workdir ~/victron/inverter-desktop --skill repository-work --skill browser-workflows
bin/harness run --profile artifacts --model omni --skill office-artifacts --task-file tasks/artifacts-smoke.md --timeout 600 --max-turns 20
```

The local packs cover office artifacts, public research, Chrome workflows,
native desktop workflows, repository changes, diagnosis, review, simplification
and static diagrams. Parent MCP clients can discover/select skills and bounded
recipes through the existing five-tool coordinator. Their English instructions
are loaded into user context and recorded with SHA-256 hashes for each run.
They cannot enable tools excluded by the profile or `--only-tools`. See
[skills and extension guide](docs/SKILLS.md) for adding another local workflow.

```bash
bin/harness run --profile desktop --model omni --task-file tasks/local-my-task.md --timeout 600 --max-turns 20
```

Create `tasks/local-my-task.md` from an appropriate template, replacing its
placeholders with real inputs. The runner reads the file and sends its contents
to the model, appending the root [CLAUDE.md](CLAUDE.md) contract and selected
capability instructions. Exact prompt text, source hashes and byte counts are
retained privately in the run directory. `full` with Bash keeps all of its
capability sections because narrowing MCP tools does not narrow shell access.
The separate opt-in `reverse` profile is not included in `full`.
Add `--dry-run` to validate arguments without starting Claude. Use `--stdin`
to receive task text from another process.

For a narrowly scoped automated task, use `--only-tools` with exact names from
`bin/harness profiles`. For example, a group-renaming continuation needs only:

```bash
bin/harness run --profile browser --continue-browser RUN_ID --only-tools mcp__chrome__browser_status,mcp__chrome__browser_tabs,mcp__chrome__browser_group_update --task-file tasks/local-rename-group.md
```

Replace the run ID and task file. The subset cannot add tools from another
profile. Omitted MCP tools are explicitly denied with `--disallowedTools`;
omitted built-in tools are removed from `--tools`. Additional native denials are
unnecessary because the CLI enforces that reduced built-in catalog. Check the actual CLI init
catalog in the run evidence. This matters: a live free-model test closed its
disposable tab despite a prompt forbidding closure. Restricting a rename task's
tools excludes that operation. This is a tool boundary, not a filesystem sandbox;
an allowed Bash or broad native UI tool can still have many effects.

- `observe`: application/window discovery, Spaces/Dock listings, AX, screenshots,
  permissions, and `verify_state`. The MCP proxy also rejects focus changes and
  UI mutations in this profile.
- `desktop`: observation plus app launch/focus, clicks, text, keys, scrolling,
  pointer movement, drag, window/Space/Dock operations, and explicit-text paste
  into an exact window. Text clipboard get/set and graceful quit/relaunch target
  explicit task requests. This uses the user's shared desktop.
- `workspace`: Read, Edit, Write, Glob, Grep, and Bash. Set the working directory
  with `--workdir`.
- `browser`: task-owned Chrome tabs/groups, back/forward navigation, and snapshot,
  click/fill/scroll/select/check/submit
  on permitted pages. The user can explicitly transfer an existing tab to the
  task through the extension popup.
- `research`: public web search/fetch with bounded output and no desktop lock.
- `artifacts`: bounded reading and simple structured creation of PDF/DOCX/XLSX/PPTX,
  spreadsheet range reading, and PDF page images. Reads are restricted to the
  selected workdir and the run's artifact directory; new files go only to that
artifact directory without overwriting. No Bash or desktop lock is needed.
  See the [artifact schemas and limits](artifacts/README.md).
- `services`: bounded service diagnostics and reads through configured APIs/CLIs.
  GitHub and GitLab use existing host/account settings; other services require
  their own configuration. Adapter readiness does not establish account access.
- `services-write`: adds selected service writes; the task must authorize the exact
  destination and operation. It does not authorize sending messages by itself.
- `full`: desktop, browser, research, artifacts, workspace, and read-mode service
  tools together. Bash remains broad access. See [service setup](docs/SERVICES.md).

Built-in file/shell tools are available only in workspace/full. The runner uses
`--bare` unless native `Write`, `Glob`, or `Grep` is selected: Claude 2.1.267
omits these tools in bare mode even when explicitly requested. Runs selecting
any of them use standard mode with
user/project settings disabled, hooks and slash commands disabled, strict MCP
configuration, and explicit environment guards against automatic CLAUDE.md,
auto-memory, background tasks, and plugin MCP discovery. Inherited simple mode
and alternate provider selectors are removed by the local launcher. This does
not claim that every internal plugin-related code path is skipped. Workers read
relevant project instructions explicitly when the task requires them. The run
records `cli_mode`; see [model and launcher contracts](docs/MODELS.md). Peekaboo shell,
arbitrary browser evaluation, nested agent, AI analyze, binary clipboard transfer,
force-quit, and quit-all are not published by the desktop adapter. Clipboard
reads are task-specific and never part of diagnostics. See [native access](docs/NATIVE_ACCESS.md).

A tool profile **is not a macOS sandbox**: UI control can reach other applications,
and `--workdir` does not restrict Bash filesystem permissions. Follow the task's
scope. Shell commands that affect UI or the shared clipboard require `full` so
the desktop lock is held.

Example task without secrets:

```bash
bin/harness run --profile desktop --model omni --prompt 'Open Calculator, verify its window title, then stop. Make no other changes.' --timeout 180 --max-turns 8
```

## Chrome tabs, groups, and pages

The [browser module](browser/README.md) uses a local Manifest V3 extension and
Native Messaging host. It has its own connection, without borrowing Codex's
internal browser session or opening a remote debugging port.

```bash
bin/setup
browser/chrome-bridge install-host
browser/chrome-bridge info
```

For one-time user setup, open `chrome://extensions` in Chrome, enable Developer
mode, click **Load unpacked**, and select:
`~/victron/claude-harness/browser/extension`.
Verify the name **Claude Harness Browser** and extension ID
`opnbpgebbeleegjdoocpgefbiimmkago`. Open its icon and, if needed, click
**Reconnect local bridge**. The native host is installed only for the current user.

```bash
browser/chrome-bridge status
bin/doctor --profile browser
bin/harness run --profile browser --task-file tasks/browser-smoke.md --timeout 180 --max-turns 10
```

The extension is loaded on this Mac. A live Claude run has created two tabs,
grouped them, and changed the group's title and color; an independent Chrome
readback confirmed the result. See [validation evidence](docs/VALIDATION.md).
Live continuation with an exact three-tool subset also passed: a second Claude
run renamed the same owned group and preserved its original tab.
Live DOM fill, select, checkbox, form submission, click and scrolling have now
passed against a disposable local fixture. The server independently confirmed
the random challenge and all form values, with exactly one submission.
Chrome rejected back/forward in fresh inactive test tabs because no eligible
history entry was available; successful history navigation is not claimed.

After updating extension files, manually click **Reload** in Chrome's extensions
page. Version **1.1.0** publishes 17 tools; `doctor` rejects a connected older
version. Reload clears task ownership, so start a fresh task or explicitly adopt
the tabs you intend to continue.

New tabs are automatically placed in a named task group. Workers can change the
title, color, collapsed state, and membership of their own groups. Existing tabs
do not automatically belong to a new task. To transfer one, open that tab and the
extension popup, select the current task session, and click its adoption button.
To read or fill a page, click the extension on that tab (`activeTab`) or choose
**Allow page access on this site** for its origin. Persistent access to every
site is not granted by default. The harness does not bypass organizational
policies that disable extension sideloading.

DOM snapshots contain visible text and elements from the main frame. This
adapter does not support iframe or Shadow DOM content, file/password inputs,
or canvas interactions. Native screenshots are available through desktop tools
for an authorized GUI task; they must not be used to evade an explicit access
denial. The browser README documents the limitations in detail.

Chrome can skip history entries created without user activation. This also
affects extension-initiated `browser_navigate`; it is not limited to DOM clicks.
`NO_NAVIGABLE_HISTORY` is a reason to stop the history sequence, not repeat it or
override the browser's policy. Page access permission does not grant user
activation. The supported API's behavior is preserved.

## Results and cancellation

Each automated run writes `.runs/<run-id>/`: `command.json`, `system-prompt.md`, `task.md`,
`stdout.jsonl`, `stderr.log`, `status.json`, and `result.json`. This directory is
private to the current user. Selected skills are saved in `loaded-skills.md`;
artifact tools save new files under `artifacts/`. The artifact runtime uses this
Mac's bundled Python libraries and local Poppler; `bin/doctor --profile artifacts`
checks dependencies. It does not install missing libraries automatically.
Peekaboo screenshots use temporary paths reported
in tool results. Logs are neither published nor committed.

`status: completed` means the process finished with a final response. It does
**not verify the application's state**. `task_outcome` contains the worker's
outcome if a valid structured report exists; `unverified` means none was accepted.
Automated runs add one control tool, `mcp__reporting__report_result`, even with
`--only-tools`. It writes a strictly validated, single report tied to the current
run. A malformed final prose response cannot corrupt a valid saved report.
A failed process or invalid saved report never becomes a successful task.
Interactive sessions do not receive this single-use tool. Legacy final JSON is
accepted only when no saved report exists and is labelled accordingly.
Check observed facts and independent acceptance; see [result semantics](docs/RESULTS.md).

Ctrl-C/SIGTERM stops the run's process group, including its MCP children. Timeout
does the same automatically. Normal completion also cleans up surviving group
members before releasing locks. Workers must not detach services to escape this
lifecycle; persistent services need a separate explicit management task. The lock at
`~/.local/state/claude-harness/desktop.lock` prevents simultaneous GUI/browser
runs in this harness; file-only workspace runs may execute in parallel. The lock
does not block the user, Codex CUA, or unrelated automation. The orchestrator
must not operate the same desktop while Claude is using it. A Chrome API action
already dispatched may finish after cancellation; verify its state before retrying.

The orchestrator can inspect and stop a running worker without sending commands
into the user's iTerm session:

```bash
bin/harness list --limit 10
bin/harness stop RUN_ID --wait 10
```

Replace `RUN_ID` with a real ID from `list`. Cancellation requests are authenticated
to the owning controller; saved status PIDs are never signalled by `stop`. This
works for new runs; old records without a live controller cannot be stopped this
way. Cancellation records `cancelled` and worker exit code 130.

To continue a finished browser/full task with the same owned tabs:

```bash
bin/harness run --profile browser --continue-browser RUN_ID --context-from RUN_ID --task-file tasks/local-follow-up.md
```

`--continue-browser` preserves tab ownership, while `--context-from` adds bounded
historical task/report text. They start a fresh model session and produce a new
run directory. Context is labelled untrusted; previous permission or success
claims do not authorize new actions. A separate browser-session lock prevents
concurrent continuations even with a custom desktop lock. Browser restart or
extension reload can clear ownership; check actual tabs before acting.

## Public web research

```bash
bin/doctor --profile research
bin/harness run --profile research --task-file tasks/web-research.md --timeout 180 --max-turns 10
```

The `web` MCP exposes `web_search` and `web_fetch`. It makes bounded public HTTP(S)
requests, rejects private/local addresses and credentials in URLs, validates each
redirect, and returns explicit errors for challenges or provider failures. It
requires no extra API key. It cannot read logged-in pages or replace a dedicated
service connector. Source compatibility is checked with `web/web-mcp check`;
installed FCC files are never modified. See [web module](web/README.md).

The tested bare CLI exposed neither built-in WebFetch nor WebSearch even when
requested explicitly. A probe returned a confident success report without a
single tool call. The harness uses the real MCP tools and independently verifies
call evidence; it never treats that report as successful research.

## macOS permissions

macOS can attribute CLI access to its parent application. Control requires
**Privacy & Security → Accessibility**, including event synthesis; screenshots
require **Screen & System Audio Recording**. For `fcc-claude` launched from iTerm2,
permissions belong to **iTerm (`/Applications/iTerm.app`)**. The graphical Claude
application is a different process; its permission does not replace the terminal's.
Both iTerm switches are enabled on this Mac, and the user confirmed readiness by
running `doctor` inside iTerm. macOS may require an iTerm restart after Screen
Recording changes; save active terminal sessions first. Run `bin/doctor` from the
same terminal context that will launch tasks.

For runs launched from Codex, check its parent application's permissions.
The Peekaboo binary recorded in `.state/peekaboo.json` is also registered for
Accessibility, but its own switch alone may be insufficient. Touch ID/password
prompts require local user input. Start a new task after permission changes so
a new MCP process checks them. Do not modify TCC.db or disable macOS protections.

In the system app picker, Cmd-Shift-G accepts the full binary path:
`~/victron/claude-harness/.vendor/peekaboo-4.5.0/peekaboo-macos-arm64/peekaboo`.
Verify that path and obtain the required user confirmation before granting access.

The `.vendor` installation is a CLI, so no `Peekaboo.app` in `/Applications` is
expected. The official GUI Bridge is an optional background-host alternative;
it is not needed by the validated local setup.

Launch tasks through `bin/harness run ...` or `interactive`. A plain `fcc-claude`
invocation does not automatically receive the harness MCP configuration or its
isolated proxy. The runner supplies these settings and the explicit model.

## Free-model behavior

Use `bin/models health` to inspect recent local request evidence without calling
a model. FCC run receipts now distinguish transport completion from task
acceptance. [Routing observations and the optional gateway](docs/MODEL_ROUTING.md)
documents fixed `gateway:*` selectors, the isolated OmniRoute pilot and its
validation limits. It adds no default dependency or worker prompt content.

The default is a named model, chosen by task capability. `--model free` explicitly
opts into OpenRouter's variable free router. Availability and quality can change;
current catalog metadata does not guarantee successful inference. Run
`bin/models probe --model qwen --image` for a bounded synthetic protocol check.
On provider errors or HTTP 429, retain the result and retry a bounded task later;
do not loop indefinitely. Claude's `total_cost_usd` field is a client estimate,
not billing evidence. Zero catalog pricing is checked again by the proxy before
inference. No paid fallback is configured.

FCC normally strips inherited `ANTHROPIC_*` variables. The default local launcher
`bin/fcc-harness-client` reinstates only validated harness routing headers after
FCC constructs the environment. This adapter modifies its own process, never the
installed FCC package. A plain `fcc-claude` launch lacks that guarantee.

The installed FCC version serializes images inside MCP tool results as base64
text. Our proxy converts them into actual image URL parts in the request. This
fix exists only in the dedicated process. A changed FCC source fingerprint blocks
startup until compatibility is reviewed: `bin/fcc-vision-server check`.
Details and sources are in [RESEARCH.md](docs/RESEARCH.md).

Task text, AX/OCR observations, page text, and images are sent through OpenRouter
to the routed provider. Do not include tokens, passwords, or private authorization
URLs in prompts. Service adapters resolve explicitly configured credential references outside
model arguments. There is no general GUI secret-entry broker: the user enters
secrets in the application, then a subsequent run verifies the outcome. Capture only the
necessary target window.

## Workflows and checks

- [IGW settings](tasks/igw-settings.md): actual Inverter Desktop fields,
  preserving MQTT, Test connection, saving, and live telemetry.
- [iPhone installation](tasks/iphone-install.md): App Store, TestFlight, and
  signed apps; Mirroring cannot sign an arbitrary IPA.
- [Orchestration workflows](docs/WORKFLOWS.md).
- [Harness operation and maintenance](docs/MAINTENANCE.md).
- [Capabilities, recipes, and future adapters](docs/CAPABILITIES.md).
- [Chrome bridge setup](browser/README.md).
- [Model routing and health](docs/MODELS.md).
- [Context budget, measured overhead, and integration priorities](docs/CONTEXT_BUDGET.md).
- [Services and account readiness](docs/SERVICES.md).
- [Structured results and acceptance](docs/RESULTS.md).
- [Installed CLI compatibility](docs/CLI_COMPATIBILITY.md).
- [Repeatable acceptance fixtures](docs/SMOKE_TESTS.md).
- [Validation record](docs/VALIDATION.md).

```bash
bash scripts/test.sh -v
```

Converter tests require the installed FCC Python environment. Browser controller
tests also use Node.js; the Python transport tests use the standard library.
For a dedicated native input fixture, run `bin/demo-app build`, then
`bin/demo-app open`. Mock tests are not evidence of a working live GUI.
