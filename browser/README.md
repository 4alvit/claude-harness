# Chrome for Claude CLI

This module controls real Google Chrome tabs through a small MV3 extension. It
creates tabs and groups, changes group names, colors and collapsed state, opens
URLs, navigates back/forward, reads and scrolls pages, clicks elements, fills
ordinary text fields, selects options, checks controls and submits forms. Signed-in
sites continue to use the session in the selected Chrome profile. The CLI does
not need a remote debugging port or the Claude desktop application.

## One-time setup

1. Run this command in the terminal:

   ```bash
   ~/victron/claude-harness/browser/chrome-bridge install-host
   ```

   It registers only `com.victron.claude_harness` in the user's
   `~/Library/Application Support/Google/Chrome/NativeMessagingHosts/` directory.
   The installer refuses to overwrite an unrelated existing manifest or wrapper.
2. In Chrome, manually open `chrome://extensions`, enable Developer mode,
   choose **Load unpacked**, and select:

   ```text
   ~/victron/claude-harness/browser/extension
   ```

3. Verify the name **Claude Harness Browser** and its permanent ID:

   ```text
   opnbpgebbeleegjdoocpgefbiimmkago
   ```

   Pin its icon to the Chrome toolbar. Open the popup and click
   **Reconnect local bridge** if necessary.
4. Check the connection from iTerm2:

   ```bash
   ~/victron/claude-harness/browser/chrome-bridge status
   ```

   Expect `result.connected: true`. Having the files and an MCP `tools/list`
   response does not prove a connection to a live Chrome instance. The user
   installs the extension once; after source changes, click **Reload** for the
   extension.

On this Mac, the user loaded the extension and a live `fcc-claude` run verified
it: two tabs were created and grouped, the group name and color were changed,
and the result was independently read back from Chrome. See the
[validation record](../docs/VALIDATION.md). That run did not test DOM reading or
filling; site access permissions are separate.

Version **1.2.0** adds `browser_snapshot` mode `interactive`, operation-compatible
rows and bounded autocomplete readiness, plus local context and occlusion checks.
After installation, reload the extension and check `browser_status` for version
`1.2.0`, `capabilities.interactiveSnapshot` and
`capabilities.autocompleteReadiness`. The 17-tool catalog and extension ID are
unchanged. See [observation and action guards](../docs/BROWSER_EFFICIENCY.md).
These source changes require fresh installed-extension validation; historical
checks below do not establish that an already loaded extension was updated.

Version 1.1.0 introduced the five additional page tools, bringing the catalog
to 17. A catalog response alone did not prove that Chrome had loaded the
corresponding extension. The earlier tab/group test also did not validate
these page actions.

After the user's reload and a grant for the local fixture origin, a later real
FCC run verified DOM fill, select, checkbox, submission, click and scrolling.
The fixture server independently confirmed all values and exactly one submission.
History navigation remained unavailable in the inactive fixture tabs; the
observed limitation and partial acceptance are recorded in VALIDATION.md.

One endpoint serves one Chrome profile at a time. Do not enable this extension
in a second profile simultaneously: its host will refuse to take over another
host's live socket. Close or disable the extension in the first profile, then
click **Reconnect local bridge** in the second. Incognito is unsupported.
Restarting Chrome clears task ownership, so restored tabs must be adopted again.

## Sessions and tab ownership

`browser_status` returns the current task's session. The runner supplies it
through `CLAUDE_HARNESS_RUN_ID`; a manually started server accepts
`--session task-name`. Without either setting, each connection gets a new random
session name.

Each new tab automatically joins the `Claude <session>` group or the
`groupTitle` chosen by the task. Opening another tab with the same group name in
the same session reuses an existing group whose tabs all belong to that task.
New tabs open in the background by default. `browser_activate` with
`focusWindow:true` explicitly brings Chrome to the foreground.

`browser_tabs` lists owned tabs by default; `scope:"all"` shows other tabs'
titles and URLs for discovery. Reading these requires the standard `tabs`
permission, which the extension explicitly declares. The tools cannot close,
edit, regroup or read the DOM of a tab that belongs to another task or the user.

To continue working with the owned tabs of a finished task, launch the next
browser/full run with `--continue-browser FINISHED_RUN_ID`. Add
`--context-from FINISHED_RUN_ID` when the new task also needs the previous task
and structured report as historical context. This preserves browser ownership
while starting a fresh Claude session; it does not resume old observations.
Call `browser_tabs` to inspect the actual current state.

Use the extension popup for an explicit transfer to a different task or when
ownership was lost after an extension reload or Chrome restart. Start the new
task and call `browser_status`, select the intended tab in Chrome, open the
extension, choose the session and click **Give this tab to the selected task**.
The previous task then loses access to that tab. There is no tool for silently
taking ownership of unrelated tabs.

## Page access

Creating tabs and groups or navigating does not require access to every site.
The manifest has no `host_permissions`; no site access is granted on installation.
For DOM access, choose one of these methods:

- Click the extension icon on the intended tab. Chrome grants temporary
  `activeTab` access until the tab closes or navigates to a different origin.
- Click **Allow page access on this site** in the popup. Chrome shows its
  standard permission request for the current origin only. This is useful for
  repeated work with `http://localhost:5173` or a specific service.
  **Remove this site's saved access** revokes the saved permission.

`optional_host_permissions` contains HTTP/HTTPS patterns that allow individual
site permission requests; those patterns do not themselves grant access to all
sites. `browser_status` lists permissions already granted. The API does not
expose cookies, browsing-history enumeration, `debugger`, arbitrary JavaScript/eval, file uploads or
password values or password filling.

`browser_snapshot` waits up to four seconds for loading, then returns the main
document's text and element IDs. Omitted `mode` or `mode:"full"` retains general
reading with up to 20,000 text characters. `mode:"interactive"` returns viewport-intersecting
text nodes up to 6,000 characters and up to 200 viewport-intersecting targets.
Partly visible text nodes can include offscreen text; this is not a pixel-level
transcription. Both views are
bounded: inspect `truncated` and `textTruncated`. Rows list
`supportedOperations`; use an operation compatible with the observed target.
This is an execution constraint, not authorization to perform the operation.

A snapshot following an ARIA combobox fill can wait briefly for visible,
enabled options in its `aria-controls`/`aria-owns` list. The observation budget is
200 ms; transport and browser scheduling can add elapsed time. `readiness`
reports `condition`, `status` and `waitedMs`. The latter is zero without readiness
polling; otherwise it measures elapsed snapshot observation, including
browser/transport overhead. Status is `ready`, `timeout`,
`target_changed`, `document_changed` or `not_applicable`; internal `waiting`
results are polled by the controller. The wait never repeats the fill. Visible
options do not prove they match the new query or that the task succeeded.
 Verify the snapshot URL. Actions use
`snapshotId` plus `elementId`; take a new snapshot after one action, navigation,
a change in an element's purpose, or two minutes. `browser_fill` returns
`valueMatchesInput` without returning the field's contents. This checks the
immediate value; verify application validation or persistence separately.
Snapshots do not read text input values. They do include checkbox state,
select-option labels/values, native validity flags and document scroll position.
Option output is bounded to 100 per select and 200 per snapshot; truncated or
unsupported options cannot be selected by guessing their value. This MVP does not cover Shadow DOM,
iframes, canvas or complex actions requiring trusted input; use desktop UI
control for those cases.

Visible page text and URLs reach the selected model provider as ordinary tool
results. Do not put secrets in `fill` or URLs. Page access permission does not
authorize sending a message, purchasing, installing or changing a service:
the user's original task must authorize that operation.

## Page actions and navigation

- `browser_history` requests back or forward once in an owned tab. It does not
  enumerate browsing history. Verify the resulting URL; crossing to a different
  origin can revoke temporary page permission. `NO_NAVIGABLE_HISTORY` means
  Chrome has no eligible entry in the requested `direction`: history may be empty,
  or Chrome may be skipping entries. Observe the current tab and do not repeat
  the same history request. The harness does not attempt a fallback or bypass
  Chrome's navigation policy.
- `browser_scroll` uses a fresh snapshot to scroll the document by 1–2000 pixels
  (600 by default). An optional observed `elementId` instead selects its nearest
  scrollable container. The result reports before/after positions; obtain a new
  snapshot even when the page is already at the edge.
- `browser_select` selects an enabled option in a native single-select using
  an exact option value exposed in the snapshot. Custom dropdowns and
  multi-select controls require a different supported interaction. Selecting the
  current value does not fire another change event.
- `browser_check` sets a native checkbox or selects a radio button. Matching
  state is left alone; choose another radio option to clear the current one.
  Event handlers can change the result, so verify the returned state and the app.
- `browser_submit` requests submission of the form associated with an observed
  ordinary field or submit button. It preserves native validation and the exact
  submit button's semantics. It does not emulate a trusted Enter key. A
  field target uses the form's default action without a submitter; prefer the
  actual submit button when the form offers multiple actions. A
  `submitEventObserved` result confirms an event, not a successful server write;
  validation can also prevent that event entirely. Password, file, reset and
  image controls are not accepted as form targets.

History navigation has a confirmed limitation in this Mac's live validation with
Chrome 154.0.8037.93 and extension 1.1.0: back failed in an inactive, task-created
tab after a DOM link click, and also in a fresh inactive tab after only an explicit
`browser_navigate`. Forward was unavailable after the failed back request. Do not
assume that a successful navigation creates an entry usable by `browser_history`.
Chromium deliberately treats extension `tabs.update` navigation as
[renderer-initiated navigation](https://github.com/chromium/chromium/blob/main/chrome/browser/extensions/api/tabs/tabs_api.cc#L2723-L2739).
Its [history intervention](https://chromium.googlesource.com/chromium/src/+/refs/heads/lkgr/docs/history_manipulation_intervention.md)
can skip entries created without user activation. This is consistent with the
observed failures; the tabs API does not expose which entries it skipped, so the
error does not claim a specific internal cause.

All page mutations require a fresh snapshot and granted page access. Pending
navigation blocks a mutation; a different URL at script dispatch also blocks it.
Snapshots bind the target's identity, associated form and exposed select options,
so changed controls require another observation. They also compare bounded
nearby noneditable text, without reading sibling input values, and reject
covered/offscreen targets before non-scroll actions. Scroll explicitly and take
a fresh snapshot when necessary. These checks do not establish complete form
semantics or independent task success. Trusted keyboard events,
screenshots, file uploads and downloads are not exposed by this extension.
The `full` profile also offers separately scoped native desktop tools for tasks
that need them; a tool's explicit access denial must not be bypassed through
another interface.

## MCP connection

The runner uses server name `chrome` and command
`browser/browser-mcp --profile control`. `--profile observe` allows only
`browser_status`, `browser_tabs` and `browser_snapshot`. The harness launcher supplies the selected backend/model and exact tool subset.
Use an explicit reviewed model for FCC runs; native Claude uses its own selected
model and authentication. A plain CLI launch without the generated MCP profile
does not configure this connection.

To diagnose the connection without a model:

```bash
cd ~/victron/claude-harness
browser/chrome-bridge call browser_open --session example-task \
  --arguments '{"url":"https://example.com","groupTitle":"🧪 Claude smoke","color":"cyan"}'
browser/chrome-bridge call browser_tabs --session example-task
```

Use `browser_close` only for IDs returned for that session. The module does not
automatically delete tabs when a task ends; they remain available for inspection.
See the [ready-to-run smoke scenario](examples/tab-groups.md).

## Reliability and validation

Chrome launches the native host, which accepts only this extension's origin and
does not listen on TCP. The CLI connects to a Unix socket in a directory with
mode 0700, sending a random token from a file with mode 0600. The token is never
included in tool results or sent to the extension or model. Extension operations
run sequentially. These controls restrict access between local clients; they do
not sandbox processes running as the same macOS user with access to that user's
files.

A request expires after 25 seconds. When the CLI disconnects, the host cancels
pending work; the extension checks for cancellation before each subsequent
mutation. A Chrome operation already dispatched may finish after disconnection.
When `retrySafe:false` is returned, observe the result before acting again and
never retry blindly. A partially created tab remains owned by the session so it
can be recovered.

```bash
python3 -m unittest discover -s tests -p 'test_browser*.py' -v
```

The tests cover a real local socket and Native Messaging framing,
authentication, cancellation on disconnect, observe restrictions, protection
against taking over a live socket, idempotent installation and refusal to modify
unrelated files. Mock Chrome API tests cover tabs, groups, ownership transfer
and cancellation. Passing these tests alone does **not** prove a successful UI
smoke test; run that separately after loading the extension.

The DOM contract suite additionally checks select/check idempotence, scroll
state and containers, native form validation and submitter semantics, stale
targets and preservation of password secrecy. It runs against local DOM-shaped
fixtures, not the user's Chrome, so live site verification remains a separate step.

Official implementation references:
[Chrome tabs](https://developer.chrome.com/docs/extensions/reference/api/tabs),
[tabGroups](https://developer.chrome.com/docs/extensions/reference/api/tabGroups),
[Native Messaging](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging),
[activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab)
and [optional permissions](https://developer.chrome.com/docs/extensions/reference/api/permissions).
DOM action behavior follows the standard
[form requestSubmit](https://developer.mozilla.org/en-US/docs/Web/API/HTMLFormElement/requestSubmit),
[element scrollBy](https://developer.mozilla.org/en-US/docs/Web/API/Element/scrollBy)
and [select value](https://developer.mozilla.org/en-US/docs/Web/API/HTMLSelectElement/value)
APIs.
For separate page development, Chrome DevTools MCP can also
[connect to an existing Chrome 144+ session with explicit permission](https://developer.chrome.com/docs/devtools/agents/get-started/configuration).
Our browser profile uses the extension APIs needed to manage actual tab groups.


## Browser acceptance

`acceptance.cjs` loads the actual MV3 background, controller, isolated content
script and popup in a fresh Chromium profile. The 21 scenarios exercise tab and
group ownership, observe-only denial, real form snapshots and edits, wrapping
labels, stale DOM identity, scrolling, privileged-URL rejection and cleanup.
They also cover compact observations, editable-content exclusion, oversized
context, covered/offscreen controls, operation compatibility and autocomplete
readiness. See [measured results](../docs/BROWSER_EFFICIENCY.md#local-measurements-on-23-october-2026).
The production extension files are hashed into the evidence.

Only the native messaging transport is synthetic: a temporary extension copy
replaces `connectNative` before background startup. It never connects to an
installed native host. That copy grants access only to a disposable loopback
fixture. It uses no existing browser profile, signed-in account or real website.
Unexpected external requests fail acceptance; traces and failures are retained.
Native protocol unit tests remain separate and mandatory.

The shared CI inventory contains current Chromium on Linux, Windows and macOS,
plus three pinned browser generations per system for full acceptance (nine
targets). With `CI_HOSTED_RUNNERS_ENABLED=false`, PRs and pushes select the single
current Linux target; scheduled and manual runs select all three Linux generations.
Windows/macOS are explicitly omitted while hosted minutes are unavailable. With
hosted runners enabled, ordinary runs select three OS targets and extended runs
select all nine. The required gate certifies only the selected scope. See
[scope and acceptance rules](../docs/BROWSER_COMPATIBILITY.md#hosted-budget-and-selected-acceptance).
Firefox/WebKit and branded Chrome are excluded because this harness tests
Chromium extension side-loading; it does
not claim those engines support this extension. Isolated Playwright locks under
`tools/browser-compatibility/` preserve the historical browser generations.

To reproduce one target after installing its locked Playwright dependencies and
browser, set `CI_PLAYWRIGHT_MODULE` to its absolute `node_modules/playwright` path,
`CI_BROWSER_ENGINE=chromium`, `CI_BROWSER_DIAGNOSTICS` to an empty evidence
directory, and `CI_BROWSER_EVIDENCE` to a JSON path inside that directory, then run
`node browser/acceptance.cjs`. Never point the harness at a personal profile.

The `CI gate` job requires native-core, fixtures, extension acceptance and
[Workbench browser acceptance](../docs/BROWSER_COMPATIBILITY.md) to succeed;
no missing, failed or skipped browser row is converted into a pass.
