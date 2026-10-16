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
  `CLAUDE.md` and selected capability files are context, not an operator manual.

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
`HARNESS_PYTHON` to that interpreter. CI runs this lane on Python 3.11 and
3.14.7 without installing provider packages; optional installed-Claude catalog
tests are skipped there and remain a separate local loopback check. Workbench
native tests run in the full fixture lane with its normal HTTP dependencies.
This supplements, rather than replaces, FCC regression coverage below.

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

The current [CI workflow](../.github/workflows/tests.yml) runs on PRs, pushes to
`main` and manual dispatch. It uses Ubuntu, Python 3.14.7, Node 24, pinned Actions
commits, Poppler/DejaVu and the pinned requirements. Its fixture job has a
25-minute limit, including pinned headless Chromium and LibreOffice fixture installation. It does not install the proprietary Claude CLI, run macOS GUI
tasks or validate provider/account readiness. Documentation-only PR updates
still trigger this workflow. No package-publish or release workflow is installed.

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
installation. The repository has no package-version/tag release mechanism to
invoke; adding one is a separate change.

Optional live fixtures use `HARNESS_TEST_HEADLESS=1` and `HARNESS_TEST_SOFFICE=/absolute/path/to/soffice`. CI installs these runtimes and runs their local fixtures; it does not call public models. The delivery corpus runner is a separate explicit evaluation command, never an implicit part of ordinary tests.
