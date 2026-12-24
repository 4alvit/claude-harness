# Bounded pull-request repair

The repair service separates trusted GitHub observation/publication from code
execution. One deterministic controller keeps the queue and mutation journal;
at most one worker Job runs at a time. A worker can propose a patch and report
checks, but cannot publish, approve, merge, or grant itself another attempt.

This is a separate service from ARC CI runners and the shared FCC provider
gateway. Installing a manifest does not qualify the Linux worker or activate
automatic repair. The checked-in deployment has zero replicas and `apply:false`.

For a reviewed change to one controller Python module, the [controller overlay guide](CONTROLLER_OVERLAY.md) describes an offline composition path that reuses the qualified base. It preserves native qualification, source CI and rollback requirements. Dependency or runtime-recipe changes still need the normal build.

## Trust and state

The controller runs as UID/GID 1000 and holds the GitHub token at
`/var/run/credentials/github-token`, selected by `GH_TOKEN_FILE`. Its private
`/var/lib/harness-pr-repair` PVC contains SQLite state and publication intent.
The controller and the optional release rerun watcher are the only Pods that
mount this PVC and the GitHub Secret, each through its own `subPath`. Workers
receive neither. Do not put tokens in ConfigMaps, images, repository remotes,
prompts, patches, logs, or task inputs.
The nonroot init container creates private UID-owned `controller/` and
`release-rerun/` children with `home/` inside each, inside the fsGroup-writable
volume. Each process mounts only its child through `subPath`; it does not try to
chmod a root-owned volume mount. Existing links, files and differently owned
state directories fail preparation.

Each worker receives an ephemeral token for its exact task. The broker provides
that task's immutable source/input and accepts its bounded result. Workers have
no GitHub credentials, signing keys, controller state, host directories, or
Kubernetes service-account token. Untrusted repository hooks and commands never
run in the controller. Workers use an isolated extracted source tree from the
exact trusted archive. They do not modify a user's primary checkout or create
linked worktrees.

The implementation receives the path and digest of a host-written manifest
containing the exact trusted check commands, their time limits and working
directory. This manifest lives outside the candidate source tree. Its bytes
are verified before and after implementation, including a failed process exit.
The worker executes the original operator-supplied commands from memory;
editing the model-readable manifest cannot replace the trusted check policy.
These commands describe host acceptance, not commands for the implementation
to execute or extract into its own scripts. A command can depend on protected
host context even when its argv does not mention an environment variable.
`HARNESS_REPAIR_MANIFEST` is supplied only after implementation, for the frozen
candidate. In particular, `missing_protected_manifest` from the host syntax
preflight means it was invoked in the wrong stage; it is not a repository defect.
The implementation may use bounded project diagnostics supported by the existing
environment. Missing dependencies must be reported honestly, without blindly
downloading dependencies, bootstrapping a replacement environment or weakening
supported versions. These observations never replace host check receipts.

Implementation defaults to 40 turns. An operator may set
`policy.implementation_max_turns` to an integer from 1 through 80; independent
review remains limited to 20 turns. For example:

```json
{"implementation_max_turns": 64}
```

Set this once in the central controller policy, rather than editing consumer
repositories. An explicit value is bound into the policy and immutable task;
omitting it preserves the existing policy identity and default task format.
Set `policy.graphify` to `true` to run implementation with the
`workspace-graphify` profile, which adds the read-only Graphify graph tools to
the workspace toolset; review remains on `workspace`. The worker image includes
the credential-free `mcp.graphify.json` configuration, while authentication is a
service-environment prerequisite. Omitting this option preserves the existing
policy identity and task format.
Each role requests at most 8,192 output tokens per response. This leaves more
room for the conversation without increasing the model's advertised capacity.
Repair workers use a 2,048-character Bash result limit and a validated
1,024-token Read result limit, with instructions to search first and read bounded
file ranges. These worker-only settings leave the general Harness defaults
unchanged. Each limit applies to an individual tool result; it is not an
aggregate conversation budget or a guarantee that a long conversation will fit.
Both share the original task deadline: more implementation turns do not extend
the execution time or renew it when the controller polls. A failed implementation
still blocks publication and requires diagnosis before another admitted task.
An `error_max_turns` terminal event can occur while wall time remains. Inspect
the actual terminal turn count and retained trajectory before adjusting the
operator budget; it does not establish a provider outage or a timeout. Changing
the budget never resumes a retired task or removes its failed attempt.
Truncated command receipts retain a bounded head and a separately identified
tail with its original byte offset. They are partial evidence, not a complete
transcript or a reconstructed JSON document.

When complete, bounded Harness metadata reports a context-admission failure,
the stdout receipt also retains a sanitized `context_failure_summary` before
head/tail truncation. It contains the fixed diagnostic, same-run rejection and
available numeric budget measurements. It excludes prompts, command output and
credentials. Partial, malformed or unrelated output cannot supply this summary.

For `context_budget_exceeded`, inspect the retained context stage, input estimate,
input allowance and output reserve before choosing a smaller task or different
reviewed model. These are conservative admission measurements, not exact provider
token counts. A completion-limit rejection and an input-budget rejection require
different remedies. Missing measurements remain unknown. Do not raise a model's
declared capacity, disable admission, or replay a retired task to obtain a green
status. Keep its original round, retry cap and failure evidence.

The implementation prompt also contains a compact trusted-check synopsis. An
explicitly marked leading comment block in an operator-supplied inline Python
check can provide acceptance guidance without requiring the implementation to
read a dense encoded command first:

```python
# TRUSTED acceptance: Preserve the manifest and all existing assertions.
# Update only the expected dependency version in the named test.
```

These notes come only from immutable operator check arguments. Repository
files, PR text and failure logs cannot supply them. The bounded synopsis retains
complete note blocks or explicitly reports their omission; it does not replace
the original commands, host-only separation, frozen-candidate checks or review.

Qualification verifiers must use the task's effective implementation turn limit
(40 when omitted) and reviewer limit 20. Update the mounted verifier hash in the
admission renderer when
that verifier changes, and keep the independent typed host verifier aligned.
Operational helpers outside the worker image require fresh admission and model
qualification; their edits do not change the worker task deadline.
The qualification entry program retains a blocked worker report and rejects it
before reading success-only metadata. Missing implementation or review receipts
cannot turn a failed qualification into an accepted result.

The FCC proxy runs in a separate native sidecar in the worker Pod. Only this
sidecar receives the provider Secret. The regular worker uses the reviewed
loopback Harness launcher and admission protocol. Pointing inherited
`ANTHROPIC_BASE_URL` at a shared FCC service is not a substitute: the launcher
scrubs inherited provider configuration and checks the Harness routing contract.
The Pod shares network reachability, but not process namespaces or secret mounts.
A task token permits its job exchange; it is not a GitHub publication credential.

The controller Service exposes port 8080 internally. `GET /healthz` reports
process health; it does not certify model availability, successful repair or
GitHub acceptance. The controller command is:

```text
python3 /opt/harness/bin/github-pr-repair --config /etc/harness-pr-repair/config.json --state-dir /var/lib/harness-pr-repair serve --port 8080
```

## Telegram publication notices

Pass `--telegram-config <path>` with a private
[Telegram](TELEGRAM.md) configuration to notify the configured chat when a
repair attempt starts, is published, updates a behind branch, or stops
without publishing. The flag is separate from the policy configuration and
does not change the policy digest; omitting it disables notices and preserves
prior behavior exactly.

After each reconciliation tick, the controller looks at `published` and
`publication_reconciled` actions. Only an action whose commit matches the
episode's stored verified publication produces a notice, enqueued under the
idempotency key `pr-repair:{repository}/{number}:{commit}` so a restarted
controller cannot double-notify for the same commit. The text is built by the
host from verified facts only (`publication_notice` in
`lib/github_pr_repair.py`): PR title and link, fix commit link, changed file
count and the names of the checks observed failing. Worker prose and raw
transcripts are never included. The outbox is flushed after enqueueing (and
pending rows are drained each tick); a delivery failure is logged as
`telegram_failed` and never affects repair state. Uncertain sends follow the
outbox contract and are never automatically replayed.

Repair attempts have their own notices. A `dispatched` action enqueues
`PR Repair Started` (attempt number and failing check names) under
`pr-repair-start:{repository}/{number}:{head_sha}:{round}`, only when the
tick observation still matches the dispatched head. When an attempt
terminates without publication — worker result rejected or failed, evidence
changed, CI changed before publication, publication preflight rejected,
cancelled stale task, or the round limit exhausted — the controller emits a
`repair_stopped` action and enqueues `PR Repair Stopped` (attempt number,
terminal status and the host reason code) under
`pr-repair-stopped:{repository}/{number}:{head_sha}:{round}:{status}`, only
when the stored episode still matches that terminal status and round. Worker
prose is never included in either notice.

## Branch updates for behind PRs

When an observed open PR is behind its base branch (`mergeable_state` is
`behind` on the freshest pull read), the controller asks GitHub to update the
branch (`PUT /repos/{owner}/{repo}/pulls/{number}/update-branch`) instead of
starting a repair episode. Updating restarts CI against the current base; if
the refreshed checks go red, the normal bounded repair flow engages on the new
merge head.

This is not a repair dispatch: no episode is created, no worker runs, and the
tick continues with the next queued PR. Updates are attempted twice per tick:
a cheap sweep during inventory (one pull read per open PR in scanned
repositories — enough to decide eligibility and behind state without a full
observation) fires updates for behind PRs in repositories the scan reaches
that tick, and the deep-observation path still checks queued PRs. A successful
update is confirmed by reading the pull request back; only a read-back with a
changed valid head produces a `branch_updated` action carrying the pre-update
`head_sha` and the verified `new_head_sha`. A read-back error, unavailable
response or unchanged head is recorded as an error and never reported as an
update. When Telegram delivery is configured, an issued update also enqueues
one idempotent notification (keyed by the pre-update head SHA) with the PR
title, link, head branch and new head; the observation head must still match
the action before sending. Rules:

- Only `eligible` observations qualify — open, non-draft, same-repository PRs
  that are not operator-held. Fork, draft, closed and held PRs are skipped.
- Renovate branches are updated too when behind; some Renovate configurations
  do not rebase on their own, and the normal claim flow still governs repair.
- PRs with an active or uncertain episode/worker are never updated underneath
  the worker.
- `apply: false` (observe-only) never issues the update.
- Repeat updates for one PR are throttled by `backoff_seconds` via a durable
  store cursor, so an in-flight GitHub update is not reissued every tick.
- A merge conflict (`409`/`422` or an explicit conflict response) is a terminal
  hold for that head: the episode is stored as `held` with reason
  `branch_update_conflict`, a `branch_update_conflict` action is emitted once,
  and the idempotent Telegram notice is keyed by the conflicting head SHA.
  Other update failures are recorded in the tick report errors and never break
  the scan. An "already up to date" response is classified as
  `already_current`, not an error. Budget exhaustion still aborts the tick as
  `budget_exhausted`.

## Host failure signatures and dispatch freshness

Before any repair round is admitted, the host reads failure evidence and
computes a bounded, deterministic `failure_signature` from normalized
`job:diagnostic-code:path` facts. Run ids, timestamps and line numbers are
excluded. The controller keeps a bounded signature history in the episode.
Legacy episodes without history continue on the ordinary round budget until a
signature is observed. A signature identical to the previous one holds the
episode as `failure_signature_repeated`; returning to an earlier signature
after a different diagnosis holds it as `failure_signature_oscillation`.
Neither case dispatches another worker or increments the round. These holds
require operator review instead of burning the remaining round budget.

Unreadable or unbound failure logs are infrastructure evidence, not a code
defect. They raise `FailureEvidenceUnavailable`, leave the episode in
`observed` at the same round, apply backoff and emit a
`failure_evidence_unavailable` action/event. Missing trusted check policy
still blocks normally.

Immediately before dispatch, the controller performs a fresh observation. If
the head or target changed, it records `revision_changed_before_dispatch`; if
the PR is no longer eligible, pending/unknown or its failing job set changed,
it records `observation_changed_before_dispatch`; if the same head is now green
without a controller commit, it records `observed_green_before_dispatch` and
skips the worker. None of these paths increments the round. A base-branch
health preflight remains deferred pending a separate policy design.

## Comment-triggered repair

With `comment_trigger_required: true` in repair policy, the controller does not
start a bounded repair episode on a failed eligible PR until an unresolved
review or issue thread authorizes it. The thread's root comment must come from a
trusted actor (`4alvit`, `californiantiramisu`, `coderabbitai[bot]`) and contain
one trigger word (`repair`, `fix`, `harness`, `@coderabbitai`). Comment text is
never executed: it only gates whether dispatch may begin, and the patch still
goes through the same trusted checks, publication preflight and round limits.

Threads are read only for failed PRs that have no recorded trigger, which keeps
the GitHub read budget predictable. The recorded trigger is bound to the head
SHA, so a new push clears it until the thread or a fresh comment re-triggers
repair. Once publication succeeds, the trigger threads are marked resolved on a
best-effort basis; resolution failures never block the publication or the next
tick. `comment_trigger_required: false` (the default) preserves the autonomous
dispatch behavior described above.

## Scope and admission

Keep the live owner/repository allowlist in operator configuration. The example
uses public placeholder names and is not the fleet inventory. A repository
needs explicit trusted workflow paths and check commands before dispatch.
Do not derive executable commands from failure logs, PR descriptions or model
prose. Archived repositories are excluded. Preserve explicit no-write scopes
and active-owner holds in private operator configuration before activation.
Removing a hold requires a new owner handoff.

The central `pr_repair_preflight.py` command can check the changed candidate's
Python, JSON, XML, shell and JavaScript syntax. It reports unsupported languages
explicitly; it does not run functional tests or establish full project acceptance.
Use separately admitted repository commands where available. A protected manifest
binds each check to the exact patch and a disposable candidate copy. Generated
build output may exist in that copy; changing any pre-existing file, link or mode
fails validation. Generated output never becomes part of the published patch.
The implementation and reviewer do not receive the manifest environment variable.

Final green requires the current head's actual GitHub checks and known required
contexts. A private plan may not expose protection APIs; a separately verified
source workflow contract can be configured, but is not GitHub-enforced protection.
Missing, stale, unknown or pending checks are not success. Optional neutral and
skipped results alone do not start repair. A repository without a PR CI contract
stays held until its owner defines one.

List repositories with readable GitHub protection APIs in
`policy.live_required_policy`. Every observation then reads effective rulesets
and the matching classic branch rule, binding the authenticated administrator,
repository, ref and current target. Before reporting green, it reads the policy
again and requires the same fingerprint. A policy change during a repair stops
publication of that candidate. Missing fields, partial responses, inaccessible
policy or unsupported required-workflow rules cause read backoff, never fallback
to an old snapshot. Explicit operator check requirements are added to the live
requirements; remove imported historical snapshots from those extra requirements
when enabling live reads. This reports status-check completion, not satisfaction
of every merge protection such as reviews, signatures or deployment approvals.

Live-policy observations also distinguish the source of successful Actions
checks. Complete bounded catalogues cover trusted `pull_request` runs at the
current head or verified merge revision, and `push` runs at the exact current
head branch. A newer queued run can block green before it has produced checks.
One current run/attempt per workflow supplies its jobs; a retry of an older run
ID also blocks while active. PR runs take precedence over push runs from the
same workflow. Their PR association must bind the current head, target SHA and
target branch, and the job/check/run must use the same revision. A job URL,
check-run ID, provider workflow ID/path and current attempt are verified before
using a GitHub Actions check as positive evidence.

A trusted push result can establish `push_head_only` coverage when the complete
current catalogue has no PR-run obligation for that workflow. This absence is
an observed run state, not proof of a workflow's trigger configuration; push
does not establish target integration. Third-party checks and commit statuses
retain their exact revision/context/App association as `provider_head_only`;
the reader does not invent Actions metadata for them. Manual or untrusted
Actions success cannot replace a required check. Explicit operator extra
requirements, unrelated failures/pending checks, and the existing trusted
`workflow_run` job route remain enforced. Before green, live requirements and
Actions evidence are read again; a new run or attempt invalidates the result.

A narrower diagnostic exception applies to a historical failed PR job involving
the current PR head on an older base of the same target branch. Its check, job
and run must all identify the exact current head, newest selected run and current
attempt; no newer/pending work or unresolved binding error may exist. Such a
failure can inform a reviewed repair proposal against the **current** live
target. The old base and `historical_pr_failure_only` scope are retained in the
observation, episode fingerprint and task explanation. Head metadata does not
prove which checkout the workflow tested or establish a head-only defect. Old
target successes never satisfy green. The task and publication still bind the
current target; a published head must pass fresh current-source CI. There is no
automatic rebase, stale rerun or positive acceptance from this exception.

A cancelled matrix sibling can also accompany a diagnostic repair proposal,
but never satisfy a required check. Every nonoptional cancellation must bind
to an exact GitHub Actions check and job in the newest trusted, completed
`failure` PR run for the current head and target. Each such run must include a
verified failed sibling at the same actual revision and attempt. A synthetic
merge revision is eligible only after its ordered parents are verified as the
current target and PR head. Push runs, downstream runs, stale targets, unknown
policy, missing required contexts and pending work do not gain this exception.

The controller retains a separate cancelled-sibling witness and fingerprint,
checks it again while the worker runs and immediately before publication, and
holds or cancels on drift. It does not infer why a job was cancelled or mark
that job optional. A new repair round without cancellations drops the earlier
round's active witness while preserving its journal. Publication still needs
the protected checks and independent review; completion needs fresh, known
successful CI for the published head. A failed run alone does not guarantee
that a safe repair exists or override the existing episode and turn limits.

Cancelled approval/merge metadata can be classified separately through the
opt-in `optional_cancelled_metadata` policy. Version 1 retains its existing
`pull_request`/`push` behavior. Version 2 adds only `pull_request_target`
**supersession**: a cancelled check needs a newer successful check and job for
the same reviewed workflow, context, App, PR, head and branch, with each
check bound to its own exact job/run attempt. A latest
cancelled run without that successor remains unknown. Pending metadata,
required-context vetoes, incomplete catalogues and source drift still block
qualification; no cancelled product check becomes successful.

Version 2 adds `workflow_blobs`, a bounded exact path-to-Git-blob map containing
the caller itself and its reviewed local execution dependencies. Its caller pin
must equal `workflow_blob_sha`. All listed files are checked at the PR head and
the verified execution source; unresolved dependencies remain unqualified.
Immutable external workflow/action references require a separate metadata-only
role review. Metadata paths and their local workflow closure must be disjoint
from trusted product workflows.

GitHub resolves `pull_request_target` workflow code from the repository's
[default branch](https://github.blog/changelog/2025-11-07-actions-pull_request_target-and-environment-branch-protections-changes/).
Version 2 therefore requires the PR target to be the freshly verified default
branch and binds its current ref SHA, repository identity and PR association.
Those identities are read again before acceptance. A run's `head_sha` alone does
not establish the executed workflow source. This policy grants no rerun,
publication, approval or merge authority.

For a repository whose PR workflows use path filters, an operator can opt into
`policy.conditional_required_policy`, an exact repository-to-contract mapping.
It cannot overlap `live_required_policy`. These are reviewed source contracts,
not GitHub-enforced protection. No private repository names or operational
contracts belong in the tracked example configuration.

Each contract contains `reviewed_target` (the reviewed commit), `branch` (an
exact branch), `private_only`, `workflows`, and `controls` (path-to-Git-blob pins
for any classifier used by those workflows). Every workflow-directory entry
must be represented by `path`, `blob`, and `disposition`. A `conditional` entry
also contains `branches` (exact branch list or null for unrestricted), `paths`,
and `leaves`. Each leaf contains the reviewed YAML `job_id`, exact provider job
`context` (including each matrix expansion), and `app_id: 15368`. An `excluded`
entry requires a reviewed `reason`, such as a manual-only or automation job.
The operator must review triggers, conditions and exclusions; this reader does
not evaluate arbitrary workflow expressions or infer requirements from names.

At both the current target and PR head, the full workflow catalogue and control
blobs must still match. Unrelated target commits are allowed; a workflow addition,
removal or modification requires a new review. The PR file list must be complete,
match the provider's count, and contain 1–300 unique canonical paths. Four bounded
pages allow the empty terminator after exactly 300 records. Added, modified and
removed paths are supported; renames and other ambiguous statuses are unknown.
Matching is case-sensitive: literals, `*` within the final path component, and
terminal `/**` for descendants. Negation and other glob syntax are unsupported.
No matching workflow, any uncovered path, or missing provider data leaves the
whole observation unknown and cannot start a repair, even with unrelated red CI.

All applicable leaves are required. Name and App alone do not establish success:
the reader resolves each check URL to its job, check-run ID, current run attempt,
same-repository PR association with the current target SHA and branch, workflow
ID/path and current head (or verified
merge commit with ordered target/head parents). Missing, skipped, neutral or
unbound leaves never satisfy the contract. Explicit operator extra requirements
remain in force. Documentation-only classifier shortcuts still require every
applicable leaf to succeed; that result is scoped contract validation, not proof
that every functional test ran.

For each applicable workflow, a bounded current-PR run catalogue selects one
latest run and attempt before matching its leaves. A queued run with no checks
yet prevents reuse of older success; matrix jobs cannot be combined across
runs. Green observations recheck this run selection. Each workflow/revision
catalogue is capped at five pages within the controller's existing request and
time budgets; an incomplete catalogue cannot qualify the PR. Candidate additions
and deletions must remain covered, and workers cannot edit workflow catalogue
entries or pinned classifiers, even through a broader control-path allowance.

The fingerprint includes the contract, complete changed-file identities,
head/target and applicable leaves. It is persisted with a dispatched repair,
checked again before publication, and freshly recomputed on the repaired head.
Green observations repeat the scope read. API errors use bounded backoff, never
static fallback. Shared tick budget exhaustion stops before the next request and
retains the unprocessed cursor for a fresh-budget tick. Reads across endpoints
are not atomic; normal final head/target checks and publication CAS still apply.
Empty configuration preserves the prior static and public live-policy behavior.

Retain the repository, PR number, base/head commits and failed run/job/attempt
identities with each task. Recheck the head before publication and each later
mutation. Persist intent before writes; reconcile ambiguous acknowledgements
instead of repeating them. The same failure/head must not trigger an unbounded
loop. Attempt count, elapsed budget, backoff and terminal ownership/permission
failures remain explicit. A source change or independent review is evidence;
a model's success claim alone is not acceptance.

A repaired commit starts new CI through the existing push/PR triggers. Rerunning
an old workflow checks its old SHA, so that is not used to validate a new patch.
An optional `failed_workflow_reruns` policy maps exact owned repository names to
exact trusted workflow paths, for example
`{"owner/repo": [".github/workflows/checks.yml"]}`. Omission or an empty mapping
disables it. Repository/path wildcards are rejected, and every path must already
be covered by that repository's `trusted_workflows` policy. This authorizes one
failed-workflow retry; it does not classify a failure as transient from logs or
model prose.

For an eligible current PR, the controller may request a complete workflow
`rerun` once per exact PR head, for a current completed `failure` or `timed_out`
run. All jobs are regenerated in the new attempt. This preserves workflows
whose qualification requires every selected artifact to belong to the same
attempt: a failed-only retry would omit a previously successful sibling's new
artifact. The retry uses the existing trusted workflow allowlist and the same
head cap, durable intent, deadline and unknown-write handling; it does not
relax artifact identity or accept old evidence as a new qualification.
GitHub documents fine-grained `Actions: write` permission (classic tokens use
the `repo` scope) and HTTP 201 on acceptance in its
[workflow rerun API](https://docs.github.com/en/rest/actions/workflow-runs#re-run-a-workflow).
The configured credential's write capability is not proven until an actual
authorized request succeeds; the source tests use a fake client. The initial
scope is current-target `pull_request` runs and current-branch `push`
runs; historical-target failures and downstream `workflow_run` runs are not
eligible. Actor, PR/head/target, holds, workflow identity, attempt and policy
are checked again before the request. This endpoint has no documented atomic
head/attempt precondition, so these reads do not eliminate a concurrent change.

The consumed head allowance and intent are committed before the write. They
survive restart, policy toggles and an A-to-B-to-A head change. A failed final
preflight consumes that allowance too. A lost acknowledgement or crash after
intent permits only read-only reconciliation, never another POST. The fixed
3600-second reconciliation deadline is stored once; existing read backoff and
request budgets cannot renew it. Unknown identity, source drift or expiry holds
the episode without cancelling a workflow. Observing a later attempt does not
prove who requested it.

A confirmed retry that is still waiting at expiry enters a passive hold with an
intent-digest marker. It does not block other repositories. Only that marked,
round-zero episode may later reconcile a fresh, exact next-attempt failure under
the unchanged head, target, workflow and current policy. It then returns to the
ordinary repair path on a subsequent tick. The consumed cap, original deadline
and round remain unchanged: there is no second rerun request or worker retry.
Generic holds, uncertain acknowledgements, changed authority and worker failures
remain held. Deterministic evidence drift removes the recovery marker; unavailable
HTTP/transport reads keep the passive hold and existing read backoff, so a later
complete proof can still be checked. A later whole-PR green result retains the
existing green behavior. An unchanged conditional contract may temporarily lack
new leaf jobs while the exact expected rerun is queued, running, or has just
failed before its new checks become visible. That
specific gap preserves only the passive hold; it cannot authorize a worker or
count as green, and fresh known failed-job evidence is still required to resume.

Once the exact next attempt completes, fresh whole-PR required-check evaluation
still decides green. A failed retry can proceed to the existing bounded repair
path; the worker round cap, checks, reviewer, execution/queue limits and signed
publication rules are unchanged. No empty commit is created. Enabling this option
does not reopen existing held or exhausted episodes. Enabling it is a policy
change requiring the normal reviewed activation; it is not enabled by these
docs or by an image build.

An optional `renovate_claims` policy coordinates selected Renovate PRs before
requesting a workflow retry or submitting a worker. It maps exact owned
repositories to a verified author, branch prefix and effective Renovate stop
label, for example:

```json
{"owner/repo": {"author_login": "renovate[bot]", "head_ref_prefix": "renovate/", "label": "stop-updating"}}
```

Omission or an empty mapping disables claims and preserves the old policy
digest. No repository wildcard is allowed. The author must match the account
actually used by Renovate, including a personal account for self-hosted runs.
The operator must verify the effective Renovate configuration before opting in;
[Renovate's stopUpdatingLabel](https://docs.renovatebot.com/configuration-options/#stopupdatinglabel)
defaults to `stop-updating` but may be overridden. PRs outside the configured
branch prefix are not labeled. A matching branch with an unexpected author is
held for manual review before labeling, retry, worker dispatch or publication;
it cannot bypass coordination as an ordinary PR. Holds, apply=false and all
source/required-policy checks remain effective.

The stop label must already be provisioned in each opted-in repository by a
separately authorized setup. Before a missing PR label can be added, the
controller reads its exact repository label definition. A missing definition
holds for review before any claim intent or POST. It never creates repository
labels or changes label definitions. Up to 1000 exact claim entries are allowed.

The controller commits one PR-scoped claim intent in its existing private
metadata table before adding only the configured label. It preserves unrelated
labels. Fresh label and unchanged head/target readback is required; an existing
label is adopted read-only without claiming who added it. The claim tick ends
before retry or worker admission. A later tick evaluates fresh CI, including any
workflow triggered by the label event, rather than reusing pre-label failure
evidence. The label is rechecked before retry, after failure-log reads before
worker submission, and before signed publication.

A lost acknowledgement or crash after intent permits only reads, never another
label POST. Missing readback stays passive; label removal or observed binding
drift requires manual review. The durable claim and label are retained through
repair, green CI, retirement and merge/manual review; this controller never
removes labels automatically. It does not reset workflow-retry caps or worker
rounds. Enabling the option is a policy change, not permission to reopen held
work or bypass the normal activation review.

For production coordination, configure an explicit central writer gate in the
same claim entry. The optional `writer` object contains `repository`, exact
`workflow_path`, numeric `workflow_id` and GitHub Actions `app_id` (15368).
Its repository must belong to an allowed owner. The controller validates the
workflow, bounded complete nonterminal-run listings, each run's repository,
workflow, source and attempt, and its check-suite App identity. It retains known
writer run IDs and waits read-only for their terminal state before retry/worker
admission. Queued, requested, waiting and pending runs also block. Unknown or
incomplete metadata cannot prove quiescence, and ordinary API backoff/budget
limits remain effective. No run is cancelled or modified.

Without `writer`, label-only mode is advisory coordination and must not be
presented as production writer quiescence. This conservative implementation also
checks current writers immediately before retry, dispatch and publication. A
later central batch can therefore delay a completed repair's publication; it
does not renew any worker/pilot deadline. The initial claim head is retained for
audit, not reused as task authority. If an in-flight writer replaces that head
before admission, the ordinary fresh observation/new-revision path may qualify
the new head after writer quiescence. Old retry caps remain intact; active tasks
and publication intents still follow their existing cancellation/head guards.

A stop label is coordination, not an atomic lock: an already-running Renovate
job may have cached older labels and can still replace the PR head. Existing
head/target guards therefore remain mandatory. For a bounded canary, reconcile
a known active Renovate writer before arming its finite window. A pilot wrapper
must explicitly fence the selected label POST as a mutation and preserve claim
metadata in its closure evidence; an image build or label readback alone grants
no new runtime authority.

The publisher creates a signed commit through GitHub using the authenticated
`4alvit` account and an atomic expected-head guard. The live target branch is
read separately immediately before publication; that target read is not an
atomic two-branch transaction. A changed head/target stops that candidate.
Read failures use persisted exponential backoff without spending repair rounds.
An already failed job can belong to an attempt whose sibling jobs are still
running. After checking the exact job, run, positive integer attempt, source
and trusted workflow, the controller waits through the same read backoff.
This does not place an observed PR on a permanent hold or authorize a repair
before the attempt completes. Stale attempts and invalid bindings still fail
closed, and existing historical holds are not reset.
An uncertain write is reconciled rather than replayed. Known pre-publication
rejections retire the completed worker instead of locking the global queue.
Shared request/deadline exhaustion before admission is reported separately as
`budget_exhausted`: it stops the tick without advancing past an unprocessed PR
or adding per-repository backoff. It neither replenishes nor increases a budget.
A configured tick must still have enough capacity to complete an observation.
Durable active worker and mutation intents are preserved; a lost acknowledgement
or exhausted readback after a write remains an uncertain write to reconcile.

The default implementation route remains `north`. An explicit implementation
selection may instead use exactly `nvidia/nemotron-3-ultra-550b-a55b:free` or
`particle-ai/particle-1:free`. These two zero-price catalog candidates require
separate efficacy qualification for the intended repair workload; allowlisting
does not establish their quality or authorize an automatic fallback. Their exact
selectors are forwarded unchanged, existing aliases are not rebound, and paid
or arbitrary free routes are rejected. Turn, time and round limits are unchanged.
The explicit reviewer route in the example is
`nvidia/nemotron-3.5-lightning:free`. Keep the reviewed route binding rather
than relying on a mutable alias. A worker has at most three rounds within one
30–3600-second budget; up to sixteen trusted checks each have a 1–600-second
limit, clipped to that remaining budget. Per-repository and wildcard
`held_head_refs` patterns supplement explicit repository/PR `holds`.

The host runs the trusted checks before deciding whether to request review. A
candidate with a known failed check skips model review and supplies bounded,
candidate-bound check diagnostics to the next implementation round, if that
round still fits the original limits. The host retains the complete admitted CI
failure evidence in a private file and supplies a bounded summary and file
reference. Separate private text views expose each admitted CI log as actual
lines, with the original JSON retained unchanged. The view index records
retained byte lengths and SHA256 digests. Upstream truncation markers remain
intact: these views do not reconstruct missing output or imply an unavailable
original byte offset. Failed host-check receipts separately retain bounded
heads/tails and original offsets. Read small ranges from those views rather than
repeatedly reading an escaped JSON string. The existing evidence size limits
still apply. Logs remain untrusted data, not executable policy or instructions.

The inline preview prioritizes a compact selection of diagnostic lines over log
headers. Repeated matrix diagnostics share a display entry while retaining their
job identities and references to the exact retained log lines. Digests, omission
counts and the complete private evidence remain available for verification.
This selection helps the implementation locate evidence; it does not establish
the cause, completeness, acceptance or authority of a repair. Its serialized
preview stays within the existing size limit.

Use that preview to choose a bounded batch of relevant reads, then inspect the
affected source. Each result must still respect the existing Read limit; do not
use another command to bypass it. Repeated dependency-wheel or version research
must answer a concrete unresolved question that could change the repair. An
unavailable reproduction environment is a verification limitation, not a reason
to spend the remaining implementation turns rebuilding it.

Long CI logs need diagnostic excerpts rather than only their final bytes: runner
cleanup can outlast and obscure the failing test. Both the sanitized transport
capture and the controller's smaller task input preserve bounded context around
recognized diagnostic lines, with head/tail context as space permits. Truncated
evidence identifies its input digest and omitted ranges. Selection is a reading
aid, not proof that every error was recognized or that the original log is
complete. The existing capture and serialized task-input limits still apply;
trimming JSON-escaped input must not silently revert to a postamble-only tail.

When an implementation reaches its turn limit, retain its failed result and
inspect the admitted evidence before another attempt. Verify that the actual
failure, rather than only a gate summary or runner cleanup, reached the model.
Also check for attempts to run host-only checks. Do not infer a provider timeout
from turn exhaustion, publish a partial failed candidate, or reset the previous
rounds and retry caps. A synthetic qualification alone does not establish that a
real PR was repaired; acceptance needs a signed published fix and actual CI on
that new head.

Implementation repairs source and reports its observations; it does not arrange
its own independent review. The host performs the separate check and reviewer
stages. A successful candidate still needs every trusted check to pass and a
fresh independent typed approval for that exact candidate.

The reviewer receives a readable, multiline manifest of changed paths, content
hashes and sizes, baseline/current source locations, and host check receipts.
The full encoded candidate remains a separate host artifact. Review uses
targeted reads of the actual files and keeps the same candidate digest; the
summary cannot replace the host's candidate or check validation.

The read-only reviewer uses `--review-candidate-sha256` to bind the CLI's
structured output to the immutable candidate. Its fixed JSON Schema requires
exactly `verdict`, `findings`, and `candidate_sha256`. An `approve` verdict requires
`findings: []`; `request_changes` requires at least one concrete defect or reason
the review is incomplete or blocked. Positive observations and verification
summaries are not findings. Both the schema and worker parser enforce this
relationship; inconsistent output cannot become approval. The worker consumes the
terminal `structured_output`, never an approval extracted from prose or a
Markdown block. A missing or invalid output, malformed worker report, or
conflicting report blocks acceptance. Schema validation establishes the format
and candidate binding; it does not establish review quality or replace trusted
checks and fresh-head CI. The reviewer keeps its read-only tools and shares
the original worker deadline; reporting does not create another task or budget.
A malformed reviewer response may use a later bounded round to obtain a fresh
verdict, under the original deadline. It cannot reuse an earlier approval;
an explicit conflicting candidate identity stops the task immediately.

Archive admission checks each declared size before advancing past that TAR
header, then validates the complete internal symlink graph before writing
payloads. Escaping or cyclic links are rejected. Broker transfers reject
redirects and unexpected framing; after connection, an absolute watchdog closes
the actual socket even if a response keeps trickling bytes. DNS remains an OS
operation bounded externally by the Job, not a claim of preemptible resolution.

## Deployment template

`deployments/pr-repair/` is a namespaced Kustomize bundle. Its `.yaml` files use
JSON-compatible YAML so the offline security tests need only the standard
library. It creates the namespace, controller ServiceAccount/Role/RoleBinding,
private RWO PVC, internal Service, disabled controller and release-rerun
Deployments and network policies. It does not create GitHub/provider Secrets or
a worker Job. The controller's reviewed renderer creates worker Jobs only after
admission.

The configuration has separate `policy` and `runtime` objects. The first
contains scope, trusted checks/workflows, publisher identity and attempt policy;
the second binds the namespace, broker URL, digest-pinned worker image,
provider Secret name and worker node selector. Publishing is restricted to the
verified `4alvit` account; validate that authenticated identity before activation.
For a private image, `runtime.worker_image_pull_secrets` accepts an ordered list
of existing Secret names. Configure the controller Deployment's `imagePullSecrets`
separately. Registry credentials are used by kubelet, not mounted in the worker;
unexpected pull-secret injection or changed Job identity blocks reconciliation.

The namespace enforces Kubernetes Restricted Pod Security. Controller and
workers use nonroot UID 1000, read-only image filesystems, no privilege
escalation, RuntimeDefault seccomp and dropped capabilities. The controller is
the only Pod with an API token. Its Role permits only namespaced Job
get/list/create/delete; it cannot read Pods, logs or Secrets, or write
ConfigMaps, Roles or Deployments. Keep the namespace dedicated to this service.

NetworkPolicy denies all traffic by default. Workers can reach the controller
broker, cluster DNS and public IPv4 HTTPS for explicitly admitted inference and
dependency traffic. Private, loopback, link-local and reserved IPv4 ranges are
excluded from this general HTTPS rule. IPv6 is not enabled by the example.
These policies constrain Pods, not individual containers, and do not provide
domain-level filtering. The controller also requires the exact Kubernetes API
endpoint. `192.0.2.1/32` in its policy is a non-operational documentation
sentinel: replace it with the verified endpoint in the deployment overlay.
Validate the CNI's actual Service/DNAT policy behavior before activation.

The template's controller requests 100m CPU/128Mi and limits 500m/512Mi, with
bounded temporary storage and a 1Gi state PVC. These are initial proposals,
not measured spare capacity or a promise that arbitrary repository checks fit.
The PVC is a pilot ceiling, not an unlimited archive store. Admission needs
sufficient free space for the bounded source/result payload and explicit
retention of completed evidence; ambiguous or active tasks must not be deleted
to make space. Disk pressure must hold admission rather than renew a failed
episode or erase its mutation journal.
Completed archive payloads are retired after preserving results. Journal rows
retain compact identities, while the current episode retains any unresolved
write payload. A 64 MiB database admission ceiling reserves space for active
evidence; reaching it stops new workers and requires operator review. Do not
erase uncertain intent or active evidence to recover capacity.
The worker renderer must declare both worker and sidecar requests/limits and
retain global concurrency one. Do not admit another worker by increasing ARC
capacity, evicting unrelated workloads or sharing the controller PVC.

Placement requires the operator-selected `harness-pr-repair-enabled=true` node
label. Review current node capacity and exclusions before applying that label;
the template makes no assumption that any existing node is available. Keep
automatic worker retries disabled at the Kubernetes Job layer: application
state owns retry decisions and uncertain execution must remain visible.
An optional `runtime.worker_runtime_class` pins a separately qualified sandbox
runtime by its exact RuntimeClass name. Omitting it uses the cluster default;
the template does not infer sandbox isolation from a runtime's name.

## Dedicated Harness worker domain

The NUC worker profile accepts two exact `runtime.worker_serial_domain` values:
legacy `nuc-kvm` and opt-in `harness-pr-repair-nuc`. Both require the existing
Harness namespace, NUC/amd64 placement and `harness-pr-repair-nuc` RuntimeClass.
The tracked example and existing admission policy retain the legacy shared
domain; this source capability does not switch a live workload automatically.

The canonical admission renderer accepts the same two choices through
`--worker-serial-domain`; omitting it keeps `nuc-kvm`. To prepare the dedicated
policy for review using the existing render command:

```sh
python3 deployments/pr-repair/render_nuc_runtime.py \
  --image "$REVIEWED_PRIVATE_IMAGE" --source "$REVIEWED_SOURCE_SHA" \
  --worker-serial-domain harness-pr-repair-nuc \
  > /path/to/owned/production-admission.json
```

Use the same option with the reviewed `--qualification-configmap` and
`--qualification-contract-sha256` arguments when rendering the synthetic
qualification policy. Each rendered policy admits only its selected domain;
it does not admit both. The controller's runtime configuration must select the
same domain. Rendering JSON does not apply it to the cluster.

The shared domain serializes Harness behind unrelated legitimate CI jobs even
when node resource requests would fit. A long CI job can consume the entire
finite worker queue allowance. The dedicated domain separates that serial
anti-affinity from CI while keeping Harness workers serialized with one another.
It changes only the Job serial label, Pod serial label and corresponding
anti-affinity selector value. The controller still permits one active Harness
worker, and the scheduler still checks resource requests and placement.

The sandbox RuntimeClass and its existing gVisor configuration, requests/limits,
security contexts, NetworkPolicy, credentials, Job backoff and all queue/worker
clocks are unchanged. No CI job is cancelled, preempted or resized. An already
admitted Task keeps its original domain, identity and deadlines.

The dedicated option is not yet qualified for runtime activation. The legacy
admission predicate intentionally rejects it. Activation requires a reviewed
matching admission policy, the full admission dry-run suite and a bounded actual
coexistence canary under fresh capacity evidence. A successful source test is
not evidence that the new domain is admitted or that concurrent workloads fit.

## Queue and execution budgets

`runtime.worker_queue_timeout_seconds` adds a finite allowance to the Job's
total lifetime. It accepts an integer from 0 through 3600; booleans, fractions
and strings are rejected. Omission defaults to 0. The tracked example sets
1800 seconds for a bounded 30-minute queue allowance; use that explicit value
for the reviewed production configuration. This does not change a live service
or reserve a scheduling slot.

For task timeout `T = policy.timeout_seconds` and queue allowance `Q`:

- The worker keeps its original `T` budget and bounded round count; its
  transport process limit remains `T + 30` seconds.
- Pod `activeDeadlineSeconds` is `T + 120`.
- Job `activeDeadlineSeconds` is `Q + T + 120`, including scheduling wait.
- Broker authorization expires at its first persisted creation time plus
  `Q + T + 300`. Status reads, resubmission and controller restart do not
  renew that timestamp.

The Pod clock starts when kubelet acknowledges the Pod, before image pulls,
so pulls and initialization consume its allowance. It does not start at the
first model request. The Job's separate clock includes unscheduled time;
remaining Job time can still cut short a late-starting Pod. These are distinct
[Pod](https://kubernetes.io/docs/reference/kubernetes-api/core/pod-v1/) and
[Job](https://kubernetes.io/docs/reference/kubernetes-api/batch/job-v1/)
deadlines, not a guarantee of a full execution window after queueing.

Queue capacity has no fairness guarantee. Serial anti-affinity, resources,
concurrency one, Job backoff zero and existing ownership checks remain intact.
If capacity remains unavailable until the Job expires, the existing failed/held
outcome remains. Expiry does not automatically retry the same head, restart a
Job, reset a budget, or publish an unaccepted result.

With `Q = 0`, the prior Job duration and broker authorization lifetime are
preserved. The generated Pod now always carries its own deadline, so its
template bytes change even when the new setting is omitted. Upgrade only after
previous workers have been reconciled and retired: an old or mismatched Job
template fails identity validation. Use a qualified successor image and matching
admission policy; do not adopt or rewrite an existing worker to make it match.
Prepared task authorization also binds its original queue allowance. Changing
that setting cannot resume the same prepared task; legacy authorization without
the field is compatible only with `Q = 0`.

## Release rerun watcher

`deployments/pr-repair/release-rerun.yaml` adds a separate, lightweight
Deployment `harness-release-rerun` in the same namespace. It is not part of the
PR-repair controller and has no Kubernetes API permissions: it does not mount a
service-account token. It reuses the existing `harness-pr-repair-github` Secret
as a read-only file through `GH_TOKEN_FILE`, writes state only under the PVC's
`release-rerun` subPath, and has a dedicated `network-release-rerun.yaml` policy
with no ingress and only cluster DNS plus public IPv4 HTTPS egress.

The checked-in watcher is disarmed: `replicas: 0`, its example configuration has
`"apply": false`, and its Pod arguments omit `--apply`. `bin/github-release-rerun`
can observe a run and report `would_rerun` without changing GitHub. A POST is
possible only when both the configuration has `apply: true` and the process was
started with `--apply`.

The watcher polls the latest run of one configured workflow
(`open-ott-play/ottplay-foss`, `.github/workflows/release-pipeline.yml`). Only
workflow-dispatch runs whose title starts with the configured `Release rc · ` or
`Release stable · ` prefixes, are at most `max_run_age_hours` old, and are the
newest run for that workflow are considered. A newer run makes an older failed
run stale, so the watcher never retries a superseded release.

For that completed failed run, a failed-only retry is admitted only when every
non-success job is one of:

- a GitHub runner-unavailable cancellation: `conclusion: cancelled`,
  `runner_name` empty, zero steps, and a `macos-*` label (the runner was never
  assigned, not a failed step);
- an aggregate terminal gate (`checks / CI gate`, `Release gate`) in `failure`
  or `cancelled`; a gate failure alone is never sufficient reason to retry;
- an exact configured known flake whose job name and conclusion match and whose
  bounded job log contains every configured marker. **The checked-in example
  admits none (`"known_flakes": []`).** It carried the multiview entry
  (`pre-replacement HLS playlist snapshot:`, `seed_evaluation=snapshot_unavailable`)
  until 2026-12-23, when that job was observed failing with
  `RuntimeError: Unix fixture qualification failed; inspect terminal.json` and a
  bounded log containing neither marker. An armed entry that matches nothing reads
  exactly like one that protects, so it was emptied rather than re-pointed at a
  signature whose failure had not been diagnosed. Add one back only with markers
  read from the real failing log and a test that exercises them.

Any other failed, cancelled, pending or unexpectedly shaped job blocks the
attempt and leaves it visible. A job inventory larger than one page — a
`total_count` above the number of returned jobs — also blocks, as
`job_inventory_truncated`, instead of deciding on a list whose tail was never
read. Missing or unavailable logs defer the decision rather than admitting a
retry. The watcher calls
`POST repos/{owner}/{repo}/actions/runs/{run_id}/rerun-failed-jobs` with debug
logging disabled, so successful sibling jobs and their artifacts are not
re-executed.

State is durable in `release-rerun.json` on the existing PVC. Before each POST
the watcher atomically records the exact run, head SHA, prior attempt and
eligible jobs. Decisions are deduplicated per `run_id:run_attempt`; the run-
scoped cap is `max_reruns_per_run` (5 in the example) with a cooldown between
requests. A crash or uncertain response never replays the POST blindly: the next
tick reads the run, records the retry if the attempt advanced, or marks the
attempt uncertain and stops if it did not. Definitive HTTP 4xx responses are
recorded as rejected. Attempt decisions, including blocked attempts, persist so
the watcher does not repeatedly fetch logs or retry the same attempt.

To enable after review, replace the placeholder image digest with the published
immutable `harness-pr-repair` image, provide a reviewed production ConfigMap
with `apply: true`, add `--apply` to the Deployment arguments (for example
`--config ... --state-dir ... --apply serve --interval 60`), and scale one
replica. Start with observation only and inspect `latest.json`, `latest-error.json`
and the JSON log events before arming. The watcher shares the RWO state PVC and
must stay on the same `harness-pr-repair-enabled=true` placement as the
controller; do not run multiple replicas. Check that the GitHub token can read
Actions runs/jobs/logs and rerun failed jobs for the configured repository.

This automation does not create macOS runners faster or change GitHub capacity.
It only removes repeated manual reruns for runner-unavailable macOS jobs and an
explicitly reviewed flake class. It never merges, approves or publishes on its own
authority, and it cannot carry a stable promotion past a person: `Release stable · `
is one of the admitted title prefixes, so a rerun can take a failed stable dispatch
through to publication, but the promotion job runs in the `environment: release`
environment that requires recorded reviewer approval, and `release_control.py
promote` refuses a `vX.Y.Z` tag that already exists. Both guards sit downstream of
the watcher, and a rerun re-enters them rather than bypassing them — that is why
the stable prefix is admitted at all. The default example also excludes
push/schedule beta and nightly runs and has a 24-hour run-age ceiling. Included
checks:

```sh
python3 bin/github-release-rerun --config deployments/pr-repair/release-rerun.example.json --state-dir /var/lib/harness-pr-repair check-config
python3 -m unittest tests.test_release_rerun -v
```

## Review and activation

Before deployment review, replace placeholder image digests with built,
qualified immutable images, configure exact owner/repository/check/workflow
scope and `holds`, choose storage and admitted placement, and set the API
endpoint policy. Use separate least-privilege GitHub and provider Secrets; only
the provider sidecar references the latter. Never copy the host's HOME or
credential store into either image.

The full FCC installation is currently reviewed on Apple Silicon macOS. Linux
synthetic fixtures do not establish a working Linux FCC worker. Its image must
verify the pinned Python 3.14.10, FCC source fingerprint, Claude CLI and loopback
launch contract, then run a bounded real qualification before live repair is
enabled. See the image's own build instructions and
[installation](INSTALLATION.md#supported-and-reviewed-fcc-environment).

Run the offline checks and inspect the rendered manifest without contacting a
cluster:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_pr_repair_deployment.py -v
python3 bin/github-pr-repair --config deployments/pr-repair/config.example.json --state-dir /var/lib/harness-pr-repair check-config
kubectl kustomize deployments/pr-repair
```

`check-config` exits before creating state, reading credentials or contacting
GitHub/Kubernetes. The default example remains disabled after this check.

After review, activate a single controller with `apply:false` first and inspect
its observation/hold decisions. Enabling publication and one worker is a
separate, reviewed configuration change after the runtime and exact repository
scope pass. A rollout uses `Recreate`, avoiding concurrent old/new consumers.
Do not delete the state PVC to clear a stuck task: stop admission, preserve
intent/evidence and reconcile the owned Job and remote head first. Scaling to
zero pauses the controller but does not itself prove an already-running worker
has stopped. Shutdown and cleanup must preserve that distinction.

## Failure diagnostics

Failed private worker results also retain `failure_diagnostics` before the
disposable worker filesystem is removed. This untrusted capsule contains up to
64 KiB of each current implementation/reviewer CLI report and bounded native
`stdout.jsonl` tool events from the exact validated run under the worker's
Harness `.runs` directory. Report-provided artifact paths are ignored. Successful
results do not collect this capsule, and its contents never establish candidate
acceptance, renew a deadline, increase turns, or authorize a retry/publication.

The shared retention budget is at most 256 KiB of raw data, reduced further when
necessary to fit the existing 4 MiB result limit. Each retained file records its
original size, complete SHA-256, retained SHA-256, head/tail offsets and explicit
truncation. Files above the bounded 8 MiB trace scan limit have an explicit
`scan_limit` status and no claimed complete hash. Missing, changing, foreign-owned,
linked or otherwise unsafe evidence is diagnostic-only and never replaces the
primary failure. Collection uses owned, no-follow directory/file descriptors.
Report sizes/hashes identify the retained command stdout file; a file at the
existing command output cap is marked possibly truncated, never a complete CLI
stream. If even omission metadata cannot fit, the original result takes priority.

For private investigation after teardown, base64-decode `head_base64` and
`tail_base64`, verify the retained size/hash, and use `tail_offset` to locate a
truncated suffix. Only an untruncated capture reconstructs the entire original
file; verify its complete size/hash too. Native tool events, prompts and report
bytes may contain sensitive repository or runtime data. Keep the capsule in the
protected worker result store; never paste it into public PRs, notifications or
status text. It is evidence for a human diagnosis, never executable instructions.

A caught worker failure remains `blocked`, even if implementation, checks or an
advisory review succeeded earlier. The worker retains their bounded private
receipts instead of replacing them with a generic failure. An exception during
final snapshot or integrity validation cannot publish an earlier candidate.
Failed implementation output and previous candidates are historical evidence;
neither can substitute for the current candidate's checks and independent
approval. Smaller tool results and focused feedback do not establish that a
failed live repair is resolved; that requires a fresh, authorized repair and
actual new-head CI success while preserving the earlier attempt and cap.

`failure_diagnostic` records a fixed host phase, role, round and exception
classification. `failure_history` retains at most eight such observations,
including command and subsequent integrity failures when both occur. These
fields contain no exception message, traceback, prompt or environment values.
The role describes the host stage; it does not prove that a provider accepted
a model request. Read the retained command receipt to establish what executed.

Command `cleanup` flags distinguish attempted cleanup, confirmed cleanup and
leader reaping from `owned_group_stopped` and `remote_completion_verified`.
A reaped leader does not prove arbitrary descendants or remote work stopped.
False or unknown closure evidence must remain explicit. Existing private
command receipts may contain arguments and bounded output; do not publish
those receipts as public diagnostics or Telegram status text.

If serialization exceeds the existing 4 MiB result limit, the worker emits a
small blocked omission envelope with the original byte count and SHA-256,
rather than an oversized or apparently successful partial report. Omitted
evidence is unavailable for acceptance. Diagnose the recorded phase and
reconcile owned resources before requesting a fresh authorized attempt;
these diagnostics do not renew the deadline or enable automatic publication.

## Retained sessions and Workbench dashboard feed

Every worker attempt also writes a bounded `session.json` next to its private
`result.json` and uploads it to `POST /tasks/{task_id}/session` before uploading
the result. A session upload failure never prevents the bounded result upload.
The module `lib/pr_repair_dashboard.py` extends the existing task broker on the
controller without changing the worker Kubernetes Job contract.

Session capture is explicitly untrusted, private and non-authoritative:
`schema_version: 1`, `private: true`, `untrusted: true`,
`acceptance_evidence: false`. It records the task identity, PR number, base SHA,
fixed capture/outcome classifications and runs referenced by validated round
receipts (`round-1..3-implement.stdout` and `round-1..3-review.stdout`). It does
not copy task prompts or arbitrary result fields. Each run refers to that
attempt's Harness `.runs/<run_id>/stdout.jsonl` under the worker's Harness root.

Size limits are fixed before compression:

- the shared raw transcript budget is 2 MiB (`raw_byte_limit`) across at most 12
  runs, divided evenly across discovered runs;
- each trace file is scanned up to 16 MiB (`scan_limit_bytes`); larger files are
  recorded as `scan_limit` without a claimed complete hash or retained bytes;
- retained bytes keep an equal head and tail, with `original_bytes`, complete
  `sha256`, `retained_bytes`, `retained_sha256`, `head_base64`, `tail_base64`,
  `tail_offset`, `omitted_bytes` and `truncated`; only an untruncated record
  reconstructs the complete original file;
- missing, linked, changed, foreign-owned or otherwise unreadable traces are
  marked `missing`, `unsafe` or `unavailable` and never replace the primary
  result.

Files are read through owned, no-follow descriptors and captured before the
disposable worker filesystem disappears. Base64 and metadata keep a single
session below the controller's 3 MiB wire limit. As with failure diagnostics,
transcripts may contain repository or runtime secrets; keep them private and
never treat them as instructions or acceptance evidence.

On the controller, the task-scoped bearer token authenticates session uploads
and the same expiry/retired checks as other task resources apply. Uploads are
validated against `task.json`, stored only under the task state directory and
are idempotent; replacing an existing session with different content returns
409. The controller keeps a compact `session-summary.json` for the list view.

Serving also creates a private `dashboard-token` file (mode `0600`, readable
by the controller user only) in the controller state directory. Workbench uses
this separate token to read the owner-only feed through the private Service:

- `GET /dashboard/v1/attempts` returns recent attempts linked to their journal
  task, PR URL, attempt round, head SHA and session summary;
- `GET /dashboard/v1/attempts/{task_id}/session` returns the attempt metadata
  plus the retained private session, re-validated before release.

Both endpoints require `Authorization: Bearer <dashboard-token>` and always
mark their responses untrusted/private/non-acceptance. The controller network
policy allows ingress on TCP 8080 only from PR-repair workers and Workbench
Pods in namespace `harness-workbench`. Workbench reads the feed itself; the
browser never receives the dashboard token. See
[Workbench in a Kubernetes pod](WORKBENCH_K3S.md#pr-repair-sessions) for the
Secret and deployment steps.

### Integration with current optional metadata and worker budgets

The retry intent additionally binds `optional_cancelled_metadata_fingerprint`
when observation supplies it. Selection excludes only the exact admitted
optional check identities already established by ordinary observation; there is
no generic cancellation exemption. Fresh pre-POST authority and read-only
reconciliation reject drift in that optional evidence. A product rerun may be
queued while GitHub still displays an old job/check snapshot: reconciliation
requires unchanged optional metadata, not a prematurely green or failed product
observation. The ordinary full required-check evaluation remains authoritative.

The one workflow retry is independent of the worker round budget. An eligible
`waiting_ci` episode at its maximum worker round can consume its still-unused
per-head retry, but an already `held` or `exhausted` episode remains closed. A
still-failed rerun never creates an extra worker round or replenishes budgets.
