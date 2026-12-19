# Repository setup and testing

The private source repository is [4alvit/claude-harness](https://github.com/4alvit/claude-harness).
Repository provisioning belongs to the independent
[`claude-harness-repository` Terraform stack](https://github.com/4alvit/terraform-github-4alvit/tree/codex/add-claude-harness-repository/stacks/claude-harness-repository).
It owns only this repository, vulnerability alerts, and the disabled Dependabot
security-update setting. Renovate owns dependency update PRs. State is held in the HCP workspace
[`victron-venus/github-claude-harness-repository`](https://app.terraform.io/app/victron-venus/workspaces/github-claude-harness-repository).
The GitHub owner is `4alvit`; the HCP organization name does not change that owner.
No existing Terraform resources or state were migrated.

## Source and local installation

The first Git commit is an empty repository bootstrap. The initial source import
is a separate reviewable commit and pull request; Git history before this import
is not reconstructed from historical local experiments.

The existing installation was moved from `~/victron/claude_harness` to
`~/victron/claude-harness` on 2026-10-03. A local relative symlink preserves the old
path for the installed Chrome native-host launcher and historical evidence.
The symlink lives outside the repository. Current commands use the new path;
all nine generated MCP configurations were regenerated for it. Keep the stable
Chrome native-host identifier `com.victron.claude_harness` unchanged.

On 2026-10-06, the primary installation was updated to `main` at merged PR #4,
commit `4f5c723666d5511740664ab07df5d3753622f487`. The sibling
`~/victron/claude-harness-staged-context` is a development worktree; it is not
the installed MCP/proxy path. The dedicated proxy was restarted and the actual
parent chat reconnected through the existing server's off/on switch. See the
[dated deployment record](VALIDATION.md#2026-10-06-working-installation-and-mcp-reconnection)
for preserved state, live acceptance and limits. Follow
[installation and upgrades](INSTALLATION.md#upgrade-an-existing-installation)
for subsequent changes; a Git merge alone does not refresh running processes.

On another Apple Silicon Mac, follow the [complete installation guide](INSTALLATION.md)
for source revision selection, reviewed FCC/Claude/Python versions, credentials,
client environments and first acceptance. The [README installation overview](../README.md)
links to the prerequisites for each backend.
`bin/setup` verifies and installs the pinned Peekaboo release and writes MCP
configuration for that checkout. Accounts and macOS permissions still require
their normal setup; cloning source does not transfer them.

Only source, synthetic fixtures, task templates, canonical documentation and
maintained translations are versioned. Generated MCP paths, `.runs/`, `.state/`, `runs/`, `.vendor/`, local task
files, credentials, environments, and generated artifacts are ignored. The
historical `../../output/` review archives remain private local evidence and are
not part of a clone. Published validation documents distinguish those historical
observations from repeatable tests and from unexecuted proposals.

## Repeatable fixture tests

For the existing reviewed installation:

```bash
bash scripts/test.sh -v
```

Set `FCC_PYTHON` to the reviewed FCC interpreter. FCC 6.19.81 requires Python
exactly 3.14.10. `requirements-test.txt` pins its upstream commit and archive
SHA-256; converter fingerprints and launcher contract checks remain active. The build-only
version assignment supplies metadata absent from GitHub archives, without
relaxing source verification. The requirements also pin the artifact test
libraries. Transitive dependencies are resolved during installation, so this is
not a complete environment lock. Install only in an isolated environment:

```bash
uv python install 3.14.10
uv venv --python 3.14.10 .venv
SETUPTOOLS_SCM_PRETEND_VERSION=6.19.81 \
  uv pip install --python .venv/bin/python -r requirements-test.txt
FCC_PYTHON="$PWD/.venv/bin/python" \
  HARNESS_ARTIFACT_PYTHON="$PWD/.venv/bin/python" bash scripts/test.sh -v
```

Node.js is needed for the Chrome API and DOM fixtures. Artifact integration
tests additionally need Poppler's `pdftoppm` in a standard installation directory
and a supported Unicode font; the approved self-hosted runner image preinstalls
Poppler and DejaVu, which the fixture job verifies without sudo. The artifact
launcher uses `HARNESS_ARTIFACT_PYTHON` or the current user's bundled runtime.
An unavailable artifact interpreter or Node causes explicit test skips. Missing
libraries in a selected interpreter are failures, not successful verification.

`scripts/test.sh` installs a test-only Python socket guard before FCC imports.
It allows loopback fixtures and rejects other Python connections, including DNS
lookups. This is not an OS-wide network sandbox. CI downloads dependencies before
the guard is active; fixture execution uses synthetic providers and account
responses, with no live model inference or service credentials.

CI uses the [private runner contract](DEVELOPMENT.md#private-ci-runner-contract):
the approved k3s pool only, never `syn`, with no GitHub-hosted fallback. Each
native or FCC fixture job gets its own temporary Python virtual environment;
native tests must not inherit the fixture job's FCC packages. Python user-site
imports and inherited Python path/home overrides are disabled. The cleanup step
removes the job environment, while runner and workspace isolation are verified
separately by infrastructure. A configured workflow is not evidence that the
new pool has run successfully; see [CI troubleshooting](TROUBLESHOOTING.md#private-ci-is-queued-rejected-or-using-the-wrong-python-environment).

The optional installed-Claude tests are disabled unless explicitly selected:

```bash
HARNESS_TEST_CLAUDE_CLI=/opt/homebrew/bin/claude bash scripts/test.sh -v
```

They exercise the reviewed Claude Code 2.1.267 against a local synthetic provider.
CI does not install that proprietary CLI or run macOS GUI tasks. Its green result
does not establish live provider quality, macOS permissions, extension readiness,
account access, or model-window fit. See [validation records](VALIDATION.md),
[CLI compatibility](CLI_COMPATIBILITY.md), and the
[context review](CONTEXT_REVIEW.md) for those boundaries.

For signed commits, pushing a branch, updating its PR and checking CI on the
new head, follow [development and publishing](DEVELOPMENT.md). Source changes
and operator impact are summarized in the [changelog](../CHANGELOG.md).
