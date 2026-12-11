# Task-owned headless browser

The optional `headless` profile lets a worker inspect and test a web app in a new
isolated Chromium session. It does not depend on the user's Chrome window,
extension, cookies or personal profile. Use the existing `browser` profile when
the task specifically needs an already authorized user tab.

This adapter takes the bounded snapshot/action approach from Microsoft's
[Playwright CLI](https://github.com/microsoft/playwright-cli). It uses the
[Playwright Node API](https://playwright.dev/docs/api/class-browser) directly so
that the harness can enforce its own origin policy, session ownership and exact
MCP tool subset. It does **not** expose the CLI's arbitrary evaluation, CDP attach,
authentication-state import or filesystem commands. The adapter is original
harness code; Playwright is an optional Apache-2.0 runtime dependency.

## Install the optional runtime

Run from the harness checkout. Node.js 20 or later and Python 3 are required.
Installation is explicit; a worker never invokes npm or downloads a browser.

```bash
npm --prefix headless ci --ignore-scripts
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.vendor/playwright"
node headless/node_modules/playwright/cli.js install chromium --only-shell
node headless/headless-mcp.mjs --check
bin/setup
```

`headless/package-lock.json` pins Playwright **1.66.0** and its package integrity.
The matching Chromium headless shell is installed under the ignored `.vendor`
directory. On Linux, provision Playwright's documented OS libraries separately;
see [browser installation](https://playwright.dev/docs/browsers). `bin/setup`
generates `mcp.headless.json` and includes the optional server in `mcp.full.json`.
Only selected servers are started for a run.

Set these variables in the process that launches the harness or shared
coordinator. A desktop client does not necessarily inherit the terminal's
exports; configure its MCP server environment explicitly and reconnect it.

- `PLAYWRIGHT_BROWSERS_PATH`: the absolute directory used during browser install.
- `HEADLESS_PLAYWRIGHT_ROOT`: optional absolute path to an existing **1.66.0**
  `playwright` package; default is this checkout's `headless/node_modules/playwright`.
- `HEADLESS_PYTHON`: optional Python executable for the private scoped-file helper;
  default is `python3` from the host's `PATH`.
- `CLAUDE_HARNESS_HEADLESS_ORIGINS`: required JSON array of one to eight exact
  HTTP(S) origins, for example `["http://127.0.0.1:5187"]`.

The launcher supplies the absolute workdir, private artifact directory and run
identity. Standalone adapter diagnostics do not need those task values.
`--check` actually starts and closes a fresh browser behind a deny-all proxy; it
performs no external site request. Discovery alone is not a browser readiness
check. The offline CI job runs this check after installing the pinned shell and,
when the self-hosted worker image does not carry the reviewed OS packages,
installs them with Playwright's `install-deps chromium` and checks again before
running the fixtures.

## Scope and ownership

The host owns the origin allowlist; workers cannot change it. An origin includes
scheme, hostname and port. `localhost` and `127.0.0.1` are different origins.
Paths, query strings, credentials, wildcards and fragments are invalid in the
allowlist. Add every necessary asset/API origin explicitly. Keep it narrow: an
allowed origin can serve any path, and allowed sites can have application-level
side effects. The task still needs to authorize the specific operation.

A shared coordinator's configured allowlist applies to all of its headless jobs.
It is host configuration, not a field that a worker or a skill can widen. To use
a different host policy, configure and reconnect that coordinator deliberately.
Do not put credentials or full authorization URLs in prompts or configuration.

Each adapter process creates its own browser, nonpersistent context and page.
It cannot attach to external browsers. Popups are closed, downloads are cancelled,
service workers are blocked and WebSockets are unsupported. Browser permissions
remain denied. The current implementation does not expose authentication import,
cookies, clipboard, developer tools, arbitrary JavaScript or generic HTTP calls.
Passwords cannot be filled through logged tool arguments. Password input values
are redacted in DOM snapshots; ordinary page text can still contain sensitive
content, so only use task-authorized sites.

A loopback proxy independently rejects HTTP destinations and HTTPS CONNECT
origins outside the allowlist. Chromium's loopback proxy bypass is disabled.
This matters because Playwright's request routing alone does not re-intercept
all [redirect hops](https://playwright.dev/docs/network): a redirect must not
silently widen the task's network scope. Playwright routing adds a second check;
WebSocket routing closes socket attempts. This is an application-level origin
boundary, not an OS sandbox, browser vulnerability defense, DNS-pinning service,
or authorization substitute for a server at an allowed origin.

Every completed action returns a new snapshot. Cancellation, stdio EOF, supported
termination signals and operation timeout close only the owned browser and proxy.
A closed session cannot be resumed. Starting a new run creates a fresh session;
never replay mutations merely to reconstruct a report. The existing Chrome
continuation flag does not continue headless state.

## Tools and compact context

The worker sees only the exact tools selected by the launcher. These six names
are available in the profile:

- `mcp__headless__headless_open`: navigate the owned page to an allowed URL.
- `mcp__headless__headless_snapshot`: read a bounded DOM slice, optionally inside
  a CSS subtree or iframe chain.
- `mcp__headless__headless_act`: click, fill, select, check, uncheck or press a
  permitted navigation key on an observed element.
- `mcp__headless__headless_upload`: upload one explicitly authorized regular
  workdir file of at most 5 MiB.
- `mcp__headless__headless_screenshot`: return a PNG of the fixed 1280×800 viewport
  plus its exclusive run artifact path; this tool requires an image-capable model.
- `mcp__headless__headless_close`: close the owned session.

Start with `headless_open`. Use returned `selector` and `snapshot_id` values for
an action; the adapter requires the exact observed document and DOM node, a
unique selector, and an unchanged semantic fingerprint before dispatch. An
identical replacement, same-URL reload, changed target or replaced frame
invalidates the snapshot. Retained references are released when a snapshot is
replaced, consumed or the session closes. Snapshot IDs are local to one session, not transferable between jobs.
After each action use the new snapshot ID. Each call is bounded by 20 seconds;
a timeout may occur after the app already received an action.

Snapshots default to 40 nodes, allow 1–100 nodes, and bound text to approximately
14,000 UTF-16 code units before JSON framing. Individual node text is capped at
300 characters. The scanner examines at most 12,000 elements. It returns
`has_more`, `next_offset` and `scan_limit_reached`; request a narrower subtree when
the scan cap is reached. DOM snapshots are textual evidence, not pixel evidence,
and this initial adapter does not traverse shadow roots. CSS selectors are
accepted as data; there is no caller-provided evaluation function.

Each session has a 256 KiB text budget, reserving 64 KiB before another operation
so its readback can fit. Images have a separate 8 MiB session budget and a 4 MiB
per-image cap. Exhaustion requires a smaller, explicitly scoped follow-up run,
not a wider context window. No browser manual is injected into every worker;
only the short `instructions/headless.md` capability contract is added.

## Example: test a local form

Create a task file with real selectors/values/acceptance criteria before launch.
For a local fixture on port 5187:

```bash
export CLAUDE_HARNESS_HEADLESS_ORIGINS='["http://127.0.0.1:5187"]'
bin/harness run --profile headless --model north \
  --workdir "$PWD" --task-file tasks/local-headless-form.md \
  --only-tools mcp__headless__headless_open,mcp__headless__headless_snapshot,mcp__headless__headless_act,mcp__headless__headless_close \
  --timeout 180 --max-turns 12
```

A suitable task body names the exact local app, says to fill its test form with
nonsecret fixture data, authorizes that submission, and requires the success text
to be observed before reporting. It should prohibit production submissions and
state what to do if authentication or a CAPTCHA appears. `north` is an explicit
reviewed route alias; availability still depends on normal model preflight.

For shared MCP delegation, use `harness_submit` with `profile: "headless"`,
`mode: "act"`, an explicit `only_tools` array, workdir, task, acceptance criteria
and idempotency key. A browser navigation can contact the application, so a
complete headless workflow uses `act`. Merely selecting `headless_snapshot` in a
new read job does not create a page. Upload and screenshot remain absent unless
the caller selects them. Keep the coordinator out of the worker tool catalog.

The following tool arguments illustrate a later step after discovery; replace
snapshot IDs and selectors with values actually returned by the live page:

```json
{"frame":["#billing-frame"],"selector":"#rates","limit":15}
```

An action in that same frame uses its latest snapshot:

```json
{"frame":["#billing-frame"],"snapshot_id":"RETURNED_ID","selector":"#save","action":"click","dialog":{"action":"accept"}}
```

Declare an expected dialog before triggering it. Prompt dialogs can include the
nonsecret `prompt` string inside `dialog`. Unexpected dialogs are dismissed to
avoid hanging the worker; the tool returns `UNEXPECTED_DIALOG` with readback.
That is an error to inspect, not a successful application outcome.

## Verification and troubleshooting

Run the offline guard/protocol checks with the normal test suite, or directly:

```bash
node --test headless/test_headless.mjs
```

Run real Chromium fixture acceptance explicitly after installing the runtime:

```bash
HARNESS_TEST_HEADLESS=1 node --test headless/test_headless.mjs
```

The fixture creates only temporary files and loopback HTTP servers. It exercises
fill/click readback, password redaction, stale snapshots, iframe actions, file
upload, confirm/prompt/unexpected dialogs, bounded pagination, screenshot output,
isolated simultaneous sessions, rejected outside origins and redirect targets,
popup blocking, owned cleanup, and MCP cancellation while navigation is pending.
Without the opt-in flag, real browser cases are reported as skipped; passing the
offline tests does not establish installed-browser readiness.

The Python wrapper in `tests/test_headless.py` runs both the adapter and fixture
lifecycle suites once, with the existing 120-second deadline. It streams merged
stdout/stderr in 16 KiB chunks into a private temporary `output.log`, capped at
8 MiB. Exceeding that cap fails the test; it never silently accepts truncated
output. Timeout, output overflow, abnormal leader exit and cancellation by
SIGTERM or Ctrl-C trigger cleanup of the owned process group, with a separate five-second bound for reaping the
direct child. Exit observation uses `waitid` with `WNOWAIT`, preserving the
leader until abnormal group cleanup even if descendants have closed their
output pipes. If ownership cannot be confirmed, no group signal is sent and
the check fails. Cleanup errors remain visible alongside the original failure.
Cancellation received during process creation or cleanup is deferred until the
owned process handle is available and group cleanup finishes. The first signal
is preserved, even if another stop signal arrives. The wrapper prints the
retained log location and restores both temporary SIGTERM and SIGINT handlers;
these controls belong to the Python test wrapper, not the production adapter.
An inherited output pipe does not extend the original deadline. This wrapper
requires the project's POSIX process controls: use Python 3.13+ on macOS or
3.11+ on Linux, as described in [development requirements](DEVELOPMENT.md#tests-and-acceptance).

Failures print the raw log path and at most 16 KiB of UTF-8-safe diagnostic
tail. An overflow log contains the bounded prefix, explicitly identified in the
error. Successful logs are removed. Failure logs remain under the system
temporary directory for inspection until the operator or runner removes them;
this is a per-run cap, not a global retention quota or automatic artifact upload.
Run `python3 -m unittest discover -s tests -p 'test_headless*.py' -v` to check the
wrapper and its timeout, output-limit and process-cleanup fixtures. Direct Node
commands above do not use the Python capture wrapper. This bounds parent-side
output retention, not total Node/Chromium or Pod memory; actual CI memory still
requires measurement.

- `MISSING_RUNTIME` / `UNREVIEWED_RUNTIME`: install the pinned package, or correct
  `HEADLESS_PLAYWRIGHT_ROOT`. An arbitrary newer version is deliberately refused.
- `MISSING_BROWSER` from `--check`: use the same `PLAYWRIGHT_BROWSERS_PATH` for
  installation and launch, and install the matching headless shell. On Linux,
  verify required system libraries. No Chrome extension reload is involved.
- `MISSING_SCOPE` / `INVALID_SCOPE`: configure exact origins in the host process.
  A worker must not solve this by changing host policy itself.
- `ORIGIN_DENIED` / generic navigation failure: inspect the intended URL and
  redirects. If the app legitimately needs another origin, the host must approve
  and configure it. A blocked asset or API can make an otherwise visible page
  incomplete; do not report success from the initial HTML alone.
- `STALE_SNAPSHOT` / `UNOBSERVED_TARGET`: take a fresh, narrower snapshot and use
  a selector actually present in it. Never guess a hidden target to bypass this.
- `PATH_ESCAPE`: use a regular file below the explicit workdir, under the size
  limit. The helper rejects symlinks, directories and special files, and pins
  every path component with directory descriptors. Screenshots are exclusively
  created below the pinned artifact root.
- `BROWSER_START_FAILED`: the pinned shell did not start, before any navigation,
  so no page action occurred. Run `headless-mcp.mjs --check` and fix the runtime
  installation above; do not retry the call as though it had dispatched.
- `BROWSER_OPERATION_FAILED` / `OPERATION_TIMEOUT`: inspect readback or preserved
  evidence first. A submitted action may already have changed app state. Timeout
  closes the session; a fresh session does not undo earlier changes.
- `OUTPUT_BUDGET` / `IMAGE_BUDGET`: narrow the task, snapshot subtree and tool set.
  The adapter does not silently reset evidence or extend the session budget.
- `SESSION_CLOSED`: start a fresh explicitly authorized task if still needed.
  Do not interpret reconnection as authorization to repeat an earlier mutation.

A screenshot proves what was rendered; a DOM snapshot proves what was observed
in the document at that step. Neither is independent acceptance of the overall
task. Keep the original run and report evidence for host-side verification.

Snapshot pagination reports `omitted_oversized_nodes` when individual DOM nodes cannot fit its bounds. At the 12,000-node scan cap, `scan_limit_reached:true` and `next_offset:null` mean incomplete coverage: narrow the requested subtree rather than looping forever. Actions retain private destination/form fingerprints and use the observed element handle; a changed destination or same-selector replacement invalidates the observation.
