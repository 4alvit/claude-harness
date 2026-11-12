# Optional Higgsfield media jobs

`bin/higgsfield-jobs` is an experimental **operator command** for one explicitly
quoted cloud generation. It is not a worker MCP tool, a model route, a scheduled
fallback or part of default setup. The [local visual workflow](VISUAL_ASSETS.md)
needs neither this adapter nor a cloud account.

## Installation and cost

Higgsfield skills are MIT-licensed instructions. Generation uses a cloud account
and credits. Website Unlimited/free allowances do not apply to CLI/MCP according
to the [official credit rules](https://higgsfield.ai/creator-hub/help-center/credits/how-credits-work).
Open-source skills do not make the service free.

The harness bundles no Higgsfield binary or credentials. If generation is
explicitly desired, review a specific [official CLI release](https://github.com/higgsfield-ai/cli/releases),
verify its checksum and install the macOS/Linux binary. Pass its absolute real
file path, not a Homebrew symlink. Do not run an unpinned remote installer from
a worker. The public CLI repository contains distribution documentation and an
installer; its MIT label does not establish that all implementation code is public.

Authenticate with that CLI's `auth login` outside worker runs. Verify the account
and billing workspace. Never put credentials in tasks or receipts. This adapter
uses the operator's home directory; it does not log in or upload reference files.
It does not forward arbitrary endpoint, proxy or credential environment variables.
The host code needs Python 3.13+ on macOS or Python 3.11+ on Linux,
independently of FCC. Safe local process cleanup requires `os.waitid` and
`WNOWAIT`; unsupported interpreters are rejected before a CLI process starts.

The [upstream README](https://github.com/higgsfield-ai/cli) documents commands,
but not a complete stable JSON response schema. **Live response compatibility is
not established by offline tests.** Four explicit JSON pointers select fields
from operator-reviewed responses. Missing fields fail closed; no response shape
is assumed automatically. `live_contract_verified` remains false.

## Prepare and quote

Save a private request file. Replace the example model and parameters with values
verified for your account. Only `model`, `prompt` and `parameters` are accepted:

```json
{"model":"z_image","prompt":"A cyan ring on a dark background, no text","parameters":{"aspect_ratio":"1:1"}}
```

Allowed parameter names: `aspect_ratio`, `resolution`, `quality`, `duration`,
`seed`, `mode`, `batch_size`. Model-specific support still depends on the provider.
Only a single returned job is supported; when a model supports `batch_size`,
only the value 1 is accepted. This is not a generic parameter for every model. File inputs, automatic model selection and
arbitrary flags are rejected. Prompts leave the machine during quote/submission;
use synthetic material for qualification.

The pointers below are **illustrative fixture shapes**, not a verified vendor
schema. For an array of IDs a mapping may be `/0`; for an object, `/id`.
Inspect your CLI contract and set the mappings before use. Replace all paths.

```bash
python3 bin/higgsfield-jobs --root /absolute/project --name sample prepare \
  --cli /absolute/real/higgsfield --request /absolute/request.json \
  --credit-pointer /credits --job-pointer /job_id \
  --status-job-pointer /job_id --status-pointer /status
python3 bin/higgsfield-jobs --root /absolute/project --name sample quote
```

`prepare` calls only `version`, recording the request, executable hash and field
mappings. `quote` reads account status and estimates credits without creating
a generation. Review the exact request and estimate. Private state retains the
request; printed receipts omit prompts, account details and raw diagnostics.

## Explicit approval and one submission

Replace hashes with the reviewed quote's values and choose an acceptable credit
ceiling. The number below is an example, not a price prediction:

```bash
python3 bin/higgsfield-jobs --root /absolute/project --name sample approve \
  --confirm-request REQUEST_SHA256 --confirm-quote QUOTE_SHA256 \
  --max-credits 10 --expires-in 300
python3 bin/higgsfield-jobs --root /absolute/project --name sample submit
```

Approval binds the exact request and quote. Its default lifetime is five minutes,
maximum thirty minutes; quotes expire after ten minutes. Executable and account
home are pinned. Changed account-status content, including balance, requires
a fresh quote and approval. Keep the same account/workspace throughout; this
snapshot is not an atomic provider-side billing lock.

**The ceiling checks an estimate, not a provider-enforced maximum charge.**
Actual charges and account spending controls need separate qualification before
unattended use. Local approval is an operator attestation, not access control
against another process running as the same user.

Before invoking `create`, the adapter records `submission_unknown` durably.
A valid response adds the job ID. Timeout, malformed output or interrupted save
preserves uncertainty; another `submit` cannot repeat the paid create attempt.

## Progress

```bash
python3 bin/higgsfield-jobs --root /absolute/project --name sample status
python3 bin/higgsfield-jobs --root /absolute/project --name sample poll
python3 bin/higgsfield-jobs --root /absolute/project --name sample wait \
  --wait-seconds 60 --interval 5
```

`status` reads local state; `poll` reads the retained remote job once. `wait`
prints progress to stderr and polls within a deadline. Neither creates work.
Individual CLI calls default to thirty seconds, maximum 120 seconds, with a
combined 64 KiB output limit and cleanup of owned subprocess groups.
Cleanup uses the harness runner's separate, finite eight-second allowance:
the leader stays unreaped until the final group signal, and the call returns
only after no live members remain in that group and the leader is reaped.
Zombies are not treated as running work. Unverified cleanup is an error even
when the CLI reported success. This local check does not cancel or verify a
remote provider job; retain its job ID and use `poll` or `wait` for that state.
`poll`/`wait` exit 0 on provider completion, 2 on errors or remote failure and
3 while pending or after a wait deadline. Completion still does not verify an
artifact. State is retained under `.state/higgsfield-jobs/`; keep it private
and out of version control.

## Recovery

- Known ID with timeout/read failure: run `poll` or `wait` again on the same name.
- Unknown submission: inspect provider history and match the exact request.
  Attach an independently observed ID using the command below. If no job can
  be identified, retain uncertainty until the provider outcome is resolved.
- Expired approval or changed account/balance: requote only a never-attempted job.
- Changed executable/schema: review the new contract before new work. Preserve
  attempted intents; never delete state or choose a new name to force a retry.
- Failed/cancelled generation: inspect the cause and billing before explicitly
  approving a new job. Deleting local state does not cancel remote work.

```bash
python3 bin/higgsfield-jobs --root /absolute/project --name sample reconcile \
  --job-id OBSERVED_JOB_ID --confirm-request REQUEST_SHA256
```

Reconciliation is an operator attestation, not proof of provenance. The adapter
does not download result URLs or verify generated media. Retrieve a reviewed
result separately and inspect the actual file. `artifact_verified` remains
false; provider completion is not artifact acceptance. The local SVG checker
does not validate raster images, audio or video.

## Qualification and removal

Offline fake-CLI tests exercise budgets, expiry, changed inputs, interruptions,
single dispatch and job-bound status. They do not establish account readiness,
media quality, final charges or provider idempotency. No undocumented idempotency
key is assumed. See [recorded validation](VALIDATION.md).

A later authorized pilot should use a synthetic image, capture real response
shapes privately, compare quoted/charged credits, inspect the output and resume
its known job. Longer video workflows follow only after that qualification.
Website hosting, face training, uploads and video assembly are outside this
initial adapter. Stop using the command to disable it; separately remove the
optional CLI if desired, preserving unresolved job state.
