# Browser compatibility checks

Two independent jobs exercise the actual extension and the built Workbench UI.
Both use the pinned shared pipeline and its isolated Playwright toolchains. The
`CI gate` requires both jobs, native-core tests and offline fixtures to succeed;
a missing, failed, skipped or cancelled dependency cannot pass the gate.

## Workbench

The existing 20 browser scenarios in
[`result-panels.mjs`](../workbench/ui/tests/result-panels.mjs) run unchanged against
the bundled production UI. They cover lazy reports and artifacts, inert untrusted
content, stale responses, session expiry, explicit acceptance and cancellation,
attention and pagination, plan details, failure review, provider roles, blind
comparisons, background deliveries, retry identity, UTF-8 limits, five languages,
mobile layouts and a terminal connection surviving language changes. The 16
unit/i18n checks remain in the offline fixtures job.

PRs and pushes require five targets: current Chromium, Firefox and WebKit on
Linux, Chromium on Windows, and WebKit on macOS. Scheduled and manual runs require
all 35 targets, including three pinned browser generations and available branded
Chrome/Edge channels. The matrix is
[`.github/workbench-browser-compatibility.json`](../.github/workbench-browser-compatibility.json).
These are configured checks, not a claim that every target has already passed.

The HTTP server serves only preloaded, hashed build assets. API and terminal
responses are synthetic; no provider, personal session or installed native
service is contacted. Unexpected outbound requests, page errors, skipped tests
and fixture cleanup failures fail acceptance. Each target retains test events,
traces, actual browser/version metadata and hashes of the bytes served. This
checks UI compatibility; native backend integration remains separate.

To reproduce one installed target from the repository root:

```bash
npm ci --ignore-scripts --prefix workbench/ui
npm --prefix workbench/ui run build
CI_PLAYWRIGHT_MODULE=/absolute/path/to/node_modules/playwright \
CI_BROWSER_ENGINE=firefox \
CI_BROWSER_DIAGNOSTICS=/absolute/path/to/empty/evidence \
node workbench/ui/tests/browser-compatibility.mjs
```

Use `CI_BROWSER_CHANNEL` only for a configured branded Chromium channel. The
original `npm --prefix workbench/ui run test:browser` command remains available
for local development with the headless fixture runtime.

## Extension

The [extension acceptance guide](../browser/README.md#browser-acceptance) describes
its ten scenarios and synthetic native messaging transport. PRs and pushes run
current bundled Chromium on all three operating systems. Scheduled and manual
runs use three pinned Chromium generations on those systems, nine targets total.
This matrix intentionally makes no Firefox, WebKit or branded Chrome extension
side-loading claim. It does not replace a live native-host integration check.
