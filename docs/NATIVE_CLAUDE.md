# Claude-native: installation and operator guide

This is the standalone guide for **one Claude Code CLI parent orchestrating
other Claude Code CLI sessions on the same machine**. macOS is the primary
local setup; the native workspace core also supports Linux. Claude Code is the
only required AI client. Follow the core setup before adding optional tools.
Commands and examples are maintained in English and describe the native backend
as of 19 October 2026. Existing installations on other machines are unaffected.

For ongoing GitHub/GitLab maintenance, use the separate
[campaign guide and prompt pack](REPOSITORY_MAINTENANCE.md): agents, independent
review, strict coverage gates, CI repair, verified merge and 2/5/300/continuous
operator variants, with explicit limits on what a prompt can automate.

The optional [finite campaign CLI](CAMPAIGNS.md) now persists attempt/job
limits and interval scheduling around those bounded workflows. It uses the
same native pool and standard-library Python. The parent still reviews each
iteration and performs authorized publication; no extra AI client is required.

- [Requirements and architecture](#requirements-and-architecture)
- [The same setup on Linux](#the-same-setup-on-linux)
- [Fresh installation](#fresh-installation)
- [Authentication and models](#authentication-and-model-selection)
- [First task and context limits](#direct-task-and-minimal-context)
- [Claude coordinating Claude workers](#let-claude-coordinate-other-claude-sessions)
- [Research and learning workflows](#research-and-learning-with-small-contexts)
- [Report-only recovery](#recover-only-a-report)
- [Optional tools and Workbench](#optional-tools-and-workbench)
- [Troubleshooting](#troubleshooting-and-upgrades)
- [Updating or moving the installation](#update-or-move-a-native-installation)
- [Development checks and publishing](#development-checks-and-publishing)

## Requirements and architecture

The optional [local model installation](LOCAL_MODELS.md) is a separate **FCC**
route. This native backend continues to run authenticated Claude models and
does not silently fall back to Ollama when internet access fails. Do not install
FCC or Ollama merely to run the native examples below.

`claude-native` runs the installed `claude` executable directly. It does not
install, import or contact Free Claude Code (FCC), OpenRouter, OpenCode or agy.
Claude can both coordinate tasks through the existing harness MCP server and
execute the delegated tasks. The coordinator is not exposed to its workers.

The core requires **Python 3.13+ on macOS or Python 3.11+ on Linux**, Git and a
working Claude Code CLI. Python's standard library is sufficient for the core. Native Windows
is not supported by the POSIX process/lock implementation. Optional tools have
their own dependencies; a workspace-only installation needs no Node, browser,
Peekaboo, office software or Workbench. Claude CLI compatibility is checked by
`doctor`; the locally exercised CLI version is recorded in [VALIDATION.md](VALIDATION.md).
The Python build must expose `os.waitid`, `P_PID`, `WEXITED`, `WNOHANG` and
`WNOWAIT` for safe child-process cleanup. Setup and doctor check these features;
Python 3.14.10 is the locally tested macOS interpreter. Python added macOS
`waitid` support in [version 3.13](https://docs.python.org/3.13/library/os.html#os.waitid).

The primary entry point is the parent Claude CLI. A direct terminal command
can also use the same runner for a single task:

```mermaid
flowchart LR
  subgraph host[Same macOS or Linux machine]
    parent[Parent Claude CLI] -->|stdio MCP| coordinator[Harness coordinator]
    terminal[Optional direct command] --> runner[Harness runner]
    coordinator --> runner
    runner --> implementer[Claude CLI implementer]
    runner --> reviewer[Claude CLI reviewer]
  end
  implementer --> anthropic[Anthropic]
  reviewer --> anthropic
  parent --> anthropic
```

The coordinator records jobs and selects tools, budgets and isolated edit
worktrees. Each worker receives its own task, selected instructions and reporting
tool. It does not inherit the parent's entire conversation or coordinator tools.
The parent reviews results against source files and actual check results.
These are separate local processes using the same installed Claude executable
and the same OS user's authorized account, with fresh task contexts. The parent
owns delegation and acceptance; workers do not recursively coordinate other
workers. There is no required Codex parent, separate agent server or remote
worker fleet. Model inference still uses the configured network service.

The target machine needs its own authorized Git access and Claude authentication.
The native backend does not provide free model access: usage remains subject to
the selected account and model's terms and limits. Turn, timeout and concurrency
bounds are execution limits, not a spending cap or quota guarantee.

## The same setup on Linux

Use the same fresh-installation and Claude-parent commands below on Linux;
select Python 3.11+ with the required process primitives and a working native
Claude CLI. Install Bash, Git, Python's venv support and the target project's
build/test dependencies through the distribution's normal package manager.
The [official Claude Code setup guide](https://code.claude.com/docs/en/setup#system-requirements)
lists its supported distributions and additional platform dependencies.

The workspace workflow needs no graphical desktop: the parent, stdio MCP
coordinator, local worktrees, checks and child Claude processes run on that
Linux host. A terminal reached over SSH can host the parent, but SSH is not a
distributed worker protocol. Preserve the terminal/process lifecycle when
disconnecting and follow the normal job/uncertainty recovery procedure.

The native-core CI jobs select Python 3.11 and 3.14.10 on the approved private
Linux runner pool, with a fresh virtual environment per job and no FCC or other
provider packages. They check that FCC cannot be imported and exercise
installation, runner/coordinator, recovery and policy fixtures. The
[private CI runner contract](DEVELOPMENT.md#private-ci-runner-contract) requires
verified k3s placement, excludes `syn`, and provides no GitHub-hosted fallback.
Configured labels do not establish that a runner has been registered or that
these jobs have passed there. CI does not install the proprietary Claude CLI
or make real authenticated model calls; run the documented smoke/delegation
check on the actual Linux machine before treating it as ready.

Desktop automation is a separate capability: `observe` and `desktop` require
the reviewed Apple Silicon macOS Peekaboo build and do not become Linux GUI
automation. The current Chrome native-host installer also defaults to a macOS
registration path; do not assume the interactive `browser` setup is portable.
The separate [headless browser](HEADLESS_BROWSER.md) documents Linux runtime
dependencies. Other optional profiles retain their own prerequisites. macOS
launchd helpers are not Linux services. The core needs neither those helpers
nor Workbench, FCC, OpenCode or agy.

## Fresh installation

Use an unused directory on the target machine. Do not copy generated absolute
paths, another machine's `.state`/`.runs`, or credentials. The private repository
requires the machine's own authorized Git access.

First check the prerequisites in the terminal that will run the harness:

```bash
python3 --version
git --version
claude --version
claude auth status --json
```

Use a supported Python interpreter; creating a virtual environment with an old
interpreter does not upgrade it. If Claude CLI is absent, follow Anthropic's
[native installation instructions](https://code.claude.com/docs/en/setup#install-claude-code),
then open a new terminal and repeat `claude --version`. The native installer is
an option that does not require npm. If authentication is absent, run
`claude auth login` and complete the login yourself. An existing direct Claude
account login can be reused by the same OS user. The ordinary auth-status
command can also reflect routing supplied by personal settings; it is not a
substitute for the isolated native doctor check below.

Clone and configure the minimal workspace installation:

```bash
git clone git@github.com:4alvit/claude-harness.git "$HOME/claude-harness"
cd "$HOME/claude-harness"
python3 -m venv .venv
. .venv/bin/activate
python3 bin/setup --backend claude-native --auth subscription --profile workspace
python3 bin/doctor --backend claude-native --auth subscription --profile workspace
```

The remaining core examples assume this checkout is the current directory and
this virtual environment is active. In a new terminal, run
`cd "$HOME/claude-harness"` and `. .venv/bin/activate` again, or invoke
`/absolute/path/to/claude-harness/.venv/bin/python` explicitly.

Setup records `{"schema_version":1,"backend":"claude-native","auth":"subscription"}`
in the private `.state/installation.json` and creates `mcp.workspace.json`.
It does not install a model service, start a proxy or alter the Claude account.
Subsequent runner/doctor calls use this backend automatically. Explicit host
flags override installation defaults; they are never worker-controlled MCP
parameters. A present malformed installation record fails instead of silently
falling back to FCC.

Use that same interpreter for coordinator configuration and runtime. A virtual
environment is recommended for a stable path; the core needs no pip packages
and can also use a supported system interpreter directly. There is no need to
install `requirements-test.txt` on a native production machine: that file
includes FCC and dependencies for the full development test matrix.

Confirm that setup reports `claude-native` and that the workspace doctor exits
successfully. Doctor checks readiness, executable compatibility and local
authentication selection; it does not prove that a real model request succeeds.
Do not run the FCC quick-start commands elsewhere in the repository for this
installation.

## Authentication and model selection

The default `subscription` mode uses Claude's existing local login or an
explicitly provisioned `CLAUDE_CODE_OAUTH_TOKEN`. Credentials stay with Claude;
the harness does not copy or print them. A local `claude auth status --json`
preflight requires a recognized first-party OAuth login before launch. This
does not verify token validity, remaining quota, billing entitlement or model
availability at the server.

Native subscription workers remove inherited API keys and alternative provider
selectors. The runner rejects an API-key login in subscription mode rather than
silently using API billing. It always uses standard CLI mode: `--bare` skips
OAuth/keychain authentication. User/project settings sources, hooks, automatic
instructions/memory, unrelated MCP servers and plugin injection are restricted
explicitly while the existing login remains available. These are cooperating
CLI controls, not an OS sandbox; centrally managed CLI policy still applies.

An ordinary `claude auth status --json` can therefore report a login while the
native workspace doctor rejects it: personal or project settings may provide
an alternate endpoint, token or API helper that the isolated native worker
does not use. For subscription mode, establish a direct Claude account login
with `claude auth login`, complete its interactive authentication, then run
`python3 bin/doctor --backend claude-native --auth subscription --profile workspace`
from the actual harness checkout and environment. Do not copy an alternate
provider's routing token into the harness or relabel it as an OAuth credential.
Doctor verifies local authentication selection, not successful live inference.

Direct Anthropic API use is an explicit alternative:

```bash
# Provision ANTHROPIC_API_KEY securely in the process environment first.
python3 bin/harness run --backend claude-native --auth api \
  --profile workspace --model sonnet --only-tools Read \
  --workdir /absolute/path/to/project --prompt 'Summarize README.md and cite it.'
```

API mode requires the key and strips OAuth token overrides. It never falls back
to a subscription, FCC or another provider. Custom `ANTHROPIC_BASE_URL`, inherited
custom headers and cloud-provider selectors are not supported by this backend.
Ordinary HTTP proxy settings remain the operator's network transport choice.
Workbench's current free/subscription admission policy supports native
**subscription** installations only; use CLI/MCP for explicit native API mode.

The default model is `sonnet`. `opus`, `haiku` and exact `claude-*` IDs are
accepted. These are Claude selections, not an availability guarantee. FCC names
such as `north` and `nemotron` are rejected. The harness does not configure a
cross-provider fallback. Official behavior is described in the Claude docs for
[programmatic execution](https://code.claude.com/docs/en/headless),
[authentication](https://code.claude.com/docs/en/authentication) and
[environment variables](https://code.claude.com/docs/en/env-vars).

## Direct task and minimal context

The first smoke uses this checkout's README and only the `Read` tool. Start by
checking construction without asking the model to work:

```bash
python3 bin/harness run --backend claude-native --auth subscription \
  --profile workspace --model sonnet --workdir "$PWD" --only-tools Read \
  --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly and identify its source. State that you read documentation and did not test installation.'
```

Remove `--dry-run` and rerun to make a real model request. A dry run records its
construction artifacts; it does not establish model availability or a correct
answer. Inspect the returned run ID, `.runs/<run-id>/result.json` and the actual
quote in README.md. Do not accept a claim that installation was tested here.

For another project, replace the absolute directory below with an existing
project. Read-only tasks should select only the tools they need:

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Read README.md. Explain the documented installation in five bullets. Cite the file; state anything you did not verify.'
```

For interactive use from a terminal:

```bash
python3 bin/harness interactive --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep --timeout 1800
```

There is no `--prompt` or `--max-turns` argument for `interactive`; enter the task
in the session. A direct `run` or `interactive` invocation uses the supplied
workdir directly. Automatic isolated edit worktrees belong to coordinator edit
mode, not every CLI invocation. `--workdir` alone is not a filesystem sandbox.

For direct-runner monitoring, substitute the exact returned run ID:

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

The stop command requests cancellation; it does not undo completed actions.
For coordinator jobs use the `harness_*` MCP tools below instead of confusing
a `job-...` identifier with a direct runner's run ID.

Use `--skill NAME` only for a task that needs that skill. No OpenCode/agy prompts,
full manual or full tool catalog are added to native startup. The runner retains
its exact tool selection, per-profile instructions, bounded history handoff,
timeout/turn limits and one-report contract.

Explicit initial instructions plus task/history/selected skills are capped at
**64 KiB UTF-8**. This is a byte limit, not token counting. It excludes Claude's
own system prompt and tool schemas. Subsequent context management is performed
by Claude CLI. Native mode does **not** reproduce the FCC proxy's per-request
token admission/interception; run metadata states that distinction.

## Let Claude coordinate other Claude sessions

Choose an existing parent directory containing the projects workers may use.
The example uses `$HOME/projects`; replace it with your actual directory. From
the configured harness checkout, generate a private configuration and start
the parent Claude session:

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

The output pins the current Python interpreter, harness path, allowed root,
native backend and authentication policy. `fcc-harness` remains the historical
registration name for compatibility; it does not mean FCC is required.
Only one parent CLI is needed. OpenCode, agy and Codex are not prerequisites.

The output file is created exclusively: generating it again refuses to overwrite
it. For later parent sessions, reuse its absolute path. For a reviewed change to
the configuration, create a new file and use it only after closing the old parent
sessions. Do not change an existing pool's backend/auth/root/interpreter policy
by relabeling its JSON; use a separate state directory for a different pool.
Keep a coordinator parent connected while queued work needs supervision.

`--strict-mcp-config` restricts this parent's MCP servers to the supplied file;
the parent otherwise retains its normal Claude settings and permissions. Worker
isolation is applied separately by the harness. Start with two workers as shown;
the supported pool limit is 1–8, and extra workers share the account's capacity.

Open `/mcp` in the parent to inspect the connection if necessary. Ask the parent
to call `harness_capabilities` with `{"topic":"summary"}` and
`{"topic":"models"}`. Confirm `execution.backend` is `claude-native` and the
native models are listed. Then a minimal delegation can use:

```json
{
  "idempotency_key": "native-readme-1",
  "profile": "workspace",
  "mode": "read",
  "workdir": "/absolute/path/to/projects/example",
  "model": "sonnet",
  "only_tools": ["Read"],
  "skills": [],
  "timeout": 180,
  "max_turns": 6,
  "task": "Read README.md. Quote one complete installation sentence exactly. Do not claim to have tested installation.",
  "acceptance_criteria": "The quote matches README.md; the report distinguishes reading from testing."
}
```

Replace the example workdir with a real project under the configured root and
use `harness_submit` to submit that JSON. The `idempotency_key` is an example:
use a new key for a deliberately new task, but reuse the original key and exact
request after a lost submission response. Do not add `backend` or `auth` to a
submission; these are host startup settings.

Keep the returned job ID and wait cursor. With the actual job ID, call
`harness_wait` repeatedly using its last returned cursor. These values are
placeholders, not an existing job:

```json
{"job_id":"job-0123456789abcdef0123456789abcdef","cursor":0,"timeout":20}
```

When it finishes, call `harness_result`:

```json
{"job_id":"job-0123456789abcdef0123456789abcdef"}
```

The same single-field payload can be sent to `harness_cancel` when cancellation
is intended. A wait timeout does not cancel a job. If a result is uncertain,
inspect that job and its evidence rather than resubmitting the task under a new
key. Continue reading pages while `has_more` is true.

`harness_result` provides provenance
including backend/auth/model and retained evidence. A completed process and
worker-reported success are not independent acceptance; compare the quote with
the source. Edit tasks still use isolated Git worktrees and explicit acceptance.
Durable [code workflows](CODE_WORKFLOWS.md) default both implementation and
review to `sonnet` in a native pool; either stage can explicitly select another
native model. Backend/auth are frozen pool policy, not fields in task prompts.

For an edit, select `mode: "edit"`, `profile: "workspace"` and only the required
tools. The source must be a clean Git checkout, including untracked files, and
the whole repository must be inside an allowed root. The coordinator creates a
detached worktree at the selected base. It does not copy ignored environments,
automatically commit, merge, push or delete the candidate. Inspect the returned
execution workdir and diff; run appropriate checks there before integrating it.
Absolute-path writes and external actions still share the host account.

## Research and learning with small contexts

The optional ECC-inspired workflows also work with only native Claude. They
add no ECC installer, hook runtime, observer or extra provider. Run CLI commands
below from the harness checkout with its Python environment active.

Inspect available skill names, descriptions, source hashes and byte sizes:

```bash
python3 bin/harness skills
```

In a parent session, request only relevant discovery metadata:

```json
{"topic":"recipes","query":"repository-research","limit":1}
```

```json
{"topic":"skills","query":"learning-review","limit":1}
```

**Research before an implementation.** The `repository-research` recipe reads
existing code, callers, tests and dependency manifests, then recommends reuse,
extension or a bounded new implementation. This `harness_submit` example needs
a real workdir and paths substituted before use:

```json
{
  "idempotency_key":"native-import-research-001",
  "recipe":"repository-research",
  "model":"sonnet",
  "workdir":"/absolute/path/to/projects/example",
  "task":"Inspect src/imports, src/validation, their callers, relevant tests and dependency manifests. Recommend how to validate imported records before storage. Cite inspected source, explain what to reuse or extend, and propose checks. Do not edit files or execute commands.",
  "acceptance_criteria":"The proposed approach follows the inspected code, names the smallest change boundary, and distinguishes proposed checks from executed checks. Missing evidence is explicit."
}
```

This fixes the read-only workspace tool ceiling to `Read`, `Glob` and `Grep`,
with only its own skill, at most 240 seconds and 12 turns. It is local repository
research: the similarly named `research` profile is a different, unavailable
FCC web adapter. Supply missing vendor documentation as named local inputs or
retrieve it separately through an authorized parent capability. For public web,
GitHub and YouTube evidence, the optional [research-public profile](PUBLIC_RESEARCH.md)
provides a separate native-compatible read-only adapter.

**Review a possible reusable lesson.** The `learning-review` recipe compares
supplied evidence with existing instructions and proposes at most one draft,
an addition to existing guidance, or a reason to discard the lesson. It has the
same read-only tool/budget ceilings. Run the checked-in synthetic exercise:

```bash
python3 bin/harness run --backend claude-native --auth subscription \
  --profile workspace --model sonnet --only-tools Read \
  --skill learning-review --timeout 240 --max-turns 12 \
  --workdir "$PWD/docs/examples/learning-review" \
  --task-file "$PWD/docs/examples/learning-review/TASK.md"
```

This makes a real model request; add `--dry-run` for construction only. Compare
the output against the separate [host checklist](examples/learning-review/README.md).
The exercise is static review: its parser and reported checker results are
inputs to read, not code to execute or freshly attested results. No memory,
instructions or acceptance receipt are written automatically. Recorded FCC
trials had incomplete reviews; they do not establish native model quality.

Use recipes in `harness_submit`; the direct runner has no `--recipe` argument.
For direct execution, select the equivalent `--skill`, exact tools and limits.
Recipe overrides can narrow the selection and budgets, not add write access,
another skill or a larger budget. See [research](RESEARCH_WORKFLOWS.md) and
[learning review](LEARNING_REVIEW.md) for the full contracts.

With no selected skill, no skill body is injected. In the reviewed source, the
research pack adds 1,918 standalone UTF-8 context bytes and the learning pack
2,201. Discovery's `standalone_context_utf8_bytes` includes the single-pack
wrapper; `bytes` is the source-file size. Use the current values after updates.
These are not token counts, and adding standalone sizes double-counts the shared
wrapper. Select exact tools, provide source paths rather than whole files, and
pass a compact checked summary to each new task. The parent conversation and
this operator guide need not be included in every worker prompt.

For a repeated problem with a testable strategy change, the optional
[harness experiment CLI](HARNESS_EXPERIMENTS.md) compares a retained baseline
and small instruction variants on the same fixed task and source revision.
One native Claude parent can prepare the reviewed plan and coordinate separate
Claude worker/reviewer sessions on macOS or Linux. The plan is finite; the host
selects an outcome explicitly and reviews any reusable lesson separately.
This uses the existing native pool without FCC, OpenCode or additional runtime
dependencies. Count proposal and reflection calls made by the parent separately
from the controller's workflow-job budget.

## Recover only a report

The existing `bin/recover-report` flow supports native execution. First prepare
its frozen evidence and host-authored questions as described in
[Delivery evaluation](DELIVERY_EVALUATION.md). For the returned recovery ID:

```bash
python3 bin/recover-report run recovery-REPLACE_WITH_PREPARED_ID \
  --backend claude-native --auth subscription --model sonnet
```

Replace the placeholder with the exact ID from `prepare`. A new dispatch uses
the installation defaults unless these host flags override them. Native model
validation happens before creating its dispatch intent; FCC model aliases are
rejected. The intent freezes native backend, authentication mode and model.
Rerunning the command only collects that original dispatch, even if installation
defaults later change. It never launches a second attempt or repeats the original
task tools. Old recovery intents without backend fields retain their original
FCC meaning. Explicit API recovery additionally requires `ANTHROPIC_API_KEY`;
credentials are never written into the intent. Recovered reports still require
independent acceptance.

## Optional tools and Workbench

The optional [`reverse-extended` profile](REA_EXTENDED.md) and
`reverse-engineer-anything` skill also work with a native Claude parent and
native Claude workers. Install the pinned REA package with
`bin/setup-rea --direct`, configure it with
`python3 bin/setup --profile reverse-extended`, then check
`python3 bin/doctor --profile reverse-extended`. Node/npm and selected analysis
engines are optional dependencies; FCC, OpenCode and agy are not required.
The catalog/guide can be inspected in `read` mode; upstream execution requires
an explicitly scoped `act` job. Broader execution is not an OS sandbox, and
engine/platform support is separate from native-backend compatibility.

Discover exactly which profiles and tools this backend exposes:

```bash
python3 bin/harness profiles --backend claude-native
```

Add only the required profile, using the same Python used during installation:

```bash
python3 bin/setup --profile evidence
python3 bin/doctor --profile evidence
# REA additionally requires compatible Node/npm:
bin/setup-rea --direct
python3 bin/setup --profile reverse
python3 bin/doctor --profile reverse
```

`evidence` supplies bounded local evidence search. `reverse` supplies static REA
analysis with the same capture/hash/size limits as FCC mode. Use the examples in
[REVERSE_ENGINEERING.md](REVERSE_ENGINEERING.md) with `--model sonnet`, or omit
the model. In native mode, `--direct` remains the npm installation option that
bypasses inherited proxy configuration without changing global settings.

Other opt-in profiles are `semantic`, `headless`, `browser`, `artifacts`,
`services`, `services-write`, `observe`, `desktop`, `mobile-observe` and `mobile`. Their documented external
tools, permissions and account setup remain necessary. `observe`/`desktop`
require the reviewed Apple Silicon macOS Peekaboo release. `research` and `full`
are rejected in native mode because their current web adapter imports FCC;
there is no hidden FCC installation to make them work.
Use [research-public](PUBLIC_RESEARCH.md) for bounded web/GitHub/YouTube research
without the FCC web runtime; it requires the separately installed reviewed
Agent Reach release and does not grant browser or account-management tools.

The optional [Kronos profiles](KRONOS.md) connect native Claude workers to the
existing SSH MCP research service. `kronos` reads saved scenarios; the separate
`kronos-forecast` profile additionally permits explicitly requested inference
when capacity is available. Neither requires FCC, OpenCode, agy or a new scheduler.
Use the separate host observations for exact source figures; model reports remain
unverified interpretations until checked. Native and FCC use the same read/action
boundary, conditional instructions and retained-source projection.

For `artifacts`, [select the qualified Python command](INSTALLATION.md#artifacts-research-and-services)
in `mcp.artifacts.json`; the FCC wrapper's `HARNESS_ARTIFACT_PYTHON` setting does
not change a generated native profile's direct interpreter.

[ARTEMIS Android tools](ARTEMIS.md) add optional device observation and interaction
on macOS or Linux. Follow the [verified Pillow wheel overlay procedure](ARTEMIS.md#install-configure-start-and-remove)
and run `python3 bin/setup-artemis install --pillow-wheel /absolute/path/to/the-reviewed-wheel.whl`,
then configure one explicit Android API 24+ target and its existing helper credentials and select
`--profile mobile-observe` or `--profile mobile` in setup and task commands.
The runtime has its own Python environment; native workspace installation still
needs no ARTEMIS, ADB, FCC, OpenCode or agy. The worker receives only its selected
mobile tools and compact instructions. The parent Claude CLI coordinates and
checks the worker's observations, just as it does for repository tasks.

[Workbench](WORKBENCH.md#claude-only-installation-macos-or-linux) is optional. A fresh
native Workbench state contains only a Claude worker and Claude planner, plus a
shell terminal. It creates no OpenCode directories, installs no agy/FCC route,
and offers no OpenCode VM execution. Its HTTP/UI dependencies are separate from
the standard-library core. Do not reuse an old multi-provider Workbench state as
if it were a native-only installation.

For the optional browser interface, install tmux and Node/npm using your normal
system package manager, then run the following from the configured native
checkout. These additional dependencies are for Workbench, not the core runner:

```bash
python3 -m pip install -r workbench/requirements.txt
bin/workbench init --state-dir "$HOME/.local/state/harness-native"
cd workbench/ui
env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
  -u http_proxy -u https_proxy -u all_proxy NO_PROXY='*' no_proxy='*' \
  npm_config_proxy='' npm_config_https_proxy='' npm_config_noproxy='*' \
  npm ci --ignore-scripts --no-audit --no-fund --registry=https://registry.npmjs.org
npm run check
npm run build
cd ../..
bin/workbench serve --state-dir "$HOME/.local/state/harness-native"
```

The npm installation above uses direct access for that command only. In a
second terminal opened in the checkout, use:

```bash
bin/workbench open --state-dir "$HOME/.local/state/harness-native"
```

`init` creates a demonstration project and private configuration. To add a real
project, finish active jobs, stop foreground `serve` with Ctrl-C and edit the
`projects` member in `$HOME/.local/state/harness-native/config.json`. The following
is an example **value for that member only**, not a complete configuration;
replace the path with an existing project directory:

```json
{"my-app":{"name":"My app","path":"/absolute/path/to/my-app"}}
```

Preserve the generated `backend`, providers, commands and other settings. Start
`serve` again with the same state directory. Reusing `init` will not replace
existing configuration. For background operation use the service instructions
in [Workbench](WORKBENCH.md), keeping this native state directory and the same
Python interpreter.

Supervised Workbench jobs can inherit `CLAUDE_CODE_OAUTH_TOKEN` and
`CLAUDE_CONFIG_DIR` transiently from the Workbench server process. They are not
copied into generated configuration or job records. Persistent terminal tabs
use a separate sanitized tmux environment and require a normal local Claude
login in the default configuration directory; token-only authentication and
custom configuration directories are not forwarded to those tabs. A service
started by launchd also does not automatically inherit an interactive shell's
environment. Run `doctor` in the actual service environment when diagnosing
authentication differences.

## Troubleshooting and upgrades

- **Missing `claude`:** put the actual executable on the service/parent's PATH,
  not only an interactive shell alias. Run `doctor` from that environment.
- **Missing `waitid`/process controls:** use Python 3.13+ on macOS or a supported
  Python 3.11+ Linux build, then recreate the virtual environment and regenerate
  MCP configuration with that interpreter. Do not disable process cleanup.
- **Login rejected or unavailable:** run Claude login normally, then repeat
  `doctor`. An API key is not a subscription login. A remote/SSH process may not
  have the same unlocked keychain/session; provision its own authorized login.
  If ordinary auth status succeeds, inspect the distinction between inherited
  routing settings and [isolated native authentication](#authentication-and-model-selection)
  before retrying tasks.
- **Unknown flag or missing native tools:** use the CLI version exercised by the
  validation record and rerun the installed-CLI checks. Do not bypass the
  compatibility check or substitute a different provider.
- **Missing optional adapter:** install that profile's prerequisites and rerun
  setup/doctor with the same Python. Workspace operation needs none of them.
- **Worker MCP configuration is rejected:** regenerate the affected profile
  using the native setup. Worker files must be regular, non-symlink UTF-8 JSON
  files of at most 64 KiB, with exact reviewed server names and local stdio
  fields. Duplicated keys, remote transport fields or unknown fields fail.
  The parent coordinator configuration is a different file and must not be
  copied into `mcp.workspace.json`. See [the schema](WORKER_CONFIG.md).
- **Initial context exceeds 64 KiB:** shorten the task/history, select fewer
  skills and point to the necessary files. File-byte and token limits differ;
  this does not mean the model's entire context window is 64 KiB.
- **Startup unexpectedly selects FCC:** run commands from the intended clone
  and confirm its setup saved the native backend. An unconfigured legacy clone
  defaults to FCC. Regenerate native parent configuration explicitly; do not
  edit an existing FCC pool into a different backend.
- **Wrong model:** native aliases differ from FCC aliases; discover native
  models and remove copied `north`/`nemotron` arguments.
- **Different coordinator startup policy:** use a new state directory for a
  different backend/auth. Preserve old jobs and finish or explicitly cancel
  them; do not rewrite SQLite to change execution routes.
- **Existing Workbench providers:** initialize a separate native state. The
  server rejects incompatible native configurations rather than silently
  deleting or executing old routes.
- **Connection still uses old code:** drain tasks, disconnect the parent,
  update source and regenerate selected profiles, then reconnect. Inspect
  runtime identity from the actual parent. Native mode needs no FCC proxy
  restart, but running Python processes still need a coherent upgrade.
- **Task/model failure:** inspect `.runs/<run-id>/` and coordinator evidence.
  Repair-only report retries do not count as clean first-pass acceptance.
  Never replay an uncertain mutation merely to obtain a success report.

## Update or move a native installation

Updating source and reconnecting running processes are separate operations.
Use this sequence for an existing native installation:

1. Record the current commit, configured profiles, parent configuration path,
   Python path, allowed roots and coordinator/Workbench state directories.
   Finish active work, or deliberately cancel it and inspect partial effects.
   Keep the original job IDs and idempotency keys.
2. Exit every parent Claude session using this installation and stop its
   Workbench service if present. Even an idle connected coordinator can
   reconcile queued jobs. Confirm that these processes have stopped before
   changing their source or Python environment.
3. With writers stopped, make a private coherent backup of the checkout and
   its state: `.state`, `.runs`, any separate coordinator/Workbench state,
   retained worktrees and their Git metadata. Preserve generated configuration
   and dependency/version records. Keep credentials in their existing secure
   account mechanism, outside Git and task reports.
4. Inspect the intended release/change and require a clean source checkout.
   For an installation tracking reviewed `main`, update from the checkout:

   ```bash
   git status --short --branch
   git fetch origin
   git log --oneline HEAD..origin/main
   git merge --ff-only origin/main
   . .venv/bin/activate
   python3 bin/setup --backend claude-native --auth subscription --profile workspace
   python3 bin/doctor --backend claude-native --auth subscription --profile workspace
   ```

   Run the merge only after reviewing the incoming commits and confirming no
   local changes. If fast-forward fails, inspect divergence rather than reset
   local work. The commands assume the subscription installation from this
   guide; preserve `--auth api` for an explicitly configured API installation.
5. Regenerate and check every optional profile actually used, for example
   `python3 bin/setup --profile evidence` followed by its doctor. Rebuild the
   Workbench assets when applicable. Reuse parent configuration only while
   its absolute paths and pool policy remain correct; otherwise generate a
   reviewed new file. Do not overwrite a pool's identity by hand.
6. Restart Workbench if used and reopen the parent Claude session with the
   correct MCP file. In that actual session, request `harness_capabilities`
   with `{"topic":"runtime"}` and require `source_matches_loaded`,
   `pool_compatible` and `mutation_allowed` to be true. Inspect native backend
   and model discovery, retained jobs and one small read-only task before
   resuming normal work.

No FCC proxy needs to be started or restarted for this sequence. A successful
doctor or a new standalone MCP process does not prove an older parent session
reconnected. Treat a source update and a Claude CLI update separately, and
rerun compatibility checks after either. For a rollback, stop writers first;
use a coherent compatible code/state backup instead of attaching old code to
newer state blindly. Preserve evidence created after the backup separately.

For a **new machine**, clone and run fresh native setup there. Reauthenticate
as its own OS user and regenerate paths with its own Python. Do not transplant
`.venv`, generated MCP files or another machine's login. For the relocation of
existing durable jobs, preserve their original installation and evidence and
follow [the relocation procedure](INSTALLATION.md#backups-relocation-and-rollback);
a fresh native pool is not a migration of old absolute paths or job history.

## Development checks and publishing

The core native fixture lane needs no FCC package. From a development clone
with the supported environment active:

```bash
HARNESS_PYTHON="$PWD/.venv/bin/python" bash scripts/test-native.sh -v
```

To additionally test the installed Claude CLI against a synthetic local
provider, explicitly select its executable:

```bash
HARNESS_PYTHON="$PWD/.venv/bin/python" \
HARNESS_TEST_CLAUDE_CLI="$(command -v claude)" bash scripts/test-native.sh -v
```

The loopback checks make no public model requests and do not verify the account's
live subscription. Without the executable opt-in, those optional checks are
skipped. Read [the validation record](VALIDATION.md) for tested versions and
the distinction between fixtures, live trials and independent acceptance.
The project's full regression CI also tests FCC; it is separate from what
must be installed to operate native mode.

To plan the same twelve factual-delivery cases used by FCC, without a model
call or new run state:

```bash
.venv/bin/python evals/delivery/evaluate.py --plan \
  --backend claude-native --auth subscription --models sonnet --repeat 1
```

This checks corpus and request syntax, not your account or provider readiness.
Remove `--plan` only when intentionally starting the twelve live model calls;
add `--case billing-day` for a single case. Use `--auth api` for a configured
API installation. The [evaluation guide](DELIVERY_EVALUATION.md) explains versioned
receipts, limits and failure accounting. The separate
[evidence efficiency benchmark](EVIDENCE_EFFICIENCY.md) requires no model and
measures returned bytes, not model quality or tokens.

For changes to the harness itself, use a separate development branch, validate
the affected behavior and documentation, create a signed commit, push the branch
and open/update a PR. Follow [the publishing procedure](DEVELOPMENT.md), including
verification of the signature and checks on the exact pushed revision. A push
or merge does not update this machine's running installation; use the upgrade
sequence above when that deployment is intended.

## On-demand REA workflows

The optional `reverse-prompts` recipe renders the [six official REA workflows](REA_PROMPTS.md)
through a Claude-native worker with only prompt/result tools. The optional Node/REA
runtime is required; FCC, OpenCode and agy remain unnecessary. Fetching guidance
does not run its suggested analyses or install any target-specific engines.
