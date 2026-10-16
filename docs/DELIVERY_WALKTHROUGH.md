# From a repository goal to a verified delivery

This walkthrough shows how a parent coordinates bounded workers, checks their
output and publishes one accepted change. The example task is a **reported UI
regression: changing the Workbench language must preserve an unsubmitted task
and its selected provider**. It is a maintenance scenario to adapt, not a claim
that this defect currently exists. If the report cannot be reproduced, record
that outcome instead of manufacturing a code change.

![Bounded implementation, independent checks, review and delivery](assets/agent-workflow.svg)

Use the [native installation](NATIVE_CLAUDE.md) when only Claude is installed,
or the [FCC installation](INSTALLATION.md) for a reviewed FCC route. Both use
the same acceptance process. Commands below are separate stages for an
authorized parent, not an unattended script. Replace every `/ABSOLUTE/...`
path with an existing, authorized location before running a stage.

## 1. Write the goal and establish the baseline

Record the repository, base commit, issue or reproduction, allowed files,
non-goals, required checks, resource budget and publication authority. For this
example the allowed change is the language-switch/form behavior and its
regression test; new dependencies, API changes and unrelated refactors are out
of scope. Acceptance requires preserving the form value and provider across all
five maintained languages, unchanged API values, passing relevant tests and no
unresolved review findings.

The parent inspects repository instructions and the current branch, reproduces
the behavior, and prepares an isolated Git worktree. Keep private prompts and
logs outside the files the implementer may edit. Direct `harness run` uses the
supplied workdir; it does not create that worktree. Coordinator `edit` mode and
the [durable code workflow](CODE_WORKFLOWS.md) provide managed candidate
worktrees when that lifecycle is preferable.

Set these values in the parent terminal, using the appropriate configured
Python environment:

```bash
harness_root="/ABSOLUTE/PATH/TO/HARNESS"
candidate_dir="/ABSOLUTE/PATH/TO/ISOLATED/CANDIDATE"
evidence_dir="/ABSOLUTE/PATH/TO/PRIVATE/EVIDENCE"
git -C "$candidate_dir" status --short --branch
git -C "$candidate_dir" rev-parse HEAD
```

Retain the baseline test output, including failures. A red baseline is not a
passing result to subtract silently later. Agree on any coverage gate before
work begins: for example, both line and branch coverage strictly above 80% for
a named component with fixed exclusions. A test count is not coverage evidence.
The [maintenance example](examples/repository-maintenance/README.md) includes a
separate coverage gate and a versioned campaign/checkpoint template.

## 2. Give the implementer a small, bounded task

Create a UTF-8 file at `$evidence_dir/implement.txt` containing the actual
reproduction, permitted paths and this task contract, adapted to the issue:

> Reproduce the reported loss of an unsubmitted task or selected provider during
> a language switch. If it does not reproduce, identify what you inspected and
> leave the implementation unchanged. Otherwise make the smallest correction
> in the approved UI files and add a regression test that fails before the fix.
> Preserve all five locales, API values and terminal connections. Do not add
> dependencies, relax checks, commit, push, merge, deploy or launch other agents.
> Report changed files, the causal explanation, tests actually performed and
> remaining uncertainty. The parent will run the acceptance checks separately.

Choose **one** launch command. A native installation can use its authenticated
Claude account without FCC, OpenCode or agy:

```bash
python3 "$harness_root/bin/harness" run \
  --backend claude-native --auth subscription --model sonnet \
  --profile workspace --workdir "$candidate_dir" \
  --only-tools Read,Glob,Grep,Edit,Write \
  --timeout 600 --max-turns 20 --task-file "$evidence_dir/implement.txt"
```

An already configured FCC installation can instead use a currently eligible
route. Check the catalog before launching; availability and account limits
can change:

```bash
"$harness_root/bin/models" list
python3 "$harness_root/bin/harness" run \
  --backend fcc --model north \
  --profile workspace --workdir "$candidate_dir" \
  --only-tools Read,Glob,Grep,Edit,Write \
  --timeout 600 --max-turns 20 --task-file "$evidence_dir/implement.txt"
```

These launches intentionally omit Bash; the worker can inspect and edit the
approved work, while the parent owns command execution and test receipts. An
automated run also receives the structured reporting tool. Exact tool selection
limits available tools, but it is not an OS filesystem sandbox. Time and turn
limits bound this run, not every future iteration or the account's total usage.
The worker receives this task and selected instructions, not the whole parent
conversation. Add an optional skill only when the task needs it.

## 3. Freeze the candidate and run host checks

Read the retained run record and actual diff. Verify that it matches the allowed
scope. The parent prepares a normal signed candidate commit under the
[repository publishing policy](DEVELOPMENT.md), then records its SHA and keeps
the tested tree unchanged. A new edit invalidates affected check/review evidence.
Do not publish the coordinator's private, unsigned candidate transport refs.

For this UI example, with the repository's existing pinned dependencies already
installed, the parent runs:

```bash
(
  set -euo pipefail
  cd "$candidate_dir/workbench/ui"
  npm run check 2>&1 | tee "$evidence_dir/ui-check.log"
  npm run build 2>&1 | tee "$evidence_dir/ui-build.log"
  npm run test:browser 2>&1 | tee "$evidence_dir/ui-browser.log"
)
```

The order matters: browser fixtures must exercise the newly built assets.
`pipefail` prevents a successful log writer from hiding a failed check. Retain
the command exit status, candidate SHA, tool versions and logs. Missing
dependencies require the documented DIRECT installation procedure, not an
unrecorded change to the lockfile or a disabled TLS check.

Add the repository's required full checks before publication; these focused
UI commands do not replace them. Inspect the form in the browser at desktop and
narrow sizes, including long labels. Measure the initial static import graph
separately from optional locale chunks using [the payload method](UI_PERFORMANCE.md).
Do not infer rendering, coverage, provider access or latency from a build alone.

## 4. Ask a fresh worker to review the actual candidate

Provide a frozen review checkout, the exact candidate SHA, the original goal,
changed hunks, relevant surrounding files and absolute paths to host receipts.
Create `$evidence_dir/review.txt` with that evidence inventory and a review
request: look for behavioral regressions, tests that cannot catch the original
defect, changed API values, missing locale cases and unsupported claims. Require
file/line locations, consequences and an explicit list of checks not performed.

Use a fresh native worker with read/search tools only:

```bash
review_dir="/ABSOLUTE/PATH/TO/FROZEN/REVIEW/CHECKOUT"
python3 "$harness_root/bin/harness" run \
  --backend claude-native --auth subscription --model sonnet \
  --profile workspace --workdir "$review_dir" \
  --only-tools Read,Glob,Grep \
  --timeout 300 --max-turns 12 --task-file "$evidence_dir/review.txt"
```

For a configured FCC reviewer, replace the native backend/auth/model options
with `--backend fcc --model north`, or another eligible reviewed route.
A fresh session separates the review from the implementer's conversation;
it does not eliminate correlated model mistakes. A read-only reviewer cannot
claim to have executed the host commands merely because it read their logs.

The parent checks findings against the candidate and retained evidence. If a
finding is real, give the implementer a bounded repair task, create a new
candidate and repeat the affected checks and independent review. Fixing the
code while retaining approval of the previous SHA does not complete this stage.

## 5. Publish the accepted revision and follow CI through merge

Only the authorized parent publishes. Record the accepted SHA, verify normal
signed outgoing commits, push the reviewed branch and compare the remote head
with that SHA. Reuse an existing PR/MR for this change when present. Explain the
problem, resulting behavior, tests and remaining limitations in its description.

Follow the [GitHub/GitLab command appendix](examples/repository-maintenance/FORGES.md)
for exact commands and head guards. Require every named CI gate to exist and
pass for the intended revision; a green branch summary, missing check or a
different head is insufficient. Inspect failed logs, repair the cause and
repeat the relevant local checks before pushing the new SHA. Keep retries
bounded; do not disable gates to obtain a green status.

Before merging, recheck head, reviews, target-branch changes and the project's
queue/train rules. A queued merge is not a completed merge. Afterward inspect
the forge's merged state and resulting commit. If a push or merge response is
lost, reconcile the remote state before retrying; the first request might have
succeeded. Merge does not install the new harness or reload existing sessions.
Use the separate [upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation)
when installation is also authorized.

## 6. Continue without losing the goal

Close the iteration with the goal/version, base and accepted SHAs, evidence
paths, test/coverage results, review findings, PR/MR status, actual costs or
limits observed, remaining issues and the next measurable hypothesis. Carry
this compact checkpoint into a fresh parent context instead of copying an
ever-growing transcript.

Choose a finite number of iterations, such as 2 or 5, and explicit total
time/job limits. The [campaign scheduler](CAMPAIGNS.md) enforces its configured
finite limits; the [broader maintenance contract](REPOSITORY_MAINTENANCE.md)
defines acceptance and continuation policy. A request for 300 iterations or
ongoing maintenance still needs bounded batches and periodic reassessment.
Stop or replan when the next change has no demonstrated benefit, the goal is
met, authority is missing or the budget is exhausted. Repetition alone cannot
guarantee perpetual improvement.

## Measured result: five languages with a bounded payload increase

The five-language UI implementation provides a concrete measurement example,
separate from the hypothetical regression task above. The
[15 October snapshot](assets/bundle-metrics.json) compares the initial import
graph with baseline `1ce53905e8e0911023401dc7203039b6085c4c31`:

![Measured initial payload and on-demand language catalogs](assets/language-payloads.svg)

- Initial JavaScript: **338,733 → 342,328 bytes**, an increase of **3,595 bytes
  (1.06%)**.
- Initial JavaScript gzip sum: **87,093 → 89,001 bytes**, an increase of
  **1,908 bytes (2.19%)**.
- Optional catalogs, gzip: Russian **15,991**, German **14,453**, Spanish
  **14,085** and French **14,131 bytes**. Only the selected non-English catalog
  is needed; these sizes are not all part of the initial English load.
- Recorded UI checks: **16 locale/static checks** and **20 Chromium browser
  tests** passed, including saved preferences, form preservation and terminal
  connection continuity. This is not a coverage percentage or a live-provider test.

The [measurement method](UI_PERFORMANCE.md) specifies static imports, gzip
settings and exclusions. These are file sizes, not measured speed, memory or
network transfer. Catalogs and these documentation assets are not inserted into
worker prompts. [Validation](VALIDATION.md#2026-10-15--installer-recovery-five-languages-and-documentation)
records the broader evidence and limitations;
[PR #31](https://github.com/4alvit/claude-harness/pull/31) records final immutable-source
checks and CI/publication status. Neither this example nor a worker's success
report substitutes for that revision-specific evidence.
