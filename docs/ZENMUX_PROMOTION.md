# ZenMux DeepSeek V4.1 Flash promotion

This is a time-limited FCC model preference for the ZenMux account's
DeepSeek V4.1 Flash 1017 token pack. It is deliberately separate from normal
provider defaults and from native Claude Code. The operator selected a
maximum six-day lease, but the pack's exact expiry and current remaining
tokens must be checked in Gift Center before activation.

![ZenMux primary route, exact-free fallback and the point where retries stop](assets/zenmux-temporary-failover.svg)

## What the route does

- Pins the ZenMux slug to `deepseek/deepseek-v4.1-flash` and its OpenAI
  Chat Completions endpoint at `https://zenmux.ai/api/v1`.
- Gives the expiring lease priority for new FCC jobs in every supported
  profile when the caller leaves `--model` unset. The route uses conservative
  Harness ceilings of 65,536 input-context tokens and 4,096 output tokens,
  even though ZenMux advertises a substantially larger model context.
- Lets an FCC request fall back to at most two exact-free OpenRouter models
  only on a known connection-establishment failure or selected HTTP statuses
  (`401`, `402`, `403`, `404`, `408`, `429`, `500`, `502`, `503`, `504`, or
  `529`). A response-header timeout is ambiguous and does not trigger fallback.
  Fallback candidates must fit the request's image, context and output needs.
  Each candidate is rechecked against a fresh OpenRouter catalog immediately
  before dispatch, and the request carries a provider price ceiling of zero
  with provider-side fallback disabled.
- Records the attempted and selected model IDs and outcome as private scalar
  health metadata. It does not store prompts, completions, provider error
  bodies or credentials in the lease.
- Returns new tasks to the previous profile default at the lease cutoff. The
  60-second margin stops admission before `expires_at`; explicitly pinned
  ZenMux requests also stop at the cutoff.

The email's 10-million-token pack and expiry are controlled by ZenMux. Harness
does not observe the account balance or measure every provider-billed token,
so the Gift Center remains authoritative. Usage that is not covered by the
remaining pack allowance may be billed to PAYG. Treat any request as potentially
billable when the remaining balance is unknown or low; a six-day lease does not
cap spend. Before enabling
the route, configure a per-key ZenMux **Credit Limit** that is acceptable as a
maximum paid exposure, verify it on the key itself, and allow up to three
minutes for changes to apply. Use a zero-credit limit only if ZenMux confirms
that zero rejects paid requests; otherwise choose an acceptable nonzero cap.
A model restriction alone does not limit spend. The Harness CLI
requires the operator to repeat the configured value and confirm the cap;
this is an operator attestation, not an API-side verification.

The exact absolute token-pack expiry was not verified in this work. Check the
pack's displayed balance and expiry in Gift Center; set `--until` to the
earlier of that expiry and six days from activation, with additional headroom
if desired. The lease's 60-second margin stops new requests before that
operator-supplied timestamp. The key supplied for this trial is model-restricted;
keep it in FCC's private environment file as `ZENMUX_API_KEY` and never copy it
into this repository, release assets, K3s manifests, task prompts or run logs.
If the ZenMux key or its Credit Limit changes, disable this lease and create a
new one after verifying the new key's cap. The lease cannot detect a changed
provider-side cap or key by itself.

## Retry boundary

The fallback loop operates on one OpenAI-compatible inference request. It does
not replay an entire Harness task and cannot repeat a tool action. It is
allowed only for a known connection-establishment failure or a selected
non-success HTTP status before a successful response starts. Once a successful
response header arrives, a partial stream or malformed model response is
retained for review and is never sent to another model automatically.

Only exact `:free` OpenRouter routes are eligible. The fallback converts the
ZenMux Chat request to OpenRouter's token-limit field and checks the candidate
against the actual request requirements before dispatch. Unsupported request
parameters stop fallback rather than being silently dropped. The fallback is disabled
when the local catalog cache is missing or stale, no model fits, the separate
OpenRouter credential is absent, a candidate's live price/capability check
fails, or response cleanup is uncertain. In these cases the request stops;
the harness does not select a paid FCC fallback. A model-quality failure,
tool failure, failed test or incomplete task also does not trigger automatic
task replay.

An OpenRouter fallback uses the existing `OPENROUTER_API_KEY` setting. It does
not use the model-restricted ZenMux key. If that separate credential is not
available, ZenMux remains the primary and the report records that automatic
fallback is unavailable.

## Enable, inspect and disable

No lease is activated by this release. After checking the key's Credit Limit
and the current pack balance/expiry in the console, set `--until` to an
explicit UTC timestamp no more than six days ahead and no later than the pack
expiry. Harness applies an additional 60-second margin, so its effective
new-request cutoff is one minute earlier.

The CLI stores the model ID, profiles, priority, expiry, the entered Credit
Limit and an operator-confirmation flag in a private lease file. It reads no
key from the command line. The Credit Limit fields document the operator's
assertion; they neither verify nor bind to ZenMux's current key settings:

```bash
provider_credit_limit_usd='0.01' # operator-reported; verify this exact cap on the dedicated key first
bin/temporary-model enable-zenmux \
  --until YYYY-MM-DDTHH:MM:SSZ --priority 200 \
  --provider-credit-limit-usd "$provider_credit_limit_usd" \
  --confirm-provider-credit-limit \
  --profile workspace --profile browser --profile browsentic \
  --profile research --profile services --profile services-write \
  --profile semantic --profile headless --profile evidence \
  --profile reverse --profile reverse-extended --profile acestream-study \
  --profile observe --profile desktop --profile artifacts --profile full \
  --profile mobile --profile mobile-observe

bin/temporary-model status
```

For the current Mac trial, the operator reported a per-key limit of `$0.01`.
The CLI's confirmation records that assertion; it does not read the ZenMux
console or independently verify the provider-side value. Set the example
variable to the exact value shown for the dedicated key before running it.

The active FCC proxy must be started with the lease registered. Follow the
[shared-process stop and reconnect procedure](INSTALLATION.md#step-2-disconnect-stop-and-back-up)
before replacing the installed source. After applying the lease, verify
`bin/proxy status`, `bin/temporary-model status` and the read-only readiness
check below. Replace `LEASE_ID` with the active ZenMux lease ID; this does not
send a model inference request:

```bash
bin/doctor --backend fcc --profile workspace --model temporary:LEASE_ID
```

Stop early and restore the previous defaults with:

```bash
bin/temporary-model disable LEASE_ID
bin/temporary-model status
```

Expiry itself requires no cleanup job or file rewrite; later default-profile
selection falls back to the saved baseline. Disabling a lease is immediate for
new admissions; any task already pinned to it will stop when its binding is
rechecked. Do not edit lease JSON by hand.

## Validation and remaining limits

Offline tests cover the exact model binding, all-profile preference, fixed
capacity limits, 6-day maximum, secret exclusion, profile conversion and
request-level failover boundaries. Synthetic tests do not consume provider
tokens. Treat any live protocol probe as potentially billable when pack
coverage is unknown or exhausted; rely on the configured per-key Credit Limit
as the paid-exposure bound. Run it only after checking the live balance, expiry
and cap:

```bash
bin/models probe --model temporary:LEASE_ID --timeout 60
```

The probe does not verify long-running code-editing quality, every tool, or a
full Harness project task. A passing probe permits a short supervised trial,
not a correctness guarantee.

This preference affects FCC-backed requests only. Direct native Claude, local
Qwen, gateway-only routes and runs with an explicit `--model` remain on their
chosen models. If the lease has expired, the temporary selector fails closed;
new calls that omit a model return to the prior default.

## K3s deployment boundary

This lease is configured only in the Mac checkout. This repository currently
has no Harness container image or Kubernetes workload/chart for the proxy and
coordinator, so this release does not deploy a Harness service to K3s. The
2026-11-02 inventory of namespace `github-actions-claude-harness` found only a
bound 1 GiB runner-registration PVC, with no Harness application workload or
provider credential Secret. The K3s CI runner pool is separate from a deployed
Harness service. Do not copy the Mac's `~/.fcc/.env` or ZenMux key into a
manifest, runner registration PVC, or release asset.

A K3s service requires a reviewed image pinned by digest, an explicit runtime
and persistent-state design, and an approved secret-delivery path for both
ZenMux and optional OpenRouter credentials. The ZenMux key must have its own
confirmed per-key Credit Limit. Schedule placement must use the approved
healthy node pool; never target `syn`. Until those prerequisites exist, do not
describe the Mac lease as deployed to K3s.

## Upstream references

- [ZenMux model page: slug, 1017 offer, multimodal and tool-use description](https://zenmux.ai/deepseek/deepseek-v4.1-flash)
- [ZenMux API quickstart: OpenAI-compatible endpoint and model slug format](https://zenmux.ai/docs/guide/quickstart)
- [ZenMux Token Packs and uncovered usage](https://zenmux.ai/docs/guide/token-pack.html)
- [ZenMux PAYG API keys and per-key Credit Limit](https://zenmux.ai/docs/guide/pay-as-you-go.html)
- [OpenRouter provider-selection constraints](https://openrouter.ai/docs/guides/routing/provider-selection)
