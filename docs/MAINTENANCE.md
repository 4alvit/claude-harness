# Harness operation and maintenance

Read this guide only when launching/managing harness runs or changing the harness itself.
Delegated workers receive the compact `WORKER_CONTRACT.md` contract plus trusted
capability files selected by `lib/worker_instructions.py`; they do not need this
guide for ordinary app, browser, research, artifact or workspace tasks. Keep all
canonical technical documentation, comments and docstrings in English. Maintain
localized entry points under the [translation policy](INTERNATIONALIZATION.md);
preserve exact source identifiers and historical evidence in every language.

Use the [documentation index](INDEX.md) to find component references.
[Installation](INSTALLATION.md) covers fresh setup, client environments,
upgrades and backups; [troubleshooting](TROUBLESHOOTING.md) covers failure
recovery; [development and publishing](DEVELOPMENT.md) covers checks, signed
commits and push. Record operational changes in the [changelog](../CHANGELOG.md).

## Backend-specific operation

The optional FCC [local model](LOCAL_MODELS.md) uses `--model local` and a
separate `bin/proxy start --local-only` controller. Keep its runtime/model
installation explicit; ordinary setup and native operation must never pull
weights. Native arm64 file checks, live Metal placement and independently
accepted task results are separate checks.

The [native Claude backend](NATIVE_CLAUDE.md) needs no FCC/OpenCode/agy service.
Use `python3 bin/doctor --profile workspace`; never start `bin/proxy` to repair
native authentication. Existing FCC recipes below still need their dedicated
proxy and reviewed model registry. Every backend preserves exact tools, run
artifacts and independent acceptance. Changing source still requires draining
and reconnecting parent MCP processes; changing backend/auth requires a separate
coordinator pool. Run operator commands from the actual installation directory.

## How to operate this project

Run commands from `~/victron/claude-harness`, or use absolute paths.
Use `git worktree list` to distinguish the installation from current development worktrees. Check
`pwd -P` and `git log -1 --oneline` before an upgrade. A merged commit, a changed
checkout and a refreshed process are separate facts; the
[upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation) covers all three.

After moving a checkout, run `bin/setup` to regenerate the ignored `mcp*.json`
files and the local Peekaboo path record. These contain absolute installation
paths and are not portable repository configuration. Private `.runs/`, `.state/`,
`runs/`, downloaded `.vendor/` tools, local task files, and generated artifacts
stay outside version control. If an existing Chrome native-host launcher still
refers to the old directory, preserve that path until the launcher is reinstalled
from the new checkout and the bridge reconnects. The native-host identifier
`com.victron.claude_harness` is stable and does not change with the directory name.
Regeneration does not migrate coordinator policy or historical evidence: an
existing pool records absolute checkout and interpreter paths. Follow the
[relocation procedure](INSTALLATION.md#backups-relocation-and-rollback) before
moving an installation with durable jobs or worktrees.

1. Check the environment with `bin/proxy status` and
   `bin/doctor --profile <profile> --model <reviewed-alias>`. Start the dedicated proxy with
   `bin/proxy start` if needed. Setup and native-host installation are one-time
   operations; do not reinstall or reset permissions on every task.
2. Choose a profile for the task. Use `workspace` for file/code work,
   `browser` for Chrome tabs/pages, `desktop` for native GUI or iPhone Mirroring,
   `research` for public web search/fetch, `evidence` for bounded local text search,
   `artifacts` for scoped office/PDF work,
   `services` for configured service reads, `services-write` for explicitly
   authorized service mutations, and `full` when a task spans capabilities. Use `observe` for native
   read-only inspection. `bin/harness profiles` prints exact allowed tool names.
3. Prepare a task file containing the exact target, real inputs, allowed changes,
   and observable acceptance criteria. Fill every required template placeholder.
   Never put credentials in the task. Then run:
   `bin/harness run --profile <profile> --workdir <directory> --task-file <file> --timeout 600 --max-turns 20`.
   A relative task-file path is resolved from the caller's directory, not workdir.
   For bounded automation, add `--only-tools <comma-separated-exact-names>` with
   the smallest subset needed for that task. Use names from `bin/harness profiles`,
   such as `mcp__chrome__browser_status,mcp__chrome__browser_tabs,mcp__chrome__browser_group_update`.
   Omitted MCP tools are explicitly denied by the CLI; native tools are removed
   from its built-in catalog with `--tools`. Extra native denials are unnecessary;
   keep metadata clear about catalog omissions versus explicit MCP denials. Prompts alone do not enforce an action subset.
   For a host workflow, `run --deadline <positive-Unix-timestamp>` also bounds
   preflight and worker launch against its persisted absolute deadline; it cannot
   extend `--timeout`. See [code workflows](CODE_WORKFLOWS.md) for durable stages.
   Use `bin/harness skills` to discover maintained local workflows; select a
   relevant pack with repeatable `--skill <name>`. Skill instructions are user
   context, preserve the current task's scope, and cannot grant additional tools.
4. For a person working directly in iTerm2, use
   `bin/harness interactive --profile full --model omni --workdir ~/victron/inverter-desktop`.
   The runner passes the explicit model and holds the appropriate lock. A plain
   `fcc-claude` invocation does not reproduce this configuration.
5. Inspect `.runs/<run-id>/result.json`, the tool evidence, and the application's
   actual state. A completed process or a confident worker report is insufficient.
   Preserve evidence and report any remaining blockers precisely.
6. Use `bin/harness list --limit 10` to find recent runs. To continue owned Chrome
   tabs, pass `--continue-browser <finished-run-id>`. For an automated follow-up,
   optionally add `--context-from <finished-run-id>` to include bounded historical
   task/report context. This starts a fresh Claude session. Use
   `bin/harness stop <run-id>` for cooperative cancellation; inspect any partially
   completed action before retrying.

These launch commands are for the orchestrator or an interactive user. A delegated
worker must not recursively launch another worker unless expressly requested.

For durable delegation from Codex, OpenCode, agy or Claude CLI, use the separate
[shared MCP coordinator](COORDINATOR.md). Keep its server in the parent's client
configuration, never in generated worker MCP profiles. `bin/coordinator-config`
prints the correct client format. Shared clients must use identical startup
roots, state directory, pool limits and runner Python executable. A lost dispatch is uncertain, not a
reason to replay mutations. Inspect result evidence before independent acceptance.

The proxy now enforces model-aware admission on initial and continued requests.
Before an upgrade, finish active runs and disconnect parents as described below;
stop the proxy before changing source, then restart it after setup.
`doctor` and runner preflight require `context_admission_policy: 1`. Budget
rejections need a narrower task/tool selection or bounded handoff; do not bypass
the policy, change routes silently or count UTF-8 bytes as exact model tokens.

Before upgrading source, drain work and verify that **all** parent stdio servers
sharing the pool have stopped, including idle clients that still reconcile jobs.
One fresh connection does not replace the others; a maintenance window is
required. Follow the [disconnection checks](INSTALLATION.md#step-2-disconnect-stop-and-back-up),
then refresh every parent MCP connection after upgrading its server. On the verified
desktop app, switch the existing `fcc-harness` entry off and on. Keep its pool
and interpreter policy. Confirm discovery from the same chat, then follow the
[post-upgrade acceptance walkthrough](examples/post-upgrade/README.md). A healthy
proxy or a successful standalone MCP test does not prove that chat reconnected.
If old/new task construction produces an evidence mismatch, inspect and reconcile
the same retained job; do not replay it. See
[mixed-version troubleshooting](TROUBLESHOOTING.md#after-an-upgrade-old-and-new-coordinators-share-a-pool).

## How to change the harness

- Read the relevant source and existing tests before editing. Use `rg` to locate
  behavior. Keep changes within the requested scope and preserve unrelated work.
- Keep explicit native-tool availability checks for the installed CLI. In
  Claude 2.1.267, bare mode suppresses Write/Glob/Grep; sessions selecting these
  tools use standard
  mode with explicit isolation guards. Validate actual CLI catalogs against a
  synthetic loopback provider after launcher changes; fake runner fixtures alone
  cannot establish native-tool behavior.
- Keep the explicit model argument, bounded timeout/turns, per-run artifacts,
  exact MCP allowlists, and desktop lock intact. Never add a broad tool wildcard
  or silently enable a paid fallback as a troubleshooting shortcut.
- Runner/profile changes belong in `bin/harness`; generated MCP configuration
  changes also belong in `bin/setup`. Native tool filtering is implemented in
  `bin/desktop_policy.py` and transported by `bin/desktop-mcp`.
- Shared worker rules belong in `WORKER_CONTRACT.md`; capability rules belong in
  `instructions/*.md`, with explicit mappings in `lib/worker_instructions.py`.
  Keep shared scope, secrets and completion semantics available without skills.
  Preserve all capability guards for `full` with Bash. Unknown capabilities and
  missing/invalid required files must fail before worker launch; never replace
  missing safety instructions with a silent fallback. Record the exact assembled
  prompt and source hashes, and verify mapping, failures, and actual CLI requests
  after changes. A 64 KiB instruction-file limit is not a model token budget.
- Chrome changes belong in `browser/bridge.py` and `browser/extension/`.
  Preserve tab ownership, per-site permissions, stale-snapshot checks, cancellation
  checks, private Unix transport, and the fixed extension ID. An extension code
  change requires a user reload before claiming live verification.
- FCC compatibility changes belong in `lib/fcc_vision.py`,
  `lib/fcc_vision_server.py`, and their tests. Do not patch installed FCC packages
  or replace the pinned Peekaboo binary in place. Review version/fingerprint
  changes explicitly and update the installer and evidence together.
- Model policy belongs in `lib/model_policy.py`; the process-local FCC launcher
  adapter preserves validated per-run routing headers. Keep exact-zero catalog
  validation, bounded request-level retries across exact free models, no paid
  fallback, no task/tool replay, and concurrent route isolation.
- Service adapters belong in `integrations/`, shared profiles in
  `lib/service_profiles.py`, and diagnostics in `bin/services`. Preserve explicit
  host/account/target constraints and separate read/write catalogs.
- Structured reports belong in `reporting/` and `lib/run_reports.py`. Preserve
  run identity, strict schema, exclusive writes, and separation of self-report
  from independent acceptance. A report must never override a process failure.
- Coordinator jobs belong in `lib/coordinator_jobs.py`, the stdio protocol in
  `lib/coordinator_mcp.py`, and context admission in `lib/context_budget.py`.
  Preserve transactional idempotency, unique preassigned run IDs, no replay after
  uncertain dispatch, shared desktop ownership and independently checked result
  semantics. Verified memory is an explicit host attestation/retrieval API in
  `lib/verified_memory.py`; never turn worker reports into accepted receipts.
  Finite outer schedules belong in `lib/coordinator_campaigns.py` and
  `bin/coordinator-campaign`; preserve reservations, fixed deadlines, explicit
  review and cancellation propagation without replaying uncertain workflows.
  Workbench comparisons belong in `workbench/comparisons.py`; origin deliveries
  belong in the jobs transaction. Votes and seen records must remain separate
  from acceptance, and optional panels must not enlarge every worker's context.
- Public web tools belong in `web/`. Preserve public-address checks, DNS pinning,
  redirect validation, bounded responses, source fingerprints, and explicit
  provider failure reporting. Do not add saved cookies, credentials, or paid
  fallbacks. `research` is public network access, not local app/network access.
- Office tools belong in `artifacts/`. Preserve bounded input parsing, workdir
  read scopes, exclusive per-run outputs, and the distinction between formulas
  and cached spreadsheet values. Do not execute macros or recalculate formulas
  implicitly. PDF images are visual evidence; text extraction alone is not.
- Reusable instructions belong in `skills/<name>/SKILL.md`; loading belongs in
  `lib/skills.py`. Keep instructions in user context, record the loaded
  context and source hashes, and preserve the profile and tool subset. See `docs/SKILLS.md`.
- Semantic read tools belong in `semantic/semantic_mcp.py`; preserve immutable scoped snapshots, disabled repository hooks, source fingerprints and bounded pagination. Never expose arbitrary Serena calls, project activation or editing through this adapter.
- Headless browser tools belong in `headless/`; preserve task ownership, exact origin enforcement across redirects, pinned local runtimes, upload path guards and cancellation. Do not attach personal profiles or expose arbitrary evaluation.
- Exact tool modality/server/mode metadata belongs in `lib/tool_capabilities.py`; recipes belong in `lib/task_recipes.py`. Skills are pinned in durable job requests before dispatch and cannot enlarge permissions.
- Recovery belongs in `lib/report_recovery.py` and fact contracts in `lib/delivery_acceptance.py`. Original run evidence stays immutable; report-only recovery must never repeat task actions. Review coverage belongs in `lib/review_coverage.py`; coverage claims are structural checks, not proof of review quality.
  Bounded completion of a failed read-only review belongs in `lib/report_completion.py`,
  scheduled by `lib/harness_retry.py`. Preserve its original-source citations,
  authenticated report, zero-task-tool scope and shared time/dispatch reservation.
  Its `reported` controller state retains the original failure and is not acceptance.
- Update affected English documentation and task templates when behavior changes.
  Keep `.runs`, `.state`, `.vendor`, logs, screenshots, and credentials out of
  published source. Historical run evidence is not a translation target.
- Run meaningful checks for the change. Use the installed FCC Python for the
  full suite:
  `~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_*.py'`.
  Browser controller tests need Node.js. A documentation-only change needs link,
  language, command, and factual consistency checks rather than a new GUI run.
- Test GUI/browser changes only against an explicitly scoped fixture or task.
  Readiness checks and mocks are not live acceptance. Record what was actually
  exercised in `docs/VALIDATION.md`; distinguish verified behavior from plans.
