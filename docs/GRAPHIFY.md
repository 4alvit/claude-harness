# Graphify Cloud analysis

The explicit `graphify` worker profile connects to the hosted Streamable HTTP MCP
endpoint `https://api.graphify.com/mcp`. It supplies bounded code-graph queries
for repository discovery, callers, dependencies and change impact. Workers use
strict MCP configuration: a Graphify entry in a normal Claude configuration alone
does not make it available inside a Harness task. Select this profile explicitly;
it is not automatically added to every worker or to `full`.

`workspace-graphify` combines the normal workspace tools (`Read`, `Edit`, `Write`,
`Glob`, `Grep`, `Bash`) with the same read-only Graphify tools, so source
verification and repair can use the graph without a second read-only task. Both
profiles load the reviewed `mcp.graphify.json` configuration. The Workbench and PR
repair images generate that configuration without credentials. PR repair policy
accepts `"graphify": true` to run implementation with `workspace-graphify`; the
read-only review stage stays on `workspace`. A worker still needs its own Graphify
OAuth session, and a credential-free k3s worker cannot authenticate until that
access is provisioned for its service environment.

## Connection and authentication

Graphify uses OAuth with browser sign-in and scope `graphify:query`; no API key
belongs in the endpoint, committed configuration or task prompt. Authenticate as
the same OS user that runs the worker:

```bash
claude mcp login graphify
python3 bin/graphify-check
python3 bin/graphify-check --live
python3 bin/harness profiles
```

A connected configuration is only a prerequisite. Confirm the actual worker
receives the selected Graphify tools and retains a successful useful query result.
Do not infer working OAuth from an HTTP endpoint or CLI being installed.
Headless services need their own supported OAuth access under their service user;
they do not inherit a desktop user's login merely because configuration matches.
Do not copy desktop credentials into a repository or task payload.

## Query before broad source exploration

For a source-analysis task, select `graphify` and follow
[`instructions/graphify.md`](../instructions/graphify.md). First call
`list_workspaces` to verify the active workspace, then `list_repositories` and
`graph_stats` to establish repository availability and freshness. The intended
workspace for this installation is `org-4alvit`. The read-only profile excludes
`set_workspace`: if the active workspace differs, configure it in an authorized
interactive session and check again; do not silently use a different workspace.

Use `graphify_find` for symbol fragments. The permitted relationship tools are
`graphify_callers`, `graphify_callees`, `graphify_references`, `graphify_trace`,
`graphify_file_neighbors`, `graphify_impact` and `graphify_tests_for`.
`review_status` reads review status. The exact allowlist is defined by
`lib/tool_capabilities.py` (`GRAPHIFY_READ_TOOLS`). The endpoint's `tools/list`
response supplies schemas, but does not expand this profile's permissions.
Query tools can record questions in workspace trail memory where that feature is
enabled; avoid secrets in questions and check the workspace data policy.

The graph represents the last indexed default branch, not the local working
tree or PR head. Verify relevant source ranges and current changes using a
separate approved workspace or semantic task. Direct exact-string search remains
appropriate for errors, configuration keys and unindexed material. Missing
results or incomplete index coverage do not prove absence of a dependency.

## Failures and evidence

`bin/graphify-check` validates configuration only. With `--live`, it checks the
ambient Claude MCP connection and OAuth status; it does not execute a graph query
and reports `query_verified: false`. A Graphify OAuth connection is independent
of the selected model backend authentication: both must work for an end-to-end
worker query. A connected OAuth server alone does not certify worker execution.
A successful connection check is not proof that a graph query succeeded. Preserve useful
worker evidence: selected profile/tools, workspace and repository, index revision
or timestamp if returned, actual tool name and result, and any coverage limits.
Never include OAuth tokens, client secrets or raw credential configuration.

On missing tools, authentication failure, wrong workspace, missing repository,
stale index or service error, report that condition and route a bounded targeted
source/Serena fallback explicitly. Avoid blind retries and broad full-tree reads.
A report must distinguish Graphify evidence from fallback findings and must not
claim successful Cloud analysis when only configuration or an offline graph was
examined.

## Workspace inactivity and PR reviews

A Free workspace older than seven days pauses after seven days without use.
Official documentation counts member app sign-in, hosted MCP calls and Ask
questions as use. While paused, existing graphs stay readable, but indexing,
linked-graph builds and PR reviews stop. The workspace does **not** resume itself
when a query succeeds. Owners, admins and members can click **Resume** on the
**Workspace paused** banner in **Repositories**; billing-only members cannot.
For this installation: https://app.graphify.com/org-4alvit/repositories.
After resume, Graphify queues catch-up indexing for repositories that changed.
Use meaningful analyses, not synthetic keepalive activity.

PR-review enablement is separate from MCP access. A later PR push alone does not
start a fresh review. After confirmed resume and repository PR reviews being
enabled, an authorized repository owner/member/collaborator can request the
current head with `@graphify review`. `review_status` only reads status. Confirm
the reviewed commit before interpreting findings. This integration does not
post PR comments or change review settings automatically.

## Cloud versus local graph input

The installed open-source `graphify` CLI and the optional
[`bin/graph-context` adapter](GRAPH_CONTEXT.md) are separate paths. The latter
converts an already-produced graph plus manifest into a bounded advisory
attachment; it does not call Cloud MCP, authenticate, generate a graph or resume
hosted reviews. Running a local CLI is not evidence of hosted workspace activity.

## Official references

- [Hosted MCP, tools, OAuth and workspace sessions](https://docs.graphify.com/platform/graphify-mcp)
- [Check the agent connection](https://docs.graphify.com/platform/verify-connection)
- [Free-workspace inactivity and resume](https://docs.graphify.com/platform/support/pricing#inactive-free-workspaces)
- [PR-review triggers and settings](https://docs.graphify.com/platform/reviews)

These service rules were checked on November 7, 2026. Live authentication,
workspace resume and useful query execution must be verified separately; this
page does not certify their current status.
