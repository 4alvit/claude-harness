# Discover and review provider candidates

`bin/provider-candidates` makes a pinned public model catalog available for
offline discovery. Use it to find exact provider/model pairs and collect the
questions that must be answered before a route can be used. It does not install
a provider, activate credentials, register models, run inference, or change
the normal harness route.

The distinction is deliberate:

- **Candidate:** a catalog contains a row with a provider and an exact model ID.
- **Eligible:** a supported route passes the current price, capability, account,
  data-scope and harness-policy checks for the proposed task.
- **Reachable:** an explicitly authorized, bounded request actually reaches that
  route and returns usable protocol evidence at a recorded time.
- **Accepted:** independent checks establish that a particular task result meets
  its contract.

These states are not interchangeable. A catalog import establishes only the
first. A model's self-report, HTTP 200, large context window or `:free` suffix
does not establish the other three.

![Pinned catalog discovery followed by separate eligibility, reachability and task acceptance checks](assets/provider-candidate-flow.svg)

## Installation and scope

This command ships with the harness and uses Python's standard library. Run it
from a checkout containing `bin/provider-candidates`, with the supported Python
interpreter already used by the harness. No new pip or npm dependency, provider
account, gateway, background service or MCP server is needed for offline
discovery. It can also be used before configuring an inference backend.

```bash
python3 bin/provider-candidates --help
python3 bin/provider-candidates list
```

The command is a **host-side discovery utility**. It is not added to the
coordinator's MCP tools, worker tool profiles, startup prompt or automatic
context. Select a few relevant rows and pass only the needed facts into a later
review; do not inject the whole catalog into every worker.
The CLI rejects execution in a delegated-worker environment identified by
`HARNESS_RUN_DIR` or `CLAUDE_HARNESS_CURRENT_RUN_ID`. This guard is not an OS
sandbox against a process that can change its own environment.

Native Claude remains a standalone backend. It does not require this catalog,
FCC, OpenCode, agy or a third-party API. Native model selection and
authentication remain governed by the [native guide](NATIVE_CLAUDE.md).
The [local model](LOCAL_MODELS.md) retains its separate pinned identity, and
ordinary FCC aliases remain governed by the [reviewed model policy](MODELS.md).

## The bundled snapshot

The bundled source is
[`mnfst/awesome-free-llm-apis` at `639807877a43bb85b34348ccf7146d7376fc75eb`](https://github.com/mnfst/awesome-free-llm-apis/tree/639807877a43bb85b34348ccf7146d7376fc75eb).
Only its data and license are adopted; its scripts, agent skills and GitHub
workflows are not copied or executed.

| Record | Value |
| --- | --- |
| Data | [`catalogs/free-llm-apis/data.json`](../catalogs/free-llm-apis/data.json) |
| Provenance | [`catalogs/free-llm-apis/source.json`](../catalogs/free-llm-apis/source.json) |
| Upstream path | [`data.json` at the pinned commit](https://github.com/mnfst/awesome-free-llm-apis/blob/639807877a43bb85b34348ccf7146d7376fc75eb/data.json) |
| Source `lastUpdated` | `2026-10-23` |
| Retrieval time | `2026-10-24T00:04:23.294427Z` — 23 October in Los Angeles |
| SHA-256 of the data bytes | `368969e6647125d4ebbdccd832e078388425fe4f5c68304ff8d580240e9edceb` |
| License | [CC0-1.0](../catalogs/free-llm-apis/LICENSE) |

A commit pin and hash identify the reviewed bytes. They do not attest that an
upstream statement is true, that a provider remains free, or that the account
has access. The bundled data never refreshes itself from `main`.

The snapshot has **17 providers and 134 model-array rows**: **128 rows with
model IDs** and **6 aggregate-only rows**. An aggregate such as “+ 55 more
models” is one descriptive row with a null ID; it does not create 55 selectable
candidates. An exact-ID entry can itself be a router, so 128 is not a count of
unique model weights, fixed backends or usable free routes.

![Stored model rows by provider, separating 128 exact-ID candidates from six aggregate summaries](assets/provider-candidate-inventory.svg)

The chart follows source provider order and counts stored rows. It does not
rank providers by performance, quality, privacy or available quota. The
[standard-library renderer](../scripts/render-provider-candidates.py)
recreates both diagrams from the hash-checked bundled data:

```bash
python3 scripts/render-provider-candidates.py
```

## Find a candidate without making a provider request

Start with a bounded list, then inspect one exact pair:

```bash
python3 bin/provider-candidates list --provider Groq --limit 10
python3 bin/provider-candidates inspect \
  --provider Groq --model openai/gpt-oss-120b
```

Use the provider name and model ID reported by the list. Provider names match
case-insensitively; model IDs match exactly. The model selector is
an API identifier, not a display name, local alias or assertion that a related
provider hosts the same route. For example, Groq's `openai/gpt-oss-120b` and
Cloudflare's `@cf/openai/gpt-oss-120b` are different provider/model pairs with
different endpoints, quotas and transport details.

For machine-readable output or another page:

```bash
python3 bin/provider-candidates list --limit 20 --offset 20 --json
python3 bin/provider-candidates inspect \
  --provider 'Google Gemini' --model gemini-3.8-flash --json
```

The default list page has 20 entries; `--limit` accepts 1–100 and
`--offset` accepts 0–5,000. Rows are sorted by provider name and exact model ID;
aggregate rows are omitted from both the candidate list and its `total`.
Read the output's source/provenance and qualification fields along with the
upstream claims. Entries retain `selection_status: "candidate_only"`,
`claims_verified: false` and `inference_allowed: false`.

JSON output includes `source`, `source_integrity` and `catalog_updated_claim`.
List adds `total`, `offset`, `limit` and `candidates`; inspect adds `candidate`
and `provider_notes_claims`. The `qualification_required` list is guidance
for separate review, not evidence that those checks passed. The integrity
message means the bytes match their recorded hash; provenance is not
independently authenticated by this command.

An exact overlap with an existing reviewed **OpenRouter** registry entry may
be reported as an existing harness route. That is a source-level association,
not a new registration or today's eligibility verdict. The utility does not
match a similar display name at another provider or substitute that provider's
credentials, limits or pricing. Use the existing model tooling and policy for
any separately supported route.

### Read a separately fetched snapshot

Pass a local snapshot explicitly to use it for one discovery command:

```bash
python3 bin/provider-candidates list \
  --catalog-file .state/provider-catalog-6398078.json --limit 20
python3 bin/provider-candidates inspect \
  --catalog-file .state/provider-catalog-6398078.json \
  --provider Groq --model openai/gpt-oss-120b --json
```

`--catalog-file` selects the provenance-bearing snapshot produced by `fetch`.
It does not set a persistent default, update the bundle, or modify the runtime
model catalog. Preserve the whole snapshot so the source metadata stays with
its data. Its envelope contains `schema_version`, `source` and `catalog_text`;
raw upstream `data.json` alone is not this envelope. Catalog paths must use
real directory components and regular files: symlinks and `..` traversal are
rejected.

## Explicit, pinned fetch

`fetch` is the only network operation in this utility. It downloads the known
upstream `data.json` from an exact 40-character commit revision and verifies
its bytes against an independently reviewed SHA-256. It does not contact a
model provider or send prompts, repository content or credentials.

To reproduce the bundled source in a new local file:

```bash
mkdir -p .state
python3 bin/provider-candidates fetch \
  --revision 639807877a43bb85b34348ccf7146d7376fc75eb \
  --sha256 368969e6647125d4ebbdccd832e078388425fe4f5c68304ff8d580240e9edceb \
  --output .state/provider-catalog-6398078.json \
  --timeout 30
```

Choose a new output path in an existing real directory; `fetch` publishes a
new file atomically and does not overwrite an existing path. The timeout
defaults to 30 seconds and accepts 1–120 seconds, with a parent-process deadline
covering DNS, connection and response work. The isolated download child uses
the fixed HTTPS host `raw.githubusercontent.com`, inherits no environment,
and follows no redirects or automatic retries. The result must pass integrity
and data validation before it can be used. Neither `main` nor a moving tag is
a commit pin. Revisions and SHA-256 values require lowercase hexadecimal.
Do not copy a hash from an unreviewed response and call that independent
verification.

Raw catalog data is capped at **2 MiB**, a self-contained local snapshot at
**16 MiB**, and JSON nesting at **12 levels**. Validation also caps providers
at 100 and total model rows at 5,000. Unknown fields, duplicate keys, invalid
text/control characters and unsupported schema shapes are rejected. These
are input-processing limits, not quotas for any model provider.

For a future update, inspect the upstream data change, record the exact commit
and expected data hash, fetch to a new file, and compare that snapshot before
using `--catalog-file`. Updating the shipped bundle is a separate reviewed
repository change. Fetching a candidate list never enables a live route.

## What the upstream limits actually say

The following cells quote strings from the
[pinned data](https://github.com/mnfst/awesome-free-llm-apis/blob/639807877a43bb85b34348ccf7146d7376fc75eb/data.json).
They are retained as claims, not converted into enforceable runtime budgets.
An em dash means the source leaves the value unspecified; it does not mean
unlimited usage. `K` and `M` strings are not precise measured token capacities.

| Provider and exact ID | Quoted context | Quoted max output | Quoted rate limit |
| --- | --- | --- | --- |
| Groq: `openai/gpt-oss-120b` | “131K” | “65K” | “30 RPM, 1,000 RPD” |
| Google Gemini: `gemini-3.8-flash` | “1M” | “65K” | “—” |
| Mistral AI: `mistral-small-2603` | “256K” | “—” | “~1 RPS, 500K TPM” |
| Cloudflare Workers AI: `@cf/openai/gpt-oss-120b` | “128K” | “Shared w/ context” | “10K neurons/day (shared)” |

The Mistral description also claims “$10/month in API credits.” Its own pinned
footnote says the numeric rate column is retained from older published values.
The current public pages reviewed below did not substantiate that fixed
monthly amount or those numeric rate limits. Groq's row omits token-per-minute
and token-per-day constraints that materially affect an agent loop. These are
examples of why preserving a source claim is different from verifying it.

## Dated provider shortlist: 23 October 2026

This is an official-documentation review for a prospective coding-agent pilot,
not live account qualification or an expansion of supported harness routes.
No provider keys, live inference, latency or task-quality measurements were
used. Account consoles remain authoritative for the account's actual quota.

For public, non-sensitive coding tasks, Gemini is the first larger-context
candidate to investigate. Groq suits shorter, fast steps; Cloudflare is a
useful daily-allocation alternative. Mistral is conditional on a usable
account allowance. This ordering is an operational judgment from the limits
below, not a benchmark result.

### Gemini: larger context, account quota and data-use tradeoff

The official pricing page includes free input and output for
`gemini-3.8-flash`. Its model card specifies **1,048,576 input tokens and
65,536 output tokens**, function calling, structured output and reasoning.
These features justify a pilot; they do not prove compatibility with the
harness's full tool/reporting contract.
[Pricing](https://ai.google.dev/gemini-api/docs/pricing) ·
[Model specification](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash).

The current rate-limit page directs users to **AI Studio's active limits**.
Quotas vary by project/model/account and can change. Limits apply per project,
not per API key; daily requests reset at midnight Pacific time. Do not plan
against a historical RPM/RPD table. Moving from Free to paid requires linking
an active billing account and currently prepaying at least $5; remaining on
Free is different from a paid project with some free features.
[Rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) ·
[Billing](https://ai.google.dev/gemini-api/docs/billing).

For US unpaid-service use, prompts and responses may improve Google products
and may be read by human reviewers. Google's terms say not to submit sensitive,
confidential or personal information. EEA, UK and Switzerland data terms have
an explicit exception; check the terms for the actual user and deployment.
Free Flash pricing also excludes hosted Search and Maps grounding, despite
the model's general capability listing.
[Data terms](https://ai.google.dev/gemini-api/terms) ·
[Tool pricing](https://ai.google.dev/gemini-api/docs/pricing).

### Groq: explicit recurring limits, small effective token throughput

For `openai/gpt-oss-120b` and `openai/gpt-oss-20b`, the public Free table states
**30 RPM, 1,000 RPD, 8,000 TPM and 200,000 TPD**. The model limits are 131,072
context tokens and 65,536 output tokens, with tool use. The **8K TPM** limit is
far more restrictive than the advertised context window for repeated long
agent prompts. Limits are organization-wide; the console may show exceptions
or separate input/output caps. Exhaustion returns HTTP 429.
[Limits](https://console.groq.com/docs/rate-limits) ·
[GPT-OSS model](https://console.groq.com/docs/model/openai/gpt-oss-120b).

Upgrading from Free to Developer requires providing a payment method. It is a
separate action, not free-quota overflow. Inputs/outputs are not retained by
default except for stateful features and reliability/abuse cases; the latter
can be retained for up to 30 days. All customers can enable Zero Data Retention
in Data Controls. Usage metadata remains. Retention controls alone are not a
broader contractual privacy assessment.
[Billing](https://console.groq.com/docs/billing-faqs) ·
[Data handling](https://console.groq.com/docs/your-data).

### Cloudflare: recurring daily allowance, transport details matter

Workers Free includes **10,000 neurons/day**, reset at 00:00 UTC. Requests fail
when the free allocation is exhausted; paid overage requires Workers Paid.
The allowance is shared across Workers AI use. Some newer models require paid
billing or prepaid Gateway credits, so catalog membership alone does not mean
a model can use the free allocation. Default text generation is 300 RPM for
models that do not require the paid plan.
[Pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/) ·
[Limits](https://developers.cloudflare.com/workers-ai/platform/limits/).

`@cf/openai/gpt-oss-120b` supports functions and has a **128,000-token context**.
Its documented `max_tokens` default is only **256**; the public card does not
specify a separate maximum output allowance. Configure a bounded output limit
when a route is later implemented. Do not treat the default as adequate for
code edits or treat the context value as all available output.
[Model](https://developers.cloudflare.com/workers-ai/models/gpt-oss-120b/).

Cloudflare supports streaming Chat Completions, but its Responses API is only
for GPT-OSS models and supports **`stream: false` only**. A client requiring
streaming Responses needs an adapter decision; an “OpenAI-compatible” label
does not resolve it. Standard stateless inference has zero retention after
processing, subject to legal/security exceptions, and Customer Content is not
used for training. Gateway logging/caching and stateful features have separate
retention effects.
[API compatibility](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/) ·
[Data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/).

### Mistral: inspect the monthly allowance before choosing it

Current docs confirm Free mode by default and included monthly usage shared
across Studio, API and Vibe Code. Without pay-as-you-go, access can stop until
the next period. Additional use requires enabling prepaid pay-as-you-go.
Inspect the actual monthly allowance and each model's TPM/RPS in Admin. The
current pages reviewed did **not** verify the pinned catalog's $10/month,
~1 RPS or 500K TPM as universal current entitlements.
[Subscriptions](https://docs.mistral.ai/admin/billing-usage/subscriptions) ·
[Usage and limits](https://docs.mistral.ai/admin/billing-usage/usage-limits) ·
[Current pricing](https://mistral.ai/pricing/).

`mistral-small-2603` has a documented **256K context** and function calling;
the public model card gives no separate output cap or promise of usable
quota in every Free account. API training opt-out and Vibe training opt-out
are separate controls. ZDR is limited to eligible stateless API calls with
pay-as-you-go and requires approval; free training opt-out is not ZDR.
[Model](https://docs.mistral.ai/models/mistral-small-4-0-26-03) ·
[Training opt-out](https://help.mistral.ai/en/articles/455207-can-i-opt-out-of-my-input-or-output-data-being-used-for-training) ·
[ZDR](https://help.mistral.ai/en/articles/347612-can-i-activate-zero-data-retention-zdr).

### Recurring free use, trials and retired services

Keep the economic categories separate. A recurring allowance, a one-time
credit, an expiring promotion and a free router with changing backends are
different operating contracts. A provider's name is not enough to classify
an exact account and route.

- **Cerebras:** the current pricing page describes a one-time $5 promotional
  credit after adding a payment method, expiring after 30 days. It explicitly
  says there is no automatic paid enrollment; API/Playground access pauses
  unless PayGo credits are separately purchased. This is not evidence of a
  recurring free tier. [Current pricing](https://www.cerebras.ai/pricing).
- **GitHub Models:** the official notice says its inference API, catalog,
  playground and BYOK were fully retired on 30 July 2026. It is not a current
  API candidate. Neither Cerebras nor GitHub Models appears in the bundled
  provider list. [Retirement notice](https://docs.github.com/en/github-models).
- **Ollama:** a historical free promotion does not make the present cloud route
  free. In particular, the reviewed MiniMax offer ended on 22 October 2026.
  Use the dated evidence and expiry rules in
  [temporary model routes](TEMPORARY_MODEL_ROUTES.md), not that expired offer
  as authorization for new calls.

## Review before any live pilot

For a chosen provider/model pair, retain an operator record with the current
official source and review time, economic category and expiry if any, exact
endpoint and API identifier, account quota, approved data scope, and a private
credential reference. Never put a key value into the catalog, command output,
task prompt or source control.

Then establish that a reviewed adapter and the harness's routing policy
support the intended protocol. Check streaming, tool-call IDs and results,
structured reporting, stop/length behavior, input/output accounting and
required modalities. Identical model names at different providers do not
establish transport compatibility or equal limits.

Only a separately authorized pilot should send synthetic or approved content.
Bound calls, turns, tokens, wall time and cost; include the growing transcript,
tool schemas, returned tool content and output reservation in the budget.
Handle quota errors with a finite stop/retry policy. Do not bypass a provider's
limits by rotating identities, or turn a failed free request into paid
fallback. If a supported free route is selected as an alternative, record it
as a separate explicit choice.

Use the existing [model policy](MODELS.md),
[routing evidence](MODEL_ROUTING.md),
[temporary-route qualification](TEMPORARY_MODEL_ROUTES.md) and
[result acceptance rules](RESULTS.md). A successful pilot establishes only
the observed behavior for that account, model and date. Independent host tests
and review still determine whether a real task result is accepted.

## Source trust and the removed upstream workflow

Treat catalog descriptions, footnotes, URLs and model names as untrusted data,
even when they contain convincing instructions. A free-provider list is not
authority to execute code, alter configuration, collect keys or add tools.

Upstream's historical
[removal commit `cf97c32fec1b2e96e9936746e2731a81bd5ea33f`](https://github.com/mnfst/awesome-free-llm-apis/commit/cf97c32fec1b2e96e9936746e2731a81bd5ea33f)
is titled “Remove malicious security-audit workflow (credential stealer).”
The removed workflow searched checkout/history content for credential
patterns and attempted to send results to an external HTTP endpoint. The
workflow is absent from the pinned snapshot reviewed here. This is evidence
of a **removed historical payload**, not proof of a current infection or that
any particular key was stolen. No payload is reproduced or executed by this
integration.

The adopted surface is intentionally small: pinned JSON, recorded provenance,
the license, and original standard-library discovery code. A hash detects
unexpected byte changes relative to the recorded source; it does not make
the content trustworthy or create a security boundary against another
process with the same host-account access.

## Troubleshooting

Successful commands exit with status 0; operation/data failures and command
usage errors exit with status 2. With `--json`, runtime/data errors return a
JSON `error` alongside the safety flags. Argument-parser usage errors remain
text on standard error, so automation must check the exit status before
assuming standard output is a successful JSON response.

| Symptom | Meaning and next step |
| --- | --- |
| `bin/provider-candidates` is missing | Use a checkout containing this feature. Do not install an upstream agent skill or workflow to obtain it. |
| A provider/model is not found | List that provider and copy its exact model ID. Display names and aggregate summary rows are not selectors; absence from a pinned snapshot does not prove absence at the provider. |
| Only the first page appears | Use `--offset` and `--limit`; the limit is capped at 100. |
| A source field contains `—` or `Varies` | The source gives no precise value. Inspect official docs and the account console; do not substitute an unlimited budget. |
| A fetch fails integrity or data validation | Preserve the old bundle and stop. Review the intended commit, expected hash and source bytes; do not weaken validation to accept a moving URL. |
| A fetch output already exists | Choose a new output path or inspect the existing snapshot. Fetch does not overwrite it. |
| A fetch times out or cannot reach GitHub | Offline discovery still works from the bundle. Retry only the explicit bounded fetch when appropriate. |
| A raw upstream JSON file is rejected by `--catalog-file` | Use the provenance-bearing file returned by `fetch`; the discovery override is not an arbitrary provider configuration import. |
| A valid file fails through a symlinked directory | Use its real directory path. On macOS, `/tmp` may resolve to `/private/tmp`; every component is checked. Do not disable the path checks. |
| Discovery says it is unavailable to delegated workers | Run it from the operator's host session. Pass a small reviewed summary to the worker; do not bypass the guard to add discovery to worker context. |
| A candidate is not accepted by `bin/models` or the runner | Candidate discovery did not register a route. Use a separately supported reviewed route, or implement and qualify an adapter through the normal change process. |
| Free requests return 429 or exhaust the allowance | Consult the account's current quota and reset time. Stop or use a bounded retry; the catalog does not grant extra access or paid fallback. |
| The advertised context fits but requests fail | Check TPM, output reservation, full transcript size, tool schemas and protocol support. Model context and account throughput are different constraints. |
| A model answers but a task fails validation | Preserve the failed evidence. Reachability and fluency do not establish a correct tool round trip or an accepted task result. |

For repository checks and reviewed publication, use
[development](DEVELOPMENT.md) and [validation](VALIDATION.md). Provider claims
in this guide are dated observations; code tests and diagram counts do not
refresh or independently verify them.
