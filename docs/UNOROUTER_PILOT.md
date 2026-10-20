# Optional UnoRouter synthetic pilot

The pilot answers a narrow question: can an explicitly chosen free UnoRouter
model and provider group return the structured responses that a future harness
adapter would need? It uses small, built-in synthetic fixtures. It cannot read
a repository, accept a task file, execute a generated tool call or delegate a
real coding task.

Use it as an experiment before considering provider integration. It is separate
from [FCC routing and OmniRoute](MODEL_ROUTING.md), [native Claude](NATIVE_CLAUDE.md)
and [local models](LOCAL_MODELS.md). It adds no default route, worker prompt,
Workbench bundle, persistent service or Cline dependency. Passing a probe does
not qualify a model for autonomous coding or install it into FCC.

## Where UnoRouter fits alongside FCC

FCC supplies the local provider connection used by our Claude CLI backend;
the harness adds bounded workers, coordination, tool restrictions and independent
acceptance. UnoRouter is another cloud model supplier. Its practical advantage
is access to multiple providers through one inference key and compatible API,
with explicit provider-group selection. It does not replace the harness's
execution or verification machinery. See the official
[quickstart](https://unorouter.com/en/docs/platform/quickstart) and
[group-pinning guide](https://unorouter.com/en/docs/platform/group-pinning).

The free tier's one-request-per-minute, per-model, per-user limit makes it a
candidate for occasional small experiments, not an established replacement for
multi-turn coding workers. The quality, latency and tool use of a selected route
still need measurement. The current pilot has not been qualified for real
repository work; automatic fallback is intentionally disabled here.

## Create the right key

These account steps were checked against the official documentation on
2026-10-17:

1. Sign in to UnoRouter and open [Tokens / API Keys](https://unorouter.com/en/token).
2. Create a dedicated inference key, for example `claude-harness-pilot`. Save the
   displayed value privately. This is an `sk-...` API key; the separate
   **Settings > API access** token manages the account and cannot send inference.
3. Restrict the key to the selected free model and provider group, disable
   cross-group fallback where offered, and set an expiry. Check the current
   catalog before choosing the route; free-model availability can change.
4. Review and complete the selected model's account consent before evaluating
   it. The requirements below still apply.
5. Store the key using the private-file procedure below. Share only its path
   with an operator, never the value in chat, a task or a command argument.

## Account and data requirements

Review the selected group's data handling before creating a dedicated inference
key. UnoRouter's [privacy policy](https://unorouter.com/en/privacy), reviewed on
2026-10-16, states that free-model providers can retain inputs or use them for
training, that free access requires consent naming providers and countries, and
that free models are unavailable to business accounts. This pilot does not
determine account eligibility or give consent on the account owner's behalf.

Complete any required model-specific consent in your own UnoRouter account.
The local `--consent-free-data-use` flag acknowledges this experiment's external
data transfer; it neither substitutes for the provider's account consent nor
bypasses a refusal. See UnoRouter's
[free-model consent announcement](https://unorouter.com/en/blog/consent-for-free-models).

Only synthetic fixture content is supported here. Do not extend an experiment
to private code, personal data, customer records, credentials or proprietary
prompts. A future public-code trial needs a separately reviewed scope and an
adapter capable of enforcing it.

Use an inference API key rather than an account-management access token.
UnoRouter distinguishes them in its
[Platform API guide](https://unorouter.com/en/docs/platform/platform-api).
The pilot needs no authority to manage keys, billing or account settings.
Keep the dedicated key restricted to the selected model and free group, with
cross-group fallback disabled where the account exposes that setting. Do not
add credit or enable a paid route to make a failed free probe pass.

## Inspect the plan and current catalog

Run these commands from the development checkout. A standard Python 3 runtime
is sufficient; no npm installation, FCC proxy or running Claude CLI is required.

```bash
python3 bin/unorouter-pilot plan
python3 bin/unorouter-pilot catalog --timeout 30
```

`plan` is offline and shows the available fixtures and enforced boundaries.
`catalog` reads UnoRouter's public catalog without a credential or inference
request. Catalog entries are candidates, not evidence of successful execution
or proof of model identity. There is no hard-coded recommendation whose price
or availability could silently become stale.

Choose one exact `:free` model identifier from the current output, then inspect
its provider groups. Replace the uppercase placeholder with that real value:

```bash
python3 bin/unorouter-pilot catalog --model EXACT_MODEL_ID:free --timeout 30
```

Choose one exact group from that model's current metadata. The pilot checks the
selected group's derived prices, rather than assuming that a free-looking name
or the catalog's cheapest aggregate price applies to every group. Missing,
invalid, nonzero or unsupported metadata blocks evaluation before inference.
Every evaluation fetches fresh public metadata; a previous catalog result is
not a permanent authorization.

JSON numbers that would round a nonzero value down to floating-point zero are
rejected before credential loading. For example, `1e-999` is not a free price;
genuine zero values such as `0.0` and `0e-999` remain valid numeric zero.

Preflight requires an online, non-tiered `:free` route with OpenAI chat/text
support and tools. The selected group must appear in both the enabled-group
list and its price map. The minimum advertised limits are a 4,096-token context
window, 2,048 input tokens and 512 output tokens. The chosen fixture also needs
its declared parameters: `response_format` for `structured`, or `tools` and
`tool_choice` for `tool-call`, plus `max_tokens` for both. Structured probes
also require an explicit response-format support flag. Missing capability data
blocks the probe rather than being treated as implied support. These metadata
checks do not measure actual tokenizer limits or model quality.

UnoRouter's [group-pinning guide](https://unorouter.com/en/docs/platform/group-pinning)
documents the `X-Group` request header. The pilot sends one exact group with
one exact model. It does not select `auto`, maintain fallback models, widen
the group selection or choose a paid replacement. This constrains the request
we send; it is not independent proof of an upstream provider's internal routing.

## Supply the key separately from task content

The pilot accepts either the process environment variable
`CLAUDE_HARNESS_UNOROUTER_API_KEY` or `--key-file` with an absolute path to a
private file. Prefer a file populated through your normal secret-management
process: it must be owned by the current user, have mode `0600` or `0400`, and
reside in an owned directory with mode `0700`. Do not use a symlink or a shared
directory.

For example, prepare a dedicated directory without putting a key in shell
history:

```bash
install -d -m 700 "$HOME/.config/claude-harness/unorouter"
```

Save the key there as `api.key` using a private editor or secret-management
tool, then restrict the file:

```bash
chmod 600 "$HOME/.config/claude-harness/unorouter/api.key"
```

Do not put the key directly in a command argument, task, README, model prompt,
chat, committed config or diagnostic paste. Do not print the environment to
check it. The public `plan` and `catalog` commands do not need this key.

## Evaluate one fixture

Replace both uppercase placeholders with the exact reviewed values. The
following command requests one structured response from one model/group:

```bash
python3 bin/unorouter-pilot evaluate \
  --model EXACT_MODEL_ID:free \
  --group EXACT_GROUP_NAME \
  --case structured \
  --key-file "$HOME/.config/claude-harness/unorouter/api.key" \
  --consent-free-data-use \
  --timeout 30
```

The separate tool-call fixture checks the returned function name and arguments;
the requested function is synthetic and is never executed:

```bash
python3 bin/unorouter-pilot evaluate \
  --model EXACT_MODEL_ID:free \
  --group EXACT_GROUP_NAME \
  --case tool-call \
  --key-file "$HOME/.config/claude-harness/unorouter/api.key" \
  --consent-free-data-use \
  --timeout 30
```

Both fixtures use the synthetic numbers `[7, 11, 24]`. The structured fixture
expects exactly `{"case":"sum-v1","total":42,"count":3}`. The tool-call fixture
expects a call to `record_probe` with those same arguments. There is no file,
shell or application tool behind this function.

Do not run these commands as an automatic pair or retry loop. Review the first
result and the applicable quota before choosing a second experiment. UnoRouter
documents a free-model cap of one request per minute per model per user, plus
upstream limits, daily token budgets and concurrency limits in its
[rate-limit guide](https://unorouter.com/en/docs/platform/errors-and-rate-limits).

Each evaluation makes at most one inference POST after preflight. It does not
stream, retry, switch providers or send a follow-up tool result. Public metadata
GETs are separate from inference. A timeout or disconnected response leaves
the inference outcome uncertain; inspect the original request before considering
another experiment. Cancellation is not proof that an upstream request stopped.

`--timeout` accepts 1–120 seconds and applies separately to each HTTP operation,
including its response-body read budget. It is not a hard wall-clock deadline
for the complete command: operating-system DNS resolution and blocking
connection, TLS or response-header reads can exceed the nominal deadline.
Transport uses the fixed HTTPS API host directly; there is no custom endpoint,
proxy or redirect fallback.

## Interpret results and decide whether to continue

Keep four claims separate:

1. An offline regression passes: the local validation and response-checking
   code behaved as expected against fixtures.
2. Catalog preflight passes: published metadata permits this exact experiment
   at the time it was inspected.
3. A live probe passes: the received response satisfies the deterministic
   synthetic contract. Model/provider identity remains unverified.
4. A coding task is independently accepted: an actual candidate passes relevant
   tests and review against its task requirements. This pilot cannot establish
   that claim and reports full task acceptance as false.

Commands write JSON to standard output and do not create a retained run or
receipt automatically. Evaluation status and process exit code are paired:
`probe_passed` / `0`, `probe_failed` / `1`, `blocked` / `2`, and
`outcome_unknown` / `3`. Successful `plan` and `catalog` commands also exit `0`;
that exit code alone is not live acceptance. The report keeps
`full_task_acceptance` false and `inference_attempts` at most one. This counter
records a local attempt before entering the transport; it cannot prove whether
the remote service received or executed a request. A 5xx after a POST is
conservatively classified as `outcome_unknown`.

If retaining an evaluation, redirect its output to a new private file, inspect
it before sharing, and preserve unsuccessful results too. Do not overwrite an
earlier attempt or commit account-specific evidence.

Compare the two fixture types separately. Record the exact model, group,
timestamp, latency, quota failures and deterministic outcome from each intended
experiment. Do not convert a plausible explanation, an HTTP 200, a returned model
name or a model's confidence into acceptance. A well-formed tool call is useful
protocol evidence but does not show that a multi-turn tool loop is reliable.

Consider a full adapter only if a small series of separately authorized probes
is reliable enough to justify further work. The next stage would need scoped
public-code tasks, context budgeting, bounded tool loops, cancellation and
independent host-run tests. Compare total turnaround time and correction work
with an existing route, not only the advertised token price. Failing or
rate-limited models remain experimental; no result changes production routing.

Implementation checks and actual live acceptance are recorded separately in
[validation](VALIDATION.md). This guide and a passing offline test suite are not
a claim that an account has been configured or that a live model has passed.
At initial delivery on 2026-10-16, no inference key was available: live inference
was not performed, rather than tested and failed.

Two separately authorized synthetic probes on 2026-10-18 returned the expected
content, but both ended as `probe_failed`: their returned model identity did not
match the requested identifier. The exact-model check remains enforced; these
results do not qualify a production route or a complete worker backend. See the
dated [validation record](VALIDATION.md) for the observed limits.

## Troubleshooting

- **Missing key or rejected file permissions:** supply the inference key through
  one supported private channel and correct ownership/modes. Do not copy it into
  a task or relax the checks.
- **Unknown model/group or unsupported metadata:** inspect the current public
  catalog and provider groups. A catalog schema change needs adapter review,
  rather than bypassing price or capability validation.
- **Nonzero or unprovable price:** stop that candidate. Do not replace the
  `:free` identifier with the paid model or remove the group pin.
- **`free_consent_required` or consent refusal:** review the selected model's
  consent in your account. The CLI flag cannot make the account eligible.
- **401/403:** inspect key validity, model/group access and account eligibility
  in the provider's interface. The pilot does not create accounts or change
  permissions.
- **402:** inspect the key's restrictions; do not top up or raise spending limits
  as a workaround for this zero-price experiment.
- **413:** the current free route may have a smaller input limit. Retain the
  fixed fixture and report the incompatibility rather than switching to paid.
- **429:** retain the observed limit and `Retry-After` information. There is no
  automatic sleep/retry or model rotation; wait and deliberately schedule a new
  experiment only after understanding the original result.
- **503 or pinned group unavailable:** stop and record unavailability. Another
  live provider is not permission to widen this experiment's group pin.
- **Timeout, disconnect or malformed response after dispatch:** record the
  uncertain or failed probe and inspect original evidence. Do not replay to
  obtain a cleaner report or count the attempt as accepted.
- **Valid HTTP response but failed fixture:** retain the deterministic failure.
  A provider's advertised tool support does not override the observed response.

Remove the dedicated key from the environment or revoke it in your account
when the experiment ends. No background pilot process needs stopping, and no
FCC or native configuration needs reverting.
