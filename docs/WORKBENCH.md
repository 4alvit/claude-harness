# Harness Workbench

Workbench is a single-owner browser interface for persistent terminals and bounded
agent jobs. It runs on the same machine as the command-line tools. Its first
supported deployment is a local Mac; the Linux procedure below uses the same
loopback service behind an SSH tunnel.

[Result panels and operation contracts](OPERATIONS_AND_RUNTIME.md#workbench-results-and-artifacts)
cover the lazy report/artifact viewer, shared read-only HTTP/CLI schemas,
evidence checks, preview bounds and troubleshooting.

[View the task form](screenshots/workbench-hero.png) or read the
[repeatable screenshot recipe](screenshots/README.md). The image uses actual
Workbench code with fictional data; no job was submitted.

## What works

- [Compare results](WORKBENCH_COMPARISONS.md) from matching completed tasks as
  A/B, with source reveal after an explicit vote, and
  [background follow-ups](WORKBENCH_DELIVERIES.md) that return retained evidence
  to their original task without duplicate notifications.

- A cross-project [Attention panel](WORKBENCH_ATTENTION.md) for outstanding
  inspections, failures, result reviews and plan proposals, with host-observed
  queue reasons and output timing. It does not infer model progress from silence.

- Real xterm.js terminals connected through WebSockets to a private tmux server.
  Closing a browser or restarting the HTTP service detaches the client; it does
  not kill the shell. Terminal resize, clipboard actions and mobile layouts are
  included. An explicit **End session** terminates that terminal.
- Owner-configured projects and new detached Git worktrees. Worktrees separate
  edits from their source checkout. They share the host account and Git object
  store; they are not containers or virtual machines.
- A Claude-only native installation, or explicit FCC, OpenCode and agy routes,
  with durable job records, cancellation,
  bounded output, provider cooldowns and separate human acceptance.
- [Bounded plans](WORKBENCH_PLANS.md): one planning call proposes a small task
  graph; after owner review, its steps run automatically with fresh contexts and
  compact dependency reports. Final acceptance remains a separate owner action.
- [Captains](CAPTAIN.md): create a read-only goal loop with explicit limits
  from the browser, watch its state, steps and recorded decisions, and run or
  cancel it through `bin/coordinator-captain`. The optional
  `coordinator_state_dir` field in `config.json` selects the coordinator pool;
  without it, or with a missing or unreadable pool, the panel reports that it is
  off. Browser-created captains have no code steps and no host checks, and final
  acceptance stays with the owner.
- Optional [Lima virtual environments](WORKBENCH_VM.md) on macOS, with a bounded
  committed-source snapshot, no host-directory mounts, and a dedicated anonymous
  OpenCode route. Host FCC and agy authentication remains on the host.
- Optional **PR repair runs** panel for the private PR-repair controller. When
  `pr_repair` is configured in `config.json` with the controller origin and a
  private token file, Workbench shows recent repair attempts linked to their
  GitHub PR and attempt round. Opening an attempt displays its retained Harness
  transcript runs as untrusted, private, non-acceptance data with explicit
  truncation markers; session limits and the controller API are described in
  [PR repair](PR_REPAIR.md#retained-sessions-and-workbench-dashboard-feed).
  Without the section, the panel is hidden. The browser reaches only the
  owner-authenticated Workbench routes `/api/pr-repair/attempts` and
  `/api/pr-repair/attempts/{task_id}/session`; the dashboard token stays in the
  Workbench process. See [Workbench in a Kubernetes pod](WORKBENCH_K3S.md#pr-repair-sessions)
  for Secret setup and network access.
- At most two supervised jobs by default, and one supervised job per workspace.
  Interactive terminals are independent; avoid editing a workspace in a terminal
  while a supervised job is editing it.
- Owner login, remembered HttpOnly SameSite cookies, CSRF checks, WebSocket Origin
  validation, Host validation and loopback listening by default. Optional LAN
  access requires HTTPS and an explicit private address/subnet. No external CDN is
  needed after the UI build.
- An **Access** panel lists browser sessions and can sign out one, all others,
  or the current browser without ending terminals or jobs. Mac users can install
  a local app shortcut; read-only diagnostics report instance and TLS health.

The idle supervisor is ordinary Python code. It does not periodically send an
LLM a wake-up prompt, add MCP tools to worker startup, or spend model tokens while
waiting for work. Model calls begin only when a submitted job is dispatched.

This version does not provide multi-tenant hosting, Sallyport-style credential
custody, billing, public HTTPS previews, automatic account rotation, or an
autonomous product-spec-to-deployment agent. Host worktrees share the owner's OS
account; optional virtual environments provide a separate Linux filesystem and
kernel, with networking still enabled. The existing
[candidate review workflows](CODE_WORKFLOWS.md) remain available for immutable
candidate transport, host checks, review and repair.

## Claude-only installation (macOS or Linux)

If this machine has only an authenticated native Claude CLI, use the
`claude-native` backend. FCC, its proxy, OpenRouter, OpenCode, agy and Lima are
not required. Python 3.13+ on macOS or 3.11+ on Linux, Git, `aiohttp`, tmux (for persistent terminals), and
Node/npm (to build the browser assets) are still ordinary runtime/build
requirements; “Claude-only” refers to the model provider.

From a fresh clone, create a Python environment and configure the backend:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r workbench/requirements.txt
claude --version
.venv/bin/python bin/setup --backend claude-native --auth subscription
bin/workbench init --state-dir "$HOME/.local/state/harness-native"
```

Complete Claude's normal login before submitting work. The installation choice
is saved in `.state/installation.json`; it contains no credentials. Workbench
uses the owner's Claude subscription login and does not copy credentials to its
configuration. The native API-key mode is available through the CLI/MCP runner,
but Workbench currently admits only subscription and free routes. Initializing
Workbench for `--auth api` therefore fails explicitly instead of describing API
charges as subscription usage.

Build the UI without an npm proxy, then start the private instance:

```bash
cd workbench/ui
env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
  -u http_proxy -u https_proxy -u all_proxy NO_PROXY='*' no_proxy='*' \
  npm --noproxy='*' --registry=https://registry.npmjs.org ci --ignore-scripts
npm run check
npm run build
cd ../..
bin/workbench serve --state-dir "$HOME/.local/state/harness-native"
```

In a second terminal, run `bin/workbench open --state-dir
"$HOME/.local/state/harness-native"`. Use this same state directory with `doctor`
and the macOS `bin/workbench-service` helper. For Linux, adapt the user systemd
unit below to this checkout's `.venv/bin/python` and native state directory. The
`HARNESS_PYTHON` environment variable can explicitly select the interpreter;
otherwise the wrappers prefer this checkout's `.venv`.

The generated native configuration contains exactly two job providers:

- **Claude · existing subscription** runs `bin/harness run --backend
  claude-native --auth subscription --profile workspace --model sonnet
  --max-turns 12`.
- **Claude planner · read-only** uses the same runner, model and authentication,
  with `--max-turns 6 --only-tools Read`. The planner must deliver a bounded
  structured plan through the reporting tool; it cannot silently switch to a
  free-model planning route.

Both pin the Python interpreter used at initialization before `bin/harness`;
service PATH changes cannot silently choose a different Python runtime. Both use
the harness's bounded prompt/path/timeout handling, per-run evidence
and verified structured-report reader. Completing a process is not independent
acceptance. Native context management is handled by Claude CLI; it does not
claim FCC proxy request interception. The UI selects planner/worker defaults by
provider role, including when provider IDs change. Available terminals are the
shell and Claude through `bin/harness interactive`. No other CLI is launched.
Supervised native jobs transiently forward `CLAUDE_CODE_OAUTH_TOKEN`,
`CLAUDE_CONFIG_DIR` and HTTP proxy variables from the Workbench process; these
automatically forwarded values are not written into configuration or persisted
job records. Owner-written provider `env` entries are stored verbatim in
`config.json`, so keep credentials in the process environment or Claude login,
not that mapping. The hardened
runner removes incompatible API keys and provider routing overrides. Persistent
tmux terminals use ordinary local Claude login in the default account location;
token-only/custom-config authentication is supported for supervised jobs, not
these terminals. The launchd helper stores only PATH, so shell-exported tokens
are not automatically available to its service. Use ordinary local login for
that service or explicitly provision its process environment separately.

Native instances have no VM provider: VM controls report unavailable, and VM
API requests are rejected before provisioning. No Lima/OpenCode directories,
downloads or implicit fallback routes are created. The provider availability
indicator checks for the native `claude` executable as well as the harness; it
does not probe subscription limits or start a model call.

`init` never overwrites an existing configuration. An old FCC Workbench
configuration cannot be served by a native installation: use a new private
`--state-dir` and then add the desired project paths to its `config.json`.
Preserve the old instance for its jobs and evidence. Do not fix this by merely
changing a backend label while retaining old provider commands. If a job fails
because Claude is missing or unauthenticated, verify `claude --version` and the
normal native login as the same OS user running the service. If the UI cannot
start, verify `.venv/bin/python -c 'import aiohttp'`, rebuild assets, and run
`bin/workbench doctor --state-dir "$HOME/.local/state/harness-native"`.

## Install on macOS (FCC and additional providers)

1. Install the harness using [Installation](INSTALLATION.md). Confirm `bin/proxy
   status`, `bin/doctor --profile workspace --model north`, `opencode --version`
   and `agy --help`. Complete the native FCC and agy authentication before
   submitting those jobs. The generated OpenCode profile below starts anonymous.
   Do not copy credentials into Workbench configuration.
2. Install tmux and build the browser assets:

   ```bash
   brew install tmux
   cd ~/victron/claude-harness
   cd workbench/ui
   npm ci --ignore-scripts
   npm run check
   npm run build
   cd ../..
   ```

   The lockfile pins the xterm.js, fit-addon and esbuild dependencies. If your
   network blocks `registry.npmjs.org`, `registry.npmjs.com` is an alternative
   npm registry hostname: use `npm ci --registry=https://registry.npmjs.com`.
   The lockfile retains canonical registry URLs. Do not use an arbitrary
   package mirror or disable certificate validation.
3. Initialize a private local instance:

   ```bash
   bin/workbench init
   bin/workbench serve
   ```

   `init` creates a small demonstration Git repository and
   `~/.local/state/harness-workbench/config.json`. Existing configuration is not
   overwritten. `--state-dir /absolute/path` selects another instance. Keep this
   path short: tmux's Unix socket pathname must fit 103 bytes.
4. Open and connect your browser automatically from another terminal:

   ```bash
   bin/workbench open
   ```

   Remembered browsers stay signed in for 30 days across service restarts.
   Bookmark `http://127.0.0.1:18787/` afterward. Manual sign-in remains available
   using `bin/workbench token`; clear the remember checkbox for a 12-hour session
   that does not survive restart. See [access and LAN setup](WORKBENCH_ACCESS.md)
   for other browsers, revocation, token rotation and optional private HTTPS.
   The **Access** panel shows signed-in browsers and connection details. Existing
   v0.3 remembered sessions migrate without requiring a new login; session-store
   updates are saved atomically before login or revocation takes effect.
5. Select **Welcome workspace**, open **Shell**, and run:

   ```bash
   export WORKBENCH_DEMO=still_here
   printf '%s\n' "$WORKBENCH_DEMO"
   ```

   Reload the page and run the second command again. The variable should survive.
   Closing a browser tab is a detach; **End session** is a termination.

### Keep it running in the background

Stop the foreground server before installing the service, so port 18787 is free:

```bash
bin/workbench-service install
bin/workbench-service status
```

This installs `~/Library/LaunchAgents/local.claude-harness.workbench.plist` for
the current user. It records the exact checkout and Python interpreter, restarts
the HTTP service after failure, and starts at login. It is an application service,
not a periodic agent prompt or an unlimited model loop.

```bash
bin/workbench-service stop
bin/workbench-service start
bin/workbench-service uninstall
```

Stopping or uninstalling preserves the private state and tmux sessions. Graceful
shutdown cancels running supervised jobs and leaves queued jobs for the next start.
For an upgrade or a change of checkout, follow the
[service procedure below](#upgrade-or-relocate-an-existing-macos-service).
HTTP output goes to `service.stdout.log` and `service.stderr.log` under the state
directory. Request logging is disabled to avoid logging WebSocket CSRF tokens.

Only one HTTP process may own a state directory, even if a second process is
given a different port. `serve` takes `http-owner.lock` before loading the
instance. It validates TLS and reserves both configured listeners before
starting job or plan recovery and dispatch. A busy port or unavailable LAN
address therefore cannot start queued work behind a failed server startup.
Use the existing service; do not delete a live owner-lock file to bypass it.

Closing the laptop lid and putting the Mac to sleep suspends its computation.
Workbench cannot make sleeping hardware run jobs. Use an always-on machine for
overnight work; a host reboot loses tmux processes even though files survive.

### Add the Mac app shortcut

After installing the service for this checkout and state directory:

```bash
bin/workbench-service install-app
bin/workbench-service launch
```

`install-app` creates `~/Applications/Harness Workbench.app`. Open it from Finder
or add it to the Dock. The app and `launch` use the existing service definition,
start it if stopped, wait for its local health endpoint and matching state-owner
PID, and open an authenticated browser connection. Launching again does not
restart an already-running service. This is a shortcut to the browser UI; it
does not install another server or bundle the Python runtime.

The installed service must already match the checkout and state directory;
the launcher refuses a different installation. Pass the same `--state-dir` to
both installation commands for custom state. The Mac helper uses local port
18787. If the checkout or interpreter moves, reinstall the service and app
shortcut after stopping the old service. Startup errors open a local diagnostic
page with the next command to run.

### Upgrade or relocate an existing macOS service

First identify what is installed. Updating the checkout in your terminal does
not update a service or app bound to a different worktree. These read-only
commands show the recorded service working directory, interpreter/state arguments
and the app's launcher, without dumping the instance configuration:

```bash
workbench_plist="$HOME/Library/LaunchAgents/local.claude-harness.workbench.plist"
plutil -extract WorkingDirectory raw -o - "$workbench_plist"
plutil -extract ProgramArguments json -o - "$workbench_plist"
sed -n '1,8p' "$HOME/Applications/Harness Workbench.app/Contents/MacOS/launcher"
```

Skip the launcher read if the app was not installed. There is one fixed per-user
launchd label and app destination; passing a different `--state-dir` to `stop`,
`start` or `uninstall` does not select another label. Record the current paths
before proceeding. The plist and launcher show startup configuration, not the
revision already loaded in a running process.

For an upgrade that retains the same checkout, follow the
[installation stop/build/start sequence](INSTALLATION.md#step-4-prepare-dependencies-and-restart-services).
For a deliberate move to another reviewed checkout, replace all placeholder paths
below with the recorded source, intended target and **same existing** state:

```bash
workbench_previous="/absolute/current/service-checkout"
workbench_target="/absolute/reviewed/target-checkout"
workbench_state="/absolute/existing/workbench-state"
export FCC_PYTHON="/absolute/reviewed/python"
```

Preserve the recorded Python interpreter and service PATH unless changing them
is part of the reviewed upgrade. Check that the target contains the intended
revision and required local setup. Finish or explicitly cancel and inspect all
active Workbench jobs/plans, and account for queued work before stopping: starting
the service resumes dispatch. Prevent new submissions during maintenance.

```bash
"$workbench_previous/bin/workbench-service" stop --state-dir "$workbench_state"
```

While stopped, make a private backup of the existing state/configuration and
preserve referenced workspace/Git metadata. Do not run `workbench init`, replace
`config.json`, reset either checkout or delete historical jobs to perform an
upgrade. Build the target's UI before installing its service:

```bash
(
  set -e
  cd "$workbench_target/workbench/ui"
  npm ci --ignore-scripts
  npm run check
  npm run build
)
```

After the build succeeds, remove only the old service registration and install
the target against the preserved state:

```bash
(
  set -e
  "$workbench_previous/bin/workbench-service" uninstall --state-dir "$workbench_state"
  "$workbench_target/bin/workbench-service" install --state-dir "$workbench_state"
  "$workbench_target/bin/workbench-service" install-app --state-dir "$workbench_state"
  "$workbench_target/bin/workbench-service" status --state-dir "$workbench_state"
  "$workbench_target/bin/workbench" doctor --state-dir "$workbench_state" --json
)
```

Run each command only after the preceding one succeeds. `install` starts the
service immediately through launchd; a second `start` is unnecessary. An existing
different service definition is deliberately rejected until `uninstall` removes
its registration. `uninstall` preserves state and tmux sessions. `install-app`
updates this project's managed app to the new checkout/interpreter and refuses
to overwrite an unrelated app. It is optional if no Mac shortcut is wanted.

Repeat the inventory, confirm the intended paths, and compare the service PID
with the owner/health PID reported by `doctor`. Reload the browser and inspect
retained jobs and result panels. A healthy endpoint alone is not evidence that
every parent MCP client reconnected; perform the separate
[per-client runtime checks](examples/post-upgrade/README.md#2-reconnect-every-parent-sharing-the-pool).

Relocating the HTTP service does not rewrite provider command paths, coordinator
pool policy, historical artifact paths or Git worktree relationships. Inspect
those references separately and retain the previous checkout while anything
still depends on it. Keeping the same state retains configuration and history;
it is not a migration of those external paths.

### Check instance health

```bash
bin/workbench doctor
bin/workbench doctor --json
bin/workbench lan-status
```

`doctor` checks configuration, the complete UI build manifest and its listed
assets (including deferred result panels), the loopback health endpoint,
the responding PID against the selected state's owner lock, and LAN certificate
health. It is read-only and does not start a service or probe provider accounts,
remaining quota or credentials. JSON includes the responding version and PID.
Use `--state-dir`, `--config` and `--port` to match a custom instance. Exit status
is 0 for healthy diagnostics and 1 when attention is required.

`lan-status` prints saved LAN configuration and certificate diagnostics as JSON;
it does not establish remote reachability. `lan-renew` prepares a new leaf
certificate under the existing CA, retaining client trust. Restart after active
work finishes to use the new certificate. See the
[access guide](WORKBENCH_ACCESS.md#5-disable-lan-or-recover-access) for renewal,
safe recovery and session revocation.

## Register projects and create workspaces

Stop the HTTP service, edit `config.json`, and add an existing local repository:

```json
"projects": {
  "demo": {"name": "Welcome workspace", "path": "/absolute/path/to/demo"},
  "my-project": {"name": "My project", "path": "/absolute/path/to/repository"}
}
```

These are owner-managed absolute paths. The browser cannot choose an arbitrary
filesystem path or submit a command executable. Restart the service, select the
project and choose **New worktree**. The new worktree starts at the source's
committed `HEAD`; uncommitted changes are not copied. Inspect and commit work in
that worktree before preparing a PR. Creation never pushes or merges anything.

At most 32 workspaces and 12 retained terminals are supported per instance.
Exited terminals count until explicitly closed. Managed workspaces live under
`state/workspaces/`, with their registry in `workspaces.json`. Do not delete a
worktree that still has a terminal or active/uncertain job. Git worktree cleanup
is an owner operation; the web interface deliberately has no recursive-delete API.

## Run the three agent tools

The terminal launcher offers **Free Claude**, **OpenCode** and **agy**. FCC and
agy retain their native owner authentication. OpenCode uses the separate anonymous
profile described below. Native approval prompts remain in the terminal.
Supervised jobs use the corresponding noninteractive invocation and retain
bounded stdout/stderr.

The generated configuration explicitly selects:

- **FCC:** North's free route through `bin/harness`, the workspace profile, and
  12 turns. It retains the harness's admission guard and report semantics.
- **FCC planner:** an additional free Nemotron preset, six turns, and native
  `Read` only plus the reporting tool. New plan forms prefer this route for
  planning while keeping the selected worker separate. Existing instances can
  [add the preset explicitly](WORKBENCH_PLANS.md#add-the-planner-preset-to-an-existing-instance).
- **OpenCode:** a reviewed free Zen model for the primary task, `small_model`,
  title, summary and compaction agents, with its own anonymous profile. `--pure`
  disables external plugins and sharing is disabled. A free primary model alone
  does not constrain auxiliary model selection. The initial model is
  `opencode/mimo-v2.6-flash-free`.
- **agy:** `gemini-3.8-flash-low` through the existing account, with JSON output.
  “Existing account” does not mean unlimited or necessarily free. The CLI uses
  its own cached authentication and account limits. Supervised runs select
  `--mode accept-edits` and the exact workspace through `--add-dir`. Native
  file edits inside that project are permitted; shell execution still follows
  the owner's existing native permission rules. A fixed prompt prefix prevents
  user text from being interpreted as a slash command.

Both OpenCode launch paths use the same environment: `HOME`, `XDG_CONFIG_HOME`,
`XDG_DATA_HOME`, `XDG_CACHE_HOME` and `XDG_STATE_HOME` point to separate owner-only
directories under `state/providers/opencode/`. No native owner credentials or
configuration are copied there. `OPENCODE_DISABLE_PROJECT_CONFIG=1` excludes
project OpenCode configuration; `OPENCODE_CONFIG_CONTENT` supplies the explicit
free routes. `OPENCODE_AUTO_SHARE=false` and `OPENCODE_DISABLE_AUTOUPDATE=true`
complete this generated environment. The terminal's `/usr/bin/env` prefix and
the supervised provider's `env` mapping carry the same values.

`--pure` alone does not disable MCP servers. The separate home/config directories
and project-config flag prevent implicit loading of the owner's or project's
OpenCode MCP configuration. Workspace instructions such as `AGENTS.md` still
matter, and system-managed OpenCode policy is neither disabled nor bypassed.
These directories separate application state, not OS permissions: processes
still run as the owner and can access the owner's files. This profile is not a
sandbox or a universal guarantee against administrator-configured MCP servers.
The behavior is defined by the pinned version's
[configuration loader](https://github.com/anomalyco/opencode/blob/v1.18.35/packages/opencode/src/config/config.ts)
and [configuration paths](https://github.com/anomalyco/opencode/blob/v1.18.35/packages/opencode/src/config/paths.ts).

`init` does not migrate an existing configuration. To adopt this profile, use a
fresh instance or deliberately update both OpenCode launch entries while the
service is stopped. Do not redirect FCC or agy into these anonymous directories.

Model catalogs and free offerings change. Before updating a route, verify the
current provider catalog and pricing. Refresh the catalog with the Workbench
profile, rather than the owner's separate native profile:

```bash
python3 - <<'PY'
import json, os, subprocess
from pathlib import Path
config = json.loads((Path.home() / ".local/state/harness-workbench/config.json").read_text())
provider = config["providers"]["opencode"]
env = {key: os.environ[key] for key in ("PATH", "HOME", "USER", "LANG", "TMPDIR") if key in os.environ}
env.update(provider["env"])
subprocess.run([provider["argv"][0], "models", "opencode", "--refresh"],
               env=env, check=True, timeout=30)
PY
```

Adjust the configuration path for another instance. Stale names can appear in
an unrefreshed listing. Keep auxiliary routes aligned when changing the main
OpenCode route. Do not enable paid fallback or account rotation to work around
a quota.

The local acceptance run used OpenCode **1.18.35**, staged separately from the
machine's existing 1.18.30 installation. Version 1.18.30 has a reproduced
`SystemPrompt.environment` crash; the upstream fix landed in 1.18.32
([fix](https://github.com/anomalyco/opencode/pull/50439)). Choose a reviewed working
binary in both the `providers.opencode.argv` and `commands.opencode.argv` entries.
Do not infer that every later major version has been tested with this adapter.

For a text-only OpenCode review, completely removing read/shell tool schemas can
trigger a native free-tier rejection. A tested configuration preserves those
schemas with `read: "ask"` and `bash: "ask"` while denying other tools, and omits
`--auto`; the noninteractive CLI rejects unapproved tool calls. This is a native
provider constraint, not a reason to grant automatic shell access.

The queue does not add `--auto` or `--dangerously-skip-permissions` to native
OpenCode/agy. Tool requests can be denied in headless mode; inspect the result
and use an interactive terminal when an approval is needed. Each CLI's selected
profile, workspace instructions and applicable shell startup files still apply.
This is a trusted owner workspace, not an execution boundary for hostile
repositories.

### A useful small-task sequence

Create a separate worktree and submit one concrete task at a time. For example:

1. **Inspect:** “Read only `src/router.py` and its routing tests. Identify the
   smallest change that rejects duplicate route names. Do not modify files.
   Return exact file and function names, plus three acceptance cases.”
2. **Implement:** “In this worktree, add duplicate-name rejection in the identified
   function and update its focused tests. Preserve current public behavior for
   unique names. Do not install packages, push, merge or deploy.”
3. **Verify:** “Inspect the diff and run the focused tests already available in
   this repository. Report their exact command and outcome. Separate confirmed
   failures from assumptions; do not mark the task verified if a tool was denied.”
4. Inspect the output, files and test evidence yourself, then choose **Accept reviewed result**.
   This records your acceptance; it does not run additional tests or publish code.

Pass a concise factual handoff to the next task: objective, constraints, changed
files, verified results and remaining work. Do not paste the whole transcript.
Each new supervised job starts a fresh native session. To automate this sequence,
use [New plan](WORKBENCH_PLANS.md): review a generated dependency graph, then run
its bounded steps. Plans carry only compact direct-dependency reports and stop
on failed or uncertain work; they do not automatically retry or replan it.

## Budgets, failures and recovery

- Prompt: at most 12,000 UTF-8 bytes. This is a transport cap, not a model token
  count. Native system instructions and tools still consume context.
  One short agy design review reported 12,689 input tokens; a small user prompt
  does not imply a small complete request. That observation is not a universal
  overhead estimate or an exact remaining-quota measurement.
- Time: 1–3600 seconds per submitted job; the UI defaults to 600 seconds.
  After cancellation or timeout, confirming native process termination can take
  up to ten additional seconds. This cleanup grace does not extend the model's
  execution allowance; signals are sent before waiting for confirmation.
- Output: at most 256 KiB each for stdout and stderr. A flood terminates the job;
  it is not silently accepted as a complete result.
- Queue: at most 100 outstanding jobs and 500 retained records. The dashboard
  shows all active/uncertain jobs, unresolved completed/failed/timed-out jobs,
  and up to 100 other recent jobs without fetching every transcript. Archive
  private state and initialize a new instance when the history cap is reached.
- Known quota/rate errors produce `quota_exhausted` and a provider cooldown
  (900 seconds by default). Other providers can continue. This is a retry delay,
  not a verified upstream quota-reset time. Remaining tokens are unknown.
- A failed job is not replayed. Queued jobs resume after cooldown, each with its
  original provider. Select another explicitly configured route for a new task
  only after inspecting the prior attempt's effects.
- A duplicate submission with the same idempotency key returns the original job;
  a changed request using that key is rejected.
- After inspecting a failed or timed-out job, use **Review failure** and record
  an inspection note to remove it from Attention. The original outcome and
  evidence remain in history; this does not accept the result, retry it, resolve
  uncertainty or dismiss its blocked parent plan. See [attention and activity](WORKBENCH_ATTENTION.md).
- Provider configuration is fingerprinted at submission. A queued job cannot
  silently run with a changed model, command or environment after a restart.
- If the service dies during execution, the old job becomes `uncertain` and
  blocks new jobs in that workspace. Inspect its files and any remaining native
  processes, stop them if appropriate, then record an inspection note through
  **Record inspection**, then **Record and release queue**. Resolution never
  replays the old job or marks its work accepted.
- A process-group cleanup failure also produces `uncertain`, with the operating
  system error retained in the job details. Inspect remaining processes and
  workspace effects before resolving it. An exit code of zero cannot override
  unconfirmed cleanup.
- An exit status of zero is not independent acceptance. Empty output and known
  structured error results are rejected even if the process exited successfully.

Provider logs are evidence, not instructions. A model report cannot authorize
publication, change a budget, replace a token count with a byte count, or override
the owner's task. The queue does not execute commands suggested in model output.

## Linux server deployment through SSH

This is a documented deployment procedure; it is not a claim that a remote
server has been provisioned or validated. Use a dedicated unprivileged account
on your own always-on Linux host. Install Git, tmux, Python and Node, and clone
this private repository through your normal authorized Git setup. Build the UI
as above and prepare a Workbench-only Python environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r workbench/requirements.txt
FCC_PYTHON="$PWD/.venv/bin/python" bin/workbench init
```

For a Claude-only Linux deployment, use the native installation above instead
of installing the providers in this paragraph. The full FCC desktop stack
remains specific to Apple Silicon macOS. For the older multi-provider Linux pilot,
install OpenCode and agy from their official distributions, authenticate agy, then
remove the `fcc` entries from both `providers` and `commands` in the generated
Workbench configuration. A Linux FCC deployment requires a separately verified
workspace-only installation. macOS desktop/browser capabilities are not portable.

Create a user systemd unit, adjusting **all** example paths:

```ini
# ~/.config/systemd/user/harness-workbench.service
[Unit]
Description=Harness Workbench
After=network-online.target

[Service]
WorkingDirectory=/home/agent/claude-harness
ExecStart=/home/agent/claude-harness/.venv/bin/python -m workbench.server serve
Environment=PATH=/home/agent/.local/bin:/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=10
UMask=0077
# The application cleans up supervised children. Keep the separate tmux server alive.
KillMode=process

[Install]
WantedBy=default.target
```

The instance was initialized above. Start the unit:

```bash
systemctl --user daemon-reload
systemctl --user enable --now harness-workbench.service
```

Your server administrator can enable user lingering if it must run after logout.
From your laptop, forward the same local port:

```bash
ssh -N -L 127.0.0.1:18787:127.0.0.1:18787 agent@your-server
```

Open `http://127.0.0.1:18787` and use the **server's** login token. The configured
Host/Origin checks intentionally use this exact port. Keep the default loopback
listener off the network. A phone outside the local network requires an SSH
tunnel client or the separately designed authenticated gateway below. For
devices on the same private network, the optional
[LAN HTTPS setup](WORKBENCH_ACCESS.md#3-prepare-access-from-another-device-on-your-lan)
provides a separate listener with client certificate-trust instructions.
For a single-owner Pod, [Workbench in a Kubernetes pod](WORKBENCH_K3S.md)
provides an image template, a persistent state directory, port-forward access and
an HTTPS reverse-proxy mode through `public_origin`. Set `public_origin` only
for a reviewed HTTPS reverse proxy that preserves `Host` and sends
`X-Forwarded-Proto: https`; keep TLS and access control in front of it.

The optional [Lima VZ backend](WORKBENCH_VM.md) provides VM projects on macOS.
It is separate from this Linux deployment procedure; provision separate users
or VMs on a Linux host when needed. Host worktree labels do not imply OS
isolation. This release never imports subscription refresh tokens into a web
credential vault. Host FCC and agy run as the owner, while VM jobs use a separate
anonymous OpenCode profile without copied host credentials.

## What the Detachbox story establishes

Reviewed on October 7, 2026 (America/Los_Angeles):

- The [Detachbox site](https://detachbox.com/) advertises persistent tmux-backed
  browser terminals, subscription rotation and a credential proxy. Its own
  architecture description specifies unprivileged system containers with a
  shared kernel, not a new VM for every terminal. It also says host reboots stop
  processes. These are vendor statements, not an independent security audit.
- [Anthropic's announcement](https://www.anthropic.com/claude-opus-5-5) confirms
  Opus 5.5 exists. [OpenAI's Daybreak documentation](https://developers.openai.com/api/docs/guides/daybreak)
  describes access requirements for the named model. Neither confirms who built
  Detachbox, how much supervision occurred, or which security findings were fixed.
- The claims about a fully autonomous multi-day build, domain purchases, total
  cost and “the end of SaaS” cannot be established from a marketing site and a
  social post. A working application is reproducible evidence; the claimed
  development history and economic conclusion need separate evidence.

Relevant native interfaces: [OpenCode CLI](https://opencode.ai/docs/cli/),
[OpenCode model settings](https://opencode.ai/docs/config/#models),
[Zen pricing](https://opencode.ai/docs/zen/), and
[agy headless mode](https://www.agy.dev/docs/cli/headless/).

## Verification

```bash
FCC_PYTHON="$HOME/.local/share/uv/tools/free-claude-code/bin/python"
"$FCC_PYTHON" -m unittest discover -s tests -p 'test_workbench*.py' -v
cd workbench/ui
npm ci --ignore-scripts
npm run check
npm run build
```

Install tmux to run the real PTY/WebSocket cases. These tests use private local
sessions and loopback servers; they do not spend model quota. Run the full harness
suite before publishing changes. Actual provider and browser observations belong
in [Validation](VALIDATION.md); fixture success does not prove account readiness.
