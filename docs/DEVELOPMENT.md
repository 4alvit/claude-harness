# Development, verification and publishing

This guide covers changing and pushing the harness source. Installation and
deployment of an approved revision are separate steps in
[INSTALLATION.md](INSTALLATION.md). Read [MAINTENANCE.md](MAINTENANCE.md) for
component ownership, worker boundaries and behavior that changes must preserve.
Canonical technical documentation, comments, task templates and docstrings are
maintained in English. Localized READMEs and operator guides follow the
[internationalization policy](INTERNATIONALIZATION.md). Private run evidence is
never translated or rewritten for publication.

## Establish the change boundary

```bash
git status --short --branch
git remote -v
git log -1 --format='%H %s'
```

Confirm the intended checkout and preserve unrelated local work. This project
uses `git@github.com:4alvit/claude-harness.git`. New work starts on a feature
branch from current `main`; do not push directly to `main`:

```bash
git fetch origin
git switch -c codex/describe-the-change origin/main
```

Replace the example branch name. For a follow-up to an existing PR, continue
its existing branch instead of creating a second PR or resetting it to `main`.
Do not force-push shared history to work around an out-of-date checkout. If a
push is rejected, fetch, inspect the incoming commits and reconcile them while
preserving unrelated changes.

Before changing code, identify the smallest affected component and its tests.
The coordinator, proxy and runner have different lifetimes; a change to one does
not automatically reload another. Keep generated parent configuration and
worker configuration separate. Changes to published flags, schemas, defaults,
failure semantics or compatibility pins need matching documentation and
meaningful regression coverage. Avoid tests that only restate implementation.

## Keep documentation aligned with behavior

- Summarize user-visible additions, fixes, operational requirements and limits
  in [CHANGELOG.md](../CHANGELOG.md), under Unreleased until actually released.
- Put first installation, environment and upgrade instructions in
  [INSTALLATION.md](INSTALLATION.md); symptom/diagnosis/recovery procedures in
  [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
- Maintain the coordinator's architectural contract in
  [COORDINATOR.md](COORDINATOR.md) and exact defaults, fields and bounds in
  [COORDINATOR_API.md](COORDINATOR_API.md). The implementation/schema remains
  authoritative; never document a direct-runner flag as an MCP parameter.
- Record what was actually exercised, its revision/environment and limitations
  in [VALIDATION.md](VALIDATION.md). Label proposals and historical observations
  so that they cannot be mistaken for current support or a fresh benchmark.
- Update the [documentation index](INDEX.md), relevant examples and module
  guides. Keep detailed reference material out of worker startup instructions:
  `WORKER_CONTRACT.md` and selected capability files are context, not an operator manual.

For a documentation-only change, validate relative paths/anchors, code-fence
balance, English prose, CLI flags against source/help, and factual consistency.
Parse illustrative JSON and syntax-check shell/Python examples **without
executing** install, login, mutation or push examples. Placeholder IDs and paths
must be labeled. Use `git diff --check` for whitespace. Such a change does not
require a new live model/GUI run or invented application acceptance claims.

Run `python3 scripts/docs.py check` for local Markdown links/anchors, language
entry points and accessible SVG checks. Regenerate diagrams with
`python3 scripts/docs.py render`; review both the SVGs and the architecture
manual. Maintain wiki source under `docs/wiki`, with publication/export described
in [WIKI.md](WIKI.md). Workbench locale changes also require its locale and browser
tests plus a bundle-size comparison; operator docs must not enter worker context.

## Tests and acceptance

Native-only core changes must also pass `bash scripts/test-native.sh -v` in a
plain Python environment with no FCC package installed (3.13+ on macOS or
3.11+ on Linux, with the required `waitid` process controls). Set
`HARNESS_PYTHON` to that interpreter. CI selects Python 3.11 and 3.14.10 for this
lane, with a fresh per-job virtual environment and no provider packages;
optional installed-Claude catalog
tests are skipped there and remain a separate local loopback check. Workbench
native tests run in the full fixture lane with its normal HTTP dependencies.
This supplements, rather than replaces, FCC regression coverage below.

`bin/mcp_client.py` is a sequential POSIX diagnostic client used by `doctor`
and protocol fixtures. It limits inbound JSON lines to 1 MiB and the pending
queue to 64 objects. Malformed/nonobject input, a queue overflow or input exceeding
the interpreter's JSON nesting limit makes that transport unusable. An observed
protocol error takes precedence over responses still queued, while ordinary EOF preserves complete queued
responses. The request deadline includes nonblocking stdin transmission and the
response wait. A send timeout closes stdin so a partial JSON frame cannot be
combined with the next request. The initialized notification has its own bounded
send. Shutdown reaps the direct server process and stops the reader even when a
different process retains the stdout pipe; it does not kill unrelated children.
Use the context manager or call `close()` after failures. These limits belong to
this diagnostic helper, not to every external parent MCP client. Its regression
tests also run in the native lane without FCC installed.

For code changes, run the relevant fixture tests first, then the required suite:

```bash
bash scripts/test.sh -v
```

Freeze runtime source edits before starting the full suite, including edits by
other agents in the same checkout. The coordinator captures all `lib/*.py`,
`bin/harness` and `bin/harness-mcp` at import; changing them mid-run deliberately
marks that process stale. Later coordinator tests can then fail with a runtime
mismatch even if the files are restored. Finish the edits and start a fresh test
process, or validate an isolated immutable checkout. Do not bypass the identity
guard to make a concurrent editing run pass.

For a checkout using the isolated environment:

```bash
FCC_PYTHON="$PWD/.venv/bin/python" \
  HARNESS_ARTIFACT_PYTHON="$PWD/.venv/bin/python" bash scripts/test.sh -v
```

The [repository testing guide](REPOSITORY.md#repeatable-fixture-tests) explains
dependency pins, Node/Poppler/font requirements and explicit skips. The Python
socket guard confines fixture Python connections to loopback; it is not an OS
network sandbox. Dependency installation happens before the guard. Inspect the
summary: skipped optional integrations are not passing acceptance for them.

Launcher/native-tool changes also require the installed Claude CLI catalog
checks against the synthetic loopback provider:

```bash
HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude bash scripts/test.sh -v
```

Replace that path with the actual reviewed CLI. These checks do not make live
model requests. Real GUI/browser/provider validation needs a specifically
scoped fixture/task, separate evidence and independent inspection. For model
admission changes, test both initial and continued requests and the actual FCC
projection; byte heuristics must never be described as exact token counts.

The current [CI workflow](../.github/workflows/tests.yml) runs for pull requests,
pushes to `main`, manual dispatch and its weekly schedule. Documentation-only PR
updates still run its checks. Private self-hosted routing requires a same-repository PR head;
fork pull requests use GitHub-hosted isolation. No package-publish or release
workflow is installed.

### CI concurrency and qualification

Test runs have separate concurrency groups for each workflow, event and ref.
A scheduled run therefore cannot replace active or pending push/manual
qualification. New revisions of the same pull request still cancel its
superseded run. Push, manual and scheduled events do not cancel an already
running run in their group.

The default queue still permits only one pending run per group: another run of
the **same event and ref** replaces its older pending run. This includes repeated
manual requests. Setting `cancel-in-progress: false` without separating groups
would protect running work but still let a schedule replace pending
qualification. Event separation does not provide cross-event priority or
increase private runner capacity. See [GitHub concurrency behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).

The offline [concurrency regression](../tests/test_ci_concurrency.py) reads the
actual workflow scalars and exercises running/pending admission, event isolation
and PR supersession. Its expression evaluator deliberately supports only this
small syntax subset and rejects unsupported changes; use `actionlint` to check
the full YAML. These fixtures do not constitute live GitHub scheduling acceptance.

Rerunning a historical workflow uses its original event SHA/ref and therefore
does not pick up this fix from a newer branch revision. Qualify the changed
policy with a new run from the reviewed revision after the infrastructure
handoff; do not assume another attempt of the cancelled old run is fixed.
See [GitHub rerun behavior](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs).

### Private CI runner contract

[RUNNERS.md](../RUNNERS.md) is the active runner contract. Repository Actions
variables select an existing, approved pool; CI must **never run on `syn`**:

- `CI_RUNNER_MODE=self-hosted` (or the compatibility alias `k3s`) selects the
  private one-job ARC scale set for eligible private-repository events.
- `CI_RUNNER_LABELS` must be a nonempty JSON array containing its exact selector.
  ARC scale-set names are not interchangeable with generic `self-hosted`,
  `linux` and architecture labels. Missing labels fail scheduling.
- `CI_RUNNER_MODE=github`, or the unset/default route, selects GitHub-hosted
  runners. This is an operator configuration choice, not an automatic retry
  after a private runner or billing failure.

The October 18 main-branch runner migration supersedes this PR's earlier static
NUC listener plan. Static deployments and registration PVCs must not be restored
as a workaround for an absent ARC pool. Variables alone do not create a scale
set; the infrastructure owner must make the selected pool available. The earlier
NUC qualification remains historical evidence, not current capacity.

Labels select a runner; they are not proof of node placement or isolation.
Infrastructure admission must establish the approved node, exclude `syn`, and
provide an isolated job workspace without production state, signing keys or
host control sockets. Record the real runner/node identity and completion of a
job on the exact PR revision before claiming the migration works. Committed
workflow configuration alone does not establish registration, live execution
or cleanup. Keep the installed local harness stopped during this CI migration;
running checks does not authorize enabling its parent connections or services.

The runner image must preinstall Poppler, DejaVu, tmux, LibreOffice and the
system libraries required by the pinned Chromium version. Jobs verify these
prerequisites without sudo or OS-package installation on self-hosted workers.
GitHub-hosted workers install the same dependencies and Chromium system packages
in their disposable machine. The runner also needs
Python 3.11 and 3.14.10 through `setup-python`, Node 24, Git, pinned Actions and
a writable toolcache. The fixture job installs isolated Python requirements
and the pinned headless Chromium binary, then builds/tests the UI. npm uses
the official registry directly, with inherited proxy settings cleared.
The native job gives Python setup and the native test step separate
10-minute limits. Its 25-minute overall limit also covers checkout,
environment creation and cleanup. The fixture job has a 30-minute limit
including setup. Toolchain downloads still need network access even though
the tests use synthetic providers.

Every job creates a new `harness-python.*` virtual environment under
`RUNNER_TEMP`, uses `PYTHONNOUSERSITE=1`, and clears inherited `PYTHONPATH` and
`PYTHONHOME` for subsequent steps. Native jobs verify that `free_claude_code`
cannot be imported; FCC and artifact packages are installed only in the
separate fixture job's environment. The `always()` cleanup step removes the
recorded job environment. This package separation is not an OS sandbox or a
guarantee of cleanup after a runner crash; lifecycle and workspace isolation
remain infrastructure responsibilities. CI does not install the proprietary
Claude CLI, run macOS GUI tasks or validate provider/account readiness.

## Create and verify a signed commit

Review both the intended changes and ignored/private outputs. Stage explicit
paths; do not add `.runs`, `.state`, `runs`, `.vendor`, environments, generated
`mcp*.json`, account settings, screenshots or local task files.

```bash
git diff --stat
git diff --check
git add README.md docs/INSTALLATION.md
git diff --cached --name-only
git diff --cached --check
git diff --cached
git commit -S -m "Document harness installation and recovery"
git log -1 --format='%H %G? %s'
```

The staged paths/message above are examples; include all and only the reviewed
files. **Every pushed commit must have a verified signature.** Local `%G?` must
be `G` before push. Use the configured signing identity; if signing or trust
verification fails, fix it rather than bypassing signing. Review all new commits
when pushing several, not only HEAD. GitHub should also report the signature as
verified after push. REST Contents API edits cannot use the local signing key
and are not a substitute for this workflow.

## Push and update the pull request

```bash
git push -u origin HEAD
gh pr list --head "$(git branch --show-current)" --state open
```

Use the existing PR if one is returned. Write the reviewed title/body to a local
text file, preserving real newlines; pass it with `--body-file` rather than
embedding complex prose in a shell command. For a new PR:

```bash
gh pr create --base main --title "Describe the resulting behavior" \
  --body-file /absolute/path/pr-body.txt
```

For an existing PR, update its final scope rather than appending conversational
history:

```bash
gh pr edit PR_NUMBER --body-file /absolute/path/pr-body.txt
gh pr edit PR_NUMBER --add-label auto-merge
gh pr view PR_NUMBER --json url,headRefOid,state,statusCheckRollup
gh pr checks PR_NUMBER
```

Replace `PR_NUMBER` and the file path. The description should state the problem,
resulting behavior, meaningful validation and limits. Distinguish tests run for
the implementation from checks run for a later documentation-only update.
Confirm GitHub's head SHA equals the pushed local SHA. A green result on an
older revision does not validate the new head. Wait for the new checks; inspect
failed job logs and address causes before claiming the PR is ready.

The workspace policy requests the `auto-merge` label, but the label alone does
not approve or merge a PR. This repository currently has no local auto-approve
workflow; automated approval requires separately configured GitHub permissions
and an eligible reviewer/bot. On 2026-10-05 repository auto-merge was disabled.
Do not claim that a label or push enabled it, and do not weaken repository
settings as an incidental documentation fix. Report a pushed/open PR accurately.

Merge only through the approved review process with required checks satisfied.
Pushing or merging does not update running MCP/proxy processes, deploy source
on another machine, or publish an installable package. Follow the
[upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation) for each
installation.

For reproducible beta previews and release-candidate archives, use the separately
reviewed [source release procedure](RELEASES.md). It builds and verifies an
archive from an exact commit and publishes it only through an explicit maintainer
action. A beta preview may identify unmerged code and pending CI; it does not
satisfy the merge gate above, qualify a platform or update an installation. An
RC archive is valid only after normal review, merge to `main` and required CI pass
for the exact commit. There is no automatic package publication or promotion.

Optional live fixtures use `HARNESS_TEST_HEADLESS=1` and `HARNESS_TEST_SOFFICE=/absolute/path/to/soffice`. CI installs these runtimes and runs their local fixtures; it does not call public models. The delivery corpus runner is a separate explicit evaluation command, never an implicit part of ordinary tests.
