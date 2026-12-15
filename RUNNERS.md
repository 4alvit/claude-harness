# Runner selection

This private repository supports an explicit choice between GitHub-hosted minutes and one-job ARC runners in k3s. There is no billing inference or automatic retry on another backend. The operator sets the repository Actions variable `CI_RUNNER_MODE` to `self-hosted` for the current rollout, or `github` to use hosted minutes. `k3s` is a compatibility alias for `self-hosted`; an unset value keeps the GitHub-hosted default.

## Switch in either direction

Hosted minutes need **both** variables. The workflows compute the label list as
`vars.CI_HOSTED_RUNNERS_ENABLED == 'false' && '[]' || '["ubuntu-latest"]'`, so
`CI_RUNNER_MODE=github` alone is not enough: while `CI_HOSTED_RUNNERS_ENABLED`
is `false` the expression still evaluates to `[]`. A job with an empty `runs-on`
matches no runner, so it never starts and fails without a runner instead of
falling back to hosted minutes. Set both, hosted switch first.

```sh
# Hosted minutes: both variables.
gh variable set CI_HOSTED_RUNNERS_ENABLED --repo 4alvit/claude-harness --body true
gh variable set CI_RUNNER_MODE --repo 4alvit/claude-harness --body github
# Restore the pre-provisioned private ARC pools, in this order:
gh variable set CI_RUNNER_MODE --repo 4alvit/claude-harness --body self-hosted
gh variable set CI_HOSTED_RUNNERS_ENABLED --repo 4alvit/claude-harness --body false
gh workflow run runner-smoke.yml --repo 4alvit/claude-harness --ref main
```

After switching to hosted, confirm that a new job actually reports
`RUNNER_ENVIRONMENT=github`; an empty label list shows up as a failed job with
no runner, not as a queue that eventually drains.

Set `CI_RUNNER_LABELS` to the JSON array containing the exact scale-set name provisioned for this repository (for example `["<repository-ci-scale-set>"]`). Where used, `CI_RUNNER_AUTOMATION_LABELS` and `CI_RUNNER_RELEASE_LABELS` name separate metadata and release pools. Keep these values when switching to `github`, so switching back needs only one variable change. Missing self-hosted labels fail scheduling rather than silently spending hosted minutes. Configure the matching scale sets before selecting self-hosted.

Changing mode affects newly evaluated jobs; jobs already queued or running keep their assigned route. Let running jobs finish. If a queued run is obsolete, inspect its source and purpose before cancelling it. Verify the new route with **Runner smoke** on the current default branch after its pool is ready; do not rerun a deployment or release just to test routing. The manual **Runner smoke** workflow never checks out repository code or uses deployment secrets. It uploads a small artifact with run ID, attempt, mode, OS and architecture. Verify the artifact and the controller's return to zero worker pods separately.

## Lifecycle and isolation

```mermaid
sequenceDiagram
  participant G as GitHub job queue
  participant A as ARC controller and listener
  participant P as One-job runner pod
  G->>A: Job requests this repository scale set
  A->>P: Create JIT runner, minRunners 0
  P->>G: Register and run one job
  P->>G: Upload logs and artifacts, finish post steps
  A->>P: Deregister and delete after completion
```

A pod runs one job, not the entire workflow. Transfer data between jobs using artifacts, never a shared runner workspace. The controller and listener remain available while worker pods scale to zero. Job timeouts and controller reconciliation own cleanup; the workflow must not kill its worker before artifact and post steps finish. A node crash can lose files not yet uploaded.

Public repositories continue to use GitHub-hosted runners. Fork pull requests do not route to private infrastructure. Never give code-executing CI workers a Kubernetes service-account token, host Docker socket, production credentials or metadata-bot credentials.

The fixture pool must include LibreOffice, Poppler, tmux and fonts. On GitHub-hosted machines the workflow installs these packages; the restricted ARC image must provide them beforehand. Browser runtime libraries are different: on a self-hosted Linux worker the workflow installs them with passwordless sudo through `scripts/ci/install-browser-system-deps.sh` before any browser launches. Python 3.11/3.14.10 and Node 24 remain part of the test contract.

## Legacy runner retirement

Static runner Deployments are retired. Do not restore their registration PVCs, bootstrap scripts, replicas or system services. The central k3s self-healing desired state and namespace admission controls must keep legacy runners disabled; the ARC pools live in separate namespaces. Historical manifests retained in this repository are recovery evidence, not the active runner installation path.

## Scope

Existing application workflows retain their checks and deployment safety boundaries.

Shared reusable workflows used by private jobs are materialized locally from their pinned toolkit source with a provenance lock. This keeps execution under the caller owner and avoids cross-organization self-hosted restrictions. Update generated files through the shared generator, retaining the source SHA and hash lock.

### Verify the actual runtime

The manual `Runner smoke` workflow checks the allocated `RUNNER_ENVIRONMENT`
against `CI_RUNNER_MODE`, records the runner name, effective UID, kernel and
native Docker architecture, and rejects root job execution. Self-hosted x64
jobs must report the gVisor kernel; a native ARM64 profile, where available,
must use its native kernel. GitHub-hosted mode is checked independently and
does not require gVisor.

The probe runs a digest-pinned, network-disabled BusyBox container with CPU,
memory and process limits, a read-only root filesystem, dropped capabilities
and no new privileges. It verifies the applied limits and native execution,
then removes the container. The `runner-smoke-<run-id>-<attempt>` artifact is
uploaded even when a check fails and records `passed: false` with the failure.
A successful artifact is runtime evidence, not a substitute for application CI.

Run the local probe regression tests without Docker or network access:

```sh
python3 -m unittest discover -s .github/tests -p test_runner_smoke.py
```

## Current route

`CI_RUNNER_LABELS` is `["self-hosted","jit-pilot-ci"]`, the same `pilot-ci` pool
the bot jobs use: run.cloud's credit is exhausted this month and its label
queued every CI job with no runner to take it. The pool is this repository's own
tenant and no workflow here invokes `docker`, `buildx` or `--privileged`, which
is why it can run on the broker at all. The
`private-22cf6f3cf955-ci` and `private-22cf6f3cf955-automation` scale sets were
deleted with the `arc-private-ci` namespace on 2026-12-14;
`private-9f95fd05bbfc-arm64` (`arc-private-arm64`) and
`private-562022016361-lan` (`arc-private-lan`) are the only surviving private
scale sets.

`CI_RUNNER_AUTOMATION_LABELS` is `["self-hosted","jit-pilot-ci"]`, the `pilot-ci`
pool of the just-in-time runner broker in
`4alvit/k3s-self-healing` (`deployments/16-jit-runner-broker`). It is this
repository's tenant: no other job class in this repository carries that label
set, so the pool's single concurrency slot is never contended, and the bot jobs
stop queueing against a run.cloud tier that has no runner to give them. Rollback
is the one variable back to `["runcloud-standard-4"]`.

A label that names no runner does not fail a job, it queues it, so this record
and the repository variables must move together.
