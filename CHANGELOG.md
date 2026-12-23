# Changelog

This file records source changes and operator impact. Unreleased entries are
not a claim that `main`, another installation or a running process already has
the changes. See [installation and upgrades](docs/INSTALLATION.md),
[verification records](docs/VALIDATION.md) and
[publishing](docs/DEVELOPMENT.md) for the corresponding workflows.

## Unreleased — worker contract renamed to `WORKER_CONTRACT.md`

- The shared worker contract at the harness root is now
  [`WORKER_CONTRACT.md`](WORKER_CONTRACT.md). Its bytes are unchanged; only the
  name moves, because `CLAUDE.md` is agent configuration and no repository should
  publish that name. Container images and the confirm/PR-repair launchers ship the
  new name.
- An installation that still carries `CLAUDE.md` at its root keeps working: the
  loader reads both names, prefers `WORKER_CONTRACT.md`, and warns once on stderr
  when both are present instead of choosing silently. The fallback stays until the
  oldest release this harness supports predates the rename; the condition and the
  removal steps sit next to the constant that implements it in
  `lib/worker_instructions.py`.

## Unreleased — PR repair sessions in Workbench

- PR-repair workers now retain a bounded, explicitly private/untrusted session
  capture (`session.json`) next to their result and upload it to the controller
  through `POST /tasks/{id}/session`. The shared raw transcript budget is 2 MiB
  across up to 12 runs, each trace is scanned up to 16 MiB, and retained
  head/tail slices are base64-encoded with explicit hashes, offsets and
  truncation markers. A session upload failure does not block the result.
- The controller stores validated sessions idempotently and exposes a
  dashboard-token-protected read-only feed at `/dashboard/v1/attempts` and
  `/dashboard/v1/attempts/{task_id}/session`, linking each attempt to its PR and
  attempt round. Workbench adds owner-authenticated proxy routes, an optional
  `pr_repair` configuration block, and a PR repair runs panel that renders
  untrusted transcripts as inert text with truncation warnings. Deployment
  manifests add the Workbench ingress rule and an optional token Secret mount;
  setup is documented in `docs/PR_REPAIR.md` and `docs/WORKBENCH_K3S.md`.

## Unreleased — Workbench in a Kubernetes pod

- Workbench `config.json` accepts an optional exact HTTPS `public_origin` for a
  reverse proxy that preserves `Host` and sends `X-Forwarded-Proto: https`.
  Proxy requests use the Secure `__Host-harness_workbench` cookie and a separate
  audience; the public mode refuses `/api/open-ticket` and listens on
  `0.0.0.0:18787` only when a public origin is configured.
- Added the Workbench image template (`containers/workbench`) with mandatory
  digest/checksum pins, a non-root runtime, the built UI and Claude CLI, plus
  `deployments/workbench` manifests for a single-owner Pod, ReadWriteOnce state
  PVC, init state preparation, probes, Service and optional HTTPS ingress.
  Setup, port-forward, reverse-proxy and recovery steps are in
  `docs/WORKBENCH_K3S.md`.

## Unreleased — Captain panel in Workbench

- Workbench now has a Captains panel: a form for a goal, acceptance criteria,
  optional model route and explicit limits; a detail view of state, phase, steps
  and recorded decisions; and Run/Cancel actions. All actions call the same
  `bin/coordinator-captain` CLI (`create`, `status`, `list`, `cancel`, `run`).
  Browser-created captains are read-only (`allow_code: false`, no host checks);
  code steps with host checks stay in the CLI.
- The coordinator pool is selected by the optional `coordinator_state_dir` field
  in the Workbench `config.json`; newly initialized configs set it to
  `<harness>/.state/coordinator`. Without it, or with a missing or unreadable
  pool, the Captains panel reports that it is off. Acceptance stays with the
  owner.

## Unreleased — System-role message compatibility

- The FCC proxy now moves `system`-role entries out of `messages` and appends
  their blocks to the top-level system prompt before the reviewed converter
  runs. Current Claude CLI versions put the environment block, and hook output,
  in a `system`-role message, and FCC 6.19.81 accepts only user and assistant
  roles there, so every FCC worker request was refused with a content-free
  conversion error. The text is kept, not dropped; only the role changes.

## Unreleased — Bounded captain loop

- `bin/coordinator-captain` turns one host-authored goal into a small plan and
  dispatches its steps from the coordinator pool. A read-only planner job
  proposes `read` and `code` steps with dependencies; the captain validates the
  plan (exact fields, unique IDs, acyclic dependencies, byte and count bounds)
  and rejects it without repair. `read` steps become ordinary read jobs and
  `code` steps become existing code workflows with host checks and independent
  review.
- After each terminal step a bounded decider job receives compact evidence and
  returns one validated decision: `continue`, `retry`, `replan`, `ask_host` or
  `finish`. Model text never selects argv, tools, models, paths or budgets.
- Job charging is conservative and happens before dispatch: one job for the
  planner, one per read step, one per decision and four per code step. A
  per-captain `advance.lock` lease serializes drivers, and every submission
  intent is recoverable by its idempotency key after a lost acknowledgement.
- Limits are explicit: the captain never records acceptance, merges, pushes or
  deploys; `ready_for_review` is its strongest state. Uncertain work stops the
  captain and is never replayed, only one step runs at a time, and the parent
  MCP catalog stays at five tools. See [the captain guide](docs/CAPTAIN.md).

## Unreleased — Comment-triggered repair

- Setting `comment_trigger_required: true` in repair policy gates repair dispatch
  on an unresolved review/issue thread from a trusted actor
  (`4alvit`, `californiantiramisu`, `coderabbitai[bot]`) containing a trigger word
  (`repair`, `fix`, `harness`, `@coderabbitai`). Comment text is never executed;
  it only gates whether the bounded repair controller may start an episode on a
  failed eligible PR. Trigger threads are fetched only for failed PRs without a
  recorded trigger, bound to the head SHA, and marked resolved on successful
  publication. With `comment_trigger_required: false` (default) behavior is
  unchanged: the controller dispatches repairs autonomously on failed eligible
  PRs. Omitting the option leaves it out of the validated policy, so existing
  policy digests and immutable Task payloads are unchanged; `priority_repositories`
  and `coderabbit_claims` follow the same rule.

## Unreleased — PR repair contract restored

- Repair policy keeps the documented fail-closed and identity contracts:
  an unbound, required, product, stale or unknown metadata cancellation keeps
  `ci_state` at `unknown` even when an unrelated check failed; unknown
  conditional or live-Actions scope is never promoted to `failed`; a `held` or
  `exhausted` episode stays closed when CI later turns red; `budget_exhausted`
  stops the tick without advancing the durable scan cursor past an unprocessed
  PR; and a `PR Repair Stopped` notice is only sent when the stored episode still
  matches the action's terminal status and round. `max_rounds` remains bounded
  to 1–3 so dispatched tasks satisfy the worker's validated budget.
- The REA clean-install guard now checks the reviewed 6.9.0 closure
  (package-local `zod` 4.6.6 and `frida` 17.23.2, root `minimatch` at the
  declared override) with the other root overrides still declared.

## Unreleased — FCC 6.19.81 compatibility

- Pin FCC to reviewed commit `fd1879d08f12abce3dfb5d7e0a1372feca2497af`
  (upstream tag `v6.19.81`) with a verified archive checksum and Python
  3.14.10. Adapt the harness adapters to the upstream provider runtime:
  history-cache-aware runtime/provider factories, the four-argument
  OpenRouter provider loader, `ApiServices.integrations`, per-provider
  settings, retry-delay relocation, and transport-level endpoint context for
  temporary models. Refresh the vision converter pins and web helper hashes.

## Unreleased — Telegram notice for behind-branch updates

- An issued branch update (rebase onto the latest base) now also enqueues a
  Telegram notification when delivery is configured: PR title, link and head
  branch, keyed idempotently by the pre-update head SHA and only sent when the
  tick observation matches the action. Repair-completion notices are
  unchanged.

## Unreleased — Telegram notices for started and stopped repair attempts

- Telegram delivery now also reports repair attempts that do not publish:
  `PR Repair Started` on each dispatch (attempt number, failing checks) and
  `PR Repair Stopped` when an attempt terminates without publication
  (worker rejected/failed, evidence or CI changed, preflight rejected,
  cancelled stale task, round limit exhausted), with the terminal status and
  host reason code. Both are idempotent per head/round and cross-checked
  against the tick observation and stored episode; worker prose is never
  included. Previously only successful publications and branch updates
  notified, so failed attempts were invisible in the chat.

## Unreleased — behind-branch updates sweep during inventory

- The repair tick now attempts behind-branch updates during the inventory
  scan: each open PR in a scanned repository gets one cheap pull read, and
  eligible behind PRs are updated immediately without consuming a
  deep-observation slot. The deep path still checks queued PRs, so a behind
  PR updates in the first tick whose scan reaches its repository instead of
  waiting for its turn in the bounded observation queue.

## Unreleased — behind PRs no longer fail actions-evidence binding

- Optional actions evidence required `pull.base.sha` to equal the live base
  target. GitHub's REST `base.sha` lags the live tip exactly for behind PRs,
  so `observe()` raised on every attempt, the PR sat in permanent read
  backoff, and the behind-branch update never fired. The pull binding now
  requires only a well-formed base SHA; the live target stays bound by the
  default-ref snapshot and merge-parent checks.

## Unreleased — update behind Renovate branches too

- Behind-branch updates no longer skip `renovate/` branches: a dependency PR
  whose Renovate configuration does not rebase on its own now gets the same
  base update and CI rerun as any other eligible PR, with the usual Telegram
  notice.

## Unreleased — update behind PR branches without repair dispatch

- When an eligible open PR is behind its base branch, the repair controller
  now asks GitHub to update the branch instead of starting a repair episode.
  The update restarts CI against the current base; a red result on the merged
  head then engages the existing bounded repair flow. Held, ineligible,
  Renovate-owned and actively-repaired PRs are skipped, `apply: false` never
  updates, repeats are throttled by `backoff_seconds`, and failures are
  recorded without breaking the tick scan. See
  [Branch updates for behind PRs](docs/PR_REPAIR.md#branch-updates-for-behind-prs).

## Unreleased — optional saved research scenarios

- Add explicit `kronos` and `kronos-forecast` profiles for the existing SSH
  research service, with coordinator capability metadata and native/FCC routing.
  Default setup and `full` do not inherit them. Saved-result reads explicitly
  deny `forecast`; new inference requires a separate direct request and capacity.
- Add conditional reporting instructions for joint-valid OHLCVA populations,
  timestamp precision, unmeasured outcome quality and compact numeric summaries.
  A model's successful self-report is not independent acceptance.
- Derive a separate bounded host observation report from linked saved MCP
  responses, preserving percent units and timestamp offsets without rewriting
  the model report or granting independent acceptance.
- Document setup, SSH prerequisites, deadlines, existing HA access and the
  separation between saved reads, new inference and shared-parent installation.

## Unreleased — deterministic cancellation evidence

- Strengthen the public-research subprocess fixture with an identified,
  release-gated descendant and a positive control. Observe socket EOF after
  cancellation instead of attributing a pre-request timed marker to a surviving
  process. Preserve the original cancellation responses, cleanup checks and
  timeout allowances; no production cancellation behavior changes.

## Unreleased — workflow resume briefs and stalled-review stop

- Add a host-only, read-only `coordinator-workflow brief` command that renders
  the saved task, acceptance criteria, current checkpoint, configured model IDs,
  review findings, harness budgets and next safe action without reading worker
  transcripts or starting work. Long tasks are clipped unless `--full-task` is
  explicitly requested. Provider subscription usage is clearly marked unknown.
- Halt a code workflow after a repair when a changed candidate still has the
  same full nonempty finding details and unchanged host-check results. The
  parent receives the evidence and can choose a new approach; this indicates
  stagnation, not impossibility. Check comparison includes exit code, reason and
  retained output fingerprint; changed evidence or diagnostics allow another
  bounded round.
- Tighten the compact worker contract: a blocked/failing conclusion must list
  checks actually run, separate observations from hypotheses and name one
  bounded next experiment. No repeated failed attempt is allowed unchanged.

## Unreleased — compact product showcase skill

- Add an opt-in `product-showcase` workflow for illustrative product UI stills
  and short React/CSS demos. It reuses the project's stack and distinguishes
  staged visuals from real product interactions and visual checks.
- Ignore paths matching `A*S.md` in this source checkout.

## Unreleased — cold-start budget for browser scope checks

- Give the private browser scope gate up to 10 minutes to provision its pinned
  Node 22 runtime on a cold runner. The gate keeps all existing coverage checks;
  the browser acceptance timeout and selected targets do not change.

## Unreleased — release-candidate source bundles

- Extend the signed source-bundle workflow to accept `-rc.N` versions and label
  their manifests as `release-candidate`. RC publication still requires review,
  merge to `main`, and required CI on the exact source commit.

## Unreleased — stable source release bundles

- Extend the deterministic source packager and verifier to accept plain stable
  semantic versions and label manifests as `stable-release`. Stable publishing
  requires the exact merged, CI-qualified commit from the final accepted RC.

## Unreleased — bounded ZenMux promotion route

- Add a fixed, six-day FCC lease for ZenMux DeepSeek V4.1 Flash 1017. It can
  take priority for all supported profiles when no model is pinned; native
  Claude, local inference and explicit per-run model selections are unchanged.
- Require the operator to attest to the ZenMux API key's per-key Credit Limit
  before enabling a lease. The route window itself is not a spend limit; check
  the token-pack balance and actual Gift Center expiry before activation.
- Permit at most two exact-free OpenRouter fallbacks after a known connection
  failure or selected HTTP statuses. Re-project the in-memory FCC Messages
  request with OpenRouter's own installed profile and re-check each model's
  live price, parameters, image support, context and output capacity. A header
  timeout, 2xx response, partial stream or uncertain cleanup never triggers a
  retry. Never replay a Harness task or use a paid fallback.
- Add protected scalar routing observations, focused synthetic tests, a
  standalone operator guide and an accessible route/timeline SVG. ZenMux and
  OpenRouter API keys remain in private provider configuration and outside
  lease/release state. Publishing source does not activate a lease; local and
  K3s deployment status are handled separately.
- Document 403 access-denied recovery, the difference between key authorization
  and Credit Limit, and that key formats may change. Health diagnostics now
  expose bounded temporary-route fallback attempts and outcome codes without
  logging provider error bodies. New coordinator workflow defaults now honor
  active FCC model preferences unless a model is explicitly pinned. The model
  readiness probe uses agent-style automatic tool choice for better provider
  compatibility while still requiring a verified synthetic tool round-trip.
- Surface the sanitized upstream error type/parameter fields and bounded
  ZenMux request ID in `bin/models health`; `access_denied` can now be
  distinguished from the guarded local HTTP 400 without retaining arbitrary
  provider messages.
- Preserve verified response EOF when a client drains the remaining stream
  before closing its original iterator. Stream byte counts and early-close
  diagnostics remain distinct; offline transport fixtures consume bytes once.
- Keep the isolated runner fixture's copied runtime modules complete when
  `model_health.py` imports the new bounded-error metadata helper.

## Unreleased — REA dependency security fixes

- Override the vulnerable transitive `glob` and `minimatch` copies in the
  optional REA runtime with patched `glob@14.0.2` and `minimatch@11.0.1`.
  This addresses [GHSA-3g3m-2fjr-6pw4](https://github.com/isaacs/node-glob/security/advisories/GHSA-3g3m-2fjr-6pw4)
  and [GHSA-g3hv-75wg-m249](https://github.com/isaacs/minimatch/security/advisories/GHSA-g3hv-75wg-m249).
  Keep the exact versions in `reverse/package.json` overrides and lockfile so
  clean REA runtime installs receive the fixes.

## Unreleased — evidence-bounded AceStream protocol study

- Add an opt-in `acestream-study` recipe/profile that pins Ghidra per target and
  an inner REA operation allowlist for static binary analysis and offline
  capture inspection. The narrower allowlist intersects the local
  REA policy and cannot widen it. `doctor` gates readiness on Ghidra 12.1.x and
  REA's Java/decompiler checks.
- Restore REA 6.8's optional Frida dependency tree in the npm lock so clean
  installs resolve the published package graph. Setup still skips npm scripts;
  Frida native operations are explicitly marked unavailable until separately
  provisioned, and the AceStream profile does not expose them.
- Document a finite protocol-coverage report and a copy/paste handoff for
  independent AceProxy review. Keep observations, inferences and unknowns
  separate; the workflow does not claim exhaustive coverage or implement a proxy.
- Document Freebuff's manual-only status. Harness does not launch or automate
  Freebuff because its CLI/Desktop integration is not verified. Its published
  terms, effective November 12, 2026, separately require human presence and
  prohibit third-party automation of free access without written permission.
  The guide records the future effective date, the unclear paid-plan scope, and
  why the official Codebuff SDK is not a live Freebuff session adapter.
- Add `bin/freebuff-handoff` for an operator-mediated prompt/file workflow: save
  and copy the complete prompt, notify through Telegram or a persistent macOS
  dialog, wait for a private report with its exact final marker and stable
  contents, and capture a hash-verified private snapshot. Automatic follow-up
  model review stays disabled until file reads can be confined to the selected
  project; the report remains explicitly unreviewed. The helper never pastes
  into Freebuff or submits a request; it serializes completion/cancel
  transitions and will not replay an uncertain legacy review.

## Unreleased — bounded free-model request failover

- Build a task-budget-aware pool from the fresh exact-free catalog and expose
  eligible routes in `bin/models list` without probing them. Use that pool only
  with explicit `auto-free`; if a profile's implicit default disappears, fail
  closed rather than silently choosing another upstream. Explicit routes remain
  pinned.
- On eligible FCC chat requests, cap OpenRouter routing at zero price, disable
  provider fallback, and try up to three additional exact `:free` model IDs only
  after confirmed pre-response transient failures. Record model attempts and
  outcomes; never replay a task or tool action.
- Preserve cancellation instead of translating it into a failover result, close
  only the request-owned transport, and reject malformed route-plan bounds.

## Unreleased — opt-in free-model rotation for independent runs

- Add `--model auto-free` and coordinator `model="auto-free"` to assign one
  eligible exact-free route per independent run using a locked, private,
  round-robin state file. Preserve North and other profile defaults.
- Filter assignments by fresh catalog provenance, exact-zero prices, text/tool
  support, required image modality, and advertised context/output capacity. Keep
  each assigned route fixed for its run except the existing bounded pre-response
  failover; expose the requested policy and selected model in job summaries.
- Report the difference between the broader small-request catalog and the
  smaller set that supports the default output budget; no model is live-probed
  or ranked for quality, privacy, or provider identity by assignment.

## Unreleased — browser navigation and failure diagnostics

- Suspend the pending workspace-state read, polling and terminal reconnection when a supported
  cross-document navigation begins or the page leaves. Resume after a cancelled
  navigation or page restoration without letting an older cancellation resume a
  newer departure. Panel reads and submitted host actions retain their existing
  semantics.
- Keep language-persistence browser fixtures independent of the background poll
  clock while retaining their real reload and page-error assertions; exercise
  polling and navigation lifecycle in separate scenarios.
- Preserve bounded nested causes in browser test reports so an after-hook
  failure identifies its original error instead of hiding it behind a generic
  cleanup message. Failed cleanup continues to reject qualification.

## Unreleased — inventory completion and recovery

- Close the scheduler's unfinished selection cursor before executing a task.
  This prevents a read-only inventory selected ahead of a review backlog from
  blocking its own completion transaction with `database is locked`.
- Add operator-only `reconcile-github-readonly` for the latest stopped uncertain
  inventory. Require private stop evidence, an idle execution lease and all
  mutation permissions disabled. Preserve the original uncertain outcome and
  require explicit resume for a new occurrence.
- Send one durable source-health notice instead of a second generic completion
  notice for that exact source failure. Preserve concrete GitHub findings,
  social events and historical notification decisions. Explain read-only
  collection failures without implying that a GitHub write occurred.

## Unreleased — historical coordinator result compatibility

- Return retained results whose legacy request lacks `selected_model`, reporting
  that provenance as `null` (unknown). Preserve original request bytes and
  fingerprints without rewriting history, inferring a model or replaying work;
  execution-time model validation remains strict.

## Unreleased — CI qualification isolation

- Separate test concurrency by workflow, event and ref so scheduled runs cannot
  cancel active or pending push/manual qualification. Continue cancelling
  superseded runs of the same pull request; other events do not preempt running
  work. Same-event queues still retain only the latest pending run.
- Add offline admission regressions against the actual workflow scalars and
  document that reruns of older revisions retain their original workflow policy.

## Unreleased — dated GitHub reviews and source health

- Defer dependent model reviews when inventory is stopped, expired, missing or
  unpaired with its report; keep inventory refreshes and unrelated schedules
  eligible without consuming review attempts or changing manual pauses.
- Recheck source health after interrupted-attempt recovery, reject malformed
  inventory containers before materialization, and start the FCC proxy only for
  a selected FCC attempt within its deadline. GitHub and native tasks do not
  depend on that proxy preparation.
- Add opt-in `triage-v3`: observation dates, PR/default-branch relevance,
  distinct unrequested scanning and concise, evidence-bound next actions.
- Retain issue IDs and CI trigger/timing context without reannouncing historical
  failures when a baseline gains the new fields.
- Persist one notification per source-health transition, with an exact local
  inspection command, durable enqueue recovery and silent healthy transitions.
- Add host-owned action-only notifications for a separate mutation schedule;
  keep observation delivery with the independent inventory source. Retain scan
  tool/revision context and prioritize its bounded rows by security severity.
- Document independent fleet audit, current-head validation and safe separation
  of observation from maintenance writes.

## Recurring review recovery and clearer alerts

- Explain new factory-review failures with host-owned reasons, attempt counts,
  retry state and an exact local occurrence-inspection command. Preserve the
  final attempt's reason when the occurrence exhausts its budget.
- Group recognized matching worker/connection stop failures across repositories
  into one notice per hour, with a private durable journal of fixed occurrence
  decisions and notice bytes. Keep successful reviews and intermediate retries
  quiet, preserve historical notices, and retain genuine inventory alerts.
- Allow at most three inspection attempts per process-group check within the
  existing eight-second cleanup deadline. Retry liveness sealing once only for lock
  contention, preserving run identity and positive closure requirements.
  Retain detailed cleanup errors and the original result before an override.
- Record closure for locally rejected FCC responses only when transport evidence
  confirms that no request was dispatched; dispatched requests still require
  verified resource cleanup. Preserve uncertain historical results and require
  explicit stop verification before model-only reconciliation and new work.
- Document exact occurrence inspection, bounded closed-only model retries and
  backups that preserve both alert reservations and Telegram delivery state.

## Unreleased — installed dependency checks

- Report and enforce the reviewed Pillow 13.0.0 / pypdf 6.21.4 baseline before
  document/image operations. Keep protocol discovery and stdlib diagrams
  available without optional document packages.
- Make artifact diagnostics and their MCP handshake use the selected profile's
  interpreter and environment; a patched lockfile is not an installed update.
- Override the optional REA runtime's Zod dependency to 4.6.6 and qualify its
  ordinary schemas and protocol metadata separately from the upstream version.
- Apply a hash-pinned Pillow 13.0.0 wheel overlay to the optional ARTEMIS
  installation; preserve its upstream lock and refuse legacy unpatched runtime
  receipts. Installation now requires an explicit verified `--pillow-wheel`.
- Document explicit artifact interpreter selection and drained shared-runtime
  updates. Preserve Codex's bundled environment and distinguish rollback copies
  from approved environments for processing new inputs.

## Unreleased — stable desktop policy fixtures

- Keep the synthetic client open until expected replies arrive, instead of
  accidentally starting transport shutdown during native startup. Preserve
  production deadlines and add a delayed-start regression.

## Unreleased — dependency compatibility updates

- Update optional test/runtime pins to Pillow 13.0.0 and pypdf 6.21.4, and the
  reverse adapter's transitive fast-uri package to 3.1.9. Keep REA, Ajv and the
  ARTEMIS upstream revision unchanged; the separate reviewed Pillow overlay
  updates its managed Python runtime.
- Add real PDF and PNG boundary regressions. Record the isolated Python install
  and differential offline npm qualification, including fresh-install limits.

## Unreleased — working-screen clarity and optional interface review

- Keep the workspace heading and main actions before the attention queue.
  Match attention counts to the selected scope and describe empty retained
  job views without inferring the project's complete history.
- Show the last successful Workbench snapshot time and stale state after
  refresh failures, preserving the last useful observation.
- Add an explicitly selected, compact `app-interface-review` workflow with
  production-build checks, responsive states and bounded independent review.

## Unreleased — architecture checks and explicit project learning

- Add static checks for selected pure/native/browser import boundaries.
- Add a bounded read-only context-observation command, distinguishing completed
  provider reports from stale, estimated, aggregate or missing measurements.
- Add an optional read-only project-onboarding recipe and compact skill. Normal
  coding tasks do not become lessons, and answers never become trusted memory
  automatically. Preserve default tools, budgets and initial UI JavaScript.

## Unreleased — approved visual assets and optional media jobs

- Add local approved palette, typography and logo slots with revisions,
  dependency tracking and deterministic SVG source checks. Keep rendered
  visual review separate from source checks.
- Add an opt-in operator Higgsfield adapter for quotes, explicit credit budgets,
  durable submission state and polling without automatic replay. Response
  mappings require review; offline fixtures do not prove live compatibility.
- Add a compact skill, English references, a five-language local example,
  translated README entry points and a static SVG diagram. No default worker
  tool, Workbench JavaScript or mandatory package is added.

## Unreleased — bounded headless test logs

- Stream headless fixture stdout/stderr to an owned 8 MiB temporary log instead
  of accumulating an unlimited subprocess buffer. Keep the 120-second deadline
  and fail on output overflow with a retained raw-log path and bounded tail.
- Stop the owned process group on timeout/overflow and abnormal leader exit,
  including silent descendants and inherited-pipe hangs. Observe exit without
  reaping until group cleanup; retain cleanup errors and refuse group signaling
  if ownership cannot be verified. Remove successful logs; retain failure logs.
  Handle SIGTERM and Ctrl-C through the same cleanup, retaining cancellation
  diagnostics and the original signal outcome.
  This does not change runtime code, the browser matrix or measured Pod limits.

## Unreleased — focused input budgets and report correction hints

- Add optional `harness-source-audit prepare --max-input-bytes`, counting exact
  UTF-8 source, manifest and prior-report bytes before creating a package.
  Preserve the 2 MiB default and reject excess without truncating evidence.
- Add fixed field/rule hints to recognized report-argument errors, instructing
  workers to preserve facts without replaying actions. Keep existing correction
  limits, integrity checks and exclusive writes. Successful responses and tool
  schemas are unchanged.
- Record the [24 October daily and weekly upstream review](docs/UPSTREAM_REVIEW_2026_10_24.md),
  selected adaptations and limits. Add no dependencies or JavaScript.

## Unreleased — optional Browsentic

- Add an explicit native/FCC browser profile with seven text tools, filtered MCP access, bounded calls/results and no automatic replay after ambiguous failures.
- Keep default/full profiles and Workbench JavaScript unchanged; coordinate harness browser workers through the existing desktop lock.
- Add optional direct npm installation, offline readiness, synthetic protocol/profile tests and an illustrated [operator guide](docs/BROWSENTIC.md). Browser pairing and live qualification remain separate.

## Unreleased — recurring maintenance and Telegram

- Validate browser acceptance against the actual registered Node test plan,
  replacing an obsolete 20-scenario assertion that rejected the current
  34-scenario suite. Preserve completion, failure, skip and runtime checks.
- Add opt-in compact repository triage with immutable full-source receipts,
  separate failure/cancellation/skipping counts and host-verified observations
  in automatic notices. Unknown scanning remains unknown. Keep model advice in
  the retained draft until separate review rather than republishing unverified
  conclusions in Telegram.
- Allow uncertain Telegram notices to be superseded by an API-acknowledged
  summary for the same recipient, preserving original uncertainty and history.
- Add a read-only backup planner that verifies narrow reproducible exclusions
  and records restoration sources instead of copying every model and cache.
- Prepare bounded source audits from explicitly selected tracked files, with
  source hashes, read-only model retries and a separate second-review package.
- Add persistent recurring host jobs with per-occurrence budgets, frozen input
  snapshots, explicit model chains, bounded retry delays and uncertainty stops.
- Add macOS launchd and Linux user-systemd timer installation without adding
  default worker context, JavaScript or a runtime dependency.
- Observe GitHub repository/issue/CI/security state and star/fork/follower changes;
  optionally approve and merge verified same-source Renovate pin updates with
  current revision, check and review gates.
- Add private, durable Telegram delivery with deduplication, confirmed message
  IDs, rate-limit backoff and separate recovery for uncertain sends.
- Verify owned process-group cleanup for runners carrying lifetime leases;
  test actual native-runner completion and model switching with local fixtures.
- Record actual ordinary OpenRouter stream closure before permitting retries;
  retain uncertain occurrences and explicit host stop-verification receipts.
- See [recurring tasks](docs/RECURRING_TASKS.md),
  [GitHub maintenance](docs/GITHUB_MAINTENANCE.md) and [Telegram](docs/TELEGRAM.md).

## 0.1.0-beta.4 — source preview preparation (2026-10-24)

- Collect the reviewed changes below in a versioned source preview, with a
  separate-checkout operator guide, offline catalog examples and explicit
  asset verification and rollback instructions. See the
  [beta.4 guide](docs/releases/0.1.0-beta.4.md).
- Isolate each invalid-instruction fixture in its own fresh workspace while
  retaining the five-second timeout and all rejection checks. Wait for owned
  iframe readiness in browser fixtures while asserting pre-load origin refusal
  and stale-target rejection.
- Document diagnosis of parked ARC pools, resource requests and shared quota,
  including the need for fresh checks on stacked PRs after capacity recovers.
- This record does not assert publication, merge or installation. The final
  release notes identify the exact source and extracted-artifact results;
  required remote CI remains a separate qualification gate.

## Unreleased — provider candidate discovery

- Add a standalone, standard-library provider candidate catalog with readable
  terminal output, bounded JSON inspection and exact source provenance.
- Keep imported entries separate from approved runtime routes. Catalog reads
  require no account or model call; a candidate cannot change defaults, install
  a temporary preference or authorize inference.
- Bundle reviewed CC0 catalog data and support explicitly pinned updates with
  a required SHA-256. Retain quota/capacity descriptions as unverified claims.
- Document qualification, troubleshooting and source maintenance with generated
  SVG diagrams and an inventory chart. See [provider candidates](docs/PROVIDER_CANDIDATES.md).

## Unreleased — compact browser observations and stronger action identity

- Bind headless actions to the exact observed document and DOM nodes. Reject
  identical replacements and same-URL document/frame reloads before dispatch;
  release retained references when observations are replaced or consumed.
- Add an optional interactive viewport snapshot to the Chrome extension, with
  explicit operation choices and bounded text while retaining full-mode reading.
- Check target context and occlusion before browser actions; observe bounded
  combobox readiness without replaying input or treating a timeout as success.
- Keep independent task acceptance, exact site scope and normal model routing.
  No new runtime dependencies or Workbench JavaScript are introduced. See
  [browser efficiency](docs/BROWSER_EFFICIENCY.md) for usage and measured limits.

## Unreleased — local GGUF replacement and focused upstream adoption

- Add a pinned local GGUF import with progress output, exact artifact and template
  checks, atomic model selection and a verified rollback record. Keep the
  `--model local` route explicit and preserve the original model weights.
- Diagnose consecutive identical evidence responses using verified receipts;
  show the counters with `bin/harness-console evidence --run RUN_ID` without
  changing task acceptance, automatic retries or worker context.
- Add an optional pinned scrcpy installer and bounded `view`/`control` commands
  with explicit device selection. Document DeepSeek Harness adoption and the
  separate, optional dsh-pet companion assessment.
- Show unavailable telemetry explicitly instead of false zero activity in the
  terminal console when a run has no liveness receipt.
- Add no JavaScript or default worker tools. A dsh-pet bridge is a documented
  proposal, not an installed or implemented integration.

## Unreleased — Workbench task progress and quiet observation

- Add a lazy task progress panel with host-derived stages, next actions and
  links to blocking jobs, while keeping reports separate from owner acceptance.
- Replace premature review badges on jobs without a report with their actual
  report availability. Withdraw guidance when current observations fail.
- Refresh active work and open inspectors responsively, back off idle or
  disconnected views, and pause hidden-tab polling without replaying tasks.
- Withdraw guidance immediately on browser offline events, reject responses
  started before the disconnect, and require fresh detail before showing
  guidance for a cached task opened while disconnected. Treat idle running
  VMs like idle terminals instead of forcing active-rate metadata polling.
- Keep guidance in all five interface languages and document the independent
  adaptation of Harness Studio's task cards and quiet-observation principles.

## Unreleased — terminal console and bounded retry attempts

- Preserve failed cleanup as an unverified terminal outcome, bound local
  process inspection, and leave time for the report worker to stop. Show
  missing or inconsistent final results explicitly in the console with existing
  diagnostic paths, including historical runs that never wrote a result.
- Reserve part of the existing time, turn and dispatch budget for one report-only
  completion from verified source reads. Keep the original failure immutable,
  validate citations independently, and display a separate `reported` outcome
  without promoting it to task acceptance.
- Track cancellation before response headers and non-success HTTP cleanup using
  per-request owned temporary transports. Await local cleanup before sealing its
  receipt; preserve uncertainty after close failure or interruption.
- Add a live terminal console for read-only FCC tasks and observation of existing
  native/FCC runs. Show attempts, remaining time, content-free activity, reports
  and stop reasons; keep model output separate from independent acceptance.
- Add an explicit per-attempt timeout and up to three retries within one shared
  time/tool/model budget. Verify local closure and frozen inputs before retrying
  an eligible timeout. Preserve the low-level controller's zero-retry default.
- Record wall-clock timeout provenance, preserve failed-attempt evidence, and
  document cancellation, concise task design and a synthetic review example.
- Reconcile delayed local close receipts within the existing deadline; show
  closure pending separately from confirmed closure and cancellation.

## Unreleased — bounded strategy experiments

- Add an optional host CLI to compare an unchanged baseline and reviewed
  strategy variants through existing implementation/check/review workflows.
  Pin the source commit, acceptance criteria, configured models, tool ceilings
  and selected skill hashes; retain failed trials and bounded job reservations.
- Keep baseline and insufficient-evidence decisions available. Compositions
  receive their own trials, and selection references every attempted trial.
  Selection does not install instructions or certify independent acceptance.
- Add verification-only reuse of check receipts under their lease, preventing
  disappeared evidence from triggering command replay during review/selection.
- Preserve existing workflow and campaign fingerprints when the new source and
  skill fields retain their historical defaults, including pending-child recovery.
- Provide a reproducible native Claude tariff-window fixture, documentation,
  a static SVG and navigation in all five supported documentation languages.
  The feature adds no dependencies, frontend JavaScript or startup MCP tools.

## Unreleased — temporary model routes

- Add finite, profile-scoped FCC route preferences for the reviewed Ollama
  MiniMax M3.1 Flash promotion and explicitly selected zero-price OpenRouter
  models. Normal aliases, explicit model selections, direct native Claude and
  local inference keep their existing routing contracts.
- Bind each temporary selector to its model, expiry and other immutable lease
  fields. Recheck the lease before dispatch and while reading responses;
  expired or disabled pinned requests stop without a silent provider switch.
- Recheck OpenRouter catalog prices at each temporary dispatch and send
  explicit zero-price provider constraints with provider fallback disabled.
  Leave persistent FCC defaults and credentials unchanged.
- Request low reasoning effort for the exact temporary Ollama MiniMax M3.1
  Flash route in conversion, admission preview and final transport, retaining
  thinking and tool history within the existing context/output limits.
  Record requested and outgoing effort separately from provider compliance.
  Correct the earlier documentation claim that this always-thinking model
  could be made non-thinking through Claude CLI settings.
- Add the opt-in experimental Ollama `reasoning` capacity preset: 131,072
  context tokens, 8,192 output tokens and a 90-second response-header
  deadline. Keep the conservative default, existing lease identities,
  OpenRouter limits, run deadlines and expiry policy unchanged. Two bounded
  repository triages completed under the larger preset; independent review
  still rejected or deferred three of four proposals. This is not a proven
  fix for earlier incomplete runs or qualification for complete audits.
- Document registration, private state, proxy readiness, workflow selection,
  expiry, data handling and troubleshooting, with an accessible SVG and links
  from all five README languages. Direct synthetic API smoke results are
  recorded separately from independently checked bounded editing and the
  shell-enabled trial that failed task acceptance.

## 0.1.0-beta.3 — source preview (2026-10-20)

- Combine the reviewed coordinator, browser, optional Android, bounded-reader
  and evidence-evaluation changes in one integration candidate.
- Preserve partial-write, interruption and concurrent-output transport tests
  while removing a duplicate persistent-backpressure regression.
- Keep optional Android installer subprocess ownership across SIGINT/SIGTERM,
  defer repeated signals during cleanup and bound child reaping.
- Add reproducible source-preview archives, a file manifest and offline
  integrity verification. A beta preview does not qualify CI or platforms.
- Avoid Git batch pipe deadlocks during packaging and fail missing-object
  builds without implicit network access or local replacement-ref substitution.
- Preserve browser label word boundaries around line breaks and block content;
  changed labels still invalidate stale action targets.
- Validate documentation directly from a source archive without Git, excluding
  dependencies and runtime directories; preserve genuine checkout errors.
- Update the Workbench HTTP dependency to aiohttp 3.14.4.

## Unreleased — evidence efficiency and portable evaluation

- Recompute admitted evidence response counts, canonical UTF-8 payload bytes and
  unique returned source bytes from verified receipts. Expose the numeric usage
  in the existing coordinator result; missing or invalid evidence stays unknown.
- Add an offline, exact-line comparison of complete reading and focused retrieval.
  No model requests, dependencies, worker prompt or JavaScript changes are needed.
- Extend the frozen delivery evaluator to explicitly selected native Claude and
  FCC, with a no-execution matrix plan and recorded backend/authentication intent.
  Preserve the corpus and prompt contract; retain failed attempts and bounded
  controller cleanup. Evaluator v3 results remain separate from historical v2.
- Handle SIGTERM during main-thread evaluation with bounded controller cleanup
  and retained interruption evidence; stop the remaining evaluation matrix.
  Repeated SIGTERM does not interrupt cleanup. Library calls from other threads
  retain their caller-owned signal handling, recorded in each attempt.
- Publish the weekly source review, usage guide and measured SVG comparison.
- Retry transient backpressure when writing to a local provider's nonblocking
  stdin, retaining pending bytes and the original deadline while draining output.

## Unreleased — optional ARTEMIS Android tools

- Add `mobile-observe` and `mobile` for native Claude and FCC workers, with exact
  tool selection, conditional image routing and compact on-demand instructions.
  Default profiles, `full`, parent MCP tools and browser JavaScript are unchanged.
- Add an explicitly installed, pinned ARTEMIS environment and private target
  configuration. Installation, local checks, target probes and removal are
  separate operations; existing global MCP entries and device services remain
  operator-managed.
- Bind helper requests and screenshots to a verified Android transport, keep a
  device-session lock, validate current window/focus scope, bound outputs and
  preserve uncertain action outcomes without retries or automatic repair.
- Document lifecycle, native/FCC examples, helper requirements, diagrams,
  troubleshooting and validation limits, with all five README entry points.

## Unreleased — Linux runner qualification

- Explicitly apply private `0700` permissions to run and artifact directories,
  including on Kubernetes volumes whose parent directories carry `setgid`.
- Handle both SIGINT and SIGTERM in the optional gateway CLI, even when a
  background launcher passed down ignored signals. Stop owned commands, retain
  the interrupted installation receipt and restore the caller's signal handlers.
- Make cancellation-fixture PID publication atomic and make the concurrent
  stale-runtime test independent of filesystem timestamp granularity.

## Unreleased — catalog, evidence and transport audit

- Reject ambiguous or numerically lossy OpenRouter catalog JSON before checking
  free pricing; bound cached input and reject nonregular cache files. Apply
  strict JSON checks to synthetic probes, reject incomplete catalog/status/probe
  HTTP bodies, and reject nonfinite JSON/SSE values.
- Read coordinator JSON and task evidence through a single nonblocking regular
  file descriptor with byte limits and change detection. Preserve uncertainty
  when evidence cannot be verified. Reuse the authoritative capability summary
  instead of rescanning runtime state and replacing its queue description.
- Reject truncated service response bodies, recheck the body budget between
  incremental reads, and close response resources on failures. Never replay an
  API write to recover a missing response.
- Keep Workbench health and connection diagnostics usable with malformed or
  deeply nested JSON, without exposing response content or rewriting config.

## Unreleased — optional UnoRouter evaluation

- Explain where UnoRouter complements FCC and document the dedicated inference
  key creation path, account consent and private storage procedure.
- Add a separate, dependency-free UnoRouter pilot for fixed synthetic tasks,
  with public catalog inspection and an explicit model/provider-group choice.
  Keep FCC worker routing, installed services and startup instructions unchanged.
- Require current free-route checks and explicit data-use acknowledgement before
  a probe. Send at most one inference request per invocation, with no automatic
  retries or paid fallback; never execute returned code or tool calls.
- Reject catalog numbers that underflow to floating-point zero, so an extremely
  small nonzero price cannot qualify as a free route. Reject them before reading
  credentials or attempting inference, while preserving genuine decimal zero.
- Check synthetic responses against local expectations and distinguish those
  results from provider identity, live availability and full task acceptance.
  Document setup, limits, failure handling and localized entry points.

## Unreleased — inexpensive idle coordinator

- Revalidate maintenance lock identity after acquisition, reject nonregular
  pool database paths before SQLite opens them, and keep a malformed job's
  ownership hints from blocking maintenance of unrelated jobs. Unreadable
  ownership retains its reservation; runtime mismatches still stop mutations.
- Bound diagnostic MCP message size, pending messages, request transport waits
  and shutdown. Reject malformed output without copying that output into
  errors, and report elapsed request deadlines as `TimeoutError`.
- Handle temporary pipe backpressure in local service commands without losing
  pending input, restarting the worker or extending its deadline.
- Route private CI to the configured self-hosted k3s runner with no hosted
  fallback. Restrict admission to same-repository PRs and default-branch runs,
  exclude `syn` from infrastructure placement, and isolate each job's Python
  packages in a fresh temporary environment.
- Share background queue maintenance across stdio clients using one permanent
  kernel lock per pool, with owner handoff on disconnect or process exit.
- Avoid writer transactions and runtime content scans when no work is
  actionable. Preserve uncertain reservations, inspect evidence/ownership
  changes and periodically audit unchanged uncertain work without replay.
- Cache source digests for read-only diagnostics while retaining complete
  content verification before mutations and the permanent stale-runtime latch.
- Add an isolated multi-client CPU benchmark and document safe stopping,
  resumption, ownership and measurement limits.

## Unreleased — optional source graph context

- Add `bin/graph-context` to turn existing Graphify 0.9.95 extraction evidence
  into source-checked advisory attachments of at most 30,000 bytes. Preserve
  explicit path scope, file hashes, recorded link direction and coverage gaps.
- Reject stale/mismatched inputs, unsafe paths and missing source locations.
  Keep graph relation claims and producer-asserted revision provenance separate
  from source-byte verification. No runtime registration, extractor dependency,
  default workflow or mandatory CI behavior changes.

## Unreleased — installation recovery, languages and documentation

- Add a real Workbench task-form screenshot and perspective hero to the five
  README languages, with a read-only synthetic preview and a capture recipe.

- Recover the narrowly recognized empty Git init/fetch state left by an
  interrupted gateway checkout. Preserve unknown repositories and local files;
  record the failing installation stage and command boundaries for diagnosis.
- Stop and reap owned installer process groups on interruption and timeout,
  including descendants that ignore termination. Clean up a started server if
  its ownership record cannot be saved; reject shared Git metadata in recovery.
- Add a DIRECT terminal installer with build-only/check-only modes and retained
  step reports. Evidence-write failures cannot be reported as successful checks.
- Drain already queued desktop MCP replies after client EOF within a bounded
  snapshot. Outstanding replies produce a transport failure; repeated native
  notifications cannot extend the shutdown grace period indefinitely.
- Add English/Russian/German/Spanish/French Workbench localization, persistent language selection,
  lazy translation loading and unchanged task/evidence/terminal content. Keep
  existing terminal connections alive when switching languages and fix narrow
  viewport action wrapping.
- Publish matching READMEs and installation/operations guides for all five
  languages, architecture SVGs, a versioned wiki and offline wiki export. Add local documentation/link
  checks to CI. The separate GitHub Wiki tab remains unavailable for the current
  private Free-plan repository; the in-repository wiki works without it.
- Keep detailed documentation and locale catalogs out of worker startup context.
  Canonical technical documents and machine-facing identifiers remain English.
- Add a visual delivery walkthrough, colorful architecture and agent-workflow
  diagrams, and charts generated from recorded JavaScript-size measurements.
  Explain implementation, independent review, repair, exact-head CI and
  publication in the five READMEs and the versioned wiki.
- Make real-Git integration fixture waits and the copied-runner preflight clock
  independent of ordinary host scheduling delays, while preserving execution
  budgets, strict result assertions and deadline enforcement.

## Unreleased — routing observations and isolated gateway pilot

- Observe terminal JSON/SSE responses, interrupted streams and bounded retry
  guidance independently of HTTP response start and model self-reports.
- Add read-only `bin/models health` and per-run transport receipts, with
  request-linked deduplication and explicitly unknown upstream attempts/quota.
- Add opt-in fixed `gateway:north`, `gateway:nemotron` and `gateway:omni` routes
  through a separate FCC custom-provider proxy, with private config binding,
  exact model metadata checks and one owned dispatch per admitted request.
- Add source-pinned, direct-npm OmniRoute pilot lifecycle and synthetic checks.
  Preserve ordinary FCC, native Claude and offline local routing independently.
  No Workbench JavaScript, default worker prompt or mandatory dependency grows.
- Document setup, diagnostic limits, comparison and recovery in
  [Routing observations](docs/MODEL_ROUTING.md). The development machine's
  blocked npm TLS connection prevented a built OmniRoute/live model comparison;
  deterministic harness fixtures do not substitute for that acceptance.

## Unreleased — on-demand REA capabilities

- Add optional `reverse-extended` for the pinned REA 6.4.0 catalog, with lazy
  operation/schema/guide discovery, persistent upstream sessions and bounded
  retained-result reading. Preserve the static `reverse` and existing `full`
  profiles unchanged.
- Add the compact `reverse-engineer-anything` skill plus discovery/action
  recipes for FCC and native Claude. Full upstream guidance is retrieved only
  when needed; ordinary worker context does not grow.
- Classify upstream execution as `act`, reserve desktop coordination, and
  document its broader authority and lack of an OS sandbox. Keep dependency
  installation, adapter readiness and independently accepted results distinct.
- Document optional installation, operator configuration, task examples and
  failure recovery in [On-demand REA](docs/REA_EXTENDED.md).

## Unreleased — optional Apple Silicon local inference

- Add `bin/local-model install` for pinned runtime setup, owned-server startup
  and model download in one command, plus `start` for configured models without
  downloads. Preserve the lower-level setup and `serve` commands.
- Add explicit model `uninstall` through Ollama's local DELETE API after digest
  checks. Preserve other models, the runtime, logs and FCC settings; clear the
  saved model configuration only after both target entries are absent and any
  temporary server has stopped. Missing configuration leaves untracked models
  untouched; an initially running server remains running.
- Add explicit, checksum-pinned Ollama installation and Qwen3-Coder 30B model
  download helpers, isolated process ownership and native arm64 checks for both
  the CLI and inference runner. No downloads occur during normal setup or import.
- Add the FCC `local` route with a fixed 64K context, 4K output limit, one
  concurrent generation, Flash Attention and Q8 KV cache. A separate proxy
  validates model digests and permits provider connections only to its managed
  loopback Ollama endpoint; cloud fallback and image inputs are rejected.
- Preserve conservative request admission, exact tools and independent
  acceptance. Local health and model self-reports are not task acceptance.
- Add explicit registration of the local endpoint in ordinary FCC, preserving
  model choices and credentials. Diagnose legacy FCC configuration schemas
  without silently migrating them; document a separate verified migration.
- Explain download progress rollbacks during upstream retries. Record measured
  Apple Silicon execution and successful bounded tasks alongside failed
  reporting attempts, so installation readiness is distinct from model quality.
- Allow immediate local-server restart after closed TCP connections while
  rejecting active loopback or wildcard listeners before launch.
- Document installation, model selection, native/Metal verification, offline
  boundaries and troubleshooting in [Local models](docs/LOCAL_MODELS.md).

## Unreleased — reviewed campaigns and Workbench evidence

- Add a native-compatible finite campaign CLI over existing code workflows,
  with immutable policy, durable reservations/deadline, intervals, pause/cancel,
  explicit host review and no replay of uncertain work.
- Add lazy Workbench A/B comparison of matching existing task results, frozen
  evidence hashes and immutable votes with identity reveal after voting.
- Add origin-bound background jobs and transactional result notifications.
  Reading a delivery or voting does not accept a result or trigger a model.
- Document installation, APIs, limitations and the independently implemented
  [Odysseus-inspired patterns](docs/ODYSSEUS_ADOPTION.md). No new runtime
  dependencies or default worker instructions are added.

## Unreleased — repository maintenance examples

- Add a native-only parent prompt and English operator guide for GitHub/GitLab
  investigation, implementation, independent review, CI repair and verified merge.
- Provide 2/5/300-attempt and supervised continuous protocols, charter/checkpoint
  templates, recovery instructions, goal-drift controls and process evaluation.
  These examples do not install a campaign engine or scheduler.
- Clarify the native topology: a Claude CLI parent starts separate Claude CLI
  workers on the same macOS or Linux host, with Linux core CI and macOS-only
  desktop capabilities distinguished from live authenticated acceptance.
- Add a dependency-free example coverage.py JSON gate with regression tests:
  line and branch ratios must each exceed 80% using consistent raw counts.
  Source completeness, freshness and independent acceptance remain host duties.
- Keep runtime defaults, worker context, frontend output and installed services
  unchanged; the new material is loaded explicitly when needed.

## Unreleased — selective ECC workflow adoption

- Add optional `repository-research` and `learning-review` skills and read-only
  recipes: inspect existing solutions before implementation and draft reusable
  lessons from supplied evidence without automatic memory or skill writes.
- Expose exact source size, source hash and standalone added context bytes in
  skill discovery. Skill bodies remain opt-in; token counts are not inferred.
- Load each worker MCP configuration once with a closed local-stdio schema,
  rejecting ambiguous JSON, remote transports and unsafe file shapes before
  execution. Runner and doctor use the same validated snapshot.
- Document the [reviewed ECC ideas and integration](docs/ECC_ADOPTION.md).
  Both backends remain supported without an ECC runtime, new frontend code,
  global hooks or additional native-mode provider dependencies.

## Unreleased — native Claude execution

- Expand the separate native operator guide with a complete fresh-machine
  walkthrough, Claude parent/worker lifecycle, research and learning examples,
  optional direct-npm Workbench setup, diagnostics and coherent native upgrades.
  This documentation update adds no runtime dependencies or default context.
- Add `claude-native` as an opt-in installation and execution backend. Workspace
  tasks require Python 3.13+ on macOS or 3.11+ on Linux, Git and native Claude CLI, without FCC, OpenRouter,
  OpenCode or agy. Preserve the legacy FCC default.
- Keep subscription/OAuth and explicit API authentication separate. Reject
  unexpected saved API authentication in subscription mode; never silently
  switch providers or payment modes. Pin backend/auth in coordinator policy,
  request provenance and runner evidence.
- Reuse the bounded runner, exact tools, isolated edit worktrees, evidence,
  cancellation and durable workflows. Native initial instruction/task context
  is bounded to 64 KiB; ongoing context belongs to Claude CLI rather than an
  FCC proxy token interceptor.
- Generate native-only Workbench worker/planner routes and disable unrelated
  VM/provider setup. Optional tool profiles install separately; native
  `research`/`full` reject the current FCC-specific web dependency.
- Document [installation, architecture, test prompts and troubleshooting](docs/NATIVE_CLAUDE.md),
  with native-only dependency fixtures and installed-CLI loopback verification.

## Unreleased — optional static REA investigation

- Add an opt-in `reverse` profile and `reverse-javascript` recipe with four
  bounded tools for REA analysis, result inspection, feature traces and version
  comparisons. Existing full-profile tools and initial context stay unchanged.
- Pin REA 6.4.0 and its resolved npm dependency graph. Add `bin/setup-rea --direct`
  for per-command direct npm access without changing global settings.
- Retain captured inputs, hashes and complete results; reject unsafe or oversized
  input and clean owned subprocesses. No target execution, automatic acceptance
  or native/APK/firmware support is implied.
- Document [installation, architecture, prompts, limits and troubleshooting](docs/REVERSE_ENGINEERING.md), with real static fixtures in CI.

## Unreleased — FCC 6.16.0 compatibility

- Pin FCC to reviewed commit `4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b`
  with a verified archive checksum and Python 3.14.7. Document the archive's
  required build-version metadata and use the same installation in CI.
- Adapt the new CLI runner while preserving exact tool selection, isolated
  environment, read-only credentials and process/lease ownership through exec.
- Use native tool-result image conversion and retain only the assistant
  placeholder correction. Guard all four reviewed conversion modules and
  include structured OpenRouter reasoning in request-budget projection.
- Restrict the dedicated proxy to inference and token counting, with local
  health checks. Do not initialize FCC's interactive configuration migrations,
  shared databases, messaging, browser code sessions or catalog publication.
- Update the reviewed web-helper boundary and document installation,
  troubleshooting, independent validation and safe rollback in the
  [upgrade guide](docs/FCC_UPGRADE_2026_10.md). Existing installations require
  an explicit environment update and coherent parent-client reconnection.

## Unreleased — Workbench attention and observed activity

- Add a bounded cross-project Attention panel, workspace attention counts and
  direct navigation to existing job/plan inspection. Keep acceptance explicit
  and avoid duplicate completion alerts for jobs represented by plans.
- Show host-observed queue blockers, elapsed time and stdout/stderr receipt
  timing without inferring a hung process or trusting model progress claims.
  Retain older unresolved work in summaries and preserve historical unknowns.
- Fix package-mode report/evidence imports used by Workbench result readers;
  test them independently from CLI imports and test collection order.
- Document scope, lifecycle semantics, installation, troubleshooting and
  independent verification in [Workbench attention](docs/WORKBENCH_ATTENTION.md).
  No provider, model context, hook or frontend dependency is added.
- Let owners acknowledge failed/timed-out jobs with a durable inspection note,
  removing repeated Attention requests without changing failure or acceptance.
  Keep the first note on retries, and drain pending mutation writes before
  releasing the service owner lease during shutdown.
- Record the 12 October upstream review, including concrete latest-FCC
  incompatibilities and bounded evaluation plans. This documentation does not
  change the installed FCC pin or import another tool catalog.
- Fix coordinator lease probes so simultaneous readers do not mistake each
  other for a live executor. Real owner leases remain exclusive, and browser
  continuation still permits only one successor.

## Unreleased — host-authored evidence task contracts

- Add opt-in `--evidence-contract` for automated runs and `evidence_contract`
  for coordinator submission. Pin source paths/hashes and bounded predicates
  for a full physical-line citation, complete read coverage and exact full-source
  literal search, then check them with the same canonical receipt replay.
- Reject a succeeded report with unmet requirements; keep partial outcomes and
  process failures distinct from successful predicates. Recompute contract
  results at finalization and coordinator reconciliation. Free-form acceptance
  criteria and narrative conclusions still require independent review.
- Preserve five parent tools and the ordinary worker report schema. Document
  per-run context selection, the parent catalog's added schema bytes, coherent
  upgrades, CLI/MCP examples, result fields and troubleshooting in
  [evidence task contracts](docs/EVIDENCE_TASK_CONTRACTS.md).

## Unreleased — evidence report verification

- Retain bounded, run-bound evidence response receipts and reconstruct their
  coverage from immutable snapshots. Verify structured source coverage and
  exact citations before report publication and again at run completion.
  Required claims appear only in evidence-selected worker catalogs. Canonical
  results supply exact quotations and physical line numbers from byte ranges;
  supplied quote/line assertions are checked, and free-text diagnosis remains unverified.
- Recompute compact evidence verification in the coordinator. Validate terminal
  reports and outcome consistency; a failed worker or a late runner failure
  cannot leave a successful effective task outcome.
- Bound the complete canonical verification export, including generated quotes,
  to 256 KiB. Keep duplicate report submissions stable during concurrent atomic
  publication without weakening record integrity checks. Repeated verification
  does not accumulate duplicate Python module-search paths in the coordinator.
- Document installation, rejected-report recovery, claim limits and repeatable
  prompts in the [verification walkthrough](docs/examples/evidence-verification/README.md).
  Existing run evidence is preserved, not backfilled or silently accepted.

## Unreleased — evidence coverage correction

- Separate evidence query coverage, returned text and read-page coverage with
  bounded per-source session counters and explicitly scoped completeness flags.
  Rejected output never advances coverage; whole-text delivery still does not
  establish review, diagnosis or independent acceptance. Add repeatable coverage
  fixtures and focused reporting guidance without expanding the parent catalog.
- Clarify required report arrays and omission of unused `next_action`, including
  actionable validation errors; retain strict schema and single-assignment
  report semantics. Verify selected instructions reach the installed CLI's
  initial and continuation requests through a local provider fixture.

## Unreleased — retained evidence and richer delivery

- Add the optional text-only `evidence` profile with immutable, per-run snapshots, literal search and exact byte/line provenance. No external database, model or global hooks are required.
- Extend PPTX creation with native editable charts, literal chart workbooks, tables, two-column layouts, notes and bounded styling. Inspect chart data and permit only validated passive chart workbooks during Office conversion.
- Add bounded sequence, deployment and before/after diagram layouts without JavaScript or external assets.
- Add `review-spec`, `evidence-diagnosis`, `native-presentation` and `structured-diagram` recipes. Keep detailed context opt-in and the parent MCP catalog at five tools.
- Fix exact-boundary truncation reporting during artifact inspection and probe the configured optional MCP runtime in diagnostics.
- Regenerate configs using setup after the documented drain/upgrade procedure and reconnect each parent. Existing running sessions do not gain new schemas automatically.

## Previous delivery improvements

- Make Workbench diagnostics reject incomplete split builds, including missing
  result-panel/shared chunks and invalid manifests. Document per-client runtime
  fingerprint checks and controlled service/app relocation with existing state.
- Add frozen coordinator runtime identity and compatible-pool write guards.
  Observed source drift stops mutations/reconciliation while retaining read-only
  diagnostics; legacy unguarded processes still require a full client reconnect.
- Share validated input/output operation contracts across the five parent MCP
  tools and a host coordinator CLI, with on-demand discovery. Add a separate
  read-only Workbench HTTP/CLI registry without expanding worker permissions.
- Load Workbench result panels on demand: verified FCC reports, bounded inert
  artifact previews/downloads, raw output and explicit owner acceptance. Keep
  initial JavaScript below the previous build and serve exact manifest chunks.
  See [operation/runtime documentation](docs/OPERATIONS_AND_RUNTIME.md) for
  setup, limits, test prompts, upgrades and troubleshooting.

- Clarify upgrade verification for every parent sharing a coordinator pool:
  idle old servers still reconcile jobs. Document mixed-version task-evidence
  mismatches, same-job inspection without replay, and the distinction between
  a fresh standalone connection and a verified current-chat reconnection.
- Keep the five coordinator tools while adding on-demand skill/recipe discovery
  and pinned skill selection in `harness_submit`. Exact tool metadata determines
  model image requirements, read/edit/act compatibility and launched MCP servers.
- Add a report-only recovery stage over frozen historical evidence, separate
  from the original run, and deterministic source-bound quote/number contracts.
  New snapshots bind explicit per-claim questions and exact prompt versions;
  earlier versioned snapshots retain their original prompts unchanged.
  Neither a recovered report nor a passing contract is independent acceptance.
- Add hashed per-file diff bundles, complete file-coverage claims and validated
  finding coordinates to new durable review workflows. Preserve legacy workflow
  parsing on resume.
- Add optional snapshot-based Serena queries and an isolated headless browser
  adapter with exact origin scope, bounded snapshots, uploads, dialogs and
  cancellation. Neither attaches to the user's personal browser.
- Add explicit LibreOffice PDF conversion/XLSX recalculation, paged spreadsheet
  reads and static SVG/HTML diagrams without JavaScript. Optional runtimes are
  installed separately; ordinary text tasks do not start these servers.
- Publish a frozen twelve-case delivery corpus, an all-attempt runner and a
  development-only Promptfoo adapter, plus installation, examples, limits and
  troubleshooting for every new capability. The shared worker contract is
  unchanged; skills remain opt-in and do not grant permissions.
- Make `doctor --only-tools` check the selected capabilities and honor each
  optional backend's configured environment, matching worker execution.

## Unreleased — convenient local access

- Workbench v0.4 adds an **Access** panel with browser labels, transport and
  expiry details, individual revocation, sign-out of other browsers, and current
  browser sign-out. Revocation detaches affected WebSockets while terminals and
  jobs continue. Existing remembered sessions migrate with their cookies and
  expiry intact; session changes persist atomically before live access changes.
- Add `bin/workbench-service install-app` to create
  `~/Applications/Harness Workbench.app`, plus `launch` to start a stopped
  matching installed service and open the browser without restarting an active
  service. The shortcut uses the existing checkout, interpreter and state.
- Add read-only `bin/workbench doctor [--json]` for configuration, built assets,
  loopback health, state-owner PID matching and LAN diagnostics. Provider
  account readiness and remaining quota are not probed.
- Add `lan-status` and CA-preserving `lan-renew`, staged TLS generation,
  serialized configuration changes and recovery of missing or damaged leaves
  when the original CA pair is intact. Reject unsafe files and validate TLS
  identity, key matching and certificate dates before listening. Loading new
  certificates still requires an operator-controlled service restart.
- Enforce one HTTP owner per state directory and reserve all configured
  listeners before starting job or plan recovery and dispatch. A duplicate
  process or bind failure cannot dispatch queued work behind a failed startup.

- Remember trusted browsers for 30 days across HTTP service restarts. Keep an
  optional 12-hour, non-persistent session, durable logout, owner-token rotation
  revocation, bounded session storage and terminal authentication checks.
- Add `bin/workbench open`: a local owner-authenticated exchange opens the
  browser with a single-use, 60-second fragment ticket. The permanent owner
  token stays off URLs, browser storage and command arguments.
- Add optional HTTPS LAN access on an explicit private IPv4 address and client
  subnet. Separate Secure cookies and audience-bound tickets prevent sharing a
  LAN session with the loopback HTTP endpoint. Keep LAN disabled by default;
  certificate trust on a client device remains an explicit owner step.
- Document local opening, remembered browsers, LAN setup, client certificate
  trust, disconnection and recovery in the English access guide.

## Unreleased — reviewed plans and virtual environments

- Add bounded task decomposition: one planning job produces a strict dependency
  graph, reviewed before execution. Fresh CLI jobs carry the original objective
  and compact direct-dependency reports; final acceptance is a separate action.
- Offer an explicit free Nemotron planner preset with native Read only and the
  reporting tool; keep the selected implementation provider separate.
- Persist plan state, immutable policy and dispatch identity, with root job/time
  limits, no automatic replay of uncertain work, and cancellation of remaining
  work when a required step or result fails. Compact dashboard records omit
  objectives, task prompts and report bodies.
- Add optional macOS Lima VZ environments with pinned Ubuntu/OpenCode downloads,
  two-VM and resource limits, and a bounded committed-source import. Do not mount
  host directories or copy host provider credentials. Guest networking remains
  enabled, and changes are not automatically synchronized to the host.
- Route VM jobs only to the dedicated anonymous free OpenCode configuration.
  Guest job identities, time limits and cancellation persist beyond an SSH
  client disconnect. Host FCC/agy execution stays on the host.
- Add English step-by-step plan and VM guides, limits, API/CLI examples and
  recovery procedures. No automatic replanning, paid fallback, deployment or
  multi-tenant hosting is introduced.

## Unreleased — local agent workbench

- Add an authenticated loopback web UI with persistent tmux terminals,
  reconnect, mobile controls and owner-configured Git worktree creation.
- Add bounded, persistent FCC/OpenCode/agy jobs, idempotent submission,
  per-workspace serialization, provider cooldowns, cancellation and explicit
  acceptance. Uncertain launches require owner inspection before the workspace
  queue resumes; failed jobs are never automatically replayed.
- Pin OpenCode auxiliary model routes as well as its main model. Keep native
  credentials in the owner's CLI setup and report unknown remaining quota.
- Add macOS service management, English installation/use/recovery examples,
  Linux SSH deployment guidance and a sourced review of the Detachbox claims.
- Add real tmux and WebSocket fixtures and build the terminal UI in CI.
- Preserve process-group cleanup failures as actionable uncertain jobs instead
  of leaving an unowned running record or accepting an ambiguous exit.
- Allow bounded confirmation of delayed native process termination on macOS,
  recheck authentication during terminal attachment, and isolate the anonymous
  OpenCode profile from owner/project MCP configuration.

## Unreleased — bounded reads and actionable review failures

- The FCC launcher pins native Read to a 4,096 CLI-token ceiling, overriding
  inherited settings. Large reads return bounded excerpts or size errors;
  workers are instructed to use explicit ranges and bounded searches.
- Runner and newly reconciled coordinator results distinguish harness context
  admission, exhausted turns, invalid reports and missing reports with bounded
  recovery diagnostics. Diagnostics never authorize unchanged retries or imply
  independent acceptance; unknown provider errors remain unclassified.
- Workspace review guidance distinguishes historical size deltas from limits,
  observations from proposals, and preflight checks from publication permission.
  English recovery examples explain the three reported FCC outcomes and limits.

## Unreleased — installation and workflow documentation

- Align the English operator guides with the deployed PR #4 revision and
  distinguish the primary installation, development worktree and live processes.
- Add a step-by-step parent MCP acceptance example with a private three-row
  fixture, stable job IDs and independent checks of calls, arithmetic and input
  integrity. Document the verified server off/on reconnection; no Restart
  button was present in that desktop interface.
- Expand the code workflow example into baseline → manifest → execution →
  candidate/receipt inspection → recovery, with a portable JSON template.
- Document preserved coordinator/FCC interpreter identities, coherent backups,
  additive tokenizer setup and evidence boundaries. Detailed manuals remain
  outside worker startup context; no runtime code or default instructions change.

## 2026-10-06 — durable code workflows and explicit stage transitions

Merged in [PR #4](https://github.com/4alvit/claude-harness/pull/4) as
`4f5c723666d5511740664ab07df5d3753622f487`. The primary Mac installation was
updated and its current parent MCP chat reconnected; see the
[deployment and acceptance record](docs/VALIDATION.md#2026-10-06-working-installation-and-mcp-reconnection).
This is not a claim about another installation or a package/tag release.

- Host-only `bin/coordinator-workflow` creates and drives bounded code delivery
  workflows, retains SQLite checkpoints across parent restarts, and reuses job
  identities after lost acknowledgements. Budgets cover rounds, jobs, per-job
  turns and elapsed time; uncertain actions are not automatically replayed.
- Immutable code candidates preserve tracked and untracked edits and deletions
  between implementation, review and repair. Candidate stages receive fresh
  isolated worktrees; the original checkout and index remain separate.
- Host-authored verification commands produce candidate-bound receipts with
  bounded logs, timeouts, cancellation and explicit manual/skipped outcomes.
  Separate review workers return compact findings with stable IDs and explicit
  resolution tracking. `ready` remains separate from independent acceptance.
- English workflow reference and a synthetic interval example document recovery,
  actual CLI checks, an independent functional oracle and expected failing
  baseline. No default skill pack or shared worker instructions were added.
- `harness_submit` accepts `continue_browser_from` and `handoff_from` job IDs.
  Browser ownership continues along one transactionally reserved chain; compact
  observations can cross independently allowed workspaces, including edit → check.
  Sources must be completed/succeeded, inactive and provenance-consistent, and
  are revalidated before launch. Idempotent retries preserve the original job.
- Queued cancellation before launch intent releases its browser reservation;
  dispatched failures/cancellation/uncertainty keep it consumed. Existing browser
  and desktop locks remain enforced. No automatic action replay is introduced.
- Hash-bound, deterministic handoffs are capped at 12 KiB, report omissions and
  exclude source tasks, transcripts, screenshots and arbitrary artifact bodies.
  Worker claims remain untrusted and never become independent acceptance.
- Optional pinned North/Nemotron tokenizers measure incoming and FCC-converted
  serialized text. Explicit asset installation and offline request-file preview
  use local tools; no request-time download or worker tool catalog is added.
  Subprocess time/input bounds, identity/hash validation and content-free status
  metrics keep diagnostic failures separate from inference authorization.
- Conservative admission remains unchanged: diagnostic counts do not prove a
  hosted provider's chat/image encoding and cannot relax the gate. Other routes
  have explicit fallback statuses. See [accounting](docs/CONTEXT_BUDGET.md).

Reload parent MCP connections after source upgrade to expose the new fields.
Drain active jobs before changing the shared installation or proxy interpreter;
old running processes do not acquire these features automatically. Optional
backend/assets and proxy restart are required for live tokenizer diagnostics.
The five parent tools and 3,020-byte shared worker contract remain unchanged in
number and shared instruction size; only the parent submit schema gains fields.

## 2026-10-05 — shared coordinator and context admission

Introduced in [PR #3](https://github.com/4alvit/claude-harness/pull/3), with
implementation validated on 2026-10-05.

### Added

- A five-tool stdio MCP coordinator for Codex, OpenCode, agy and Claude CLI.
  Parents can discover capabilities, submit work, wait with event cursors,
  retrieve evidence and cancel jobs without inheriting another client's SDK
  or conversation history.
- A durable local SQLite queue with transactional idempotency, preassigned run
  IDs, bounded concurrency, detached workers and reconnectable results. Dispatch
  ambiguity remains uncertain and reserves capacity; it is never replayed
  automatically. A host-only admin command records inspected recovery evidence.
- Workspace `read` tasks and isolated Git-worktree `edit` tasks, plus explicitly
  scoped non-workspace `act` tasks. Exact tool subsets and the existing desktop
  lock remain enforced. Worktree results are retained for explicit integration.
- Client-specific configuration generation for all four parents, without
  overwriting existing configuration or exposing the coordinator to workers.
- Opt-in verified-memory receipts: an independent host verifier records passed
  checks and hashes; retrieval revalidates evidence. Worker success remains
  separate from independent acceptance.
- Detailed English installation, upgrade, backup, troubleshooting, API,
  architecture, publishing and validation guides. Reference documentation stays
  outside the worker startup prompt.
- A task cookbook with CLI/MCP invocation examples, exact tool subsets, optional
  skills, dry-run inspection and complete-request context measurements. Published
  synthetic evaluation prompts, fixtures and host-side function checks make the
  dated North/Nemotron scenarios reproducible without private run archives.
  These are documentation/examples, not new MCP fields or runtime fixes.

### Changed and fixed

- Runner crashes without verified final evidence retain an uncertain job slot.
  Separate inherited execution ownership survives the reviewed FCC/Claude
  launch chain and blocks premature completion or host resolution. Desktop and
  browser locks are forwarded with close-only release. A bound prelaunch-failure
  receipt plus observed nonzero exit distinguishes ordinary setup rejection.
- Four concurrent MCP waits have capacity separate from two other tool calls,
  keeping wait saturation from excluding cancel/result requests. Both groups
  reject overload without an unbounded queue.
- Compact worker results retain optional `next_action` up to 512 characters and
  report truncation accurately; full evidence remains unchanged.
- Every initial and continued FCC request passes model-aware admission. It
  accounts for the complete Claude request and installed FCC OpenRouter
  projection, tools/history/images, output reserve and uncertainty margin.
  First input is additionally capped at half the advertised model context.
- Proxy health and runner/doctor preflight require context-admission policy 1.
  No automatic truncation, route switching or paid fallback masks an overflow.
- Runner evidence distinguishes process termination, structured self-report and
  independent acceptance. Coordinator recovery preserves observed nonzero exits
  and ambiguous dispatches instead of accepting a success-looking report.
- Smoke acceptance checks terminal-event chronology before accepting success.
- Visual quick-start examples explicitly select `omni`; default Qwen was absent
  from the live catalog on 2026-10-05. Current eligibility is still checked at run
  time. Historical context-audit recommendations are labeled as historical.

### Operator action and limits

Drain active work, restart the dedicated proxy after upgrade and reload parent
MCP connections. All clients sharing state must agree on paths, roots, pool
size and the runner Python executable. Do not delete state to solve a mismatch.
Finish or inspect pre-upgrade jobs before restarting clients: already running
processes cannot retroactively acquire the new inherited execution leases.
Only workspace supports coordinator `edit`; `act` excludes `workspace` and
`full`. `full` is available through the coordinator only with its exact read
subset. Advanced direct-runner flags are not automatically MCP parameters.

The pool is same-host/same-user orchestration, not an OS sandbox. Model-window
accounting is conservative estimation, not an exact tokenizer guarantee. A
catalog advertisement or FCC model echo does not prove the actual upstream
provider's identity. See [API limits](docs/COORDINATOR_API.md) and
[recovery](docs/TROUBLESHOOTING.md). No JavaScript or runtime dependency was
added by this feature.

The initial implementation's offline suite discovered 393 tests: 384 passed and nine
optional installed-Claude tests were skipped in that invocation; those nine
passed separately against a loopback fixture. Live validation covered one
bounded North read worker with reconnect/idempotency and independent checks.
Claude/OpenCode reported a connected parent integration; agy/Codex definitions
were verified without a separate parent-model delegation run in each. These
are dated observations, not claims of complete task-quality equivalence.
Readiness-fix validation is recorded separately in [VALIDATION.md](docs/VALIDATION.md).

## 2026-10-04 — repository import and dependency update

- [PR #1](https://github.com/4alvit/claude-harness/pull/1) imported the existing
  reviewed harness: scoped desktop/browser/workspace/research/artifact/service
  profiles, explicit model routing, capability instructions, structured reports,
  local skills, portable setup and offline fixtures. This import did not create
  Git history for earlier local experiments; older validation remains dated
  evidence in the documentation.
- [PR #2](https://github.com/4alvit/claude-harness/pull/2) updated the pinned pypdf
  dependency from 6.10.0 to 6.19.0.

## 2026-10-03 — repository bootstrap

Initialized the private source repository. The local checkout moved from
`claude_harness` to `claude-harness`, with an external compatibility symlink
retained for native-host paths and historical evidence. See
[repository ownership and migration](docs/REPOSITORY.md).
