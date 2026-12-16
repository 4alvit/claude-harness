# claude-harness

[English](README.md) · [Русский](README.ru.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md)

[Optional Browsentic browser profile: explicit installation, seven text tools and live-browser limits.](docs/BROWSENTIC.md)

[DeepSeek ideas and evidence diagnostics](docs/DEEPSEEK_ADOPTION.md) · [Optional dsh-pet companion](docs/DSH_PET.md) · [scrcpy Android mirror](docs/ANDROID_MIRRORING.md) · [Import a local GGUF and roll back](docs/LOCAL_MODELS.md).

![Workbench task form in perspective, with fictional workspaces and provider state.](docs/screenshots/workbench-hero.png)

Actual Workbench UI · synthetic demo state · [Flat screenshot](docs/screenshots/workbench-task.jpg) · [Capture recipe](docs/screenshots/README.md)

Run bounded Claude workers, coordinate them from your preferred CLI, and check
their results against retained evidence. The harness runs on your machine; it
adds task limits, selected tools, durable jobs, review workflows and an optional
browser Workbench around Claude Code.

Use **Claude Code alone** on macOS or Linux, or the **FCC backend** with explicitly
selected free cloud routes and an optional local model on Apple Silicon macOS.
Native Claude does not require FCC, OpenCode, agy or a gateway.

Optional [Kronos research profiles](docs/KRONOS.md) read saved scenarios through the existing SSH MCP service. New forecast generation is a separate explicit action; neither profile is enabled by default.

Optional [ARTEMIS Android tools](docs/ARTEMIS.md) add scoped device observation and interaction through `mobile-observe` and `mobile`. They require explicit installation and target configuration; default profiles and worker context stay unchanged.

Optional [Harness Device Agent](docs/DEVICE_AGENT.md) pairs Mac, Linux, Windows, Android and iOS companions with a four-letter code and exposes observe/control tools through the opt-in `device` and `device-observe` profiles, including background window control and its own overlay cursor where the platform allows it.

[Measure evidence output and compare native/FCC results](docs/EVIDENCE_EFFICIENCY.md).

[Compare agent strategies](docs/HARNESS_EXPERIMENTS.md): bounded native/FCC experiments with a fixed goal, retained baseline and explicit host selection.

[Run one goal as a captain loop](docs/CAPTAIN.md): a host CLI plans the steps, dispatches them itself and stops at `ready_for_review`; it does not accept or publish work.

[Public research](docs/PUBLIC_RESEARCH.md) adds a separate native/FCC profile for public web, GitHub and YouTube sources. [Read-only strategy feedback](docs/STRATEGY_FEEDBACK.md) compares one instruction change on held-out evidence tasks without creating worktrees.

[Temporary model offers](docs/TEMPORARY_MODEL_ROUTES.md): verify price and expiry, test the route and preserve the normal provider.

[Source beta previews and integrity checks](docs/RELEASES.md) describe what a preview includes and what still needs release qualification.

[Browser efficiency and action guards](docs/BROWSER_EFFICIENCY.md): compact observations, exact DOM identity, readiness and independent verification.

[Provider candidates](docs/PROVIDER_CANDIDATES.md): offline catalog, pinned source updates and qualification before model admission.

Optional [visual assets](docs/VISUAL_ASSETS.md) keep approved styling and check editable SVGs. [Higgsfield jobs](docs/HIGGSFIELD.md) use a separate, explicit credit-budget workflow; cloud generation is disabled by default.

Optional [project onboarding](docs/PROJECT_ONBOARDING.md) explains selected source and proposes one exercise. [Learning-inspired checks](docs/LEARNHARNESS_ADOPTION.md) cover architecture boundaries and retained context-usage freshness.

Use the optional [interface review workflow](docs/APP_INTERFACE_REVIEW.md) to improve working screens with consistent data, clear states and bounded browser checks.

## Start here

- **Want to see progress and bounded retries?** Use the [terminal console](docs/CONSOLE.md).
- **What is a Workbench task doing next?** Open its [task progress view](docs/WORKBENCH_TASK_FLOW.md) for observed stages, blockers and review actions.

- **Only Claude Code installed?** Follow the [native operator guide](docs/NATIVE_CLAUDE.md).
- **Installing FCC or updating this Mac?** Use [installation and upgrades](docs/INSTALLATION.md).
- **Want workers to maintain a repository?** Start with the [campaign guide and prompts](docs/REPOSITORY_MAINTENANCE.md).
- **Need a visual overview?** Open [architecture](docs/ARCHITECTURE.md) or the [wiki source](docs/wiki/Home.md).
- **Something failed?** Use [troubleshooting](docs/TROUBLESHOOTING.md) and the [documentation index](docs/INDEX.md).

The [changelog](CHANGELOG.md) records changes. [Validation](docs/VALIDATION.md)
records dated results and their limits; an old observation is not today's
provider availability or proof that another machine is ready.

## What it does

![Harness components and evidence flow](docs/assets/architecture.svg)

- **Coordinate workers:** five parent MCP tools expose on-demand discovery,
  durable submission, waiting, results and cancellation. Claude, Codex,
  OpenCode and agy can be parent clients; a native installation needs only Claude.
- **Keep tasks bounded:** choose exact tools, explicit skills, timeout and turn
  limits. Workers receive task context instead of the parent's whole conversation.
- **Review code:** coordinator edit mode creates separate Git worktrees. Durable
  workflows retain implementation, host checks, independent review and repair
  checkpoints. The parent controls acceptance and authorized publication.
- **Keep evidence:** retain inputs, tool calls, reports and provenance. Optional
  source contracts check exact quotations, complete reads and literal searches.
  A model's success report is not independent acceptance.
- **Add capabilities when needed:** repository work, desktop and browser control,
  research, documents, services, semantic queries and REA investigation each have
  their own tools, prerequisites and limits.

See [capabilities](docs/CAPABILITIES.md) and [recipes](docs/TASK_RECIPES.md).
Tool profiles are not an OS sandbox: Bash, native UI access and external services
still use the authorized host account.

## From a goal to a verified result

![A bounded task through independent checks, review and authorized delivery](docs/assets/agent-workflow.svg)

Start with one measurable repository change, give an implementer a limited
task, run host checks and ask a fresh worker to review the same candidate.
Repair findings before authorized push, CI on the accepted revision and merge.
The [worked delivery example](docs/DELIVERY_WALKTHROUGH.md) includes native/FCC
commands, review evidence and bounded next iterations.

![Initial JavaScript and separately loaded language catalogs](docs/assets/language-payloads.svg)

The five-language UI measurement on 15 October 2026 added **1.06% raw / 2.19%
gzip** to initial JavaScript; each non-English catalog loads separately.
**16 locale/static checks and 20 browser tests passed.** These figures measure
this implementation, not model quality or a coverage percentage.
[Measurement method](docs/UI_PERFORMANCE.md) · [validation and limits](docs/VALIDATION.md).

## Execution backends

**`claude-native`** runs the installed authenticated Claude CLI directly. The core
uses Python's standard library, Git and Claude Code; Python 3.13+ is required on
macOS and 3.11+ on Linux, including the checked `waitid` process primitives.
The default model is `sonnet`; usage follows the selected Claude account.
No free access or automatic offline fallback is implied. Workspace jobs need no
Node, browser or graphical desktop. [Full native guide](docs/NATIVE_CLAUDE.md).

**`fcc`** runs Claude through the harness-owned FCC proxy. The reviewed full
environment is Apple Silicon macOS, Python **3.14.10**, FCC **6.19.72** and Claude
Code **2.1.267**. Optional desktop tools use Peekaboo **4.5.0**. Source fingerprints,
not just version strings, are checked. Named cloud routes must pass current
free-price and capability checks. Inspect availability before a real task.
[FCC installation](docs/INSTALLATION.md) · [model policy](docs/MODELS.md).

Native `research`/`full` profiles are unavailable because their web adapter
currently depends on FCC. The separate optional [`research-public`](docs/PUBLIC_RESEARCH.md)
profile uses a pinned Agent-Reach adapter without FCC. macOS desktop automation is not Linux GUI support.
Other optional profiles retain their documented platform and package requirements.

## Native Claude quick start

Start with a working `claude --version` and authenticated `claude auth status --json`.
Use an unused directory and a supported Python interpreter. The private repository
requires your machine's authorized Git access.

```bash
git clone git@github.com:4alvit/claude-harness.git "$HOME/claude-harness"
cd "$HOME/claude-harness"
python3 -m venv .venv
. .venv/bin/activate
python3 bin/setup --backend claude-native --auth subscription --profile workspace
python3 bin/doctor --profile workspace
python3 bin/harness run --profile workspace --model sonnet \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly, identify the file, and state that you did not test installation.'
```

Remove `--dry-run` to make the real model request. Compare the quote with its
source and inspect the returned run record. `doctor` checks prerequisites;
neither `doctor` nor a dry run establishes successful inference.
Setup records the backend for later calls. In a new terminal, activate the same
virtual environment again. [Authentication and Linux details](docs/NATIVE_CLAUDE.md).

## FCC quick start

These commands assume the reviewed FCC/Claude dependencies and credentials are
already provisioned. `setup` alone does not install them; a fresh machine must
follow the [full installation recipe](docs/INSTALLATION.md).

```bash
cd "$HOME/victron/claude-harness"
bin/setup
bin/proxy start
bin/models list
bin/doctor --profile workspace --model north
bin/harness run --profile workspace --model north \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly, identify the file, and state that you did not test installation.'
```

Remove `--dry-run` after checking the selected route. The ordinary proxy binds
to `127.0.0.1:18082`; it is separate from other FCC installations. Use
`bin/proxy status` and `bin/proxy stop` to manage the harness-owned process.
No saved paid fallback is enabled. A plain `fcc-claude` invocation does not
automatically get the harness tool configuration or routing guarantees.
For each eligible FCC chat request, Harness may try up to three other exact
zero-priced `:free` model routes after a confirmed pre-response failure. See
`automatic_free_catalog` in `bin/models list` and inspect attempts with
`bin/models health --run-id RUN_ID`. This does not replay the task or tool call.
For independent audits, `--model auto-free` explicitly round-robins one
currently eligible exact-free OpenRouter model per run; North remains the
default, and each route stays pinned except for bounded pre-response failover.
The free catalog does not prove provider quality or privacy. See
[`docs/MODELS.md`](docs/MODELS.md#distribute-independent-runs-across-the-eligible-pool)
before sending project data to unverified routes.

## Let Claude coordinate Claude workers

From the configured native checkout and active virtual environment, choose an
existing directory containing your projects. This creates a new configuration
file; reuse it for later sessions rather than overwriting it.

```bash
native_projects="$HOME/projects"
native_parent_config="$PWD/.state/native-parent.mcp.json"
test -d "$native_projects"
python3 bin/coordinator-config --client claude \
  --backend claude-native --auth subscription \
  --allow-root "$native_projects" --max-running 2 \
  --state-dir "$PWD/.state/coordinator-native" --output "$native_parent_config"
cd "$native_projects"
claude --strict-mcp-config --mcp-config "$native_parent_config"
```

Ask the parent to inspect `harness_capabilities`, submit a small read-only task,
retain its job ID, wait, and check `harness_result` against the source.
The name `fcc-harness` is retained even in native mode. Each worker is a separate
Claude CLI process on the same machine. Workers do not inherit the coordinator
tool or recursively schedule other workers.

[Native examples](docs/NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions)
and the [coordinator guide](docs/COORDINATOR.md) include exact MCP payloads, other
parent formats, idempotency and recovery. Direct `run` uses its workdir; automatic
isolated edit worktrees belong to coordinator edit mode.

## Select tools and control context

Discover tools with `bin/harness profiles` and `bin/harness skills`. Use
`--only-tools` for an exact subset, and `--skill NAME` only when its workflow is
needed. Automated tasks also receive one structured reporting tool.

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

This example is native; use a reviewed FCC model such as `north` in an FCC
installation. Replace the workdir with a real authorized path.
Native initial instructions have a 64 KiB UTF-8 limit, not a full-request token
guarantee. FCC additionally applies its documented request admission policy.
Detailed manuals, translations and unused skills do not enter every worker's
startup context. [Recipes](docs/TASK_RECIPES.md) · [context policy](docs/CONTEXT_BUDGET.md).

## Workbench and languages

[Harness Workbench](docs/WORKBENCH.md) is an optional local browser interface for
project workspaces, persistent tmux terminals, jobs, reviewed plans and results.
Native installations expose Claude routes; FCC installations can configure the
additional supported clients. Ordinary host worktrees share the host account;
optional [Lima environments](docs/WORKBENCH_VM.md) are a separate capability.

English is the canonical technical documentation language. The Workbench and
maintained entry guides support English, Russian, German, Spanish and French.
Use the language links at the top or the [localized operator guides](docs/INDEX.md#start-here-diagrams-and-languages)
for installation and daily use. See [internationalization](docs/INTERNATIONALIZATION.md)
for Workbench language support, translation scope and contribution checks.
CLI/API names, evidence and commands keep their original meaning in every locale.

## Optional models and integrations

[Six on-demand REA workflows](docs/REA_PROMPTS.md).

- [Offline local model](docs/LOCAL_MODELS.md): pinned Apple Silicon Ollama and
  model installation, `install`/`start`/`stop`/`uninstall`, Metal checks and explicit
  FCC `--model local` selection. Nothing starts merely by reading this guide.
- [Routing and OmniRoute pilot](docs/MODEL_ROUTING.md): bounded request health,
  requested versus gateway-reported model identity, explicit `gateway:*` routes
  and an isolated experimental gateway. It is not a default dependency or a
  substitute for independent task acceptance.
- [UnoRouter synthetic pilot](docs/UNOROUTER_PILOT.md): optional, fixed-model and
  fixed-group probes with zero-price checks and no automatic retries. It sends
  only built-in synthetic fixtures; no Cline installation or default-route change.
- [Chrome bridge](browser/README.md), [headless browser](docs/HEADLESS_BROWSER.md)
  and [native desktop access](docs/NATIVE_ACCESS.md): distinct permission and
  ownership models, with capability-specific platform support.
- [Artifacts](artifacts/README.md), [Office delivery](docs/OFFICE_DELIVERY.md),
  [presentations](docs/NATIVE_PRESENTATIONS.md) and [diagrams](docs/DIAGRAM_LAYOUTS.md):
  structured creation, rendering and evidence with explicit output scopes.
- [Static REA](docs/REVERSE_ENGINEERING.md), [on-demand extended REA](docs/REA_EXTENDED.md)
  and [semantic queries](docs/SEMANTIC.md): optional investigation tools with
  separately installed engines and deliberately selected skills.
- [AceStream protocol study](docs/ACESTREAM_PROTOCOL_STUDY.md): opt-in Ghidra static-analysis and offline-capture workflow, restricted operations, evidence handoff and Freebuff's manual-only boundary.
- [Human-mediated Freebuff handoff](docs/FREEBUFF_HANDOFF.md): copy a bounded prompt, notify the operator, wait for a marked local report, and review it read-only.
- [Services](docs/SERVICES.md) and [Git hosts](docs/GIT_HOSTS.md): configured account
  access; writes and messages require the task's explicit authorization.

For the optional gateway build from your own terminal:

```bash
bash scripts/install-gateway-direct.sh
```

The wrapper uses DIRECT npm access without changing global proxy settings and
records private logs. It builds the pinned source and runs synthetic checks;
it does not import credentials or enable a persistent gateway. Follow
[the complete pilot procedure](docs/MODEL_ROUTING.md#run-installation-from-your-own-terminal)
before a live experiment. Native and ordinary FCC use remain independent.

## Results are evidence, not automatic acceptance

Each automated run retains private records under `.runs/<run-id>/`, including
the selected command, task, instructions, tool transcript, status and result.
Selected skills and created artifacts are retained when used. Coordinator job
IDs and direct-runner run IDs are different identifiers.

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Replace `RUN_ID` with a returned run ID. Cancellation stops owned processes; it
does not undo actions already completed. A timeout after a remote action can
leave its outcome uncertain: inspect evidence before retrying.

Process completion, a valid model report, transport completion and independent
acceptance are separate facts. Review source claims, actual tool calls and host
check receipts. See [result semantics](docs/RESULTS.md),
[evidence contracts](docs/EVIDENCE_TASK_CONTRACTS.md) and the
[post-upgrade acceptance example](docs/examples/post-upgrade/README.md).

## Operate and upgrade

An approved Git commit, an updated checkout and a running process are separate
states. Before replacing a live installation, drain work, disconnect **every**
parent sharing the pool, stop the relevant owned services and retain the
documented backup. After updating, run setup, rebuild the optional Workbench
when needed, restart services and verify runtime identity from each real parent.
Native-only installations do not need an FCC proxy.

Use the [complete upgrade procedure](docs/INSTALLATION.md#upgrade-an-existing-installation)
or [native upgrade procedure](docs/NATIVE_CLAUDE.md#update-or-move-a-native-installation).
Do not infer a current chat's MCP recovery from a different client passing a test.
If a connection remains stale, follow [client reconnection](docs/INSTALLATION.md#reconnect-the-parent-mcp-client).
Keep private `.state`, `.runs`, generated configuration and credentials out of Git.

## Develop and verify

Read [maintenance](docs/MAINTENANCE.md) and [development/publishing](docs/DEVELOPMENT.md)
before changing source. Use a feature branch and independent review; preserve
unrelated local work. Relevant checks include:

```bash
bash scripts/test-native.sh -v  # supported plain Python; no FCC package required
bash scripts/test.sh -v         # full pinned test environment
git diff --check
```

The [repository guide](docs/REPOSITORY.md) explains dependencies and test scopes.
Workbench has its own build/browser checks. Mock tests, skipped integrations
and successful CI do not establish live provider, desktop or account readiness.
Signed commits, verified CI and authorized merge are followed by a separate
installation step; pushing does not update a running harness.

## Documentation map

- [Complete index](docs/INDEX.md) · [architecture](docs/ARCHITECTURE.md) · [wiki source](docs/wiki/Home.md)
- [Native installation](docs/NATIVE_CLAUDE.md) · [FCC installation](docs/INSTALLATION.md) · [troubleshooting](docs/TROUBLESHOOTING.md)
- [Localized installation and operation](docs/INDEX.md#start-here-diagrams-and-languages) · [translation policy](docs/INTERNATIONALIZATION.md)
- [Coordinator API](docs/COORDINATOR_API.md) · [code workflows](docs/CODE_WORKFLOWS.md) · [maintenance campaigns](docs/REPOSITORY_MAINTENANCE.md)
- [Pull-request repair service](docs/PR_REPAIR.md): persistent CI observation, isolated repair workers, revision-bound publication and Kubernetes recovery. Deployment templates start disabled and require runtime qualification.
- [Examples](docs/TASK_RECIPES.md) · [validation record](docs/VALIDATION.md) · [changelog](CHANGELOG.md)
- [24 October upstream review](docs/UPSTREAM_REVIEW_2026_10_24.md): daily/weekly discovery and focused input/reporting improvements.

The source repository is [4alvit/claude-harness](https://github.com/4alvit/claude-harness).
Local evidence paths referenced by validation reports are historical private
artifacts, not files omitted from a normal clone.

## CI runner selection

See [RUNNERS.md](RUNNERS.md) for GitHub-hosted / ephemeral self-hosted switching, smoke verification and legacy runner retirement.

- [Recurring tasks, model fallback and Telegram delivery](docs/RECURRING_TASKS.md)
- [Bounded source audits and independent second review](docs/SOURCE_AUDITS.md)

### Documentation-only CI

Pull requests and pushes use the shared complete-diff classifier before starting
native, fixture or browser matrices. The lightweight job still runs the real
documentation and language-entry validator. Ordinary documentation may skip
those matrices only when classification and documentation checks both pass.
The executable JSON examples in `docs/PROJECT_ONBOARDING.md`, source fixtures,
hidden paths, file-mode changes and uncertain history keep full validation. Scheduled and manual runs also remain full; browser qualification
requires actual target coverage receipts. The classifier reuses the existing locally vendored Toolkit workflow at
`028cbd550296562c1d3ff94aba9d435d984b0849`; its source lock remains authoritative.

## License

Project-authored material is licensed under the [MIT License](LICENSE).
See [third-party licenses](THIRD_PARTY_LICENSES.md) for separately licensed
bundled material and notices that must be preserved.
