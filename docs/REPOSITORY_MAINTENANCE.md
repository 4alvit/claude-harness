# Repository maintenance campaigns

This is a complete operator workflow for maintaining a GitHub or GitLab
repository with native Claude agents: investigate, improve code and English
documentation, test, review, repair, publish, verify CI, merge and repeat.
Start with the [copyable prompt and templates](examples/repository-maintenance/README.md)
and the [native installation guide](NATIVE_CLAUDE.md). The target repository's
build and test dependencies are still needed; FCC, OpenCode and agy are not.

The intended parent is an interactive Claude CLI session coordinating separate
Claude CLI workers on the **same macOS or Linux machine**, through the local
harness MCP coordinator. The parent and workers use one installed CLI with
separate contexts; this example does not require Codex or a remote agent fleet.
See the native guide's [Linux boundary](NATIVE_CLAUDE.md#the-same-setup-on-linux).

The outer campaign described here is **an operator protocol**. Its charter and
checkpoint JSON are not runtime configuration. The optional
[finite campaign engine](CAMPAIGNS.md) has a separate enforced schema for
bounded workflow attempts, job reservations, an absolute deadline and interval
scheduling. It does not enforce this charter, integrate candidates, push, merge
or grant acceptance. The parent coordinator performs those steps. A prompt
cannot replace missing tools, authentication, forge permissions or a running host.

## Define success before delegating

Fill in the [campaign contract](examples/repository-maintenance/campaign.example.json)
with the exact remote, clean checkout, target branch, owned components, allowed
changes, non-goals, test commands, named CI gates and delivery authority.
Record a base commit, architecture constraints and measurable outcomes. For
example: preserve the tariff API across every supported provider; fix identified
time-boundary defects; measure the production modules with line and branch
coverage strictly above 80%; keep the built JavaScript within an agreed byte
budget; update installation, architecture and troubleshooting documentation.

Do not use "make everything better" as the acceptance criterion. Select work
from observable defects, uncovered behavior, measured performance problems,
outdated documentation and demonstrated maintenance costs. Rank by expected
benefit, risk and verification cost. A cycle should address one coherent issue
that a reviewer can understand. Defer unrelated refactors.

The parent keeps a versioned charter outside worker edit scopes. Hash its exact
bytes and record that hash in each checkpoint. An authorized policy change gets
a new charter version and explicit rationale; workers cannot silently relax the
goal, coverage requirements, exclusions, CI gates or budgets. Hashes detect
changes when checked against a trusted copy; they do not establish truth or
protect files from every process running under the same OS account.

## Use agents with distinct responsibilities

1. **Parent coordinator:** owns scope, budgets, source identity, host checks,
   independent acceptance and forge operations. It reads retained evidence and
   verifies real state rather than accepting a worker's completion summary.
2. **Investigator/test designer:** reads the relevant code, provider matrix and
   current tests; proposes a small change and a way to demonstrate the defect
   or missing behavior. It gets read tools initially. Test-writing work needs
   a separate explicitly scoped edit task.
3. **Implementer:** edits the approved files in an isolated worktree. It receives
   requirements, selected evidence and exact tools, not the entire campaign log.
4. **Reviewer:** a fresh read-only session inspects the actual candidate, changed
   hunks, surrounding behavior and host test receipts. It checks tests as well
   as production code. Findings need locations, consequences and stable IDs.

Add a second domain reviewer for security boundaries, cross-provider behavior,
database compatibility or substantial architecture changes when relevant. The
built-in workflow provides one implementation/review pair per round; extra
investigators and reviewers are parent-orchestrated jobs. See the
[MCP lifecycle](NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions) and
[candidate handoff](CODE_WORKFLOWS.md#recovery-and-cancellation). Inspect
`harness_capabilities` for the current schema before submitting jobs.

All roles can run through the same installed native Claude CLI. Separate
sessions reduce shared conversational assumptions; they do not remove
correlated model errors. Agent review also does not replace required human or
forge approvals. More reviewers are useful only when they test different
assumptions or have different evidence.

## One complete cycle

### 1. Establish the base and the baseline

Inspect the remote, branch, working tree, repository instructions and existing
PR/MR before changing anything. Preserve unrelated work. Record the base SHA,
test-tool versions, source inventory, exclusions, named CI gates and original
test results. An existing red baseline is a finding, not a passing baseline.

For a bug fix, reproduce the defect with an assertion that fails on the base
and passes with the fix. For optimization, retain comparable before/after
measurements, environment, inputs, repetitions and variability. Shorter code
or fewer lines alone do not establish a speed improvement. Before removing
"dead" code, inspect every provider, configuration, exported API, dynamic
registration path and relevant migration; no search hits is insufficient.

### 2. Investigate, implement, check and review

Choose the next justified improvement and its acceptance criteria. Have a fresh
agent challenge the test plan. Resolve the
[native workflow manifest](examples/repository-maintenance/workflow.native.example.json)
with actual paths and trusted commands. Create one workflow, retain its ID,
and drive it to a terminal state. Its implementation, host checks, candidate
capture, review and bounded repairs are described in [code workflows](CODE_WORKFLOWS.md).

The manifest's `max_rounds` is an inner repair limit, not the number of repository
maintenance cycles. `ready` still reports `independently_accepted: false`.
The parent must inspect the candidate and receipts. Workflow review `coverage`
is a structural declaration covering changed files, with findings anchored to
changed hunks. It proves neither semantic review nor **test coverage**.

Check production behavior, negative cases and error handling, all affected
providers, meaningful regression tests and the documentation. Execute relevant
lint/type/build tests and full required suites. Validate documentation links
and example commands. Use independent expected results where possible;
duplicating the implementation inside a test can repeat the same defect.

Reject unsupported claims: "all tests pass" without command/exit evidence,
"every provider works" after testing one provider, or "review complete" with
uninspected changes. Preserve disagreements and unresolved findings. If tests
or review fail, repair within the remaining budget and repeat affected checks
on the new candidate. Never make a failing test optional merely to finish.

### 3. Apply the coverage policy

The example contract requires both line and branch coverage **strictly greater
than 80% for each declared production component**. Exactly 80% fails. Compare
raw counts, not rounded display percentages, and do not average percentages
across files or let one language/component conceal another. Include eligible
source files that tests never import. Record why generated/vendor files are
outside the owned source set before implementation.

The [example gate](examples/repository-maintenance/check_coverage.py) checks
coverage.py JSON counts, separately for lines and branches. It requires branch
measurement, sums file summaries, cross-checks totals and rejects missing or
malformed reports. A zero denominator is unmeasured and fails this gate.
For unsupported branch metrics, agree a different explicit component policy
and substitute behavioral checks before work; do not label N/A as 100% or use
this gate to pretend the requirement passed.

For executable changed lines/branches, require >80% changed-code coverage too
when a trustworthy diff-coverage tool supports the language. A documentation-only
diff has no changed executable denominator; record N/A, not fabricated 100%.
The supplied helper implements whole-component count checks only; changed-code
coverage and other languages need additional host checks.

Run measurement in a fresh directory for each candidate. Bind the report and
command receipts to that candidate and the pinned source/exclusion policy.
The helper cannot prove freshness, complete source inventory, honest
instrumentation, assertions or correctness. A worker can produce plausible
JSON; the parent must actually run the trusted measurement command. Keep
coverage configuration and gate code outside worker-editable paths or compare
their trusted hashes before execution. Review changes to tests and exclusions.

If the baseline is 70% and a candidate reaches 75%, the strict goal remains
unmet and that candidate cannot merge under this contract. Start with a
coverage-improvement slice large enough to satisfy the declared gate, or
explicitly agree a staged policy with the owner. Do not silently substitute a
ratchet for the user's >80% requirement. Coverage is a useful minimum signal,
not proof of behavior: mutation testing or targeted negative controls can
expose tests that execute lines without asserting results.

### 4. Publish and close the loop

Integrate the accepted file changes onto the delivery branch, preserving
unrelated work. Private `refs/harness/candidates/*` commits are unsigned
transport artifacts; never publish them as delivery history. Create normal
signed commits. Compare the delivery tree with the accepted candidate; if
integration, formatting, rebasing or any other step changes it, rerun affected
checks and review. Use the repository's [publishing rules](DEVELOPMENT.md).

Push the owned branch, create or update its PR/MR, and inspect every required
named CI gate on the actual published revision. The
[GitHub/GitLab appendix](examples/repository-maintenance/FORGES.md) gives commands
for exact revision/pipeline checks, guarded merge and uncertain outcomes.
Fix genuine CI defects and repeat checks within the campaign budget. Missing,
skipped, pending or stale required gates do not pass. Preserve branch protection,
review requirements and merge queues/trains; do not use an administrator bypass.

Revalidate the current source and target relationship immediately before
merging. Merge only within the contract's authority and after all criteria and
required approvals pass. Observe the resulting merged commit; a sent request
is not proof of merge. Begin the next cycle from the refreshed target branch.
If merged code later fails, record the incident and prioritize a reviewed fix
or revert within the same authorization. Merge does not authorize deployment.

## Two, five, three hundred, or continuous

These are outer **attempt limits**, not promised counts of successful merges.
An attempt begins before investigation/dispatch and consumes its allowance even
if it fails. Record inner repairs, accepted candidates and merged changes
separately. This prevents a sequence of failures from running forever under a
"300 successful changes" target. Budget accounting includes investigators,
extra reviewers and CI repairs, not only workflow jobs.

- **Two attempts:** diagnose/fix the highest-value issue, then audit the result
  and take a second justified improvement if one exists. Stop earlier when
  there is no useful change or an unresolved blocker.
- **Five attempts:** a small maintenance campaign, with a checkpoint after
  every attempt and a final integration/goal audit. Do not manufacture five PRs.
- **Three hundred attempts:** run batches of at most five, re-rank at every
  boundary, and conduct a broader goal/architecture audit every twenty
  attempts. Use a fixed campaign deadline and total resource ceiling. Batch
  restarts must not reset used attempts, failed repairs or spend.
- **Continuous:** explicitly operated supervision starts finite epochs (for
  example, at most five attempts and eight hours each) when new failures,
  issues, dependency changes or review evidence justify work. Between epochs,
  become idle. A supervisor must enforce one owner, durable counters, pause/
  cancellation, wakeup policy and resource limits. The [finite engine](CAMPAIGNS.md)
  can drive each explicitly created epoch; it does not install a perpetual
  supervisor or renew budgets. A prompt alone cannot run while its host is stopped.

See the [launch variants](examples/repository-maintenance/README.md#launch-variants).
The sample aggregate job limit counts every dispatched agent session; the
inner workflow's `max_jobs` cannot enforce that outer limit. Native provider
spend/token totals may not be available: mark unknown values as unknown and
use enforceable wall-clock, job and turn bounds. Never advertise them as an
exact dollar or token cap. If available evidence cannot establish remaining
budget, pause before dispatching more work.

Before creating each workflow, reserve its worst-case `max_jobs` plus any
planned auxiliary sessions from the remaining aggregate agent allowance.
Reduce `max_jobs` to the available reservation (at least two are required),
or stop. Cap `total_timeout` to the smaller of the chosen inner limit, remaining
campaign/epoch deadline and remaining active wall-clock allowance. Active
time means elapsed non-idle campaign time, including checks and CI repair;
define its accounting explicitly in the host supervisor. Set per-job limits
no higher than the remaining window. An inner workflow cannot enforce outer
limits by reading the contract. On resumption, recheck remaining time before
`run`; request cancellation and reconcile active work if an outer limit has
expired. Timeout cleanup is bounded, not a hard real-time guarantee.

Stop or pause on exhaustion, missing authority, irreconcilable review findings,
uncertain external actions, repeated identical failures, repeated candidate
trees or alternating refactors with no net benefit. Reconcile an uncertain
push/merge/job before retrying it. If the only remaining work is cosmetic or
unmeasurable, report convergence and wait for new evidence. Idleness can be the
correct result of successful maintenance.

## Keep the goal through context resets

Use three small, distinct records outside ordinary worker edit scopes:

- **Charter:** immutable goal, remote, scope, non-goals, quality gates, budgets
  and authority, with version/hash.
- **Checkpoint:** current phase, used counters, base/candidate/head/pipeline
  identities, open findings and next action. See the
  [checkpoint template](examples/repository-maintenance/checkpoint.example.json).
- **Evidence ledger:** append-only references to commands, outputs, candidate
  reviews, coverage reports, forge results and decisions. Large logs stay in
  artifacts; the checkpoint references them.

Persist after every meaningful transition and before yielding. Use atomic
checkpoint replacement and an owner/lease mechanism appropriate to the host;
the JSON templates themselves provide neither locking nor crash recovery.
After restart, follow [RESUME.md](examples/repository-maintenance/RESUME.md),
verify source/remote state and reconcile active IDs. Do not trust a generated
summary as proof that a push, test or merge happened. Keep the charter and
unresolved findings when compressing history.

Load only the current slice into workers: goal excerpt, file paths, acceptance
criteria, candidate ID, selected failures and precise tools. The parent prompt
is not a worker task. Workflow tasks are limited to 16 KiB and acceptance text
to 4 KiB; native initial instructions plus task are bounded to 64 KiB. These
are byte bounds, not model-token estimates. Use optional research/learning
skills only in individual jobs that need them; workflow manifests do not
accept `skills`, `recipe`, `iterations` or `continuous` fields.

## Improve the process without moving the goal

Evaluate prompt/policy improvements separately from production changes. Retain
a fixed evaluation set plus holdout cases: a real regression, an untested
provider, stale CI, exactly 80% coverage, a malformed report, a coverage-exclusion
attempt, a changed candidate after review, an uncertain merge, a repeated
failure and a fully satisfactory repository that should become idle.

Compare versions on escaped defects, reversions, flaky tests, missed review
findings, unsupported completion claims, host intervention, accepted useful
changes per unit time/cost and goal drift. Include failed attempts. Commit
counts, lines rewritten, stars and coverage percentages alone are poor
objectives. Keep the previous prompt for rollback. Promote a proposed lesson
only after evidence review; do not let generated memory rewrite the charter.

**Assessment:** this protocol should make bounded maintenance more repeatable
and auditable because it separates implementation from verification, binds
evidence to revisions and preserves goals across fresh contexts. Those are
design advantages, not measured productivity results. No end-to-end campaign
benchmark is claimed by publishing these templates. First trial two attempts
on a noncritical repository, inspect every decision, then compare a five-attempt
run against the same evaluation criteria before scaling.

No prompt can guarantee endless improvement or zero drift. Additional rounds
also create additional opportunities for correlated mistakes and needless
complexity. The sustainable target is useful, verified changes when evidence
justifies them, with bounded cost and the ability to stop. A trustworthy
campaign may complete fewer merges than requested attempts and leave a clear
blocker or an idle checkpoint instead of manufacturing progress.
