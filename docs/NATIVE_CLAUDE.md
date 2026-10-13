# Install with native Claude Code only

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
Python 3.14.7 is the locally tested macOS interpreter. Python added macOS
`waitid` support in [version 3.13](https://docs.python.org/3.13/library/os.html#os.waitid).

## Fresh installation

Use an unused directory on the target machine. Do not copy generated absolute
paths, another machine's `.state`/`.runs`, or credentials. The private repository
requires the machine's own authorized Git access.

```bash
git clone git@github.com:4alvit/claude-harness.git "$HOME/claude-harness"
cd "$HOME/claude-harness"
python3 --version
claude --version
claude auth login
python3 bin/setup --backend claude-native --auth subscription
python3 bin/doctor --profile workspace
```

Skip `claude auth login` when the existing Claude login is already working.
Setup records `{"schema_version":1,"backend":"claude-native","auth":"subscription"}`
in the private `.state/installation.json` and creates `mcp.workspace.json`.
It does not install a model service, start a proxy or alter the Claude account.
Subsequent runner/doctor calls use this backend automatically. Explicit host
flags override installation defaults; they are never worker-controlled MCP
parameters. A present malformed installation record fails instead of silently
falling back to FCC.

An optional virtual environment can select a stable interpreter:

```bash
python3 -m venv .venv
.venv/bin/python bin/setup --backend claude-native --auth subscription
.venv/bin/python bin/doctor --profile workspace
```

Use that same interpreter for coordinator configuration and runtime. There is
no need to install `requirements-test.txt` on a native production machine: that
file includes FCC and dependencies for the full development test matrix.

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

Replace the absolute example directory with an existing project. Read-only
tasks should select only the tools they need:

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Read README.md. Explain the documented installation in five bullets. Cite the file; state anything you did not verify.'
```

For interactive use, substitute `interactive` for `run` and omit both `--prompt`
and `--max-turns` (which apply to noninteractive tasks).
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

Generate a private configuration without editing any existing registration:

```bash
python3 bin/coordinator-config --client claude \
  --backend claude-native --auth subscription \
  --allow-root /absolute/path/to/projects --max-running 2 \
  --output /absolute/path/to/new-native-mcp.json
claude --mcp-config /absolute/path/to/new-native-mcp.json
```

The output pins the current Python interpreter, harness path, allowed root,
native backend and authentication policy. `fcc-harness` remains the historical
registration name for compatibility; it does not mean FCC is required.
Only one parent CLI is needed. OpenCode, agy and Codex are not prerequisites.

Ask the parent to call `harness_capabilities` with `{"topic":"summary"}` and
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

Keep the returned job ID and wait cursor. `harness_result` provides provenance
including backend/auth/model and retained evidence. A completed process and
worker-reported success are not independent acceptance; compare the quote with
the source. Edit tasks still use isolated Git worktrees and explicit acceptance.
Durable [code workflows](CODE_WORKFLOWS.md) default both implementation and
review to `sonnet` in a native pool; either stage can explicitly select another
native model. Backend/auth are frozen pool policy, not fields in task prompts.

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
`services`, `services-write`, `observe` and `desktop`. Their documented external
tools, permissions and account setup remain necessary. `observe`/`desktop`
require the reviewed Apple Silicon macOS Peekaboo release. `research` and `full`
are rejected in native mode because their current web adapter imports FCC;
there is no hidden FCC installation to make them work.

[Workbench](WORKBENCH.md#claude-only-installation-macos-or-linux) is optional. A fresh
native Workbench state contains only a Claude worker and Claude planner, plus a
shell terminal. It creates no OpenCode directories, installs no agy/FCC route,
and offers no OpenCode VM execution. Its HTTP/UI dependencies are separate from
the standard-library core. Do not reuse an old multi-provider Workbench state as
if it were a native-only installation.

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
- **Unknown flag or missing native tools:** use the CLI version exercised by the
  validation record and rerun the installed-CLI checks. Do not bypass the
  compatibility check or substitute a different provider.
- **Missing optional adapter:** install that profile's prerequisites and rerun
  setup/doctor with the same Python. Workspace operation needs none of them.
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

Development verification and signed PR/push procedures are in
[DEVELOPMENT.md](DEVELOPMENT.md). Native-only fixtures are separate from the full
FCC regression suite. Installing this backend on another computer does not
change the backend of an existing FCC installation.
