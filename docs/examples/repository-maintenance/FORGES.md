# Publish a maintenance iteration to GitHub or GitLab

This is an operator appendix, not an automatic harness feature. The trusted
parent runs these commands only within the campaign's publishing authorization.
Workers produce candidates and evidence; a workflow marked `ready` does not
commit, push, merge, deploy or establish independent acceptance.

Commands below are separate, gated examples, not a script to execute end to end.
Run them in the reviewed delivery checkout. Set every `campaign_*` variable to a
real value from the campaign record: branch, base branch, title, absolute body
file, tested commit, PR/MR number and returned run/pipeline IDs. Confirm the
current forge account, host and repository before publishing. Examples assume
the reviewed `origin` and CLI default repository agree; forks or another host
require explicit repository/host selection. Never put credentials in these files.

## Establish a publishable revision

Integrate the independently reviewed candidate's file changes into the delivery
branch, preserving unrelated work. Follow the project's signing policy and
[the harness publishing procedure](../../DEVELOPMENT.md). Its private candidate
commits under `refs/harness/candidates/` are unsigned transport objects: never
push those refs or use those commits as delivery history.

Stage explicit reviewed paths, create normal signed commits, verify signatures
for every outgoing commit, and run the required acceptance checks against the
resulting tree. Record the accepted commit as `campaign_tested_sha`. Changes
after acceptance invalidate the corresponding evidence until rechecked.

```bash
git status --short --branch
git remote -v
git log -1 --format='%H %G? %s'
test "$(git rev-parse HEAD)" = "$campaign_tested_sha"
git push -u origin HEAD
git ls-remote --exit-code origin "refs/heads/$campaign_branch"
```

Compare the remote SHA with the accepted SHA. A successful local test is not
proof that the intended revision reached the forge. A failed or interrupted
push may still have changed remote state; reconcile it before retrying.

## GitHub

Find an existing PR before creating one. Reuse it when it represents this same
iteration. The body file describes the final behavior, evidence and limitations.

```bash
gh pr list --head "$campaign_branch" --state open
gh pr create --base "$campaign_base" --head "$campaign_branch" \
  --title "$campaign_title" --body-file "$campaign_body"
```

After obtaining `campaign_pr`, inspect its current head and checks:

```bash
gh pr view "$campaign_pr" \
  --json url,state,isDraft,headRefOid,baseRefOid,reviewDecision,mergeStateStatus,statusCheckRollup
gh pr checks "$campaign_pr" --json name,bucket,state,workflow,link
gh run list --commit "$campaign_tested_sha" \
  --json databaseId,headSha,attempt,event,status,conclusion,url
```

Require `headRefOid` to equal the accepted SHA and every named campaign gate to
exist and pass. `--required` alone does not establish that all expected tests
ran. Pending, skipped, cancelled, absent or unreadable required checks are not
passing evidence. Inspect check links for external CI; `gh run` lists Actions
runs, not every check provider. Record run IDs and attempts, not just job names.

For a failed Actions run, obtain the IDs from the preceding evidence:

```bash
gh run view "$campaign_run_id" --attempt "$campaign_attempt" --log-failed
```

Fix the cause, repeat relevant local verification, push, and inspect the new
revision's checks. Do not disable tests, loosen coverage or add skips to make
the status green. Retry an infrastructure failure only with recorded cause and
a finite retry limit. Check the current head and approval state again before
merging. For a project that uses squash merges:

```bash
gh pr merge "$campaign_pr" --squash --match-head-commit "$campaign_tested_sha"
gh pr view "$campaign_pr" --json state,mergedAt,mergeCommit,headRefOid
```

Use the repository's merge strategy. A required merge queue retains its normal
checks; omit the strategy if the queue requires that. Never use `--admin` to
bypass requirements. Queued or auto-merge-enabled means waiting, not merged.
See official [merge](https://cli.github.com/manual/gh_pr_merge),
[checks](https://cli.github.com/manual/gh_pr_checks),
[run listing](https://cli.github.com/manual/gh_run_list) and
[failed-log](https://cli.github.com/manual/gh_run_view) documentation.

## GitLab

Find an existing MR first; only create one if this iteration has none:

```bash
glab mr list --source-branch "$campaign_branch"
glab mr create --source-branch "$campaign_branch" \
  --target-branch "$campaign_base" --title "$campaign_title" \
  --description-file "$campaign_body" --yes
glab mr view "$campaign_mr" --output json
glab api "projects/$campaign_project_id/merge_requests/$campaign_mr"
glab api "projects/$campaign_project_id/merge_requests/$campaign_mr/pipelines"
```

Here `campaign_project_id` is the MR's target project ID. Inspect the current
`sha`, `diff_refs`, `head_pipeline`, merge status, approvals and unresolved
discussions. The MR source SHA must equal the accepted SHA. Obtain the pipeline
ID **and its project ID** from the response; fork pipelines may belong to another
project. Fetch that specific pipeline and inspect its jobs and failed job logs:

```bash
glab api "projects/$campaign_pipeline_project_id/pipelines/$campaign_pipeline_id"
glab api --paginate "projects/$campaign_pipeline_project_id/pipelines/$campaign_pipeline_id/jobs"
glab api "projects/$campaign_pipeline_project_id/jobs/$campaign_job_id/trace"
```

Require every named campaign gate to be present and successful. A branch's
latest green pipeline, an allowed failure, or a skipped/manual required job does
not prove acceptance. `glab ci status` is a useful branch-oriented display,
not sufficient revision evidence. Resolve CI failures through the same bounded
repair and verification process used above.

For an already validated MR without a required merge train, this example requests
an immediate squash merge while pinning the reviewed source head:

```bash
glab mr merge "$campaign_mr" --sha "$campaign_tested_sha" \
  --squash --auto-merge=false --yes
glab mr view "$campaign_mr" --output json
```

Use project policy for the merge strategy and any required train; do not bypass
the train with an immediate merge. Current `glab mr merge` defaults to auto-merge,
so choose that behavior explicitly and distinguish scheduled from completed.
See official [MR creation](https://docs.gitlab.com/cli/mr/create/),
[MR merge](https://docs.gitlab.com/cli/mr/merge/),
[MR API](https://docs.gitlab.com/api/merge_requests/),
[pipeline API](https://docs.gitlab.com/api/pipelines/) and
[job API](https://docs.gitlab.com/api/jobs/) documentation.

## Revalidate moving state and reconcile uncertain outcomes

Both source-head guards pin the source, not the target branch. GitLab
[merged-results pipelines](https://docs.gitlab.com/ci/pipelines/merged_results_pipelines/)
and merge trains test synthetic integration commits. Record the reviewed source
SHA, tested integration SHA and target basis, verifying their relationship;
do not require every pipeline SHA to equal the source SHA. If source, target or
selected pipeline changes, assess which checks/reviews must be repeated. An
unexplained mismatch remains unaccepted.

Agent review is not a substitute for required forge approval. Preserve branch
protection, required approvers and unresolved-discussion rules. After a timeout
or lost response, inspect remote refs and the existing PR/MR before retrying a
push, creation or merge. Do not duplicate requests or force-push over other work.
Finish only after observing the merged state and recording the resulting commit;
otherwise record the precise waiting/blocking condition. Merge does not deploy
the application or update the local harness installation.
