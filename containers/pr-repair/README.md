# Disposable PR repair worker

This component consumes a trusted, host-pinned GitHub source archive and an exact
job JSON; it never fetches, commits, pushes, approves or merges. Run with
`python3 lib/pr_repair_worker.py --input /job/input.json --output /job/output.json`.
The controller owns source extraction and authenticates base_sha/target_sha.
An archive has no Git object database: worker identity is explicitly host asserted.

`.github/workflows/images.yml` builds and publishes this image to the public
GitHub Container Registry repository `ghcr.io/4alvit/harness-pr-repair`
(`linux/amd64`, tags `main` and `sha-<commit>`) from `main` and manual dispatch.
The workflow pins every base digest and package checksum as build arguments and
passes no credentials; runtime credentials come only from Kubernetes Secrets
mounted into the controller or worker Pod. Local builds use the same pins with
`docker build -f containers/pr-repair/Dockerfile ...`.

The Dockerfile is still only a build recipe. Supply a digest-pinned Linux Python
3.14.10 base through PYTHON_BASE. It
installs the exact FCC6.19.72 source archive and SHA256 in
`containers/pr-repair/requirements-runtime.txt`, matching the reviewed pin in
`requirements-test.txt`,
plus Claude Code2.1.267. Source/package hashes and FCC launcher compatibility
must be admitted before a real deployment. Browser dependencies are unnecessary.

The runtime manifest directly requires only FCC; pip still installs its declared
platform-specific dependencies and performs normal bytecode compilation. The
build retains `SETUPTOOLS_SCM_PRETEND_VERSION=6.19.72` for the pinned source archive.
It does not install the repository's document/spreadsheet/PDF test extras or the
optional tokenizer backend. Those remain in the full test environment's
`requirements-test.txt` and `requirements-tokenizers.txt`. This image runs the
workspace repair profile; it does not promise the optional artifact toolchain.
Tokenizer diagnostics retain their honest unavailable-backend result. The same
nonroot image smoke still checks FCC source compatibility and Harness profiles;
the dependency split alone establishes neither a working image nor a build-time
improvement.

Use separate nonroot worker and foreground FCC sidecar containers, the same Pod
loopback, and no shared HOME/provider-secret volume. Sidecar command:
`/opt/harness/bin/fcc-vision-server run --port 18082`; preflight:
`/opt/harness/bin/fcc-vision-server check`.
Validate `GET http://127.0.0.1:18082/_harness/status` against reviewed FCC revision,
model-routing protocol and context-admission policy; HTTP200 alone is insufficient.
Existing bin/harness performs its own preflight and launcher validation. No generic
remote FCC URL is accepted or translated by this worker. Sidecar provider-secret
bootstrap and image live acceptance remain controller/operator responsibilities.

The worker must have automountServiceAccountToken:false, no publisher PAT, no
provider credentials, no host HOME or SSH agent, no Docker socket and no Kubernetes
API permissions. A private writable receipt/state volume must be distinct from
source_root. FCC_PYTHON points at /opt/runtime/bin/python; PATH must include claude.
The worker uses an isolated temporary HOME and a small environment allowlist.
These guards are not a sandbox against malicious processes under the same UID;
Pod/container confinement and final teardown remain mandatory.

Checks are executable policy supplied by the trusted controller, never model
output. A whole-job monotonic deadline covers implementation, actual checks and
fresh read-only model review, with at most three rounds. Checks/review cannot
change the candidate. Mode changes, changed links, special files and Git metadata
are rejected; unchanged original links are recorded without traversal. Candidate
payload is at most2MiB/100 paths. Raw command stdout/stderr receipts are capped
and hashed; no self-reported exit code establishes success. Model review is
explicitly advisory and independently_accepted remains false. Controller must
revalidate current PR head, candidate paths/check policy and evidence before
publication. The component does not claim autonomous acceptance or deployment.

Runtime identity: UID/GID1000, username alvit, HOME/home/alvit, Harness/opt/harness.
The image generates mcp.workspace.json with an empty MCP catalog and
mcp.graphify.json with the reviewed credential-free Graphify HTTPS endpoint.
Graphify is used only when the job selects the `graphify` policy option; OAuth
access remains an operator/service-environment prerequisite. Mount owned
writable .runs, .state and runs subpaths under /opt/harness; source is a separate
job archive path. No Node/browser is required by this Python workspace bootstrap;
project checks needing Node must use a separately qualified extended image.
The image also includes exact checksum-pinned Node24/npm and gh CLI for a shared
controller image layout. Presence of gh does not grant a credential: worker
environment always excludes publisher tokens. Controller and worker Pods must
remain separate, with only the trusted controller receiving publisher credentials.

Input source_archive_sha256 is a required64hex host-asserted identity and is
returned unchanged. The controller must independently authenticate extraction.
Build with mandatory PYTHON_BASE digest, CLAUDE_ARCH and CLAUDE_PACKAGE_SHA512;
the official platform package must match its registry integrity before its native
executable is installed. No mutable installer or npm lifecycle runs. Build from an exact
trusted git archive. Explicit COPY and deny-by-default Dockerfile.dockerignore
exclude private .git/.runs/.state/.env/configuration inputs. No Linux image build
or live Linux/model acceptance is claimed by the template or unit tests.

Model receipts embed bounded log prefixes and full retained-log hashes; truncated
prefixes are marked. Controller must retain the returned JSON before pod deletion.
Local /tmp receipt paths are supplementary and do not establish remote persistence.
Checks run in a disposable copy of the exact candidate, shared by that round's
check commands. New cache/build output is permitted there, but any change to a
pre-existing file, link or mode fails validation. The original candidate and the
protected `HARNESS_REPAIR_MANIFEST` remain unchanged; generated output never
becomes a published addition. The central preflight uses that manifest for
changed-file syntax only and explicitly reports unsupported inputs. Global output maximum is4MiB,
with bounded embedded receipts under256KiB for the maximum16-check stage.

Mandatory build arguments additionally include NODE_VERSION (exact24.x.y),
NODE_ARCH (x64 or arm64), NODE_SHA256, GH_VERSION, GH_ARCH (amd64 or arm64),
and GH_SHA256. URLs are fixed to official Node/GitHub releases; no unverified
versions or checksum defaults are provided. runtime-check.py runs as UID1000
during build, checks exact Python/Claude/Node/gh versions and npm, Git and ps,
verifies reviewed FCC fingerprint compatibility and actual Harness profile import.
The complete smoke has one 180-second monotonic deadline. The FCC compatibility
probe may use up to 120 seconds for cold module imports; other probes retain
their 30-second caps, and every probe is clipped to the remaining overall budget.
Timeouts identify the failed stage, do not retry, and cannot produce a success
receipt. These build-check limits do not change model timeouts or the Kubernetes
sidecar startup probe; those still require separate live qualification.
The workflow runs on GitHub-hosted Linux, executes the same nonroot build-time
smoke check and reports the published image digest in the job summary. Live
sidecar, provider and model acceptance remain separate controller/operator
qualification steps.

Implementation defaults to `model: "north"`. Explicit implementation selections
may also use exactly `nvidia/nemotron-3-ultra-550b-a55b:free` or
`particle-ai/particle-1:free`. These zero-price catalog candidates need separate
repair efficacy qualification; they are not automatic fallbacks and do not rebind
existing aliases. Arbitrary or paid implementation routes remain disallowed.
An explicit `review_model` may be
`"nemotron"` (default, matching the existing code-workflow policy) or `"north"`.
These are separate fixed routes; the worker does not silently switch reviewers.
An allowed alias is configuration, not evidence of current availability or JSON
reliability. Invalid or missing reviewer verdicts remain blocked.

The explicit reviewed route `nvidia/nemotron-3.5-lightning:free` is also allowed
for `review_model`. It does not replace the global `nemotron` alias or the default.
Existing model policy still validates fresh catalog pricing, tools and context
requirements before inference; no automatic reviewer substitution is performed.
