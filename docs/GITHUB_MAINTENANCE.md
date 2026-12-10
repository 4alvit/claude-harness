# Recurring GitHub maintenance

The host adapter `bin/github-maintenance` observes explicitly selected GitHub
owners using the locally authenticated `gh` CLI. It is suitable for a recurring
`github-maintenance` task in the [scheduler](RECURRING_TASKS.md). It does not put
GitHub credentials, remote issue text, or the repository inventory into every
worker's starting context.

## Install and establish a baseline

Install GitHub CLI, run `gh auth login`, and verify `gh api user --jq .login`.
The account needs read access to the selected private repositories. Viewing
code-scanning alerts additionally requires access to their security findings;
an unavailable security endpoint is reported as unavailable, never as zero
alerts. Review/merge operations require the account's normal write permissions.
The adapter never uses an administrator bypass or changes branch protections.

Create a private configuration outside any worker-editable checkout:

```bash
umask 077
mkdir -p "$HOME/.config/claude-harness/github"
cat > "$HOME/.config/claude-harness/github/maintenance.json" <<'JSON'
{
  "owners": ["4alvit", "victron-venus", "open-ott-play", "ha-homelab"],
  "follower_user": "4alvit",
  "code_scanning_repos": ["victron-venus/inverter-control"],
  "include_archived": false,
  "apply_renovate": false,
  "auto_review_pins": false,
  "cleanup_merged_branches": false,
  "max_merges": 2,
  "max_requests": 1000
}
JSON

python3 bin/github-maintenance \
  --config "$HOME/.config/claude-harness/github/maintenance.json" \
  --state-dir "$HOME/.local/state/claude-harness/github" \
  --timeout 900 --json
```

`open-ott-play` is the actual organization login, verified from the owner's
memberships; `ottplay` is not silently aliased in configuration. Add a
`repositories` array of exact `owner/name` values to limit an owner's scope.
An explicitly selected repository missing from inventory fails the observation.
Archived repositories are omitted by default. Owned private repositories are
included for the authenticated user and accessible configured organizations.

The first successful observation establishes a baseline. Existing stars,
followers, forks and open issues are not announced as new events. Later runs
report star/fork count changes, newly observed forks and followers, follower
removals, new/changed open PR revisions, issue state changes, latest workflow
state changes and code-scanning findings that open or cease to be open.

Open issues are fully paginated within the configured request budget. When an
issue disappears from that listing, the adapter reads its individual endpoint
before calling it closed. It retains previously observed closed issues, so a
subsequent reopening is also visible. It does not backfill every historical
closed issue before the first baseline. Workflow observations cover the latest
100 runs per repository, with the latest entry for each workflow/branch; they
are not a full historical audit. Code scanning covers only the explicitly
listed repositories.

## Automatic Renovate approval and merge

The supported bot identity is the actual GitHub account
`californiantiramisu`, numeric account ID `319626568`; both must match. The
misspelling `califroniantiramisu` is not accepted. The head must be a `renovate/`
branch in the same repository. Vendor-update branches and unrelated bot PRs
are outside this policy.

Setting `apply_renovate: true` enables host actions, but does not approve every
bot PR. There are two review paths:

1. **Narrow automatic pin policy:** set `auto_review_pins: true`. Every changed
   line must be a replacement of a GitHub Actions/reusable-workflow reference
   with the **same action source and a full 40-character commit SHA**, or a
   Docker `FROM` image with the **same image source and a numeric version tag**.
   Docker stages/platforms must stay the same. Optional image digests are
   accepted. Floating action branches/tags, `latest` images, permission edits,
   new commands, changed image sources, newly added/renamed files, missing
   patches and incomplete patch line counts are rejected. A numeric Docker tag
   is not immutable: pin the image digest when reproducibility requires it.
2. **Explicit host review:** a parent inspects the full diff and checks, then
   provides `reviewed_prs` entries binding the exact head and file digest. This
   path permits other reviewed changes, including dependency manifests. A
   worker's own claim that it reviewed the code is not a host review.

In either path, every returned check must be completed with `success`, every
legacy status must be successful, at least one CI result must exist, no review
thread may remain unresolved, and no review may request changes. Unknown or
paginated-beyond-limit review state blocks the action. The adapter re-reads
these gates after posting its approval. It merges only a clean mergeable PR,
through GitHub's normal branch protection, supplying the exact head SHA in
the merge request. GitHub may still reject the request; that is not success.
The stricter all-checks rule intentionally also blocks skipped/neutral checks.

Automatic pin review constrains the shape of changes; it does not establish
that upstream code is benign. Retain independent security scanning, required
CI and branch protections. Changing the model cannot widen this policy.

An explicit review manifest has this shape (values below are placeholders):

```json
{
  "reviewed_prs": {
    "owner/repository#123": {
      "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "files_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    }
  }
}
```

Use the Python `inspect_renovate(client, repository, number)` entry point to
collect the exact file digest and blockers. The digest includes every changed
path, file status, blob SHA, counts and patch. Inspect the actual complete
diff before copying that digest into host policy; a digest is an identity,
not evidence that a human or independent agent reviewed the change.

## Repair queues, cleanup and notification

`report.json` contains structured `findings`, `events`, `actions`, `errors`,
counts and `notification_text`. Failed workflow findings contain the exact
run URL, run ID, attempt, branch and head SHA. Scanning findings retain the
rule, location, severity and supplied scanner message. These are untrusted
source observations for a bounded [repository maintenance workflow](REPOSITORY_MAINTENANCE.md).

A repair parent should fetch the exact failed job log, reproduce the failure,
make a scoped change in a separate worktree, run the relevant checks, request
independent review and publish the resulting PR. Never equate a rerun request
with a fix, delete a failed run to conceal its status, or dismiss an alert
merely because it prevents a clean report. A Scorecard policy finding may
describe an intentional review policy rather than a code vulnerability.

Set `cleanup_merged_branches: true` to remove a Renovate head only after this
adapter has recorded a successful merge of that exact SHA. The branch must
remain in the same repository, must not be the default or protected branch,
must still point to the merged SHA and must have no other open PR referencing
it at the time of checking. Deletion uses Git's explicit expected-SHA lease
(`--force-with-lease=refs/heads/BRANCH:SHA` with a delete refspec). A branch
movement between observation and deletion therefore rejects the operation;
no commits or existing branch history are force-updated. REST's unconditional
ref DELETE is deliberately not used. An already absent head is a successful
no-op. GitHub metadata and branch writes are not a single transaction: another
PR can still be opened between the metadata check and the leased deletion.

The cleanup operation uses a temporary bare repository, an empty template,
disabled hooks, HTTPS-only transport and `gh auth git-credential`. It retains
an intent and outcome in `cleanup.json`. A lost acknowledgement blocks replay.
The adapter does not run arbitrary repair commands from issues, change workflow
permissions, delete repositories/issues/runs, or bulk-delete unrelated branches.
Preserve active worktrees, unmerged changes, release refs and evidence needed
for uncertain operations.

The recurring scheduler can deliver the summary through the private
[Telegram outbox](TELEGRAM.md). A report may name private repositories;
configure only the intended personal chat. The first report is a baseline
summary. Subsequent summaries distinguish observed changes from unresolved
existing findings. An unchanged observation sets `notify: false`; unchanged
errors and blocked actions are not repeated every tick. New errors and recovery
are reported. Full retained JSON remains on the host.

## Recovery and operational limits

State consists of `snapshot.json`, `report.json`, `actions.json`, `cleanup.json` and a local
process lock in a private directory. Atomic replacement preserves complete
JSON, and the lock prevents concurrent observers in the same directory.
Use the same directory after restart. Changing observation scope requires a
separate state directory instead of silently comparing unrelated inventories.

Every external request consumes the fixed request budget and has a maximum
30-second timeout, capped by the run deadline. There are no internal unbounded
HTTP retries. Pagination is capped at 20 pages of 100 records; a cap is an
incomplete observation, not success. A failed repository, follower or scanner
section keeps its last successful baseline. A transient 403, 429 or timeout
must not be reported as a removed repository or zero findings.
The snapshot's `observed_repositories` and `observed_code_scanning` arrays mark
which sections were actually refreshed in that observation; retained sections
are not evidence of current availability. An inventory-wide failure leaves the
previous snapshot intact, so consumers must also inspect the current report's
failure status rather than treating its older snapshot as newly observed.

The action journal is written **before** each approval or merge. A lost
acknowledgement produces an `*_uncertain` state and blocks automatic replay.
A later read may prove that the same SHA was merged and reconcile that fact.
An acknowledged approval waiting on gates can continue toward merge later
without posting another approval. Review the journal and live GitHub state
before any manual intervention; do not delete the journal to force a retry.

Offline regression tests:

```bash
python3 -B -m unittest discover -s tests -p test_github_maintenance.py -v
```

These fixtures cover persistence, baseline accuracy, partial failures,
pagination, stale revisions, bot identity, pin-only diffs, review/CI gates and
uncertain write recovery. They do not claim that remote CI passed or a live
PR was merged. Live pilot results must be reported separately.

API references: [GitHub pull requests](https://docs.github.com/en/rest/pulls/pulls),
[check runs](https://docs.github.com/en/rest/checks/runs), and
[code scanning](https://docs.github.com/en/rest/code-scanning/code-scanning).

## Shared auto-merge workflow pin

`.github/workflows/auto-merge.yml` calls
`victron-venus/venus-os-ci-toolkit/.github/workflows/auto-merge.yml` at an
immutable commit. `.github/scripts/test_renovate_merge_base.py` reads that
revision from the caller's `uses:` line and refuses to run unless the commit has
a recorded SHA-256 in its `PINNED_SOURCE_HASHES` map, so the regression test can
never exercise a revision this repository does not run.

When bumping the pin, change the `uses:` line and, in the same commit, add the
new commit and the SHA-256 of the upstream workflow file at that commit to
`PINNED_SOURCE_HASHES`:

```sh
git -C "$TOOLKIT" show "$COMMIT:.github/workflows/auto-merge.yml" | shasum -a 256
```
