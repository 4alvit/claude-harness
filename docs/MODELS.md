# Model selection and routing evidence

The normal FCC cloud route starts with one exact OpenRouter model for each run.
The route must exist in a recent public catalog, advertise the required
capabilities, and have exactly zero for **every** advertised price. For each
eligible OpenRouter chat request, the proxy can try up to three additional exact
`:free` model IDs from the same fresh catalog when the requested route fails
before returning a response to FCC. The route list is task-budget-aware and
rotated across model-ID namespaces (the catalog's model owner prefix, not a
verified hosting provider). This is request-level transport
failover; it does not rerun a Harness task, repeat a tool call, or switch routes
after a response has started. Paid routes are never used.

For an offer that is free only until a particular date, see
[temporary model routes](TEMPORARY_MODEL_ROUTES.md). A promotion needs separate
price, expiry and compatibility review; refreshing the catalog does not
automatically add a new ID or install an expiring preference.

An explicit `--backend fcc --model local` instead uses the optional pinned
Qwen3-Coder model through a separate Ollama-backed proxy on port 18083.
It validates local model metadata without fetching the OpenRouter catalog.
See [local installation, selection and limits](LOCAL_MODELS.md). Native Claude
uses its [own authentication and models](NATIVE_CLAUDE.md#authentication-and-model-selection).

For discovery beyond the approved registry, use the separate
[provider candidate catalog](PROVIDER_CANDIDATES.md). Its entries are unverified
suggestions, not additional `--model` values. Importing a catalog does not change
this route policy, its freshness checks or its exact-zero-price requirements.

## Distribute independent runs across the eligible pool

Use the explicit `auto-free` route when a batch of independent, non-sensitive
audits should sample the current exact-free OpenRouter pool instead of always
starting on North:

```bash
bin/harness run --profile workspace --model auto-free \
  --workdir "$PWD" --only-tools Read,Grep,Glob \
  --task-file tasks/public-project-audit.txt
```

For a broader pool, an audit can cap each FCC response at a practical size:

```bash
bin/harness run --profile workspace --model auto-free --max-output-tokens 32768 \
  --workdir "$PWD" --only-tools Read,Grep,Glob \
  --task-file tasks/public-project-audit.txt
```

The cap is per assistant response, not a cumulative run-token budget. It is
accepted only with FCC `auto-free`, an exact `:free` route, or a reviewed registry
alias that resolves to an exact free route. Catalog eligibility and advertised
completion limits still apply. The cap is enforced by
the worker environment and the proxy's context admission. Omitting it on the
direct CLI preserves the 81,920-token default. The fresh catalog on 2026-10-29 admitted 3 routes at that
default and 11 routes for a typical roughly 45,000-token host estimate with a
32,768-token cap; actual counts change with the catalog and selected tools.
Check the selected pool and route in each retained run before treating that
count as applicable to another task.

Each run selects one exact model ID from the fresh catalog, then pins that
route for the complete run. Independent runs use a private, locked round-robin
assignment file at `.state/models/automatic-free-rotation.json`, so concurrent
submissions do not all choose the same first row. The file stores only hashes
of caller run keys, exact model IDs, pool fingerprints and counters; it stores
no task or project content. Reusing an idempotency key reuses its assignment.
When the eligible pool changes, its fingerprint changes and a new rotation
starts. State is private to this Harness installation and bounded to eight
recent pools with up to 1,024 assignments each.

Because FCC model discovery is disabled in a bounded worker, the Claude CLI
receives its built-in `sonnet` label for an exact catalog route. Harness pins
the selected exact `open_router/<owner>/<model>:free` ID in a private routing
header; the local proxy replaces the request body's label from that header
before dispatch. Run metadata and proxy observations retain the exact route.
This avoids a misleading `unrecognized_model` warning without enabling a
general model catalog endpoint.

`auto-free` is an explicit opt-in. It only assigns exact `:free` IDs that the
fresh OpenRouter catalog lists once, with exactly zero values for every price,
text/tool/tool-choice support, required image input, and enough advertised
context and output capacity for the selected run budget. `openrouter/free` is
excluded because it can silently change the underlying model. A separate
provider-candidate list is not enough to enable a route: providers outside
OpenRouter still need a supported adapter, credentials, endpoint policy, and
privacy review.

The coordinator accepts `model="auto-free"` for FCC jobs and resolves a
specific route at submission. It defaults these jobs to a per-response cap of
32,768 tokens; `max_output_tokens` can override it from 1,024 through 81,920.
The result exposes the requested policy, selected model, and applied cap. The
ordinary default remains the profile's reviewed alias. Route assignment uses a conservative host-side estimate of prompt bytes
and selected tools; it cannot know the final provider-formatted request yet.
The proxy checks the complete request exactly before dispatch and blocks it if
it exceeds the selected model's budget; it does not silently assign a new model
or replay the task. A selected `auto-free` model does not otherwise change
mid-run; only the existing bounded pre-response availability failover may try
up to three other exact free IDs. Neither path replays a Harness task or tool
action.

The catalog size is not the number of models suitable for every run.
`bin/models list` reports the current number of eligible exact-free routes for
at least a small text/tool request; its `default_text_run_eligible_count` and
`default_image_run_eligible_count` fields show how many also advertise the
current 81,920-token default output budget. A headline count such as 815 is the
unfiltered catalog size, not a count of routes this Harness can safely dispatch.
In the fresh 2026-10-29 OpenRouter snapshot, 12 exact-free routes qualified for
a small text/tool request and 11 fit the approximate 45,000-token host estimate
with a 32,768-token response cap. Counts change as the public catalog changes.
Catalog eligibility does
not prove reachability, correct tool behavior, quality, privacy, retention,
jurisdiction, actual zero billing, or the identity of the serving provider.
Use `auto-free` only for data you are comfortable sending to an unverified free
upstream. For many-repository audits, assign one independent audit to each
run; do not send private source to every route as a model benchmark.
Other discovery catalogs do not expand this runtime pool: each additional
provider needs a supported adapter, current price and capability evidence,
authentication and privacy review, and a bounded live qualification before it
can be selected by Harness.

## Choosing a model

Use `--model <alias>` on `bin/harness run` or `bin/harness interactive`. You can
also supply an exact catalog ID with a `:free` suffix or its `open_router/` FCC
reference; the current fresh catalog must still contain that ID exactly once.
Omitting `--model` chooses the profile default:

- `qwen`: `qwen/qwen3.8-27b:free`. Default for `observe`, `desktop`, `artifacts`,
  and `full`, which can return images.
- `north`: `openrouter/free`. Default for `workspace` and `browser`. This is the
  same nondeterministic free router as `free`; its underlying model may change
  between requests. The browser bridge exposes text and DOM evidence.
- `nemotron`: `nvidia/nemotron-3-super-120b-a12b:free`. Default for `research`,
  `services`, and `services-write`; a candidate for reasoning over text and API
  results.
- `dots`: `dots-studio/dots-3-note-preview:free`. Explicit visual alternative.
- `omni`: `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`. Explicit visual
  alternative. Audio and video availability in the catalog does not mean those
  content types are supported by this harness.
- `apodex`: `apodex/apodex-1.1-mini:free`. Explicit experimental text/research
  candidate, with no automatic promotion based on a protocol probe.
- `free`: `openrouter/free`. Explicit opt-in to OpenRouter's nondeterministic
  free router. Its underlying model may change between requests. Historical
  runs using this route remain valid continuation references.

If a profile's implicit default is missing or ambiguous in the fresh catalog,
Harness fails closed and asks for an explicit route choice. It never substitutes
an unreviewed provider just because that route is free. Use `--model auto-free`
only as an explicit opt-in for data suitable for an unverified upstream, or
select a reviewed alias or exact catalog ID. An explicitly requested alias or
model stays the run's primary route; only the bounded transport failover
described below may use another model after a qualifying pre-response failure.
Run `bin/models list` to inspect eligible routes. Availability changes; a
previous successful task is not proof of today's route health.

For example:

```bash
bin/harness run --profile workspace --model north --task-file tasks/local-code.txt
bin/harness run --profile observe --model omni --task-file tasks/local-observe.txt
bin/harness run --profile research --model nemotron --task-file tasks/local-research.txt
```

The task files above must be created with the actual target and acceptance
criteria before launching. Model eligibility does not establish task quality.
Keep the exact tool subset and verify effects in the application or artifact.

## Catalog checks and freshness

The source is the public [OpenRouter model catalog](https://openrouter.ai/api/v1/models).
`lib/model_policy.py` stores the full metadata snapshot privately in
`.state/models/catalog.json`, with source URL, UTC retrieval time and SHA-256 of
the fetched response. No API key is needed to fetch this catalog.

```bash
bin/models refresh
bin/models list
bin/models select --model qwen --profile desktop
bin/models select --model 'org/model-name:free' --profile workspace
bin/models list --offline
```

A catalog is fresh for six hours. Missing, malformed or stale metadata triggers
one bounded HTTPS fetch; if fetching fails, live inference is blocked. A retrieval
timestamp more than 60 seconds in the future is rejected. The proxy rechecks
eligibility on each request, so a long run cannot keep relying on an expired launch-time snapshot.
Use `refresh` when an immediate recheck is needed.

Both fresh catalogs and cached snapshots reject duplicate JSON fields,
nonfinite numbers and numeric underflow to zero before checking prices. A
nonzero literal such as `1e-999` cannot become a free price through float
rounding. The cache must be a regular file and is read within the same 12 MiB
limit as a fresh catalog; a FIFO cannot block catalog inspection. Invalid cached
data triggers the one fresh fetch described above, not stale-data acceptance.

Both `prompt` and `completion` prices are required. Every other published price
must also be finite and exactly zero. Unknown, negative, nonzero, missing,
nested or otherwise uninterpretable pricing is rejected. The `:free` suffix alone
does not establish eligibility. Missing or duplicate model rows, missing text
input/output, missing `tools` or `tool_choice`, and missing image input for an
image profile are also rejected. Exact `:free` catalog IDs are selectable only
after this live validation. New rows may join the automatic request-level pool
only when they also advertise tool support, fit the request's current context
budget, and pass the exact-zero price check. `openrouter/free` is excluded
because it may change the underlying model from request to request.

`bin/models list` includes `automatic_free_catalog`: the model IDs that meet the
minimum text, tool, context and exact-zero-price rules for a small tool request,
along with the model namespace, catalog timestamp/hash and advertised capacity.
The namespace is not the provider that will host an inference request. The list is
metadata only (`live_probed: false`); it does not test endpoint availability,
quality, retention, jurisdiction or provider identity. The number of models
shown in a general catalog is therefore larger than the request-compatible pool.

Offline selection and runner `--dry-run` use the reviewed registry for structural
validation only. Their metadata explicitly says `verified: false`,
`inference_allowed: false` and `catalog.fresh: false`; they make no network call
and cannot prove current availability. A runner-supplied catalog file is a
preflight source; the proxy independently validates against its own catalog.
Local catalogs are metadata under the current user's control, not cryptographic
pricing guarantees. A process with the same user account can replace that data;
the model policy is a configuration guard against accidental paid routing.

Catalog eligibility describes advertised capabilities and pricing at retrieval
time. Endpoint availability and rate limits are only known after a request. The
harness does not promise a backend revision or deterministic output for a fixed
model ID.

## Per-run proxy contract

The runner replaces inherited `ANTHROPIC_CUSTOM_HEADERS` with exactly:

```text
X-Harness-Model: open_router/<exact-free-catalog-id>
X-Harness-Run-ID: <run-id>
```

The default executable is `bin/fcc-harness-client`, a process-local overlay for
the installed FCC Claude launcher. FCC's normal environment builder removes all
inherited `ANTHROPIC_*` variables, including custom headers. The overlay first
uses that sanitization, then reconstructs only the two routing headers from
`CLAUDE_HARNESS_MODEL` and `CLAUDE_HARNESS_CURRENT_RUN_ID`. It reads existing FCC
credentials without migrating settings. No installed file is changed. Check the
environment contract without inference using
`bin/fcc-harness-client --harness-check`. Pointing `--executable` at the unmodified
`fcc-claude` launcher does not preserve the routing headers and will be rejected
by the proxy; executable overrides primarily support explicit test fixtures.
The overlay also removes inherited `CLAUDE_CODE_USE_BEDROCK`,
`CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`,
`CLAUDE_CODE_USE_ANTHROPIC_AWS`, `CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD`,
`CLAUDE_CODE_USE_MANTLE`, and `CLAUDE_CODE_USE_GATEWAY` selectors. These names
were observed in the installed Claude binary's environment schema. The switches
can select another Claude transport despite a local `ANTHROPIC_BASE_URL` and
would otherwise bypass the proxy's free-model policy. The compatibility check
verifies that all seven are absent from the resulting child environment.

### Native file tools and CLI isolation

In the installed Claude Code 2.1.267, `--bare` sets `CLAUDE_CODE_SIMPLE=1` and
omits native `Write`, `Glob`, and `Grep` from the tool catalog even when `--tools` names them. The
runner therefore records `CLAUDE_HARNESS_CLI_MODE=standard` and omits `--bare`
only when a `workspace` or `full` run explicitly selects any of these three native tools. Other
runs retain `--bare` with mode `bare`. Exact `--tools`, `--allowedTools`, and
`--disallowedTools` remain authoritative; standard mode does not grant a broader
tool list. The launcher rejects unknown mode values and removes inherited
`CLAUDE_CODE_SIMPLE` in both modes so the runner's CLI arguments determine it.

Both modes retain `--setting-sources ''`, explicit `disableAllHooks` settings,
`--strict-mcp-config`, `--disable-slash-commands`, and `--no-chrome`. The launcher
sets the following supported isolation controls, observed in the installed
binary's source:

- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1`,
  `DISABLE_ERROR_REPORTING=1`, and `DISABLE_TELEMETRY=1`: disable nonessential
  network traffic, automatic updates, error reporting, and telemetry. The
  launcher restores these controls after FCC's environment preparation.
- `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`: suppresses both startup and later nested
  instruction-file discovery. The harness supplies its worker contract explicitly.
- `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`: disables automatic memory loading.
- `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`: disables CLI background tasks.
- `CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS=1`: skips plugin MCP discovery; any inherited
  `CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS_EXCEPT` exemptions are removed.
- `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1`: disables automatic
  installation of the official marketplace.

Inherited plugin/skill/session-reference synchronization and background plugin
refresh opt-ins are removed. User/project/local settings are excluded, skills
and hooks are disabled, and MCP configuration is explicitly supplied. Standard
mode is not claimed to skip every internal plugin-processing path or every
startup operation that bare mode omits. Administrator-managed CLI policy still
applies. `--safe-mode` is not used because it also disables the required MCP
customizations. Revalidate the exact tool catalog and isolation behavior after
a Claude CLI update.

`/_harness/status` advertises `model_routing_protocol: 1`, the two supported
`routing_headers`, and an empty `configured_fallbacks` array. That array means
there is no saved/global fallback mapping; request-scoped exact-free failover is
computed from the validated catalog at dispatch. Its `default_model` is `null`:
no request is dispatched without explicit per-run routing metadata. After updating an older proxy, finish active runs, stop the
owned isolated proxy, then start it again with `bin/proxy stop` and
`bin/proxy start`. The globally installed FCC service is not changed.

The selection also records validated `context_limits` and the advertised
`tokenizer` family. The effective catalog capacity is the lower model/provider
context advertisement; output is bounded by the provider completion maximum when
present. Missing context metadata blocks inference, while an absent provider
completion maximum remains unknown. A tokenizer family label is not an installed
or verified tokenizer. The proxy performs complete-request budget admission on
every turn, including the locally projected FCC OpenRouter request. See
[context budget policy](CONTEXT_BUDGET.md#applied-complete-request-admission-october-5-2026)
for estimates, initial headroom, images, errors and limitations.

The middleware validates exactly one occurrence of each header, caps request
bodies at 24 MiB, bounds body receipt to 30 seconds, checks actual image blocks
(including images nested in tool results), and rewrites the JSON `model` before
FCC resolves it. This also covers auxiliary Claude requests such as `haiku`,
`sonnet`, and title generation. Concurrent runs can choose different models;
there is no shared routing setting to race or persist.

Only `/v1/messages` and `/v1/messages/count_tokens` are enabled for POST. Other
inference protocols, provider-routing extensions, `extra_body`, plugins and
provider-executed tools are blocked. Tools must be client-executed custom tools.
Image support preserves the existing process-local FCC screenshot adapter.
Document, audio and video blocks are not accepted by this transport.

The same fingerprint-checked converter overlay also normalizes invisible
assistant placeholders. Stock FCC emits whitespace-only assistant rows for
native-reasoning-only history and synthetic boundaries between completed tool
results and subsequent user/image content. Strict endpoints can trim that text
and reject the row as empty. The overlay replaces only a whitespace-only
assistant `content` string with `[No visible assistant text.]` when the row has
no tool calls. It preserves native reasoning fields, structured metadata,
synthetic-boundary type, message position, every tool call/result, and all
images. User and tool content are unchanged. No message or reasoning is dropped.

This corrects a conversion shape reproduced offline against the installed FCC
converter. The failed North workspace run reported an empty-message HTTP 400;
its actual upstream request was not captured, so that run's precise path
(reasoning-only row versus synthetic boundary) remains unconfirmed. The proxy
status includes `assistant_placeholder_adapter: true` once the updated process
is running. Restart only after active runs finish; do not replay an application
action to diagnose a conversion failure.

For an exact `:free` route, each OpenRouter chat request receives a hard
`provider.max_price` ceiling of zero for prompt, completion, request and image
pricing, `allow_fallbacks: false` and `require_parameters: true`. Harness may
then try at most three other exact `:free` IDs from the validated plan, for a
maximum of four model attempts on that one request. It does this only for a
bounded set of transient HTTP statuses (404, 429, 500, 502, 503, 504 or 529) or
connection-establishment errors, and only after the owned local transport has
confirmed closure. Authentication, billing, policy and request errors do not
switch models. Read/write errors, cancellation, uncertain closure, any response
already returned to FCC, and failures during a streamed response stop the
attempt. A 30-second process-local cooldown skips recently failed models and
prevents another route cycle for an exhausted run; a proxy restart clears these
short-lived cooldowns. The price-cap fields follow OpenRouter's [provider
routing contract](https://github.com/OpenRouterTeam/docs/blob/main/guides/routing/provider-selection.mdx#max-price).
The installed FCC currently dispatches one model stream at a time inside a
`/v1/messages` scope; recheck this assumption when upgrading FCC. Because each model request still uses OpenRouter, this
does not recover from an OpenRouter-wide outage or a disconnected local network;
it only helps when one exact free model route is unavailable while OpenRouter
itself can accept the next request. Free-tier quotas and rate limits still apply.

This is local configuration isolation, not an authorization boundary against
other processes running as the same macOS user. Exact MCP tool allowlists and
the worker's task scope still govern actions. The middleware never replays a
Harness task or repeats a tool action. FCC may perform its own generation
recovery only after the bounded exact-free request attempts have stopped; a
failed generation is never permission to repeat an application action.

## Health and protocol probes

Routing dispatch/completion metadata is append-only in
`.state/models/health.jsonl`, protected by an interprocess file lock and private
file permissions. Records include run ID, requested route, catalog timestamp,
HTTP status, elapsed time, error category and aggregate context-budget estimates. Context
rejections are recorded before provider dispatch; admitted requests record input/output
reservations, advertised capacity, remaining estimate and measurement policy. They exclude prompts, screenshots,
tool arguments, response text and credentials. Raw FCC payload/SSE/messaging
logging is disabled in the isolated proxy even if enabled in saved settings.
`request_kind` distinguishes `token_count` from `inference`; a fast token-count
response is not evidence of a successful provider generation.
When request-level failover is enabled, the same record includes the eligible
pool size, bounded candidate count, count of the bounded route-selection cycle,
attempted exact model IDs, selected ID, last transient HTTP status and terminal
failover outcome. Follow-up single-model calls in the same FCC request are not
counted as failover attempts. It still does not identify the actual upstream
provider or attest model quality.

`http_response` means that an HTTP response started; a streamed response may
still fail later. It is not a successful task or a successful model-quality test.
An HTTP `429` is recorded as `rate_limited`. A routing audit failure before
dispatch blocks the request; a completion-audit failure never replays it.
The `rate_limit_origin` is `unknown_upstream_or_fcc_recovery` because installed
FCC has a provider-wide recovery gate. A genuine upstream error on one
OpenRouter model can make concurrent calls wait or immediately receive the
cached error, even when they select other models. Such a response does not prove
that the selected model's own upstream endpoint was called or exhausted its
quota. `provider_dispatch_observed` remains `null`; the ASGI boundary cannot
establish a provider request merely from an HTTP response. Inspect a failed
run's specific provider error and recovery timing before diagnosing availability.
Never retry a real action just to distinguish these cases.

The current FCC response model field can echo the requested route. Therefore
`resolved_upstream_model` and `resolved_upstream_provider` remain `null` and
`resolution_provenance` explicitly says the upstream identity is unknown. Do not
interpret an echoed model ID as observed provider identity.

An explicit synthetic probe sends at most two local-proxy requests:

```bash
bin/models probe --model north --timeout 60
bin/models probe --model qwen --image --timeout 60
bin/models probe --model dots --image --timeout 60
```

The first request uses the auxiliary alias `haiku` and requires a single
`read_probe` tool call. The probe fabricates its result locally with a random
nonce; it never executes an actual tool. The optional image is a generated solid
color PNG inside that result. A second request uses the alias `sonnet` and must
return strict JSON with the correct nonce and, when requested, color. The same
per-run model header governs both requests. Each individual request keeps the
same bounded exact-free route policy as a normal request; a failed probe is not
replayed as a new probe or Harness task. Probe failures are recorded without
raw response bodies.
Catalog, proxy-status and probe reads check both their byte bound and declared
HTTP body length. A valid JSON prefix in a truncated body cannot establish a
usable catalog or a passed probe; malformed chunk termination also fails.
Duplicate fields, nonfinite numbers and invalid or excessive JSON nesting are
rejected in proxy status and probe answers. If the first response is invalid,
the second probe request is not sent. These checks do not turn socket timeouts
into a hard deadline for every DNS, TLS or response-header operation.
`bin/models` uses the installed FCC interpreter when available. Only probing
needs FCC imports: it reads the existing local proxy authentication in memory,
without migrating settings or printing credentials, and refuses redirects.

This verifies the tool-result/JSON protocol and optionally image transport. It
does not verify coordinate accuracy, OCR, application control, research quality,
or a real task's acceptance criteria. Quota is consumed even for free probes.

## Library API and maintenance

`select_model(model_name=None, profile="observe", *, refresh=False,
cache_path=None, offline=False, require_image=None, snapshot=None)` returns a
JSON-safe selection. `known_model_ref(ref)` is pure and validates historical FCC
references without asserting present availability. `custom_headers(selection,
run_id)` creates the isolated header string. `probe_model(...)` and
`record_health(...)` provide the explicit protocol probe and restricted audit
writer.

Before adding a model, review its exact free catalog ID, task role and transport
capabilities, then extend `REGISTRY` and tests. Do not accept arbitrary providers,
replace image validation with a name heuristic, restore saved fallbacks, or
patch the installed FCC package. Tests exercise the installed FCC `ModelRouter`
with hostile paid aliases/fallbacks and simultaneous per-run headers:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_model_policy.py'
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_fcc_routing.py'
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_fcc_vision.py'
```

Record live results and their limits in [VALIDATION.md](VALIDATION.md). Keep
catalog snapshots and health evidence out of version control.

## October 2, 2026 validation observation

The refreshed catalog contained all seven reviewed IDs with zero advertised
prices and required text/tool capabilities. North Mini Code completed the new
synthetic tool/JSON probe through the isolated proxy in 3.153 seconds
(`probe-06ad03c60dc36a3e`). Qwen's image probe received HTTP 429 after 37.768
seconds; the error named the upstream provider shared pool. Concurrent Nemotron
and Dots requests also received 429 while FCC's provider-wide recovery was
active. Those responses do not establish independent endpoint failures for
Nemotron or Dots. This validation did not prove new live visual control. No
provider switch, task replay, or real tool mutation was performed by the probes.

Subsequent real task validation is recorded in [VALIDATION.md](VALIDATION.md):
Omni completed the disposable native code-and-color form, and North completed
offline service diagnostics. These are separate application tests, not stronger
claims about the preceding synthetic probes. Actual upstream model/provider
identity is still not independently exposed by FCC.
