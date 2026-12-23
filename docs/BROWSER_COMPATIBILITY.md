# Browser compatibility checks

Two independent jobs exercise the actual extension and the built Workbench UI.
Both use the pinned shared pipeline and its isolated Playwright toolchains. The
`CI gate` requires both jobs, native-core tests and offline fixtures to succeed;
a missing, failed, skipped or cancelled dependency cannot pass the gate.

## Diagnose browser and cleanup failures

Download the failed target's diagnostics artifact and inspect `test-events.jsonl`,
`test-stderr.txt`, `test-timing.json` and the `traces/` entry for each failed
scenario. Traces are collected under the runner temporary directory and only the
failing ones are published, so a green target carries no trace archive at all and
a failed one carries one file per failed scenario (at most three when the suite
dies before reporting per-scenario outcomes). The
reporter retains a bounded chain of nested error causes, including failures in
`t.after` hooks. A scenario whose assertions finish but whose cleanup detects a
page error still fails qualification; neither a generated trace nor exit from
the browser process is a successful test receipt.

Correlate a navigation-time error with the trace before changing CORS, timeouts
or assertions. WebKit can surface a same-origin request rejected during document
replacement as an access-control `pageerror`, even when the application handles
the fetch failure. The upstream [replacement-phase report](https://github.com/microsoft/playwright/issues/43120)
and [lifecycle timing report](https://github.com/microsoft/playwright/issues/42823)
describe this distinction; the message alone does not prove a server permission
error or an unhandled promise. Preserve the failing evidence, fix the specific
lifecycle or fixture defect, and rerun the affected scenario before the required
browser matrix. Do not discard page errors or repeatedly rerun until green.

Workbench stops its owned `/api/state` poll and terminal reconnection on
cross-document Navigation API events and on `pagehide`. Cancellation of the
current navigation or a persisted `pageshow` resumes them; panel reads and host
actions keep their existing contracts. Browsers without the Navigation API use
the departure/restoration fallback. This does not promise an early event for
every reload: the recorded WebKit `page.reload()` path began replacement before
exposing that lifecycle signal. The language-persistence fixture controls its
poll clock and retains a real reload; separate lifecycle scenarios test pending
reads, cancellation, replacement, restoration and socket reconnection. They do
not redefine the upstream WebKit error as harmless or remove the page-error guard.

## Runner selection and reproducible workflow sources

The browser jobs call local copies of the shared TypeScript workflow and its
change-scope dependency. The pinned toolkit commit, the original references and
the generated SHA-256 hashes are recorded in
[the workflow lock](../.github/ci-toolkit-workflows.lock.json); the lock is the
authoritative pair of source references and generated hashes. This keeps jobs
under the caller's owner when selecting private runners. Never edit the generated
`toolkit-*.yml` files directly.

`auto-approve.yml` and `auto-merge.yml` reference generated bundles that carry
reviewed local corrections. The lock records them under `local`, and the generator
leaves those files byte-identical instead of rewriting or deleting them, so a
vendoring run never needs the callers parked by hand. A bundle cannot be both
generated and locally patched, and an undeclared local reference still fails.

Regenerate or verify the copies with the toolkit's existing
`scripts/vendor_workflows.py`, its hash-locked generator dependencies, and
`--toolkit-repository /path/to/toolkit`; add `--check` for read-only verification.
The toolkit checkout must contain the source commit recorded in the lock.

`tests/test_toolkit_pin.py` holds the pin to what the lock declares: callers may
only pass inputs the pinned workflow defines, every locally patched bundle must be
declared and referenced, and the evidence upload must bound its retention with the
caller's input in every status. It also reads the pinned commit itself and fails
when that commit's generator cannot honour the lock's `local` bundles. The CI jobs
that run the suites fetch the pin first with
[the composite action](../.github/actions/fetch-toolkit-pin/action.yml), so the
check never skips there; a bare local run uses `CI_TOOLKIT_REPOSITORY` or a sibling
checkout and only skips when neither exists.

That module also renders the distributed bundles with the generator from the
pinned commit (`scripts/vendor_workflows.py --check`) when
`CI_TOOLKIT_GENERATOR_PYTHON` names an interpreter with the toolkit's
`ruamel.yaml`. Both suite jobs install that dependency first with
`scripts/install-pinned-generator.sh`, which takes the version and hashes from the
pinned checkout, and export the variable, so the rendering runs in CI rather than
being skipped for a missing package. The offline suites themselves keep no
network access and no extra package.

`scripts/check-toolkit-pin.sh` runs that check without a CI runner. It reads
`upstream` and every pinned commit from the lock, fetches each anonymously and
shallowly into a temporary directory, checks out the generator commit, and runs
`tests/test_toolkit_pin.py` against that checkout with `GITHUB_ACTIONS=true`, so a
clone that cannot answer fails instead of skipping. That module then runs the
generator from the same clone, reading any older pinned sources from the commits
already fetched, so a pin whose generator would render different bundles fails
here instead of during regeneration. The interpreter is
`HARNESS_GENERATOR_PYTHON`, or an interpreter with `ruamel.yaml` already, or a
temporary environment filled by the same installer the suite jobs use. The
directory, including that environment, is removed on exit and the working tree is
untouched.

The script repeats the composite action's fetch rather than calling it, because
the action only publishes `CI_TOOLKIT_REPOSITORY` through `$GITHUB_ENV` inside a
job. Both fetch the same locked SHA with `--depth 1`, so the script proves the
same pin the CI jobs do; the plumbing differs - `HARNESS_PYTHON`, falling back
to `python3`, instead of the runner's `python`, and `$TMPDIR` instead of
`$RUNNER_TEMP`.

Linux browser jobs use the existing `CI_RUNNER_MODE` and `CI_RUNNER_LABELS`.
The final `CI gate` uses `CI_RUNNER_AUTOMATION_LABELS` for trusted private jobs.
Provisioning and runtime admission remain separate; see [RUNNERS.md](../RUNNERS.md).

### Browser report retention

Both ordinary browser callers set `browser-success-report-retention-days: 1`.
Every ordinary target report - successful, failed or cancelled - expires after
one day, because a failed target must not outlive its caller's retention and
consume the account's shared artifact quota. Release qualification reports and
qualification receipts keep 14 days. A later post-action or downstream-gate
failure does not retroactively extend an uploaded report's retention. Inspect an
ordinary run promptly when its evidence is needed. Selected targets and
acceptance gates are unchanged.

### Hosted budget and selected acceptance

`CI_HOSTED_RUNNERS_ENABLED=false` is the explicit policy for exhausted hosted
minutes. It requires the configured self-hosted/k3s CI reserve and disables hosted
fallback for the planner and all local required jobs. Missing reserve labels fail
configuration instead of silently passing or consuming hosted minutes. Private
manual branch dispatches use that same reserve; this grants no reserve access to
fork PRs or untrusted public branches.

- With hosted runners disabled, ordinary PRs and pushes select **one Linux
  extension target and three Linux Workbench targets**.
- Scheduled/manual runs include extended generations: **three Linux extension
  targets and 13 Linux Workbench targets**. This also applies to a manual dispatch
  on the PR branch, so no hosted planner is needed.
- With the variable unset or `true`, ordinary scope selects **three extension
  targets and five Workbench targets** across real operating systems. Extended
  scope selects all **nine extension and 35 Workbench targets**. Existing Linux
  routing settings remain independent of the hosted budget setting.

Both reusable browser calls require every selected target to pass. The final
`CI gate` requires their verified `browser-coverage` outputs, checks that the
budget policy was applied, and lists every omitted target with its actual OS.
A missing, failed, skipped or cancelled selected job blocks acceptance. Skipped
Windows/macOS rows have no fabricated platform result and are not described as
qualified. The inventories and browser/version pins remain intact.
An explicit documentation-only receipt can pass without browser scenarios, and
the gate reports that they were not exercised. This requires successful reusable
checks and an exact empty-scope receipt, not a missing or skipped required job.

The final scope-verification job allows 10 minutes for its pinned Node 22
tool-cache setup on private runners; a cold download has taken longer than the
previous five-minute job budget. This changes only setup allowance. It does not
extend browser acceptance tests, alter the selected matrix or relax the coverage
receipt checks.

The owner explicitly permits reduced Linux acceptance while hosted minutes are
unavailable. A green current-source Linux run can therefore make this PR ready;
full Windows/macOS acceptance is deferred until hosted runners are re-enabled.
Changing the variable is sufficient after this one-time shared-source update.

### Verification on 18 October 2026

The failed Windows/macOS jobs in
[run 38846729454](https://github.com/4alvit/claude-harness/actions/runs/38846729454)
never started: GitHub recorded account payment/spending-limit errors, with no
runner, executed steps or application logs. The macOS job also recorded a
capacity advisory. These were hosted execution blockers, not successful
application checks. The complete target inventory remains configured; current
acceptance follows the explicit hosted-budget policy above.

After integrating main commit `961bba6`, local Apple Silicon testing passed all
10 extension scenarios in Chromium `156.0.8078.4` and all 20 Workbench scenarios
in WebKit `27.2`, both from Playwright `1.64.0`. The machine used macOS `26.7.1`
and Node `26.8.2`; this does not replace the hosted `macos-15-intel`/Node 24 job
or Windows qualification. Browser transport and API fixtures remained synthetic.

### Hosted macOS image

The Workbench macOS targets name the hosted `macos-15-intel` image rather than
the arm64 `macos-15` image. The engine is what these rows prove, WebKit on
macOS, and the toolkit already resolves `macos-15-intel` to the same `macos-15`
platform identity when it validates a release inventory, so the inventory keeps
its five required targets and its 35-target breadth either way.

The arm64 image is the one that does not supply. Across the six estate
repositories that name a macOS image, measured from 2026-12-16 to 2026-12-23,
arm64 `macos-15` legs waited a median 15.2 minutes for a runner (p90 55.3) and
90 of 248 were cancelled with no runner at all, while `macos-15-intel` legs
waited a median 2.6 minutes and none of 24 was cancelled. A leg that never gets
a runner has not been evaluated, and the required Workbench WebKit target was
one of them.

The `.github/browser-compatibility.json` extension targets stay on arm64
`macos-15`, and the reading is now recorded rather than pending. Those three
rows were moved with the Workbench ones and the Intel image failed them while
the Workbench WebKit leg on the same image passed, so the question was the
extension acceptance and not the image's browser path.

The failure is in one scenario and it is deterministic, not a flake. Two
attempts of the same job at `5b5c826a` (run 51221301333, job 158212307388,
attempts 1 and 2) pass the same thirteen scenarios in the same order —
including the MV3 worker dispatch, the Chrome tab group and stale-mutation
rejection — and both stop at `combobox readback waits for a visible associated
option without replaying input` with `worker.evaluate: Error: Native request did
not complete`. That scenario is the one that waits on the extension's own
autocomplete readback, and `browser/acceptance.cjs::rpc` gives the native reply
a ten-second in-page deadline (and a nine-second `expiresAt`). Ten seconds is
what the arm64 image answers in: the same leg passed ten times on `macos-15`
over the measured week. The Intel runner is slower on that readback and misses
the deadline.

The deadline is not widened to make a slower image fit — a timing bound measured
on a hosted runner describes that runner, and moving the replay back to the lane
its bound encodes is the honest fix. So the extension acceptance runs where its
bound was measured, and the Workbench acceptance — whose targets have no such
wait — takes the image that supplies.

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

Both caller-owned browser jobs route their prepare command through
[`with-direct-npm-env.sh`](../scripts/ci/with-direct-npm-env.sh). It clears
inherited proxy settings for npm, pins npm to the public registry used by the
lockfiles, and passes the same values to the generated locked-toolchain install
step through GitHub's job environment file. The vendored toolkit workflow stays
byte-pinned; its egress audit remains enabled.

The HTTP server serves only preloaded, hashed build assets. API and terminal
responses are synthetic; no provider, personal session or installed native
service is contacted. Unexpected outbound requests, page errors, skipped tests
and fixture cleanup failures fail acceptance. Each target retains test events,
actual browser/version metadata and hashes of the bytes served, plus a Playwright
trace only for a failed scenario. This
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
its 21 scenarios and synthetic native messaging transport. The full inventory
requires current bundled Chromium on all three operating systems, or three
pinned Chromium generations per system for extended acceptance: nine targets.
Private Linux scope selects one current target, or three extended targets.
This matrix intentionally makes no Firefox, WebKit or branded Chrome extension
side-loading claim. It does not replace a live native-host integration check.
