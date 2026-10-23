# Browser observation, action guards and measured efficiency

The Chrome bridge supports a compact interaction view, while the headless
adapter retains exact observed DOM identities. These are improvements to the
existing optional browser tools. They add no model service, account, runtime
dependency or browser capability to ordinary workspace tasks.

![Observe, validate, act once and independently check the result](assets/browser-action-cycle.svg)

## What was adopted from Jev

The source review examined [browser-use/jev-ultrafast at
1231850a](https://github.com/browser-use/jev-ultrafast/tree/1231850a0bf1a0c0341fe408ef1668dbbfdfac46).
Its useful patterns are bounded interaction observations, operation-compatible
targets, local target/context checks and brief observation waits for dynamic
widgets. The implementation here adapts those patterns to our existing
extension and headless boundaries; it does not install the Jev agent or use its
TypeSafe decision API.

Our bridge already retained actual observed nodes, consumed snapshots before
actions, separated tab ownership from site permission and preserved uncertain
dispatch. The headless adapter already had isolated sessions, origin enforcement,
bounded reads and semantic fingerprints. This change strengthens those existing
contracts rather than adding another autonomous browser loop.

The upstream demonstration is not a performance promise for this harness.
Its [measurement report](https://github.com/browser-use/jev-ultrafast/blob/1231850a0bf1a0c0341fe408ef1668dbbfdfac46/docs/performance.md)
compares three pairs on one task and excludes initial navigation and independent
final verification. Its quoted helper charge is not total task cost. Our review
also reproduced incomplete passenger/cabin verification in the Flights example.
We retain independent acceptance rather than trusting a model's `DONE` choice.

## Choose an observation for the job

With an owned, permitted Chrome tab, use the existing `browser_snapshot` tool:

```json
{"tabId": 123, "mode": "interactive"}
```

Replace `123` with a tab ID returned for the current task. This mode selects viewport-intersecting elements and text nodes and bounds
the returned text. A partly visible wrapped text node can contribute text that
extends below the viewport; this is not pixel-level visible-text extraction.
Use it when the next step is to choose a visible control. The returned `supportedOperations` identify
type/choice-compatible operations for each observed target; they do not grant
task authority or promise current actionability. Full-mode offscreen or covered
targets may still list click; execution rechecks the live target.
Use the returned snapshot and element IDs, never invented IDs or selectors.

Omitting `mode`, or supplying `"mode": "full"`, retains the general reading
view. Full remains bounded, so neither mode proves complete page coverage. Both modes
include additional operation/readiness metadata; preserving the default reading
mode does not mean preserving the exact previous payload size.
Inspect truncation metadata and collect the specific missing evidence before
claiming that all results or controls were checked. A fresh snapshot replaces
the previous snapshot even when it is used only for reading.

For headless tasks, keep using `headless_snapshot` with a bounded subtree,
offset/limit or explicit iframe chain. There is no new `mode` parameter on that
tool. Its retained document and node references are private implementation
state; the returned selectors remain the action interface.

## Example task for native Claude or FCC

Use the existing `browser` profile and a model already configured for that
backend. No Jev key or additional tool server is needed. Replace the example
origin and acceptance conditions with a task-authorized local application; do
not send a placeholder task to a worker.

```text
Open the authorized local settings fixture in a new task-owned tab.
Use browser_snapshot mode=interactive before choosing each visible control.
Set the connection mode to Direct and enable the fixture checkbox, then submit
exactly once. Use only returned IDs, supported operations and exposed options.
After submission, read the result and report the displayed saved values.
If a target is stale, covered or contextTruncated, inspect and explain the
blocker; do not bypass guards or repeat an uncertain submission.
Leave the task-owned tab open for independent inspection.
```

The parent must independently check the actual saved values and submission
count where the application exposes them. The worker's report or a readiness
status alone is insufficient. For a new isolated browser without a signed-in
profile, use the [headless fixture example](HEADLESS_BROWSER.md#example-test-a-local-form)
with an exact host-configured origin allowlist instead.

## Validate the same target, then act once

Before input, the extension checks the observed target and bounded nearby
noneditable text. Sibling input values are not inspected; these guards do not
establish complete form semantics. Private context is bounded to 20,000
characters and 10,000 text nodes. `contextTruncated` marks an incomplete scope;
that scope cannot authorize a non-scroll target action. General reading and
scrolling remain available. Occlusion checks reject controls covered by another
element. A full
reading snapshot is not permission to operate an offscreen control; explicitly
scroll and observe the intended target first. Changes outside the selected local scope need not invalidate the target;
noneditable text changes elsewhere inside its form or parent do invalidate it.

Headless snapshots retain the actual document and observed nodes as well as
semantic fingerprints. Replacing an element with an identical clone, reloading
the same URL or replacing an iframe must not transfer an old action to a new
document or node. Retained handles are released when replaced, consumed or
closed. The existing network, upload, timeout and cancellation limits remain.
Retaining identity adds a browser evaluation during snapshot capture; no headless latency
improvement is claimed.

The input operation consumes its snapshot before mutation. An error after
dispatch can mean that the site changed despite the failed tool response.
Inspect the resulting state; never replay a submission just to obtain a clean
receipt. A safe repeat of a read does not imply that repeating a write is safe.

## Dynamic widgets and readiness

After filling an ARIA combobox, the following Chrome snapshot can briefly wait
for visible enabled options referenced through `aria-controls` or `aria-owns`.
The wait has a 200 ms observation budget; transport/scheduling can add elapsed
time. Visible options are not proof that suggestions match the latest input.
This wait belongs to observation, not to replay of the fill. Readiness metadata distinguishes observed readiness from a deadline or
changed target/document. A timeout means that the condition was not observed
within the bounded wait, not that the application rejected the input.
`waitedMs` is zero without readiness polling; otherwise it measures elapsed
snapshot observation, including browser/transport overhead.
Navigation, expiry or cancellation can return an error instead of a
readiness object. Once a readiness result is consumed, the next ordinary snapshot
is `not_applicable`; it does not restart the wait for the old fill.

Inspect the returned state and choose the next authorized step. Slow sites may
need another observation. Do not turn readiness timeouts into an unbounded loop,
extend the task deadline silently or infer successful server persistence from
a visible suggestion list.

## Installation and troubleshooting

Use the normal [upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation)
for an installed checkout. Chrome must reload the extension after its source
changes. `browser_status` should report extension **1.2.0** and the interaction
snapshot/readiness capabilities. Updating the MCP catalog alone cannot update
an already loaded extension. Existing tab ownership and site grants must still
be checked after reload; see the [bridge guide](../browser/README.md).

- Unsupported `mode` or missing capabilities: verify the loaded extension and
  MCP source revisions before retrying; do not widen access permissions.
- Changed target/context: take a fresh snapshot and reassess the exact record
  or form that the control now belongs to.
- Context too large: another identical snapshot will not remove the size limit.
  Report the limitation rather than loop. If the authorized application offers a
  narrower detail view, navigate to it explicitly and inspect it afresh.
- Covered/offscreen control: inspect the overlay or scroll within the authorized
  workflow, then observe again. Do not bypass the guard with arbitrary script.
- Readiness timeout: inspect the current snapshot. Preserve the original fill
  receipt and do not automatically submit or fill again.
- Headless stale identity: observe the current frame/document anew. The same
  URL or selector does not establish that the original target survived.

## Verification and further experiments

[Validation records](VALIDATION.md) distinguish local fixture acceptance from
the installed user's Chrome, remote CI and real model qualification. Browser
fixtures use disposable profiles and synthetic loopback pages; they never need
personal cookies, account data or external model calls.

Compare canonical JSON **UTF-8 bytes**, emitted targets and truncation on the
same fixture for full and interactive observations. These are payload
measurements, not tokenizer counts or elapsed task performance. Measure code
growth separately from response size; operator documentation and SVGs are not
injected into worker prompts or bundled with Workbench.

A future dedicated controller or local Qwen experiment should use pinned
versions, equal task conditions, multiple repetitions and separate cold/warm
runs. Record complete wall time including setup and final checks, all provider
calls, full-request token counts where available, costs and independently
accepted results. Include delayed widgets, overlays, identical replacements,
navigation, cancellation and incomplete-result traps, not only the happy path.

Jev's text helper is OpenAI-compatible, but its TypeSafe decision endpoint has a
different contract. Our local Qwen route is therefore not a drop-in replacement
for Jev's policy engine. No external decision service, probability-based
acceptance threshold or additional default model call is introduced here.

### Local measurements on 23 October 2026

The same synthetic long-page fixture produced **22,930 UTF-8 bytes in full mode
and 2,946 in interactive mode**, a reduction of **87.2%**. It exposed 11 and 10
targets respectively because the latter deliberately omitted an offscreen
control. This is an observation-size comparison on one fixture, not a reduction
in complete model-request tokens or proof of faster task completion. Both
Playwright 1.62.1/Chromium 151 and 1.64.0/Chromium 156 passed the 21 extension
acceptance scenarios with the same measurements.

Against source baseline `1a7fb208`, the optional extension's `core.mjs` grows
from 22,523 to 32,145 bytes, or from 6,826 to 9,310 bytes with deterministic gzip
level 9. The headless server grows by 1,425 source bytes, or 377 gzip bytes.
Compression is a comparison method; these scripts are not a compressed
Workbench bundle. No Workbench source or dependency lock changes, and its
JavaScript bundle is unaffected.

The compactly serialized Chrome MCP catalog grows from 7,332 to 7,401 UTF-8
bytes (**69 bytes**). `CLAUDE.md` and all selected-capability instruction files
are byte-for-byte unchanged. The schema increase applies when Chrome tools are
selected; it is not added to ordinary workspace tasks. Full-mode responses do
gain operation/readiness metadata, so no reduction is claimed for every page or
every profile.

The [extension acceptance fixture](../browser/acceptance.cjs) records payloads,
browser version and exact extension source hashes in its evidence JSON. For
source-size reproduction, compare `git show 1a7fb208:PATH` with the current file;
count raw bytes and `gzip.compress(data, compresslevel=9, mtime=0)` in the same
Python runtime. Measure the catalog with `json.dumps(list(CATALOG.values()),
ensure_ascii=False, separators=(',', ':')).encode('utf-8')` from each revision.
These measurements do not require a model account or real user browser profile.
