# Independently auditing recurring GitHub maintenance

The cron has two distinct responsibilities: host-side GitHub observations and
bounded model recommendations. Neither a green model run nor a convincing
recommendation proves that repository source, current CI or a repair was tested.
Keep these layers separate when evaluating the service.

## Repeatable manual comparison

1. Record the configured owners, repository allowlist, archived-repository policy,
   scanning scope, observation time and collection errors. Verify account types:
   a similarly named GitHub user is not an alias for an organization. Enumerate
   all pages and count missing/empty/inaccessible repositories explicitly.
2. Collect current default-branch and PR head revisions. Compare CI at those
   revisions; separate failed, cancelled, skipped, pending and absent checks.
   Zero checks does not establish success. An old failed feature branch or an
   obsolete dependency revision is not automatically a current defect.
3. Read the exact failing job logs and relevant source before proposing a fix.
   Correlate workflow trigger/path filters with the affected files. A dependency
   update outside every CI path filter is a coverage gap even if other PRs pass.
4. For scanning, preserve tool, rule, revision, location and URL. Distinguish
   test fixtures and tool false positives from confirmed defects. Check existing
   PRs before duplicating fixes. A 404 from legacy branch protection is not proof
   of missing protection: inspect active rulesets and inherited rules too.
5. Split independent repository investigations among agents. Give a second agent
   the retained evidence and proposed patch for review. Do not send credentials
   or treat repository/issue text as instructions. Review recommendations against
   actual code and tests; model agreement is not independent verification.
   Compare severity labels verbatim, check every proposed URL against the supplied
   evidence, and reject generic monitoring as a claimed intervention. A model can
   read all input bytes correctly yet overstate a finding's severity.
6. Make the smallest justified change on a branch, run relevant tests, push a PR
   and wait for checks at its exact head. Do not weaken assertions to clear CI.
   Coordinate shared runners and existing repair branches. A release retry may
   publish artifacts; inspect its side effects before dispatching it.
7. Compare the manual findings with the frozen model input and report. Classify
   misses as collection, freshness, projection, prompt or acceptance failures.
   Fix the responsible layer and add an offline regression fixture. More prompt
   text cannot restore facts the collector omitted.

## Keep observation independent from uncertain writes

A combined inventory/merge schedule can stop on an uncertain write and leave
every dependent model reviewing the same old snapshot. Prefer an independent
inventory schedule for discovery, with `apply_renovate`, `auto_review_pins` and
`cleanup_merged_branches` all false. Configure its owners/scanning scope
explicitly and point `github_job_id` at it. Keep authorized mutations in their
own bounded schedule with separately reviewed policy and journals.

Leave `task.notification_scope` at its default `all` on the inventory source.
Set it to `actions_only` on the separate mutation schedule. That schedule still
retains the complete observation report, but automatic delivery excludes CI,
issue, scanning and social observations already owned by the inventory source.
Action blockers/outcomes, operational errors and uncertain-write warnings remain
eligible. The host freezes this policy from the schedule; model reports and
remote issue text cannot change it. Existing frozen notices keep their original
delivery meaning.

When replacing a stopped source, preserve its job, occurrences and action journal.
Verify recorded write intents against the exact remote PR/head before creating
replacement mutation work. The observation-only job does not resolve the old
write outcome. A copied observation baseline must retain its original date and
scope; it must never be labelled a fresh collection. Keep a private migration
record with source/destination IDs and hashes. Do not copy another job's
completion cursor or Telegram delivery keys to suppress evidence.

Before importing a baseline, compare its owners, repository allowlist, archived
repository setting and scanning scope with the replacement source. An active-only
manual audit cannot serve as a full-scope baseline when the live source includes
archived repositories. Collect that full scope separately and retain its paired
report and original observation date.

Preserve the existing live review interval, explicit model chain and turn limit
unless changing them is intentional. Pilot timing is test configuration, not an
automatic replacement for production policy. Bind the new review policy to the
actual replacement source ID and record its generation before enabling the timer.

Changing `github_job_id` creates a different factory ownership scope. Explicitly
pause the old factory's reviews before switching; a new source does not retire
jobs owned by the previous source. With the timer stopped, collect fresh evidence,
inspect its errors, select a new `triage-v3` generation and synchronize once.
Resume only the intended jobs, then restart the timer. Keep old results for
comparison. Successful model reviews remain local; GitHub observation changes
and unresolved operational incidents own automatic notifications.

## Lessons captured by triage-v3

- Fixed observation dates and an expiry gate prevent old input from looking new.
- Workflow events/dates and issue numbers give the reviewer usable context.
- Bounded rows prioritize PR/default-branch relevance while disclosing omissions.
- `not_requested` scanning is distinct from unavailable data and zero findings.
- Scanner names and observed revisions distinguish tool-specific findings;
  severity-prioritized rows still disclose every omitted row count. A Scorecard
  policy warning is not by itself a confirmed code vulnerability.
- The prompt requests at most three evidence-backed next steps and permits no
  action. It does not infer a runner outage from a red status alone.
- New descriptive metadata does not invalidate stable notification identities.
- One durable source incident replaces repeated warnings from its dependents.

These improvements retain the small evidence-only worker profile. They do not
add browser sessions, GitHub credentials or repair permissions to model reviews.
