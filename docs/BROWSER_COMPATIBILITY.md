# Browser compatibility checks

Two independent jobs exercise the actual extension and the built Workbench UI.
Both use the pinned shared pipeline and its isolated Playwright toolchains. The
`CI gate` requires both jobs, native-core tests and offline fixtures to succeed;
a missing, failed, skipped or cancelled dependency cannot pass the gate.

## Runner selection and reproducible workflow sources

The browser jobs call local copies of the shared TypeScript workflow and its
change-scope dependency. The authoritative source remains toolkit commit
`c5fd0e2863e0535f4816de159b326b41387d4f02`; the original references and generated
SHA-256 hashes are recorded in
[the workflow lock](../.github/ci-toolkit-workflows.lock.json). This keeps jobs
under the caller's owner when selecting private runners. Never edit the generated
`toolkit-*.yml` files directly.

The copies were generated with the toolkit's existing `scripts/vendor_workflows.py`
from commit `c23be3eddf8b8a21f94fa2dc8b4ac9e9670d43cd`, using its hash-locked
`.github/requirements-generator.txt`. To regenerate or verify them, run that
generator against this checkout with `--toolkit-repository /path/to/toolkit`;
add `--check` for a read-only drift check. The toolkit checkout must contain the
exact source commit. See the toolkit's
[workflow distribution guide](https://github.com/victron-venus/venus-os-ci-toolkit/blob/c23be3eddf8b8a21f94fa2dc8b4ac9e9670d43cd/docs/WORKFLOW_DISTRIBUTION.md).

Linux browser jobs retain the shared workflow's explicit `CI_RUNNER_MODE` and
`CI_RUNNER_LABELS` selection. The final `CI gate` uses
`CI_RUNNER_AUTOMATION_LABELS` for trusted private jobs, and GitHub-hosted Linux
otherwise. A missing private label produces an unschedulable job, never an
implicit paid fallback. Windows and macOS targets retain their own hosted
operating systems; a Linux ARC pool cannot qualify them. Provisioning and live
runner admission are separate from these source changes; see [RUNNERS.md](../RUNNERS.md).

### Selected targets and full platform acceptance

The caller in [tests.yml](../.github/workflows/tests.yml) selects a platform
scope before the shared workflow filters the target inventory:

- With `CI_RUNNER_MODE=self-hosted` or `k3s`, same-repository PRs and default-branch
  pushes in this private repository select Linux only: **one extension target
  and three Workbench targets** are required.
- Scheduled runs and manual runs on the default branch use the same private
  Linux scope, with extended generations enabled: **three extension targets and
  13 Workbench targets**.
- Other events use all configured operating systems. Without extended
  generations, this selects **three extension targets and five Workbench
  targets**. A manual run on a non-default branch enables the full inventory:
  **nine extension targets and 35 Workbench targets**.

The final `CI gate` verifies the jobs selected for that event. A green Linux-only
run does not certify Windows or macOS. Before marking the browser acceptance PR
ready or merging it, separately dispatch `tests.yml` on its non-default head
branch and require successful full 9/35-target acceptance on the same commit.
Check both emitted target inventories, actual OS/browser versions and retained
application evidence; a queued or rejected job is not a pass. Repeat acceptance
if the reviewed source changes. This is a merge-readiness requirement, not an
additional automatic condition currently enforced by `CI gate`.

### Verification on 18 October 2026

The failed Windows/macOS jobs in
[run 38846729454](https://github.com/4alvit/claude-harness/actions/runs/38846729454)
never started: GitHub recorded account payment/spending-limit errors, with no
runner, executed steps or application logs. The macOS job also recorded a
capacity advisory. These are outstanding execution blockers, not successful
application checks. The complete target inventory remains configured; event
selection follows the scope rules above, and full platform acceptance remains
required before this PR is ready.

After integrating main commit `961bba6`, local Apple Silicon testing passed all
10 extension scenarios in Chromium `156.0.8078.4` and all 20 Workbench scenarios
in WebKit `27.2`, both from Playwright `1.64.0`. The machine used macOS `26.7.1`
and Node `26.8.2`; this does not replace the hosted `macos-15`/Node 24 job or
Windows qualification. Browser transport and API fixtures remained synthetic.

## Workbench

The existing 20 browser scenarios in
[`result-panels.mjs`](../workbench/ui/tests/result-panels.mjs) run unchanged against
the bundled production UI. They cover lazy reports and artifacts, inert untrusted
content, stale responses, session expiry, explicit acceptance and cancellation,
attention and pagination, plan details, failure review, provider roles, blind
comparisons, background deliveries, retry identity, UTF-8 limits, five languages,
mobile layouts and a terminal connection surviving language changes. The 16
unit/i18n checks remain in the offline fixtures job.

The five required targets in the full inventory are current Chromium, Firefox
and WebKit on Linux, Chromium on Windows, and WebKit on macOS. Private Linux
scope selects the three Linux targets, or 13 Linux targets with extended
generations. Full extended acceptance selects all 35 targets, including three
pinned browser generations and available branded Chrome/Edge channels. The matrix is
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
its ten scenarios and synthetic native messaging transport. The full inventory
requires current bundled Chromium on all three operating systems, or three
pinned Chromium generations per system for extended acceptance: nine targets.
Private Linux scope selects one current target, or three extended targets.
This matrix intentionally makes no Firefox, WebKit or branded Chrome extension
side-loading claim. It does not replace a live native-host integration check.
