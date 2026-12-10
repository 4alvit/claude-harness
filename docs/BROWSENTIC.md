# Optional Browsentic integration

The explicit `browsentic` profile connects a bounded native Claude or FCC worker
to [Browsentic](https://github.com/imshaikot/browsentic)'s existing, signed-in
browser. It complements the harness Chrome bridge and isolated headless adapter.
It is excluded from default setup and `full`; ordinary workers gain no tools,
instructions, npm dependency or Workbench JavaScript from this integration.

![Optional Browsentic execution and evidence boundaries](assets/browsentic-flow.svg)

## What is integrated

The adapter targets the published **Browsentic 0.9.2** npm package and exposes
seven reviewed text tools through server name `browsentic`:

- `browsentic_status`: inspect upstream connection status.
- `page_getPageInfo`: inspect the current page.
- `page_extractText`: read page text.
- `page_navigate`: navigate to an explicitly authorized URL.
- `page_clickElement`: click an observed target.
- `page_fillInput`: fill an authorized ordinary input.
- `page_scrollTo`: scroll to inspect more of the page.

The harness MCP names add `mcp__browsentic__`, for example
`mcp__browsentic__page_getPageInfo`. Discover the exact argument schemas from the
adapter; do not guess selectors or reuse observations after a page changes.
Only selected tools are permitted to the worker. The upstream full catalog,
dynamic code execution, CAPTCHA automation, secrets, file transfer, agent
launching and upstream prompt/resource catalogs are not exposed by this profile.

Browsentic's own extension also provides a side panel, a visible action timeline,
an element picker and Firefox support. Those are **upstream UI features**, not a
new harness Workbench panel. Upstream side-panel conversations use their own
orchestrator and approvals. They do not become harness jobs or inherit harness
acceptance, retry or scheduling rules. Upstream model/provider integrations are outside the reviewed seven-tool
harness surface.

## Install the optional runtime

Requirements: a supported harness Python, **Node.js 20+**, npm, and an open
supported graphical browser. Native Claude still needs only its own CLI and
account for inference; installing this profile does not require FCC, OpenCode
or agy. Linux needs a graphical browser session; this is not a headless CI driver.

From the harness checkout:

```bash
python3 bin/setup-browsentic
python3 bin/browsentic check
```

The installer uses the checked-in npm lock with `npm ci --ignore-scripts`, direct
npm registry access, and audit/funding requests disabled. It installs locally
under `browsentic/node_modules`. It does not run upstream `setup`, pair a browser,
change `~/.browsentic`, register a global MCP server or start a model. An offline
check establishes only local prerequisites, not browser access or a successful
model task.

Then, when ready to configure the browser, explicitly run upstream setup:

```bash
./browsentic/node_modules/.bin/browsentic setup --no-self-update
```

Keep `--no-self-update`: upstream setup otherwise checks for and can replace its
CLI with a newer release, which would invalidate this integration's version pin.
Follow the [upstream pairing guide](https://github.com/imshaikot/browsentic/blob/9c0892a457e86cf2a5c3d1f4a8eea7eeb0900632/docs/guide/install.md).
Review the extension's permissions and select the intended browser/profile.
Browsentic requests broader browser access than our per-origin Chrome extension,
including all-site access and additional Chromium permissions. Browser stores
can update the extension independently of the pinned npm bridge; a changed
extension must be requalified rather than assumed compatible from a version
string alone.

Configure **one** execution backend for this checkout:

```bash
# Native Claude installation:
python3 bin/setup --backend claude-native --profile browsentic

# Alternatively, an existing FCC installation:
python3 bin/setup --backend fcc --profile browsentic
```

Run `python3 bin/doctor --profile browsentic` and inspect its distinctions between
configuration, local adapter readiness and live browser verification. Do not
upgrade an installation used by running workers: follow the normal
[installation procedure](INSTALLATION.md#upgrade-an-existing-installation).

## First task: inspect, then act

Open a disposable local test page in the paired browser. Keep other Browsentic
clients and side-panel runs idle. Start with a small text-only task:

```bash
python3 bin/harness run --backend claude-native --profile browsentic \
  --model sonnet --workdir "$PWD" --timeout 120 --max-turns 6 \
  --only-tools mcp__browsentic__browsentic_status,mcp__browsentic__page_getPageInfo,mcp__browsentic__page_extractText \
  --prompt 'Inspect only the disposable test page already open in the paired browser. Report its URL, heading and one exact short quotation. Do not navigate, type, click, submit or change any settings. Report incomplete observations explicitly.'
```

For FCC, select `--backend fcc` and replace `sonnet` with an already configured,
reviewed text route. The adapter does not choose or activate a model, waive
pricing checks or provide a new free subscription.

For a subsequent action task, add only the required exact tool names and name
the authorized URL, target, input and expected observable result in the prompt.
For example, a local fixture can authorize filling its search field once and
reading the displayed filtered items. Independently check the values and result
before accepting the worker report. Clicking may itself save, delete or submit;
the absence of an upstream prompt is not authorization.

Through the shared coordinator, request profile `browsentic`, an explicit
`only_tools` list, an allowed workdir, bounded time/turn limits and an idempotency
key. Read tools support `read`; navigation/input/click/scroll require `act`.
This profile has no workspace editing tools. See [coordinator usage](COORDINATOR.md).

## Concurrency, approvals and timeouts

All harness Browsentic runs reserve the existing **desktop lock**, including
read-only runs. This serializes cooperating harness browser/desktop workers.
It does **not** lock out the human, an upstream side-panel conversation or a
separately registered MCP client. There is no per-task tab ownership or enforced
host allowlist in this adapter. Use a dedicated browser profile for test work
and keep independent controllers idle; use the existing [Chrome bridge](../browser/README.md)
when its task-owned tabs and per-site permissions are required, or
[headless](HEADLESS_BROWSER.md) for isolated automated tests.

Browsentic's external MCP endpoint has no side-panel approval channel.
An operation that upstream policy classifies as requiring confirmation is
refused. This integration preserves that refusal. It never sets
`guardrails.unattended` to `allow`, loosens site restrictions or translates a
refusal into a different operation. Existing owner policy still applies;
installation does not certify that an existing configuration uses defaults.

The first valid tool call starts upstream MCP, which can start its shared bridge
if absent. Merely listing the adapter catalog does not start upstream. The local
package and MCP server version checks do not attest to an already-running bridge
or the independently updated browser extension.

Each upstream exchange has a 25-second limit; first use includes initialization,
catalog verification and the tool call. Results are bounded to 64 KiB per call
and 256 KiB per session, with space reserved before dispatch. Closing the child
can take up to six seconds, plus reader cleanup. The adapter never automatically retries page
actions. A timeout, invalid response or lost connection may occur after a page
changed. Inspect the page independently before another run; stopping a local
MCP process does not undo a browser action. A fresh status response alone cannot
prove that the previous action had no effect. Harness retry/acceptance rules
continue to distinguish a failed process from verified task completion.

## Data and privacy

The bridge runs locally, but page text returned to a cloud model leaves the
machine through that provider. Existing subscriptions still have their normal
quotas and data policies. Browsentic's own voice input in Chrome uses Google's
speech service. This harness profile does not expose voice or screenshot tools.
Do not treat local transport, secret filtering or page-text fencing as proof
that arbitrary private page contents cannot reach a model.

The upstream [security model](https://github.com/imshaikot/browsentic/blob/9c0892a457e86cf2a5c3d1f4a8eea7eeb0900632/SECURITY.md)
uses the local OS account as its trust boundary. The adapter's small catalog is
not an OS sandbox. See also upstream
[MCP limits](https://github.com/imshaikot/browsentic/blob/9c0892a457e86cf2a5c3d1f4a8eea7eeb0900632/docs/guide/mcp-clients.md)
and [known limitations](https://github.com/imshaikot/browsentic/blob/9c0892a457e86cf2a5c3d1f4a8eea7eeb0900632/docs/guide/limits.md).

## Troubleshooting and removal

- **Local runtime missing:** run the explicit installer in this checkout.
  MCP invocation does not download packages or search for a global replacement.
- **Version mismatch:** restore the locked package with the installer. Review
  schemas and rerun tests before deliberately updating the pin.
- **npm connection blocked:** the installer removes proxy environment variables
  and supplies `proxy=direct` / `https-proxy=direct` for this installation. npm may
  warn that `direct` is not a URL; the proxy environment is also cleared and
  `NO_PROXY=*` is set. It does not edit
  your global npm configuration. Network failure is not retried indefinitely.
- **Browser offline:** open the intended browser, check the extension and its
  pairing using upstream UI. Local readiness is not a connection check.
- **Operation refused:** inspect the upstream reason and original user scope.
  Do not disable confirmation rules to make a task green.
- **Unexpected page or target:** stop other controllers and inspect the actual
  browser state. This profile cannot silently take ownership of a user's tab.
- **Timeout or uncertain result:** inspect effects before another attempt;
  no automatic mutation replay is provided.

To stop using the integration, select another harness profile and remove any
explicit external-client registration you created. After active users of this
checkout's adapter stop, its `browsentic/node_modules` directory can be removed
and recreated by the installer. Disabling/removing the browser extension and
upstream service is separate: follow upstream's uninstall instructions and
preserve any history you want. Do not delete shared `~/.browsentic` state merely
to remove this harness profile.

## Verification and provenance

The integration has synthetic protocol and profile tests; run:

```bash
PYTHONPATH=tests:lib python3 -m unittest test_browsentic_adapter test_browsentic_profile test_browsentic_install -v
python3 scripts/docs.py check
```

These tests do not establish real browser pairing, Firefox behavior, account
access or a model's task quality. A live qualification must separately record
the bridge/extension versions, chosen browser, exact task, observed effects and
independent acceptance. Source changes alone do not deploy the integration.

Upstream source and npm package: `imshaikot/browsentic`, npm version `0.9.2`, gitHead `9c0892a457e86cf2a5c3d1f4a8eea7eeb0900632`, Apache-2.0.
The [provenance record](../browsentic/source.json),
[notice](../browsentic/NOTICE) and [license](../browsentic/UPSTREAM-LICENSE)
identify the adapted tool schemas and locked package.
The npm lock records package integrity. The small harness adapter is separate
from upstream's browser extension and its independent agent runner.
