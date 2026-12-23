# Native, Chrome and application capability details

The native catalog observations in this guide were checked on 2026-10-01.
For current exact-tool routing, coordinator modes, skills and recipes, start
with [capability planning](CAPABILITIES.md). Actual compatibility is determined by `tools/list` from the
local Peekaboo **4.5.0**, not by documentation for its current development branch.
This research used only MCP startup, `initialize`, and `tools/list`: it did not
read personal tabs, the clipboard, application content, or account data.

Every launch explicitly pins a reviewed free model selected for the exact tool requirements and profile;
see [model routing](MODELS.md). A broader toolset does
not improve the model itself: keep long tasks divided into small steps, with time
limits and a verifiable result.

## Three independent kinds of access

1. **Native desktop:** Peekaboo discovers windows, reads Accessibility and OCR,
   captures screenshots, and interacts with macOS. This also works with apps that
   have no DOM, including the iPhone Mirroring window. The user has already
   verified iTerm2 permissions through `doctor`.
2. **Chrome:** after the extension is loaded, the browser bridge uses its API to
   manage tabs, groups, and pages. It does not need to move the shared pointer for
   every web operation.
3. **Application API:** an application exposes specific operations, such as
   saving an IGW connection or checking fresh telemetry. This API needs separate
   development and validation; GUI access does not create it automatically.

The harness profile determines which tools Claude can use. A tool being available
in Peekaboo does not mean it is exposed to a particular worker. See the
[README](../README.md) for current launch commands and [WORKER_CONTRACT.md](../WORKER_CONTRACT.md)
for the worker contract.

## Gaps closed in the second expansion

Compared with the original terminal worker, the harness now exposes these
additional operations through explicit profiles:

- Chrome history navigation, page/element scrolling, native select controls,
  checkbox/radio state, and validated form submission. Extension 1.1.0 publishes
  17 operations and reports its actual loaded catalog to diagnostics.
- Browser ownership continuity between finished runs, optional bounded historical
  context, recent-run listing, and cooperative cancellation of an owned worker.
- Exact `--only-tools` subsets for individual tasks. A live model ignored a
  prompt-only prohibition on closing its disposable tab; the narrowed rerun
  exposed only status/tabs/group_update and preserved the tab. Its result was
  independently verified, including the real CLI tool catalog.
- Desktop text clipboard get/set and graceful quit/relaunch of one exact app.
  Neither belongs in read-only observations. See [native access](NATIVE_ACCESS.md).
- Public search and page retrieval through the research profile, with source
  compatibility checks and bounded public-network access. This fills an observed
  gap: built-in WebFetch/WebSearch were absent from the tested bare CLI.

Files, shell commands, local artifact generation, named Shortcuts, and ordinary
CLI/API integrations are also available through workspace/full. The new
`artifacts` profile gives document tasks a smaller, structured interface without
granting Bash. It supports PDF/DOCX/XLSX/PPTX creation and inspection, bounded
spreadsheet reads, PDF page images, static diagrams and explicit Office
conversion/recalculation through an optional local backend. Office GUI control
and arbitrary conversion are not implied; see [Office delivery](OFFICE_DELIVERY.md).

Maintained local skill packs turn the existing tools into repeatable workflows
for office files, research, browser tasks, native apps, repositories, diagnosis,
review, simplification and diagrams.
Use `bin/harness skills` and repeatable `--skill NAME` for run or interactive
sessions, or select bounded `skills`/`recipe` fields in coordinator submissions. The runner records the instructions and hashes; adding a skill cannot
expand the tool profile. See [SKILLS.md](SKILLS.md) for the local format, examples,
and which Codex capabilities still require separate integrations.

Use the existing tool that gives the clearest verifiable result, and keep
desktop-affecting shell tasks under full.

Implementation and live validation are distinct. [VALIDATION.md](VALIDATION.md)
records which operations have actually run on this Mac; mocked tests do not prove
that every application or web page accepts synthetic input.

## Ready-to-use delegation examples

The orchestrator or the user can run these commands in iTerm2. The harness adds
the reviewed profile-specific model argument itself; the task prompt does
not need to repeat the model. These examples were not executed during research.

Open an application and verify its window:

```bash
~/victron/claude-harness/bin/harness run --profile desktop --prompt 'Open TextEdit. Use the window list and a fresh observation to verify that the app is ready. Do not create or modify documents.'
```

Inspect the state of a specific application:

```bash
~/victron/claude-harness/bin/harness run --profile observe --prompt 'Find the iPhone Mirroring window and read its connection state. Capture only that window if AX is insufficient. Do not click anything. Report if the window is absent.'
```

After connecting the Chrome bridge, create task tabs:

```bash
~/victron/claude-harness/bin/harness run --profile browser --prompt 'Open https://example.com/ in a new tab and place it in a blue group named "Claude: check". Verify the URL and group name. Work only with the tab you created.'
```

Inspect a project and identify its standard checks without desktop access:

```bash
~/victron/claude-harness/bin/harness run --profile workspace --workdir ~/victron/inverter-desktop --prompt 'Read the project instructions and package.json. Report the exact TypeScript check and build commands available in this project. Do not run installation, build, or mutating commands.'
```

To perform the build, replace the task with an explicit instruction to run the
selected check and specify whether dependency installation is allowed.
`--workdir` sets the working directory; it does not isolate the filesystem.
`workspace` does not hold the shared desktop lock, and its contract prohibits GUI
control through Bash. Use `full` for a combined task and describe both sets of
authorized changes explicitly.

`/usr/bin/shortcuts help`, `list --help`, and `run --help` were checked locally.
The command is available. No personal shortcut names were listed, and no shortcut
was executed. Syntax for a future explicitly authorized task:

```bash
/usr/bin/shortcuts list --folder-name 'Claude Tasks' --show-identifiers
/usr/bin/shortcuts run 'REVIEWED_SHORTCUT_NAME' --input-path '/ABSOLUTE/PATH/input.txt' --output-path '/ABSOLUTE/PATH/output.pdf'
```

The `Claude Tasks` folder and the shortcut name in the second example are proposed
conventions, not a claim that they already exist. Specify the real name or ID,
the reviewed behavior, and the permitted input and output in the task. A shortcut
may interact with applications: such a run requires `full` and the desktop lease,
even if the command looks like an ordinary CLI operation. `workspace` is enough
for independent file conversion.

Desktop/full exposes `clipboard` with explicit text get/set; full also has Bash.
For example, a task can request copying supplied nonsecret text. Reading the
clipboard exposes its contents to the model, so it is never a diagnostic or a
prerequisite for typing. Responses are bounded to 32,768 text characters and
nontext payloads are removed. The native `prefer` argument is a format preference,
not a strict guarantee of clipboard representation. This is not a secret broker.

## What the installed Peekaboo already provides

**Observation and precise verification.** `app/list`, `window/list`, `menu/list`,
`dialog/list`, `inspect_ui`, `see`, `image`, and `permissions` provide different
levels of detail about one target. Read AX first, then capture the specific window
if needed. `verify_state` checks 1–8 conditions on a window and its elements:
existence, window bounds, field value, enabled state, or selection. It does not
change focus or repeat an action. Its outcomes are `satisfied`, `unsatisfied`, and
`unknown`, with a 10-second limit and a requirement for stable observations. This
provides stronger evidence than a fixed pause after Save: a tool exit code does
not prove that saving succeeded.

Local check on 2026-10-01: `space/list` and `dock/list` returned without errors.
`verify_state/window_exists` on the test Demo app, using both its name and exact
PID, returned `unknown`: Peekaboo could not establish complete application
enumeration or process generation. This proves neither absence of the window nor
successful verification. In that situation, inspect the same target through
`inspect_ui`/`see`; do not repeat the preceding mutation.

**Input.** In addition to mouse and keyboard operations, `set_value` and `action`
provide Accessibility operations, and `paste` supports text delivery. With an
exact target window, `paste` can deliver text without changing the clipboard.
An indeterminate outcome means that a text prefix may already have reached the
field. Pasting a file or the current clipboard receives no reliable application
acknowledgment, so a fresh observation is mandatory. Use explicit text,
`window_id`, and an exact `app`/`pid`; never replay the request blindly. These
semantics were confirmed against the local catalog; see the general model in
[Peekaboo MCP](https://peekaboo.sh/MCP.html).

**Applications and URLs.** `app/launch` starts an application; `app/open` accepts
`openTargets` containing URLs or paths. Cold launch, opening a target, and starting
a new instance require `foreground:true`. For an ordinary link, specify the
intended application and exact HTTPS URL. Custom URL schemes can trigger actions;
allow only the schemes actually needed by the task. Desktop/full also permits
graceful quit/relaunch when the task calls for it, using one exact `name` selector
(application name, bundle ID, or `PID:<positive integer>`). Force/all operations
remain rejected. Relaunch must use `foreground:true`; unsaved-document dialogs
still need a fresh observation and a task-specific decision.
[App documentation](https://peekaboo.sh/commands/app.html).

**Windows and desktops.** `window` supports move, resize, set-bounds, minimize,
restore, maximize, focus, and close. Prefer `window_id` for reliable targeting,
then observe again after geometry changes. `space` supports list, switch, and
move-window; switching and moving with follow change the desktop visible to the
user. `dock` supports list, launch, right-click, hide, and show. A dedicated window
and tab group are more useful for repeatable tasks; reserve Space switching for
a profile specifically intended to organize the workspace.
[Window](https://peekaboo.sh/commands/window.html),
[Spaces](https://peekaboo.sh/commands/space.html).

**File dialogs.** `dialog/file` can choose a path and filename in
NSOpenPanel/NSSavePanel and press the selected confirmation button. This can read,
upload, overwrite, or save a file; it does more than enter text. It requires
foreground access. The task must name the exact permitted file or directory, and
the result must be checked after Save. System dialogs and web page dialogs are
separate surfaces.
[Dialog documentation](https://peekaboo.sh/commands/dialog.html).

**Clipboard.** Native MCP provides get, set, clear, save, and restore. Reading may
expose an accidentally copied password to the model, while clear/restore change
the shared clipboard. Do not automatically include clipboard access in the
observation profile. For text transfer, prefer explicit `paste/text` or a local
secret broker. Newer documentation describes a separate clipboard-read policy;
do not assume that TCC Screen Recording/Accessibility grants it automatically.
Do not apply the newer `clipboard/status` action to local MCP 4.5: that action is
absent from its catalog.
[Clipboard documentation](https://peekaboo.sh/commands/clipboard.html).

## Chrome: tab groups and page content

Groups are a separate browser capability. `chrome.tabs` creates and groups tabs,
while `chrome.tabGroups` controls a group's title, color, collapsed state, and
position. Each worker should own its created tabs and group; an existing tab must
be handed over explicitly. IDs are valid within a browser session and are not
permanent bookmarks.
[Tabs API](https://developer.chrome.com/docs/extensions/reference/api/tabs),
[Tab Groups API](https://developer.chrome.com/docs/extensions/reference/api/tabGroups).

DOM access requires separate permission. `activeTab` grants temporary access after
the user invokes the extension; changing origin ends that grant. An explicitly
permitted origin is convenient for repeatable runs. Chrome requires a user gesture
for `permissions.request`; a local CLI cannot simply declare access granted.
Tab organization and permission to read pages must not be treated as one grant.
[activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab),
[Optional permissions](https://developer.chrome.com/docs/extensions/reference/api/permissions).

Native Messaging connects the extension and a local process through stdio. Its
manifest permits a specific extension origin; the host path must be absolute on
macOS. The protocol measures UTF-8 message length in bytes, not characters, and
limits host-to-Chrome messages to 1 MiB. It suits small commands and responses;
long page content must be bounded. A website tab must not gain the ability to send
arbitrary commands to the local host.
[Native Messaging](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging).

A second diagnostic path is the installed Peekaboo `browser` tool over Chrome
DevTools MCP. The local catalog provides status/connect, pages, navigation,
snapshot, fields, clicks, console/network, upload_file, and performance_trace.
It has no tab group API. `connect` requires separate Chrome remote-debugging
approval. Page IDs and element UIDs are bound to the MCP session and observation
freshness; obtain them from that session's results. `call` includes
`evaluate_script` and should not be exposed merely to support ordinary forms.
This is a useful future profile for debugging your own web app, separate from the
everyday Chrome bridge. Documentation on main may already refer to another Chrome
DevTools MCP version, so check arguments and versions against the installed catalog.
[Peekaboo browser](https://peekaboo.sh/commands/browser.html).

## Next improvements in reliability

The items explicitly marked implemented are available now. Other items are
possible future work and do not imply installed adapters or authorization.

- **IGW adapter.** `inverter-desktop/src-tauri/src/lib.rs` contains Tauri commands
  for configuration and gateway connections. This is internal application IPC,
  not an existing external HTTP/MCP API. A useful next step is a narrow local
  adapter that validates fields, saves through the application's normal storage
  mechanism, reads back nonsecret settings, and verifies fresh telemetry. Do not
  edit the encrypted store externally or combine connection configuration with
  inverter control commands. The GUI remains an available verification path.
- **Secrets by reference.** The worker receives a secret's name; a local broker
  inserts it only into the permitted field or connection and returns confirmation.
  It does not return the value through MCP, logs, or the JSON report. Until such
  a broker exists, a masked field on screen does not by itself protect a password.
- **Named actions.** Shortcuts can export PDFs, convert files, and perform actions
  in supporting applications. Apple provides `shortcuts run` with input/output
  paths. Expose specific names and typed arguments to Claude; arbitrary shell
  access is not necessary just to run a reviewed shortcut.
  [Apple Shortcuts CLI](https://support.apple.com/en-gb/guide/shortcuts-mac/apd455c82f02/mac).
- **Task files.** Use separate inbox/outbox directories per run, bounded paths,
  type/size and SHA-256 checks, and inspection of a prepared file before sending
  it. Upload/import requires an explicit list of permitted files; access to a
  dialog does not authorize reading the user's entire directory tree.
- **Task queue and cancellation are implemented.** The durable coordinator
  reserves shared desktop ownership while allowing separate code workers.
  Persistent queueing, run listing, cooperative cancellation and browser
  continuation are available; connected coordinator clients advance queued
  dispatch. Live execution ownership is retained after uncertain process loss.
  See [coordinator API](COORDINATOR_API.md). After interrupting a save or
  installation, inspect the actual state first; an automatic retry can duplicate
  the action.
- **Consistent results.** Save status, actual changes, evidence, the required next
  step, and enough state to continue. An independent verifier helps distinguish a
  confident model response from an observed result.

## Portability limits

`fcc-claude` can call local MCP servers; Claude Code documents stdio/network MCP
connections and separate authentication. However, Codex tool sessions, its
internal `cua_repl`, built-in connector tokens, and task-creation UI are not an
exportable local server for Claude. For Google, GitHub, and other services, connect
a supported API/MCP with its own authorization or delegate a specific browser
step. Do not copy internal cookies or tokens from another client.
[Claude Code MCP](https://code.claude.com/docs/en/mcp).

Codex task/sidebar controls and its private browser session remain client features.
Public MCP servers and ordinary CLIs can be configured separately for Claude;
private client tokens cannot be transplanted. Image generation is also separate
from screen vision: an image-generation service needs its own supported API and
authorization. The free OpenRouter route is not an OpenAI image API credential.
Artifacts built with local Python/Node tools are already available in workspace.

The Chrome extension main-frame DOM interface does not include Shadow DOM, iframe traversal,
trusted keyboard events, native file uploads, automatic adoption of page-created
popup tabs, or browser network/performance tracing. The separate optional
[headless browser](HEADLESS_BROWSER.md) supports explicit iframe paths, uploads,
dialogs and screenshots in isolated task-owned sessions; it does not adopt
personal Chrome tabs or accounts. Native desktop tools can serve
an explicitly authorized GUI task, but cannot be used to evade a denied site or
tool permission. Dedicated integration work remains necessary for those APIs.

iPhone Mirroring forwards clicks, scrolling, and keyboard input to a connected
iPhone while it stays locked near the Mac. Touch ID, physical unlocking, and
camera/microphone access through mirroring remain platform limitations. GUI
control does not replace iOS app signing or make an arbitrary IPA link
installable. App Store/TestFlight and developer installation are different
workflows; the task must specify the intended distribution channel.
[Apple iPhone Mirroring](https://support.apple.com/en-us/120421).

A harness profile restricts exposed tools and arguments, but is not an isolated
virtual machine. A macOS app with Accessibility access can affect other apps
through their UI. Instructions, allowlists, and result checks reduce mistakes;
full isolation requires a separate user/test environment and separate accounts.
