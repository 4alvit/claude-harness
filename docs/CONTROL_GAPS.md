# Computer and service control: remaining gaps

This audit describes the local harness on 2026-10-02. It separates capabilities
already available to a terminal worker, missing adapters, account setup, and
operations that belong to Codex itself. Installed tools are not proof of a
successful task; [VALIDATION.md](VALIDATION.md) records the live checks performed
on this Mac.

This is a dated baseline. Since this audit, a durable coordinator queue, scoped
headless iframe/upload operations, and explicit Office conversion/recalculation
have been implemented. See [the coordinator API](COORDINATOR_API.md),
[headless browser](HEADLESS_BROWSER.md), and [Office delivery](OFFICE_DELIVERY.md)
for current behavior. The observations below preserve the original audit.

## What terminal Claude already controls

The worker can already read/write project files, run builds and shell commands,
inspect process output, and use normal local CLIs through `workspace`. `full`
combines that access with the desktop lease. Another unrestricted shell MCP
server would duplicate existing access. A working directory is not a filesystem
sandbox, and an independent subprocess does not attach to the user's existing
interactive iTerm2 session.

Peekaboo supplies application/window discovery, screenshots, Accessibility/OCR,
pointer and keyboard input, field values, menus, file dialogs, app launch,
graceful named-app quit/relaunch, window layout, Spaces, Dock operations, and
explicit text clipboard access. The user's iTerm2 permission diagnostic passed.
Clipboard reads are task-specific and bounded; diagnostics never read it.
Current native details are in [NATIVE_ACCESS.md](NATIVE_ACCESS.md).

The Chrome bridge supplies task-owned tabs and groups, navigation/history,
snapshots, form input, checkboxes, native selects, scrolling, and form submission.
Existing tabs require explicit handover and page access requires the site's
permission. Ownership can continue between runs. Public web search/fetch uses a
separate nonauthenticated adapter. Browser and research access do not share
cookies. See [the browser guide](../browser/README.md).

Structured artifact tools create and inspect basic PDF, DOCX, XLSX, and PPTX
files, read bounded spreadsheet ranges, and render PDF pages. Local Python/Node
work remains possible in `workspace` for a task requiring more than the narrow
artifact schema. Five local [skills](SKILLS.md) supply workflow instructions;
they grant no extra permissions or credentials.

Run profiles, exact `--only-tools` subsets, time limits, private evidence,
cooperative cancellation, and independent verifiers already provide practical
orchestration. Every harness launch supplies
the reviewed profile-specific `--model` explicitly (see [MODELS.md](MODELS.md)). A larger tool catalog does not
remove the free route's latency or make every model response reliable. Choose a
small task and verify its application result before handing over the next step.

## Concrete computer gaps

**Complex browser surfaces.** The Chrome adapter operates in the main frame and
does not currently traverse iframe/Shadow DOM boundaries, upload files, issue
trusted keyboard events, adopt popup-created tabs automatically, or expose
network/performance tracing. These need distinct implementations and fixtures.
Native UI can handle an explicitly authorized visible workflow when its normal
permissions allow it. It cannot be used to evade a denied URL, app, or account
permission. Earlier denials for controlling iTerm2 itself and opening
`chrome://extensions/` through CUA remain in force; no alternate helper was added
to work around them.

**Application-specific verification.** Generic input can save a dialog without
proving that the intended setting became active. The IGW project has internal
Tauri commands, not an already exposed public MCP/HTTP control API. A future
adapter should use the normal configuration path, read back nonsecret settings,
and separately verify gateway health, active transport, and fresh telemetry.
Until then, use the prepared GUI workflow and inspect each actual result. This
audit did not configure an IGW or send inverter control commands.

**Native observation limits.** Peekaboo's `verify_state` has returned `unknown`
on the owned demo because process/window identity could not be established.
That result is inconclusive. Inspect the same target with fresh `inspect_ui` or
`see`; repeating the preceding action is not verification. Apps with custom
rendering, secure fields, or rejected synthetic input need a concrete per-app
test. Screen Recording permission alone does not prove all input paths work.

**Office fidelity.** The structured artifact adapter does not recalculate
spreadsheet formulas, edit existing Office documents in place, or render
DOCX/PPTX layouts. Cached formula values can be stale. For an authorized task
that requires those results, select an actual rendering/recalculation tool and
verify its output; do not label a ZIP/XML inspection as visual acceptance.

**Named local workflows.** The macOS Shortcuts CLI is already available. Running
a reviewed shortcut needs its actual name/ID, defined input/output, and task
authorization. A narrow shortcut catalog could improve convenience later, but
there is no missing basic execution capability. Use `full` for shortcuts that
touch the shared desktop; `workspace` is enough for independent file conversion.

**Long-lived orchestration.** The runner manages bounded processes and cancels
its own workers. A durable queue, recurring scheduler, automatic human handoff,
and cross-machine execution are separate features. They are not created by
granting Accessibility. A future queue must preserve target ownership and
inspect an interrupted mutation before retrying it.

## Service access is independent of desktop permission

The local service adapters add a typed interface around public APIs and supported
CLIs. They need explicit hosts, account selection, credential references, and
target scope. Read tools and optional write tools belong to separate catalogs;
the `services-write` profile exposes selected mutation tools only when a concrete
task needs them. Availability of a write tool does not authorize unsolicited
messages, publication, or infrastructure changes.
See [SERVICES.md](SERVICES.md) for the actual setup commands and supported schemas.

The Codex environment inspected during this task exposed an installed Slack
connector catalog. That is not proof of a currently authenticated Slack identity
or all channel scopes. The GitHub plugin was reported unavailable under its
administrative installation policy; it was not enabled or bypassed. Separately,
the user's existing `gh` CLI account was authenticated and is an independent
supported interface. An Atlassian plugin was available but not installed.
Catalog searches did not expose callable GitLab, Terraform, Telegram, or IRC
connectors; this describes the current search results, not a universal claim
about every possible plugin.

The practical local integration paths are:

- **GitHub and GitLab:** selected `gh`/`glab` host/account sessions and bounded
  repository/project operations. A CLI login must be verified for the intended
  host and account. Local Git, a service API, and a Codex plugin are different
  interfaces; the absence of one does not imply the others are unavailable.
- **Slack:** a separately configured token for the intended workspace and
  permitted channels. Identity, membership, history scope, and permission to
  post must be checked independently. Codex's connected Slack session is not
  copied into FCC.
- **Confluence:** an exact Cloud or Data Center base URL, supported credential,
  and selected spaces/pages. Reading a page or creating a page does not imply
  arbitrary attachment, macro, administrative, or export access.
- **Terraform:** an explicit HCP Terraform/Enterprise API origin and selected
  organization/workspace. Credential-file presence is not authentication.
  Metadata/run summaries do not expose state, variables, plan JSON, or secrets,
  and do not authorize apply/destroy operations. Ordinary repository work with
  Terraform CLI remains a separately scoped shell task.
- **Telegram:** Bot API identity and selected-chat metadata, plus a separately
  exposed plain-text send tool. No update consumer, personal-account session,
  or conversation history is added. [MESSAGING.md](MESSAGING.md) documents the
  exact limits and user-account distinction.
- **IRC, if that is the intended service:** only offline prerequisites are
  checked. The network/server, account, channels, and intended presence are not
  inferred. A connection adapter and a selected history source remain missing.

No authentication claim should be derived solely from an environment variable,
configuration file, installed plugin, or tool catalog. Record the actual identity
probe and then a small authorized read against the selected target. A permission
error should identify the required account/scope step without dumping tokens or
searching unrelated credentials.

## Capabilities that do not transfer from Codex

Codex task/sidebar controls, its app management surfaces, internal computer-use
session, and connected-account authentication belong to that client. Claude can
use a separately configured public API/MCP or CLI where one exists, but these
private sessions are not exported by a terminal permission. OpenAI's portable
Claude Code developer plugin also distinguishes its portable tools from the
Codex-specific Platform connector.
[Portable plugin scope](https://developers.openai.com/learn/developers-codex-plugin).

Image generation is a separate service capability from screenshot understanding.
The public image API requires its own supported access and credentials; the FCC
free-model route does not provide the Codex image-generation tool or its account.
No session/token copying was implemented.
[Image API](https://developers.openai.com/api/docs/guides/image-generation).

The service credential references introduced here keep API secrets out of model
arguments. They are not a general secret-injection broker for arbitrary GUI
password fields. Such a broker would need an exact app/origin/field binding and
independent confirmation without returning the secret in screenshots, logs, or
MCP results.

macOS consent dialogs, Touch ID, secure login, and physical iPhone requirements
still involve the user. iPhone Mirroring can forward ordinary input to a connected
phone, but does not supply camera/microphone access through the mirror or replace
iOS signing/distribution. App Store/TestFlight and developer installation require
their respective supported flows. More cursor control cannot make an arbitrary
IPA link installable. [Apple iPhone Mirroring](https://support.apple.com/en-us/120421).

## Next acceptance steps

Finish each service's supported local authentication and exact target selection,
then run its identity check and one requested read. Keep messaging and publishing
tests on a specifically authorized disposable destination. IRC needs the service
meaning and selected server before connection work begins. No Telegram message
or IRC presence was created by the messaging implementation's tests.

For computer tasks, use the existing desktop/browser/office smoke fixtures before
testing a new application surface. The next adapter should solve an observed
failure in a real task, with a bounded schema and independent readback. Blanket
new permissions, duplicate shell servers, and copied client sessions do not
supply that evidence.
