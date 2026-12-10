# Graphify source discovery

Use Graphify first for code structure, callers, dependencies and change impact.
Before broad repository listings or exploratory file searches, call
`list_workspaces` and verify the intended workspace, then `list_repositories`
and `graph_stats` for the exact repository. For the household fleet the intended
workspace is `org-4alvit`; do not silently query a different workspace.
Use the exact `repositoryId` returned for the requested full repository name,
never the workspace handle. If that repository is absent or not queryable, stop
graph discovery and report the limitation; do not search unrelated repositories.
Use `graphify_node` to inspect a returned match when needed.

Find symbols with short fragments through `graphify_find`. Follow relationships
with `graphify_callers`, `graphify_callees`, `graphify_references`,
`graphify_trace`, `graphify_file_neighbors` and `graphify_impact` as relevant; use
`graphify_tests_for` to locate related tests. Use only the exact tools permitted
by this profile; an upstream tool catalog does not grant additional tools.
Keep queries scoped and bounded; cite returned paths, lines and index freshness.
The hosted graph follows the indexed default branch. Unmerged and uncommitted
changes require direct source verification. Graph relationships are advisory;
record ambiguous or inferred edges instead of treating them as proved behavior.

Read the identified source ranges to verify findings. Exact error strings,
configuration keys and files outside the index may be searched directly. Do not
claim the graph replaces source verification, tests or required CI.

If tools are missing, OAuth is required, the workspace is wrong, the repository
is unindexed, the graph is stale, or a request fails, state the exact limitation.
Do not describe a failed call as successful analysis. Stop repeated failures;
use an approved targeted source/Serena task as fallback and label that fallback
in the report. This profile does not grant filesystem access; ask the coordinator
to route source verification or fallback to an appropriate profile.

Do not install packages, create keepalive requests, alter shared memory, switch
workspace defaults, start reviews or change repository settings as a side effect
of analysis. A successful hosted query does not prove paused indexing or PR
reviews have resumed. Report tool name, repository, index revision/time when
returned, successful result scope and remaining gaps without credentials.
