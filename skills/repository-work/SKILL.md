---
name: repository-work
description: Implement a bounded repository change with scoped source inspection, meaningful checks and a reviewable diff using workspace tools.
---

# Repository work

Use `workspace` for Read/Edit/Write/Glob/Grep/Bash, or `full` when the task
expressly requires shared desktop/browser state. `--workdir` selects a working
directory; it is not an OS filesystem sandbox. This skill does not authorize
publishing, service installation, or unrelated configuration changes.

Read applicable project instructions before editing. Locate the relevant source
with `rg`/`rg --files`, then inspect its callers and existing checks. Establish the
requested before/after behavior and the permitted paths. Do not treat sample
configuration, a stale README, or an installed app as proof of the current source
or runtime state.

Before adding a helper, abstraction or dependency, check whether the repository
already supplies it. Reuse or extend a suitable component; explain the missing
behavior when new code is needed. Refine searches around concrete gaps instead
of reading the whole repository. Unavailable external research remains explicit.

For a Git repository, inspect `git status --short` and the relevant diff before
changing files. Preserve unrelated and uncommitted work. If a merge conflict or
overlapping user change prevents a reliable edit, report that concrete conflict;
do not reset, clean, force checkout, or replace the repository to continue.

Implement the smallest coherent change that satisfies the request. Read dependency
and script configuration before choosing a command. Use the existing environment
and lockfile; a check failure is not automatic authorization to upgrade packages
or change global tools. Missing dependencies or external services belong in the
report unless their setup is included in the task.

Run checks that exercise the changed behavior. A build can prove compilation but
does not by itself prove a settings save, network integration, or GUI result.
Separate a check that passed from a skipped or blocked one. After useful checks
pass, inspect the final diff for unintended files and summarize the result rather
than repeatedly running the same suite.

Keep generated outputs in the task's intended location and do not capture secrets
in logs or fixtures. All worker child processes stop when the run ends, including
normal completion. Do not daemonize a development server to escape that lifecycle;
a persistent service needs its own expressly scoped management task.

Make a commit when requested, reviewing exactly what will be staged. A local
change or commit does not imply permission to push, publish a package, deploy,
open a public issue, or change another person's branch. Use only the external
operations already authorized by the task.

Return changed paths, the actual verification command/result, remaining
unverified behavior, and material blockers in the harness JSON report. Do not
claim a fix is complete from a plausible patch or an unexecuted test command.
