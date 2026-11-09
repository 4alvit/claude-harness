# Explicit optional metadata cancellation policy

PR repair does not treat cancelled checks as success. An unconfigured, required,
product, stale or unbound terminal cancellation blocks repair as `unknown`.
Queued or running checks remain pending. Raw checks and original reasons remain
in observations.

An operator can explicitly enroll an exact metadata workflow/context under
`optional_cancelled_metadata`, keyed by exact `owner/repository` (maximum 1000
repositories, 16 rules each). This is disabled by default. Each rule requires:

```json
{
  "version": 1,
  "workflow_id": 123456,
  "path": ".github/workflows/auto-approve.yml",
  "event": "pull_request",
  "app_id": 15368,
  "context": "Auto Approve",
  "workflow_blob_sha": "0000000000000000000000000000000000000000"
}
```

Replace the example ID and blob with independently reviewed actual identities.
The blob is the immutable Git blob SHA of the workflow file, not a commit SHA.
Review its complete semantics before assigning metadata classification. Initial
support is limited to `pull_request` and `push`; `pull_request_target` and
`workflow_run` are deliberately unsupported.

Remove the exact enrolled metadata path from product `trusted_workflows` first.
An overlapping product wildcard is rejected. Do not remove a product workflow
merely to unblock repair. Contract changes require normal review and deployment.
The actual workflow blob at the check/run revision and, for pull requests, the
current target must match the reviewed blob. A workflow edit invalidates the
contract until reviewed explicitly.

Static, live and applicable conditional required contexts veto any cancellation
exception, including name-only requirements. Unknown required policy cannot
supply exemption authority. Enrollment does not make metadata success meaningful
product success and cannot satisfy missing requirements.

For an exception, the controller binds actual check App/context, run ID,
workflow ID/path/event, current head/branch/PR target, concrete job/check ID and
run attempt. It reads a complete bounded catalogue (five pages, 100 runs each)
for every enrolled workflow and compares every bounded catalogue run identity with unconditional direct
reads, even when no cancelled check is present.
Any active metadata run keeps CI pending, including an older ID retried while a
newer ID is successful, and a queued run with no materialized check. Incomplete
pagination, exhausted budgets and ambiguous identities fail closed.

Two terminal dispositions are possible:

- `terminal_optional_cancelled`: the exact cancelled check belongs to the latest
  completed current catalogue run/attempt.
- `superseded`: an old cancelled check has independently bound actual historical
  evidence and the uniquely latest run/attempt has a concrete successful
  job/check under the same contract/current source. The latest conclusion must
  be `success`; skipped, neutral and failed do not qualify. Same-run older
  attempts require the actual historical attempts endpoint.

Both dispositions classify stale metadata only. Neither is positive success,
reconciles previous automation write intents, proves previous writes absent, nor
changes normal review, source, publication or merge gates. A real bound product
failure is still required to authorize repair.

The controller fingerprints the reviewed contract, required policy, workflow
blobs, complete metadata catalogue including pending identities, direct/historical
runs, jobs, raw cancellations and superseding proofs. It saves this with the
episode and rechecks after the worker, before publication, directly before the
commit mutation and before accepting green. Head, target, policy, workflow,
catalogue or attempt drift blocks publication. GitHub's expected-head mutation
also remains required; multiple API reads are not an atomic snapshot.

Validate changes with:

```sh
python3 -m unittest discover -s tests -p 'test*pr_repair*.py' -q
```
