# Source previews and release qualification

The harness has two prerelease stages and a stable channel. A **source preview**
is a beta snapshot for inspection and isolated testing. A **release candidate
(RC)** is a qualified, merged snapshot that has passed the normal review, merge
and CI gates. A **stable release** is the reviewed production snapshot promoted
from a qualified RC. Publishing any of these artifacts does not upgrade an
existing installation.

The [0.1.0-beta.4 operator guide](releases/0.1.0-beta.4.md) covers the preview's
useful changes, a separate checkout, offline catalog smoke checks, asset
verification and upgrade/rollback boundaries. The final release record supplies
its publication status, exact source and qualification evidence.

The supported packaging workflow produces a source archive, a per-file manifest
and checksums for beta previews, qualified RCs and stable releases. It uses
Python's standard library and Git. It does not install dependencies, contact a
model, change MCP connections, publish to GitHub or restart services. It creates
no pip/npm package or platform binary.

## Beta previews and RC qualification

Record software CI, host-installation checks and hardware qualification as
separate outcomes. A maintainer may exclude physical-device checks from a
software delivery scope; state that exclusion explicitly, retain historical
failures and pending checks, and do not claim device qualification. Optional
experimental integrations keep their opt-in defaults. This distinction does
not bypass required CI, code review or source-merge rules.

- A beta source preview uses a new `vMAJOR.MINOR.PATCH-beta.N` tag, GitHub's
  **prerelease** flag and `latest=false`. It may describe an integration commit
  that has not merged into `main` and whose remote CI is pending. Its manifest
  identifies the artifact as `source-preview`.
- An RC uses a new `vMAJOR.MINOR.PATCH-rc.N` tag only after normal review, merge
  into `main`, and required CI pass for that exact commit. Its manifest identifies
  the artifact as `release-candidate`; the GitHub release remains a prerelease
  with `latest=false` until stable promotion.
- A stable release uses a new `vMAJOR.MINOR.PATCH` tag on the exact commit from
  the final accepted RC. The RC must be merged into `main`, required CI must pass
  for that exact commit, and normal review/merge gates must be complete before
  promotion. If source changes after the RC, publish and qualify a new RC first.
  The stable manifest identifies the artifact as `stable-release`; publish it as
  a non-prerelease GitHub release and mark it latest only after the same
  qualification gates pass.
- The release notes must name that exact commit and state whether it is merged,
  what local and extracted-artifact checks actually ran, their outcomes/skips,
  and the current remote CI limitations. Failed checks remain visible; local
  results do not substitute for required remote checks.
- Stable qualification or promotion requires the ordinary
  [development review and merge gates](DEVELOPMENT.md), including required CI.
  Neither packaging a beta nor building an RC archive introduces an alternative
  qualification route.
- A draft is unpublished preparation. A published prerelease is available to
  repository readers. Neither state proves that a running installation was
  upgraded.

The existing `v0.1.0-beta.2` draft was prepared from
`6c6e746336855d8256872a1d6753c6d25291535b` using the earlier manual source-preview
process. Its assets are historical inputs; this tool does not rewrite them and
does not claim to verify that older manifest schema. Use a new version, such as
`0.1.0-beta.3`, for this workflow. Check existing tags and releases before choosing
the next unused beta, RC or stable version, such as `0.1.0-beta.8`,
`0.1.0-rc.3` or `0.1.0`.

These versions identify harness source snapshots. They do not change the FCC,
Claude CLI, REA or Workbench dependency versions. The repository's access and
licensing terms still apply; producing an archive does not add an open-source
license.

## Build from an exact reviewed commit

Run from a trusted harness checkout with a supported Python interpreter and Git.
Finish the intended source changes and commit them first. Use the full lowercase
commit object ID; branch names and `HEAD` are deliberately rejected by the
packager. A dirty checkout is not included: only objects reachable through the
specified commit's tree supply the files. Local Git replacement refs are
disabled so they cannot substitute a different tree under that commit ID.
Lazy fetching is disabled as well: a partial clone with missing source objects
fails instead of contacting its remote. Materialize the chosen revision
separately before invoking the offline packager.

```bash
release_version=0.1.0-beta.3
release_commit="$(git rev-parse --verify 'HEAD^{commit}')"
release_bundle="$HOME/harness-release-artifacts/$release_version"

git show --stat "$release_commit"
git verify-commit "$release_commit"
python3 scripts/release-source.py build \
  --commit "$release_commit" \
  --version "$release_version" \
  --output-dir "$release_bundle"
python3 scripts/release-source.py verify "$release_bundle"
```

Review the resolved commit before building. `git verify-commit` checks its
signature using your configured trust material; the packager does not interpret
signature trust. GitHub-generated squash commits may use a GitHub signing key
that is not in the local keyring. In that case, verify the exact commit through
GitHub and record its verification result before packaging:

```bash
gh api "repos/OWNER/REPO/commits/$release_commit" \
  --jq '.commit.verification | select(.verified == true and .reason == "valid") | .verified'
```

The output must be `true`. The output directory must not already exist. To
rebuild for a reproducibility comparison, use a second unused directory.

The three output files are:

- `claude-harness-0.1.0-beta.3-source.tar.gz`: tracked regular source files, with
  their executable bits preserved and a single versioned top-level directory.
- `release-manifest.json`: schema version, `source-preview`,
  `release-candidate` or `stable-release` artifact kind according to the
  version,
  source commit/tree/timestamp, archive digest/size and each file's relative path,
  mode, byte size and SHA-256.
- `SHA256SUMS`: SHA-256 of the archive and manifest.

Ordering, tar ownership, source timestamps and gzip header metadata are
deterministic. Repeating a build with the same source, version and Python/zlib
toolchain produces identical bytes; compression implementations across
toolchains can differ. Manifest source file digests provide a comparison
independent of compression. No build time, local checkout path, credentials or
model response is added.

Large Git object batches use private temporary-file input rather than writing
both directions through pipes. This avoids a reproduced macOS/Python 3.14
backpressure deadlock. Each Git subprocess has a 60-second timeout; a timeout
fails the build without publishing a partial bundle.

The builder rejects symlinks, submodules, special files, unsafe paths, known
runtime/dependency directories and secret-shaped paths such as `.env` and
`*.key`. It has bounded file-count and archive-size limits. These checks do not
replace a source review: a secret committed under an ordinary source filename
would still be source content.

## Verify and test the actual artifact

Use the verifier from an already trusted checkout before extraction. All three
files must be together. Verification checks checksums, per-file content,
permissions, ownership, timestamps, duplicate/missing entries and archive
structure. Links, special files and path traversal are rejected.

This is an **integrity check**, not authentication: an attacker able to replace
the archive, manifest and checksum file together can recompute hashes. Compare
the source commit/tree to the reviewed signed Git history and obtain assets from
the intended repository. Verification makes no CI, installation, coverage or
model-quality claim. Its structured result explicitly identifies those limits.

Extract only a verified bundle, into a new private empty directory:

```bash
python3 scripts/release-source.py verify "$release_bundle"
release_extract="$(mktemp -d "${TMPDIR:-/tmp}/harness-preview.XXXXXX")"
tar -xzf "$release_bundle/claude-harness-$release_version-source.tar.gz" \
  -C "$release_extract"
cd "$release_extract/claude-harness-$release_version"

python3 bin/harness --help
python3 bin/coordinator-config --help
python3 scripts/docs.py check
python3 -m unittest discover -s tests -p test_release_source.py -v
```

The help commands and packaging fixtures require no model account or FCC
package. They are a packaging smoke check, not the full acceptance suite.
Workbench has a shell launcher and separate runtime dependencies; validate it
through the [Workbench instructions](WORKBENCH.md), rather than treating it as
part of the standard-library-only smoke check.
Before publication, also run the applicable native and FCC
[validation lanes](DEVELOPMENT.md#tests-and-acceptance) against the extracted source,
recording the actual commands and results. Use a plain supported Python for the
native lane and the separately prepared reviewed FCC environment for the FCC
lane. Install optional browser/artifact test dependencies only when deliberately
running those fixtures. Report unavailable dependencies and skips explicitly.
Never imply that help output tested a live model, GUI, Android device, MCP
reconnection or end-to-end installation.

The archive intentionally has **no `.git` directory**. Git history, signature
verification, `git pull`, commit creation and Git-derived source identity are
therefore unavailable inside it. The external manifest records provenance but
does not fabricate a Git checkout. The packager's `verify` command works without
Git metadata; its `build` command needs a Git repository. Some broader
development fixtures create temporary Git repositories and still require Git
on `PATH`.

## Publish a reviewed beta preview, qualified RC or stable release

Publication is a separate, explicit maintainer action. Prepare an English notes
file containing the exact source commit, integration/merge status, actual local
and extracted-artifact results, remote CI status, known limitations and links to
the installation guides. Do not publish credentials or full private runtime logs.

The following commands are for a newly approved, unused beta or RC version after
the checks above. Run them from the reviewed Git checkout, not the extracted
archive:

```bash
release_tag="v$release_version"
git tag -s "$release_tag" "$release_commit" \
  -m "claude-harness $release_version source release"
git verify-tag "$release_tag"
git push origin "refs/tags/$release_tag"

gh release create "$release_tag" \
  "$release_bundle/claude-harness-$release_version-source.tar.gz" \
  "$release_bundle/release-manifest.json" \
  "$release_bundle/SHA256SUMS" \
  --verify-tag --prerelease --latest=false \
  --title "claude-harness $release_version" \
  --notes-file /absolute/path/to/reviewed-release-notes.md
```

Add `--draft` when preparing an unpublished release. Never move an existing tag,
overwrite another release's assets or call a source preview an RC to work around
pending CI. If checks identify a defect, fix it in source and choose a new
version in the same channel. Re-download the published assets into another
empty directory and run the trusted verifier again; compare their source commit
and digest with the reviewed local output.

For a stable release, first confirm that the exact source commit passed the final
RC qualification above. Build and verify the plain semantic version with the
same commands, then publish it without the prerelease flag:

```bash
release_version=0.1.0
release_tag="v$release_version"
git tag -s "$release_tag" "$release_commit" \
  -m "claude-harness $release_version stable source release"
git verify-tag "$release_tag"
git push origin "refs/tags/$release_tag"

gh release create "$release_tag" \
  "$release_bundle/claude-harness-$release_version-source.tar.gz" \
  "$release_bundle/release-manifest.json" \
  "$release_bundle/SHA256SUMS" \
  --verify-tag --latest \
  --title "claude-harness $release_version" \
  --notes-file /absolute/path/to/reviewed-release-notes.md
```

The stable release must reference the same commit as the final accepted RC; do
not promote an RC after changing source. The manifest records `stable-release`
and the plain version without the `-rc.N` suffix.

## Install or upgrade on macOS and Linux

Prefer a Git clone at the reviewed tag/commit for a maintained installation. Do
not unpack a beta on top of running source. A source preview contains no Python
environment, installed model, provider credentials, browser runtime, built
Workbench UI or workstation configuration.

- **Claude-native:** use [NATIVE_CLAUDE.md](NATIVE_CLAUDE.md). The workspace core
  uses the native Claude CLI and standard-library Python; it does not need FCC,
  OpenCode or agy. Platform/interpreter requirements and optional profiles still
  apply.
- **FCC:** use [INSTALLATION.md](INSTALLATION.md), including the reviewed FCC and
  Python pins and deliberately selected provider/tool profiles.
- **Existing installations:** follow the
  [coordinated upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation)
  or [native upgrade instructions](NATIVE_CLAUDE.md). Drain clients, preserve local
  modifications and state coherently, update the intended source, rebuild
  Workbench when needed and validate the live connections separately.

The same source archive can be inspected on macOS and Linux. This is not a claim
that every optional profile or dependency is portable, nor that both platforms
were exercised by a particular release. Publish the platform-specific test
evidence and untested areas with that release.
