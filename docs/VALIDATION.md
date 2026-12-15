# Validation records

## 2026-11-17 — Local command diagnostics and resolved PR notices

Synthetic regressions verify that `doctor` uses each selected MCP server's
effective `PATH`, including an empty override, and that an unsuccessful provider
login returns wrapper status 1 while retaining the original signed provider
exit code and unverified authentication state. A fresh, explicit CI-only waiting
action or approval with an empty blocker list clears an older notice for the
same PR. Missing, malformed, mixed-blocker and unrelated evidence preserves it.
The CLI regressions also run in the native-only lane.

The focused Python 3.11 run passed 72 tests. Documentation checked 168 Markdown
files with no issues; architecture and whitespace checks passed. Two complete
Python 3.14.7 native runs each exercised 2,003 tests with nine optional skips,
but remained failed: the first had two failures and three errors in four existing
fixture methods; the second had two readiness failures and one outer-process
timeout in two different existing methods. All six methods passed separate
isolated controls with unchanged limits. Those controls do not establish the
original failure causes or relabel either full run green. No timeout, assertion,
test selection or production guard was relaxed. These are synthetic source
checks, not live authentication, Telegram delivery or installed-service acceptance.

## 2026-11-03 — ZenMux denial diagnostics

The route health summary now exposes only the closed-vocabulary ZenMux error
type/parameter fields already retained by the local health journal, plus a
32-hex `X-ZenMux-RequestId` when present. The regression uses the documented
HTTP 403 shape (`code: "403", type: "access_denied"`), preserves that primary
status when the guarded client response is a local 400, and confirms the
provider's free-form message is absent. A second regression checks that health
summaries show only allowlisted fields and reject arbitrary message-shaped or
request-ID values at the journal and summary boundaries. This improves
diagnosis; it does not establish the
provider-side reason for an account denial or test live billing/entitlement.
The focused FCC Python 3.14.7 runs passed: 27 runtime tests (one skipped), 33
health-summary tests, 10 bounded-error metadata tests and two fallback
conversation regressions. All transports were synthetic.

## 2026-10-27 — browser navigation qualification follow-up

PR #64's first private CI run passed both native Python versions, the fixture
suite (2,796 tests with 20 optional skips), and the Chromium/Firefox Workbench
and Chromium extension suites.
WebKit rejected one language-persistence scenario in its after-hook. Its trace
recorded a same-origin `/api/state` access-control page error about 13 ms after
reload began; subsequent document and language assertions passed. The retained
failure is not reclassified as a pass or an unhandled application promise.

The test reporter lost Node's nested after-hook cause. Two regressions failed
before bounded cause-chain reporting and all 15 reporter tests passed afterward,
including a real `t.after` failure that remains rejected. The language fixture
now controls its unrelated polling clock while preserving its actual reload and
all page-error assertions. Separate scenarios cover the owned state-read abort,
no departed-page polling or terminal reconnect, restoration, real reload,
navigation cancellation/supersession and preservation of an in-flight Access
panel read. Review caught and corrected an overly broad read cancellation and
an unguarded terminal reconnect before publication.

Seven scoped scenarios passed on each of Chromium, Firefox and WebKit with the
existing Playwright 1.64.0 runtime on macOS arm64: 21 browser checks total.
Twenty-one UI unit tests passed. A virtual build of the original application
failed the new abort regression; source files were not swapped. The final
minified app grew by 650 bytes, or 226 bytes gzipped. No packages or browsers
were installed and no production service was changed for these tests.

WebKit can begin a `page.reload()` replacement before delivering a Navigation
API event or `pagehide`; the tests do not claim to repair that engine boundary.
The real reload scenario checks that the owned server sees the old response
close before sending it and that the new document gets fresh state. A separate
controlled lifecycle scenario proves the application's AbortSignal behavior.
Browsers without the Navigation API exercise departure/restoration fallback,
not invented early-navigation support. These targeted local results do not
stand in for the pending full Linux CI qualification or local installation.

## 2026-10-27 — inventory completion lock and explicit read-only recovery

After PR #62 was installed, a read-only collection retained all 112 repository
observations and 54 scanning observations, with no collection errors or actions.
The scheduler nevertheless failed to commit its result with
`sqlite3.OperationalError: database is locked`; interrupted-attempt recovery
correctly left that occurrence uncertain and deferred dependent model reviews.
The published pair is collection evidence, not a successful scheduler receipt.

A real SQLite regression reproduced the cause without GitHub requests: selecting
an inventory first from a due review backlog left the selection cursor open
across execution. Its read lock survived connection closure and blocked the
completion transaction on a second connection. Three tests failed before the
fix and passed after explicitly closing the cursor, including concurrent
operator pause preservation. No production timeout or lease was weakened.

The live failure also produced a source-health notice and a redundant generic
completion notice for each configured recipient. Fourteen offline regressions
cover exact-source suppression after durable handoff, retry after enqueue or
cursor failure, preserved CI/action/social findings, legacy results, unrelated
schedules and rejected forged metadata. Historical delivery records remain
unchanged. Seventeen recovery tests cover explicit read-only reconciliation,
every forbidden mutation flag, immutable policy validation, ownership, lease
and active-work guards, private evidence, idempotence, preserved history and
finite run limits. Two retained disabled retry-wait jobs in the live store
revealed an overly broad active-reference guard. Recovery now preserves valid
dormant references while rejecting enabled, missing, mismatched or foreign
occurrences. Recovery itself performs no network call or task dispatch.

The combined scheduler, GitHub, review and Telegram regression set passed
**335 tests in 9.513 seconds** on native Python 3.14 with external network
connections disabled. A subsequent independent review found that a source
notice for occurrence A could suppress occurrence B without an intervening
healthy tick. Two additional regressions reproduced that gap; explicit durable
occurrence bindings fixed it while preserving legacy notice bytes and delivery
history. The earlier review record was retained with a correction. After both
refinements the same combined regression set passed **340 tests in 9.078
seconds**. Architecture checks, 44 structure/release tests and validation of
154 Markdown files also passed. These local checks do not claim that the
follow-up is installed or that a new live collection has completed.

## 2026-10-27 — independent cron audit and source-health regression checks

The manual metadata audit covered 108 active repositories across the four
configured owners, 84 open pull requests and 43 open issues. It was supplemented
by selected source and failed-job log reviews, not a complete source audit.
Two empty personal repositories had no default-branch commit. Scanning was
available for 54 of the 60 Venus/HA repositories. Tool-specific source triage
distinguished policy/test findings from confirmed defects and existing fixes.

The broad inventory schedule was disabled and uncertain while its dependent
reviews reread the October 25 snapshot. The sole retained historical write was
independently confirmed merged at its recorded PR head. Its uncertain scheduler
handoff was preserved, rather than reclassified as a successful occurrence.

Combined targeted checks passed 90 tests after source-health, notification
ownership and selected-FCC preparation changes. Cases include a running source
becoming uncertain before selection, corrupt snapshot/report containers, manual
pause preservation, durable notice handoff, quiet recovery, action-only delivery
and independent GitHub/native progress when FCC preparation fails. Fixtures use
synthetic transports and do not send Telegram messages.

An initial native pass covered 1,263 tests with nine optional skips. After the
additional guards, the first 1,290-test native run had three errors during the
unchanged Higgsfield fixture's initial `version` probe, before the tested
expiry/credit assertions. The two-second fixture startup budget expired under
host load. Only that normal fixture budget changed to ten seconds; explicit
0.2-second deadline tests, clock-based expiry cases and every assertion remain
unchanged. All 26 Higgsfield fixtures then passed with Python 3.14 and the offline
guard in 12.587 seconds. Production timeouts did not change. The failing log is
retained; the focused pass alone is not a claim that the full native run passed.

The full local suite subsequently passed **2,751 tests with nine optional skips**
in 681.679 seconds using the reviewed FCC runtime and Claude CLI 2.1.267.
All 72 recorded runtime source hashes stayed unchanged during that run. The
separate native recheck then passed **1,290 tests with nine optional skips** in
180.485 seconds on Python 3.14.7 without FCC installed in that interpreter.

The first separate real read-only Harness collection retained 106 of 108
repository observations and all 54 requested scanning observations, with two
repository request errors. Fresh requests and the exact collector path later
succeeded for both repositories; the original generic errors do not establish
a specific network cause. Their partial snapshot/report pair remains retained.
One subsequent full collection succeeded: all 108 repositories and 54 scanning
targets were observed, with zero collection errors. The observation timestamp
was retained rather than replaced by the collection's completion time. Its 258
workflow change events were compared with the prior snapshot; none had an
unchanged workflow signal, confirming that new descriptive fields alone did
not cause these events.

Three live `north` reviews used that fixed partial pair: all three selected
repositories were freshly observed and neither request error affected them.
Inputs were 5,466, 7,533 and 7,245 bytes; the v3 prompt was 1,634 bytes. Each
completed on its first attempt, in 21.323, 25.499 and 32.158 seconds respectively,
with verified full input reads and local worker/stream closure. No retry or
fallback was used and all three host notification decisions remained false.
Local closure does not establish upstream provider identity or remote execution
completion. The collector for this pair started before scanner-context fields
were added, so missing tool/ref/commit values remain missing in this evidence.

Semantic review did **not** grant autonomous acceptance: the quiet repository
still received generic monitoring advice and a synthesized actions-page URL;
the second report over-advised intervention on an open PR/pending CI; the third
called a medium-severity finding critical. The numerical observations and input
reads do not excuse those narrative defects. Host-owned delivery policy kept
these drafts local. Future comparisons must preserve these reports and check
severity labels, exact supplied URLs and the need for intervention separately.

A second two-repository comparison used the completed collection with actual
scanner/revision context and the same prompt. Both first attempts completed
(39.507 and 44.432 seconds), read all 17,150 input bytes and remained quiet.
The medium-to-critical inflation did not recur, but severity was omitted and
generic monitoring plus an invented overview URL remained. Other fleet metadata
also changed between snapshots; this is not a controlled causal comparison.
The final prompt therefore explicitly preserves reported severity, disallows
invented/generalized URLs and omits generic monitoring when no intervention is
supported. This wording-only change followed the full/native test runs above;
its separate regression and live comparison results are recorded independently.

After updating the existing wording assertion, all **136 targeted regressions**
passed in 2.386 seconds. The final prompt is 1,772 UTF-8 bytes. Two fixed-input
live comparisons with that prompt completed on their first attempts in 33.937
and 18.888 seconds. Both still failed semantic acceptance: the quiet repository
received unsupported Scorecard/engagement advice, and the other report called
retained medium-severity findings high severity and omitted concrete URLs.
All seven live pilot runs verified input reads and local closure, and all seven
remained silent for automatic delivery. None received autonomous semantic
acceptance. No additional sampling was used to hide these failures. This audit
supports the host-owned delivery boundary; it does not establish that prompt
wording can make this model an autonomous reviewer or repair approver.

A final static inspection found no contract requiring invented next actions:
`next_action` is optional and the captured instructions allow its omission.
It did find blanket wording that treated every false observation flag as
unknown. The appended task guidance and evidence warning now distinguish
`code_scanning_requested=false` (outside scope) from false/null freshness flags
(freshness unconfirmed). All **174 related regressions** passed in 4.855 seconds.
No new live sampling followed this wording correction, and the seven retained
semantic failures remain failures.

Documentation validation checked 154 Markdown files without issues; selected
architecture boundaries passed. The updated recurring-maintenance SVG was
rendered and visually checked. Operator documentation and diagrams do not enter
the default worker context or add JavaScript to the interface bundle.

## 2026-10-26 — recurring review closure and notification recovery

The four reported review incidents were checked against retained schedule,
runner and liveness records. Two ended with `process_inspection_unavailable`,
one with `liveness_seal_failed`, and one with `proxy_stream_closure_unverified`.
The older generic inspection/seal errors do not identify their precise cause.
The final case included terminal HTTP 529 requests with no upstream dispatch;
the previous transport accounting left their local closure unknown.

Sixteen request-owned transport tests passed on macOS arm64 with Python
3.14.7 and FCC 6.16.0. The real FCC conversion/admission stack received only
synthetic HTTP responses: an upstream overload established a recovery cooldown,
and the next request returned 529 without another upstream dispatch. Its local
closure was verified only when the host attested complete observation of that
OpenRouter route. The same test without that guarantee remained unknown.
Failed resource cleanup, cancellation-resistant dispatch and existing streaming,
redirect and proxy behavior retained their conservative checks.

New scheduler/notification fixtures exercise closed-only model rotation, retained
final reasons and exact occurrence inspection, as well as 106 matching repository
failures producing one alert. Reservation/enqueue interruptions replay identical
notice bytes; distinct reasons and cooldown expiry remain separately eligible.
These tests do not send Telegram messages or call a live model. Historical
uncertainty remains retained, and a successful report is not independent acceptance.

At `b947528c9bd4c659f6b54e52cec6c8099a6b84ba`, the complete local fixture suite
passed **2,688 tests with nine optional skips** in 654.786 seconds. It used the
reviewed FCC environment with Pillow 13.0.0 / pypdf 6.21.2 and exercised the
installed Claude CLI 2.1.267 against synthetic loopback providers. A separate
Python 3.14.7 environment with no FCC package passed the native lane:
**1,227 tests with nine optional skips** in 231.209 seconds. Neither run sent
live Telegram messages or made paid model requests.

A subsequent fixture-only adjustment keeps intermediate recovery probes fast
but holds the terminal cooldown for 30 seconds, removing a one-second scheduling
race in the test. The second request deliberately waits longer than the former
window. All **16 transport tests passed again** in 27.193 seconds. Production
source was unchanged from the full/native runs above. Remaining optional skips
cover LibreOffice, installed REA and Serena integrations; they are not claims
of live acceptance for those integrations.

## 2026-10-25 — dependency source and installed-runtime audit

A read-only advisory review distinguished repository pins from the selected
interpreter. The source requires Pillow 13.0.0 and pypdf 6.21.2, while the
existing shared FCC environment had Pillow 12.3.0 / pypdf 6.19.0 and the default
bundled artifact environment had Pillow 12.3.0 / pypdf 6.10.0. Those versions
match fetched advisory ranges. Version matches do not establish that every
vulnerability is reachable on this platform. Passing earlier ordinary PDF/PNG
fixtures did not establish that those environments were patched.

The artifact adapter now reports a single reviewed minimum-version policy and
checks it before document/image work in both the server and worker. Protocol
initialization, discovery and the stdlib SVG path remain available. The doctor
uses the selected profile's command and environment for both the diagnostic
and MCP handshake. Seventy focused tests passed with the prepared application
runtime, including real synthetic documents, blocked old metadata, explicit
interpreter selection, native behavior and inherited client environments.
Preparation and source checks do not mean running services have been migrated.

REA's explicit Zod 4.6.6 override was verified against official npm metadata and
SHA-512 integrity. REA 6.7.0, Ajv 8.20.0 and fast-uri 3.1.9 remain unchanged.
A clean offline Zod-only install and a complete-lock dry-run passed; this is not
a claim of a fresh full REA installation. The actual MCP SDK validator compiled
all 414 input/output schemas and accepted all 217 supplied ordinary examples
before and after the change. Independent comparison of the 207-tool catalog
found only nullable primitive union serialization, generated output-schema
identifiers, and 24 timestamp patterns changing to require explicit seconds.
The eight affected input fields belong to `compare_web_captures`; ordinary
upstream producers include seconds. The reviewed catalog hash was updated
only after this comparison. All names, descriptions and six prompt templates
were retained. Three real protocol tests passed with the new contract; these
read metadata/prompts and do not establish target-analysis or engine acceptance.


## 2026-10-25 — optional ARTEMIS decoder overlay qualification

The pinned upstream ARTEMIS lock contains Pillow 12.3.0. The managed installer
now requires a separately supplied, reviewed Pillow 13.0.0 CPython 3.12 wheel.
Its filename, size, SHA-256 and host compatibility are checked before state
creation or an existing installation is changed. The upstream lock hash is
checked around the unchanged frozen sync and the offline, no-dependency wheel
overlay. The receipt records both identities; managed launch checks actual
installed versions. Full readiness and direct screenshot operations reject old
Pillow before target configuration or screenshot transport access; direct
metadata discovery and text-only helper operations remain independent of it.

The lifecycle, MCP, protocol, targeting and helper-runner modules passed
**108 tests with zero skips** on the prepared application runtime. A separate
CPython 3.12.14 arm64 environment installed the official wheel offline with
hash verification; **eight real PNG/runtime tests passed**, and the native
extension was confirmed as Mach-O arm64. Independent review found and fixed
wrong-host wheel acceptance before mutation; **seven additional targeted
checks passed with site-packages disabled**. Unknown OS/libc versions are
conservatively rejected. These results do not claim an actual managed ARTEMIS
installation, Linux wheel execution, helper deployment or device acceptance.
The separate running pilot and all devices were left untouched.

The first combined archive at `9c68b95223fa4630cbb8fa778e11b725a7c9e60f`
passed 2,644 full-environment tests with 20 skips, but its clean native lane
reported 18 failures among 1,171 tests (nine skips). The new unconditional
Pillow startup check had also blocked stdlib catalog discovery and text-only
helper operations. That archive was not accepted for publication. The corrected
boundary preserves lazy metadata and text-only calls, while screenshot requests
check the decoder before configuration/dispatch and again at image access.
Missing or old Pillow returns `not_dispatched` rather than an uncertain action.
The affected five-module suite then passed 112 tests in both environments:
zero skips with the prepared runtime and the same two optional PNG skips in the
clean native runtime. Explicit `-I -S` regressions exercise discovery, image
refusal and real loopback text transport without site-packages.

## 2026-10-25 — desktop policy fixture lifecycle correction

The full suite at `7a23aeefa949e9e16a80034ce971bcf2f9b8b09e` ran 2,555 tests
with 20 skips and one failure: the synthetic desktop policy exchange reported
`MCP transport closed: TimeoutError`. The tracked source did not change during
that run. Forty ordinary isolated repetitions passed. A controlled 3.25-second
fake-native startup reproduced the same failure because the fixture immediately
closed client stdin, starting the production transport's three-second EOF grace.
Keeping stdin open until replies arrived passed the same delayed case. The
original full-run scheduling delay was not captured, so that exact cause is not
claimed as proven.

The fixture now receives its expected replies before closing stdin, retaining
its existing eight-second absolute deadline and bounded failure cleanup. The
production transport and its timeout are unchanged. A delayed-start regression
was added. The desktop policy, clipboard-output and action-receipt modules
passed **30 tests, zero skips**, independently repeated in **5.617 seconds**
using the qualified dependency environment and treating `ResourceWarning` as
an error. Separate EOF-expiry, queued-reply and chatter-bound tests remain
unchanged. All peers were synthetic; no desktop or hardware was operated.


## 2026-10-25 — optional Browsentic source integration

Integrated `c65d0202a60d7d7f2cd01250ac10479c0327fffd` on top of `64a3d4b`.
All existing CLI profile definitions and the common `CLAUDE.md` were preserved;
the seven-tool Browsentic profile remains explicitly selected and excluded
from default setup and `full`. The native test list retains all 66 modules
from `7a23aeefa949e9e16a80034ce971bcf2f9b8b09e` and adds exactly three
Browsentic modules, with no duplicates. Both sides of the documentation
conflicts and the existing five-language README content were retained.

The adapter, profile, installer, shared MCP client, native-installation,
runtime-identity, worker-configuration, capability, instruction and model-policy
modules passed **135 tests, zero skips, in 19.560 seconds**, using the existing
Python network guard and treating `ResourceWarning` as an error. Documentation
validation checked **153 Markdown files with zero issues**. The SVG parsed;
this integration did not repeat its earlier rendered visual inspection.

This was a source-only integration: no Browsentic package was installed here,
no browser was paired or controlled, and no model or external provider was
called. These synthetic tests do not qualify live Firefox behavior or browser
extension compatibility. The adapter has no per-task tab ownership or enforced
origin firewall; the operator guide preserves those limits. Remote CI, the
full combined suite and host installation acceptance are separate checks.

## 2026-10-25 — source-audit and report-feedback integration

Integrated the focused changes from `464ff0e50f4dc951dbe0691b52c42f9cd87ff7a2`
on top of the residual integration at `fd47bd4`, preserving both branches'
documentation and the current shared `nofollow.open_directory_component`
implementation. AST comparison with `7a23aeefa949e9e16a80034ce971bcf2f9b8b09e`
confirmed that the report directory-opening function and public report schema
remained unchanged. All ten added regression methods were retained: six for
source-input budgets and four for report-correction behavior.

With the existing Python network guard and `ResourceWarning` treated as an
error, `test_source_audit`, `test_run_reports`, `test_reporting_mcp` and
`test_nofollow` passed **61 tests, zero skips, in 5.308 seconds** on the local
macOS FCC Python environment. The documentation check covered **152 Markdown
files with zero issues**. This is focused local validation, not a full-suite
rerun, Linux or remote CI qualification, a live-model benchmark, or host
installation acceptance. No JavaScript or dependency was added by this merge.

## Python dependency compatibility qualification (2026-10-25)

The dependency successor was qualified in a new worktree-local `.venv` using
CPython 3.14.7 on macOS arm64. The installation used the reviewed FCC 6.16.0
archive and its pinned SHA-256, plus PyPI packages through direct networking.
The installed versions included Pillow 13.0.0 (the CPython 3.14 macOS arm64 wheel)
and pypdf 6.21.2. `pip check` reported no broken requirements. The full resolved
123-package graph, archive origins and download hashes were retained in the
local installation report; dependencies were not changed in the installed
harness or shared FCC environment.

Twenty-two focused software tests passed, with no skips. These exercised real
PDF creation and Unicode text extraction, real Poppler PDF-to-PNG rendering,
image bytes/dimensions/hashes, office document round trips, and the synthetic
ARTEMIS screenshot transport. Four new regressions verify rejection of encrypted
PDFs (including empty passwords), the 300/301-page boundary, preservation of
RGBA PNG payloads and rejection of a bad PNG image-data checksum.

This is dependency compatibility evidence from macOS arm64. It does not establish
Linux wheel compatibility, physical-device acceptance, live provider readiness,
or a full-suite result. The ARTEMIS fixture used a synthetic local transport and
made no device calls. The new module is discovered by the full fixture suite;
it is not added to the native-only lane that intentionally omits these packages.

These are the optional test/runtime environment pins. The separately installed
ARTEMIS helper retains its upstream-verified Pillow 12.3.0 lock; this change
does not rewrite the helper environment or claim that every installation uses
Pillow 13.0.0.

The reverse adapter lock changes only `fast-uri` from 3.1.8 to 3.1.9; REA 6.7.0
and Ajv 8.20.0 remain unchanged. The retained official 3.1.9 tarball matched both
the lockfile SHA-512 and retained registry metadata. A clean, URI-only offline
`npm ci --ignore-scripts` succeeded. For integration checks, the previously
qualified dependency tree was copied into an isolated checkout, all 174 unchanged
installed package versions were checked, and only fast-uri was replaced from
that verified install. Fourteen URI/Ajv checks passed, including Ajv's actual
default resolver. Three real REA protocol tests passed, including all six prompt
templates, without opening a target.

This was differential offline qualification, **not a fresh full reverse
`npm ci`**. Direct registry requests failed before HTTP with `ENOTCONN`. A
separate, read-only GitHub-hosted resolver did not start because of the account
payment/spending restriction; it produced no test or dependency-cache evidence.
No private runner was used for that resolver. The temporary resolver workflow
is absent from this source change. The installed/shared environments remain
unchanged. A full suite and final CI result must be recorded separately.

## Integrated software delivery — 2026-10-25

The integrated source at `b9933cfa4008718d89c3c3720086455494cc9b88`
preserves seventeen reviewed branch heads and current main. Independent conflict
review checked polling, stale-response rejection, snapshot rollback, optional
mobile setup and both sides of the documentation changes. Native tests passed
1,052 cases with 9 skips; Chromium 156, Firefox 157 and WebKit 27.2 each passed
43 built-interface tests using Playwright 1.64.0. The 21 JavaScript/i18n/polling
checks and 149 Markdown-file checks passed. Full offline and required GitHub CI
are recorded separately on the final PR; this entry does not claim their outcome.

Physical ARTEMIS qualification was not performed in this delivery scope, as
requested by the maintainer. Targeted input remains experimental, opt-in and
not device-qualified. Historical device failures and pending text-entry/clear
checks below remain unchanged. The optional mobile profile is excluded from
default/full setup; no device helper is installed automatically. Host
installation of this integrated source has not been performed at this checkpoint.

## 2026-10-25 — completion of the test-wrapper cancellation audit

Independent follow-up found two windows missing from the initial cancellation
fixtures: a first signal inside process creation, or while owned-group cleanup
was already running. Controlled SIGTERM/SIGINT probes demonstrated that the
child could finish naturally without a group stop. The wrapper now defers
both stop signals while acquiring the process handle or cleaning up, restores
both previous handlers, and propagates the first signal after retaining
failure diagnostics. A later signal cannot replace the first cancellation.

The complete focused headless suite passed **26 tests, zero skips, in 5.792
seconds**, independently run with the offline guard and `ResourceWarning` as
an error. Regressions exercise real synthetic processes, both signals in both
windows, original-handler restoration, first-signal preservation and reaping.
No production adapter timeout, browser scope or physical-device behavior was
changed. Earlier 18/22-case results below describe their earlier revisions;
they did not cover these newly identified windows.

## 2026-10-25 — cancellation of the headless test wrapper

A later independent subprocess probe found a gap in the bounded-capture
follow-up below: terminating the Python wrapper with SIGTERM could leave its
separate child process group running. The wrapper now retains cancellation,
cleans up the owned group before reaping, prints the bounded failure log and
restores the previous signal handler. SIGTERM during process creation waits
for the owned process handle. The default signal exit and Ctrl-C interruption
remain distinguishable from ordinary test failures.

Both new process-group cancellation regressions failed against `d57b05ed` and
passed after the fix. The complete focused headless Python suite passed
**22 tests, zero skips**, independently repeated in **5.695 seconds**, with
`ResourceWarning` treated as an error. Additional tests cover restoration of a
custom handler and cancellation during process creation. Synthetic children
were confirmed stopped; no physical devices or external browser sessions were
used. This changes the test wrapper, not production browser behavior, and does
not establish a total Node/Chromium memory limit or Linux qualification.

## 2026-10-24 — bounded headless test capture, local follow-up

This separate test-only follow-up starts from `3f07a0620e05d184f6b11e6940ad00b2c8880407`.
The first revision passed 13 local tests, but a subsequent independent probe
found a cleanup defect: an exit-7 leader was reaped at EOF before its silent
descendant received a group signal. That finding supersedes the initial static
review's no-findings conclusion. The new regression failed on the first
revision. Exit observation now uses `waitid` with `WNOWAIT`; abnormal leaders
remain waitable until group cleanup. Loss of child ownership prevents signaling.

On macOS with Python 3.14.7,
`python3 -W error::ResourceWarning -m unittest discover -s tests -p 'test_headless*.py' -v`
passed all **18 tests in 5.334 seconds**, including the unchanged pair of Node
fixture suites through their Python wrapper. Real subprocess cases cover quiet
and partial-output timeouts, output overflow, exact-limit success, nonzero and
signal exit, spawn failure, EOF before process exit, inherited output pipes and
silent descendants using `DEVNULL`. The latter checks actual waitable-leader
ownership at signal time and that the descendant stops. Additional cases check
competing reaping, missing process controls and a denied group signal without
losing the original failure or leaving the direct child unreaped. The retained
bytes, private permissions, bounded diagnostics and successful-log removal are
also checked. On this Mac, signaling a group containing only an exited zombie
can return `PermissionError`; it remains a visible cleanup error, not proof of
successful group cleanup. A second static review of the updated implementation,
regressions and documentation found no further issues; that reviewer did not
independently rerun the tests.

The documentation check passed across 143 Markdown files; `git diff --check`
passed. This is focused local validation, not a full FCC-suite rerun, live
Chromium acceptance or Linux CI qualification. The installed runtime and frozen
runner-qualification revisions are unchanged. The 8 MiB retained-log ceiling
bounds captured output; it does not measure or limit Node, Chromium or Pod RSS.
No memory savings or new runner resource limit is established by these tests.

## 2026-10-24 — upstream input budgets and report feedback

The daily/weekly [upstream review](UPSTREAM_REVIEW_2026_10_24.md) produced two
focused Python changes: an optional exact input-file budget and error-only
report correction hints. The focused reporting run passed **86 tests**; the
source-audit run passed **20 tests**. Independent review found no production
blocker and corrected an older size test to exercise the actual budget branch
rather than fail at argument validation.

The complete native lane on macOS with Python 3.14.7 and no FCC package in
that interpreter completed **928 tests in 143.152 seconds**: 919 passed and
nine optional installed-integration tests were skipped. The documentation
check covered 144 Markdown files with no issues.

The full fixture suite then completed **2,343 tests in 518.166 seconds** in
the FCC 6.16.0 environment on the same arm64 Mac with Python 3.14.7:
2,315 passed and 28 were skipped. These suites overlap and must not be added
as counts of unique tests. The suite used its existing offline Python network
guard and synthetic fixtures; it is not a new live-model benchmark or Linux CI
result. Runtime and test files remained unchanged throughout both full runs.
The skipped checks require explicitly enabled installed-CLI, office-conversion,
REA or semantic-server fixtures; those integrations were not requalified here.

A host CLI smoke prepared the changed source-audit implementation and tests:
28,868 source bytes plus the scope manifest made **30,105 UTF-8 input bytes**.
The 32,768-byte budget accepted that complete package. Repeating preparation
into a new destination with a 28,000-byte budget returned exit code 2, reported
the same measured size and created no destination. Neither command enqueued
a task or invoked a model. These measurements depend on the selected files,
revision and absolute repository path recorded in the manifest.

The reporting schema constants and schema-building function were compared by
Python AST with base `3f07a0620e05d184f6b11e6940ad00b2c8880407`; they are
unchanged. No JavaScript, default worker instruction or dependency changed.
The new metadata appears only on applicable error responses. The documentation
diagram was rendered and inspected; its flow is conceptual,
not a model-performance benchmark.

Local evidence is retained under
`output/github-trending-20261024/validation/` in the operator workspace, outside
the source checkout. This work does not claim improved live-model accuracy,
remote CI qualification, merge or installation.

## 2026-10-25 — optional Browsentic profile

The isolated integration worktree starts from `9d1fbab4`. It adds seven text
MCP tools only to the explicitly selected `browsentic` profile. The existing
Workbench JavaScript and common `CLAUDE.md` are unchanged; the selected profile
adds a 1,938-byte UTF-8 instruction file. This is a source-size observation,
not a tokenizer, latency or model-quality benchmark.

The full `bash scripts/test-native.sh` run completed **952 tests in 98.595 s**:
**943 passed, 9 skipped, no failures or errors**. The skips remain unexecuted
coverage; this run does not claim live native CLI, browser or provider acceptance.
The focused adapter, profile, installer and shared MCP client run passed
**44 tests**. A separate reviewer confirmed the schemas against upstream
`v0.9.0` and found a Node readiness defect, which was fixed: local readiness
now requires a bounded successful Node 20+ version probe. Synthetic subprocess
checks cover rejected tools/arguments, confirmation errors, cancellation,
timeouts without replay, output budgets and invalid upstream responses.

`bin/setup-browsentic` successfully installed the locked **0.9.0** package in
this worktree; `bin/browsentic check` reported Node **26.8.2**, local compatibility,
`browser_verified: false` and `network_used: false`. The direct npm endpoint
returned `ENOTCONN` from the tool environment. The same package was obtained
through Yarn's npm mirror, verified against the lock's SHA-512 and placed in
the npm cache; the actual installer then used that cache. This does not prove
uncached direct npm connectivity. The lock retains the canonical npm tarball URL.

The packaged upstream `tools` command, which does not start the bridge,
returned **52 page actions**. All six selected page action names and their
adapted argument names were present; status is a separate upstream MCP tool.
No model, real browser operation, pairing, bridge startup or shared service
change was used as validation. Browser/extension compatibility and independent
end-to-end task acceptance remain to be checked during an authorized deployment.

Documentation validation checked **144 Markdown files with zero issues**;
local wiki export produced **14 pages**, without publishing them. The new SVG
was rendered to PNG and inspected for layout. Source and package attribution
are retained with the [adapter provenance](../browsentic/source.json).

## 2026-10-24 — compact triage, delivery reconciliation and smaller backups

CI review found an obsolete assertion requiring exactly 20 Workbench browser
scenarios even though the suite now registers 34. Acceptance now compares the
registered identities, starts, outcomes, final Node plan and successful runner
summary. Eleven event-stream fixtures cover valid growth, omissions, duplicate
identities, skipped/cancelled work and cleanup failures; they run through the
existing Python CI gate tests. All seven Python gate tests passed. The real
built-UI wrapper then passed **34/34 scenarios**, with independent inspection
of its plan, outcomes and summaries. This was Chromium 151.0.7922.34 with
Playwright 1.62.1 on macOS, not Linux CI qualification. Production JavaScript
and its dependencies were unchanged.

The first 19 technically successful metadata reports were not independently
accepted. An initial pattern check flagged 12; subsequent independent review
of all 19 reports, their original receipts and hash-matched frozen inputs found
18 needing correction or qualification. Seven reports contained eight direct
count/name/state contradictions; 15 claimed absent scanning findings without
current scan evidence. One report was consistent within the frozen metadata
scope. Pattern matching alone was therefore insufficient. No historical
reports or acceptance flags were rewritten. The new opt-in `triage-v2` supplies exact host-computed
counts, separates cancelled/skipped runs from failures, and retains immutable
full source envelopes. Across 35 retained occurrences the input total fell
from 374,651 to 176,528 UTF-8 bytes (about 53%); the median fell from 11,211 to
5,190. This is an input-size measurement, not evidence of improved model accuracy.
Completion rechecks the frozen input against its source envelope before adding
host observations to notifications. Model advice remains explicitly unverified.

![Measured input size across 35 retained occurrences](assets/triage-input-size.svg)

The integrated native fixture run completed **915 tests in 115.845 seconds**
(906 passed, nine optional skips), including source-audit preparation, compact
triage and delivery supersession. The new fixture modules are included in the
native CI script, not only run manually. No full FCC-suite rerun is claimed for
this revision. The documentation check covered 143 Markdown files with no issues.

The bounded source-audit helper passed 14 focused tests and independent review.
Review findings tightened Git replacement-ref handling and bounded streamed
metadata reads. A separate live free-model source-review attempt
(`20261024T225055Z-b5ef4e55`) exited without the mandatory structured report;
it remains unverified, not an accepted source audit. Preparation tests and
process exit codes are not evidence of model review quality.

The first compact live review (`20261024T225648Z-4d3b9e1e`) delivered a
structured report on its first attempt in 31.2 seconds. It correctly separated
four failures, ten cancellations and ten successes, and described scanning as
unknown. Independent inspection withheld full acceptance: the model called
some cancellations critical without evidence, described sampled rows as total
workflows, and the host facts were absent. The last defect was reproducible:
canonical archive serialization changed map insertion order before the top-five
projection was recomputed. Stable key ordering fixes that mismatch while
preserving ordered event/action/error lists. All 97 recurring tests passed in
3.716 seconds; a second reviewer checked a seven-row end-to-end fixture and
tampered-input rejection. Fresh occurrences use refreshed inputs; historical
reports and their frozen sources are not rewritten.

The next live occurrence (`20261024T230003Z-542fcffe`) completed on its first
attempt in 31.909 seconds. Independent review verified the full 5,561-byte
input read, matching receipts and attached host observations: 24 sampled runs,
four failures, ten cancellations and unknown current scanning status. The
model narrative still confused five displayed cancellations with the ten in
the sample. Accordingly automatic model-report notices now include verified
host observations and a retained-draft/review-needed notice, without repeating
model prose. Reports without verified observations receive a neutral notice;
the full immutable report remains available locally. The formatter change
passed all **101 recurring tests in 3.748 seconds** and independent review.
Typed GitHub maintenance notices and outbox body identity remain unchanged.

A bounded source-audit pilot of `lib/source_audit.py` and its tests completed
through the free `north` route in 94.478 seconds on its first attempt. Receipts
confirmed complete reads of the three frozen inputs and matching hashes. Its
generic maintainability/coverage recommendations lacked a concrete location,
reproducible concern or proposed correction, so independent substantive
acceptance was withheld. Successful transport and complete reads do not
establish useful review quality.

The second-review package retained identical source hashes and included the
first report. Its bounded live occurrence exhausted three attempts in 745.758
seconds: `omni` timed out after 300.272 seconds, `north` ended without the
required structured report after 55.112 seconds, and `omni` timed out again
after 300.368 seconds. All three retained receipt chains and process/transport
cleanup checks passed. The middle attempt voluntarily ended after 11 of 20
allowed turns; it was not a turn-budget failure. Its prose also falsely
claimed that `_read` omitted `return raw` and that preparation/path tests were
absent. These claims were contradicted by the frozen source. No independently
accepted second review or successful model diversity is claimed. See
[missing-report diagnosis](SOURCE_AUDITS.md#a-process-completes-without-delivering-its-report).

One host-reviewed Telegram status summary received a real API acknowledgement.
The two older notices with uncertain delivery were then marked superseded by
that acknowledged summary, without resending them or rewriting their original
attempt histories. This proves the replacement delivery, not delivery of the
two original notices.

Telegram supersession tests cover actual API acknowledgement, recipient
binding, all-or-nothing validation, idempotent repetition, no replay, and the
preservation of original uncertain events. A replacement acknowledgement never
becomes proof that the original notification was delivered.

Independent backup review found and fixed preservation hazards involving Git
notes/custom refs, symlinked Git metadata, hooks/configuration, inherited Git
environment overrides and recursive output placement. The tests use small
fixtures, including real `tar` extraction, rather than copying production
models. The installed-root read-only preview correctly refuses to omit model
weights without explicitly verified external restore copies.
After the integrated native run, a further independent review found that
custom Git metadata such as `info/attributes` could still be omitted with a
gateway checkout. The final conservative guard retains unknown metadata,
modified templates and special files. All **19 backup tests passed in 7.853
seconds**, including those new regressions, and the reviewer confirmed closure.

The prepared lower-CPU harness runner profile passed 64 profile tests and a
server-side dry-run. Those checks do not establish live runner readiness or
capacity. Activation remains subject to the coordinated infrastructure window
and a fresh aggregate capacity check; pending PR checks are not counted as
successful CI. A subsequent independent audit traced the 13 GiB request / 16 GiB
limit to a shared heavy runner/Docker allowance, not a measured harness minimum.
The successful October 17 run `39046196422`, its launcher configuration and a
retained operator receipt establish historical use of 2 GiB request / 4 GiB
limit with Docker disabled. That receipt records zero limit/OOM events and
restarts, but lacks raw Pod/container/cgroup identity, so it does not establish
an exact peak or qualify today's gVisor and browser jobs. The coordinated first
unqualified candidate is the existing standard 3/6 GiB profile, with a 2 GiB
guest tmpfs cap, one worker and cold/warm measurements of every Linux lane.
Current defaults and the parked pool remain unchanged until qualification.
Inverter-control's remaining Branch Protection finding describes
the documented one-review policy; raising it to two with only the author and
one reviewer available would block ordinary changes.

## 2026-10-24 — recurring maintenance and Telegram delivery

Three collaborating reviewers covered durable task reservations, bounded model
fallback, uncertain process cleanup, GitHub write reconciliation, Telegram
acknowledgements, source scope, stale evidence and timer delivery. The source
baseline passed **842 native tests in 108.600 seconds** (833 passed, nine
optional skips) and **2,240 FCC tests in 475.461 seconds** (2,231 passed, nine
optional skips). Recorded hashes of all 656 source files were unchanged across
both accepted runs. FCC coverage included the installed Claude CLI, isolated
FCC launch/liveness checks and real local headless-browser fixtures; skipped
integrations were three LibreOffice conversions, five installed REA cases and
one live Serena/language-server case. Earlier interrupted or source-drift runs
are retained separately and are not counted as acceptance.

Post-suite review added priority for due retries over new model jobs (while
keeping the GitHub inventory first), per-event social notices, and same-inventory
host-action evidence for project triage. These deltas receive focused regression
checks. The final focused run passed **139 tests in 4.911 seconds**, including
two real-store regressions retaining social events across unsuccessful attempts
and a later quiet retry. The full-suite totals above describe the frozen
baseline, not a claim that the later deltas were included in that full run.
The documentation checker found zero issues across 142 Markdown files.

The read-only live pilot collected **104 active repositories**, used 382 GitHub
API requests and reported no unavailable sections. The production owner policy
uses `4alvit`, `victron-venus`, `open-ott-play` (the verified organization meant
by “ottplay”) and `ha-homelab`, including two archived repositories: **106 total**.
Its first occurrence collected metadata for all 106 using 512 requests, found
23 Renovate candidates and two open selected code-scanning alerts. The count
of 124 failed workflow/branch observations includes historical branches and
is not a count of failing current default branches or source audits.

The typed adapter approved and merged `ha-homelab/scripts#25` in an isolated
live pilot and `ha-homelab/automations#52` in the first production occurrence.
Both branch cleanup results were `already_absent`. The latter occurrence also
had a subsequent read failure for `victron-venus/inverter-dashboard`; it was
correctly recorded **failed**, with the successful merge receipt preserved and
without replaying the whole occurrence. A separate read-only recheck succeeded
and found PR #312 blocked by review/CI, rather than eligible to merge. No failed
record was rewritten as successful.

The host factory materialized **106 separate daily metadata-review jobs** and
one six-hour GitHub maintenance job. Model triage uses the explicit free-model
initial chain `north` then `nemotron`; the live follow-up below records its
replacement. Reports remain proposals requiring independent verification. A confirmed private Telegram chat acknowledged the synthetic
setup message (message ID 606). Credential values and private chat configuration
remain outside version control.

A colorful SVG diagram was rendered and visually checked. New functionality
adds no JavaScript and no default worker startup prompt. The local deployment
uses an explicitly reviewed feature preview stacked on PR #51; queued private
CI is not counted as passed, and disabled MCP clients still need reconnection
before their own live transport can be claimed as tested.

### Live deployment follow-up

The first installed model pilot (`20261024T193813Z-9b36c7d5`) returned prose
without a structured report and was **not accepted**. It exposed a separate
ordinary OpenRouter instrumentation gap: all converted responses ended, but
there was no upstream local-close receipt. The schedule correctly paused as
`uncertain`, rather than replaying it or claiming success. The fix uses
request-owned HTTP transports and records response/pool closure only after
actual cleanup. No scheduler closure criterion was weakened. The focused
transport/liveness group ran 109 tests in 7.349 seconds, with one optional
installed-CLI lease test skipped; it included real loopback cancellation and
an installed-FCC conversion/closure fixture. Independent review added regressions
for in-flight cancellation, late headers, environment proxy selection and SDK
redirect defaults. The combined final feature/transport group passed 157 tests
in 8.476 seconds. The macOS timer can optionally ensure the owned FCC proxy is
running; Linux rejects that option and retains its process-group cleanup policy.

A host-only `reconcile-model` operation now records an explicit operator stop
verification for a model-analysis occurrence, without rewriting its original
state, replaying it, or accepting its answer. A separate resume permits a new
occurrence. GitHub writes and Telegram delivery cannot use this escape path.
The task prompt also explicitly requests the structured reporting tool.

The real first GitHub summary was acknowledged by Telegram as message 607.
Inverter-control PR #344 passed 19 checks and merged at `05a3a848`; fresh
Scorecard run `40126202657` reported no local vulnerability findings. Alert
#1339 was `fixed` at 2026-10-24T19:39:48Z, not dismissed. Only branch-protection
alert #5 (one required reviewer versus Scorecard's recommendation of two)
remained open. No repository protection was weakened to clear that score.

Shared CI recovery was also delivered: [toolkit PR #254](https://github.com/victron-venus/venus-os-ci-toolkit/pull/254)
merged at `d24d978`, and [inverter-web-vitrine PR #37](https://github.com/victron-venus/inverter-web-vitrine/pull/37)
merged at `268efdd`. The consumer's default branch was verified to use the new
pin. Its CI gate and five browser targets (Linux Chromium, Firefox and WebKit,
Windows Chromium and macOS WebKit) passed. No runner or node infrastructure was
changed for this delivery.

### Automatic fallback and policy rotation

A second real `4alvit/4alvit` occurrence (`occurrence-7df1aa0547c74f9d94c551cd455c126c`)
exercised all three bounded attempts without manual intervention between them.
The first `north` attempt exceeded its turn limit after an invalid oversized
citation; `nemotron` then returned HTTP 404. The third attempt, `north`, produced
a valid structured report and verified evidence-read receipts. All three
attempts had verified local transport closure, so retries were safe. The final
runner was `20261024T194453Z-9a1fbb9c`. This establishes the retry mechanism,
not narrative accuracy: the model described absent code-scanning findings even
though that repository's scanning scope was unavailable. The result remains
`independently_accepted: false`; no fixes or merges were authorized from it.

The replacement free route `dots` passed a synthetic tool round-trip through
the installed proxy (HTTP 200, 4.662 seconds, receipt
`probe-e90506c448a0e31e`). Catalog pricing was zero at observation time; the
requested route is not proof of the physical upstream model. Factory policy
generations allow replacing a failing chain without resetting GitHub baselines,
erasing prior attempts, resuming paused jobs or accepting uncertain results.
Independent review also caught a projected-capacity edge: new generations now
fail before changes if they would reach the 1,000-row inventory bound. All
78 recurring-task tests passed in 3.863 seconds after this correction.

Readable notification labels are persisted from verified host policy at finalization;
model output cannot choose a repository name and historical message bytes stay
unchanged. Independent review fixed a corrupted-source-metadata edge without
relaxing actual job validation. The final focused scheduler/service/review/analysis
group passed 83 tests in 3.246 seconds.

The `dots` repository-review pilot reached the eight-turn limit after 139.773
seconds without a structured report; its closed attempt was correctly retryable.
A protocol smoke test alone therefore did not qualify it as the primary review
model. The `omni` fallback passed a synthetic tool round-trip in 7.779 seconds
(HTTP 200; receipt `probe-f1de526f076ade95`). No source-review quality claim is
made from that probe.

The factory now accepts an optional `max_turns` policy. Its default of eight
preserves old job identities; the reviewed v3 policy uses 12 while retaining
180-second attempt and 1,800-second occurrence limits. Generic task guidance
also asks workers to reuse retrieved evidence, preserve unknowns, and repair
invalid report fields without restarting analysis. These changes passed
85 focused tests in 4.022 seconds and the 142-file documentation check. This is
an explicit policy revision, not a claim that longer budgets guarantee accuracy.
A final 60-word per-job clarification explains optional empty citations, exact
UTF-8 quote ranges and unobserved status flags. Evidence validators are unchanged.
The same 85 focused tests passed in 4.095 seconds after that clarification.

### Installed recurring service

The final feature runtime was deployed locally from signed commit `77b066c`.
The v4 factory retains 425 jobs: 106 active daily metadata reviews, one active
six-hour GitHub inventory, and 318 paused jobs from earlier policies. The v2
and v3 pilot occurrences were paused between closed attempts while their
policies were replaced; their incomplete records were not relabeled successful.
The active chain is `north` then `omni`, with 12 turns and three bounded attempts.

The macOS LaunchAgent completed its first real tick and delivered retained
completions to the confirmed Telegram chat (message IDs 608 and 609). Its owned
FCC proxy remained alive after the tick; the installed Workbench health check
passed. Credentials, logs and the SQLite store retain private permissions.
The MCP connection remains disabled and is not claimed as tested by this host
service deployment. No local inference model was started.
The final v4 pilot also exercised a prose-only North completion and an Omni
attempt timeout: both remained unaccepted and were eligible for retry only
after verified cleanup. This is not a claim of reliable free-model task quality
or full autonomous source auditing. The enabled timer continues the repository
queue; the reviewed operational summary was acknowledged by Telegram as message
610. Failure, execution success, delivery and independent acceptance remain
separate states.

## 2026-10-24 — beta.4 source-preview revalidation

Two independent agents rechecked the provider discovery implementation,
operator examples, source provenance and diagrams without finding a new
runtime defect. A third agent audited the queued CI jobs and their actual
runner configuration; the shared-runner owner chat independently corroborated
the infrastructure diagnosis. This follow-up changes release documentation, troubleshooting and isolation
of four runner cases and browser readiness fixtures, not runtime behavior or
dependencies.

The source-preview candidate was built from signed commit
`eb1023a5f5eec1f0c17331b49c7532d5b6ec0336`, verified with the trusted packaging
tool and extracted into a new directory without `.git`. All **634 source file
hashes** were recorded before the accepted validation runs. An earlier attempt
started a test before extraction/hash recording completed; it was interrupted,
retained separately and excluded from acceptance. Accepted runs use a fresh,
fully extracted directory.

The extracted native lane ran **710 tests in 151.802 seconds: 701 passed and
nine optional integrations skipped**, using ordinary Python 3.14.7 without
importable FCC. Skips were two installed Claude fixtures, one FCC launcher,
four installed REA fixtures and two Pillow image fixtures. All 634 recorded
source file hashes matched after this run.

The first full extracted FCC run executed **2,105 tests in 567.523 seconds**
and ended with **two timeout errors in subcases of one test**, plus nine
optional skips. The failures were the FIFO and directory variants for
`instructions/desktop.md` in
`test_nonregular_required_instructions_fail_without_blocking_or_launching`;
each exceeded the existing five-second child-process deadline. This run was
not accepted as a pass. All 634 recorded source hashes still matched.

A bounded diagnostic reproduced both timeouts. Native stack samples and a
Python traceback with open-call timing located the wait at
`worker_instructions.py:60`: opening the restored **regular `CLAUDE.md`** with
`O_NOFOLLOW | O_NONBLOCK`, before reaching the invalid desktop instructions.
The original test reused one fixture across FIFO, directory and restored-file
transitions. The four invalid-file cases now use separate test methods and
fresh fixtures, retaining the five-second deadline and every rejection,
no-artifact and no-worker assertion. No runtime timeout was increased. This
removes the incidental path-history dependency; the underlying macOS open
latency cause remains unproven and arbitrary regular-file opens are not
claimed to have a hard deadline.

All four isolated cases passed twice (1.115 seconds and 0.965 seconds), and
an independent review confirmed that no assertion or timeout was weakened.
Signed test-only commit `5979e1e59a3c1e1a8887a71671a73e0d431da695` was packaged,
verified and extracted afresh. Its manifest differs from the native-tested
candidate only in `tests/test_runner.py`. Its changed test methods are not
selected by the native lane; the five fixture helpers reused by native
liveness tests are AST-identical. Runtime files and dependencies remain
byte-identical.

The second full extracted FCC run executed **2,108 tests in 512.812 seconds**.
All four isolated instruction cases passed. The run still ended with **one
failure and nine optional skips**: the nested headless browser suite reached
`Session.frame` immediately after replacing an iframe, before its navigation
was ready, and correctly received `ORIGIN_DENIED`. That full run is not recorded
as a pass. Its 634 source hashes remained unchanged. The increased count is
from splitting one four-subcase test into four methods, not additional feature
coverage.

A controlled fixture held the replacement iframe response and observed its
empty initial URL. The origin guard rejected it before loading; after release
and navigation to the expected fixture URL, the original snapshot was rejected
as stale with zero dispatches. The browser fixture now waits for its owned
frame content with a five-second bound before guarded inspection, including
initial setup. Its replacement case deliberately holds the response and
asserts the pre-load origin rejection before checking stale identity. No
production origin check, action replay rule or runtime file changed.

The complete headless/lifecycle Node suite passed **33/33 with no skips in
2.990 seconds**. Signed fixture-only commit
`7dca9884c665f9251e091bce70c2e8ffbafc03df` was then packaged and extracted.
The five affected Python cases passed **in 4.724 seconds with no skips**:
the headless wrapper (which includes the 33 Node checks) and all four isolated
instruction cases. Those counts overlap and must not be added. All 634 source
hashes matched after the extracted checks. Compared with the second full-run
archive, only `headless/test_headless.mjs` changed.

There was **no third full-suite run after that browser-fixture-only fix**.
The two failed full-run records remain visible; this is a full-run-plus-focused
correction record, not a claim that the final commit passed one monolithic
suite. The nine optional FCC skips were three real LibreOffice conversions,
five installed REA checks and the live Serena fixture. They remain unqualified.
Tests ran on Apple Silicon macOS using synthetic/loopback fixtures, including
installed Chromium and Claude CLI fixtures where enabled; no live provider
inference was performed by these validation runs. Linux and Windows were not
qualified here.

Documentation validation checked **139 Markdown files with no issues**, and
all **14 maintained wiki pages** exported locally. The separate GitHub wiki
was not published. The existing provider SVGs and runtime assets are unchanged.
The final release notes and manifest record the documentation-only packaging
step after these checks and the published source identity.

At the infrastructure audit checkpoint, the exact CI and automation ARC pools
both had `minRunners: 0` and `maxRunners: 0`. Their listeners and controller were
healthy, but the pools were parked. NUC had 60m unreserved CPU by requests; the
CI worker required 700m including runtime overhead. Another repository's
pending worker also reserved shared quota. Enabling the pool alone would not
resolve those constraints. Five PR #51 jobs remained queued; older cancelled
checks in the PR stack require fresh runs after recovery. These are observations
at the checkpoint, not a permanent capacity estimate or a CI pass.

No runner, quota, placement, workload or installed service was changed.
`syn` remains excluded. See [queued private CI troubleshooting](TROUBLESHOOTING.md#private-ci-is-queued-rejected-or-using-the-wrong-python-environment)
and the [beta.4 operator guide](releases/0.1.0-beta.4.md). Retained local logs,
manifest comparisons and the bounded read-only CI audit are under the
development checkout's ignored `output/beta4/` directory. Publication and exact
final source identity belong to the release notes and manifest; this record
alone does not assert a published, merged or installed release.

## 2026-10-23 — pinned provider candidate discovery

Three agents separately implemented discovery, reviewed its input and transport
boundaries, and prepared the provider analysis and diagrams. The change starts
from harness `6b3c2c03a871d9f16822ddd64478e9077183ee1c` and adopts only the
CC0 data and license from `mnfst/awesome-free-llm-apis` at
`639807877a43bb85b34348ccf7146d7376fc75eb`. No upstream executable, workflow or
agent skill was installed. See [the guide and source record](PROVIDER_CANDIDATES.md).

The raw 50,068-byte catalog matches SHA-256
`368969e6647125d4ebbdccd832e078388425fe4f5c68304ff8d580240e9edceb`.
Independent counts establish **17 providers, 134 rows, 128 exact-ID entries
and six aggregate rows**. These are stored catalog entries, not independently
qualified models. No provider request, credential activation or inference
route change was performed.

All **29 focused discovery tests passed in 0.729 seconds** on ordinary Python
3.14.7 with no importable `free_claude_code`. They cover strict JSON and schema
validation, duplicate identities, bounded pagination, source hashes, regular
files, candidate-only outputs, synthetic credential canaries, exact registry
overlap without runtime imports, HTTP framing/truncation/redirect rejection,
the parent deadline, and atomic publication without replacement. Network seams
are mocked and unmocked downloads are blocked. During development, one
intermediate test run reached the fixed public GitHub data URL while the mock
seam was being renamed; no model endpoint was contacted. The final offline
tests include a guard against repeating that mistake.

An explicit live metadata fetch separately retrieved the pinned GitHub JSON.
The saved snapshot's raw bytes matched the shipped catalog and expected hash;
the file mode was `0600`. Listing that snapshot returned the same candidate
records as the bundled source. Plain-Python list/inspect commands also passed.
This validates the catalog transport, not provider availability or model quality.

The native-only suite ran **710 tests in 127.606 seconds: 701 passed and nine
optional integrations skipped**. The skips were two installed Claude CLI
fixtures, one installed FCC launcher fixture, four installed REA fixtures and
two Pillow-dependent image fixtures. This lane deliberately used ordinary
Python without FCC. The focused discovery cases are included in the native
total, not additional coverage. Source, test, script, policy and data hashes
matched before and after the run across all **416 recorded files**.

The full FCC fixture suite then ran **2,105 tests in 545.091 seconds: 2,096
passed and nine optional integrations skipped**. This run enabled the installed
headless browser and Claude CLI loopback fixtures. Its skips were three real
LibreOffice conversions, five installed REA checks and the live Serena fixture.
Those integrations remain unqualified. The discovery and native cases overlap
this suite; the totals must not be added together. All 416 recorded file hashes
still matched after completion. Logs and local verification artifacts are kept
in the development checkout's ignored `output/provider-candidates/` directory.

The two accessible SVGs were regenerated deterministically from the pinned
catalog, rendered in Chromium and visually inspected. Their inventory labels
match the raw data, and no text extends outside the view box. Documentation
validation checked **138 Markdown files with no issues**. Export of all
**14 maintained wiki pages** succeeded with links to this feature branch;
the export was not published to the separate GitHub wiki.

No JavaScript, dependency lock, worker instruction or runtime model registry
changed. The catalog is host-side data and is never injected into worker
startup context. The installed checkout and running services were not upgraded;
Linux and Windows operation and live model task acceptance are not established
by these macOS checks. Local results are separate from remote CI and merge status.

## 2026-10-23 — Jev-inspired browser observations and identity guards

Three agents reviewed `browser-use/jev-ultrafast` at
`1231850a0bf1a0c0341fe408ef1668dbbfdfac46` and compared it with harness baseline
`1a7fb208`. The resulting changes use the existing browser/headless adapters;
the upstream agent, TypeSafe API and text helper were not installed or called.
See [the design, usage and size record](BROWSER_EFFICIENCY.md).

Four real headless counterexamples failed against the baseline and passed after
the identity fix: identical target replacement before resolution, same-URL main
document reload, same-URL iframe reload and identical iframe replacement. The
new tests also check unchanged targets, handle disposal and prevention of
consumed-snapshot replay. The focused Node suite passed **33 tests with zero
skips**; the seven focused Python tests include that Node invocation and are
not an additional 33 cases. A separate reviewer reran all seven cases in the
identity group successfully.

Real MV3 acceptance passed **21/21 scenarios on each of two installed engines**:
Playwright 1.62.1 / Chromium 151.0.7922.34 and Playwright 1.64.0 /
Chromium 156.0.8078.4, on Apple Silicon macOS with Node 26.8.2. Each run used
a disposable browser profile, loopback-only fixture permission and synthetic
native messaging. Both recorded the same final `core.mjs` SHA-256:
`a95df791e5aa2105ee583732faae54652b62644c50765965c1ff27e034e31811`.
These runs do not qualify Linux/Windows, a personal Chrome profile, the installed
native host or real model completion.

The extension scenarios check legacy/full and interactive views, operation
compatibility, actual candidate truncation, readonly changes, covered/offscreen
controls, unchanged and replaced nodes, relevant/irrelevant context changes,
oversized context, one-time dispatch and autocomplete ready/timeout/replacement
observations. Controller fixtures separately exercise cancellation and navigation
during readiness observation. Independent review reproduced and fixed two
additional defects: changes hidden beyond a truncated context and editable text
leaking through an ancestor's name. Tests now require explicit incomplete-context
rejection and absence of direct/nested editable canaries in compact output.

Both real extension runs measured the same synthetic long page: **22,930 bytes
for full and 2,946 bytes for interactive**, with 11 and 10 targets respectively.
This is **87.2% less UTF-8 JSON**, not a token count or task-speed measurement.
The [size record](BROWSER_EFFICIENCY.md#local-measurements-on-23-october-2026)
also discloses extension/headless source growth and the 69-byte Chrome catalog
increase. Worker instruction files, Workbench source and dependency locks are
unchanged. The accessible process SVG was rendered and visually inspected.

The final full FCC fixture suite ran **2,076 tests in 452.979 seconds**, with
**2,067 passed and nine optional integrations skipped**. It enabled the installed
headless browser and Claude CLI loopback fixtures. Skips cover three real
LibreOffice conversions, five installed REA checks and the live Serena fixture;
these integrations are not qualified by this run. All 409 recorded source/test
file hashes matched before and after the suite. Evidence and logs are retained
under the development checkout's ignored `output/jev-browser/` directory.

An earlier full run failed two five-second subprocess checks for nonregular
instruction files. Six fresh discovery-plus-test probes subsequently passed,
as did that test in the final full run without concurrent test jobs. The exact
cause remains unproven; no timeout, file guard or assertion was weakened. The
failed log is retained separately. A still earlier run was interrupted after
review found a source defect and is not counted as successful validation.

## 2026-10-23 — local GGUF, scrcpy and focused DeepSeek adoption

Reviewed DeepSeek Harness at `687f282e8625c6b8d11ff58211a90524be2e4317`
and dsh-pet at `2fa04a5133988a1ca901558e9a18f55845128b41`.
The [adoption record](DEEPSEEK_ADOPTION.md) separates the implemented receipt
repetition diagnostic from already-covered capabilities and rejected duplication.
The [dsh-pet assessment](DSH_PET.md) is a proposal for an optional companion;
its Electron app and status bridge were not installed or implemented.

On this Apple Silicon Mac, the official scrcpy 5.0.1 `macos-aarch64` archive
passed its pinned SHA-256 and executable architecture checks. Installation into
the stable checkout and `scrcpy --version` succeeded. No Android device session
was opened, so device display/input support is not qualified by this test.
Independent review found and fixed an early-exit descendant leak; a real fork
regression confirms cleanup. Non-object installation receipts now fail cleanly.

The exact user-supplied 18,498,573,856-byte GGUF passed SHA-256
`bc7a6cf2bcc78d1190aaf04d1ab1c5cb845b6ff23aa0e7d24fe0d2ea6d3a7c7c`.
Metadata reports `qwen35`, 27,320,697,856 tensor parameters and mixed Q4_K_M
quantization. Its internal model name differs from the filename; no additional
claim about training provenance is made. APFS cloning preserved the download
and the old model weights without a full-size duplicate allocation.

The first live import correctly refused activation because our fixture assumed
Ollama's old manifest directory. We fixed verification to use the pinned
0.40.3 runtime's exact v2 tag links and content-addressed manifest blobs, added
regressions and reran import. Both new tag digests were
`4095b1b558d11fd98fefc652f047575d4e1fe71be9da549663a3c8114e869c60`.
The old managed tag was present in the v2 directory, although the first
inspection looked only at the legacy directory. Recreating its alias from the
retained source was idempotent: its digest matched the saved old configuration. Actual rollback and return to the new selection
both passed verification, without model downloads.

The local FCC protocol probe `probe-e5a127743f8b2d73` passed a tool roundtrip in
15.079 seconds. Run `20261023T130624Z-7c44d351` then completed a synthetic
Read → Write → Read → report task in about 61 seconds. Independent host checks
compared the exact two-field JSON, random nonce and eight doubled integers with
an expected file outside the worker directory. Those assertions passed. The
model's report inaccurately called the input eight lines; the input contained
one JSON data line with eight numbers. Correct output does not make every
narrative assertion correct. The runner's independent acceptance flag remained
false; host checks are separate evidence, not a rewritten model report.

Runtime logs confirmed Metal on Apple M5 Pro and **66/66 layers offloaded**.
Ollama reported 20,209,362,533 bytes for the loaded model and GPU allocation,
with a 65,536-token context. Logs recorded a 2,176 MiB Q8 KV cache and 149.62 MiB
recurrent state. The host was already using swap; these observations do not
establish spare memory, universal task quality or comparative throughput.
MTP draft decoding stayed disabled. Only text/tool use was tested; no vision
projector was installed. The isolated route had no cloud fallbacks.

The full FCC fixture suite ran **2,072 tests in 504.146 seconds: 2,063 passed
and nine optional integrations skipped**. Source hashes were unchanged during
that accepted run. An earlier run was interrupted after a source correction
invalidated its loaded-code checks; it is not counted as validation. After the
full run, a final console-only fix changed missing telemetry from fabricated
zero counters/preflight to an explicit unavailable state. All **33 console
tests** then passed with standard Python, including three new regressions.
The 12 scrcpy regressions and local import tests are included in the full total,
not additional coverage. Documentation validation checked **136 Markdown files
with no issues**. No browser JavaScript, dependency lock or worker startup
instructions changed in this patch.

The reviewed code revision `be7abbb5588efa43c7d39bafe42d87041d360325`
was installed at the stable `~/victron/claude-harness` path after stopping the
Workbench service, confirming the parent MCP entry was disabled and backing
up stopped state. The old installation branch and original model store were
preserved. The stable installation's fresh probe `probe-b303f99f3c63b470`
passed a tool roundtrip in 13.874 seconds, and workspace Read/Write readiness
passed. Existing FCC endpoint registration already matched; no provider
credentials or default model changed. The local proxy/model server were then
stopped to preserve their initial operating state. Start them explicitly using
the commands in [Local models](LOCAL_MODELS.md). This is a reviewed feature
installation: PR #49 is stacked on PR #46 and remote CI remains separate.

## 2026-10-21 — independent task-view review and recovery fixes

Three reviewers examined backend guidance, UI lifecycle/races, and
documentation/packaging at `8c3ec332a3e4955b8f183e75d936e8b6bd38a6b8`.
The review reproduced stale guidance after a browser offline event and after
opening a cached task during a host outage. The fix invalidates older state and
detail requests and withholds cached guidance until fresh detail succeeds.
An additional failing unit test showed that a persistent running VM forced the
active polling rate without any task; only environment transitions now do so.
These fixes do not change job dispatch, retry or acceptance authority.

The final UI check passed **21/21 tests**. Browser acceptance passed **34/34
Chromium scenarios in 15.027 seconds**, including three outage regressions and
a controlled-clock test of actual state requests at 15/3 seconds, 6/12-second
failure backoff, recovery, hidden-tab pause and immediate visible-tab refresh.
These tests use synthetic loopback jobs, not public models or live services.

The full FCC fixture suite ran **2,033 tests in 461.619 seconds: 2,024 passed
and nine optional integrations were skipped**. It included the installed
Claude CLI 2.1.267 against a synthetic loopback provider. All **361 frozen
source/test hashes** matched after the run. The separately executed 12 backend
observation tests overlap this suite and are not additional coverage.
Documentation validation checked **133 Markdown files with no issues**.

The fixes add **170 bytes** to the initial JavaScript graph compared with
`8c3ec33`, or 60 bytes gzip, with unchanged dependencies; see
[the size record](UI_PERFORMANCE.md). Source review and local fixture success
are separate from remote CI completion and installation. No installed runtime,
provider routes or CI infrastructure were changed by this review.

## 2026-10-21 — Workbench task progress and quiet observation

The Harness Studio source review used commit
`c5bce41966303b010a97fc88ecf677ee2893e20f`; the implementation starts from our
console baseline `c6958a2c7d6c007303d3fd8a2696165f4684e786`. The upstream app was
not installed or executed. The [task-flow guide](WORKBENCH_TASK_FLOW.md) records
the adopted ideas and the boundaries intentionally retained.

Independent review passed all **12 Workbench observation tests**, including
real subprocess output, cancellation, queue blockers, malformed historical
receipts and explicit host acceptance. The UI check passed **20 tests**:
16 localization checks and four polling-policy tests. Browser acceptance passed
**30 Chromium scenarios in 14.908 seconds**, including ten new task-view
scenarios. These cover all five languages on a 390-pixel viewport, literal
untrusted evidence, blocker navigation and keyboard focus, unknown guidance,
state/detail failures, and a delayed pre-disconnect response that must not
restore current guidance. These are synthetic loopback fixtures, not real
provider or model acceptance.

The browser captures of the desktop task view and Russian mobile view were
visually checked, alongside the process SVG. New logic remains in the lazy
result panel except for the small polling helper. With Node 26.8.2 and unchanged
locked dependencies, the initial static JavaScript graph grows by **782 bytes
(0.23%)**, or **263 bytes** with same-runtime gzip level 9. The total across all
lazy languages and panels grows by 12,456 bytes; see
[the complete size method](UI_PERFORMANCE.md).

Independent review corrected two issues before this checkpoint: persistent
idle terminals must not keep metadata polling at the active rate, and a late
detail response from before a disconnect must not undo the unavailable state.
The documentation also distinguishes retained raw output from verified reports
for unsuccessful jobs. No worker startup instructions, dependency pins,
installed services, model routes or CI infrastructure changed.

The complete FCC fixture suite passed **2,033 tests: 2,024 passed and nine
optional skips**, in **479.365 seconds**, including Claude CLI **2.1.267**
loopback fixtures. All 361 captured source/test hashes still matched after the
run. The independent observation checks overlap this suite and are not added
to its count. Documentation validation passed **133 Markdown files**, with no
issues. The installed checkout was not replaced; these are source and fixture
results, not deployment or remote CI acceptance.

## 2026-10-21 — short completion deadline and missing finalization

A separate read-only microreview on installed revision
`985f36820706f0a027004b68ea80fd677566a74b` exposed a local finalization failure.
The 1,239-byte Swift source was read completely. The requested limits were
100 seconds overall, 60 seconds for the primary attempt, a 30-second report
reserve and zero task retries. After shared reservations the effective primary
allowance was 54.413 seconds; the completion allowance was 29.301 seconds.
Neither attempt produced a report. The surrounding command returned exit 2
after 101.379 seconds, including console startup and shutdown.

All four local HTTP streams were sealed and positively closed. Shared use was
four of eight dispatches, two of four tool calls and 2,870 of 8,192 tool-output
bytes. The primary runner retained its timeout and verified cleanup. The
completion runner did not write a final result: the controller ended
`uncertain` with `TimeoutExpired` and the completion status remained `running`.

The private launcher traceback identified a process-cleanup failure. A group
signal returned `EPERM`; the fallback process-table inspection timed out, and
`subprocess.run` waited while reaping that inspection child. The controller's
termination signal interrupted cleanup, after which another cleanup attempt
also raised. An authenticated stop subsequently returned `stop_pending`.
A later read-only check found neither retained leader PID nor members of the
candidate process groups. That observation does not replace the missing
authenticated cleanup receipt, and the model task remains unaccepted.

The follow-up addresses bounded process inspection, retained cleanup failure,
the controller's completion cleanup reserve and the misleading console link
to a missing result. It does not rerun the model, rewrite the historical
failure, install a new runtime or change CI infrastructure. The earlier full
suite and live results below qualify their stated revisions, not this follow-up.

Before the full-suite checkpoint, 15 focused runner tests passed in 20.158
seconds, 38 retry/completion tests passed in 11.718 seconds, and 27 console
tests passed. These groups overlap the later full suite and are not additive.
The same real subprocess test with a deliberately stalled process inspector
and repeated termination signals failed on the previous runner: it exited on
SIGTERM instead of preserving a failed result. The repaired runner returned
exit 1 with the original timeout reason, an unverified-cleanup receipt and no
second cleanup attempt.

Controlled-clock regressions cover the short 100/60/30-second budget, exhausted
cleanup, cancellation, missing results, wall-clock rollback and malformed
terminal-status/cleanup fields. The old controller left a nested `running`
state and only three seconds to drain; the repaired controller retains its
12-second drain reserve and ends the nested stage as finished or uncertain.
An independent reviewer exercised all 13 subcases in the two new controller
tests, reran the 27 console tests, checked the owned-process boundary and
approved the frozen seven-file implementation/test snapshot.

The first full native lane at `61bc34c90384af8d0f6eae17bea390c6a85628b7`
completed 634 tests in 157.350 seconds with two failures, one error and nine
optional skips. Delivery-evaluator fixtures expected the former cleanup
exception API, fixed three-second reap timeout and `subprocess.run` inspector.
The broader check also exposed an integration requirement: host workflow checks
must turn an unverified cleanup receipt into failure, and library calls from a
background thread must retain caller-owned signal handling. The compatibility
follow-up preserves those contracts rather than treating this failed suite as
a passing qualification. The follow-up also applies explicit cleanup failure
to retry and report-completion admission, including a failed admission seal
after an otherwise stopped worker group. Legacy receipts may omit the new
field; a present invalid value cannot authorize recovery.

Compatibility checks passed 48 delivery/workflow tests, 22 retry tests and
18 completion tests. Separate real-process checks covered background-thread
cleanup and repeated signals. Counterfactual tests reproduced an incorrectly
accepted evaluator result when cleanup returned an unverified receipt; the
adapter now rejects it. Six source/child completion subcases also reject
explicit false, null or string cleanup flags. Independent review verified these
failure paths and the new frozen implementation before repeating the full lanes.

At signed runtime commit `2fcd134d0f861749089aaa7de609db67bba96424`, the complete
native lane passed **640 tests: 631 passed and nine optional skips**, in
**90.942 seconds**, using Homebrew Python 3.14.7 without FCC installed in that
interpreter. This includes the previously failing evaluator cases. Independent
review approved the compatibility change and verified that the installed
runtime remained unchanged.

The complete FCC fixture lane at the same signed runtime commit passed
**2,032 tests: 2,023 passed and nine optional skips**, in **465.135 seconds**.
The lane included Claude CLI **2.1.267** against inert loopback fixtures and
the FCC converter, with the Python non-loopback network guard enabled. All
106 files in the frozen runtime manifest still matched after both suites.
The native and FCC counts overlap and must not be added together. A final
independent documentation review found no blocking inaccuracies; the local
documentation checker passed all 132 Markdown files. These results qualify
the source change, not a newly installed runtime or a successful live model
review. The historical microreview above remains unsuccessful.

## 2026-10-21 — owned cleanup and reserved report completion

The follow-up closes a measured gap in the earlier console candidate: cancellation
before response headers and non-success HTTP responses did not retain sufficient
local cleanup evidence. Three real loopback HTTP/subprocess regressions failed
on the original implementation and pass with request-owned transports. Closing
one request does not close a concurrent sibling. Cleanup remains bounded at
three seconds; failure, interruption and borrowed preheader transports retain
uncertainty. This is local resource evidence, not proof of remote cancellation.

An independent review passed 24 focused tests, including 13 adversarial completion
tests. A second reviewer checked all 105 frozen runtime hashes, independently
reproduced the three original receipt gaps as fixed, and passed 16 overlapping
completion tests. These counts overlap and must not be added together. Checks
cover actual tool calls, authenticated report binding, duplicate/nonfinite JSON,
original citations, unread sources, partial coverage, shared dispatch reserves,
changed inputs, deadline expiry, ambiguous launch and refusal to replay an
existing controller. Original failed-run bytes remain unchanged.

The installed Claude 2.1.267 reporting fixture returned a stored structured
report followed by acknowledgement using exactly two synthetic loopback API
requests and zero task tools. It used the same three-turn cap as completion.
This qualifies CLI/reporting plumbing, not model reasoning or live task quality.
The new evidence-profile report-only runner regression also failed on the
original candidate and passes after the explicit profile allowance.

The plain Homebrew Python 3.14.7 native-only lane completed **622 tests: 613 passed
and nine optional skips**, in **147.393 seconds**. An earlier full native attempt
had one 15-second timeout in an existing REA fixture; the unchanged exact test
passed independently in 1.394 seconds and the complete lane then passed. The
host was heavily loaded, which is a possible cause rather than a proven one.
Both attempts are retained; the timeout limit was not raised.

The first full run completed 2,014 tests in 900.805 seconds with one failure
and nine optional skips: an existing Git-host backpressure fixture expected a
new real Python subprocess to produce repeated read readiness within 50 ms.
The deadline error itself was correct; the fixture observed zero read attempts.
An unchanged exact rerun passed in 0.111 seconds. The test now advances a
controlled monotonic clock on real injected EAGAIN events, with the same
50 ms logical deadline and a separate real-time watchdog. All 16 Git-host tests
passed after that test-only repair; production Git-host code was unchanged.
The second full run at signed commit `e559a193806621dd80798b45d8501dd1fe8b551e`
completed 2,014 tests in 673.132 seconds, with one failure, one error and nine
optional skips. Both remaining failures were in existing coordinator fixtures:

- Concurrent pool construction exceeded the configured two-second SQLite writer
  wait. The unchanged exact test passed in 3.351 seconds. A separate controlled
  lock probe refused with `SQLITE_BUSY` in 2.109 seconds and attached successfully
  after release, without creating jobs. This establishes bounded contention,
  not a deadlock, corruption or a guarantee of admission under heavy load.
- The stdio saturation fixture discarded failed nonblocking writes. A bounded
  instrumented probe reproduced four failures in 12 runs; missing response IDs
  matched request writes returning `None`, including both missing malformed
  envelopes from the full run. Successful replies arrived promptly. The fixture
  now uses the diagnostic client's deadline-bounded full-write method; the
  two-second response limit and production server are unchanged.

These failures are retained rather than replaced by isolated passes. Final
verification and live post-install results are recorded below.
The corrected MCP module passed ten tests; an instrumented saturation check
received every expected response with no unsafe raw writes. A final overlapping
console/diagnostic-client/MCP lane passed 46 tests in 16.376 seconds. It includes
the console's retry and original-attempt reason display, privacy canaries,
partial writes and backpressure. Independent review approved both narrow fixes.

The final guarded full suite at signed runtime commit
`a3d12814796297560411d6f8f3887d945c3a294b` passed **2,015 tests: 2,006 passed and
nine optional skips**, in **626.126 seconds**, with the installed Claude 2.1.267
loopback checks enabled. All 105 files in the delivery runtime manifest remained
unchanged through this run. The skips cover three LibreOffice, five installed-REA
and one Serena integration fixture; they are not live acceptance of those
optional integrations. Full-suite log SHA-256:
`60c89e4ff0eab927db2df73c53b6441789ef1894eee25acd536d2b7d2a3fa710`.
Private evidence is retained in `analysis/harness-completion-fix-20261021` beside
the checkout. The initial repair freeze manifest SHA-256 is
`621f8aa8af2f634bcdfcf20480f09fa4602b0aac7141234c5ffcb63648cfbad6`.
The final delivery manifest, including the reviewed console-display delta, is
`09a0c856ea15c35197f34692a4d75efc2ffba16e4756e5cfe145fbd4822c4edc`.
No JavaScript code, dependency or bundle was changed.

### Installed candidate and bounded live outcome

Signed candidate `a3d12814796297560411d6f8f3887d945c3a294b` was installed only
after parent MCP disconnection, an empty active-job inventory, stopping the
owned proxy and verifying a private state/source backup. All 105 selected
runtime files matched the delivery manifest. Launcher/adapter compatibility,
proxy restart and the selected evidence-profile doctor passed. Parent MCP
reconnection is a separate check and was not claimed by this CLI validation.
The final console-only delta also passed all 22 tests on plain Homebrew Python
3.14.7 in 0.400 seconds, supplementing the earlier complete native lane.

The live trial used the same frozen three-file source packet as the earlier
failed review: 25,894 source bytes, with a clarified per-file indexing and
8,192-byte read-page instruction. Controller `20261021T153341Z-92619e93` had a
420-second overall cap, a 180-second attempt cap and a 120-second report reserve.
The first run, `20261021T153342Z-cdb3689e`, indexed three files and read all their
bytes in four calls, without tool errors. It then produced reasoning without a
report and reached its wall-clock cap.

Local closure was verified, and the controller automatically launched the
separate report-only run `20261021T153645Z-0c4d9365`. It used the retained source
text and made no task-tool calls. This run also reached its wall-clock cap;
neither run submitted a report. The controller stopped after 304.72 seconds with
exit 2 and `completion_failed`, rather than starting unbounded retries. This
live trial **failed report delivery and semantic acceptance**. It does not
establish a diagnosis, a product fix or resolution of any historical incident.

Independent inspection verified all eight local provider streams closed,
sealed admission, stopped/reaped owned process groups and released ownership
locks. First-run evidence was unchanged after completion. The shared ledger
used eight of 18 dispatches, seven of 14 evidence calls and 32,287 of 65,536
serialized tool-output bytes. The completion failure was a wall-clock timeout,
not a dispatch-budget rejection. These observations qualify bounded control,
closure, retained-evidence handoff and terminal failure reporting; they do not
qualify this model for reliable autonomous review or prove remote cancellation.
All eight live requests received headers; pre-header cancellation is covered by
the separate loopback fixtures, not by this pilot. No additional live replay or
model fallback was made. The independent live audit SHA-256 is
`f1ca284a0a23b22dc0a1a2858d7d1514225f14da76ce4d1fbefe68ac7a5eb3c9`.

## 2026-10-21 — terminal console and bounded retry recovery

The tested executable candidate was local signed commit
`5a757239789935fe04fabe055263b0f17c716496`. Publication changed only author/committer
email metadata to GitHub noreply and re-signed it as
`c787bd7811012fa62e399d781239d202a5d2300d`; both commits have the identical source
tree `0eb4cdd1eff8a8ccfcd8d9d7ce124a3e022a9da3`. The [terminal console](CONSOLE.md)
adds finite read-only retries, an explicit attempt cap, bounded cancellation
and a view of local activity. An independent review covered the retry,
stream-closure reconciliation and display changes. It found no remaining
blocking issue in that scope. No JavaScript source or dependency was added.

The final guarded full suite passed **1,986 tests: 1,977 passed and nine
optional skips**, in **412.321 seconds**, with the installed Claude 2.1.267
loopback fixtures enabled:

```bash
HARNESS_TEST_CLAUDE_CLI=/absolute/path/to/claude bash scripts/test.sh -v
```

The skips were three LibreOffice, five installed-REA and one Serena integration
fixture. They are not acceptance of those optional live integrations. Runtime
source stayed at the candidate above throughout this run. Validation prose and
an SVG description were updated separately from the tested runtime.

The native-only lane on Homebrew Python **3.14.7**, with no FCC package
installed in that interpreter, passed **604 tests: 595 passed and nine optional
skips**, in **80.844 seconds** (`bash scripts/test-native.sh -q`).

The final focused lane passed **74 tests** in **13.043 seconds**. This includes
real disposable child processes for repeated capped timeouts, cancellation and
a delayed proxy acknowledgement, plus shared-budget conservation, immutable
receipt checks and refusal after unsafe/uncertain outcomes. A held-lock fixture
checks that closure reconciliation does not inherit an extra one-second lock
wait after its budget expires. Terminal fixtures cover ordinary and redirected
output, report receipt, cancellation, closure uncertainty and content filtering.
An independent isolated-copy lane passed 68 overlapping tests; these counts
are not additive.

The final live MiniMax trial used controller `20261021T135825Z-c8596dec` and run
`20261021T135826Z-491ea23a`, with the committed
[small source-review example](examples/console-review/README.md). The runner
completed in **29.475 seconds**; controller startup through completion took
**30.706 seconds**. Independent review accepted the Boolean diagnosis,
counterexample, proposed correction, exact citations and task compliance.
The 708-character summary had two evidence entries. The worker used one index,
one read and one report call, with no search, edits, code execution or claim
that it ran tests. Its report was accepted on the first submission.

All four local provider requests closed, admission was sealed and the owned
worker group stopped. The shared ledger recorded four dispatches, two evidence
calls and 1,723 serialized evidence bytes. The source was 155 bytes. Activity
events and reserved token capacity are not measured token consumption or cost.
This trial completed on its first attempt; **it did not exercise a live timeout
followed by a retry**. Retry transitions have deterministic fixture coverage,
not a claim of universal provider recovery or remote cancellation.

An earlier live trial (`20261021T135240Z-9efd8711`) completed in 51.706 seconds
and produced a correct diagnosis after correcting an invalid citation. It
used two unnecessary permitted searches and three evidence entries where the
task requested fewer than three. Its semantic result was accepted, but full
prompt compliance was not. The example prompt was then clarified; the later
trial above is separately retained. Neither historical result was rewritten.

Private validation evidence is retained in
`analysis/harness-reliable-console-validation-20261021` beside the checkout.
The final full-suite log SHA-256 is
`2c8d7f3abb3c41ec4d6317c9edaef2e32b05a199fb2749431cdf5b8f5e37efe5`.
The final independent live-review SHA-256 is
`a3eac867b5c1437a76d7af5a4caf6c194a140383f5631ec2b018cabfa0c740bb`.
The native macOS Terminal window was opened, but its pixels were not verified:
the Computer Use tool disallowed access to that application. This is separate
from the tested TTY rendering and the captured live console output.

## 2026-10-20 — on-demand REA guided prompts

The optional REA package is pinned to **6.7.0**, upstream skill version **42**
and **207** operations. All six official guided prompts are available through
`rea_prompt` and the standard MCP prompt/completion methods. Catalog and
runtime-source hashes are checked before use; the installer checks both the
static and extended adapters. No new JavaScript source is added to the harness.
The four wrapper schemas total **3,209 UTF-8 bytes**; ordinary profiles do not
include REA. This measures schema text, not the complete model request.

Validation on Apple Silicon macOS:

- The native core suite completed **572 tests: 563 passed and nine optional
  skips**, in 75.468 seconds (`bash scripts/test-native.sh -q`).
- The installed-REA adapter/transport/integration/static lane passed **73 tests**
  in 26.079 seconds with `HARNESS_TEST_REA=1`.
- After moving runtime-source verification ahead of process creation, all **31
  prompt/extended tests** passed in 7.673 seconds. A final prompt-only check,
  including malformed-response retention, passed **11 tests** in 2.374 seconds.
  These focused counts overlap; they are not additional unique tests.
- All six prompts rendered from the actual package without opening a target.
  Cold completion returned an empty list. Native stdio discovery, retrieval and
  completion also passed. Exact retention, Unicode paging, argument validation,
  catalog/source tampering, quotas and failure without replay were exercised.
- The existing static JavaScript fixture path passed with the upgraded package;
  it did not execute the fixture application. The maintained skill validated,
  Markdown links checked without issues, and `git diff --check` passed.

These checks establish the prompt integration and the tested adapter paths.
They do not certify every operation, external analysis engine, live device,
paid application or model's interpretation of the guidance. See
[the prompt guide](REA_PROMPTS.md) for installation, examples and limitations.

## 2026-10-20 — combined experiment and temporary-route integration

The staged merge of the bounded-experiment branch (`1a0718d`) with the
integrated temporary-model/liveness branch (`fa913723`) passed the guarded
full fixture suite on Apple Silicon macOS: **1,979 tests, 1,972 passed and
seven optional skips**, exit 0, in **522.284 seconds**. The source manifest
contained 604 tracked files; every recorded SHA-256 and file mode still matched
after the run. Independent merge review confirmed that both branches' changes,
localized README links and all native test modules were preserved.

The seven skips cover three LibreOffice fixtures, three installed-REA fixtures
and one live Serena fixture. Installed Claude CLI 2.1.267 loopback checks ran,
including the read/write/report context fixture and both temporary-model output
ceilings: 4,096 tokens for the conservative preset and 8,192 for the reasoning
preset. These are synthetic local provider checks, not new cloud-model calls
or evidence of automatic retry quality.

This validation record was added after the frozen run; runtime and test files
were not changed afterward. The integration's GitHub checks and merge status
are separate from this local result. No installed harness or primary runtime
was changed by the merge preparation. Detailed local logs and the source
manifest are retained in the operator's `harness-finalization-20261020`
artifact directory.

## 2026-10-20 — bounded strategy experiments

This follow-up adds the optional host-driven experiment controller described in
[HARNESS_EXPERIMENTS.md](HARNESS_EXPERIMENTS.md), on top of the consolidated
source-preview candidate. It compares fixed, reviewed strategy variants with a
retained baseline; it does not implement automatic recursive self-modification,
install a winning strategy, or certify model self-reports as independent
acceptance. No frontend JavaScript, dependency or default MCP catalog changes
are part of this addition.

The platform is Apple Silicon macOS with Python 3.14.7. After the compatibility
correction, the plain-Python native entry point completed
**528 tests: 522 passed and 6 skipped**, in 106.506 seconds.
The six optional skips are the two installed-Claude catalog checks, two
installed-REA checks and two Pillow-dependent image fixtures. The new experiment,
boundary, CLI and synthetic-project modules contribute **36 passing tests** to
that lane. Before the final correction, a separate coordinator regression run completed **72 tests** in
63.021 seconds, using the reviewed FCC 6.16.0 environment with aiohttp 3.14.4.
An earlier focused workflow/check/experiment run passed 78 tests before the last
ten experiment regressions were added; that smaller count is not the final
experiment inventory. The earlier 524-test native run also passed with six skips;
its log remains separate from the final 528-test run.

The final full FCC fixture lane completed **1,849 tests: 1,842 passed and
7 skipped**, in 444.474 seconds, using the reviewed FCC/artifact interpreter and
Claude CLI 2.1.267. The skips are three optional LibreOffice conversion
fixtures, three installed-REA fixtures and one live Serena fixture. The Claude
CLI checks used the synthetic loopback provider; this result is not a live
model-quality comparison. Runtime source hashes were retained with the logs.

The new checks exercise real local workflow transitions with synthetic workers,
fixed source commits, repeated and composed variants, bounded reservations,
idempotency after source movement, lost acknowledgements, concurrent drivers,
cancellation, changed contracts and skills, failed trials and explicit abstention.
Independent review found and reproduced a receipt-deletion race: selection or
workflow review could enter the check execution path after evidence disappeared.
Both now require existing receipts under the check lease. Counter-command
regressions verify that deleting evidence cannot execute the check again.
The CLI and fixture generator also received a separate independent review.

An additional compatibility audit reproduced three regressions in the first
implementation: inserting empty optional fields changed the fingerprints of
existing workflows and campaigns, and could interrupt pending-child recovery.
The correction omits only the three new fields when they have their historical
no-op defaults. It neither rewrites old records nor relaxes verification of
actual changes. The first full-suite run was deliberately interrupted with
exit 130 before this source correction; its log is retained and is not a
completed validation result.

The synthetic tariff-window verifier rejects the original overnight-window
defect and accepts a corrected candidate over all **13,824 input combinations**.
That is deterministic fixture validation, not a model-quality benchmark.
The first attempted native cohort retained four prelaunch failures because its
fresh checkout lacked generated workspace MCP configuration. Its recorded
decision is `insufficient_evidence`; no worker model was launched. After local
setup, `doctor` found no direct Claude login in the isolated native environment.
The ordinary CLI's user-settings-based token and endpoint do not establish
direct native authentication. No routing credential was copied, no authentication
guard was bypassed, and no live strategy-quality improvement is claimed.

An additional Python 3.11.16 run on this Mac failed the existing native runtime
admission check: 24 setup errors and four CLI failures, with four unrelated
checks passing. Native execution requires Python 3.13+ on macOS, or 3.11+ on
Linux with the documented process-control primitives. This failed attempt is
retained and is not evidence of Linux acceptance.

Local logs and the failed pilot's private receipts are retained in the operator
artifact directory `harness-experiments-20261020`. The installed primary harness
and its coordinator state were not upgraded. Remote CI and live model-quality
comparison remain separate acceptance steps; this record does not claim either.

## 2026-10-20 — bounded liveness observation and one read-only retry

The opt-in [output watchdogs and retry controller](RUN_LIVENESS.md) passed a
guarded full suite with **1,943 tests: 1,936 passed and seven optional skips**,
exit 0, in 415.110 seconds. All 24 frozen source, test and documentation file
hashes and modes matched after the run. The skipped environments were
LibreOffice (three), installed REA (three) and Serena (one). Installed Claude
CLI coverage was enabled:

```bash
HARNESS_TEST_CLAUDE_CLI="$(command -v claude)" \
FCC_PYTHON="/absolute/path/to/reviewed/fcc/python" \
bash scripts/test.sh -v
```

A separate installed-Claude 2.1.267 loopback lane passed 18 tests in 11.915
seconds. These overlap the full suite and are not additional unique tests.
Synthetic checks and independent source reviews cover output classification,
stale observations, monotonic deadlines, sealed admission, positive closure
acknowledgements, conserved budgets and refusal to repeat work after invalid
evidence, changed inputs or uncertain termination. Earlier interrupted runs
do not count as final acceptance.

The isolated live MiniMax canary used controller
`liveness-known-readonly-20261020` and run `20261020T152832Z-1f931e43`.
It completed with exit 0 in **15.728134 seconds**, using one attempt and no
retry. Independent review confirmed the exact 101-byte source and citation:
the function named `smallest` used `max`, contradicting its docstring. The
model correctly described `[2, 5]` producing `5` as a conclusion from the
source, explicitly stating that no code or tests were executed. Its retained
`task_outcome: partial` was not rewritten into a claim of complete testing.

All four requests returned HTTP 200 and completed. The observations contained
19 thinking, six text and six tool-delta events; these are event counts, not
token counts or distinct tool calls. Admission was sealed, all four local
stream closes were acknowledged, and the owned worker group stopped.
The shared ledger recorded four of 20 permitted dispatches, two of eight
evidence calls and 1,607 of 16,384 permitted evidence payload bytes.
Its 557,056 reserved tokens are a worst-case exposure bound, not measured
usage or a bill. The owned test proxy was stopped after the trial.

This live check establishes the successful first-attempt path and its
telemetry. It did **not** exercise a live timeout followed by a retry;
that transition has deterministic test coverage only. Local closure does not
prove that remote computation or billing stopped. Thinking indicates activity,
not correct reasoning. Timing is observed after FCC conversion, not at the
raw provider. Independent semantic acceptance is retained separately from the
worker's report.

Private evidence is retained under `harness-liveness-20261020`:
`frozen-v3-manifest.json`, `full-suite-v3-result.json`, `canary-result.json`
and `canary-independent-review.json`. The full-suite log SHA-256 is
`996c1cdd8e0bd9323bc79183511d04a479d134a7e4a5e738bac262a2b5abd9b9`;
the source manifest SHA-256 is
`6c342e29a6874d7f7a678721daeabf3341ed988f322cfd124563a3ab31f30399`.
This validation record was added afterward; executable source remained
unchanged.

The production installation and the held portfolio queue were not changed
by this trial. At the preceding PR #43 head `20806621`, five GitHub jobs in
run `39425018929` remained queued for `private-22cf6f3cf955-ci`, with no assigned
runner. Retained infrastructure records describe an intentional pool hold;
current Kubernetes limits were not independently read back. Those jobs had
not executed and are not evidence of CI acceptance. Pool qualification belongs
to the existing infrastructure owner; this work did not alter its limits or
run a worker on `syn`.

`private-22cf6f3cf955-ci` was deleted with the `arc-private-ci` namespace on
2026-12-14, and self-hosted routing in this repository now resolves to the
run.cloud tier `["runcloud-standard-4"]`. The jobs above are what that day
observed, not a route this repository offers: a job that still names the old
scale set is refused at scheduling, and the same holds for
`private-22cf6f3cf955-automation`.

## 2026-10-20 — experimental reasoning capacity preset

This separate source revision adds explicit
`enable-ollama --capacity-preset reasoning` selection for the reviewed MiniMax
route: 131,072 context tokens, 8,192 output tokens and a 90-second
response-header deadline. The default `conservative` preset and existing
Ollama leases retain 65,536/4,096 tokens and a 30-second header deadline;
OpenRouter is unchanged. A new capacity preset creates a new immutable lease
identity rather than changing previous runs or selectors.

The motivation is a capacity hypothesis, not a diagnosed cause or proven
remedy: [MiniMax counts thinking within `max_tokens`](https://platform.minimax.io/docs/api-reference/text-openai-api), while the
earlier failed CLI runs did not expose a `length` finish reason. The current
public catalog does not independently qualify these limits. Full returned
history, per-run limits and expiry enforcement remain required; the live
qualification retained a 240-second run timeout.

Focused capacity checks passed **56 tests in 1.587 seconds**; the regression
run passed **97 tests in 0.518 seconds**. Installed Claude CLI loopback
coverage observed three conservative requests at `max_tokens: 4096` and
three reasoning-preset requests at `max_tokens: 8192`. Checks cover preserved
old leases, rejected arbitrary or mismatched limits, OpenRouter isolation,
catalog limits, context/output admission, 30/90-second header deadlines,
expiry clipping and no automatic retry.

The logs are `route-diagnostics/reasoning-capacity-focused.log` and
`route-diagnostics/reasoning-capacity-regressions.log` under the private
portfolio-review artifact directory. The guarded full suite completed with
**1,869 tests: 1,862 passed and seven skipped**, in 395.812 seconds, with
exit 0. All seven frozen source/test hashes still matched
`route-diagnostics/capacity-tested-source.json`. The full log is
`route-diagnostics/full-capacity-policy.log`; its summary and log hash are
retained in `route-diagnostics/full-capacity-policy-result.json`.

Two explicit capacity-preset follow-up runs completed with exit 0 and
`succeeded`, while preserving their original failed runs and receipts:

- `ha-homelab/assist-scenario-lab`, commit
  `b881c2b3c0ac05876bdfbdf67a0c7d33f4d75283`, run
  `20261020T124236Z-e34bbfd5`. Independent source review supported one
  low-severity, conditional portability issue: final-symlink rejection
  silently degrades on platforms without `O_NOFOLLOW`, despite an
  unqualified documented guarantee. This is not a demonstrated failure on
  the current macOS/Linux hosts. A proposed fixture-loader coverage change
  was rejected because existing callers and dedicated tests already cover
  the relevant loader path.
- `4alvit/alvit-meet`, commit
  `21aecc783431f6b6549eaed8ea73b920ff2edd64`, run
  `20261020T124338Z-23eff0a2`. Synchronous update handling presents a
  hypothesis requiring isolated timeout/lock-contention validation; no
  deployed failure or need for the proposed background-thread fix was
  established. A duplicate-attribute parser change was rejected because the
  current consumers did not demonstrate the claimed multi-peer defect.

These were bounded samples: each worker read three 1,536-byte ranges, with
one additional search in `alvit-meet`. Both accurately reported incomplete
source coverage. No project tests were executed and no project files were
changed. Verified source citations did not establish correct diagnosis:
the four proposals produced one conditional supported issue, one requiring
validation and two rejections. Private reviews are retained as
`reviews/ha-homelab__assist-scenario-lab.json` and
`reviews/4alvit__alvit-meet.json`.

The two completions establish feasibility for these sampled tasks under the
larger preset, not a causal comparison: context, output allowance and header
deadline changed together, and provider behavior can vary. They do not
qualify complete audits, automatic fixes, portfolio-wide accuracy or
unattended acceptance. The owned proxy on port 18482 was stopped after the
trials; the original failures remain recorded below.

## 2026-10-20 — MiniMax reasoning policy correction

The previous temporary-route record incorrectly said that thinking was
disabled. Its installed-Claude loopback checked `max_tokens: 4096`; it did
not establish the upstream model's reasoning behavior. MiniMax's
[model guide](https://platform.minimax.io/docs/guides/text-generation#thinking)
states that M3.1 Flash requires thinking and supports reducing effort to
`low`. This correction does not rewrite the earlier runs or their evidence.

The source candidate now requests `reasoning_effort: "low"` only for the
temporary Ollama `minimax-m3.1-flash` route. Conversion, admission preview and
final owned transport apply that policy; alternative top-level reasoning
containers are rejected. Returned thinking and tool history are preserved.
The 65,536-token context and 4,096-token output ceilings remain unchanged.

Selection metadata reports the requested effort with
`thinking_disabled: false` and `provider_compliance_verified: false`.
`temporary_wire_reasoning_effort` records the outgoing normalized field,
not proof of how the provider computes. Source inspection and these metadata
definitions are not live qualification.

Focused checks passed **46 temporary-route tests and 83 routing/model-policy/
health/vision tests**. The temporary-route suite exercised installed Claude
CLI against a synthetic loopback: three requests, each with
`max_tokens: 4096`. The actual FCC conversion tests verified the outgoing
low-effort field and preserved synthetic thinking history. An independent
34-test review passed 33 tests and skipped one optional installed-CLI case;
that is a separate review run, not 34 additional distinct coverage cases.

One direct synthetic request through the guarded `TemporaryTransport`
returned HTTP 200, the requested `minimax-m3.1-flash` model label, the exact
answer `LOW_ROUTE_READY` and `finish_reason: stop`. There was one dispatch,
no retry, a 1,024-token output request limit and a 30-second timeout; the
observed elapsed time was 1.167 seconds. Transport metrics recorded requested
and outgoing effort as `low`. No reasoning string fields were returned.
That absence does **not** establish disabled internal thinking, exact
reasoning-token consumption or provider compliance with the requested effort.

Private receipts are retained under
`~/.codex/artifacts/harness-portfolio-review-20261020/route-diagnostics/`:
`low-effort-temporary-tests.log`, `low-effort-routing-tests.log` and
`live-low-synthetic.json`. The probe used synthetic input and did not change
stored configuration. This establishes only direct API acceptance.

The full guarded suite then completed with **1,859 tests: 1,852 passed and
seven skipped**, in 385.430 seconds, with exit 0. Its log is
`route-diagnostics/full-low-policy.log`. All seven tracked source/test hashes
still matched `route-diagnostics/low-policy-tested-source.json`; the tests
did not run against a moving source candidate.

The end-to-end harness canary, `20261020T123458Z-b4d8eaa8`, completed with
exit 0 and `succeeded`. It correctly identified that `subtotal <= 100`
charged a fee at exactly 100 despite the fixture's free-shipping requirement,
proposed `< 100` and the regression assertion `shipping_fee(100) == 0`.
Independent inspection accepted this **bounded read-only fixture review**.
The worker neither edited files nor executed code or tests.

All three synthetic files were fully read: 416 unique source bytes, with
unchanged hashes. The run used three index calls, three reads, four searches
and one structured report. All five observed provider requests completed with
HTTP 200, one attempt each and outgoing effort `low`. The retained stream
contained **11,461 UTF-8 bytes of thinking content**, demonstrating that the
route did not disable returned thinking. This byte count is not a token count
or proof of the provider's internal effort setting. Four searches repeated
already-read text; they were permitted but unnecessary.

Private setup, command and acceptance records are under
`harness-portfolio-review-20261020/low-canary/`, including
`independent-review.json`. This accepts the diagnosis and proposed regression
for one small synthetic task, not a tested code fix, general repository-review
accuracy or latency improvement.

Both subsequent real-repository qualification runs failed without a worker
report. `assist-scenario-lab`, run `20261020T123546Z-1e2dea3b`, reached the
transport response-header deadline after approximately 30 seconds; no
upstream HTTP status was observed. `alvit-meet`, run
`20261020T123546Z-8fa90ea6`, reached accumulated-input context rejection after
long thinking-only responses. Exhaustion of the 4,096-token completion
allowance by thinking is a hypothesis, not an observed finish reason;
`finish_reason: length` was not exposed. MiniMax's output allowance includes
thinking, so this possibility warrants a separately bounded capacity
experiment rather than a retrospective claim about these failures.

The owned proxy on port 18482 was stopped. The synthetic canary remains
accepted within its stated scope, but portfolio-scale review is **not
qualified**. A further model-capacity experiment belongs to a separate
revision. The historical passing cohorts below preceded this correction and
must not be relabeled as tests of it.

## 2026-10-20 — temporary model route preview

The final plain-Python native lane completed **504 tests: 498 passed and
6 skipped**, in 64.849 seconds on Apple Silicon macOS with Python 3.14.7.
The optional skips cover two installed-Claude catalog checks, two installed-REA
checks and two Pillow image fixtures. No FCC installation was needed for this
lane.

This checkpoint covers the separate temporary-route source candidate, not an
installed or globally activated route. The [operator guide](TEMPORARY_MODEL_ROUTES.md)
describes the lease, profile scope and expiry contract.

Two direct Ollama API smoke cohorts completed **seven successful synthetic
requests** using the requested model `minimax-m3.1-flash`:

- Three OpenAI-compatible cases: an exact text marker, a synthetic function
  call with expected arguments, and a response using the supplied tool result.
- Four independent cases: a simple red/blue image, a complete text stream
  ending with `stop` and `[DONE]`, Anthropic-compatible text ending with
  `end_turn`, and an Anthropic-compatible `tool_use` response with expected
  arguments.

All seven returned HTTP 200 and echoed the requested model ID. Each successful
case used one attempt, no automatic retries and at most 512 output tokens.
Inputs were synthetic; no repository content was sent. Stored FCC credentials
and configuration were unchanged. A response model label is not independent
attestation of the serving weights.

The independent probe's initial version also made **four HTTP 401 requests**.
Its handwritten credential parser incorrectly treated FCC's JSON-array
representation as a bearer token. The failed receipts and diagnosis were
retained; using FCC's normal credential loader corrected the probe setup.
These were authentication/setup failures, not failed model-capability answers.

Private receipts are retained in
`~/.codex/artifacts/harness-temporary-model-routes-20261020/`, including
`ollama-direct-synthetic-probe.json`,
`ollama-independent-capabilities-probe-v2.json`,
`ollama-independent-capabilities-probe.json` and
`ollama-independent-capabilities-probe-diagnosis.json`.

The focused temporary-model CLI suite passed **five local tests**. The first
isolated FCC/Claude CLI trial, `20261020T115112Z-edeb432a`, failed local context
admission: Claude CLI's default `max_tokens` exceeded the lease's 4,096-token
output ceiling. No request reached the upstream model and no fixture was
edited. The full and native test runs were then intentionally interrupted
(exit 130) before the launcher correction; their
`*-before-launcher-fix.log` files were retained. Those interrupted runs are not
passing results.

At this checkpoint the launcher enforced the trusted 4,096-token output and
65,536-token context/compaction budgets and supplied Claude CLI's request-side
thinking controls. Those controls did not prove that upstream thinking was
disabled; see the [later correction](#2026-10-20--minimax-reasoning-policy-correction).
Installed Claude CLI **2.1.267** completed the synthetic loopback `Read`/`Write`
regression: **three requests**, all with `max_tokens: 4096`. This exercises the
real CLI and local adapter without claiming a live model answer.

The corrected shell-enabled live trial, `20261020T115221Z-aeb8c7ee`, produced
a source fix and tests, but was **not accepted**. It wrote to `/tmp/mutcheck`
outside the allowed repository and ended with `error_max_turns`: 11 reported
turns against a limit of 10. A `report_result` structured report was present;
the CLI did not reach successful final completion.

Independent review in `live-coding/review.json` passed all **13,824 host-checker
cases** with strict boolean returns and **16 unit tests**. The function
signature and expected semantics were preserved; only the intended two files
changed inside the repository. The reported tests and mutation failures were
supported by tool evidence. Ten complete single-attempt provider responses
were observed. These positive checks do not override the out-of-repository
operations and failed terminal result. The CLI's displayed USD estimate had
unknown cost basis and was not verified provider billing.

The separate edit-only cohort, `20261020T115319Z-2cdccddb`, completed with
exit 0. Its `Read`, `Edit` and `Write` calls stayed inside the fixture, and its
structured report explicitly said that tests had not been executed by the
worker. Independent host verification passed **13,824 strict-boolean cases
and 15 unit tests**, with the exact API and correct docstring retained.
`live-edit-only/review.json` accepts this bounded editing task. Seven complete,
single-attempt provider responses were observed. The CLI's reported
`num_turns: 11` is retained separately from its configured eight-turn limit
and successful terminal status; those counters are not treated as identical.
This task does not qualify the model for broad autonomous execution.

The pilot lease was disabled after the probes. Omitted-model selection
returned to `north` for workspace and `nemotron` for research; observe
remained on `qwen`. Explicit use of the disabled lease was rejected. The
owned proxy on port 18482 was stopped. `pilot-restoration.json` records this
check; persistent FCC defaults and the primary installation were not changed.

The full fixture lane exposed a copied-runner fixture missing the new policy
module. That run was stopped and retained as
`full-before-fixture-dependency-fix.log`; the fixture dependency list was
corrected without changing production code. All 85 affected hermetic fixture
tests then passed.

A subsequent full run completed 1,854 tests with 1,846 passing, seven skipped
and one error: the unchanged Darwin process-cleanup path's `/bin/ps` snapshot
exceeded its two-second timeout. Its log is retained as `full-ps-timeout.log`.
All 21 workflow-check tests and 20 repetitions of that exact concurrency case
then passed; ten system process snapshots took 54–76 ms. These observations
support a transient host stall but do not identify its precise cause. No
cleanup code, ownership checks or timeout was changed.

The unchanged full-suite rerun completed successfully: **1,854 tests,
1,847 passed and seven skipped**, in 403.521 seconds. Its log is `full.log`;
all 15 recorded runtime/test-file hashes still matched the tested source.
The skips were three optional LibreOffice conversion fixtures, three
installed-REA fixtures and one live Serena fixture. Both installed-Claude
catalog cases ran in this full environment. Documentation validation covered
128 Markdown files with zero issues.

The direct API results and accepted bounded edit do not establish general
coding quality, sustained capacity, the advertised context window, or
independently verified zero billing. No installation or global model priority
is inferred from these checks.

## 2026-10-20 — consolidated source-preview validation

The integration candidate combines the exact heads of PRs #30, #33, #34, #38,
#39 and #40. It preserves the separate partial-write, interrupted-write and
concurrent-output transport regressions while removing the duplicate persistent
backpressure test. The guest's standalone bounded-reader implementation remains
intentional; its equivalence checks are retained.

The tested source tree is `04a1f4224ef41b970e323179d0321c6f061242ce`,
published in signed commit `1d9b1020ea2b6e5c4ae11828901b6dcfea153318`. The
archive was built before author-email normalization; its original commit
`5c4e1b47f67543578dcdb2212bf061b0bd1b39ad` has the identical tree.
The source archive contains **575 regular files**; the packager verified paths, modes, contents, manifest and
checksums before extraction. Validation runs from that extracted archive,
without a `.git` directory. The final preview may add this documentation record;
its own exact source commit and tree are recorded in its release manifest.

The platform is Apple Silicon macOS, Python 3.14.7. FCC checks use a separate
test environment with FCC **6.16.0** and an isolated
**aiohttp 3.14.4** overlay. Native checks use the plain Homebrew Python interpreter
without FCC. Dependencies for the optional browser tests were installed with
proxy variables removed, `NO_PROXY=*` and npm's requested direct settings.
The installation and its live processes are not modified by these checks.
GitHub lists aiohttp 3.14.4 as the fixed version for all three open dependency
alerts on the default branch (two high severity and one low severity). The
candidate contains that fix; the default-branch alerts remain open until merge.

The full extracted-source lane (`bash scripts/test.sh -v`, with the reviewed
FCC/artifact interpreter and `HARNESS_TEST_CLAUDE_CLI` set) completed successfully:
**1,813 tests, 1,806 passed and 7 skipped**, in 624.991 seconds. The installed
Claude CLI **2.1.267** ran against the synthetic loopback provider; this does not
claim a live model response. The seven skips are three optional LibreOffice
conversion fixtures, three installed-REA fixtures and one live Serena fixture.
Their external runtimes were not enabled for this artifact-validation run.

The plain-Python lane (`HARNESS_PYTHON` set to the FCC-free interpreter,
`bash scripts/test-native.sh -v`) also completed successfully: **492 tests,
486 passed and 6 skipped**, in 69.976 seconds. Its skips are two installed-Claude
catalog checks, two installed-REA checks and two image fixtures requiring
optional Pillow. The latter image fixtures passed in the full environment.
The two native catalog checks were then run separately with Claude CLI 2.1.267
on the same FCC-free Python and both passed (1.283 seconds), using only the
synthetic loopback provider.

Completed focused and extracted-source checks:

- Android installer lifecycle: **23 tests passed**, including interruption during
  process creation, repeated termination, bounded cleanup and unsupported Python
  rejection before installation writes.
- Browser extension: **2 test files passed**, including fourteen label-layout
  cases and rejection of stale actions after a label changes. The production
  label fix adds **245 UTF-8 bytes** of source JavaScript and no dependency.
- Workbench: **16 locale tests and 20 browser tests passed**; the extracted UI
  built successfully. English, Russian, German, Spanish and French remain
  covered. The UI source and dependency pins match the final candidate.
- Optional Android helper: **124 synthetic Java cases passed** with Temurin
  JDK 17.0.20.1 and the source-verified upstream commit
  `351ca8422f7b5b54e80a9c1ce03a222e02415b6b`. No APK build or physical-device
  qualification is inferred.
- Documentation tooling: **10 focused tests passed**, including archive use
  without Git, nested parent checkouts, excluded dependency/runtime/link paths
  and explicit failures for broken real checkouts. The checkout documentation
  check covered **127 Markdown files with zero issues**.

The first large Git batch exposed a real stdin/stdout pipe deadlock on this host.
The packager now supplies private file-backed stdin and bounds each Git command
at 60 seconds. The 1,025-file regression retains its large request/output, uses
an isolated synthetic Git tree and a bounded 90-second supervisor. An earlier
30-second test deadline expired under concurrent host load; this was recorded as
a failure, not a pass. The same final regression subsequently passed in 2.894
seconds. Replacement refs, implicit partial-clone fetches and interactive Git
prompts/transports remain disabled by the packager.

GitHub still reports **zero registered repository runners**. Required remote
checks have not passed, so this is a source-preview validation record, not merge,
Linux, live-MCP, provider-quality or installed-runtime acceptance. The installed
source and coordinator state are preserved; `syn` is not used for CI.

## 2026-10-19 — bounded optional helper fixture cleanup

The Java fixture preparation launcher now owns subprocess cleanup explicitly.
If waiting for a running command is interrupted or fails, a denied process-group
signal falls back to a direct-child kill with a bounded five-second reap, and
reports descendant termination as unconfirmed. A reap
timeout also fails explicitly. Captured pipes are closed in all completed paths;
there is no subprocess context-manager exit that can wait without a timeout.
Children already reaped are never signalled, including when interrupted just
after reaping. The native suite includes thirteen regressions covering successful
and failed child
completion, exhausted budget, group-signal denial, missing groups, cleanup
timeout, direct-signal denial, handled termination and a real timed-out child.
Two CLI-path regressions exercise the previously unbounded context exit after
denied group signalling and cleanup timeout.
These checks exercise host-side fixture preparation only, not Android input.

All **97 focused Python tests** passed on Python 3.14.7, including the thirteen
new launcher cases. The actual native test entry point also selected and passed
those thirteen cases on Python 3.11. The two CLI-path regressions failed against
the previous launcher at `288ae87`, reaching the context-exit trap under both
faults without starting real processes. The updated Java fixture entry point
fetched and verified the pinned upstream and passed **124 synthetic Java cases**
with JDK 17.0.20.1. Documentation validation passed for 123 Markdown files.
Required remote CI and physical text input/clear qualification remain pending.

## 2026-10-18 — required Java helper regressions in CI

The existing `fixtures` job now requires the optional helper's 124-case Java suite
on its selected hosted or self-hosted runner, using JDK 17 and a temporary checkout
of the exact public upstream commit. Source and patch hashes are checked before
the unchanged portable runner executes. This step precedes the heavier fixture
installs and does not build an APK, use an Android SDK or access a device.
The native Python job now also selects all 15 targeted-input tests on both Python
versions; the actual native script selected and passed those 15 tests on Python
3.11 locally. Remote CI success and physical input qualification remain pending.

## 2026-10-18 — opt-in targeted input protocol and portable helper regressions

The [targeted-input package](../mobile/helper-patches/targeted-input/README.md)
adds an explicit helper capability, a short-lived prepared-field ticket and a
single commit operation. Application and IME allowlists remain separate. The
helper checks the complete returned window/node census, refreshes the intended
field and rechecks its identity, focus, text and authorization generation before
one possible text action. Expiry, changed scope or focus, duplicate/replayed
tickets and malformed requests fail closed. A false or uncertain action result
is never retried. These checks are not atomic with Android application changes.

All **84 local Python tests** passed: the previous 65 ARTEMIS/transport checks,
15 new targeted-input unit tests and 4 new isolated-child protocol tests using a
loopback-only synthetic ADB/helper. Tests include capability refusal before any
tap, separate IME scope, target and reply drift, preparation expiry/truncation,
configuration-digest changes, and conservative dispatch classification. The
original helper transport, legacy action guards and default runtime pin remain
unchanged. The new mode requires explicit private configuration and a compatible
operator-provisioned helper; it is not automatically installed or enabled.

The full optional helper compiled with JDK 17.0.20.1, Android platform 36 and
build-tools 36.0.0, targeting SDK 35. Signature and alignment checks passed. Its
recorded APK SHA256 is
`c97042404a1b0e5c0c90c00ddf4b874f9890d947de0555399e50e1866c7bdcc0`.
The portable suite passed **124 synthetic Java cases**, compiling the actual
patched `TargetedInput`, `TokenStore` and `CommandServer` against Android doubles
and vendored test-only AOSP JSON sources. It exercises one-use/expiry/auth races,
full focus census, changed field contents, Unicode scalar limits, HTTP framing,
strict JSON and failure classification without network or device access.

The distributed full-upstream patch SHA256 is
`8188039a0e73470fd366455291a83808560a5383b2ae46304e09d84ea781999a`.
Only blank-context serialization differs from the original build patch;
applying it to the pinned upstream produces the exact recorded Java source
hashes. The package retains Apache licensing/modification notices and includes
source-hash verification, a clean-checkout build recipe and portable test
instructions. No APK, signing key or private device evidence is committed.

**Physical text entry and clearing nonempty text with this protocol are not
qualified.** The intended device was unavailable; this iteration made no device
changes. The earlier refreshed-focus refusal remains enforced, and the prior
device records below are historical evidence, not acceptance of the new
protocol. No Gradle build, byte-for-byte binary reproducibility or required Linux
CI result is inferred from these local checks.

## 2026-10-18 — optional helper patch and physical input diagnosis

The optional [input-focus source patch](../mobile/helper-patches/input-focus/README.md)
removes the upstream first-editable fallback, requires a unique safe focused
node with `ACTION_SET_TEXT`, and reselects the same node before changing text.
The package preserves the upstream Apache-2.0 license and adds modification
notices. The adapter guards, default runtime pin, protocol and permissions are
unchanged; the patch is not installed automatically.

The full helper built with JDK 17.0.20.1, Android SDK platform 36 and build-tools
36.0.0, targeting SDK 35. Signature, alignment and ZIP integrity passed. The
candidate APK SHA256 is
`fc4b4ef6b89211ca07d108e0c9cae67ac3b5469ec20f2f52ab619a8e6abf352f`;
its installed bytes were read back and verified. Package version 1.2.0/code 6
and protocol 2 are unchanged, so a version or ping alone does not identify it.

All **65 local adapter/transport tests** passed: 58 ARTEMIS lifecycle, MCP and
protocol tests plus 7 service-transport tests. Separately, the full-source helper
build passed **23 synthetic Java cases**. Neither count is physical acceptance.
The patch application/build instructions, documentation and whitespace checks
also passed. No Gradle build or byte-for-byte reproducibility is claimed.

On the authorized Android 9/API 28 device, the helper initially became
unavailable. After a controlled restart it answered ping, then system-server
`DSEventThread` explicitly force-stopped it while DuraSpeed was enabled. The
operator temporarily disabled DuraSpeed through its UI, enabled only the helper
accessibility service and restored the existing private credential. Authenticated
observations and actual stdio MCP navigation then worked. These combined changes
do not establish a single recovery cause or reliable operation with default
background-management settings. No new credential or declared APK permission was added.

With the candidate installed, an unapproved visible keyboard caused text input
to fail before dispatch. After the operator hid the keyboard, the actual adapter
attempted synthetic text in the observed empty search field and returned an
unknown outcome. A correlated helper log showed first-selector rejection before
`performAction`; subsequent field observations and screenshots remained empty.
There was no automatic replay or ADB text injection.

A separate temporary diagnostic APK, SHA256
`555583602bf4096e4a46fa037a6f62d81ceabd4f729d42ab52205a296c6d7c53`,
added scalar logs to an authenticated read-only dump probe. Independent review
verified its source delta, signature and unchanged permissions; its 32 synthetic
cases comprise the previous 23 plus 9 diagnostic cases. The installed bytes were
verified. One root returned a non-null `findFocus` node; `refresh()` succeeded,
but the refreshed node reported `focused=false` and was rejected. Later
capability predicates were not reached. The nearby XML snapshot reported one
focused editable field, but these observations are not atomic or bound to the
same node identity. They identify a failed guard, not a proven platform bug.
The diagnostic probe did not dispatch input and is not included in the patch.

The operator restored the verified original APK in place, the original empty
accessibility-service list and disabled flag, and the unchanged default keyboard.
DuraSpeed was restored to ON; no individual application switches were changed.
Its refreshed list then displayed the helper with its own switch OFF, so the
initially absent row does not prove that a per-app exception is unavailable.
The original application screen and selected row were visually restored.
All temporary ADB containers and local proxy processes created for this resumed
test were removed; final absence was verified after one removal-command timeout.
No application data was cleared. Private device details, credentials and screen
captures remain outside this repository.

**Successful physical text entry and clearing nonempty text remain unqualified.**
The earlier partial-acceptance record below is retained. CI must still pass before
this stacked draft PR can merge; local tests and device observations do not
replace required Linux CI.

## 2026-10-18 — bounded ARTEMIS device checks and remaining text-input gap

The integration candidate, including coordinator revision `2558ca1`, was
exercised through its actual thirteen-tool stdio MCP adapter on one authorized
Android 9/API 28 device. The existing helper was version 1.2.0, protocol 2. Its
existing private credential was restored explicitly after a helper restart;
the worker did not install, repair or reconfigure the helper. The temporary
dedicated ADB transport remained private and bound to the verified device.

Identity and authentication checks, 1280×800 PNG screenshots, scoped hierarchy,
menu gestures and directional navigation worked. The original selected row was
restored. An operator fixture opened Android Settings without changing settings;
both hierarchy and tap requests then failed before dispatch, and allowed
observations resumed after restoring the application. An unapproved visible
keyboard likewise blocked hierarchy and text requests before dispatch.

Temporarily authorizing the existing keyboard exposed an additional focused,
noneditable keyboard node. The pinned helper's `findInputNode` selects the first
focused node without requiring editability. A proposed relaxation to count only
editable nodes was therefore rejected; the final adapter retains the strict
unique-focused-node requirement. The temporary keyboard authorization was removed.

Repeatedly tapping an already focused field was unnecessary and was followed by
an unintended screen transition during testing. The retained change skips this
tap only when the current unique focused node is an allowed, enabled, visible
editable field containing the requested coordinates. A separate fresh hierarchy
is still required immediately before typing or clearing. Regression tests cover
focus changing between these checks and refusal to use another field as fallback.

**Text input is not qualified on this device.** The helper did not confirm text
entry with either the keyboard visible or hidden. Follow-up screenshots and
field observations showed an empty search field, but the operation receipts
correctly retained an unknown outcome; no automatic replay or ADB text fallback
was used. Clearing nonempty text could not be qualified. The Android WebView also
occasionally retained inner accessibility nodes from an earlier screen, so a
fresh dump alone does not establish current application semantics.

All **65 ARTEMIS and service-transport tests** passed locally on Python 3.14.7
after the retained fixes. These combine synthetic protocol/lifecycle regression
coverage with the separately limited device observations above, not full mobile
acceptance or Linux CI. The search was cancelled, the original application screen
and package scope were restored, and the temporary ADB containers, loopback
bridges and optional runtime were removed. Private identities, screenshots and
credentials are excluded from this repository.

## 2026-10-18 — ARTEMIS configuration and device-lock race

Independent review reproduced a target substitution between the parent's
configuration read and its isolated worker's read of the same path. The worker
could dispatch to the replacement target while the parent retained the original
device's lock. The same race accepted a replacement credential-file path.

Each worker now compares the canonical digest of every validated configuration
field with the digest used to acquire the session lock before opening an ADB
connection. A mismatch closes the session without a device request. Credential
contents are neither added to the digest nor sent through the worker request.

The new regression uses the real isolated worker and loopback-only fake ADB,
atomically replacing the configuration after the parent read. Both target and
credential-path variants reproduced successful dispatch before the fix; both
now fail with zero ADB commands and a closed session. All **54 ARTEMIS tests**
passed locally before and after integrating coordinator revision `52a717e`.
The merged tree's documentation checker found no issues in 121 Markdown files.
This is local regression evidence, not Linux CI or real-device acceptance.

## 2026-10-18 — synthetic UnoRouter requests remain unqualified

Two separately authorized built-in synthetic requests were sent using the pilot
module from revision `52a717e`. Each requested `gpt-oss-20b:free` with the pinned
group `gq1-gpt-oss-20b-free`, made one inference attempt and used no automatic
retry or fallback. No repository content was included.

- The structured-output case started at 17:16:17 UTC, took 1.286 seconds and
  reported 260 tokens. Its assistant message, exact result, finish reason and
  single-choice checks passed; the requested-model identity check failed.
- The tool-call case started at 17:17:35 UTC, took 1.244 seconds and reported
  313 tokens. The same content checks passed and model identity failed. A
  temporary diagnostic wrapper retained the returned identifier
  `openai/gpt-oss-20b` without changing the request or acceptance check. The
  first case did not retain its returned identifier; this alias must not be
  inferred for that case.

Both receipts therefore retain `probe_failed`, `full_task_acceptance: false`
and unverified provider identity. These observations show authenticated
synthetic responses, not accepted model identity, a reliable multi-turn tool
loop or a production backend. The strict identity policy and production
routing are unchanged. Earlier dated no-key records describe the initial
delivery, before these requests.

## 2026-10-18 — reconcile active ephemeral runner routing

The coordinator branch was merged with main revision `961bba6`, preserving its
explicit hosted/private ARC selection together with per-job isolated Python
environments, native no-FCC checks, direct npm transport and all existing test
lanes. Hosted workers install OS/browser dependencies; restricted self-hosted
workers verify the preinstalled dependencies and do not invoke sudo.

An independent reviewer checked unchanged Python versions and timeouts, parsed
all shell bodies, and executed hosted/self-hosted installation paths with inert
command doubles. The 14 runner-smoke regression tests and five documentation
tooling tests passed; actionlint and 120-file documentation validation passed.
These checks validate configuration and local behavior, not real runner capacity.

At inspection, the configured private ARC scale-set name had no matching
AutoscalingRunnerSet or registered runner and the main workflow remained queued
without executing steps. The retired static NUC listener is not a fallback.
Windows/macOS failures in the separate browser-acceptance PR were pre-execution
billing/capacity failures; their required matrix is preserved. New Linux CI and
platform acceptance must complete before those revisions can be accepted or
released. No infrastructure or installed harness was changed by this merge.

## 2026-10-17 — optional ARTEMIS mobile integration

Three agents implemented and independently reviewed the optional lifecycle,
ADB/helper protocol and core profile integration. `mobile-observe` and `mobile`
remain outside default/full setup; native-only use needs neither FCC nor another
provider CLI. The integration pins Google ARTEMIS to
`351ca8422f7b5b54e80a9c1ce03a222e02415b6b`. Private pilot identifiers, credentials,
screenshots and raw device logs are excluded from the repository.

The real optional installer completed installation, uninstallation and a second
installation in the separate development worktree on Apple Silicon. Actual
stdio MCP discovery succeeded without a target configuration: two observation
tools and thirteen full-profile tools. Uninstall was refused while a real MCP
session held the installation lease, then succeeded after the session closed.
No helper, target configuration, global MCP connection or primary installed
harness was changed. No Android device was contacted by this qualification.

The final 53 ARTEMIS tests passed on Python 3.14. Tests exercise a loopback fake
ADB/helper through the real isolated worker, bound transport identity, duplicate
serial rejection, authentication and complete HTTP framing, allowed UI windows,
real PNG bounds, cancellation, locking and installation ownership. Python 3.11
passed 51 cases and skipped two image cases because Pillow was absent. Independent
review reproduced the cross-transport lock defect before changing the lock key
to Android identity; USB and TCP aliases now contend for the same session lock.

The final isolated native-only suite completed **371 tests in 49.020 seconds
with six skips and no failures**, including the positive offline-mobile readiness
fixture. The 18-test native-install module also passed under both system Python
and FCC's Python. An initial full run completed 1,682 tests in 343.399
seconds with one failed assertion and 24 skips: the new fixture expected the
macOS `/var` alias rather than the configured canonical `/private/var` path.
The assertion now uses the resolved path while retaining exact argument checks.
The final whole-suite run completed **1,682 tests in 352.765 seconds,
24 optional skips, no failures**, using FCC Python 3.14.7 on Apple Silicon.
Optional installed headless/REA/LibreOffice flags were not enabled locally; this
result does not replace the separate Linux integration lane.

Both manual helper-provisioning Python examples passed syntax checks. Offline
mocks verified that a missing, mismatched or public token file prevents
provisioning and token delivery. These are documentation checks, not evidence of
successful helper installation on a device. The generated SVG was rendered and
visually inspected, and all 119 Markdown files passed the documentation checker.

Measured with the final real MCP wrapper, compact UTF-8 tool catalogs occupy
681 bytes (observe) and 5,074 bytes (full mobile). Shared plus selected mobile
instructions occupy 4,301 bytes. Workspace (4,627 bytes) and full (12,873 bytes)
instructions remain byte-for-byte unchanged from the pre-integration revision.
These counts exclude Claude's own prompt, task and observations and are not token
estimates. No JavaScript or browser asset code was added.

Real-device acceptance of this new adapter is still pending. The earlier private
Android 9 pilot used a different wrapper and does not qualify this implementation.
The successful NUC Linux CI below predates ARTEMIS and is not claimed as its CI.
Screenshots cover the full display, not an isolated application surface; UI
checks cannot make an Android interaction atomic. These limits are documented
in [the ARTEMIS operator guide](ARTEMIS.md).

## 2026-10-17 — first NUC runner qualification

A repository-scoped Linux/amd64 runner was built and registered on NUC during an
explicitly approved temporary capacity window. The image and infrastructure
record live in [infrastructure PR #237](https://github.com/4alvit/k3s-self-healing/pull/237).
No runner or build was scheduled on the excluded `syn` node. The bootstrap Secret
was removed once registration succeeded; permanent operator credentials were not
copied into the runner.

The first real [fixture run](https://github.com/4alvit/claude-harness/actions/runs/39043923840)
at `8adfd790c418342761cbb9ccd6c4b320b9eb853b` completed 1,625 tests in 520.100 seconds:
three failures, one error and 18 optional skips. Documentation, dependency
installation, UI build and browser checks passed before the fixture step.
This failed run is retained as evidence, not reported as acceptance.

The failures exposed three different conditions:

- Kubernetes fsGroup volumes inherited `setgid`: two directory assertions saw
  `02700` instead of `0700`. Run and artifact directories now receive an explicit
  `chmod(0700)`; a regression starts with a setgid parent.
- The gateway signal test timed out on SIGINT. Read-only process inspection
  confirmed that the background listener passed an ignored SIGINT to jobs.
  The gateway CLI now installs and restores both cancellation handlers; the
  infrastructure launcher separately resets inherited ignored signals before
  executing its entrypoint. The original failure was reproduced locally with
  an ignored SIGINT before applying the fix.
- Concurrent source diagnostics could restore the test file before the first
  reader captured the changed bytes. The regression now uses a strict read and
  an explicit barrier after reading; the production stale-runtime latch is
  unchanged. A separate run with identical file signatures also passes.

The gateway module passed 32 tests on Python 3.14.7. Its real-process cancellation
case passed all four normal/ignored × SIGINT/SIGTERM variants on Python 3.11.16
and 3.14.7, checking exit status, child cleanup, retained receipt, lock release and
handler restoration. The runtime-identity module passed 19 tests, and both private
directory scenarios passed locally. Local macOS Python 3.11 lacks `os.waitid` in
this installation and therefore cannot qualify the runner lane; the Linux matrix
remains authoritative. Fixture PID publication was also made atomic to remove a
separate demonstrated readiness race; that race was not the recorded CI error.

The follow-up [Linux run 39046196422](https://github.com/4alvit/claude-harness/actions/runs/39046196422)
succeeded on `bb5ae78f6a9aeecaa182d1cc9d917972879947a4`: fixtures completed
1,625 tests in 508.187 seconds with 18 skips; native Python 3.11 and 3.14.7 each
completed 316 tests with four skips. All three jobs passed. The fixture lane
enabled the installed headless, REA and LibreOffice checks; installed-Claude
and optional Serena checks accounted for its skips. This source predates ARTEMIS.

Token-free restart preserved runner ID 21. After the runner became idle it stopped
normally in 3.989 seconds. At 15:58 UTC, the original SpeedDial and Home Voice
Ollama deployments were restored to 1/1 with unchanged UIDs/templates; SpeedDial
was online and Ollama's version endpoint responded. The harness listener remains
stopped with registration retained. The infrastructure record contains full
qualification and restoration details. Source publication does not update an
already running local harness installation.

## 2026-10-17 — independent catalog, evidence and transport audit

Three agents reviewed coordinator lifecycle, provider policy and local/service
transports from signed head `a450d22`. The host separately reviewed Workbench
diagnostics and the evidence-reader change. Agents then reviewed one another's
fixes, using synthetic input and local byte streams without provider accounts.

The audit reproduced these failures before fixing them:

- A cached or fetched OpenRouter price such as `1e-999`, or duplicate price
  fields, could pass as zero. Strict parsing now precedes price admission;
  invalid cached metadata still requires a fresh usable catalog.
- Coordinator evidence could exceed a 20-byte limit when changed after its
  path inspection. Descriptor-bound reads reject growth, in-place changes and
  FIFO/symlink/directory substitutions. The FIFO regression runs in a bounded
  child process, so a broken reader cannot hang the entire test suite.
- A service HTTP body declaring more bytes than delivered could pass when the
  prefix was valid JSON. A slowly delivered body could also keep a filling read
  past its budget. Real `HTTPResponse` and local socket-pair fixtures verify
  framing, incremental reads, retained socket timeouts and resource cleanup.
- Independent cross-review found the same truncated-body false acceptance in
  model probes. The original reproduction now fails after one request, before
  a second probe or a positive protocol result.
- Python 3.11 Workbench diagnostics could raise `RecursionError` on a 3,001-byte
  nested JSON response or configuration. Health checks now report unavailable,
  configuration diagnostics report invalid, and connection errors omit raw
  response content. The input configuration is preserved.

Final review also caught a raw descriptor left open when the catalog cache path
was a directory. The reader now validates before wrapping the descriptor and
closes it on every path; a regression checks closure after rejection. The first
full run was deliberately interrupted for this fix and is not a validation
result.

Focused checks passed on Python 3.11 and 3.14: **24 model-policy tests**, **six
service-transport tests**, **four evidence-reader tests**, and **17 Workbench
operation tests**. The observer regressions also reject exponent overflow in
both JSON and SSE. A separate capabilities regression verifies that summary
discovery preserves the store's queue/runtime description without a second
runtime inspection. These checks exercise implementation behavior, not live
model quality or remote Linux CI.

The final frozen-source full suite completed **1,625 tests in 341.247 seconds,
24 optional cases skipped, no failures**, on Apple Silicon with FCC Python
3.14.7. A comparison confirmed the runtime diff was unchanged throughout this
completed run. Optional installed integration flags were not enabled; the
skipped checks are not accepted as passing integration coverage.

The native-only lane completed **316 tests in 41.222 seconds, 4 skipped, no
failures**, in a newly created Python 3.14.7 virtual environment with FCC absent
and user-site imports disabled. Documentation checks covered **118 Markdown
files with zero issues**. The repository still had no registered self-hosted
runner when inspected; these results do not claim successful Linux CI.

No production service, local model or cluster workload was started. No mandatory
dependency, browser JavaScript or worker startup context was added. The user
chose no live UnoRouter trial without a key; this audit preserves that scope.

## 2026-10-16 — final UnoRouter price review

Three agents rechecked the pilot, PR readiness and CI capacity from signed head
`ca23d7c`. Review found that JSON such as `1e-999` becomes floating-point zero
before price validation. The parser now rejects nonzero numbers that underflow,
including excessive decimal exponents, while retaining genuine decimal zero.
The failure occurs before reading an API key or attempting inference.

All **43 focused pilot tests passed on Python 3.11 and 3.14**, including the
installed FCC interpreter. The new transport regression checks 12 combinations
of numeric literals and catalog fields through `evaluate`, with only one public
GET, zero inference attempts and no key load. Another regression preserves
genuine zero literals. A different agent independently reviewed the fix and
tested underflow, overflow, subnormal values and signed zero. No live inference
was performed; the user's no-key scope is unchanged.

The frozen-source full local suite completed **1,602 tests in 542.363 seconds,
24 optional cases skipped, no failures**, with FCC Python 3.14.7 on this Apple
Silicon Mac. Optional installed integration flags were not enabled, so these
results do not replace the separately configured Linux CI lane.

The native-only lane completed **316 tests in 54.544 seconds, 4 skipped, no
failures**, in the isolated Python 3.14.7 virtual environment with FCC absent
and user-site imports disabled. Documentation validation checked **118 Markdown
files with zero issues**. No browser JavaScript, mandatory dependency or worker
startup instruction changed in this follow-up.

CI capacity was inspected again, without deploying a runner. The physical Mac
Pro had about 11.57 GiB free; its separately installed portable-CI guard uses
12/13 GiB stop/rearm thresholds and reported an unconfirmed stop. That guard
does not protect the proposed dedicated harness runner. The 16-vCPU guest had
load around 65 and CPU pressure around 81%. h7 is only a prospective ARM64
alternative, requiring a separate image, resource/storage profile and actual
fixture qualification. The repository had zero registered runners, so queued
Linux jobs remain unverified. The dated measurements and guard limitations
are in the [companion infrastructure admission record](https://github.com/4alvit/k3s-self-healing/pull/237).
`syn` remains excluded. The primary harness installation remains stopped and
unchanged.

## 2026-10-16 — optional UnoRouter synthetic pilot

Three agents split implementation, independent regression review and documentation
in the development checkout based on `0e66dd4`. The host reviewed the transport
and reporting boundaries again. This adds a standalone experiment, not a new FCC
worker route, a Cline installation or a change to the maintained installation.

The final **41 focused fixtures passed on Python 3.11 and 3.14**, including the
installed FCC interpreter. They reject paid or unprovable group pricing, missing
capabilities, wrong model/result/tool envelopes, duplicated or deeply nested JSON,
unpaired Unicode surrogates, redirected requests and truncated HTTP bodies even
when the received prefix is valid JSON. They check credential separation, fixed
synthetic requests, consent and rate-limit failures, no retries, and uncertainty
after transport or server failures. `inference_attempts` is a local attempt count,
not proof that a provider received or executed a request.

The frozen-source full local suite completed **1,600 tests in 352.923 seconds,
24 optional cases skipped, no failures**, with FCC Python 3.14.7. The new pilot
fixtures are also included in the native-only test lane. Optional installed
integration flags were not enabled in this full run; these results do not
replace the separately configured Linux CI lane.

The native-only lane completed **314 tests in 49.612 seconds, 4 skipped, no
failures**, in a fresh Python 3.14.7 virtual environment with FCC absent and
user-site imports disabled. The repository still had no registered self-hosted
runners when checked; these local results are not successful remote Linux CI.

The real CLI's offline `plan`, public `catalog`, and public model-detail lookup
were exercised. Public metadata also passed both fixture preflights for one
explicit model/group at the time of inspection. These read-only requests sent no
inference key or task content. Catalog advertising and a zero-price preflight
do not prove model identity, account eligibility or inference quality.

**No live inference was performed:** the user chose to prepare the experiment
without a key. There is no live model acceptance or full coding-task acceptance
claim. HTTP operations have socket and body-read budgets; OS DNS resolution and
some blocking phases are not a strict whole-command wall-clock deadline, as
documented in the [pilot guide](UNOROUTER_PILOT.md).

Documentation validation checked **118 Markdown files with zero issues**. The
five README entry points, routing reference and versioned wiki link to the new
English guide. No browser JavaScript, mandatory package, worker startup context,
production service or cluster workload was added.

## 2026-10-16 — independent review of failure isolation and diagnostic transport

Three agents reviewed the idle-coordinator changes again from `d300e9a`, with
independent checks of each other's findings. Regressions reproduce replacement
of a maintenance lock between identity inspection and acquisition, a blocking
FIFO database probe, and one unreadable job ownership hint preventing unrelated
job/deadline progress. The fixes recheck acquired ownership, reject nonregular
database paths before SQLite, and isolate per-job inspection errors without
releasing uncertain reservations or weakening runtime-mismatch fencing.

Review also reproduced an evidence-parser `RecursionError` on Python 3.11 using
only 4 KiB of deeply nested JSON. It now follows the existing invalid-evidence
path. The real nested-data fixture, portable exception-normalization fixture
and runtime-mismatch propagation regression passed on both Python 3.11 and
3.14; this is not a claim of full native-worker support on macOS Python 3.11.

Diagnostic MCP fixtures exercise silent servers, malformed/nonobject input,
queue/message limits, normal EOF, protocol-error precedence, partial UTF-8
writes, blocked stdin, bounded initialized notification, broken pipes and a
stdout writer that outlives the direct server. Independent review exposed the
blocked-send defect after the initial receive-side fix; the final transport
uses binary pipes and a shared send/response deadline. All **14 diagnostic
tests passed on Python 3.11**; the combined diagnostic/protocol set passed
**24 tests on Python 3.14**. These are synthetic local processes and pipes,
not a reconnection to the disabled production MCP server.

The first 1,554-test full run exposed two existing service-command failures:
nonblocking stdin could raise `EAGAIN` after a writable notification. The shared
service helper and GitHub/GitLab CLI transport now retry only the unfinished
local pipe operation under the original deadline. The latter also distinguishes
transient read errors from EOF. Focused service tests passed **18/18** and Git
host tests **16/16**, including exact-byte checks through partial writes,
`EAGAIN`/`EINTR`, both output streams and persistent backpressure timeouts.
The three new Git host regressions also passed on Python 3.11. These fixes do
not retry an API request or start another process.

The final frozen-source full suite completed **1,559 tests in 374.967 seconds,
24 skipped, no failures**, using the installed FCC Python 3.14.7 on this
Apple Silicon Mac. Optional installed-integration flags were not enabled;
the skipped headless/REA/office cases still require the separately configured
CI lane. This is local source validation, not passing Linux CI.

The native-only lane completed **273 tests in 55.578 seconds, 4 skipped, no
failures**, in a fresh Python 3.14.7 virtual environment with FCC absent and
user-site imports disabled. Documentation validation checked **117 Markdown
files with zero issues**, and actionlint passed. No browser JavaScript,
mandatory dependency or worker startup instruction was added.

The companion private-runner review adds complete executable Pod/hook checks
before bootstrap, an independently supplied image digest, and validation of
retained/restored repository registration. Deployment remains separate from
source validation: the runner is not installed, MP capacity admission remains
unresolved, and `syn` is excluded. The maintained harness installation stays
stopped and unchanged. These fixtures did not install or start production
services, call a live model or create cluster workloads.

## 2026-10-16 — shared maintenance and inexpensive idle operation

Developed from `4b5e20acd3811503fb572cd19305b19d30c32e3a` in a separate
checkout. Three agents implemented, cross-checked and independently reviewed
shared maintenance ownership and diagnostic source caching. Independent review
caught a possible FIFO hang in a new uncertainty lock probe; the final probe
uses nonblocking opens and validates the file. A separate reviewer exercised
real stdio owner handoff after EOF, SIGTERM and SIGKILL.

Focused tests passed: **25 coordinator job tests**, **9 MCP tests**, **10 new
maintenance tests**, and **17 runtime identity tests**. The latter preserve
same-size/restored-mtime detection, stale latching and transaction rollback;
the new idle tests prohibit writable connections and source assertions on
unchanged idle paths. The maintenance/runtime suites also run in the native
core CI lane without FCC installed. These fixtures do not call a live model.

The frozen-source full local suite completed **1,531 tests in 371.239 seconds,
24 skipped, no failures**, using the installed FCC Python 3.14.7 on macOS
26.7.1 arm64. The native-only lane completed **255 tests in 42.608 seconds,
4 skipped, no failures**, using plain Homebrew Python 3.14.7. Optional installed
integration flags were not enabled in this full local run; these results do
not replace the CI lane that explicitly enables headless, REA and LibreOffice
fixtures. A fresh virtual environment created from the FCC interpreter also
confirmed that FCC was absent and user-site imports were disabled, validating
the package-isolation strategy for the shared CI host.

The [idle operation guide](COORDINATOR_PERFORMANCE.md) records the separate
real-machine stopping observation and the reproducible eight-client empty-pool
CPU comparison. The comparison observed 1.55 CPU seconds for the old installed
source and 0.01 CPU seconds for the changed source over separate 20-second
windows. SQLite shared-memory metadata still changed in the new measurement;
the claim is reduced maintenance work, not zero I/O. All benchmark children
were reaped and the production MCP connection stayed disabled.

## 2026-10-19 — evidence efficiency and portable evaluation

Developed from `56fc0f86fbe212196c469ef2b4ee2c6170ece1c3` in an isolated
worktree. Three agents divided upstream research, receipt accounting and
delivery evaluation, then cross-reviewed the implementations and documentation.
The [weekly review](UPSTREAM_REVIEW_2026_10_19.md) records the dated GitHub
snapshot, source revisions, license boundaries and decisions.

Before the SIGTERM follow-up, the native fixture entry point ran **282 cases in 47.043 seconds**:
278 passed and four optional installed-CLI/REA checks were skipped, on plain macOS arm64 Python
3.14.7 without the FCC package. Independent review also passed all **19 delivery
evaluator tests**, including a real local controller that needs more than three
seconds to clean its separately grouped worker. Review found and fixed two
defects: malformed result shapes losing the failed-attempt receipt, and a
controller grace period too short for its own worker cleanup.

Both native and FCC `--plan` examples ran under `python3 -S`, with zero model
attempts; the twelve frozen offline contracts passed. These are request planning
and deterministic validation, not live model acceptance. No provider credentials
or model requests were used in this iteration.

The [offline evidence comparison](EVIDENCE_EFFICIENCY.md) returned the same
host-verified complete line with **105,085 bytes / 13 admitted responses** for
complete reading and **3,237 bytes / 3 responses** for focused retrieval.
Only complete reading covered the whole 92,419-byte source. The reduction is
**96.92% of canonical response payload bytes for this fixture**, not measured
model tokens, latency or general task quality. The corpus hash and machine-readable
measurements are retained in [the chart data](assets/evidence-output-metrics.json).
The SVG was rendered and visually inspected.

The first full fixture run covered 1,548 tests (24 optional skips) and found two errors in the
existing service adapter: nonblocking stdin writes did not handle `EAGAIN`.
Both errors reproduced without the evaluator and directly against unchanged
`origin/main` source. The adapter now retries transient backpressure without
discarding pending bytes or resetting its deadline. Deterministic regressions
exercise concurrent output draining, exact input delivery and persistent
backpressure timing out. This is a local subprocess transport fix, not a change
to remote service credentials or permissions.

After that independently reviewed fix, the full `scripts/test.sh -v` run
completed **1,550 cases in 368.846 seconds: 1,526 passed, 24 optional checks
skipped, zero errors or failures**. Skips cover opt-in installed-Claude,
LibreOffice, REA and Serena integrations; they are not live acceptance for those tools.
Both suites cover the frozen runtime source published in `91373ab`, before the
subsequent SIGTERM correction; they are not full-suite results for that correction.
Documentation validation
checked **120 Markdown files with zero issues**, including the five README
entry points, links, anchors and accessible SVG metadata.

The final independent review found a SIGTERM gap: on `91373ab`, terminating the
evaluator left a synthetic controller alive and produced no final attempt
receipt. The corrected evaluator passed **24 focused tests**, including an
independent run in **13.017 seconds**. A real repeated-SIGTERM fixture now
finishes controller cleanup, retains exactly one failed attempt and stops the
remaining matrix with exit status 143. Additional regressions cover handler
restoration, termination before and during process creation, and caller-owned
signal handling for library calls outside the main thread. No model was called.

After that correction, the native suite ran **287 cases in 73.047 seconds:
283 passed, four optional checks skipped, zero failures or errors**, again on
plain macOS arm64 Python 3.14.7 without FCC. The interruption contract and its
limits are documented in [delivery evaluation](DELIVERY_EVALUATION.md).
The full `scripts/test.sh -v` rerun then completed **1,555 cases in 774.356
seconds: 1,531 passed, 24 optional checks skipped, zero failures or errors**.
Runtime and test source hashes stayed unchanged throughout these final runs;
the optional skips retain the same integration acceptance limits described
above.

No worker instruction, MCP tool schema, JavaScript bundle, external dependency,
provider route or running installation was changed. Source publication and
remote CI acceptance are separate from installing this revision; pending runner
qualification and physical Android checks are outside this iteration.

## 2026-10-25 — local visual identity and optional Higgsfield jobs

Developed from `e750a74` in a separate worktree. Two agents implemented the
local identity/verification workflow and optional operator media adapter; a
third reviewed both. Review found and corrected alternate-encoding SVG parsing,
ambiguous create/status response shapes, descendant cleanup, and stale approval
retention after a failed requote. A real two-process fake-CLI race confirmed one
create attempt. No Higgsfield installation, login, upload or generation ran.

The focused new modules pass **44 tests** (21 visual-asset checks and 23 media
job checks). The complete plain-Python native lane ran **272 tests in 38.996
seconds: 268 passed, four skipped**, on macOS with Python 3.14.7. Optional CLI
catalog/live prerequisites represented by skips were not exercised.

The full FCC dependency-environment suite ran **1,570 tests in 354.816 seconds:
1,546 passed, 24 skipped**, with no failures or errors. Optional live/provider
and platform-specific checks represented by skips remain unverified. Expected
negative TLS fixture diagnostics appeared in the log without test failures.
This suite ran against frozen implementation files; subsequent edits only
completed documentation and validation records.

The documented local walkthrough was executed in a disposable directory.
Both SVGs passed source checks. Changing the typography slot then made only
the release card stale; the symbol remained current and neither file was
rewritten. The card includes English, Russian, German, Spanish and French.
A fresh headless Chrome context rendered the static architecture diagram and
card from local markup with page network requests blocked. The final images
were visually inspected; this validates these fixtures on this Mac, not font
availability or rendering on every installation. Quick Look cropped its
thumbnail and ImageMagick lacked a default font, so neither was used as final
layout evidence. The existing Chrome binary was used because the separately
pinned Playwright headless runtime was absent; no browser was downloaded.

The selected skill is **1,724 UTF-8 bytes**. No JavaScript, default worker
instruction file, mandatory dependency or MCP tool catalog was changed.
Byte size is not a token count. Documentation/link checks passed with zero
issues. Cloud response compatibility, billing, media quality and a live
Higgsfield round trip remain unverified; the operator guide labels those
limits and requires separate qualification.

## 2026-10-25 — LearnHarness adoption follow-up audit

A three-agent audit of `9bcfd89` found and fixed concrete gaps in the new
observation, dependency-checking and onboarding contracts. Compaction start and
the first explicit model identity now make prior response usage historical.
Local Python package directories, including standard-library name collisions,
are explicitly rejected by the flat-module checker. JavaScript import scanning
no longer copies the remaining token list for each export.

The published MCP onboarding example now supplies `acceptance_criteria` and is
exercised through the public operation registry; the FCC example omits the
native-only `--auth` flag. All **53 focused tests** passed. An independent
comparison of **208 mixed-syntax and real-source cases** found identical import
references and dynamic-import detections before and after the scanning change.
The native stdlib lane ran **281 tests in 35.129 seconds**: 277 passed and four
optional cases were skipped, with no failures or errors.

The full frozen-source fixture suite ran **1,579 tests in 353.264 seconds**:
1,555 passed and 24 optional cases were skipped, with no failures or errors.

Documentation validation checked **120 Markdown files with zero issues**; the
architecture command checked six selected Python and eight browser files with
no violations. No live model call, browser bundle change or installed-service
update was made by this follow-up. These checks do not establish all possible
runtime imports or the size of a future model request.

## 2026-10-25 — selected LearnHarness adoption

Developed from `e750a74` in an isolated worktree. Two implementation agents and
an independent reviewer covered selected architecture import boundaries,
read-only context observations and optional project onboarding. The reviewer
found a malformed completion-metadata type error; it was fixed before the
final frozen-source run. No LearnHarness source or prompt bundle was copied.

The full fixture suite ran **1,572 tests in 340.064 seconds**: 1,548 passed and
24 optional cases were skipped, with no failures or errors. The plain-Python
native lane ran **274 tests in 34.590 seconds**: 270 passed and four skipped.
All **46 targeted tests** passed independently. The architecture command checked
six selected Python files and eight browser files with no violations; it is a
bounded static dependency guard, not a runtime or side-effect audit.

A separate native workspace configuration in this development checkout passed
the onboarding command's `--dry-run`. It selected only `Read`, `Glob` and `Grep`,
240 seconds, twelve turns, and the 1,757-byte skill. Total explicit instruction
and task payload was 8,330 UTF-8 bytes in that example; this is not the model's
token count or complete context. No model process was launched. A synthetic
completed response followed by compaction retained its historical usage while
leaving current context and window unknown. A read-only retained FCC sample
with 809 events also correctly remained unmeasured because it lacked explicit
completion markers. These observations do not establish teaching quality or
provider billing accuracy.

Documentation validation checked **120 Markdown files with zero issues**.
No Workbench JavaScript, runtime dependency or default worker instruction was
added. Generated configuration and dry-run evidence remain private and ignored.
The installed harness and running MCP services were not changed; source
publication, CI, installation and live acceptance remain separate steps.

## 2026-10-25 — Workbench snapshot and plan-session audit

A three-agent follow-up to `8dbdeb4` fixed malformed snapshots advancing the
refresh timestamp or corrupting retained state, and late plan-detail/action
responses modifying a reopened dialog after authentication changed. Snapshot
admission checks record shapes; failed rendering restores the prior data,
workspace selection and timestamp. Data views render before terminal
reconciliation, preserving established connections when a snapshot is rejected.

The production-build browser suite passed **29 tests in 14.754 seconds**,
including five new cases. They cover invalid rows and nested fields, partial
render rollback, terminal continuity, late plan details and late plan actions.
All **16 localization/static tests** passed. Independent review reran six
focused browser cases and a separate two-terminal scenario: the selected second
terminal kept its original socket, received a status event and accepted input
after rollback; no unexpected API mutation occurred. New race tests wait for
the relevant response and UI state instead of network-wide idleness.

The full fixture suite ran **1,526 tests in 344.683 seconds**: 1,502 passed and
24 optional cases were skipped, with no failures or errors.

The retained/stale desktop screenshot was inspected. The complete initial
JavaScript graph is **344,039 bytes**, or **89,629 bytes gzip**: **1,711 bytes
(0.50%)** and **626 bytes (0.70%)** above `e750a74`, respectively. See the
[capture and method](UI_PERFORMANCE.md). Documentation checks covered
**119 Markdown files with zero issues**.

Browser checks used the existing pinned Playwright 1.62.1 and Chromium shell
1234, synthetic loopback data and no live jobs/models. This establishes the
tested snapshot and session behavior, not transactional recovery from failures
inside the terminal engine itself. The installed Workbench and MCP services
were unchanged.

## 2026-10-25 — Taste-inspired working-screen review

Developed from `e750a74` in a separate worktree after reviewing Taste Skill
v2.1.5 at `12af471f627f866411b4bd785b19646d3672784c`. Three agents covered
upstream research, interface changes, browser regressions and independent
review. No upstream executable code, large prompt bundle, style library or
browser driver was imported.

The full frozen-source fixture suite ran **1,526 tests in 323.218 seconds**:
1,502 passed and 24 optional cases were skipped, with no failures or errors.

All **24 production-build browser tests passed** in 13.171 seconds, including
four new cases. They check the workspace heading and keyboard-operable action
before the attention queue at 1440/768/390 px, filtered attention counts,
honest empty-view copy, and retention of rows and snapshot time during pending,
failed or malformed refreshes. Recovery, stale-state language switching and
timestamp clearing after authentication loss are also covered. Independent
review reran six focused browser cases and all **16 localization/static tests**,
with no remaining blocking findings. A later change only added an empty-view
screenshot; that case was rerun successfully.

The tests used the existing pinned Playwright 1.62.1 and its matching Chromium
headless shell 1234 from the installed checkout's `.vendor/playwright` directory.
An initial launch using the default browser cache failed before any test body;
setting the correct existing browser path resolved it without a download,
dependency change or version substitution. The fixture serves the production
build on loopback with synthetic data; it does not run models or modify live
jobs. Desktop/mobile, stale-state and translated screenshots were inspected.
The accessible workflow SVG was rendered and inspected separately.

The initial JavaScript import graph grew by **905 bytes (0.26%)**, or **300
bytes with per-file gzip (0.34%)**; see [measurements](UI_PERFORMANCE.md).
The optional skill loaded successfully at 1,958 UTF-8 bytes; an empty skill
selection remains empty. Documentation validation checked **119 Markdown
files with zero issues**. The preceding architecture checker also accepted
this tree's selected six Python and eight browser files.

These results establish the stated fixtures and observed layouts, not a general
visual-quality benchmark or complete accessibility certification. Upstream
`inspect.mjs` was reviewed but not executed. The installed harness and active
MCP/Workbench services were not changed. Source push, CI, deployment and live
acceptance remain separate steps.

## 2026-10-25 — directory identity checks and CI failure follow-up

An isolated checkout of `56fc0f86fbe212196c469ef2b4ee2c6170ece1c3` received
the existing directory-identity fix from `3d49b23`, then applied the same
helper to headless file transport, run-report directories and Workbench
artifact scans. Two agents independently reviewed the failed-callsite mapping;
one also reviewed the final implementation delta. No security checks were
disabled. The architecture guide documents the single-component contract and
trusted-root assumptions.

The original CI fixture run recorded eight failed directory-link rejection
checks. The failures establish a compatibility problem in flag-dependent
directory opens; they do not identify a proven gVisor implementation defect.
The candidate keeps the original flags and adds independent nonfollowing
metadata checks against the opened descriptor. This local validation does not
qualify the target container runtime or its memory profile.

**174 targeted tests passed** on macOS with Python 3.14.7 in the existing FCC
dependency environment, in 15.082 seconds, with no failures, errors or skips.
The suite covers the shared helper, evidence search and receipts, skills,
stage handoff, verified memory, guest workspace, worker instructions,
headless transport, run reports and Workbench/document artifacts. The headless
wrapper exercised its ordinary offline Node checks; opt-in real-browser cases
were not enabled. A preliminary plain-Python invocation could not import the
Workbench test module because `aiohttp` was absent; the dependency-complete
rerun above resolved that environment error. Tests used synthetic local
fixtures, with no live-runtime vulnerability reproduction, CI dispatch or
installed-harness changes.

The complete plain-Python native lane ran **228 tests in 33.051 seconds**:
224 passed and four were skipped, with no failures or errors. Documentation
validation checked 118 Markdown files with zero issues. No Workbench JavaScript,
model prompt payload or dependency was added by this fix. Target-runtime CI and
memory qualification remain pending; no local result is presented as their
substitute.

For [PR #38](https://github.com/4alvit/claude-harness/pull/38), the follow-up
was then applied to its existing `4d1c1b1` head, preserving the isolated runner
fixture's explicit `nofollow.py` dependency. The combined implementation
`ecb20ac` passed **247 tests in 75.012 seconds**: all 73 runner tests and the
174 targeted checks above, with no failures, errors or skips at the Python
suite level. Optional live-browser checks remained disabled. An independent
integration review confirmed that the preserved fixture dependency was the
only tree difference from the earlier candidate. The PR can be updated by
fast-forward without replacing its branch or duplicating the original fix.

## 2026-10-24 — optional graph context

The opt-in adapter was developed in a separate worktree from `56fc0f8`.
Twenty-three synthetic tests pass for file/hash/revision binding, malformed input,
scope and symlink rejection, coverage exclusions and the 30,000-byte output cap.
They do not run Graphify, a model, a production worker or an installer.

Two retained Graphify 0.9.95 public-repository extractions were read without
re-extracting source or network access. The adapter checked the original file
hash inventory and preserved the extraction's producer-asserted commit:

- `ha-homelab/terraform-cloudflare-home-assistant` at
  `febb03b9fd56bb51a0c4d12d845a1a4e21abd6ae`, selecting `main.tf`: 12 relations,
  8,904 output bytes, 0.0402 seconds. One missing module endpoint location and
  five unsupported relations were omitted explicitly.
- `4alvit/dbus-service-template` at
  `23b80c0aae94f9b57c706dde1df954f41611eb18`, selecting
  `scripts/render_template.py`: 10 relations, 8,231 output bytes, 0.1215 seconds.
  Forty-one unsupported relations and 18 unaccepted origins were omitted.

These single-run timings measure local context conversion and two source hash
passes, not extraction speed or model quality. Source locations are verified;
graph semantics, complete call coverage and authenticated upstream provenance
are not established by the adapter. No installed harness source, running pool,
MCP configuration or existing CI was changed for these checks.

## 2026-10-15 — installer recovery, five languages and documentation

Developed from `1ce53905e8e0911023401dc7203039b6085c4c31` in a separate
checkout. Three agents implemented and cross-reviewed gateway recovery,
Workbench localization, operator documentation and desktop transport handling.
Independent review found and repaired shared Git metadata being accepted during
recovery, detached installer descendants surviving interruption, an untracked
server after a failed ownership-record write, and dropped queued desktop MCP
replies after client EOF. A second review caught notification traffic extending
the new EOF drain indefinitely; the drain now has a finite queue snapshot.

The actual optional gateway source directory on this Mac contained an empty
worktree with only `.git`, an unborn branch and the exact reviewed `FETCH_HEAD`.
A private copy was preserved before recovery. The guarded recovery checked out
`ab1abecf261594deda56ce40089e4055c40728e7`; the resulting tracked tree was clean.
This establishes source recovery only. It does not establish an npm build,
synthetic gateway acceptance or live provider readiness. Terminal npm preflight
had succeeded for the user while this agent's direct npm connection still failed
with `ENOTCONN`. No proxy, alternate registry or TLS bypass was substituted.

The gateway family passed **91 tests in 29.698 seconds** in the reviewed FCC
Python environment. Tests exercise actual SIGINT/SIGTERM exit statuses, retained
failure stages, process-group cleanup including a descendant that ignores
SIGTERM, rejected shared Git metadata and cleanup after a failed server-state
write. Separate final checks passed **11 clipboard** and **12 desktop-policy**
tests. The transport fixtures use synthetic messages; no real clipboard was
read or written. The native-only lane passed **228 tests in 70.267 seconds**
using plain Homebrew Python and the installed Claude CLI against loopback
fixtures; two optional installed-REA cases were skipped.

Documentation checks cover five matching root READMEs, translated installation
and operations guides, local links and anchors, six accessible SVGs and a
14-page versioned wiki. The illustrated [delivery walkthrough](DELIVERY_WALKTHROUGH.md)
separates a reusable maintenance scenario from recorded UI measurements.
The exporter was tested for preservation of code
examples and existing nonempty destinations. The separate GitHub Wiki tab is
not published: this private repository currently has the Free plan and
`has_wiki=false`. The in-repository wiki remains available with the source.
Detailed locale measurements are recorded in [UI performance](UI_PERFORMANCE.md).
All four translated catalogs contain **486 source entries** with matching
placeholder multiplicity. **16 locale/static checks** and **20 real Chromium
browser tests** passed, including language/documentation agreement, selective
catalog loading, in-place switching, saved preferences, form preservation and
terminal connection continuity. German, Spanish and French desktop/mobile
screenshots were inspected, as were the earlier Russian views. The initial
JavaScript grew by **1.06% raw / 2.19% gzip**; optional catalogs remain separate.
The compact worker contract decreased from 3,031 to 3,022 bytes; neither the
translation catalogs nor these operator manuals enter worker startup context.

An FCC translation attempt produced no usable catalog and was not accepted on
the basis of its report. The maintained German, Spanish and French UI catalogs
were then written and reviewed by separate agents. The initial exploratory full
test run overlapped source edits: the coordinator correctly rejected its stale
loaded fingerprint. That run is not final acceptance and the identity guard was
not weakened. A subsequent frozen-source run exposed an overly short eight-second
completion wait in the real-Git candidate fixtures. A diagnostic edit/review/fix
cycle passed all original assertions with longer collection waits; its review
stage took 21.776 seconds on the busy Mac. A separate worker profile attributed
most work to bounded Git subprocesses, not lock waits. Only that fixture class's
completion collection was extended to 60 seconds, including its uncertain-state
check; production budgets, integrity checks and explicit deadline tests remain
unchanged. The preflight-deadline fixture also gained a clock controlled only
inside its copied runner: it now proves entry into real preflight before expiry,
even when interpreter startup is delayed. Both deadline tests passed, including
a separate delayed-startup check; production clocks were not changed.
A four-job, two-round workflow fixture reached `ready` with all original
assertions after 99.681 seconds, beyond its old 30-second observation window.
Its test-only collection bound was extended to 180 seconds; workflow and
individual job execution budgets remain unchanged.
Final immutable-source checks and publication are recorded in
[PR #31](https://github.com/4alvit/claude-harness/pull/31).

Source publication is separate from updating the shared running installation.
The existing FCC services were not replaced during source recovery, and the
local Ollama model remained stopped. A live installation update still requires
the documented drain, backup, service checks and refreshed MCP acceptance.

## 2026-10-14 — routing observations and optional OmniRoute transport

Developed from `c31a533` in a separate checkout. Three agents implemented and
cross-reviewed route policy, transport observations and the isolated gateway
pilot. Review found and repaired gateway credentials/proxy variables leaking
into worker environments, FCC recovery waits after 429/503, hidden gateway
same-account retry behavior, redirects, native build sequencing and failure
cleanup. No Workbench JavaScript or default worker instructions changed.

Final review also found two boundary cases: a malformed optional gateway
configuration could leave an arbitrarily named credential in a native worker's
environment, and failed pilot evidence writes could leave an accepted receipt.
Gateway environment credentials are now limited to the reserved namespace that
is always removed from workers, and evidence-write failures invalidate the pilot
receipt. The copied-installation runner fixture was updated with its four new
transitive modules; its missing imports had initially appeared as deadline-test
failures. These findings were repaired before publication was marked ready.

The deterministic fixtures exercise private configuration, zero-price catalog
eligibility, fixed model/connection binding, request-scoped dispatch counts,
actual installed FCC conversion against a synthetic loopback gateway, streaming,
rate-limit errors and independent task-acceptance boundaries. In particular,
actual FCC returns promptly after synthetic 429/503 with a very long
`Retry-After`; the original guidance remains in the receipt without sleeping
or making a second owned gateway call. These are synthetic transport tests,
not evidence that the actual OmniRoute server is installed.

The focused policy, runner, health and pilot suites passed 27, 14, 25 and 22
tests respectively. The copied-installation runner regression filter also
passed 88 tests, including both deadline cases. After the live-disconnect correction, another agent
independently reran the 20 observer and 11 gateway runtime cases: all 31 passed.
The native-only regression run completed 228 tests in 33.054 seconds with two
optional installed-REA fixtures skipped, using plain Homebrew Python without
FCC and the installed Claude CLI against synthetic loopback providers. Full
repository and Linux CI results are required on the final PR head; these
focused counts do not replace those checks. The final publication status and
full-suite results are recorded in [PR #29](https://github.com/4alvit/claude-harness/pull/29).

A live ordinary-FCC protocol probe used a separate temporary proxy on port
18085 and the already-retained public catalog from
`2026-10-14T17:35:56.213231+00:00`, still within the six-hour policy window.
No cache timestamp was changed. A fresh catalog fetch was unavailable on that
network attempt. The first successful probe exposed an observation bug: a
normal client disconnect after the final body was labeled as failure. The
fix records disconnect timing and preserves early-disconnect failures.
The final two-request tool/nonce probe passed in **6.743 seconds**, and both
request observations were `complete`, with complete bodies and terminal
responses. Evidence is in `output/routing-live-probe-final.json` and
`output/routing-live-health-final.json` in the development checkout. The
temporary proxy was stopped. This proves that narrow protocol exercise, not
autonomous code quality or the identity of the underlying model weights.

The OmniRoute installer was actually attempted using the pinned source and
DIRECT npm configuration. Source checkout succeeded, but the official registry
connection failed with `ENOTCONN` during dependency installation. Consequently
the real gateway build, its synthetic check, and the planned gateway-versus-FCC
model-quality/latency comparison **were not completed**. No gateway process was
started and no real provider key was imported. The private installation record
is `output/gateway-pilot-install-20261014.json`; the install log is under
`.state/gateway-pilot/`. The stopped local Ollama model remained stopped.

Code publication and installation acceptance are separate: shipping these
opt-in scripts does not enable the gateway or refresh an existing shared MCP
connection. Use [routing operations](MODEL_ROUTING.md) and the normal
[maintenance window](INSTALLATION.md#step-2-disconnect-stop-and-back-up).

## 2026-10-14 — on-demand REA gateway

Developed from `af8e047` with separate agents reviewing upstream contracts,
profile integration, transport behavior and regression coverage. The optional
`reverse-extended` profile preserves the existing static `reverse` profile and
ordinary worker context. It uses REA 6.4.0's 170-operation catalog and bundled
skill version 37; repository-main skill version 42 is not this runtime contract.
The catalog SHA-256 is
`517d425a46e0a29ce45919a4f810a257d52211177ba828e3beafd4cc37b75792`.

The final native-only lane passed **228 tests in 46.121 seconds**, including
installed-Claude catalog checks and real installed-REA fixtures, in the plain
Homebrew Python environment. The new suites cover 10 profile/skill/native
integration cases, 20 gateway cases and 18 transport cases. Checks include
complete catalog and guide hashes, exact execution allowlists, no inherited
provider secrets/startup target, large-schema pagination, immutable retained
results, malformed-response handling, process-group cleanup and no automatic
replay after timeout or uncertain transport. A test fixture now compares Python
executable identity across symlink spellings and uses its own desktop lock.

The full local regression run completed **1,368 tests in 402.412 seconds**:
1,364 passed and four optional fixtures were skipped. It used the installed
FCC Python, `HARNESS_TEST_REA=1` and the installed Claude CLI. The final log is
`output/rea-full-final.log`; the native-only log is
`output/rea-native-verified.log`. These local results do not substitute for
GitHub CI or a refreshed shared MCP installation.

The real REA process initialized without an open binary. Installed-package
fixtures exercised static JavaScript analysis and preserved source hashes.
A separate agent followed the skill to inspect a synthetic ZIP, then independently
verified its source hash, `note.txt` member name, 42-byte size/content hash and
retained result hash. The result reported central-directory coverage and no
runtime-behavior proof. This verifies the package-inventory path; it does not
validate native decompilers, Android devices, firmware extraction or browser
instrumentation on this Mac. Native Claude account authentication was unavailable;
its live provider was not tested. FCC and native local transport checks are
separate from account readiness.

The first live North/FCC trial selected upstream `detail: summary`, spent its
16-turn budget searching omitted details and produced no accepted report. The
skill now explains the distinction between gateway pagination and upstream
summary evidence; execution starts its preview at the decoded evidence pointer.
This observation is not a claim of reliable autonomous model acceptance.
A second free-form trial still selected a summary and ended without a valid
structured report; it is not accepted. The documented bounded prompt then
completed through live North/FCC in 11 turns, with one analysis call and a
valid control-tool report. The host independently matched `estimateTariff`,
`index.js` line 1 columns 0–63, the unchanged fixture bytes and result SHA-256
`2c8804f13fa22c9a2e9adeea2f19f4e1981d8ea1780dc5ce50cc7d7eecd8f032`.
This establishes that specific extraction, not broad autonomous reverse
engineering; the run's independent-acceptance flag remains false.
Private run evidence is retained under `output/rea-*` and `.runs/` in the
`claude-harness-rea-on-demand` checkout. The local Ollama model remained stopped.

## 2026-10-13 — local model lifecycle commands

The `local-model install|start|stop|uninstall` convenience interface was added
on the PR #26 baseline (`fffe164`). Separate agents implemented and reviewed
model removal, regression fixtures and English documentation. Cross-review
found and corrected temporary-server cleanup failures and replacement process
ownership before publication. Legacy `setup-local-model install|download` and
`local-model serve` remain available.

The focused runtime, lifecycle, registration, server and model-policy suite
passed **98 tests in 6.995 seconds**. The native-only lane passed **180 tests
in 27.213 seconds** in a plain Python environment without FCC, including the
installed-Claude catalog checks. Fixtures verify exact-tag removal, preservation
of unrelated files and models, digest drift, partial deletion and lost responses,
configuration retention on failure, temporary startup/cleanup, replacement
process refusal and serialization by the existing lifecycle lock. The HTTP
adapter separately accepts Ollama's empty successful DELETE response while
retaining strict JSON parsing for normal requests.

On the installed M5 Pro runtime, the new `install` command returned
`changed: false` with the original pinned digests and no model download. The
new `start` command verified the existing model and server. The local FCC
proxy was restarted and model selection passed. No new inference benchmark
was run, and the installed model weights were not uninstalled. Removal evidence
is from isolated fixtures, not live deletion or a measured disk-space recovery.
Private evidence is in `output/local-lifecycle-*` in the retained installation.

## 2026-10-13 — optional local FCC model installation

The [local-model integration](LOCAL_MODELS.md) was developed from `cfacc409`
with separate implementation and review agents. The target Mac has an Apple
M5 Pro, 48 GiB unified memory and macOS 26.7.1. The official pinned Ollama
0.40.3 archive and Qwen3-Coder 30B weights installed successfully. Local
verification accepted source digest
`06c1097efce0431c2045fe7b2e5108366e43bee1b4603a7aded8f21689e90bca`
and managed 64K model digest
`f3cbb8f20aa28cb2436416c62a1ff17865dbe170e457c1e5420c9c030d46f8e7`.

Both executables contain native arm64 slices; macOS `sample` reports ARM64
execution for the running Ollama server and its `llama-server` inference
process. The runtime log identifies Apple M5 Pro Metal, 49/49 layers on the
GPU, Flash Attention and a 3,264 MiB Q8 KV cache. After real generation,
Ollama reported 65,536 context tokens and 22,040,029,428 bytes for both total
model allocation and GPU allocation (`100% GPU`). This is observed native
Apple Silicon/Metal execution, not evidence of an M5-specific binary.

One warm, short prose-generation sample produced 178 tokens in 2.163093
seconds of generation, approximately 82.29 tokens/second. Its prompt contained
37 tokens; the full request took 2.312549 seconds. The host snapshot reported
zero swap use and 22% free memory. These measurements describe that sample,
not long-context throughput, end-to-end coding speed, a RAM guarantee or a
comparison with cloud Claude.

The installed Claude 2.1.267 was also exercised against a synthetic provider,
using the real runner's generated instructions, Read/Write and reporting tools.
Its initial request measured 15,176 UTF-8 JSON bytes, with a 14,812-byte FCC
Ollama projection, within the 32,768-unit initial allowance. All three requests
in that fixture passed admission and a real temporary file was written.
These measurements are not exact model token counts or model-quality scores.

The final full local fixture run executed **1,293 tests in 306.679 seconds:
1,289 passed, four explicitly skipped, none failed**. Installed-Claude,
headless Chromium and installed REA fixtures were enabled; the skips were
three optional LibreOffice checks and one optional Serena check. The source
was held fixed throughout this run, including the final port-reuse correction
and FCC schema diagnostics. An earlier development run invalidated by source
changes during execution is not counted as successful validation.

The final native-only lane executed 153 tests in a plain Python environment
without FCC: 151 passed and two installed-Claude catalog checks were skipped
because their opt-in executable was not set. Those two checks then passed
separately using the same plain interpreter and the installed Claude CLI.

The native-host guard requires arm64 macOS for both installation and server
launch, rejecting Rosetta before executing Ollama; read-only checks stay portable.
After download-progress and FCC schema diagnostics were added, an independent
focused run passed all 60 runtime, registration and local FCC server tests in
7.982 seconds. The final port-reuse correction passed 62 focused tests in
6.247 seconds, including real loopback/wildcard listener rejection and a
closed-connection TIME_WAIT case. Live shutdown then caused local selection to
fail without fallback; immediate restart, metadata verification and a fresh
protocol/tool-roundtrip probe all passed. The bounded connect probe rejects
active listeners before the reusable bind, avoiding macOS wildcard sharing.
Repeated runtime installation and model provisioning returned `changed: false`.

Actual model downloading uses direct transport. A controlled downloader-only
termination and retry retained 1,056,096,448 bytes of partial data with the
Ollama server left running. The resumed download subsequently completed and
passed the pinned digest and model metadata checks.

Live tasks used the real Claude CLI, local FCC proxy and installed model:

- File task `20261013T170642Z-1c2b89dc` completed with a valid report. The
  host independently checked the saved JSON's exact fields and values,
  integer types, copied nonce and unchanged input.
- First code task `20261013T170707Z-c6cc145f` correctly repaired an overnight
  tariff-window defect and its five tests passed, but it used malformed report
  arguments and reached the 12-turn limit. The harness correctly recorded the
  run as failed/unverified; correct code alone did not turn it into a pass.
- Fresh code task `20261013T170845Z-ef40208e` used a 20-turn cap and an explicit
  reminder of the report's exact keys and JSON array types. It completed with a
  valid report; an independent rerun passed all five unchanged tests. This
  was a fresh attempt with different instructions, not a reclassification of
  the first run.
- First network-restricted file task `20261013T170923Z-9fb0ed99` wrote the
  correct file and a valid report, then repeatedly attempted reporting until
  its 16-turn cap. It correctly remained failed/unverified.
- Fresh network-restricted task `20261013T171048Z-b75c3fd4` added an explicit
  stop-after-report instruction. It completed with the observed sequence
  Read, Write, Read, one report and a plain-text finish; independent file
  checks passed.

For those restricted tasks, a macOS sandbox denied a non-loopback connection
with `EPERM` and was inherited by the FCC launcher, Claude CLI and reporting
children. The parent harness performed process-ownership checks outside the
sandbox because macOS denied `/bin/ps` inside it. The Mac itself remained
online. Ollama separately had its cloud feature disabled, and the local proxy
retained its loopback-only outbound guard. This verifies a bounded task with
network-restricted task processes; it is not a whole-machine air-gap test or
a claim that every optional tool works offline.

Host result checks are separate evidence: these runs' stored
`independently_accepted` flag remains false because no automatic acceptance
record was written. The model remains experimental. The failed reporting
attempts show why task-level checks, precise completion instructions and
bounded retries are still necessary. Claude CLI cost estimates for this
unknown local model are not actual Ollama provider charges.

The existing FCC configuration required an explicit schema 1-to-2 migration.
A private mode-0600 backup was made first; comparisons confirmed unchanged
effective settings, model routes and credential semantics after migration.
Registration then changed only `OLLAMA_BASE_URL` to `http://127.0.0.1:11435`,
and repeating registration returned `already_registered` with `changed: false`.
The actual FCC `ProviderRuntimeManager.refresh_provider('ollama')`, running
under the local network guard, discovered both the source and managed models.
No ordinary FCC UI was started, restarted or proven refreshed by this check.
See the [FCC configuration migration guide](LOCAL_MODEL_FCC_MIGRATION.md).

Private logs and fixtures are in `output/local-live/`, `output/local-*.log` and
`.runs/` in the development installation. They are not committed. No production
MCP parent or existing cloud proxy was replaced by these checks.

## 2026-10-13 — finite campaigns and Workbench result review

The [selected Odysseus patterns](ODYSSEUS_ADOPTION.md) were implemented
independently on the PR #24 source baseline (`f6cb83f`). Three agents implemented
or reviewed the campaign engine, frozen comparisons, and background deliveries;
independent cross-review found and fixed lost-ack workflow identity, cancellation
while a driver holds its lease, and comparison retry identity after closing its
panel. Uncertain execution remains inspectable and is not replayed.

The native lane passed **95 tests** in a plain Python 3.14.7 environment without
FCC. A separate real CLI smoke used that interpreter and a private Git fixture
to run pool initialization and campaign create/status/pause/resume/cancel; no
worker was dispatched. The 18 campaign tests exercise real SQLite/Git state,
concurrent drivers, native request construction, restart, budget reservations,
deadlines and cancellation. Model dispatch is suppressed in those fixtures.

The full local regression run executed **1,213 tests in 287.715 seconds: 1,209
passed, four skipped, none failed**. The skips were three optional LibreOffice
fixtures and one optional Serena fixture. Installed-Claude loopback, headless
Chromium and REA checks were enabled. Two additional comparison regressions
passed in the focused coverage run below. The final startup-order correction
and its new regression passed a subsequent **45-test** HTTP/server/native run:
invalid comparison state is rejected before the job scheduler starts. That
correction was also independently reviewed. CI checks the final published tree;
the earlier full local run does not include these three added test cases.

Focused execution of campaign, comparison, delivery, existing job and HTTP tests
passed **73 tests** under coverage.py 7.16.2 with branch measurement. The measured
files are the campaign engine (221/240 lines, 76/90 branches), comparison service
(241/265 lines, 90/110 branches), and job manager including deliveries (574/646
lines, 223/266 branches). Each exceeds 80% on both measures. Aggregate counts are
1,036/1,151 lines and 389/466 branches; the published strict coverage checker
accepts the report. This is focused coverage of these three modules, not a claim
of whole-repository coverage or exhaustive fault detection.

Real headless Chromium against an isolated loopback fixture passed **13 browser
tests**: existing results/artifacts, attention, native plan defaults, A/B hiding
and reveal, untrusted text, blank initial vote, mobile layout, UTF-8 limits,
create retry after a lost response, follow-up origin navigation and separate
seen/accepted states. Desktop and mobile screenshots were visually inspected.
HTTP tests separately use actual JobManager persistence/local echo processes
to verify the new routes, CSRF/session checks and absence of implicit acceptance.

The production UI build changed JavaScript from 348,612 to **357,240 bytes**
(+8,628; 2.47%). Its initial `app.js` grew by **744 bytes**; the new comparison
chunk is 5,987 bytes and the existing lazy job-detail chunk is 12,520 bytes.
Only manifest-listed outputs are counted, excluding stale ignored build files.
No npm/Python dependency or default worker instruction/catalog was added.
Documentation links, fenced examples, workflow schema, shell syntax and native
CLI arguments were checked. The standalone campaign guide includes a parent
prompt without adding it to ordinary worker context.

Private evidence is under `output/odysseus-adoption/` in the development checkout:
fixture logs, coverage JSON, CLI smoke record, UI manifest measurements and
screenshots. No live Anthropic authentication/model request, production upgrade,
external notification or unattended infinite maintenance run was exercised.


## 2026-10-13 — repository maintenance prompt and coverage example

The [maintenance pack](examples/repository-maintenance/README.md) was checked
against the current workflow parser, native model/tool catalog and documented
candidate/acceptance behavior. Separate agents reviewed the campaign protocol,
forge operations and coverage gate. Review corrections added explicit resource
reservation and remaining-time limits, resumable epoch accounting, and precise
language about structural review declarations.

All nine focused coverage-gate tests pass, including strict 80% boundaries,
weighted counts, unmeasured branches, inconsistent/malformed input, bounded file
reading and actual CLI exit/output behavior. A separate real coverage.py 7.16.2
exercise executed the workflow template's exact check command with private
fixture paths. The fully covered fixture passed with 12/12 lines and 10/10
branches. Its negative control passed its unit tests and had 10/12 lines, but
8/10 branches, so the gate correctly returned 1. The combined displayed
coverage was 82%; it was not mistaken for passing separate line/branch gates.

The native manifest validates against the actual workflow schema; its shell
check syntax, JSON templates, Markdown links/anchors and published CLI examples
were checked without executing their install, login or publishing instructions.
The parent prompt is loaded only on request; no shared worker instructions,
default context, runtime routes or JavaScript sources change.

The full local suite ran 1,168 tests in 283.418 seconds: 1,164 passed and four
were skipped (three optional LibreOffice fixtures and one optional Serena
fixture), with no failures. Installed-Claude loopback, headless and REA checks
were enabled. The subsequent same-host macOS/Linux clarification changes only
documentation; it does not claim a live Linux account test.

This validates the documentation and example check, not an autonomous campaign
on a real target repository. No two-, five-, 300-attempt or indefinite campaign
benchmark, arbitrary target coverage result, native model authentication or
production installation upgrade is claimed. Private validation artifacts are
under `output/maintenance-validation/` in the development checkout.

## 2026-10-13 — selective ECC workflows and strict worker configuration

The candidate based on `90d014d` adopts selected methods from ECC v2.2.3,
commit `c05b2d6614f62f6db0047669aa4eefb223d478f9`. The review inspected upstream
source without running its installers, hooks or observers. The maintained
implementation adds two opt-in read-only workflows, measured skill discovery
and a bounded, strict local-stdio worker configuration loader. No ECC runtime,
new dependency or automatic memory promotion is installed.

The final full regression suite ran **1,159 tests in 278.922 seconds: 1,155
passed, four skipped, none failed**. The skipped tests were three optional
LibreOffice fixtures and one optional Serena fixture. Installed Claude Code
2.1.267 loopback catalog checks, the headless browser and pinned REA fixtures
were enabled. The Python fixture socket guard was active; this is not an
OS-wide network sandbox. Runtime sources were unchanged during this run.

The native-only lane ran **77 tests in 16.244 seconds, all passing**, in a
clean Python 3.14.7 virtual environment without the FCC package. This includes
the installed Claude CLI loopback checks, recipe ceilings and frozen skill
sources, configuration rejection and Unicode context measurements. These
checks make no public model calls and do not prove native subscription access.

The shared `CLAUDE.md` is unchanged. Selecting no skill adds zero skill-context
bytes; the new research and learning packs add **1,918** and **2,201 UTF-8
bytes**, respectively, when selected alone. The existing `repository-work`
source grew by 320 bytes. These are byte counts, not token or full-request
estimates. The parent MCP catalog remains five tools and 5,753 serialized bytes
under the same measurement. Workbench syntax/build checks passed; all seven
built files match the preceding native candidate byte for byte, including
348,612 bytes of JavaScript. There is no frontend bundle growth.

A separate review agent read the original synthetic task and four supplied
inputs, selected `absorb-existing`, preserved the initial-BOM boundary, rejected
a generalized retry interval and kept the reported checker output distinct
from freshly executed checks. This is one agent-assisted behavioral exercise,
not a Claude CLI/backend benchmark or general autonomous acceptance.

Three actual FCC trials used the explicit
`open_router/cohere/north-mini-code:free` route through the existing proxy, with
only `Read`, the selected `learning-review` skill and the normal reporting
control tool. Actual upstream model/provider identity remains unverified.
The original task, inputs and worker evidence were retained for each attempt:

- `20261013T124600Z-2e85c6f5` looked for comparison guidance in incorrect parent
  paths and exhausted its turn budget. It returned no report and remained
  `unverified`.
- `20261013T124715Z-40a21823` used the clarified exact paths and read all four
  intended inputs. It returned prose without the required report, understated
  evidence limitations and proposed an inadequately scoped simplification.
  It remained `unverified` and failed behavioral acceptance.
- `20261013T124756Z-f5fb8f3a` received explicit reporting and evidence criteria.
  It identified the useful whole-input BOM rule but needed one repair after an
  unsupported report outcome. Its eventual `succeeded` self-report omitted the
  explicit review verdict, provenance and applicability qualifications. Its
  `changes` array also described a proposal, not an actual edit. The host did
  **not** accept it as a complete autonomous review.

All four fixture data files remained byte-identical to their original inputs.
No acceptance receipt, persistent lesson or instruction change was created by
these trials. The final task and a separate host checklist are published in the
[repeatable exercise](examples/learning-review/README.md). The supplied parser
and checker results are synthetic review inputs, not freshly executed proof.
This fixture and prompting may help evaluation; the three trials do not show
that prompting alone makes the workflow reliable.

Private logs and measurements are under `output/ecc-research/` in the candidate
checkout, with original worker artifacts in `.runs/`. The new configuration was
generated only in that checkout. The production source, installed FCC package,
proxy service and parent MCP registrations were not upgraded or restarted.

## 2026-10-13 — native Claude backend and installation portability

The candidate based on `6c6e746` adds an opt-in `claude-native` backend. The
final native-only lane ran **52 tests in 14.999 seconds, all passing**, in a
clean Python 3.14.7 virtual environment with no `free_claude_code` package.
This included two tests against the installed **Claude Code 2.1.267** with a
synthetic loopback provider: exact native tool selection, scoped reporting,
explicit file reads, no ambient instruction canaries, hooks or unrelated MCP
servers, and an actual fixture file write. These checks make no public model
requests. Runner help and MCP catalog checks also executed with `python3 -S`.

The final full frozen-source regression run at `669b081` executed **1,141 tests
in 281.435 seconds: 1,137 passed, four skipped**. The skips were three optional
LibreOffice fixtures and one optional Serena language-server fixture. Installed
Claude catalog checks, the headless browser and pinned REA fixtures were enabled.
The complete suite is also exercised by the PR workflow.

A separate installed-CLI loopback probe preserved `CLAUDECODE=1`, as inherited
from a parent Claude session. The bounded native `--print` worker completed with
the exact `Read` tool catalog and three synthetic provider exchanges, without
starting hooks or unrelated MCP servers. This checks the delegated worker path,
not interactive nested sessions or live subscription access.

Testing an actual macOS Python 3.11.16 environment exposed six runner failures:
that Python build has no `os.waitid`. This was an unsupported-runtime finding,
not a successful portability check. The implementation now requires Python
3.13+ on macOS or 3.11+ on Linux, plus the actual `waitid`, `WNOWAIT`, `P_PID`,
`WEXITED` and `WNOHANG` exports. Setup, doctor, coordinator configuration/pools,
and native Workbench initialization reject incompatible runtimes before
creating unusable state. Fixtures verify each missing primitive, unchanged
existing state and preservation of the legacy FCC path. Linux Python 3.11 and
3.14.7 are separate no-FCC CI lanes; a local Mac run is not a Linux acceptance.

A separate source-only installation copy successfully ran native setup,
reporting/evidence readiness probes and real stdio MCP initialization and
capability discovery using the clean interpreter. It exposed five coordinator
tools and the `sonnet`, `opus`, `haiku` aliases, with native backend/auth policy
and no FCC-only profiles. The installed CLI passed compatibility, including a
paired parser check for its hidden `--max-turns` option. Repeating setup with
macOS Python 3.11 was correctly rejected.

That environment reported no recognized native subscription login. No live
Anthropic inference was attempted, no alternate API payment mode was used,
and no live account/model or general task acceptance is claimed. The existing
FCC installation, proxy and production parent registrations were not changed.

Workbench UI checks, the production build and all **10 Chromium browser tests**
passed, including planner/worker selection by native provider role. No frontend
dependency was added; the changed application source is seven bytes smaller.
Pinned REA installation used `bin/setup-rea --direct` without changing global
npm/proxy settings. Private logs, clean-install probes and fixture evidence are
under `output/native-validation/` in the development checkout.

## 2026-10-12 — optional static REA integration

The candidate based on `21512a2` adds a separate `reverse` profile with pinned
`rea-agents@6.4.0`. On macOS, Node 26.8.2 and the installed FCC 6.16.0 / Python
3.14.7 environment, the complete frozen-runtime suite ran **1,071 tests in
287.586 seconds: 1,067 passed, four skipped, none failed**. The skips were three
optional LibreOffice fixtures and one optional Serena language-server fixture.
Installed-Claude catalog checks and the real REA fixture were enabled. The
Python fixture socket guard was enabled; it is not an OS-wide network sandbox.

The 14 REA tests cover input capture and hashes, traversal/symlink/special-file
rejection, size limits, structural pagination, retained-result drift, argument
validation, output-directory overlap, child environment, timeout and normal-exit
process-group cleanup, file output limits, opt-in discovery, and actual pinned
analysis/IPC tracing/version comparison. One additional runner regression checks
that a narrow REA selection includes only its backend and reporting tools.
The fixture application deliberately throws if executed. These fixtures do not
make model calls. The public setup helper also completed
`bin/setup-rea --direct` successfully with locked npm dependencies and the
compatibility check; global npm and system proxy settings were not changed.

Two separately retained live direct-runner checks used the explicit
`open_router/cohere/north-mini-code:free` route through the installed proxy on
18082. Actual upstream model/provider identity remains unverified. Each fixture
had a fresh random IPC channel, a pre-dispatch source hash and a prescribed
one-analysis, one-trace, one-read, one-report sequence. Host checks recomputed
result hashes and graph sizes from the saved JSON instead of trusting the report.

- `20261013T023552Z-aa131a3c` returned correct counts (one seed, seven nodes,
  six edges), hashes and a static-evidence limitation, with no tool errors or
  report repair. However, it analyzed `.` instead of the requested `app`
  subdirectory. It passed 21 of 22 host checks and **failed strict scope
  acceptance**. The parent directory contained only the fixture application;
  this does not make the path substitution acceptable.
- `20261013T023639Z-159fbb02` used a new fixture and an explicit literal
  `{"path":"app"}` instruction. It passed all 22 host checks, including exact
  target, call counts, trace/read arguments, unchanged input, result hashes,
  graph counts and static-only disclosure. No task-tool retry or report repair
  occurred. This is acceptance of one synthetic static investigation, not
  general reverse-engineering, reconstruction or deployed-parent acceptance.

The selected capability instructions add 1,543 UTF-8 bytes; the shared plus
REA instruction text is 4,564 bytes before the dynamic runner contract. The
optional skill adds 1,048 bytes. These are byte measurements, not token counts.
The four-tool catalog is below 5,000 bytes. Existing `full` instructions and
the Workbench JavaScript bundle are unchanged.

A separate real-package ASAR smoke packed the checked-in fixture and confirmed
the exact IPC seed with 12 traced nodes and 13 edges. Fresh isolated coordinator
MCP discovery returned all four profile tools and the recipe. Neither check
used the already-running production parent or changed its shared pool.

Private logs, pre-dispatch oracles and independent checks are retained under
`output/rea-validation/` in the integration checkout; original worker artifacts
remain in its `.runs/`. The main installation and existing parent processes were
not changed for these checks. Installation, reconnection and actual parent-MCP
validation remain separate deployment steps.

## 2026-10-12 — integrated upgrade and managed-tool rollout

The integration tree `e33f013` combines the reviewed FCC upgrade `e420dae` with
the Workbench attention changes merged as `332dc9f`. The conflicts were confined
to documentation; both validation histories and changelog sections are retained.
[PR #18](https://github.com/4alvit/claude-harness/pull/18) merged as
`515d1c9b04cc60658fb75f58646a1d352aded2c8`. UI dependency installation, JavaScript
syntax checking (`node --check`), the production build and all nine Chromium
browser tests passed locally and in CI. These are fixture checks, not
live-provider or deployed-application acceptance.

The first combined suite ran 1,056 tests in 337.058 seconds and was **not
accepted**: two subcases of the nonregular-instruction-file regression exceeded
their unchanged five-second subprocess deadline. Both affected `desktop.md`
(FIFO and directory); the corresponding `CLAUDE.md` cases passed. Four optional
checks were skipped. The initial isolated reproduction passed all four cases,
but an early repeated run reproduced five timeouts among 20 source checks.
A later diagnostic run passed 80 of 80 unchanged source checks in 7.422 seconds,
with a maximum child duration of 0.137 seconds. It retained an external sampler
for delayed children, but none exceeded one second, so no stuck stack was
captured. The root cause remains unproven; no code fix is claimed and no timeout
or safety assertion was relaxed. The original failure log and diagnostics are
retained.

The final frozen-source local rerun completed **1,056 tests in 252.945 seconds:
1,052 passed, four skipped, and none failed**. The skips were three optional
LibreOffice fixtures and one optional Serena language-server fixture. The
[final PR-head CI run](https://github.com/4alvit/claude-harness/actions/runs/38316813290)
completed at `d7b748b908c0bfac1a57d5dd9c3c196bb2508132`: **1,056 tests in
249.160 seconds, with 1,041 passed, 15 skipped, and none failed**. Its skips were
14 installed-Claude catalog checks and one optional Serena fixture. The final
head differs from the tested integration tree only in documentation. Both
environments also passed all nine Chromium browser tests. These reruns validate
the final source; they do not explain the earlier intermittent deadline failures
or establish acceptance for skipped integrations.

During the maintenance window, the managed global FCC tool was replaced at its
existing absolute prefix with FCC 6.16.0 and Python 3.14.7. Independent comparisons
matched all 122 installed dependency versions and all 483 installed FCC package
files against the validated candidate and reviewed archive. The coherent old-tool
backup passed checks of seven SQLite databases and 6,468 files across 92 RECORD
inventories. The pool identity, policy and configuration were preserved. Sixteen
old parent MCP processes were stopped before replacement. The stable production
checkout was then fast-forwarded to merged revision `515d1c9`; its source tree
matches the verified PR head. Profile setup, both installed adapter checks, UI
dependency installation, JavaScript syntax checks and the production build
passed from that checkout.

The dedicated proxy on port 18082 restarted under the new global environment.
Workbench was relocated from its separate attention worktree to the stable
production checkout, and its managed macOS app was updated. The service retained
its exact PATH, absolute Python prefix, state directory and provider
configuration. Workspace and narrow-evidence North profile diagnostics reported
ready, and Workbench diagnostics reported healthy. The existing browser tab was
reloaded; accessibility state and a screenshot showed a connected host with
rendered Attention and history. These observations establish service and UI
readiness, not a live worker task's acceptance.

At service startup, all 62 coordinator job rows, 11 Workbench job rows and two plan
rows matched the pre-upgrade records. Private FCC settings and Workbench
configuration were unchanged. Four historical Workbench jobs already had a
provider-policy mismatch before the upgrade; their original records were
preserved without replay or incidental repair. The old parent connections were
not silently reused; the subsequent actual-session check is recorded below.

A separate production direct-runner smoke at source `515d1c9`, run
`20261012T223709Z-1c8531fc`, completed in 22.208 seconds and passed 19 functional
host checks. Independent verification recomputed three rows and their sum of
108, replayed the complete-read receipt and the exact physical-line citation,
and confirmed unchanged input and workdir contents. Index, read and search each
ran once. However, the strict task's **exactly-one-report and
no-validation-errors criteria failed**: the first report supplied an object as
its summary and was rejected with `INVALID_REPORT` and `recorded: false`. A
second report corrected the summary serialization without replaying task tools.
This is a functional smoke with a report repair, not clean one-shot acceptance.
All six completed inference requests returned HTTP 200 with the explicit
`open_router/cohere/north-mini-code:free` route through the production proxy on
port 18082; actual upstream model/provider identity remains unverified. No
coordinator submission or parent-MCP acceptance was performed by this direct
run. Its retained checks are `production-direct-verification.json` and
`production-direct-routing.json` in the private evidence directory below.

The actual parent chat subsequently reconnected to production MCP instance
`e180f79269954c79bafe2afb7f19f868` at source `515d1c9`. Its runtime check reported
matching loaded/current source hashes, compatible pool policy and mutation
permission. From that same session, job
`job-640c86ab90054b68bc7a67ff1733c52a`, run
`20261012T225048Z-b881cff1`, completed with exit code zero. The prepared host
verifier passed **all 25 checks** for the synthetic CSV read, integer sum and
receipt-backed citation: three rows, sum 108, the expected batch, and the exact
third physical line at byte range `[37, 59)`, including its terminating newline.
Index, read, search and report were each called exactly once, with no reported
tool errors; the input remained unchanged. Unlike the earlier direct smoke,
this run needed no report repair.

The tool's automatic acceptance flags correctly remained false. This is
independent host acceptance of one bounded synthetic fixture, not general
autonomous acceptance or verification of the upstream model/provider identity.
The verifier did not mutate state or publish acceptance memory. A subsequent
history comparison confirmed that all original 62 coordinator job rows were
unchanged and only this new job was added, for 63 total; all 11 Workbench job
rows and both plan rows remained unchanged. The raw MCP result, independent
checks and history comparison are retained as `production-mcp-result.json`,
`acceptance-verification.json` and `history-after-live-mcp.json` in the private
evidence directory below.

The [managed-tool procedure](FCC_UPGRADE_2026_10.md) records same-prefix
replacement and rollback. uv 0.12.7 retained the exact commit URL but normalized
the URL hash out of its receipt and `direct_url.json`; those metadata files alone
do not prove the archive digest. The original hash-pinned installation record
and independent installed-source comparison are retained as separate evidence.
Private combined-run logs and browser evidence are under
`../../output/fcc-rollout-20261012/` and are not included in repository clones.

## 2026-10-12 — FCC 6.16.0 isolated validation before rollout

The isolated upgrade uses upstream tag `v6.16.0`, exact revision
`4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b`, and Python 3.14.7. All 408 installed
FCC Python files matched the verified source archive, with no missing, extra or
changed files. At this isolated-validation stage, the existing global FCC 5.15.2 /
Python 3.14.0 environment was preserved; the later managed-tool rollout is recorded
above. Source, installed dependencies, running proxy and parent connections
remain separate upgrade boundaries; see the [upgrade guide](FCC_UPGRADE_2026_10.md).

Focused offline checks passed: 14 launcher tests, 22 native conversion/SSE
identity tests, 16 web-helper tests, 34 routing/context/process-lifetime tests,
five real inference-runtime tests and 14 installed-Claude 2.1.267 catalog tests.
The inference tests use a synthetic loopback OpenRouter endpoint with the real
upstream HTTP client, authentication, conversion, token counting and streaming.
They cover tool-result images, exact routing, the 81,920 default output reserve,
an interrupted response, no replay, released request leases and closed clients.
They do not contact a public model.

Those tests caught the new FastAPI lazy-router representation; selecting the
actual upstream endpoint router fixed startup. A separate real subprocess
check found queued Loguru semaphores surviving SIGTERM. Explicitly draining and
removing the owned log sink during lifespan shutdown fixed it. The new process
regression passes with empty warning output and unchanged synthetic owner
configuration; removing only that cleanup in a private copy reproduces the
failure. Startup exposes only the documented messages/count, health and owner
status endpoints and does not initialize shared FCC databases or interactive
services.

Two bounded live checks used the isolated candidate proxy on port 18083:

- `north`, run `20261012T212641Z-e8d3dc9a`, completed the prepared
  `workspace-code-readback-v3` task. The independent host verifier accepted all
  34 checks: the generated Python program correctly aggregated 19 randomized
  records into four groups; input remained unchanged; only the allowed script
  and output were created; the exact task sequence was Read, Write, Bash, Read.
  There were two reporting calls, including one validation correction without
  repeating task actions. This is acceptance of this bounded fixture, not a
  general claim that model self-reports are trustworthy.
- `omni`, probe `probe-e0505e2e27e3e0f6`, passed a two-request tool roundtrip:
  the final answer preserved a random nonce and correctly identified a random
  solid-color PNG supplied inside the tool result. `qwen` was absent from the
  fresh catalog and was rejected before inference; Omni was explicitly selected
  for a separate probe. No paid fallback or automatic model substitution was
  enabled. The actual upstream endpoint/model identity remains unverified.

The frozen full local suite ran 1,040 tests in 390.599 seconds: 1,036 passed,
four were skipped, and none failed. Skips were three optional LibreOffice
fixtures and one optional Serena language-server fixture. The new proxy-process
regression was added after that run's discovery and passed separately. A
pre-existing SQLite connection leak in a Workbench test was also fixed; all 23
terminal/WebSocket tests passed with ResourceWarning enabled and no unclosed
database warning. These overlapping reruns are not additional unique tests.
The earlier broad run was superseded when a source correction landed during
execution; its interrupted results do not count as acceptance. CI status belongs
to the exact PR head, and optional runtime skips are not passes.

A fresh stdio MCP connection in a separate evaluation pool exposed all five
parent tools and reported matching loaded/source hashes, compatible pool policy
and mutation permission at source revision `6d1fd16`. It then closed cleanly.
That probe did not replace any existing shared-pool parent connection.

Private evidence is under `../../output/fcc-upgrade-20261012/`, including
`environment-audit.json`, focused test logs, `full-suite.log`,
`review-proxy-lifecycle.json`, `proxy-process-regression.log`,
`live-workspace-verification.json` and `live-image-omni-probe.json`. None of these
local files is distributed by a clone. The upgrade does not change worker
instructions, tool schemas or JavaScript assets; it adds no initial worker
context. Existing parent MCP sessions and the Workbench service were not
silently switched to the candidate checkout.

## 2026-10-12 — failure review, shutdown durability and upstream compatibility

This follow-up starts from PR #17 commit `48defc5`. Independent agents reviewed
the Workbench implementation, installed runtime and current upstream sources.
The review found that ordinary failures could not leave Attention after being
inspected. A separate owner acknowledgment now records the first inspection
note without changing failure, error, output or acceptance. A deterministic
blocked-write regression also exposed early owner-lease release during shutdown;
shutdown now drains accepted mutation writes before another owner can open the
store.

The initial required-suite run exposed a separate coordinator contention bug:
concurrent exclusive occupancy probes could report each other as live execution.
The coordinator now uses shared read probes while real ownership remains
exclusive. The new overlap regression fails deterministically with the original
probe. Twenty continuation tests passed after this fix, including the existing
single-successor race test and checks that real exclusive owners and symlink
rejection are preserved. The runner's separate status probe was not changed.

The final required suite ran on frozen source: **1,033 tests in 339.196
seconds, with 1,002 passed and 31 optional checks skipped**. The skipped checks
are not live-provider acceptance. The initial run contained the reproduced
contention failure and 63 source-identity rejections after the fix changed code
already loaded by that process; that run is not counted as a passing baseline.
The clean final run had no failures or errors. A separate agent reviewed the
final code without finding a blocking regression.

Focused checks passed: eleven observation/durability tests, twenty-six existing
Workbench job tests, twenty-three HTTP tests and nine Chromium UI tests. The
HTTP check requires owner authentication and CSRF for acknowledgment. The UI
fixture covers explicit notes, inert hostile text, reload persistence, original
failure status, separate uncertainty handling and unchanged acceptance. Desktop
and 390-pixel mobile screenshots were inspected. These are controlled fixtures,
not live provider acceptance.

The initial `app.js` is 337,452 bytes (86,921 with gzip level 6), compared with
332,895 (85,436 compressed) at the PR #16 base: +4,557 raw and +1,485 compressed
bytes. All JavaScript files in the current served asset manifest total 348,619
raw / 91,517 compressed bytes: +5,978 / +1,937, about 1.74% raw. Stale hashed
chunks from earlier local builds are excluded because the server does not serve
them. No dependency, parent MCP tool or worker startup instruction was added.

A deliberately narrow live FCC document extraction used the existing installed
`66d2396` coordinator/runner, explicit `nemotron`, native `Read`, eight turns and
a 180-second limit. The first attempt failed before worker launch with `URLError`
while the dedicated proxy was stopped. The existing reviewed proxy was started;
its initial readiness wait expired, then its identity-bound status became
healthy without a duplicate process. A second read-only attempt completed in
48.285 seconds with three turns and calls to `Read` and `report_result`.

Independent inspection of the retained Read response found all three semantic
conclusions correct and the narrow-audit disclosure accurate. However, none of
the three reported quotations preserved exact source bytes: one used literal
backslash-n text, and two joined physical lines while citing incomplete ranges.
The latter require lines 40–42 and 16–18, not 42 and 16–17. The successful
self-report was **not independently accepted**. A second agent reproduced this
assessment from retained evidence. This native-Read probe is not acceptance of
receipt-based evidence contracts; it illustrates why exact citation work should
use [the evidence verification workflow](examples/evidence-verification/README.md).
No task effects or old evidence were replayed or rewritten.

The [12 October upstream review](UPSTREAM_REVIEW_2026_10_12.md) captures nine
actual Trending entries, fixed revisions, licenses and concrete latest-FCC
compatibility gaps. A second reviewer checked all 106 retained source hashes.
Latest FCC and context-mode were not installed. Private run logs, screenshots,
bundle measurements and the independent FCC assessment are retained under
`output/workbench-attention-20261012`; source evidence is under
`output/github-trending-20261012`. Publishing, CI and the running service remain
separate verification steps.

## 2026-10-11 — Workbench attention and host observations

This change starts from merged PR #16 (`092e35f`) in an isolated worktree.
Separate agents implemented the backend and UI, reviewed their integration and
checked the provider claim supplied alongside the task. No alternative model or
Habblaud plugin was installed. The installed checkout was not upgraded by these
development checks.

- The repository suite ran **1,026 tests: 995 passed and 31 skipped** in
  251.242 seconds. The new isolated import regression was then run separately
  and passed; the complete Workbench subset was rerun after the import repair.
  Optional skips are not live integration acceptance.
- All **214 Workbench fixture tests passed**, including eight new observation
  tests. Real local subprocesses exercised byte receipt on both streams,
  silence, cancellation, route cooldowns, workspace/slot blocking, restart,
  legacy unknowns, explicit acceptance and preservation of old review items.
- All **eight Chromium UI tests passed** against an isolated loopback fixture.
  They exercised the existing lazy result/artifact panels and the new global
  attention navigation, plan-child deduplication, pagination, inert hostile
  titles, keyboard focus, quiet-time refresh and detail observations for an old
  job absent from summaries. Desktop and 390-pixel mobile screenshots were
  inspected. These are fixture checks, not live provider acceptance.
- Standalone Workbench artifact tests exposed a pre-existing import failure
  masked by test collection order. Package and CLI sibling imports now both
  work. A fresh-process regression runs each layout with `-E -S`, publishes and
  reads reports, checks pinned contracts and confirms missing evidence remains
  rejected without modifying `sys.path`. The isolated import check and the
  existing report/evidence suites passed separately.
- `npm run check`, `npm run build`, changed-document links/fences and
  `git diff --check` passed. No dependency or worker startup context changed.

Measured with the same esbuild installation and gzip level 6, the initial
`app.js` grew from 332,895 to 337,423 bytes (+4,528); compressed sizes were
85,436 and 86,907 bytes (+1,471). All JavaScript assets combined grew from
342,641 to 347,390 bytes (+4,749, approximately 1.39%), or from 89,580 to
91,118 compressed bytes (+1,538). The result viewer remains a lazy chunk.

Private logs, screenshots and build measurements are under the local
`output/workbench-attention-20261011` evidence directory, outside the repository.
Source publication, remote CI, merge and service deployment remain distinct
events; a running Workbench must be upgraded using its service procedure.

## 2026-10-11 — pinned evidence task requirements

This follow-up starts from merged PR #15 (`8c622e1`) in a separate development
checkout. Three agent workstreams implemented and independently reviewed
receipt predicates, coordinator/process boundaries, and English documentation.
The installed checkout remained at `66d2396`; source publication does not imply
an upgraded proxy or reconnected parent MCP client.

The host can now pin opt-in requirements for a complete physical-line citation,
full `evidence_read` coverage, or a full-snapshot exact literal search. The
runner and coordinator repeat receipt-based verification and compare the pinned
contract identity. Successful predicates cannot override child/runner failure,
missing or invalid reports, or cancelled execution. A truthful substring fails
a whole-line requirement. Free-form narrative and independent acceptance remain
explicitly unverified.

Six direct-runner evidence trials used unchanged synthetic inputs and explicit
`north`/`nemotron` free routes, with 180-second timeouts, 12-turn limits, and no
automatic fallback. The initial four trials selected index/search for a
490,005-byte, 10,000-line log and index/read for a 56-byte tariff fixture. Both
log trials found the full ERROR line at physical line 8888 and counted three
`packet=4819` occurrences. The initial North tariff run exhausted its turn limit
while attempting invalid reports and remained `failed`/`unverified`; the
Nemotron tariff run completed successfully.

A subsequent two-run tariff cohort added the search tool and explicitly asked
for the returned `containing_line` range before reporting. Both routes completed
with passing contracts. This is a changed task/tool selection, not an identical
retry or a controlled model comparison. All six attempts are retained; five
passed the configured predicates and one failed. A successful final correction
must not be mistaken for an error-free run. See the documented
[read-and-cite recipe](EVIDENCE_TASK_CONTRACTS.md#what-can-be-required).

Independent byte/line/count inspection confirmed five of six requested answers,
with four error-free runs. There were eight report attempts and three rejected
submissions. The North log run corrected duplicate source claims without more
task calls. The failed North tariff run made eight additional read calls after
its first reporting attempt, contrary to the reporting-only correction rule;
that instruction is not a hard tool-call counter. Its final task remained
unverified. All six original input hashes were unchanged. These small, changed
cohorts are functional observations, not a general success-rate estimate.

A separate live trial used the old installed coordinator with only
native Read to review three documentation files. It returned no structured
report, attributed one heading to the wrong file, and incorrectly called the
retained narrative-verification limitation a contradiction. That trial was
rejected; it did not supply implementation or documentation authority.

One further North run exercised the new coordinator over real stdio MCP in an
isolated one-slot pool. The host submitted the assisted tariff task twice with
identical arguments and the same idempotency key: both responses identified one
job/run, with the second marked deduplicated. The job completed with a passing
contract, one report and no tool errors. Independent inspection confirmed all
56 input bytes read, the complete billing line at `[17,32)` on physical line 2,
the correct values, and one persisted job/worker launch. This is a separate
one-run transport smoke, not part of the six-run comparison. Across this work
there were eight live trials: seven evidence tasks and the rejected documentation
trial. No native OpenCode/agy client session or production reconnection is implied
by the stdio protocol test.

The required offline suite ran **1,018 tests in 285.525 seconds**: **987 passed**,
**31 were explicitly skipped**, and there were no failures. Skips covered 14
installed-CLI checks, 13 optional native-presentation/chart dependency checks,
three real LibreOffice cases and one optional Serena language-server case. Supplementary
runs then passed all **14 installed-Claude CLI checks**, all **13 native
presentation tests** and all **eight chart-workbook boundary tests** using the
available artifact runtime. The latter two runs cover the 13 skipped dependency
cases plus eight already-exercised validation cases; they are not 21 new tests.
LibreOffice and the optional Serena language-server case remained untested
locally; CI configures LibreOffice separately. Markdown examples, links and whitespace checks
also passed. These checks do not require a live provider.

The two-requirement contracts add 830 UTF-8 bytes (log) and 794 bytes (tariff) to
the assembled worker instructions, with no change to ordinary no-contract
worker context. The parent tool-definition array remains five tools and grows
from 4,118 to 5,718 bytes when serialized with `json.dumps` default separators.
These measurements exclude protocol wrappers and are not token counts or a
promise of provider window capacity. No JavaScript or package dependency was
added.

Private evidence, all attempts, source oracles, and independent assessments are
retained under `../../output/fcc-evidence-task-contracts-20261011/`; this path is
local evidence, not a file shipped by cloning the repository. Original run
directories and bound receipts are preserved. Older PR #15 archive copies were
not rebound to new paths or presented as fresh replays.

## 2026-10-10 — mechanically checked evidence reports

This follow-up starts from `bceb18d` on PR #15. Three agent workstreams audited
receipt integrity, coordinator acceptance boundaries and independent live
results. Development and live workers used the separate evidence checkout;
the installed main checkout, proxy and connected coordinator were not upgraded.

New evidence-selected reports require structured source claims. The host
reconstructs admitted responses from retained snapshots, checks read coverage,
quotes and physical lines, and generates canonical facts. Finalization and
coordinator reconciliation repeat the check. False supplied quotations or line
numbers are rejected; range-only citations avoid retyping exact text. One
receipt replay produces inspection and checked claims from the same state.
Process failure remains failure even when a stored claim is valid.

Ten live trials were retained, with unchanged synthetic tasks and inputs,
explicit `north`/`nemotron` free routes, the three exact evidence tools,
180-second timeouts and eight-turn limits. There was no automatic fallback.
Independent assessment compared source hashes, actual UTF-8 bytes, physical
lines and interval unions directly with transcripts, rather than using the
new verifier to judge itself. All ten source/observation checks passed and
the inputs remained unchanged. This does not mean ten tasks passed.

- The initial required-quote cohort contained four North and two Nemotron
  runs. Four processes completed normally; five final structured claims were
  valid, including one whose process later exceeded the turn limit. Four
  tasks passed manual assessment when canonical host facts were included;
  only three worker reports were self-contained. Twelve reporting attempts
  included seven rejected submissions. Two runs were error-free task passes.
- The final optional-quote cohort repeated all four cases with North. All
  four processes completed and all four structured claim sets were true.
  Three tasks passed manual content assessment. In the original lookup, the
  model selected the query's 20-byte span instead of supplying the requested
  complete ERROR-line range; this remained a task failure despite a truthful
  citation. Nine reporting attempts included five rejections, and only two
  tasks passed without a tool error. The small-file case exceeded the prompted
  two-correction instruction; the hard limit remains max-turns/timeout.

Across both cohorts: nine final claim sets were mechanically verified, eight
processes completed, seven tasks passed manual assessment with host facts, six
raw reports were self-contained, and four tasks passed without errors. These
small functional cohorts changed schema/instructions and are not a model
ranking or proof of unrestricted autonomous acceptance. `narrative_verified`
and `independently_accepted` remain false in every machine result. The checking
mechanism proves bounded reference facts, not relevance, requested-task
coverage or exhaustive diagnosis.

Initial run IDs: `20261011T004706Z-0bc33f34`,
`20261011T004707Z-72a25fd4`, `20261011T004739Z-04a639d2`,
`20261011T004801Z-617a466d`, `20261011T004831Z-8e775be6`,
`20261011T004832Z-d8f2ae2d`. Final-cohort IDs:
`20261011T005210Z-b23be201`, `20261011T005210Z-4eead8d7`,
`20261011T005210Z-edbe70c9`, `20261011T005210Z-5c97a649`.
UTC IDs fall on October 10 in America/Los_Angeles. The
[generator](examples/evidence-coverage/generate.py) and
[verification walkthrough](examples/evidence-verification/README.md) reproduce
the task shapes; private run files and all-attempt assessments are archived
locally, not committed or rewritten.

Compared with `bceb18d`, the generic compact report schema remains 950 UTF-8
bytes. The selected evidence schema is 1,924 bytes; its capability instructions
grow from 1,516 to 1,773 bytes. The shared contract remains 3,020 bytes and the
parent catalog remains five tools. These are byte measurements, not token
counts. No JavaScript or runtime dependencies were added. Installed-Claude
loopback checks verify both the selected schema and instructions on initial
and continuation requests.

Two initial-cohort workers performed additional read/search calls after a
rejected report instead of limiting recovery to report arguments. Those
instruction violations remain in the audit; no mutation tool was available.

The full local suite passed **964 tests in 240.818 seconds**, with 14 explicit
optional-runtime skips. The installed Claude CLI checks passed in that run. The first
full pass had seven assertion failures because stronger coordinator validation
rejected malformed/inconsistent evidence before the old expected error path;
the three message assertions were corrected without weakening any rejection.
Skipped integrations are not counted as live acceptance.

A final hardening change caps the combined canonical inspection and claims at
256 KiB, including quotations expanded from range-only references and the final
verification flags. All 78 focused evidence tests passed after that change.
An independent boundary test caught a flag appended after the first cap check;
the complete inspection is now bounded before return. Rechecking all ten original
retained runs with the final verifier reproduced their stored verification
objects exactly; this is a compatibility recheck, not ten additional live
trials or new independent acceptance. Archived run copies were compared
byte-for-byte with the originals.

The subsequent 966-test full run exposed one concurrent-publication race:
a duplicate report could be rejected as `INVALID_RECORD` while the winner
briefly held its publication link and temporary link. The duplicate check now
tests no-follow path presence without reading that in-progress record; exclusive
publication and strict validation when reading records are unchanged. A
deterministic regression holds that exact link window open.

The final local suite completed **968 tests in 240.400 seconds: 954 passed,
14 optional-runtime checks skipped, zero failures**. This run includes both
final boundary regressions and the installed Claude CLI checks. The complete
Linux suite and Workbench build also run in CI on the pushed revision; consult
the current PR check rather than an earlier green head.

A subsequent resource check reproduced one duplicate Python module-search
path per adapter reload. The import path is now inserted only when absent;
a ten-verification regression checks that it stays bounded. All 79 evidence
tests passed with this small follow-up, which did not change claim semantics.
The 968-test local result above precedes this follow-up; CI on the pushed head
includes the additional regression.

## 2026-10-10 — evidence coverage and report follow-up

This follow-up is based on `7139fd6`, after PR #14 merged. Three independent
agent workstreams reviewed evidence semantics, report validation and live
acceptance. The main installed checkout/proxy/coordinator was not upgraded.
Candidate workers used a separate development checkout and the existing proxy;
all live tasks used synthetic files, exact evidence-only tool allowlists,
explicit free model routes, 180-second timeouts and eight-turn limits.

The evidence adapter now distinguishes query scanning, a page reaching EOF,
read-page coverage and all returned source text. Coverage unions count overlap
once, stay scoped to one source ID and evidence-server process, and advance only
after payload and MCP wire admission. Review and diagnosis remain unestablished.
The 34 focused evidence tests passed. Independent checks also compared 320
per-operation coverage results against byte-set unions and exercised a real
64 KiB wire rejection; a separate 1,000-case interval-union check passed.

Report validation stays strict and single-assignment. Optional `next_action`
now explains omission; required arrays explain `[]`, and missing-field errors
name only known schema fields without echoing arbitrary input. All 41 targeted
report-related tests passed. A new installed-Claude loopback test verifies the
exact selected evidence instructions on initial and continuation requests in
both bare and standard modes. Offline FCC conversion also preserved both saved
prompt forms. These reconstruct the local delivery path; historical outbound
provider bodies were not retained, so upstream receipt is not retrospectively
proven.

The shared contract remains 3,020 UTF-8 bytes and workspace/Read instructions
remain 4,546. Selected evidence instructions changed from 887 to 1,516 bytes.
Compact evidence tool metadata grew by 124 bytes and reporting metadata by 323
bytes; the reporting increase applies to every worker. The five-tool parent
catalog is unchanged at 4,118 bytes using the earlier JSON measurement format.
These are serialized byte measurements, not token usage or a context-saving
benchmark. No dependency or frontend JavaScript changes are included.



Nine live trials were retained across the instruction refinements, not selected
from an unreported set. All nine tool traces passed independent byte/text and
coverage-union comparison against the generated source files; inputs remained
unchanged. However, all nine workers reported succeeded while only **three of
nine** met the substantive task acceptance checks:

- North: **one of six** passed, the 123-byte full-read control. Four long-log
  trials still confused a printed record ID with a physical line number; two
  also omitted the requested completeness answer. The no-hit trial falsely
  said the complete log was read despite zero returned source bytes. The first
  long-log trial needed one report correction for omitted required arrays.
- Nemotron: **two of three** passed, the original lookup and the variant with a
  different error outside the target excerpt. Both supplied correct citations
  and explicitly said the complete log was not read. The no-hit trial returned
  the correct zero count but omitted the requested reading-completeness answer
  after reading only 16,384 of 459,008 bytes. It is a failed acceptance trial.
- All three Nemotron reports omitted the instructed byte-count template; its
  two substantive task passes are not claims of exact-format compliance.
  The model routes and task mix differ, and instruction wording changed during
  the North trials. These small functional trials are not a comparative model
  benchmark or proof of general reliability. Defaults and fallback policy remain
  unchanged.

Run IDs in order: `20261011T000059Z-062feb31`,
`20261011T000120Z-7734f9f6`, `20261011T000152Z-44f4e3b3`,
`20261011T000153Z-b6fc1ffa`, `20261011T000231Z-198f4835`,
`20261011T000232Z-2ae61c6c`, `20261011T000315Z-3fb54c07`,
`20261011T000336Z-0a50bd7c`, and `20261011T000337Z-11a15d39`.
These are UTC run IDs from October 10 in the local America/Los_Angeles timezone.
The original fixture/task was reused byte-for-byte; generated variants and the
independent oracle are documented in the [coverage examples](examples/evidence-coverage/README.md).

The fix makes retrieval coverage mechanically observable and report validation
errors actionable. It does not make arbitrary model prose trustworthy or enable
unconditional autonomous acceptance. Hosts should evaluate the tool coverage
and cited source directly; the generic report schema still does not validate
natural-language completeness claims. Original runs remain self-reports with
`independently_accepted:false`, including the separately inspected task passes.


The stable local full-suite run completed **917 tests in 235.246 seconds** with
14 optional-runtime skips and one failure: a continuation test still expected
the old generic schema-error wording. Its assertion was updated for the new
missing-field error; all **18 continuation tests** then passed. The installed
CLI checks, including the new prompt-transport case, passed in that full run.
An earlier mid-edit run was invalidated by 101 intended source-drift guard
errors plus an already updated instruction-text assertion; it is not acceptance
for the final source. The pushed head also runs the complete
[CI workflow](../.github/workflows/tests.yml); consult its current check result.
Documentation links, anchors, JSON examples, shell syntax and generator syntax
were checked independently. Skipped Office/Serena integrations are not new
live acceptance claims.

Private source, run transcripts, mechanical checks and independent all-attempt
acceptance results are retained with this development run and its local archive;
none are added to Git. The [repeatable generator](examples/evidence-coverage/generate.py)
contains only synthetic inputs.

## 2026-10-10 — retained evidence and native delivery

Development used an isolated worktree from `66d2396`. It did not update the
primary installation, running proxy, Workbench or existing parent MCP sessions.
Three agents implemented and cross-reviewed the backends and integration;
operator documentation remains outside the default worker context.

The parent MCP catalog remains **five tools and 4,118 serialized JSON bytes**,
identical to the base revision. Shared `CLAUDE.md` remains **3,020 bytes** and a
workspace/Read worker's assembled static instructions remain **4,546 bytes**.
The selected evidence instruction file is 887 bytes; the new optional
specification-conformance skill is 1,029 bytes. These are UTF-8 byte measurements,
not token counts or complete provider request sizes. No dependency or frontend
JavaScript source/build input changes are included.

An isolated setup fixture generated all 12 profile configurations. Candidate
`doctor --profile evidence --model north` reported the selected backend ready,
with exactly three evidence tools, no native task tools, no image requirement
and no desktop lock. This is candidate readiness, not a parent-client reconnect.

Independent visual review covered all four diagram layouts and a five-slide
native PowerPoint fixture converted through the guarded LibreOffice path.
The fixture contains native column/line charts, a table, text columns and notes;
its tariff inputs and day-17 billing-cycle text are examples, not a current
utility-plan import or bill calculation. Chart caches, literal embedded workbook
cells and native shape types were checked separately from visual layout.

Cross-review fixed a trailing-newline slide overflow, exact-character-boundary
inspection falsely reporting complete output, incomplete imported chart-value
previews, stale full-profile test configuration and diagnostics probing a host
interpreter instead of the configured MCP executable. Embedded chart-workbook
checks reject unexpected parts, duplicate relationship IDs, hidden out-of-range
cells, formulas, names and external content.

Three live North attempts used the same synthetic 459,021-byte, 9,000-line log,
with one known protocol error near its end. The first two found the correct
packet and source hash but confused the query-match range with the full error
line; one also changed a printed identifier. Those are failed citation
acceptance attempts, despite their successful process/self-report status.
The evidence API was then extended to provide separately labelled, bounded
whole-line citations. The third attempt returned the exact original line, packet,
source hash and full line range `[453288, 453360)`. Independent byte comparison
confirmed them. However, its report still blurred complete search coverage with
reading the entire file, and it required corrections to optional report arguments.
This is a citation improvement, not a full task-acceptance pass. Retained runs and all attempts remain outside Git; later
results do not overwrite earlier evidence. Model quality and universal context
savings are not established by this fixture.

The bundled Office runtime passed **50 targeted tests** without skips, including
actual guarded conversion and PDF rendering. The installed Claude CLI passed
**11 loopback catalog tests**; these make no live model request. The first
standalone catalog invocation omitted the repository library path and failed
one import; rerunning with the correct path passed. An initial full-suite run
used a cached, stale full-profile fixture and failed six runner cases; these
were fixed and independently passed all 66 runner tests before the final suite.

The final required suite completed **905 tests in 264.497 seconds**, with no
failures/errors and 14 explicit optional-runtime skips. Direct native Office
checks skipped in the FCC interpreter are covered by the separate 50-test
bundled-runtime run above. Unavailable optional backends are not new acceptance
claims. Documentation verification covered 17 changed/new guides: 319 local
links, 47 anchors, 31 JSON examples and 82 shell blocks. Pure validators also
accepted two PPTX examples, five diagrams and eight recipe submissions.


## 2026-10-09 — installed rollout and complete-build diagnostics

The primary installation was fast-forwarded from `1f04c2a` to merged revision
`08f2610`. Before changing source, process and lease checks found no parent MCP
servers, coordinator workers, active CLI parents or queued/active jobs. Codex's
entry was already disabled. The owned proxy and Workbench service were stopped
through their lifecycle helpers, and private host-state/source/Git backups were
made. The running Workbench VM disk was deliberately excluded from the backup
and left unchanged; this was not a VM snapshot.

The Workbench service and managed Mac app previously pointed to the separate
`claude-harness-workbench` checkout at `b900b19`. They were deliberately moved
to the primary installation using the same state directory, interpreter, PATH
and configuration. Only the service working directory changed. The old checkout,
running VM and retained tmux shell were preserved. UI check/build and all four
Chromium result-panel fixtures passed. No runtime dependency was added.

Authenticated HTTP checks on the installed service verified all six built
HTML/JS/CSS files against their disk SHA-256, all three read-only operations,
schema discovery and a retained structured report. Its GET result matched the
registry POST result. Anonymous access failed, and the temporary session cookie
was rejected after logout. This retained job had no eligible artifacts, so this
live check did not exercise artifact-byte delivery; the prior fixtures cover it.
Snapshot comparison preserved all 11 Workbench jobs, two plans, 49 historical
coordinator jobs, their pool policy, and all 1,156 historical run files. The
historical uncertain job was neither replayed nor relabelled.

The restarted proxy passed the FCC compatibility checks; both installed
tokenizer diagnostics were ready and the selected workspace/Read profile was
ready. One fresh standalone stdio MCP connection exposed the five tools and
new operation schemas, returned matching loaded/current source hashes and
revision `08f2610`, and reported compatibility epoch `1` with all three runtime
readiness booleans true. The pool's recorded runner interpreter was preserved.
This proves the installed server path, **not a reconnect of the disabled Codex
chat or untested Claude/agy/OpenCode sessions**.

One live North read attempt used the synthetic three-row fixture. The worker
read the correct file once, returned three rows and a total of 81, and preserved
the input. Its first reporting call supplied an object-valued summary and was
rejected with `INVALID_REPORT`; its second call corrected the summary to a
string and produced a valid successful report. No task action was repeated.
Independent inspection therefore verified the arithmetic and final report,
but the walkthrough's stricter single-report/no-tool-error checks **failed**.
This attempt is retained as a correction-path observation, not an error-free
acceptance pass or a general model-quality claim.

A follow-up fixes `workbench doctor` so an incomplete split build cannot report
ready: the bounded manifest, mandatory result assets and every listed output
must exist as nonempty regular files. Fifteen focused owner-operation tests
passed, including missing shared/deferred chunks, malformed manifests, symlinks,
FIFOs, empty files and read-only behavior. No worker instructions, tool catalogs
or JavaScript source changed in this follow-up. The installation and post-upgrade
guides now require per-client runtime identity checks and document deliberate
service/app relocation with retained state.

The follow-up's full local fixture suite completed **836 tests in 211.845
seconds**, with zero failures/errors and 14 explicit optional-runtime skips.
The separate four Chromium result-panel tests passed against the installed UI
build. Skipped integrations are not new live acceptance evidence. Documentation
validation checked 59 local links/anchors, balanced fences, 47 Bash blocks and
seven JSON examples; an independent review found no remaining mismatch in the
changed implementation or upgrade instructions.

Private backups, process/runtime checks, per-attempt evidence and HTTP results
are retained outside the repository under the host's `harness-upgrades` state
directory; credentials and historical task contents are not published here.

## 2026-10-09 — runtime identity, operation contracts and result panels

This change was developed over `1f04c2a` in the separate
`codex/runtime-operations` worktree. It adds no PhreshOS dependency and does not
deploy source into the running primary installation. Source publication and a
real client reconnect remain separate acceptance steps.

- The parent MCP catalog remains five tools, measured at 4,118 serialized JSON
  bytes versus 4,028 before this change. The shared worker `CLAUDE.md` remains
  exactly 3,020 bytes. Full operation schemas are discovered on demand.
- The focused combined runtime/coordinator/report/continuation/artifact run
  passed 64 tests. Additional contract/MCP tests cover strict input/output
  schemas, side-effect-free discovery, saved pool policy, nested-worker refusal,
  actual CLI/MCP parity and output preservation. A second review caught raw NUL
  and worst-case JSON-escaping regressions; both are fixed and have tests.
- The browser suite passed all four Chromium fixtures: lazy module/style loads,
  report and raster/text rendering, inert HTML/SVG, downloads, raw output,
  changed selection, expired/new sessions and cancel/accept/resolve actions.
  Desktop and 390px screenshots were inspected. The browser fixture mocks HTTP;
  separate real aiohttp tests exercise authenticated, content-bound artifact bytes
  and the shared operation registry. Neither fixture uses a live model or a
  personal browser profile.
- Initial JavaScript, including the shared chunk, is 333,439 raw / 85,773 gzip
  bytes, down from 335,773 / 86,083. All initial assets shrink by 263 gzip bytes;
  the entire UI including deferred assets grows by 4,599 gzip bytes. These are
  build measurements, not estimated network transfer savings.
- Optional-runtime validation initially used a nonexistent LibreOffice path
  and omitted the Serena environment's `bin` from its language-server PATH.
  Both actual office tests then passed using the bundled `soffice`; the real
  Python/Go/TypeScript definition/reference fixture passed with the corrected
  PATH. These were test-environment corrections, not harness source fixes.

For the complete local suite, use the reviewed installed runtimes and include
the Python language server as well as Go and TypeScript. This Mac's reproducible
command, from the development checkout, is:

```bash
HARNESS_ARTIFACT_PYTHON="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3" \
HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude \
HARNESS_TEST_SOFFICE="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override/soffice" \
HARNESS_TEST_HEADLESS=1 PLAYWRIGHT_BROWSERS_PATH="$PWD/.vendor/playwright" \
HARNESS_TEST_SERENA=1 SERENA_EXECUTABLE="$PWD/.vendor/serena-env/bin/serena" \
SERENA_LANGUAGE_PATH="$PWD/.vendor/serena-env/bin:$PWD/.vendor/semantic-node/node_modules/.bin:$PWD/.vendor/semantic-bin" \
bash scripts/test.sh -v
```

Paths are host-specific; install the reviewed dependencies before using them.
Linux CI also builds the UI and runs its four browser fixtures. An unguarded
legacy coordinator cannot be retroactively fenced by a merged source change;
follow [runtime upgrade verification](OPERATIONS_AND_RUNTIME.md#runtime-compatibility-and-safe-upgrades)
before claiming that an existing parent session runs this implementation.

## 2026-10-09 — scoped capability and delivery expansion

Development started from `40b7946` in an isolated feature worktree. The running
installation and its historical evidence were left intact during development.

- The parent MCP catalog still has five tools, now 4,028 serialized JSON bytes
  versus 3,756 before the change. The shared `CLAUDE.md` remains 3,020 bytes.
  Selected skills are additional user context only when requested; the runner
  filters MCP servers by the exact tools. These byte counts are not token counts.
- Installed-Claude loopback tests verify real native tool catalogs, isolation
  of omitted tools and empty native catalogs used by reporting-only recovery.
  They make no public-model request. Runner/coordinator tests cover pinned skill
  versions, idempotent retries, exact modality decisions and absent unsolicited
  skill metadata.
- Nine real Serena queries exercised outline, definition and caller references
  for known Python, Go and TypeScript fixtures. The maintained opt-in live test
  independently checks fixture content, one snapshot hash and source immutability.
  Backends: pinned Serena revision documented in SEMANTIC.md, Jedi Language
  Server 0.46.0, gopls 0.21.1, TypeScript 5.9.3 and its language server 5.1.3.
  This is functional acceptance of a small fixture, not a performance claim for
  arbitrary monorepos or complete dependency-aware semantic coverage.
- Nine headless Node tests passed without skips, including real isolated
  Chromium fixtures for iframe actions, upload, dialogs, stale observations,
  pagination, redirect/origin guards, cancellation and session independence.
  Playwright 1.62.1 and its matching Chromium shell were installed in ignored
  local runtime directories. No personal browser profile was used.
- Eight Office tests passed with the bundled LibreOffice executable, including
  real DOCX/PPTX to PDF conversion, PNG rendering and a recalculated XLSX sum
  independently read back as 5. Tests also reject active/external content,
  including split Word fields, and check paged sheet evidence. A separate
  one-page DOCX conversion and a three-node HTML/SVG diagram were visually
  inspected: content was legible and uncut. The diagram contains no JavaScript.
- Cross-review reproduced and fixed Git fsmonitor execution during semantic
  inventory, wildcard filename contamination of review diffs, inherited diff
  inter-hunk context, impossible fact-contract sizes, and recovery consistency
  checks. These are covered by deterministic regressions.

The final Mac suite on implementation `9de135b` passed **798 tests in 273.796
seconds, with no skips**, with installed-Claude, real headless Chromium,
LibreOffice and Serena fixtures enabled. The earlier complete run passed 791
tests; subsequent question-binding and diagnostic regressions added seven.
The initial development run's two outdated readiness fixtures were corrected,
and its failures remain retained rather than relabelled as passes. Workbench
UI check/build and documentation path/JSON checks also passed; one preexisting
Workbench example is intentionally a JSON property fragment.

The first Linux run exercised 798 tests with twelve explicit optional skips
(installed Claude and Serena). Its single failure was a PDF text extraction
assertion: font layout inserted a space inside the control marker. The fixture
now compares all marker characters after whitespace normalization, retaining
the content check. All eight Office tests passed again locally after that
test-only correction. The final Linux PR run passed **798 tests in 207.258
seconds, with twelve explicit optional skips**. See the
[successful fixture job](https://github.com/4alvit/claude-harness/actions/runs/37927824358/job/113811351180)
and [merged PR #10](https://github.com/4alvit/claude-harness/pull/10).

Private per-attempt logs and generated files remain under `.state`/`.runs` and
are not distributed with the repository. No Workbench frontend source or bundle
input changed in this expansion.

### Frozen delivery pilot

All **72 version-2 attempts** finished: twelve read/report cases, three repeats
on each of two explicit free routes, with 60 seconds and six turns per run.
Both routes completed all 36 processes, delivered all 36 reports and left all
36 source fixtures unchanged. The stricter factual/report contract passed for
**North 21/36** and **Nemotron 23/36**. A delivered report is therefore clearly
not a reliable acceptance signal by itself.
Of the 72 reports, 71 were recorded through MCP and one North report used the
existing `legacy_final_json` compatibility path. Thus 72 reports does not mean
72 successful reporting-tool calls. Independent recomputation from original
run reports, source files and task hashes confirmed every published count.

North's median wall time was 13.284 seconds and Nemotron's 16.803 seconds. The
two model streams ran concurrently; within each stream cases ran sequentially.
Offline fixtures and the separately identified recovery probes overlapped, so
these times are observed local pilot timings, not isolated performance claims.
Task text was 1,001–1,055 UTF-8 bytes, excluding the runner's instructions and
tool schemas; it is not a measurement of full context or model tokens.

Failures included invalid fact shapes, exact-citation mismatches and wrong
values. These categories overlap. There were no host repairs, alternate routes
or recovery dispatches inside the baseline. Every attempted run is counted;
the earlier prompt-v1 cohort and both development recovery probes remain
separate. The [machine-readable result summary](../evals/delivery/results/2026-10-09-v2.json)
contains per-case counts, source fingerprints and failure counts. This small
corpus measures read/report delivery, not general coding ability or parity
with a coordinating agent. It supports keeping deterministic checks and
independent acceptance in the delegation path, not unattended acceptance or a
general model ranking.

### Prompt revisions and separate recovery probes

The initial unversioned pilot stopped after 26 attempts, including one
interrupted attempt per route. Counting those interruptions, North passed 3/13
and Nemotron 9/13. These are diagnostic counts, not a completed comparison:
the prompt ambiguously requested JSON where the reporting tool requires a
string, and did not explicitly define quote-kind values. Some correct source
quotes also failed the contract by including an adjacent sentence; that is an
exact-extent mismatch, not necessarily a fabricated citation. All original
attempts remain under `.state/delivery-evaluations/`. Version 2 clarifies these
rules without changing the corpus or assertions, records evaluator/validator/
prompt hashes, and uses a separate `.state/delivery-evaluations-v2/` directory.
The two cohorts must not be pooled.

Two separate Nemotron recovery probes used frozen evidence from failed North
run `20261009T114802Z-ab3082eb`. The first, schema-2 run
`20261009T115209Z-09bacf99`, completed but failed fact validation: its report
included an extra `kind` field and more text than the expected quote. Review
then identified an information-loss bug: source IDs and kinds do not specify
which fact an opaque claim ID requests from a multi-fact excerpt.

New schema-3 snapshots therefore require explicit, bounded questions for every
claim. Fourteen recovery tests passed, including question identity/bounds,
tampering, original-source immutability, no redispatch and byte-identical
rendering of older schema-2 snapshots. A second probe, run
`20261009T115406Z-51a6f008`, recovered the exact sentence and value
`Skills never grant additional tools.` in 19.1 seconds and three turns. Its
first reporting call was rejected for empty evidence; its second was accepted.
There was one model-run dispatch, no host retry and no fallback.

Both probes exposed only `mcp__reporting__report_result` in the actual Claude
CLI, used no native tools or skills, left their private workspaces empty and
preserved all three original status/result/transcript hashes. The final probe
passed its fact contract while retaining `delivery_contract_passed:false` and
`independently_accepted:false`, because the original process had failed. The
wrapper's exit 2 is expected in that case. This demonstrates bounded factual
report recovery, not repair or acceptance of the original task. Both development
probes are retained and excluded from the 72-attempt baseline. Independent checks
are recorded privately in `.state/delivery-recovery-v2-verification.json` and
`.state/delivery-recovery-schema3-verification.json`.


### Installed upgrade and live recipe acceptance

The maintained installation was fast-forwarded from `97c686a` to the verified
PR #10 merge commit `8b0b88d`. Setup regenerated its local MCP profiles, the
proxy was restarted, and the FCC client/vision compatibility checks and Read
profile diagnostics passed. Optional runtime paths were saved for Codex,
Claude CLI, agy and OpenCode. The existing interpreter, allowed root, shared
pool and concurrency policy were preserved. Local configuration and database
backups were retained outside Git.

The installed checkout also passed nine headless tests without skips (including
three real Chromium fixture/cancellation cases), eight Office tests including
DOCX/PPTX to PDF/PNG and XLSX recalculation, ten semantic scope tests, and nine
actual Serena queries across Python, Go and TypeScript. These used the saved
client runtime paths and the installed headless dependency directory, not a
fallback to the development worktree. The private combined log is
`.state/post-upgrade-optional-tests.log`.

A fresh stdio connection to that installed shared pool discovered all five
parent tools, the new profiles, skills and recipes. It submitted one Nemotron
read task with `repository-diagnosis`, an explicitly reduced `Read` tool subset,
and the pinned `engineering-diagnosis` skill. Run
`20261009T121323Z-d54d141d` returned the correct row count (3), displayed total
(80), computed total (81) and discrepancy (1). Independent inspection verified
one Read call, one reporting call, no tool errors, the unchanged source hash,
the pinned skill metadata and the final completed job. There was one model
attempt and no replay. The coordinator correctly retains
`independently_accepted:false`; this host inspection does not silently publish
an acceptance-memory receipt.

This also exposed an upgrade-order mistake: old parent MCP processes were
still connected to the same pool. The job briefly became `uncertain` before
its current supervisor recorded completion. Checking the retained evidence
with old `97c686a` validation reproduces a task-text mismatch: that version
expects 692 characters, while the new recipe adds a 160-character acceptance
floor. Current validation accepts the actual 852-character task. The events do
not identify the writer PID, so no individual old process is attributed. Both
the transient event and the final result are preserved. This is why the
[upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation) requires
all parent connections to stop before changing source; creating one fresh
connection does not remove old background reconcilers.

The current desktop chat's original MCP connection was still stale at this
checkpoint. A fresh stdio acceptance run does not prove that chat reconnected.
Its existing server entry still needs to be switched off and on, along with
other clients sharing the pool. Computer-use access to the Codex app was
blocked, so automatic UI reconnection was not performed. Private evidence is
retained in `.state/scoped-mcp-acceptance.json` (the initial observation),
`.state/scoped-mcp-acceptance-verification.json` (final independent checks),
and the unchanged job/run directories.


## 2026-10-08: access management, Mac launcher and startup recovery

Workbench UI/API v0.4 was loaded in the maintained local installation at
`~/victron/claude-harness-workbench`. The original owner token, remembered
browser cookie, CSRF value and expiration were preserved through migration.
The existing in-app browser reloaded without a token prompt, reattached its
retained tmux terminal, and still showed the running Lima VM. The read-only
`doctor --json` report confirmed a healthy service and matching state-owner PID.
Production remains loopback-only; no client trust store or LAN setting changed.

The installed `~/Applications/Harness Workbench.app` opened a connected Chrome
tab. Launching while the service was running preserved its PID. After stopping
the service, opening the app started it again; the original in-app browser still
connected without signing in again. The launcher is a short-lived process with
no native window, so native AX inspection timed out after launch; the resulting
browser, health endpoint and new service PID independently confirmed success.

A disposable HTTP fixture with fake jobs, terminals, plans and environments
exercised the real Access UI. Individual and bulk revocation returned 401 for
the revoked cookies while preserving the current browser. Current logout
returned to the login screen and removed its persisted session. Cancel/Escape,
restart persistence, loading/error/empty states, keyboard focus and the mobile
sidebar passed. No horizontal overflow was found at 1280×900, 390×844 or 320×690.
Its configured-LAN display used synthetic metadata; it was not a physical-device
TLS test. The fixture was stopped and its temporary tab closed.

Focused checks passed: 43 authentication/server/WebSocket tests with resource
warnings treated as errors, 25 network/certificate tests, and 12 owner-lock,
diagnostic and launcher tests. These include no-dispatch startup failures for
occupied local or LAN ports, actual HTTP/HTTPS listener shutdown, atomic session
write failures, CA-preserving renewal and partial-setup recovery. The launcher
fixtures also cover quoted paths, malformed plists and a private fallback error
report. UI syntax/build and documentation link, fence and example checks passed.
No live model inference or provider quota request was needed.

On implementation commit `dcaf4e1`, Linux CI completed **725 tests in 176.803
seconds, with 10 explicit skips** for unavailable optional integrations such as
the installed proprietary Claude CLI. All 192 Workbench tests also passed in
the initial full Mac run. That Mac run completed 725 tests in 548.997 seconds
with four failures in existing coordinator/desktop fixtures: a heartbeat wait,
a two-round workflow wait, and two native-proxy exit waits. System load was high;
all four passed together on retry in 25.857 seconds, and the two desktop cases
passed 11 isolated runs. No policy or timeout was changed to hide these failures.
The original failures remain in `full.log`; reruns and their outcomes are kept
in `failed-retry.log` and `full-final.log`. CI is fixture evidence, not proof of
provider quota, physical mobile-device trust or unattended real-agent success.

Private evidence is under `.state/access-center-review/`: `qa-report.json`,
`production-upgrade.json`, `production-doctor.json`, `production-access.png`
and desktop/mobile fixture screenshots. Session backups and fixture credentials
remain private and are excluded from source control.

## 2026-10-08: remembered browser access and optional LAN HTTPS

The Workbench service in `~/victron/claude-harness-workbench` was upgraded to
UI/API version `0.3`. The owner token was preserved. The existing in-app browser
connected through a single-use URL produced by the CLI's local exchange; the
URL fragment disappeared after login. After stopping and starting the actual
launchd service again, reloading that same browser opened the workspace without
asking for a token. Its retained tmux terminal reconnected, and the existing
Lima VM remained running. No model inference was needed for these checks.

A separate disposable server exercised both real listeners: HTTP on loopback
and HTTPS on the Mac's private IPv4 address. The client verified the generated
CA and the server hostname without disabling certificate validation. Local and
LAN cookies survived a process restart; secure-cookie attributes, logout,
one-use ticket replay rejection, cross-transport ticket rejection and Origin
checks passed. SIGTERM stopped the fixture process cleanly. Private evidence:
`.state/access-review/runtime.json` and `runtime.log`.

The final full run passed **675 tests in 221.229 seconds, with no skips**, using
the installed Claude synthetic-provider checks and bundled artifact Python
(`.state/workbench-access-full.log`). All 142 Workbench tests passed separately
in 25.974 seconds. UI syntax/build, Markdown links/anchors/fences and whitespace
checks also passed.

The automated fixtures cover remembered versus temporary sessions, token
rotation, expired/tampered stores, bounded storage, CLI handoff, actual TLS,
subnet restrictions and continued WebSocket revocation. The terminal restart
fixture now reuses its original cookie instead of logging in a second time.

The production service remains loopback-only. LAN setup is implemented and
documented, but no client device was selected and no OS trust store was changed.
The HTTPS acceptance client was this Mac, not a second physical device. iPhone,
iPad and other-client certificate trust steps are documented, not claimed as
executed. Screenshot evidence of the connected production browser is private
at `.state/workbench-access-connected.png`.

## 2026-10-07: Workbench plans and dedicated Linux VMs

The follow-up implementation in [PR #7](https://github.com/4alvit/claude-harness/pull/7)
adds bounded plans and optional Lima environments. The local service uses
`~/victron/claude-harness-workbench`, with version `0.2` returned by its
authenticated state endpoint. Existing host projects, job history and the
retained tmux terminal were preserved during the upgrade.

The final source passed **660 tests in 188.592 seconds, with no skips**, using
the installed Claude 2.1.267 synthetic-provider checks, FCC Python and the
bundled artifact Python (`.state/workbench-v02-full-final.log`). The 127
Workbench tests also passed separately in 24.610 seconds. UI syntax/build and
documentation link/fence checks passed. An earlier full run hit the existing
five-second nonregular-instruction fixture deadline. Focused diagnostics and
the final full run passed without changing that timeout or production loader;
the intermittent earlier failure remains recorded, not treated as a fixed bug.

The real environment `env-4cdd4d27446e` was created with Lima 2.2.0 on this
Apple Silicon Mac, using Ubuntu 24.04, two CPUs, 2 GiB RAM and a 10 GiB disk.
Its private Lima namespace is separate from the owner's existing Lima/Colima
instances. Checks inside the guest confirmed absence of the host home and
forwarded SSH agent, `NoNewPrivileges` for queued jobs, and rejected sudo
escalation from those jobs. Interactive guest shells retain Lima's normal
administrative facilities; this is not containment against hostile same-user
cgroup manipulation or network access.

Real process and persistence checks passed:

- A guest shell received an interactive PTY and reported the requested 24×80
  terminal size.
- Cancelling a running job terminated its child even after that child created
  a separate session with `setsid`. A delayed effect did not appear.
- Cancellation before launch left a durable marker; both a late launch request
  and a delayed service execution refused to start the child.
- After disconnecting the host SSH client, the guest's own execution deadline
  stopped the job before its delayed effect. Output was capped at 256 KiB per
  stream; overflow failed rather than being reported as success.
- A legitimate child that closed both output streams and computed for another
  1.2 seconds completed normally. Review had found and fixed an early one-second
  wait that incorrectly killed this case.
- Stopping and starting the VM preserved `answer.txt`. Installed guest helper
  hashes matched the final source after the update.

A real anonymous OpenCode 1.18.35 plan used
`opencode/mimo-v2.6-flash-free` for planning, creation and verification. All three
jobs completed in approximately 104 seconds; the nine emitted cost events
reported zero. Independent host-side retrieval confirmed `answer.txt` contained
exactly the two bytes `42`, with all four preexisting fixture files unchanged
and no additional project files. Only then was plan
`plan-403de838e6d7452795540a8fe8ccc5b9` accepted. Its evidence is retained privately
in `.state/workbench-review/vm-plan-e2e/accepted.json`. An earlier 60-second
OpenCode probe timed out with confirmed cleanup; successful later work does not
erase that availability limit. The VM planner executed a directory listing
despite its plan-only instruction, demonstrating why that prompt is not a
read-only security boundary.

The updated production HTTP service was also exercised directly: authenticated
file retrieval returned the exact guest `answer.txt`; a terminal created through
the HTTP API connected over the normal WebSocket endpoint, printed `Linux`,
and confirmed a guest TTY. The temporary terminal was then closed, preserving
the owner's existing terminal.

Separate FCC tests exercised failure handling. Two North planning attempts
lacked a valid required report and stopped without launching steps. A narrow
Nemotron plan produced a valid report and ran two steps, but independent byte
inspection found a missing required newline despite both workers claiming
success. That plan remained `needs_review`, unaccepted. The new dedicated
Nemotron planner preset exposes native `Read` and the reporting tool only;
an initial live proposal using it returned an array for the string acceptance
field and was rejected. The prompt now includes explicit field types and a
complete schema example. These observations establish tested control flow,
not a claim that any free model reliably verifies its own work.
A subsequent read-only FCC proposal still omitted its required report and was
blocked. The preset's narrow catalog is verified; consistent model compliance
with the planning contract is not established.

Browser testing used the actual HTTP server, queue and plan engine with a
deterministic fixture provider. It covered proposal, separate Run, two dependent
jobs, independent file inspection and explicit acceptance, plus desktop and
390×844 layouts, UTF-8 objective limits, VM selectors and plain-text file
preview. Simulated VM cards in that browser fixture are distinct from the real
VM checks above. Supporting logs and screenshots remain private under
`.state/workbench-review/` and `.state/workbench-ui-review/`.

## 2026-10-07: local Workbench, persistent terminals and bounded jobs

The Workbench implementation in [PR #7](https://github.com/4alvit/claude-harness/pull/7)
was installed on this Apple Silicon Mac as a user launchd service. The serving
checkout is `~/victron/claude-harness-workbench`, with private configuration,
job records and terminal state in `~/.local/state/harness-workbench`.
The endpoint is `http://127.0.0.1:18787`; the login token stays in the owner-only
`login-token` file. The primary harness checkout at `~/victron/claude-harness`
was separately fast-forwarded to merged revision `97c686a`. That source update
does not prove the proxy or an existing parent MCP connection was reloaded.

The final implementation passed **600 fixture tests in 208.712 seconds, with no
skips**, including 67 Workbench tests and installed Claude 2.1.267 tests against
the synthetic loopback provider. Tests used the FCC Python environment, bundled
artifact Python and the Python non-loopback socket guard. The final log is
`.state/workbench-review/termination-grace-suite-final.log`. The UI dependency
install, JavaScript syntax check and production build passed. The installed tmux
version was 3.7c.

Real tmux/PTY and loopback WebSocket tests exercised shell input/output, resize,
Ctrl-C, disconnect/reconnect, HTTP service restart with the same shell PID and
environment, slow-client backpressure, partial writes, cancellation during
attachment, and logout/expiry during attachment or upgrade. Browser checks
exercised token login, terminal creation, shell commands, reconnect, worktree
creation and the job form on desktop and at a 390-by-844 mobile viewport.
The UTF-8 task counter was checked with ASCII, accented characters and emoji.

Review found and fixed two concrete defects: a group-signalling error could
escape cleanup and leave a job permanently running; logout during a pending
terminal attachment could allow output after revocation. Cleanup now records
uncertainty and releases the worker slot, while authorization is rechecked
before any newly attached PTY output. A real macOS probe confirmed that an
unreaped zombie-only process group can return `EPERM`, then `ESRCH` after reaping.
A bounded, non-mutating group-existence check clears that error only when the
leader is reaped and the group is gone. Live groups and unconfirmed exits cannot
be accepted as successful work.

A separate launchd probe ruled out a general missing `SIGCHLD` callback: ordinary
subprocesses and JobManager fixtures reaped normally. A native agy probe instead
showed `SIGTERM` followed by an exiting process and a callback roughly 2.01
seconds later. The original two-second confirmation deadline was too short for
that observed case. Cleanup now allows up to ten seconds to confirm termination;
execution deadlines and uncertainty on unconfirmed exits are unchanged.

Native-provider checks were deliberately small and did not enable paid fallback:

- OpenCode 1.18.30 reproduced an upstream `SystemPrompt.environment` crash.
  An official 1.18.35 binary, verified against its published archive checksum,
  was staged separately; the global installation was not replaced. Pinning only
  the main free model still attempted an auxiliary paid title route, which was
  rejected for insufficient funds. The final configuration pins main and
  auxiliary routes. A subsequent isolated JobManager review using
  `opencode/mimo-v2.6-flash-free` completed with nonempty output, no tool calls,
  no stderr and reported cost zero. This is evidence for that bounded call,
  not a guarantee that a provider will remain free or available.
  A later server run demonstrated that `--pure` still loaded the owner's global
  `fcc-harness` MCP server. The generated free profile now uses separate private
  HOME/XDG directories and disables project OpenCode configuration. This avoids
  inheriting those MCP definitions without modifying native owner configuration
  or copying credentials; administrator policy is not bypassed.
- agy 1.3.1 with `gemini-3.8-flash-low` and `accept-edits` successfully created
  an exact Python file through its native file tool in a disposable queued
  job. Additional probes confirmed that an outside-workspace write and a shell
  command were denied under this host's native policy. Those denials do not
  establish an OS sandbox. Leading-dash and slash-command prompt handling was
  checked. An earlier flag combination denied the intended write despite exit
  zero; Workbench now rejects its structured `denied_actions` result. Other
  attempts encountered a native eligibility-request EOF and a timeout; these
  were not counted as accepted results.
- A live FCC/North review reached its 180-second deadline without an accepted
  report. It produced thinking events and a source read, rather than no activity.
  That run used the primary source before its bounded-Read update. It is retained
  as failed acceptance evidence, not a successful free-agent benchmark. After
  the source update, a narrower North smoke run
  (`20261008T035547Z-67860204`) completed in 18.08 seconds: exactly one README
  read with `offset=1, limit=20`, followed by `report_result`. Independent checks
  confirmed the reported heading and unchanged README hash. This establishes
  the bounded read/report scenario, not general code-review reliability.
  A subsequent Workbench-launched read job completed normally, but its transcript
  contained extra reads after the first report. It failed the stricter one-read
  criterion and remains unaccepted; an erroneous acceptance was revoked with a
  private audit record. Process completion alone did not establish task quality.

After the cleanup fix and OpenCode profile change, the last two server trials
ended as ordinary `timed_out` jobs: OpenCode exited with `-15` and agy with `-9`.
Neither remained running or blocked the workspace as an ambiguous termination.
The agy native log recorded Google endpoint `EOF` and TLS handshake timeouts,
without an observed HTTP 401, 403 or 429; this does not establish a quota or
eligibility denial. The isolated OpenCode log reached its model-stream phase
about 1.3 seconds after startup and later recorded a separate model-catalog
fetch `TimeoutError`; no MCP startup messages appeared. That log does not prove
why the main response failed to arrive before the deadline. No Python output
file was created. These calls did not pass
task acceptance. Earlier isolated provider successes must not be read as a
promise of current network or account readiness.

Private logs and summaries are retained under `.state/workbench-review/` in the
serving checkout; they are excluded from Git. [Workbench](WORKBENCH.md) documents
installation, explicit small-task handoffs, quotas, recovery and Linux-over-SSH
deployment. The Linux procedure was statically checked but not deployed. This
is a local, single-owner application; it does not verify multi-tenant isolation,
credential-vault custody, automatic task decomposition or Detachbox's claimed
development history.

## 2026-10-06: bounded source reads and FCC review feedback

Three retained jobs motivated this change; their tasks and historical evidence
were inspected without rewriting or reexecuting them:

- `job-ed24cd3de16c449aa1dfe638cd8ecefa` read five files without explicit ranges
  and made three Glob calls. The final request was rejected by the harness's
  own admission guard: 208,503 conservative input units against 190,822 allowed.
  The optional tokenizer recorded 68,777 tokens for the converted JSON. These
  are different measurements; neither proves the provider's window was exceeded.
- `job-33b7a7cf8a954dfcba854b7d6b80bffa` completed but omitted `report_result`.
  Its outcome was already correctly retained as `unverified`. Source inspection
  confirmed that its cited 433-byte gzip increment was historical, not the
  configured runtime allowance, and that preflight did not grant publication.
- `job-bfb9445e0ff341a3a7126b1ff5770e26` used three explicit Read ranges and
  supplied a structured report. Its schema-compliant success claim still needs
  independent acceptance. This investigation did not rerun the producer tests
  or establish general model reliability from one narrow success.

The new diagnostic classifier maps the first two saved results to
`context_budget_exceeded` and `missing_worker_report`, and leaves the third
without a failure diagnostic. Private source fingerprints and classification
evidence are retained in `.state/fcc-feedback-evidence.json` in the development
checkout. No database migration or historical result mutation is performed.

Installed Claude 2.1.267 was tested with the FCC 5.15.2 environment adapter and a
synthetic loopback provider. A 600-line fixture yielded a 64,566-character result
under the inherited 25,000-token setting; the 4,096 override reduced the same
default read to 10,484 characters. Both settings preserved the requested five
lines in a subsequent 989-character result. Checks cover bare/standard modes
and explicit/omitted oversized line limits. These are observed fixture character
counts, not universal byte limits or actual provider token usage. The synthetic
counter is size-dependent; no live model was called.

Workspace-only instructions add 824 UTF-8 bytes. The shared `CLAUDE.md`, MCP
catalog, dependency set, and complete-request admission policy are unchanged.
Review instructions and the English bounded-review recipe improve task scope;
they do not mechanically prove arithmetic, source interpretation or permission.
The parent remains responsible for independent acceptance. Source verification
does not update the primary installation or reload its running coordinator.

The full offline suite passed **533 tests in 196.119 seconds, with no skips**,
using FCC Python, the non-loopback socket guard, bundled artifact Python, and
the installed Claude catalog checks. Log: `.state/fcc-feedback-tests.log`.
The strengthened installed-CLI Read test was then rerun successfully with the
25,000-token positive control. Coverage includes nonzero CLI exits, known versus
unknown terminal errors, missing reports, preservation of independent-acceptance
boundaries, and coordinator diagnostics derived from retained evidence rather
than a stored diagnostic override. Markdown links, code examples, Python syntax
and whitespace checks also passed; no installer example was executed.

## 2026-10-06: documentation and executable-example follow-up

The documentation update reconciles the deployed state below with installation,
recovery, context and workflow guides. Validation covered all 65 Markdown files:
358 local links, including 48 anchor targets; 189 balanced fences; 139 shell
blocks checked with `bash -n`; 40 parsed JSON blocks; eight parsed embedded
Python programs; and the new portable workflow JSON template. CLI commands and
flags were compared with source/help. Added prose is English and whitespace
checks passed.

In disposable offline directories, the documented fixture and request generators
produced the intended three-row read and a schema-valid MCP payload. The exact
documented host verifier passed copied synthetic evidence shaped from the
retained live run, then rejected a wrong sum, changed input, tool error and extra
tool. The workflow generator resolved all placeholder paths and passed the real
manifest validator. Its pristine code fixture failed the four expected overnight
subcases and external midnight oracle assertion. No workflow or model was
launched by these checks, and historical evidence was not modified.

Private check records are in the documentation worktree's
`.state/docs-upgrade-review/`. Runtime source, skills and worker instructions
were unchanged: five parent tools, 3,756 catalog bytes and 3,020 `CLAUDE.md` bytes.
Installation, login, publishing and mutation examples were syntax-checked, not
executed as documentation tests. The 526-test implementation suite below and
the prior live acceptance remain separately dated evidence, not new runs from
this documentation pass.

## 2026-10-06: working installation and MCP reconnection

PR #4 was merged at 22:30 UTC as
`4f5c723666d5511740664ab07df5d3753622f487`; its PR and main CI runs passed.
The primary installation was then updated to that revision on `main`, tracking `origin/main`. The sibling
`claude-harness-staged-context` remained a development worktree. The legacy
`claude_harness` symlink was preserved. This deployment occurred after the
source-only checks below; their earlier statements about not updating the
primary installation describe those earlier checks.

### Preserved installation and process state

- Existing jobs were inspected, idle parent MCP processes retired and the
  dedicated proxy stopped before backup/update. Main-pool jobs were completed;
  no active job lease was reused or reset. Historical stale standalone-run
  evidence was retained without rewriting its outcome or replaying it.
- The quiescent backup is retained outside the repository in private local storage.
  It retains Git metadata, coordinator/run state, generated MCP configuration,
  committed source and a manifest. It is local evidence, not a repository asset.
- The existing pool policy kept its allowed workspace root, `max_running: 2`
  and runner Python `/opt/homebrew/opt/python@3.14/bin/python3.14`.
  FCC remained in its existing uv-managed interpreter.
  The two executable identities were deliberately preserved.
- `bin/setup` regenerated nine ignored MCP configurations. Peekaboo stayed at
  4.5.0, Claude at 2.1.267 and FCC at 5.15.2. Both FCC compatibility checks passed
  and the reviewed installed FCC source fingerprints were unchanged.
- The optional `tokenizers==0.22.2` backend was added after reviewing the uv dry
  run: seven packages were added and no existing package version was replaced.
  Both reviewed North/Nemotron assets were copied from the validated local
  cache and checked against their pinned lengths and SHA-256 hashes.
- A new owned proxy process on 18082 advertised routing protocol 1, context
  admission policy 1 and the vision adapter. Workspace/North readiness passed.
  Readiness did not establish GUI, browser or service-account acceptance.

### Live bounded read and independent inspection

Job `job-63b7770cbb21404aae1aa1f94a5203a4` ran as
`20261006T223708Z-0c243a40`. North read one synthetic JSON file with three rows
containing 17, 23 and 41 units. The observed structured summary was:

```json
{"deployment": "4f5c723", "row_count": 3, "units_total": 81}
```

Host inspection confirmed exactly one `Read` and one
`mcp__reporting__report_result`, no tool errors, completed/succeeded evidence,
released execution ownership and a clean source checkout. The input retained
SHA-256 `8d6f180e16ee2156a10f53d30fdb4a5208443a71c3760f2c1b9f816bc619c846`.
The main pool then held six completed jobs. The new workflow CLI opened the
store schema and returned an empty workflow list; this was not another live
code-workflow campaign.

Six matching proxy health events represented dispatch/response pairs for three
requests. All reported tokenizer status `ready` and exact-request `false`.
Incoming/converted JSON counts were respectively 2,194/2,040, 2,431/2,271 and
2,929/2,790. These measure the serialized strings and do not establish hosted
provider usage, chat/image encoding or billing.

### Actual parent reconnection

A fresh standalone MCP check discovered the new fields, but the existing chat
still returned `Transport closed`. The initial instruction to use a Restart
button did not match this interface: **no Restart button was present**. The
user disabled and re-enabled the existing `fcc-harness` entry.

At 23:00 UTC, calls from the actual chat successfully returned summary
capabilities with `continue_browser_from`, `handoff_from`,
`max_handoff_utf8_bytes: 12288`, `candidate_id` and `workflow`, then retrieved
the completed live acceptance job. No pool recreation, interpreter change or
submission replay was needed. Native computer control had refused access to
the parent application, so the user performed the switch; that restriction was
not bypassed.

Private evidence is in the primary checkout's `.state/upgrade-4f5c723/`, including
`deployment.json`, `acceptance.json`, `discovery.json` and the retained job/result.
Use the [post-upgrade walkthrough](examples/post-upgrade/README.md) for a new
bounded attempt. This deployment did not repeat GUI/browser actions or the
earlier code workflow; it verified the installed read route, diagnostics and
the current chat connection.

## 2026-10-06: durable code candidates and review workflows

This follow-up extends the `codex/staged-context` branch from `91a2d49` in
[PR #4](https://github.com/4alvit/claude-harness/pull/4). Three implementation
agents owned candidate transport, workflow state and host checks; cross-review
and parent integration corrected cancellation/readiness races, live check
ownership reporting, receipt revalidation and absolute-deadline propagation.
Documentation and published examples are English. The installed primary
checkout and its proxy were not upgraded by these source checks.

### Repeatable verification

The final offline suite passed **526 tests in 196.913 seconds, with no skips**.
Python 3.14 used the isolated FCC environment and non-loopback socket guard;
PDF/Office tests used the bundled artifact interpreter. Installed Claude
2.1.267 catalog fixtures and the actual FCC 5.15.2 projection/lifetime path
were included. Final log: `.state/workflow-full-tests-final.log`.

Coverage includes candidate provenance, binary files/deletions, filter-free
materialization, source drift, interrupted checks, process ownership, receipt
tampering, cancellation, deadline expiry during verification and before worker
launch, queued expiry after reopening, concurrent drivers, idempotent recovery,
stable review finding resolution and repeated-candidate stopping. A two-round
fixture uses actual Git worktrees, four inert worker processes and real host
commands across store reopenings. It is a state-machine test, not a model run.

All 140 local Markdown links checked in changed documentation resolve; six JSON
examples parse, 21 shell examples pass syntax checks and 14 changed/new Python
sources parse. Whitespace validation passed. Documentation examples were not
executed as installation or publishing commands during these checks.

### Actual free-model workflow

Three deliberately separate synthetic evaluation campaigns were retained; none
was silently resumed or relabeled successful:

- `workflow-evaluation-5g1cqkqt`: North changed the code but omitted the mandatory
  structured report. Run `20261006T214902Z-61f697ba` remained `unverified`; the
  workflow halted before capture/review. The implementation prompt was then
  made explicit about completing the reporting tool.
- `workflow-evaluation-fs4af636`: North supplied the report and both host checks
  passed. Nemotron repeatedly searched source for the historical test command,
  exhausted its 12-turn limit and failed without a report. Review run
  `20261006T215253Z-535c4dc8` and the halted workflow remain retained. This led
  to clearer separation of functional code review from historical operational
  instructions, explicit host receipt references and optional narrow review tools.
- `workflow-evaluation-g_di9xan`: workflow
  `workflow-749bb2a807c6437ab3c1132d38e4a2f1` reached `ready` with one round and
  two jobs. North run `20261006T215621Z-24ff3f61` used `Read,Edit,Bash` and
  completed in seven CLI turns. Nemotron run `20261006T215648Z-030c0c67` used
  only `Read` and completed in ten turns with candidate-bound approval. Both
  used the existing reporting tool. The workflow had 900 seconds total,
  180 seconds per job and at most 20 turns per job.

The final task corrected midnight-crossing half-open intervals in `tariff.py`.
The pristine baseline failed the independent host oracle before inference.
After implementation, the existing tests and an external oracle covering
12,960 function cases passed. The parent inspected the diff and revalidated
the candidate, terminal receipts and log hashes; exactly one file changed.
The original source HEAD and clean working tree were preserved, and no live
worker/check ownership remained. Private evidence and `host-inspection.json`
are under the feature checkout's `.state/workflow-evaluation-g_di9xan/`.

This establishes a small end-to-end scenario, not a general model success rate
or proof that an LLM verdict is independently correct. The successful live run
needed no repair round; multi-round repair and restart recovery are exercised
with deterministic local workers, real Git snapshots and actual host commands.
`ready` remains `independently_accepted: false`. CLI cost estimates for custom
model names are not provider billing evidence; route eligibility still requires
the current catalog's zero prices and no paid fallback.

The parent MCP catalog remains five tools: serialized metadata increased from
3,687 to 3,756 bytes (+69), and `CLAUDE.md` remains 3,020 bytes. Workflow schemas,
verification commands and detailed documentation are not added to default
worker context. These are byte measurements, not token counts.


## 2026-10-05: explicit stage transitions and token diagnostics

Implementation started from main `1a42850ead31300afb6f099a16e1f28594030697`
in a separate `codex/staged-context` worktree. Documentation and source are
English; the installed primary checkout/proxy were not replaced by this check.
Private evidence is under the feature checkout's `.state/staged-context-review/`
and `../../output/claude-harness-staged-context/`. Run timestamps below use UTC
October 6; the operator's local date was October 5.

### Fixture and independent code review

Three implementation agents handled coordinator transitions, compact handoffs
and model tokenizer diagnostics. A separate cross-review reproduced two
browser-only admission defects: a symlinked `.runs` parent and a malformed report
containing only a successful outcome. Both were fixed and covered by rejection
regressions. A root review also corrected package imports outside the launcher.
Queued cancellation now restores a predecessor only when cancellation wins the
transaction before any launch intent; dispatched/uncertain attempts stay consumed.

New coverage exercises competing clients, stale sources, changed evidence,
legacy idempotency fingerprints, active leases, source/result identity, managed
edit-worktree → verification handoffs, cancellation/dispatch races, malformed
reports, pinned descriptor reads, UTF-8/JSON-escaped bounds and artifact omission.
The actual installed FCC launcher with an inert CLI also verifies original browser
session vs current run identity, exact tools, task binding and compact injection.
That fixture performs no browser action or upstream inference. A successful
fixture does not establish live browser task acceptance.

The final offline suite passed **451 tests in 117.155 seconds, with no skips**,
including the installed Claude 2.1.267 catalog fixtures, actual FCC 5.15.2
projection/lifetime path and optional pinned tokenizer backend. Python 3.14 ran
the suite with the non-loopback socket guard; artifact tools used the bundled
artifact interpreter. The earlier 450-test pass preceded the package-import
regression. Final log: `full-suite-final.log`.

The parent catalog remains five tools: serialized size **3,540 → 3,687 bytes**
(+147 bytes for two optional submit fields). Shared `CLAUDE.md` remains **3,020
bytes**, with capability files and worker MCP catalogs unchanged. These are static
byte measurements, not complete request or token counts.

### Real free-worker stage handoff

A private three-row fixture contained units `17`, `23` and `41`. The updated
stdio MCP server used an isolated job store, explicit `Read` only and the
existing FCC proxy. North source job `job-0b103e39ba104134917721b4e692befe`
(run `20261006T040550Z-5a4ee55e`) reported 3 rows and total 81. Nemotron verifier
job `job-401e7a0619cb40e4b379e03022a917bf`
(run `20261006T040717Z-0973fdfe`) received a **2,044-byte** handoff, reread the
fixture and returned matching structured observations.

The parent performed **15 independent checks**: unchanged source, arithmetic,
exact file reads, successful tool results, reporting after the reads, correct
summaries, source run binding, untrusted framing, exclusion of the original task,
retry deduplication and no promotion to coordinator acceptance. Both successful
workers called only Read and reporting, with zero tool errors. The task marker
from the original task was absent from the verifier task. An idempotent retry
returned the same verifier job. Evidence: `live-handoff-results.json`.

The first verifier attempt used North, run `20261006T040602Z-0a2573e5`. It read
the file and gave correct prose but omitted the required structured report. The
runner correctly retained `task_outcome: unverified`; this attempt is preserved
and is **not counted as a successful stage**. The explicit new Nemotron task
mentioned final report publication. No automatic retry or model fallback was
introduced. This tiny read-only scenario is not a general quality benchmark or
a live browser/UI test. No verified-memory receipt was automatically created.

### Tokenizer measurements

The optional backend `tokenizers==0.22.2` was installed only in the isolated
feature environment. Official model tokenizer JSON was explicitly fetched and
verified against pinned revisions, sizes and SHA-256. No model weights or remote
code were loaded. The same Unicode/tool/history fixture was measured with real
FCC projection under the parent offline guard and child-local Python socket/DNS
denial (neither is an OS network sandbox):

- North: incoming **8,741 bytes / 2,331 tokens**; converted **8,856 / 2,352**.
  Full CLI elapsed 1.917 seconds including FCC imports.
- Nemotron: incoming **8,752 bytes / 2,757 tokens**; converted **8,867 / 2,783**.
  Full CLI elapsed 0.980 seconds including FCC imports.

Each measurement kept byte-based admission unchanged and reported
`inference_allowed: false`. Counts are exact for the selected tokenizer's
measured strings with `add_special_tokens=False`, not provider templates,
image encoding or usage. Missing assets/backend and unsupported/mismatched routes
have explicit fallback statuses. Input, timeout and two-helper concurrency limits
are exercised by offline tests. Evidence: `tokenizer-research/verification.json`.
The source assets are pinned in `lib/token_accounting.py`; no downloaded asset
or private request is committed.

### FCC and native Grok review assessment

Three additional bounded FCC review jobs used North/Nemotron on immutable source
packets: runs `20261006T035528Z-70c0f370`, `20261006T035528Z-de681277` and
`20261006T035840Z-4ffce7b6`. They performed scoped reads and completed reports;
North first needed one report-format correction. Review quality was partial:
claims that any changed task would fail a size check, that a 2,001-character
summary necessarily exceeded historical-context bounds, and that the baseline
already provided hash-bound handoffs were rejected. Concurrent-child, active-source,
symlink and untrusted-report concerns informed independent checks. These models
did not run the proposed tests. Evidence: `review-assessment.json`.

The existing Grok project chat routed an inline immutable-baseline design packet
to native Grok; its raw response is retained under
`../../output/grok-supervisor/claude-harness-staged-context-review/`.
Grok performed a design review, not implementation acceptance or a test run.
We accepted explicit job references, caller-bound idempotency, durable session
lineage, untrusted bounded projections and diagnostic-only tokenizer metrics.
We deliberately departed from these suggestions:

- Failed/partial predecessors are rejected by this version; inspecting recovery
  is separate from continuing a successful chain. Uncertainty never becomes a
  clean source through host resolution.
- A temporary active-owner reservation alone does not prevent later stale forks;
  the store retains the latest consumed session head. Known queued cancellation
  is the narrow safe exception.
- The compact payload is capped at 12 KiB, below the proposed 64–96 KiB, and
  imports no acceptance receipt or artifact body. No accepted-facts mode exists.
- Explicit offline asset setup is supported. The review's no-download restriction
  applied to review execution; request-time downloads remain prohibited.
- A lineage table is local to its store. Direct CLI/other-store interleaving is
  outside that lineage; cooperative runner locks provide mutual exclusion, not
  globally authoritative history. The API guide documents one controller per
  chain and mandatory fresh observation.

No review statement that code is immutable against the same OS user, a local
count equals hosted usage, or a passing process equals independent acceptance is
adopted. Primary installation upgrade, proxy restart and parent MCP reload remain
separate operational steps after the source revision is approved.

Evidence paths under `.runs/`, `.state/` and `../../output/` refer to private
local validation archives and are not included in this repository. They record
historical checks, not results automatically reproduced by cloning the source.
See [repository setup and testing](REPOSITORY.md) for reproducible checks.

Environment: macOS 26.7, Apple Silicon; Claude Code 2.1.267,
FCC 5.15.2; local Peekaboo 4.5.0.

## Coordinator readiness fixes — 2026-10-05

The frozen-source run with
`HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude bash scripts/test.sh -v`
passed **all 404 tests in 102.091 seconds**, including all nine installed-Claude
catalog checks. No tests were skipped in this run. The test runner blocks
non-loopback Python connections; model responses are synthetic fixtures.
Private output and source hashes are under
`.state/validation/coordinator-readiness-20261005/`; the recorded implementation
hashes remained unchanged through the run and subsequent native-CLI probe.

Eight new lifecycle regressions exercise the real installed FCC launch/environment
path with an inert CLI: runner SIGKILL, combined supervisor/runner SIGKILL,
execution/desktop/browser ownership, retained queue slots, refused premature
host resolution, eventual inspected release, configuration/model/proxy preflight
rejection, and missing/contradictory/invalid evidence. Normal preflight failure
requires a bound receipt and observed nonzero exit. Finished-looking evidence
cannot override live execution ownership. A focused fixture initially used an
invalid model cache that could trigger public catalog refresh; it was replaced
by a valid synthetic nonzero-price snapshot and rerun under the network guard.
No upstream model inference was used for this follow-up.

Nine MCP tests include real stdio saturation: four pending waits leave room for
cancel/result, excess calls are rejected, protocol IDs and notification behavior
remain valid, and request workers remain bounded. Two new compact-report tests
cover absent, short, boundary-length and maximum-length `next_action` values for
both blocked and missing-input outcomes, without rewriting full evidence or
clearing other truncation indicators. Independent source reviews found and
closed a post-spawn classification race before the frozen run.

A separate private probe used the copied real runner, installed FCC launcher
and actual **Claude 2.1.267**, with a synthetic loopback API. While the response
was paused, the known fixture runner was killed. Native Claude retained the
execution lease, the job became uncertain and host resolution refused. After
the fixture response resumed, Claude finished successfully and released the
lease. The observed tool catalog was exactly Read plus reporting and the
requested routing header was preserved. This verifies the native descriptor
boundary, not provider inference or independent task success. Evidence:
`native-lease-result-20261005T235651844181Z.json` in the private validation directory.

Launcher compatibility and Markdown/link/example/whitespace checks passed.
The five-tool parent catalog remains 3,540 serialized JSON bytes; worker startup
instruction files, JavaScript and dependencies are unchanged. Hosted CI for the
published fix is tracked against the PR's exact head. These checks close the
three reproduced coordinator defects; they do not implement the wider proposals
or create a sandbox for arbitrary descendants and external effects.

## Published task recipes and evaluation inputs — 2026-10-05

Published [CLI/MCP recipes](TASK_RECIPES.md) and the [portable synthetic task
corpus](examples/delivery-evaluation/README.md). The three task strings,
acceptance criteria, tool selections and fixture contents preserve the original
North/Nemotron evaluation; machine-specific workdirs are replaced by resolved
disposable paths. Original private evidence is unchanged. Formerly hidden
function checks are now public and cannot serve as a future blind benchmark.

All seven main CLI recipes passed actual `--dry-run` preparation with their
documented tool/skill/model combinations; the edit example used a disposable
workdir. This did not start Claude, task MCP processes or GUI actions. Both
context-inspection snippets ran: static preparation reported selected tools,
capability sections and file bytes, while a preserved real North run returned
its three inference-admission events without exposing prompt contents.
Private preparation/measurement evidence is under
`.state/validation/task-recipes-20261005/`.

Independent source review checked CLI/MCP differences, mode restrictions,
reporting, model eligibility, skills and continuation. Example verification
covered signed disposable fixture preparation, expected baseline failure,
corrected-source success for twelve visible and 12,960 additional function
cases, and rejection of extra files, changed tests and self-modifying source.
A review found that `-B` alone still permits imports from existing bytecode.
The published host helper now uses fresh host-owned bytecode paths with writes
disabled; poisoned-cache regressions confirmed checks follow the source rather
than ignored worktree bytecode in both directions. These are artifact checks,
not automatic whole-run acceptance or an OS sandbox.

Markdown links/anchors/fences, embedded JSON/Python and shell syntax were checked.
No new live model, provider, browser or GUI execution was performed for this
publication. Runtime implementation, worker startup instructions, dependencies
and JavaScript remained unchanged at that publication; the coordinator defects
in the [delivery review](DELIVERY_REVIEW.md) were still open. A later readiness
follow-up records their fixes separately. Exact-head hosted CI is recorded
on the PR.

## Operator documentation follow-up — 2026-10-05

Added a documentation index, changelog, complete installation/upgrade/backup
guide, exact coordinator API reference, troubleshooting runbook and signed
commit/push/PR workflow. Corrected visual quick-start model selection and
historical statements that preceded the implemented admission guard.

Independent source audits checked the documented defaults, modes, state and
evidence boundaries, Python environment, fresh FCC setup and publishing process.
Local verification checked Markdown paths/anchors and fences, parsed JSON and
embedded Python, and syntax-checked shell examples without executing installation
or mutation recipes. All four generated client fragments parsed in their native
JSON/TOML format and retained the expected executable/root arguments; relevant
CLI help commands exited successfully. Git whitespace checks passed.

This follow-up changes documentation only. Runtime code, worker startup
instructions, tool catalogs, dependencies and JavaScript are unchanged. It did
not repeat live model/GUI runs or the full local fixture suite; implementation
validation below remains dated evidence for that implementation. Hosted checks
for a pushed documentation revision are recorded on the PR's exact head.

## Shared coordinator and context admission — 2026-10-05

The final frozen-source offline run completed **393 tests in 87.277 seconds**:
384 passed and nine optional installed-Claude catalog tests were skipped by that
command. All **nine installed CLI tests** then had separate passing evidence
(`HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude`, synthetic loopback provider,
3.554 seconds). The final protocol-envelope adjustment also passed all eight
MCP/configuration tests. No fixture calls external model inference. Local logs:
`/tmp/claude-harness-tests-frozen-20261005.log` and
`/tmp/claude-harness-catalog-20261005.log`.

Coverage includes 22 coordinator lifecycle cases with actual detached fixture
processes: concurrent idempotent submits, source changes between retries,
isolated editing worktrees, shared desktop reservations, cancellation, supervisor
loss, inherited runner leases, uncertainty resolution and unsuccessful runner
exit overriding success-shaped files. Additional context tests cover first and
continued requests, output limits, actual FCC conversion, non-ASCII, tool output
and image dimensions. Memory tests reject unverified/stale/forged observations;
smoke acceptance now rejects a terminal result before task/tool-result events.

An earlier full run found two failures caused by test-global FCC adapter state.
The new context/routing tests now restore that state; the stock-converter tests
still assert the original behavior. A second sweep was stopped because test
discovery had loaded old fixture definitions while concurrent engine edits
changed the detached worker contract. Neither run is counted as passing. The
frozen-source run above followed completion of those changes.

### Real coordinator-to-FCC task

The final live job was `job-bc7873ab769446c2a5c60f054648a3b7`, run
`20261005T221959Z-ab38cee2`, using explicit North and only native Read plus the
reporting control tool. The original stdio connection closed after submission;
a second client resumed event/result observation. An identical submission reused
the same job ID. Observed runner exit was zero, task outcome succeeded, and all
**11 independent checks** passed: exact source Read, only allowed tool calls,
paired successful results, Read result before report, terminal after actions,
factual source agreement, no changes, idempotency/reconnection and request budgets.
The runner's own `independently_accepted:false` remains unchanged; external
acceptance is separate evidence.

The actual initial Claude request contained **10,319 UTF-8 JSON bytes**, and its
FCC OpenRouter projection **9,840 bytes**. Conservative input reservation was
10,319 units against an advertised 256,000-token context, with a 32,000-token
requested output reserve and 38,400-unit uncertainty reserve. The initial input
allowance was 128,000; both subsequent inference requests passed fresh admission
checks. These are measured bytes and conservative estimates, **not exact model
token counts**. The proxy recorded only aggregate budget/routing metadata.

Private receipts are `.state/coordinator-live-final-20261005.json`,
`.state/coordinator/jobs/job-bc7873ab769446c2a5c60f054648a3b7/independent-checks.json`,
the corresponding `.runs` evidence, and `.state/models/health.jsonl`.
An earlier FCC documentation inventory completed its two Reads but omitted the
required report; it correctly remained unverified and was not accepted into memory.
This small task demonstrates the local delegation path, not general task quality.

### Installed parent clients and limits

Registered the same coordinator in user configurations for Claude Code 2.1.267,
OpenCode 1.18.30, agy 1.2.14 and Codex. Preserved private backups before edits.
`claude mcp get fcc-harness` and `opencode mcp list` both reported **connected**.
`agy mcp list` reported the stdio definition enabled; `codex mcp get` confirmed
the enabled command and arguments. A real generic MCP client exercised
initialize, catalog, discovery, submit, deduplication, disconnect/reconnect,
wait and result. agy and Codex were configuration-verified, **not each subjected
to a separate live parent-model delegation**. Existing parent sessions may need
to reload MCP configuration or restart before discovering the new server.

The dedicated proxy was restarted after active runs had completed. Workspace
doctor passed with routing protocol 1 and context admission policy 1. No
installed FCC binary, worker instruction file, JavaScript bundle, desktop
permission or browser extension was changed. Qwen remained unavailable in the
fresh catalog; visual work requires an explicitly selected eligible alternative.
See [coordinator guide](COORDINATOR.md) and [review decisions](COORDINATOR_REVIEW.md).

## Private repository publication — 2026-10-03

The complete suite passed **334 tests in 61.239 seconds** after moving the
installation to `claude-harness`, with no skipped tests. The run used
`HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude bash scripts/test.sh -v`, the
installed FCC interpreter, Node.js, and the existing artifact runtime. Python
network access was limited to loopback before FCC imports. The installed CLI
tests used a synthetic local provider, without external model inference.

This includes the four FIFO/directory subcases added after Grok's review and
two new artifact-launcher tests for portable interpreter selection and missing
runtime rejection. Real local PDF/DOCX/XLSX/PPTX creation, inspection, and PNG
rendering also passed. Artifact renderer discovery now covers standard Poppler
locations on macOS and Linux; other resource and subprocess limits are unchanged.

All nine generated MCP configurations were regenerated, and all twelve embedded
command paths resolve inside the renamed installation. The pinned Peekaboo
binary was reused. Current documentation uses the new directory name; stable
native-host and Python identifiers are unchanged. The compatibility symlink is
described in [repository setup](REPOSITORY.md).

Git's whitespace check and actionlint passed. The publication source excludes
private state, credentials, generated MCP paths, local tasks, and run archives.
A source-only Gitleaks scan raised one finding: the extension manifest's public
DER key. OpenSSL validated it as a public key; it is the stable extension-ID
input, not a secret. No other scanner findings were reported. Private logs and
source-audit evidence remain under `../../output/claude-harness-publication-20261003/`.

An independent comparison matched all **277 installed FCC Python source files**
to upstream commit `af59bc08b1f9265cee941aaa703fe6280aa69274`. Test dependencies
pin that commit and archive SHA-256. The new GitHub workflow installs dependencies
then runs fixture tests; it intentionally omits the nine optional installed-Claude
checks. Local results above do not establish hosted CI status or Linux runtime
coverage; the pull request's checks record those separately.

## Model routing, service profiles, and reliable results (2026-10-02)

The current implementation was exercised through the installed Claude CLI and
the dedicated FCC proxy at `127.0.0.1:18082`. Three parallel implementation
tracks covered model routing, service profiles, and structured results. A
separate peer review of the acceptance changes found no blocking issue.
Installed FCC and Claude files were not modified. The existing FCC service on
port 8082 and existing service account configuration were preserved.

The final full suite passed **317 tests in 66.357 seconds**, including the
optional tests against the real installed Claude CLI with a local synthetic
provider. Those compatibility tests consume no external model quota. The
22 smoke-acceptance regressions include malformed reports, excess recovery
attempts, task errors, interspersed actions, duplicate publication, and calls
after publication. Run the same complete suite with:

```bash
HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude \
  ~/.local/share/uv/tools/free-claude-code/bin/python \
  -m unittest discover -s tests -p 'test_*.py'
```

The captured log is `.state/tests-final-20261002.log`.

### Verified implementation

- Model selection pins a reviewed route per run, checks all advertised prices
  and required tool/image capabilities against a fresh catalog, and disables
  saved FCC fallbacks. The 2026-10-02 21:03 UTC public catalog snapshot contained
  all seven reviewed routes. These are availability and pricing checks, not
  evidence that every route can complete a task.
- A local launcher restores routing headers after FCC sanitizes its environment
  and removes alternate provider selectors. The proxy binds each request to
  its run and model; auxiliary Claude model aliases use the same pinned route.
- Actual CLI tests established that Claude 2.1.267 bare mode omits native Write,
  Glob, and Grep. Runs selecting those tools now use standard mode with explicit
  isolation controls and the exact selected tool catalog. Local synthetic
  provider tests verify native execution, omitted-tool denial, and instruction,
  memory, hook, and MCP isolation. See [CLI compatibility](CLI_COMPATIBILITY.md).
- The process-local FCC converter preserves tool calls, reasoning, images,
  and message order while replacing an otherwise empty assistant text message
  with a neutral placeholder. This addresses the observed Cohere HTTP 400
  compatibility failure without dropping messages or changing installed files.
- Every automated run gets a strict reporting MCP. Reports are bound to the
  run and published once. At most two rejected schema-only submissions may be
  corrected before publication; task actions cannot be repeated as part of
  recovery. Process failures still override claimed success. Independent
  acceptance remains separate from the worker's self-report.
- The services profiles expose bounded diagnostics/reads and separately
  selected writes. Setup regenerated all nine profile configurations, and
  doctor reported all nine readiness indicators true. This proves adapter and
  prerequisite readiness, not model inference, service authorization, or
  success in an arbitrary application.

### Fresh end-to-end acceptance

**Workspace code passed** in run `20261002T213102Z-2a6a10b7`, using the explicit
North route and `workspace-code-readback-v3`. All **33 independent checks**
passed. The worker read 19 fresh synthetic records, wrote `aggregate.py` through
native Write, executed exactly `python3 aggregate.py`, read the complete saved
output, and published one valid report. The verifier independently recomputed
the four groups, checked input integrity, matched script content to the Write
call, and confirmed the exact file set and tool sequence. No report retry was
needed. This verifies the generated program on this fixture, not every possible
input. Evidence: `.runs/20261002T213102Z-2a6a10b7/acceptance.json`.

**Native desktop control passed** in run `20261002T211223Z-f965300a`, using the
explicit Omni route. All **19 independent checks** passed in about 101 seconds.
The worker observed a fresh random code and color in the dedicated demo app,
entered the matching challenge, and activated Record. The application recorded
one fresh successful attempt. One earlier click call was refused before
dispatch because its snapshot was stale; the worker refreshed its observation.
The subsequent click was dispatched with an unconfirmed receipt, and the worker
observed the result instead of repeating the action. A fresh screenshot and
the application's independent result confirmed success. No built-in file or
shell tools were exposed. Evidence:
`.runs/20261002T211223Z-f965300a/acceptance.json`.

**Offline service diagnostics passed** in run `20261002T210838Z-34e98357`, using
the explicit North route. All **25 original acceptance checks** passed: exactly
one offline `services_status {}` call and one recorded report, with no remote
service operation or fixture file creation. The current verifier also accepts
this preserved `services-offline-v1` evidence under its original strict report
contract. Evidence: `.runs/20261002T210838Z-34e98357/acceptance.json`.

The previous office-artifact run `20261002T173813Z-689fa828` was also rechecked
without inference: all **21 current checks** passed for its five saved files.
The new check accepts reviewed current routes and the historical free-router
reference; the original acceptance and visual-review records were preserved.
No fresh office-artifact generation or browser task was run in this phase.

### Evidence boundaries and remaining limits

The route headers and CLI initialization establish the requested model, not the
actual upstream provider or backend revision. Accepted runs retain this
provenance limitation explicitly. The runner intentionally keeps
`independently_accepted: false` in its own result; a separate `acceptance.json`
holds the independent verdict.

A Qwen probe received an upstream shared-pool HTTP 429. Subsequent Nemotron and
Dots probes hit FCC's provider admission state and were inconclusive; they do
not establish independent rate limits for those models. No admission state was
cleared to evade a limit, and no failed task was silently switched to another
model. The accepted Omni desktop run was a separate, explicitly selected route.
For reproducing today's successful desktop path, select `--model omni`; Qwen
remains the configured visual default.

Read-only identity probes succeeded for the existing GitHub and GitLab account
configuration. Slack, Confluence, Terraform, Telegram, and IRC remain
unconfigured. IRC currently reports prerequisites rather than implementing a
connection. There were no remote service writes or sent messages. IGW changes
and iPhone application installation were not performed.

Earlier failed workspace attempts remain rejected and unchanged. They exposed
bare-mode tool suppression, provider message compatibility, an extra output
read, and a rejected report format. Future fixture contracts were versioned
when their requirements changed; no earlier failure was rewritten as a pass.
The precise sequence, report recovery rules, and preserved run IDs are in
[repeatable smoke tests](SMOKE_TESTS.md). The tool profiles and these evidence
checks are not an OS sandbox against the same local user.

## Portable skills and artifact tools (2026-10-02)

The runner now loads five local workflow packs explicitly through `--skill`.
The selected bodies enter user context; metadata records source SHA-256 hashes
and byte counts. Loader tests cover traversal, symlinks, malformed metadata,
UTF-8/size/count limits, duplicate selection, and preservation of tool subsets.

Interactive startup was tested in a dedicated subprocess PTY, without controlling
iTerm's UI. The first run, `.runs/20261002T173129Z-1fb13c93`, displayed the selected
repository skill and explicit free model but used an unnecessary Bash `echo` to
announce readiness. The initial instruction was clarified to acknowledge only
in text and call no tool until a task arrives. The corrected run,
`.runs/20261002T173424Z-5fa63327`, visibly acknowledged readiness without a tool
call and waited for the task. Ctrl-C closed the owned session with exit 0.
Its `acceptance.json` records startup evidence; it does not claim completion of
a repository task. Interactive transcripts are not saved by the harness.

Artifact tools use the local bundled Python runtime and Poppler. Diagnostic
startup verified all four advertised tools and available format libraries;
`artifacts_ready` and `full_ready` were true. Diagnostic readiness alone is not
document creation or visual acceptance.

**The live artifact test passed:** `.runs/20261002T173813Z-689fa828`, using
`artifacts` and `office-artifacts`, completed in about 100 seconds. The real CLI
init event confirmed `open_router/openrouter/free`, one connected `artifacts`
server, and exactly its four tools. Ten calls succeeded: four creates, four
inspections, one spreadsheet range read, and one PDF render. No tool permission
denials occurred. Fresh DOCX, PDF, XLSX, PPTX, and PNG files were created with
mode `0600` in this run's artifact directory.

`bin/verify-artifacts 20261002T173813Z-689fa828` independently passed all 20
checks and wrote its captured output to the run's `acceptance.json`. It matches
successful tool-result IDs to calls and checks exact file targets, actual OOXML
content, numeric literal B3=37 without formulas, PDF text, and PNG structure.
The orchestrator also viewed the 827×1170 PNG: the complete title, Verification
heading, and marker were readable without clipping or missing glyphs.
`visual-review.json` records that separate observation. DOCX/PPTX layout rendering
was not part of this test; their content was verified structurally.

The worker's final JSON contained an extra closing brace. The runner correctly
kept `task_outcome: unverified`; the independent file checker reported
`accepted: true`. A malformed self-report is not silently repaired into success.

The full suite passed **159 tests**. The artifact module's 14 tests were also
independently reviewed and rerun, including the final encoded-XML rejection case.
Five verifier regressions reject a string or formula in the numeric test cell,
failed/unmatched tool results, and incorrect read/render targets. Five skill
packs passed frontmatter validation. Public documentation remains English.

## Live tests

1. `fcc-claude` was invoked with **`--model open_router/openrouter/free`**.
   Claude's `system/init` event confirmed that model, `dontAsk`, and a connected
   `peekaboo` MCP server. The worker called `permissions` and `app action=list`
   and received actual responses. Run: `.runs/20261001T234333Z-bb35326d`.
2. A real screenshot-only test exercised the full path: Claude → MCP → Peekaboo →
   FCC adapter → OpenRouter. The model read a random code and circle color from
   a dedicated **Claude Harness Demo** window. Both values exactly matched the
   local reference; neither was present in the prompt, and OCR/AX was not used
   to obtain the answer. The model returned the required JSON.
   Run: `.runs/20261001T234617Z-77005505`.
3. The MCP policy was tested separately: calls prohibited by the observe profile
   never reach native MCP, malformed JSON does not crash the transport, and
   termination of the child server stops the wrapper without hanging.

The first run ignored the required JSON format even though its tools worked.
The runner therefore stores `task_outcome` separately from process status and
marks an unstructured response `unverified`. Do not trust `completed` alone.

## Permissions and control verification

After the user's confirmation and local Touch ID authentication, Accessibility
was granted to the Peekaboo binary. **iTerm (`/Applications/iTerm.app`)** was then
added separately to Accessibility and Screen & System Audio Recording; both
switches were verified in System Settings. The graphical Claude application's
permission was not changed. macOS warned that iTerm might need to restart for
screen recording; existing terminal sessions were not forcibly terminated.

A fresh diagnostic from Codex confirmed Screen Recording, Accessibility, and
Event Synthesizing: `desktop_ready: true`. The user then ran `bin/doctor` in
iTerm and provided its output: Screen Recording, Accessibility, Event
Synthesizing, `desktop_ready`, and free routing were all true. The user thus
confirmed the diagnostic specifically from iTerm. CUA prohibits controlling the
iTerm application itself; we did not control its existing terminal sessions.

The live run `.runs/20261001T235722Z-06e7b050` called `set_value` and `click`;
the test application recorded a fresh successful result. Because the field
already contained the correct text before the run, this proves that the button
was activated, but does not prove fresh text entry. The model repeated the click
after native MCP returned `isError`, even though `_meta` indicated that the action
had already been sent. The wrapper now includes those details in visible text
for the model as `HARNESS_ACTION_RECEIPT`; the original `isError`, metadata, and
image are preserved.

**The full repeat test passed:** `.runs/20261002T000011Z-d2ffff4a` (2026-10-01
local time, 2026-10-02 UTC). A new test application generated a different random
code and an empty field. Claude received a screenshot, read the code and color,
performed `set_value`, one `click`, and a fresh observation. Independent checks
confirmed a matching `run_id`, a new `recorded_at` after task start, both match
flags, and `success:true`; `attempt:1`. The check is recorded in `acceptance.json`
inside the run directory. The full run took about 154 seconds; free-model latency
is substantial.

The model placed an explanation before the JSON block, so the runner's strict
parser kept `task_outcome:unverified`. This test's success was established from
the application's fresh independent record and the observed UI change, rather
than the model's self-assessment.

Repeatable test:

```bash
cd ~/victron/claude-harness
bin/doctor
bin/demo-app open
bin/harness run --profile desktop --task-file tasks/desktop-smoke.md --timeout 180 --max-turns 12
```

Independent acceptance: `.state/demo-result.json` must contain `success: true`,
`code_matches: true`, `color_matches: true`, and the same `run_id` as
`.state/demo-expected.json`. The result timestamp must be later than the start
of the task under test; a successful result from an earlier run does not count.
Also verify a current screenshot showing the application's confirmation.

IGW settings and installation of an application on the iPhone **were not
performed**. These are future task examples for which no endpoint, secrets,
or installation link has been supplied. Templates were prepared using Inverter
Desktop source code and Apple documentation.

## Fixed defects

- Homebrew's Peekaboo 4.6.0 crashed with `_swift_initBorrow`. The official local
  4.5.0 binary was installed with a verified SHA-256; the newly added, nonworking
  Homebrew installation was removed.
- FCC serialized MCP images as base64 text. The fix applies only in the dedicated
  process, guarded by a source fingerprint check. The existing FCC on port 8082
  and the installed Python package are unchanged.
- MCP wrapper termination through `os._exit` was replaced with orderly shutdown.
- UI profile rejection, missing permissions, timeouts, and invalid responses are
  not reported as verified success of an action in the application.

## Expanded access: workspace, interactive, and Chrome

- The live `workspace` run `.runs/20261002T013544Z-09e09681` read random input
  text using Read, created a transformed file using Write, and ran a Bash check.
  Exact contents, SHA-256, absence of permission denials, the explicit model ID,
  and `--bare` were independently confirmed; `acceptance.json` contains
  `accepted:true`. The model returned `task_outcome:succeeded`.
- The live interactive startup `.runs/20261002T013831Z-69ceff22` displayed
  Claude 2.1.267, `open_router/openrouter/free`, the correct directory, and
  `don't ask on` in a dedicated test PTY. No trust or authentication prompt
  appeared; Ctrl-C stopped only that process. Result: `interactive_closed`,
  exit 0. The user's iTerm was not touched.
- Live MCP after enabling `--bare`: `.runs/20261002T013918Z-27940f9a`.
  The init event confirmed a connected Peekaboo server; the only tool called
  was `permissions`. `acceptance.json` was true. The model again did not follow
  the JSON format, leaving `task_outcome:unverified` despite the verified MCP call.
- The expanded native MCP catalog was checked: 12 tools for observe and 21
  for desktop. Live `space/list` and `dock/list` calls completed without error.
  The new Spaces, Dock, and paste mutations were not separately exercised on
  the live UI.
- `verify_state` targeting the Demo window by name and exact PID returned
  **unknown**: Peekaboo reported incomplete identification of other processes.
  This is an observed limitation of native 4.5; `isError:false` does not mean
  the predicate was satisfied. The contract requires direct observation of
  the target window through inspect_ui/see.
- The Chrome MV3 extension and Native Messaging host are implemented; the host
  is registered for the current user. Fourteen browser tests cover the actual
  local transport and mocked Chrome APIs, including ownership, groups, DOM
  freshness, the installer, and cancellation of pending actions when a client
  disconnects. The user manually loaded the extension into Chrome. CUA had
  previously refused to open `chrome://extensions/` under its browser URL policy;
  no alternative method was used to bypass that restriction.

**The live Chrome smoke test passed** on 2026-10-01 at 20:08 PDT:
`.runs/20261002T030806Z-77d18162`. The real fcc-claude, explicitly using
`open_router/openrouter/free`, connected to the `chrome` MCP server and called
browser_status, browser_open twice, browser_tabs, browser_group_update, and
browser_tabs again. It created two inactive tabs for example.com and the
official tabGroups documentation. They belong to one group whose name means
**"Claude Harness · ready"**, with color **green**, group ID `1763956259`, and
tab IDs `32390210`, `32390213`. The exact observed label is preserved in
acceptance.json (local evidence: `../.runs/20261002T030806Z-77d18162/acceptance.json`).

After the model finished, a separate CLI request read Chrome's actual state
and verified both URLs, ownership, the shared group, its name, and its color.
`acceptance.json` contains `accepted:true`; the model also returned valid final
JSON with `task_outcome:succeeded`. The tabs were left open for inspection.
At that stage, `doctor --profile full` returned `browser_ready:true`,
`profile_ready:true`, and exit code 0. The later runtime-version check described
below deliberately requires reloading the updated extension.

This initial run verified tabs and groups, **not DOM click/fill**. At that time no persistent site
permissions were granted (`grantedOrigins:[]`); access to page contents requires
the user's activeTab gesture or permission for the specific site through the
popup. A successful connection does not prove access to page contents.

A Chrome API operation already dispatched may complete after client cancellation;
cancellation is not a rollback. New or pending steps check cancellation and their
execution deadline, and an uncertain result requires observation before retrying.

## Second expansion: web, orchestration, native access, and forms

The second expansion adds 17 Chrome tools in extension 1.1.0, 22 desktop tools,
the research profile, browser ownership continuation, historical context, recent
run listing, and cooperative cancellation. Root and specialist agents reviewed
each other's code. Findings fixed during review include stale submitter/form/link
identity, leftover worker process-group children, clipboard response association,
fixture lifetime enforcement, per-profile diagnostic configuration checks, and
bounded public web parsing.

**Public web passed a real model test:** `.runs/20261002T045930Z-cdb7f102`,
explicitly using `open_router/openrouter/free`. The init catalog contained exactly
`mcp__web__web_fetch` and `mcp__web__web_search`. Three actual tool calls fetched
example.com, searched for the Chrome tabGroups documentation, and fetched the
official result. Independent inspection matched each tool result to its call,
verified the actual URLs/content, and recorded `accepted:true` in acceptance.json.
The later local parser bounds were verified with adversarial offline fixtures.

A preceding built-in WebFetch/WebSearch probe exposed an empty CLI tool catalog
and made zero calls, despite the model claiming success. Its record in
`.state/web-tools-probe/acceptance.json` is explicitly `accepted:false`. The new
public MCP is the functional implementation; built-in tool claims are not evidence.

**Continuation exposed a model instruction-following failure:** the original
historical session had no owned tabs; the cause was not established. A fresh
disposable tab was then created by `.runs/20261002T050030Z-0e4b926d`. Follow-up
`.runs/20261002T050113Z-2db45e35` correctly reused ownership and renamed its group,
but then called browser_close despite an explicit instruction not to close it.
The independent readback confirmed the tab was gone. That run is marked
`accepted:false`, although the model reported success. This prompted the exact
per-run `--only-tools` restriction, including explicit CLI denials for omitted
tools. The subsequent bounded continuation test is recorded below.

**Bounded continuation then passed:** `.runs/20261002T050615Z-39d7547a`
created exactly one inactive local fixture tab with only open/status/tabs exposed.
Follow-up `.runs/20261002T050709Z-9816d498` used `--continue-browser`,
`--context-from`, and an exact status/tabs/group_update subset. The actual Claude
init catalog contained only those three tools; close/open/navigation/DOM tools
were absent. Four actual calls verified the original tab, updated the group,
and verified it again. A separate CLI readback confirmed that tab `32390329`
remained owned in group `183444733`, titled **Claude Harness · bounded continuation**
and colored blue. Both runs have independent `accepted:true` records. The tab
was deliberately left open for the subsequent user-authorized DOM fixture test.

New clipboard/lifecycle operations were checked against the real native catalog
and tested with fake native responses; no personal clipboard read/write or app
quit/relaunch was performed. Browser select/check/submit/scroll/history have
controller and DOM regression tests. The later live fixture validation is recorded
below. An old 1.0.0 connection alone does not make the new browser/full profile
ready; doctor detects a version/catalog mismatch.

The final full suite passed **122 tests** (2026-10-01, 22:06 PDT), including
39 runner tests, 17 browser tests, and 14 public web tests. The exact tool-subset
logic also passed 24 independently generated profile/selection checks.
All 19 public Markdown files were checked for English-only prose
and valid local links; shell examples and Python source files passed syntax
checks. Generated private run evidence was preserved unchanged except for added
independent acceptance records.

## Live DOM validation after the user's extension reload

On 2026-10-01 at 22:37 PDT, the user had reloaded extension **1.1.0** and granted
only `http://127.0.0.1:56797/*`. `doctor --profile full` returned exit 0 with
all readiness flags true. No further extension reload or broader site grant was
needed for this validation.

Real FCC run `.runs/20261002T053735Z-11e6d220` used the explicit free model and an
exact 11-tool browser subset. It made 24 actual calls. Independent checks confirmed:

- One new inactive owned tab, ID `32390335`, group `193308680`.
- The random visible code was read and filled; IGW was selected; the checkbox was
  checked; submission occurred exactly once.
- The fixture's own result file confirmed every input and `success:true`,
  `attempt:1`, with a timestamp inside the run. A subsequent DOM snapshot showed
  the acceptance message.
- Scroll moved from 0 to 600 pixels and back to 0, verified by fresh snapshots.
- The observed link opened the expected local history-target page. The tab stayed
  owned and open; no close/reload tool was available or called.

**The combined task was partial.** History back/forward returned Chrome's
"Cannot find a next page in history" error. The model repeated the attempt and
did not produce the required final report schema, so `task_outcome:unverified`
was retained. Independent `acceptance.json` records `form_click_scroll:true`,
`history_navigation:false`, and overall `accepted:false`; the successful subset
is not presented as a fully successful combined task.

Two direct diagnostic sequences reproduced the history failure using the normal
Chrome API, including a fresh inactive owned tab navigated with browser_navigate.
The temporary diagnostic tab was closed; the original model test tab was retained.
Evidence is in `.state/history-live-navigation.json` and
`.state/history-fresh-navigation.json`. No history override, injected activation,
or disabled browser protection was used.

Chromium's implementation uses the same error for back and forward. Its history
intervention can make entries without user activation ineligible, and extension
tabs.update explicitly marks navigation as renderer-initiated. This explains the
observations consistently with browser policy; exact internal entry flags were
not read from the user's Chrome process.
[History intervention](https://chromium.googlesource.com/chromium/src/+/refs/heads/lkgr/docs/history_manipulation_intervention.md),
[tabs API implementation](https://github.com/chromium/chromium/blob/main/chrome/browser/extensions/api/tabs/tabs_api.cc).

The Python bridge now reports the precise `NO_NAVIGABLE_HISTORY` condition and
the requested direction, and the worker contract stops retries on that condition.
This improves diagnosis while preserving Chrome's actual navigation behavior.
One bounded live verification confirmed the new error code and direction against
the same owned tab; `.state/history-error-verified.json` preserves the response.
The final suite after this correction passed **124 tests**, including the two
new native-messaging transport regressions. All 19 public Markdown files and
28 shell examples passed the English-language, local-link and syntax checks.

## Repeating automated checks

The full run after the first expansion passed **all 72 tests** (2026-10-01,
18:39 PDT), including 20 runner tests and 14 browser tests. It also confirmed
that the explicit model ID, auxiliary aliases, and an unknown auxiliary name
all route to free, and that the isolated proxy does not inherit saved FCC fallbacks.

```bash
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s ~/victron/claude-harness/tests -p 'test_*.py'
```

Offline tests use mock processes, local sockets and PTYs, and the real FCC
converter. They do not use the external network or the user's interface.
Compilation and signing of the test AppKit application, Python syntax, and
dry-run commands were also checked separately.

## Worker-contract compression — 2026-10-02 23:25 UTC

`CLAUDE.md` was reduced from 20,728 to 7,681 UTF-8 bytes (62.94%).
Operation/maintenance instructions moved to `docs/MAINTENANCE.md`; runtime
implementation and selected tool catalogs did not change. An independent
semantic review checked the effective worker contract, including unchanged
per-run instructions and report/tool schemas. Its two wording corrections
were applied before final measurement.

Four paired installed-CLI cases (workspace, research, full and a narrow full
subset) all exited successfully against an inert loopback provider. No task
tools or external inference were called. Before/after task messages and tool
definitions were identical; reporting correction limits, model pinning and
scope remained present. Every request saved 13,254 wire bytes. This validates
prompt assembly and size reduction, not live task quality equivalence.

The prior source and new source, exact captured requests, hashes, measurements
and review are preserved under `../../output/claude-harness-prompt-compression/`.
See [context-budget update](CONTEXT_BUDGET.md#applied-worker-contract-compression)
for the per-profile results. No new unit tests or full-suite rerun were needed
for this documentation change.

## Capability-scoped worker context — 2026-10-03 00:50 UTC

The runner now assembles shared rules plus mandatory sections for the selected
capabilities, and records the exact append prompt and source provenance in each
private run directory. This changes runtime prompt assembly. Tool catalogs,
profile permissions, desktop locking, model routing and reporting behavior remain
unchanged. Full with Bash retains every section; browser continuation retains
browser ownership rules even with a narrowed tool selection.

The complete suite passed **331 tests in 64.719 seconds**, using the installed
FCC Python and enabling the installed-Claude fixture tests. This includes all
58 runner tests and 11 new instruction-loader tests; the three new runner tests
are part of those 58, not additional. Checks cover all nine profiles, narrow
selections, interactive/automated instructions, source integrity, invalid or
missing required files, parent-directory swaps, size bounds, exact private prompt
snapshots and matching hashes. Required-file failure is checked before creation
of run artifacts or worker execution. Python non-loopback sockets were blocked
before importing FCC/tokenizer code; Claude fixtures used isolated configuration
and explicit inert loopback endpoints. No OS-wide network sandbox is claimed.

Seven before/after installed-CLI pairs all exited successfully and made no task
tool calls. Tool definitions, task messages and requested output reserve were
identical. Dynamic instructions matched after fixture-workdir normalization.
Complete-request savings range from 5.60% for desktop to 33.79% for research;
full retains every rule and grows by 81 bytes. See the
[per-profile measurements](CONTEXT_BUDGET.md#applied-capability-scoped-instructions).

An independent agent reviewed semantic preservation, selection and failure
behavior. Two defects in an intermediate implementation were fixed before the
final suite: a misplaced loader call and parent-path symlink traversal. The final
review and additional directory-swap probes passed. Evidence, source snapshots,
the full test log and reproducible comparison checks are preserved in
`../../output/claude-harness-context-scoping/`. These checks establish assembly,
guard retention and request-size savings; they do not establish identical live
model task quality or guarantee that every future request fits a model window.

## Review follow-up — 2026-10-03

The corrected native Grok assessment did not identify a runtime defect in the
supported instruction selections. Its nonregular-file coverage recommendation
is now implemented in
`RunnerTests.test_nonregular_required_instructions_fail_without_blocking_or_launching`.
The test replaces either the shared `CLAUDE.md` or required `desktop.md` with
an actual FIFO without a writer, then a directory. Every case must return
`configuration_error`, identify the regular-file requirement, and create neither
run artifacts nor a worker invocation. Each subprocess has a five-second
deadline so a blocking FIFO open fails the test instead of hanging the suite.

All **15 focused tests passed in 1.857 seconds**: 11 instruction-loader tests,
the new runner test with four input cases, and the three existing runner tests
for missing instructions, private prompt provenance and interactive behavior.
These counts include the existing tests; they are not additional model runs.
Validation used local synthetic runner fixtures with the Python non-loopback
network guard enabled. No runtime code, instruction text, selected tools or
model routing changed, so the previously captured wire measurements remain
applicable. At this October 3 checkpoint, live task-quality equivalence and
model-aware admission remained separate validation/engineering work. The
October 5 update above implements conservative admission; general live
task-quality equivalence remains unproven.

## 2026-10-29 — REA 6.8.0 and Apple Silicon Ghidra provider

Upgraded the pinned optional REA package from 6.7.0 to **6.8.0**, refreshed its
229-operation contract, eight guide hashes, six-prompt source hashes and Node
compatibility gate. The lockfile integrity matched the published npm metadata;
`npm ls --prefix reverse --depth=0` reported only `rea-agents@6.8.0` with no
dependency errors. REA's bundled Node requirement is `^22.23.4 || ^24.22.1 ||
>=26.12.1`; the Apple Silicon Mac now uses Node 26.12.1 from the private
application-data runtime, selected by `REA_NODE_PATH` for both npm setup and
adapter launches.

Installed Eclipse Temurin JDK **21.0.13+9** and Ghidra **12.1.4** in the private
application-data engines directory. Archive SHA-256 values are recorded in
[the REA engine guide](REA_EXTENDED.md#host-readiness-checked-2026-10-29).
Ghidra 12.1.4's macOS arm64 decompiler was built from the matching source because
the official archive did not contain that native binary. REA 6.8.0 then opened
a synthetic arm64 Mach-O and returned pseudocode for its `_multiply` function.
This verifies one native analysis path without running a user or proprietary
binary; it does not establish support for every format or provider.

The complete REA-targeted test set passed **83 tests in 15.598 seconds** with
`HARNESS_TEST_REA=1`. It included the live 229-operation MCP catalog check, six
real packaged prompts, the static JavaScript fixture, provider configuration,
the REA transport, and the configured Node path's symlink and path validation.
`python3 reverse/reverse_mcp.py check` and
`python3 reverse/extended_mcp.py check` both passed. The reverse-extended MCP
profile was regenerated; `python3 bin/doctor --profile reverse-extended`
reported the profile ready after restoring its owned proxy on port 18082.

The provider inventory reports Ghidra 12.1.4 ready and Kuna 1.833 installed and
available. Kuna remains `version_unverified` on macOS because REA's recorded
real-provider verification is Linux-specific. Hopper and IDA are not installed,
so the complete four-provider matrix is not ready. These missing optional
providers do not block the Ghidra-backed path.

## 2026-10-31 — fail closed on unscoped Freebuff review

The Freebuff watcher now verifies and retains a stable report snapshot without
starting a Harness model review. Claude's built-in `Read`, `Glob` and `Grep`
tools are not constrained to the selected project by `--workdir`; automatic
review remains disabled until every read can be enforced within that project.
The state `report_ready_unreviewed` and exit code 3 for `start`/`watch` make the
saved-but-unreviewed result explicit; `status` for this state exits 0. A status
query for a `legacy_unconfined` review persists its scope warning and exits 3.
Legacy already-assigned reviews are only reconciled and are identified as
unscoped; this change does not stop an already-running legacy process.

The focused suite passed **7 tests** with
`python3 -m unittest discover -s tests -p 'test_freebuff_handoff.py' -v`.
Coverage includes prompt preparation without model dispatch, stable snapshot
retention without launching a review, direct fail-closed guards before run-ID
allocation or subprocess creation, rejection of a report state that claims a
run, active and completed legacy-run reconciliation without replay, and CLI
start/watch/status exit behavior.
`git diff --check` passed. These are local synthetic fixtures: no Freebuff
session was started and no report or project contents were sent to a model.

## 2026-11-03 — ZenMux diagnostics fixture closure

The first PR #71 offline-fixture run exposed an isolated `test_runner.py`
fixture that copied `model_health.py` without its new
`provider_error_metadata.py` dependency. The 138 related runner failures were
fixture import failures, not ZenMux response or runtime regressions. Added the
missing module to the fixture's explicit copy list. The focused runner suite
then passed **80 tests in 59.601 seconds** with the installed FCC Python 3.14.7.
`git diff --check` passed. A fresh full PR CI run is required after this fix;
the previous full run did not pass.

## 2026-11-03 — workflow resume brief and repeated-finding halt

Added host-only `coordinator-workflow brief WORKFLOW_ID`. It renders a bounded
Markdown view from the persisted workflow specification and checkpoint: goal,
acceptance criteria, phase, budgets, configured model IDs, candidate/job
references, checks/findings, completed rounds and the next safe action. It does
not load worker transcripts, advance state or dispatch a job. The brief labels
subscription usage as unmeasured and model IDs as configuration rather than
proof of independent review. Long task text is previewed at 3,072 UTF-8 bytes;
`--full-task` opts in to the complete stored task.

Code workflows now halt after a repair when a changed candidate retains the
same nonempty finding details and host-check results as the previous round.
Changed finding evidence or check results permit another bounded round. The
reason asks the parent to inspect evidence and choose a different approach; it
does not claim the task is impossible. Cancellation is rechecked when publishing
the halt, so a concurrent cancel remains terminally visible. The compact worker contract also requires
failed/blocked reports to identify checks actually run, distinguish observed
facts from hypotheses, and suggest one bounded next experiment.

Validation: all **39 coordinator-workflow tests passed in 91.452 seconds** using
the installed FCC Python. New fixtures cover read-only brief generation,
single-snapshot rendering, task-output privacy/authority wording, long-task
clipping/full-task opt-in, stopping a repeated finding after one repair,
continuing when finding evidence or failed-check output changes, and preserving
cancellation during final review. `python3 scripts/docs.py check` checked
159 Markdown files with **0 issues**; the CLI help check and `git diff --check`
passed. No live model/provider run or subscription-usage measurement was
performed. The change is pushed to `feat/workflow-resume-brief`; GitHub showed no
CI runs for the branch when checked. Merge, release and deployment remain
separate steps. The feature resumes saved coordinator workflows only; it does
not recover arbitrary decisions or transcript history from parent chats.


## Saved research profiles and host observations — 2026-11-07

Three bounded FCC CLI trials used only saved `watchlist_brief` and
`forecast_quality` reads against the existing SSH service, with no new forecast.
Both North trials and the Lightning trial lost required information in model
summaries despite reporting success. The failures differed: generic summary,
missing targets/caveats and lost percent units/UTC offsets. These observations
are not an upstream-identity attestation or a reliability benchmark.

The host projection replays the actual linked tool responses, preserves joint-valid
counts/quantiles and original timestamp precision/offsets, and marks naive times
as timezone-unspecified. Coordinator results rederive it from the transcript;
forged stored host blobs are ignored. The model report and independent acceptance
are unchanged. Independent review found and reproduced global-ID/role ambiguity,
post-scaling overflow and FIFO blocking; regression fixtures cover the corrections.

Broader qualification also exposed an outdated artifact interpreter (`pypdf`
6.21.2 versus the reviewed 6.21.4 minimum) and the existing Reach cancellation
fixture's delayed marker. That marker alone did not prove a process survived
cancellation: its timer started before readiness and the cancel request. The
fixture now identifies a blocked descendant through a private Unix socket and
nonce/PID/process-group handshake, checks that it is live before cancellation,
and requires EOF within the previous cleanup allowance. An uncancelled positive
control releases it and observes its marker. Production cancellation behavior and
timeouts are unchanged; the historical failure's exact timing cause remains unknown.

Native fixtures run separately without FCC; live native-Claude authentication,
new inference, shared-parent refresh and general provider reliability are separate
acceptance boundaries. See [Kronos qualification](KRONOS.md#qualification-boundaries).

Final frozen-code qualification on Python 3.14.7 passed 1,665 native cases with
nine optional skips (1,656 passes) in a fresh environment without FCC, and 3,270
FCC cases with 28 optional skips (3,242 passes) in a compatible isolated environment.
The latter used the declared pypdf 6.21.4 minimum; the shared installation was not
modified to obtain that result. Installed-Claude catalog, real LibreOffice/REA and
Serena checks remain separately scoped where skipped. Both completed runs recorded
an unchanged staged source fingerprint. Documentation was checked separately.
