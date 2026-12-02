# Review and use temporary model offers

A temporary free offer is a reason to evaluate a route, not to replace the
normal provider permanently. Keep the existing route available, assess the
candidate on bounded work and stop sending new requests before the verified
offer ends. Preserve failures and restore the normal selection explicitly.

![Temporary priority for new jobs, return to baseline after expiry, and rejection of expired pinned requests](assets/temporary-model-routes.svg)

`bin/temporary-model` records a finite routing lease for the reviewed Ollama
offer, ZenMux DeepSeek promotion or an explicitly selected free OpenRouter model. An active lease can
take priority when a new FCC task omits its model in a selected profile.
Expiry or disable removes that preference; a run already pinned to the lease
cannot silently switch providers. No persistent FCC default or credential is
written by this command.

For the six-day ZenMux DeepSeek V4.1 Flash promotion, exact-free failover rules,
the selected UTC cutoff and separate local/K3s secret boundaries, see the
[ZenMux promotion guide](ZENMUX_PROMOTION.md).

The ordinary [FCC policy](MODELS.md) still checks catalog eligibility.
Registering a lease is separate from account setup, compatibility testing and
installation into a running harness. The [local model](LOCAL_MODELS.md) remains
a separately pinned offline route, and direct native Claude is unchanged.

For stalled temporary-model tasks, [run liveness and bounded read-only
retry](RUN_LIVENESS.md) documents optional output watchdogs and a conserved
two-attempt allowance. A longer wait or an active thinking stream is not
evidence of correct work; no model or price fallback is introduced.

## A verified example: MiniMax M3.1 Flash on Ollama

On **20 October 2026**, the official
[Ollama model page](https://ollama.com/library/minimax-m3.1-flash) advertised:

- Free use until **22 October 2026, 23:59 UTC**.
- CLI model name `minimax-m3.1-flash:cloud`; its direct cloud API example uses
  `minimax-m3.1-flash`.
- A displayed context size of **976K tokens**, with text/image, tools and
  thinking capabilities.
- Listed normal per-million-token prices of **$0.15 input, $0.015 cached input
  and $0.60 output**.

Treat the stated UTC deadline conservatively as the cutoff, not as permission
to send requests for another day. In Los Angeles on that date, 23:59 UTC is
16:59 PDT. The promotion and listed prices are dated observations, not a
promise about account eligibility, quota, future availability or the charging
of a request that crosses the deadline.

The harness applies a **60-second margin**, so this lease stops being eligible
at **22 October 2026, 23:58 UTC**. The offer's advertised deadline remains
23:59 UTC; do not confuse that source statement with the earlier harness
admission cutoff.

An email's “1M context” is not a measured safe input allowance for our harness.
Reserve output and operational headroom, inspect actual request behavior and
keep the task's selected tools small. The advertised tool capability does not
prove compatibility with every Claude Code feature or with this harness's
reporting contract.

## Cloud access is different from local and native execution

Ollama's cloud can be called without downloading model weights or installing
the Ollama application. Direct access uses an Ollama account API key; the app
and CLI also support their own sign-in flow. The cloud API and local CLI use
different model-name conventions, as described in the
[official cloud guide](https://docs.ollama.com/cloud).

Running Claude Code through an Ollama endpoint still sends inference to
Ollama's cloud. It is not offline execution and does not make a 428B model run
on the Mac. Our `--model local` continues to mean the managed local Qwen model;
do not change that alias or its recorded digest to point at a cloud model.

Likewise, `claude-native` means direct Claude authentication and its supported
Claude models. It intentionally strips alternative endpoint settings. Using
the same `claude` executable through Ollama does not turn that route into the
native harness backend or satisfy its first-party authentication preflight.

Ollama documents both `ollama launch claude` and a direct cloud connection that
sets `ANTHROPIC_BASE_URL=https://ollama.com`, supplies an Ollama bearer token,
clears `ANTHROPIC_API_KEY` and selects the cloud model. The latter needs no
Ollama installation. These are upstream integration methods, not commands
that install a reviewed harness adapter. Personal Claude settings can override
environment routing; connection identity must be checked. The same
[integration guide](https://docs.ollama.com/integrations/claude-code) notes
limitations for hosted WebSearch and advanced tool controls.

The [Anthropic compatibility reference](https://docs.ollama.com/api/anthropic-compatibility)
describes a subset of the API: forced `tool_choice`, token-count requests,
prompt caching and PDF document blocks are not fully available. Thinking
controls are model-dependent; an effort setting is not a separate hard
reasoning-token budget. An adapter must account for these differences
instead of assuming that every Anthropic request has equivalent behavior.

Never copy a routing token into the native OAuth field to make its doctor pass.
Keep credentials in a private secret store or supported private reference,
separate from task content, experiment manifests and source control.

## Capture the offer before configuring a route

Retain a compact operator record with:

- Provider and exact API model identifier, separately from any CLI alias.
- Official source URL, UTC verification time and the relevant offer wording.
- Exact UTC expiry, account requirements, quota and known post-offer prices.
- Required modalities, tool features, context allowance and supported request
  parameters.
- Approved data scope and provider data-handling terms.
- A private credential reference, never its value.
- The previous route and settings to restore, plus the scope of any temporary
  preference.
- Planned tests, total request allowance, stop conditions and observed results.

“Free until the end of the month” needs a date, time and timezone from the
provider. Do not invent a UTC cutoff from that phrase. An OpenRouter stealth
name does not identify its weights, upstream provider or data policy. Record
what is observable and leave undisclosed identity unknown.

Use the provider's current official model page and API metadata rather than
assuming the email remains accurate. If the source or current eligibility is
missing or contradictory, keep the normal route and resolve the uncertainty.
A calendar reminder alone does not enforce a spending or expiry boundary.

## Review and test before giving the route priority

Use a separate, bounded pilot with synthetic or explicitly approved inputs.
Start with a text response, then a synthetic tool round trip, then the
harness's structured reporting contract. Include an image-bearing tool result
only if image tasks are required and the route supports them.

Inspect the actual requested endpoint/model, observed response termination,
tool arguments, errors and retained report. An HTTP 200 or a plausible final
answer does not establish a complete stream, correct tool use or truthful
verification. See [routing evidence](MODEL_ROUTING.md) and
[result semantics](RESULTS.md).

Then compare useful task outcomes against the normal route, with the same task
inputs, tools, checks and total allowance. The
[delivery evaluator](DELIVERY_EVALUATION.md) supplies reproducible factual
tasks for supported routes. The
existing [Workbench comparison](WORKBENCH_COMPARISONS.md) can help inspect
retained results, but it is not a controlled model benchmark or a promotional
routing policy. Keep model comparisons in separately identified cohorts.

Record all attempted calls, including rejected requests, timeouts, malformed
reports and rate limits. Distinguish local prelaunch failures from model
answers. A short promotion window is not a reason to drop independent review
or declare a route reliable after one successful response.

Qualify the tool scope as well as the model. Start a code-editing pilot with
only the required `Read`, `Edit` and `Write` tools, and let the host run tests
and inspect the full diff independently. Add shell access only after a separate
trial demonstrates that the worker respects the allowed paths, turn budget and
completion contract. A useful patch or a structured report does not override
an out-of-scope write or a failed terminal result. The first shell-enabled live
trial below exposed both limits, so direct API success alone does not justify
global priority or broad tool access.

## OpenRouter offers and the current FCC path

The ordinary FCC aliases remain a reviewed registry. The temporary-route CLI
adds an explicit, expiring way to select another exact OpenRouter model after
its current metadata passes the existing strict price and capability checks.
Updating metadata alone does not register such a lease.

For a route that is already supported, these commands inspect current
eligibility without asking a model to solve a task:

```bash
bin/models refresh
bin/models list
bin/models select --model REVIEWED_ALIAS --profile workspace
```

Replace `REVIEWED_ALIAS` with the actual supported alias or exact reviewed
catalog reference. `select --offline` is structural planning only; it does not
verify today's price or authorize inference.

The catalog policy requires both prompt and completion prices and exactly zero
for every advertised price. It checks the required capabilities too. A
`:free` suffix, an email or a free-looking aggregate price cannot override
that policy. The ordinary FCC catalog uses its documented six-hour freshness
window; that window does **not** enforce a promotion ending earlier. Temporary
OpenRouter routes require a fresh catalog check immediately before **every
provider dispatch**, in addition to their independent lease cutoff.

The owned temporary transport also sends OpenRouter's provider restrictions:
`allow_fallbacks: false`, `require_parameters: true`, and `max_price` values of
zero for prompt, completion, request and image charges. These are explicit
[provider-selection constraints](https://openrouter.ai/docs/guides/routing/provider-selection),
not an independent audit or guarantee of the provider's eventual bill.

After the configured FCC route and proxy are ready, the existing synthetic
protocol probe is an explicit inference test:

```bash
bin/models probe --model REVIEWED_ALIAS --timeout 60
```

It sends at most two synthetic requests and does not run a real task tool.
Passing it supports only the observed protocol behavior; continue with
independent task checks before using the route for useful work.

Keep the baseline alias unchanged during a pilot and pass the candidate
explicitly to new supported runs. Do not map the baseline name to a different
provider, use `openrouter/free` to pretend a particular stealth model is pinned,
or allow an implicit paid fallback.

## Enable a finite lease

Run these commands from the harness checkout that contains this feature, using
its reviewed Python interpreter. First inspect the existing local records:

```bash
python3 bin/temporary-model status
```

To enable the reviewed Ollama promotion for text/code workspace jobs:

```bash
python3 bin/temporary-model enable-ollama --profile workspace --priority 100
```

The Ollama model and final offer date are pinned by the implementation.
Registration checks the public catalog for that model and required advertised
capabilities. It does not make an inference request or prove the account has
access. The catalog has no price attestation; the published dated promotion
is the basis for this route, and actual billing remains the provider's
responsibility.

For a later Ollama announcement, this command still refers to the reviewed
MiniMax offer above. It does not accept an arbitrary model or extend the
deadline. A new offer needs a reviewed adapter update, matching fixtures and
fresh compatibility checks before installation. Do not change an old lease
file to reuse its identity for a new promotion.

For an explicitly reviewed OpenRouter offer:

```bash
python3 bin/temporary-model enable-openrouter \
  --model EXACT_PROVIDER/MODEL_ID \
  --until 2026-10-31T23:59:00Z \
  --profile workspace --priority 100
```

The model ID and date are placeholders: replace both with the exact current
offer. This example does not assert that any unnamed model is free through
October 31. `--until` requires an ISO-8601 UTC timestamp ending in `Z`, not
“month end” or a local date. The lease must last no more than 31 days and have
more than the 60-second cutoff margin remaining.

For the fixed ZenMux model, follow the full `enable-zenmux` command in the
[promotion guide](ZENMUX_PROMOTION.md#enable-inspect-and-disable), including
the configured per-key Credit Limit and its confirmation flag. It accepts no
model override, allows at most six days, keeps the ZenMux key out of the lease,
and can use only the bounded exact-free OpenRouter fallback.

Repeat `--profile` for each explicitly approved profile. Priority is an integer
from 1 to 1,000, default 100. Among active leases for a profile, the highest
priority wins; ties use creation time and then lease ID. This preference
affects omitted/default FCC model selection. An explicitly chosen normal
alias remains explicit; native and `local` do not inherit promotional routing.

New direct FCC tasks and MCP job submissions that omit `model` can use the
preference. New FCC code workflows also resolve each omitted `implement_model`
or `review_model` from the active `workspace` preference. If both are omitted,
the same temporary route can be selected for both roles. Without a workspace
preference, the defaults remain `north` for implementation and `nemotron` for
review. Explicit model fields keep their selected route; existing jobs and
saved workflow specifications retain their original models.

The separate [PR-repair service](PR_REPAIR.md) uses its configured `policy.model`
and `policy.review_model` routes. It does not inherit this profile preference.

Registration returns a 32-character `lease_id`, a selector
`temporary:LEASE_ID` and the corresponding `custom_LEASE_ID/MODEL_ID` FCC
reference. Use the actual returned values; neither spelling is a provider's
public model name. The default `conservative` Ollama preset and temporary
OpenRouter routes apply a **65,536-token context ceiling and 4,096-token output
ceiling**, independent of a larger advertised window.
The launcher replaces inherited output/context budgets with those trusted
lease bounds, including the corresponding compaction setting. These are token
limits, not byte limits. Claude CLI's request-side thinking controls do not
establish that an upstream model has stopped reasoning.

The lease ID is the first 32 hexadecimal characters of the SHA-256 digest of
its canonical immutable contract. That contract includes a fresh
`registration_nonce`; only the `lease_id` itself and the mutable `enabled`
flag are excluded. Every load recomputes the digest. Changing the model,
expiry, profiles or another bound field cannot reinterpret an old selector,
even after a proxy restart. Disabling a lease preserves its identity. This
detects contract drift; it is not a signature or protection against a malicious
process running as the same operating-system user.

Each successful enable creates a new lease. If the command response is lost,
inspect `status` before trying again; the command does not use an idempotency
key. Registration is not proof of successful account authentication or model
execution. Qualify the route using the bounded checks above before assigning
real work.

### Experimental reasoning capacity

The optional `reasoning` preset creates a new Ollama MiniMax lease with a
**131,072-token context ceiling, 8,192-token output ceiling and 90-second
response-header deadline**:

```bash
python3 bin/temporary-model enable-ollama \
  --capacity-preset reasoning --profile evidence --priority 100
```

Omitting the flag, or specifying `--capacity-preset conservative`, keeps
65,536 context tokens, 4,096 output tokens and a 30-second header deadline.
The larger preset applies only to the reviewed Ollama MiniMax model.
OpenRouter is unchanged. Existing leases keep their original immutable
limits and selectors; do not edit a lease to convert it. Register a new lease,
inspect its returned selector and capacity metadata, and refresh its owned
proxy registration before testing it.

This is an **experimental capacity option**, not a proven solution to the
earlier failures. [MiniMax's API reference](https://platform.minimax.io/docs/api-reference/text-openai-api)
counts thinking within `max_tokens`, so a small allowance can leave no final
answer. The retained failed CLI runs did
not expose an actual `length` finish reason, and neither a larger context
window nor longer header wait establishes the cause of those failures.
The current public catalog does not establish measured capacity for this
route; advertised context is not a successful workload test.

`capacity_preset` and `header_timeout_seconds` make the selected policy
visible in status and model-selection metadata. Catalog `advertised_limits`
and `capacity_verified` describe whether both explicit advertised limits
were supplied, not measured capacity, serving weights or tokenizer accuracy.
A header deadline bounds
the wait for response headers, not the total job. Keep the separate run
timeout: the qualification cohort uses 240 seconds per run. The preset does
not extend that run deadline or the promotional expiry. It also does not
remove reasoning from history, change tools, retry failed calls automatically
or qualify portfolio-wide use.

Two real-repository follow-up trials completed under this preset, using
three 1,536-byte source samples per repository. Independent review supported
one conditional portability issue, required further validation of one
operational hypothesis and rejected two proposals. Neither trial ran project
tests or performed a complete audit. Completion under changed limits is not
proof that any particular limit caused the earlier failures, or that the
model can be trusted to accept its own findings. See the
[capacity checkpoint](VALIDATION.md#2026-10-20--experimental-reasoning-capacity-preset)
for the exact runs, scope and retained failures.

### MiniMax reasoning policy

MiniMax documents M3.1 Flash as an always-thinking model: supported effort
levels include `low`, and disabling thinking is not supported on its native
API. An omitted effort defaults to `max`. See the
[official model invocation guide](https://platform.minimax.io/docs/guides/text-generation#thinking).

For the exact temporary `ollama_cloud` / `minimax-m3.1-flash` route, the harness
requests OpenAI-compatible `reasoning_effort: "low"`. The FCC conversion and
the admission preview use the same policy. The owned transport applies the
same field before dispatch and rejects alternative top-level `reasoning`,
`think` or `thinking` containers. Other models and routes do not inherit this
override.

`low` is a requested effort level, not a promise about latency, output length,
reasoning-token use or provider compliance. The adapter preserves returned
thinking content and tool history; it does not discard prior reasoning to
make the next request fit. The selected lease's context/output ceilings,
expiry and tool restrictions remain in force; requesting lower effort does
not enlarge them.

Selection metadata records `reasoning_policy.requested_effort: "low"`,
`thinking_disabled: false` and `provider_compliance_verified: false`. Response
health records distinguish `temporary_requested_reasoning_effort` from
`temporary_wire_reasoning_effort`; the latter records the normalized outgoing
field, not evidence of the provider's internal computation. The dated
[validation record](VALIDATION.md#2026-10-20--minimax-reasoning-policy-correction)
separates this source policy from live qualification.

### Provider credentials and proxy readiness

The temporary adapter uses the existing FCC provider credential loader.
Ollama Cloud uses the configured `OLLAMA_API_KEY`; OpenRouter uses its existing
provider credential. Configure the account through the normal FCC setup before
testing. Keep the secret out of the lease record and command arguments.
FCC may store credentials as an array: do not manually parse the settings
file or pass its JSON representation as a bearer token.

The adapter creates lease-specific custom provider identities in memory. It
does not register them as persistent defaults or add them to the stock
`fcc-claude` model menu. Use the harness's returned temporary selector.

Register new leases **before** starting the owned harness proxy. Its provider
registry is built at startup, so adding a lease to an already running proxy
requires a drained stop/start. Follow the full
[installation/update procedure](INSTALLATION.md#upgrade-an-existing-installation)
when source files are changing. After active work has drained and the correct
source/configuration is installed:

```bash
bin/fcc-vision-server check
bin/proxy stop
bin/proxy start
bin/proxy status
bin/doctor --backend fcc --profile workspace --model temporary:LEASE_ID
bin/models probe --model temporary:LEASE_ID --timeout 60
```

This is the ordinary owned FCC proxy, normally port **18082**. It does not
start the local model, use the separate local-only proxy or require Ollama to
run locally. Proxy status exposes temporary-route support and the loaded lease
IDs; an unregistered lease is rejected rather than forwarded elsewhere.
`doctor` is a readiness check; the final `probe` sends real synthetic requests.

### Select the route for one task or workflow

Use the returned selector to make a bounded direct task explicit:

```bash
bin/models select --model temporary:LEASE_ID --profile workspace
bin/harness run --backend fcc --profile workspace \
  --model temporary:LEASE_ID --only-tools Read --timeout 120 --max-turns 6 \
  --workdir /ABSOLUTE/APPROVED/PROJECT \
  --task-file /ABSOLUTE/APPROVED/read-only-task.txt
```

Replace the lease ID, directory and task file before running. This command
uses the installed and configured FCC route; successful registration alone
does not make its proxy ready. Omitting `--model` allows the active preference
to apply to a new direct task. An explicit `--model north` keeps that normal
route even while a promotional lease is active.

For an otherwise complete new workflow specification, explicitly replace
only the intended model field, for example:

```json
{
  "implement_model": "temporary:LEASE_ID",
  "review_model": "nemotron"
}
```

This is a fragment, not a complete workflow file. It keeps the independent
review on the specified normal route; omitting `review_model` would allow the
active workspace preference to select that role too. Refer to
[code workflows](CODE_WORKFLOWS.md)
for the required task, checks, roots and budgets. If the lease ends during
execution, the affected requests fail rather than moving the implementation
to the review model or another provider.

### Disable a lease

Disable an individual lease by its returned bare ID:

```bash
python3 bin/temporary-model disable LEASE_ID
python3 bin/temporary-model status
```

Disable retains the record and prevents new selection and dispatch through
that lease. It does not delete evidence, cancel a provider's already accepted
request or replay work through another route. Status includes active, expired
and disabled records; `active` means local lease eligibility, not successful
inference or verified zero billing.

### Private state and installation scope

By default, records live in
`.state/temporary-model-routes/leases.json` beneath that checkout. The file must
be an owned regular file with mode `0600` or `0400`, in an owned private
directory; its maximum size is 128 KiB. At most 32 lease records are retained.
Symlinks, ambiguous JSON and invalid fields are rejected. Do not hand-edit the
file to extend an offer, reuse a lease ID or change an active run's binding.

Use `--config /ABSOLUTE/PRIVATE/leases.json` before the subcommand to manage an
alternate file. For actual workers and the proxy to use that same file, set
`CLAUDE_HARNESS_TEMPORARY_MODELS` to its absolute path in their host environment.
A CLI-only `--config` argument does not reconfigure an already running proxy.
The lease contains no token; provider authentication remains separate.

This state belongs to one coherent installation. Publishing the source does
not install it or restart an existing MCP connection. Follow
[the upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation)
before changing a live harness. A running process with older code does not
gain expiry enforcement because a new checkout has a lease file.

As checked on 20 October 2026, OpenRouter's
[stealth-model page](https://openrouter.ai/stealth) identifies Space Bunny Alpha
as MiniMax M3.1 Flash and says its free stealth period has ended. That offer is
separate from Ollama's dated promotion. The same page describes Ox Alpha as
anonymous and states that its prompts and completions are retained, although
not used for training. Neither a model family match nor the word “stealth”
establishes the price, identity or retention policy of another route.

## Expiry and return to the normal route

Temporary preference should apply only to **new independent jobs**. Do not
replace a model halfway through a run, reinterpret an existing job under a new
alias, or replay a partially completed task merely because its promotion ended.
Inspect uncertain effects with the ordinary coordinator recovery procedure.

Before activation, decide how much earlier than the offer deadline to stop
admission. A job's timeout should fit before the cutoff with conservative
headroom. A provider may bill or reject in-flight requests differently at
expiry; the published deadline alone does not settle that behavior.

The operator procedure is:

1. Keep the baseline route configuration and its current eligibility evidence.
2. Select the approved promotional route explicitly for bounded new jobs.
3. Stop admitting promotional work before the verified cutoff, or immediately
   if price, availability, account eligibility or required capabilities change.
4. Inspect any running or uncertain jobs; cancellation cannot undo completed
   external effects.
5. Recheck the normal route and select it for later independent jobs.
6. Record the end of the pilot and retain all results, including failures.

Returning to the baseline is not permission to ignore its own price,
availability or authentication checks. If neither route is eligible, stop and
report that state. Do not convert a free-only policy into paid inference to
keep a queue moving.

### Request binding and cutoff

Expiry is checked at selection and again for dispatch through an already
selected lease. The request binding includes the lease identity, provider,
model, expiry, configuration path and lease hash. Changing or disabling that
record invalidates the binding; the request is refused instead of being
redirected to the current preferred route.

The cutoff uses the host's UTC clock. Keep the machine's clock synchronized;
this is not an external trusted-time service. A request accepted by a provider
before cutoff can still execute remotely afterward. The owned transport checks
the lease while reading the response and closes its stream at cutoff. That
does not withdraw data already sent, guarantee the provider's billing rule or
prove that a remote computation has stopped.

Expired records remain useful history. No scheduled deletion is required for
new default selections to return to the baseline when there is no other active
lease for the profile. Another active higher/lower-priority lease can still
apply; inspect the full list before claiming that every job uses the baseline.
Existing pinned runs never gain that fallback automatically.

## Data handling and promotion limits

Review the terms of the actual selected provider and endpoint before widening
the pilot from synthetic inputs. Free access does not establish zero retention,
permission to send private repositories or a particular processing region.
An undisclosed “stealth” model needs the same review as a named model.

OpenRouter's own
[data-collection policy](https://openrouter.ai/docs/guides/privacy/data-collection)
and an upstream model provider's policy are separate. OpenRouter's default
content-storage settings do not establish that every selected provider has
zero retention. Check the exact route's current terms and restrictions before
changing the approved data scope.

On 20 October 2026, Ollama's public cloud documentation stated that cloud
prompts and responses are not used for model training. Its
[privacy policy](https://ollama.com/privacy) and
[pricing/FAQ](https://ollama.com/pricing) describe transient content processing
and partner retention requirements, while account and diagnostic metadata
have separate handling. These are published policies, not an independent
audit of a request. General regional statements or an older model's card do
not prove US-only processing for MiniMax M3.1 Flash.

Check the account's actual quota and charges separately. A zero-cost pilot
result does not guarantee unlimited requests, exemption from rate limits or
free use after the deadline. Record the source and time of every pricing
conclusion, and keep historical documentation clearly dated.

## Post-header stream diagnostics

An HTTP `200` confirms response headers, not a complete provider answer. A
truncated or empty streaming body can make the FCC parser request recovery; the
temporary-route single-dispatch guard then blocks a second upstream attempt in
the same request scope. Keep that guard in place: it prevents an ambiguous
response from silently consuming another route or quota.

Retained temporary-route health events include scalar
`temporary_primary_stream_bytes_yielded` and
`temporary_fallback_stream_bytes_yielded` counts, plus matching
`*_stream_end` states: `not_started`, `reading`, `eof`, `cancelled`, `error`,
`consumer_closed_early` or `buffered_unobserved`. These counts measure bytes yielded by
the temporary stream wrapper to its consumer. They are not token counts,
provider billing, proof of tool use or task completion. `0` with `eof` means
the wrapper reached EOF without yielding body bytes; `0` with
`buffered_unobserved` means the transport returned an already-buffered response
whose body length was not observed by the wrapper. `cancelled`, `error` and
`consumer_closed_early` distinguish cancellation, read failure and a consumer stop
before EOF. The latter can be an intentional stop after a terminal model event;
interpret it with the FCC result and worker receipt, not by itself.

The health journal stores no response body, prompt, tool arguments, headers or
exception text for these fields. For a primary non-2xx response, the separate
bounded error diagnostic records only a closed set of provider `code`, `type`
and `param` values; unknown values and arbitrary messages remain unavailable.
Use the route's retained observation IDs and terminal statuses to correlate
these facts. Do not infer a cause from response headers alone, and do not retry
a failed run until its retained evidence has been reviewed.

## Offline runner-to-report regression

The test at tests/test_fcc_harness_worker_e2e.py runs a disposable copy of the
real bin/harness, an FCC inference app, a fake worker and the real reporting
MCP. The synthetic provider returns a ZenMux 403 followed by an OpenRouter
:free 200; the test checks the lease/model mapping through the worker and
confirms the report tool records the terminal result. All provider fixtures
are loopback-only and use synthetic credentials. The Python audit guard in
the child processes denies audited non-loopback socket and DNS operations; it
is test instrumentation, not an operating-system network sandbox.

Run this test inside the FCC Python environment used by the checkout:

    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests/offline_network:tests:lib <fcc-python> -m unittest test_fcc_harness_worker_e2e

This proves the local runner/FCC/reporting control flow and selector mapping.
It does not test model quality, a real provider, actual free billing, or a
completed task from the ZenMux/OpenRouter accounts.

## Validation on 20 October 2026

Two direct-API smoke cohorts made **seven successful synthetic requests** to
Ollama using the exact requested model `minimax-m3.1-flash`:

- Three OpenAI-compatible requests checked an exact text marker, a synthetic
  function call with expected arguments, and a follow-up that used the supplied
  tool result.
- An independent four-request cohort checked a simple red/blue image, a
  complete streamed text response with `stop` and `[DONE]`, an
  Anthropic-compatible text response with `end_turn`, and an
  Anthropic-compatible `tool_use` response with the expected arguments.

Every successful request returned HTTP 200 and echoed the requested model ID.
Output allowances were at most 512 tokens; each case made one attempt with no
automatic retry. These were synthetic inputs, not repository contents. The
stored FCC configuration and credentials were unchanged.

The independent cohort's first version made **four unsuccessful HTTP 401
requests** because its temporary probe script incorrectly parsed FCC's
credential-array representation. Those records and the diagnosis were retained.
Using FCC's normal credential loader fixed the probe setup. These are
authentication/setup failures, not evidence of model capability failure.

Private operator receipts are `ollama-direct-synthetic-probe.json`,
`ollama-independent-capabilities-probe-v2.json` and the preceding failed
cohort plus diagnosis, under `harness-temporary-model-routes-20261020`.
The response's model label is not independent weight attestation.

These checks establish only the observed API cases, not the full advertised
context window, complex screenshots, coding quality, sustained capacity or
independently verified zero billing. Five focused CLI tests also passed.
The first isolated FCC/Claude CLI trial failed local admission because its
default output allowance exceeded the lease ceiling; no upstream request or
fixture edit occurred. After the launcher fix, installed Claude CLI 2.1.267
completed a synthetic loopback `Read`/`Write` regression with three requests,
all at `max_tokens: 4096`. That check proved the request output setting, not
that MiniMax thinking was disabled. Earlier wording claiming disabled
upstream thinking was incorrect. These historical cohorts preceded the
explicit low-effort policy and do not qualify that later change.

The corrected shell-enabled live trial produced a source fix, tests and a
`report_result` structured report. It was **not accepted**: it wrote to
`/tmp/mutcheck` outside the allowed repository and ended with
`error_max_turns` (11 reported turns against a limit of 10), without a successful
final CLI completion. Independent checks passed all 13,824 host-checker cases
and 16 unit tests, and confirmed the function signature and documented
semantics. Those useful code results do not erase the scope and completion
failures.

The narrower `Read`/`Edit`/`Write` trial, `20261020T115319Z-2cdccddb`, completed
with exit 0 and explicitly reported that it had **not run tests**. Independent
host verification then passed all **13,824 cases and 15 unit tests**. Its
observed file-tool paths stayed inside the repository, with no shell or agent
calls and seven complete single-attempt provider responses. The reviewer
accepted this one synthetic file-edit task with host verification, as recorded
in `live-edit-only/review.json`. This supports a limited editing mode; it does
not qualify broad autonomous execution or erase the first cohort's failure.

Disabling the isolated pilot restored omitted-model selection to `north` for
`workspace` and `nemotron` for `research`; `observe` stayed on `qwen`. The
explicit disabled selector was rejected, and the pilot's owned proxy on port
18482 was stopped. `pilot-restoration.json` records the routing check. The
primary installation and persistent FCC defaults/credentials were unchanged.

Full/native runs before the launcher correction were deliberately interrupted
with exit 130 and retained logs. The replacement native run completed with
**504 tests: 498 passed and 6 skipped**, in 64.849 seconds. The full FCC suite
completed with **1,854 tests: 1,847 passed and 7 skipped**, in 403.521 seconds.
An earlier full run hit a system `ps` timeout; focused repetitions and the
unchanged full rerun passed. That failed attempt is retained in the validation
record. API compatibility, useful edits and
accepted bounded task delivery remain separate claims; no global model
promotion follows from these results.
See the dated [validation record](VALIDATION.md#2026-10-20--temporary-model-route-preview)
for the corresponding scope and later results.

After the explicit low-effort correction, 46 temporary-route tests and 83
routing/model-policy/health/vision tests passed. A direct synthetic request
through the guarded transport returned the expected `LOW_ROUTE_READY` answer
with one dispatch and outgoing `reasoning_effort: "low"`. It returned no
reasoning string fields; this does not prove that internal thinking stopped.
The full guarded suite also passed: 1,859 tests, with 1,852 passing and seven
skipped. An end-to-end harness canary then completed and independently passed
a three-file, 416-byte synthetic review: it diagnosed the shipping threshold
error and proposed the correct regression test without editing or executing
code. Its five observed requests all sent low effort; returned thinking
content was preserved. This is acceptance of that bounded review, not a
general autonomous-code-review qualification. Two subsequent real-repository
trials failed without reports: one at the response-header deadline with no
observed HTTP status, the other at accumulated-input context admission after
long thinking-only responses. The output cap may have contributed, but no
`length` finish reason was observed. Portfolio-scale review remains
unqualified; the pilot proxy was stopped. See the
[correction record](VALIDATION.md#2026-10-20--minimax-reasoning-policy-correction)
for the exact limits and distinction between direct API acceptance and
complete task delivery.

## Troubleshooting

**The promotional ID is rejected by `bin/models`.** An exact provider ID alone
does not register a temporary route. Inspect `temporary-model status` and use
the returned lease selector, or use a normal reviewed alias. Check that the
lease is active, matches the requested profile and meets current eligibility.
Do not edit a private catalog cache to make an unknown or paid model look
eligible.

**Enable failed or the selected offer stopped working.** Check the exact model,
UTC expiry, profile, current catalog and private configuration permissions.
Expired or disabled explicit selectors fail rather than choosing another
model. Registration also fails when no useful time remains before cutoff or
the 32-record history is full. Inspect retained state before changing anything;
deleting a lease still referenced by a run makes that run unverifiable.

**The command shows the lease but workers do not use it.** Verify that the
worker, coordinator and proxy run the same installed source and receive the
same `CLAUDE_HARNESS_TEMPORARY_MODELS` path. An alternate `--config` file affects
the management command only. Also check whether the task explicitly selected
a model, which takes precedence over default-route preference.

**Claude works through Ollama but native doctor fails.** These are different
authentication and routing paths. Use the supported route for the pilot;
establish direct native login separately if that backend is needed.

**The cloud model disappears when the internet is disconnected.** That is
expected. Only the separately installed and verified local weights support
the harness's local inference route.

**A short probe passes but coding or reporting fails.** Retain the failed
attempt, narrow the compatibility claim and inspect tool/report evidence.
Advertised context and tool support do not certify the entire agent workflow.

**MiniMax still returns thinking content or reaches the context ceiling.**
This model requires reasoning. Check the selected route's reasoning-policy
metadata and outgoing effort field; do not infer disabled thinking from
Claude CLI environment settings. Low effort cannot guarantee a shorter
history. Split the next task into smaller source ranges and preserve the
failed run rather than deleting prior thinking or raising the lease limits.
If a proposal was recorded before a later failure, it can be reviewed as a
proposal, but it does not turn that run into successful execution.

**The temporary route reports HTTP 400 with only a generic error.** The guarded
transport keeps the client-facing failure non-retryable. Inspect the retained
route health event: `temporary_http_status` is the original primary-provider
status. `temporary_error_body_status` records whether its bounded error body
was parsed, unavailable or rejected. When supplied in the provider's nested
`error` object, known `code`, `type` and `param` values are retained as
`temporary_error_code`, `temporary_error_type` and `temporary_error_param`.
Unknown values, free-form messages and other response fields are discarded;
compressed bodies are not decoded. Reading is limited to 16 KiB and 250 ms,
or the remaining lease time if shorter. These fields describe the primary
attempt only, not any policy-authorized fallback. Run
`bin/models health --run-id RUN_ID` to see the original primary status and those
sanitized fields. ZenMux reports HTTP 403 key denial as
`code: "403", type: "access_denied"`; this is its API-key error class, not a
billing diagnosis. A correlated ZenMux `X-ZenMux-RequestId` is shown only when
it matches the bounded hexadecimal format. Missing fields do not identify a
cause; do not infer an unsupported tool or parameter from HTTP 400 alone.

**The offer expired while a job was running.** Preserve that job and its
effects. Stop new promotional calls, inspect its state and choose the next
authorized step explicitly. Switching providers is not a safe automatic retry.

**The normal route is unavailable after expiry.** Leave the job unstarted or
halted with a clear reason. A fallback must itself meet the configured policy;
its existence does not justify another unreviewed route.
