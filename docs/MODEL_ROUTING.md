# Routing observations and the optional gateway

The harness keeps model eligibility, transport observations, and task acceptance
separate. A model can satisfy the current catalog policy and still be unavailable.
An HTTP response can start successfully and then fail halfway through a stream.
A complete model response can contain incorrect work. None of these layers can
substitute for the next one.

The FCC route uses catalog-qualified, bounded exact-free request failover for
eligible OpenRouter chat calls; it never replays a Harness task or uses a paid
route. See [the model policy](MODELS.md) for eligibility, limits and diagnostics.
The optional local model remains a separate pinned route. The gateway is an
explicitly selected experimental route. Native Claude continues to use its own
authentication and models; it does not inherit this gateway's URL or credentials.
See [native Claude](NATIVE_CLAUDE.md) and [local models](LOCAL_MODELS.md).

[Temporary model offers](TEMPORARY_MODEL_ROUTES.md) describes qualification,
price and expiry checks, baseline preservation and the differences between
Ollama cloud, local inference and direct native Claude.

The [ZenMux promotion](ZENMUX_PROMOTION.md) is a separately bounded FCC route
with connection and selected-status failover to exact-free OpenRouter models.
It does not copy provider keys into lease state or switch native Claude tasks.

[Run liveness and bounded retry](RUN_LIVENESS.md) adds optional output watchdogs
and a separate controller for one fresh read-only attempt. Local stream closure,
remote completion and independent task acceptance remain different facts.

The separate [UnoRouter synthetic pilot](UNOROUTER_PILOT.md) inspects its own
catalog and tests built-in fixtures against one explicitly selected free model
and provider group. It is not a `gateway:*` alias or an FCC worker backend.
Changing this gateway's base URL is not a supported way to select UnoRouter.

## Inspect recent evidence without sending a request

```bash
bin/models health
bin/models health --model north --limit 20
bin/models health --model gateway:north --limit 20
bin/models health --run-id "$RUN_ID"
bin/models health --health-path /absolute/path/to/health.jsonl --limit 100
```

Set `RUN_ID` to the identifier of the run being investigated. The default source
is `.state/models/health.jsonl` under the harness installation. The command only
reads local records. It does not contact providers, renew a catalog, launch a
model, retry a request, or select a replacement route.

`--model` accepts a reviewed alias, its exact reference, or an exact `:free`
catalog ID. Gateway routes remain separate: `north` filters the ordinary FCC
route, while `gateway:north` filters the explicitly selected gateway.
`--limit` is between 1 and 100 and defaults to 20 retained observations.

The summary reports:

- The bounded source window, invalid records, partial lines, and any limits hit.
- Requested route and model, request kind, HTTP status, and terminal-response
  observations where available.
- A diagnostic inference from each route's latest retained inference record.
  Recent means within 15 minutes. This is not a live health guarantee.
- Reported retry guidance, with a deadline derived from the recorded header time
  when available. Unknown quota values remain `null`; they are never replaced by
  guessed balances or reset times.
- Separately allowlisted gateway reports and the requests observed on the owned
  FCC-to-gateway transport.

`inference_ready` remains `null`, `live_check_performed` is `false`, and
`task_success_verified` is `false`. A diagnostic command never promotes model
output into independent acceptance evidence.

## HTTP start, terminal response, and task success

A `dispatching` record says the harness was about to send a request. It does not
prove the provider received it. If no terminal record survives, the diagnostic
says `request_started_no_terminal_observed`; it does not claim the request is
still running.

An HTTP `200` only establishes the response status. A terminal response requires
the bounded observer to recognize a complete JSON message or a valid Anthropic
SSE termination sequence. Truncation, a later error event, interruption,
disconnect, invalid framing, nonfinite JSON numbers (including exponent
overflow such as `1e999`), and observer limits remain visible. A complete
response does not establish correct tool arguments, useful code, test coverage,
or successful application effects.

`/messages/count_tokens` responses are labeled `token_count`. They are kept for
diagnostics but excluded from inference readiness and gateway inference-attempt
totals. A successful token count is not a successful model call. Historical
proxy and gateway records without an explicit request kind remain unknown.
Records explicitly labeled `protocol_probe` are recognized as inference probes.

The model echoed in a response may be the requested alias. The observer retains
only a comparison to the requested model, not arbitrary response model strings.
An allowlisted gateway report is labeled with its provenance and kept separately
from `resolved_upstream_model` and `resolved_upstream_provider`, which remain
unknown. A gateway header is not independent attestation of the model weights
or of execution at the upstream provider.

## Rate limits and retry guidance

HTTP `429` establishes that the observed request was rate-limited. It does not
identify the exhausted account, remaining token balance, quota scope, or reset
time. An absent `Retry-After` therefore remains unknown.

The observer accepts a bounded numeric delay or HTTP date and records when the
header was seen. The diagnostic computes the advised deadline from that header
timestamp, not from request completion. This matters for long streams. A delay
in an older record without a header timestamp is `timing_unknown`, even if the
record itself has a completion timestamp.

An active deadline produces `backoff_advised_by_observed_header`. An elapsed
deadline produces `backoff_elapsed_availability_unverified`, not "healthy".
Neither status schedules a retry. Retrying an agent task may repeat an
application action, so the coordinator must make that decision from its task
contract and retained effects.

Gateway transport policy rejection and an attempted retry blocked by the owned
transport remain explicit diagnostic outcomes. They must not be hidden behind
an earlier HTTP status or a syntactically complete response.

## Bounded reading and run receipts

The reader inspects at most the final 512 KiB and 2,000 lines. Each parsed record
is limited to 16 KiB. It discards a leading fragment caused by tailing and an
unfinished final line. Malformed JSON, duplicate fields, nonfinite values,
invalid timestamps, invalid run identifiers, and inconsistent known model
identifiers are rejected. Symlinks and nonregular files are not followed.

Filters apply inside this bounded window. No matching result does not prove
there was no historical request. Inspect `source` flags and choose the relevant
retained log when investigating older activity. Empty or missing logs produce
no observations; unreadable sources are identified as unavailable.

New proxy records use a `request_observation_id` to link dispatch and terminal
records. The summary retains the latest record for each linked request.
Historical records without this identifier remain labeled `legacy_record`;
they are not claimed to be distinct requests.

The runner can retain a compact receipt through:

```python
from lib.model_health import run_health_receipt, summarize_health

summary = summarize_health(health_path, run_id=run_id, limit=20)
receipt = run_health_receipt(health_path, run_id, model="gateway:north")
```

`run_health_receipt` always uses at most 20 observations. Its
`gateway_attempt_metrics` counts only requests observed by the owned
FCC-to-gateway transport. The total deduplicates linked request identifiers;
legacy records are shown individually and excluded from the sum. Gateway inner
attempts and upstream execution remain unknown. This is a bounded diagnostic
receipt, not a complete billing ledger or proof of all activity in the run.
It never changes task acceptance.

FCC runs store this receipt as `transport_observations` in both `status.json`
and `result.json`. Native runs leave it `null`. Missing routing evidence does
not turn a worker failure into success or invalidate unrelated native work.

Only reviewed scalar metadata is returned. Raw prompts, completions, tool
arguments, HTTP headers, provider error messages, API keys, and arbitrary model
identifiers are not included. The existing log and filesystem are still local
operator-controlled evidence; these checks do not make them tamper-proof.

## Explicit gateway selection

The initial gateway policy supports these selectors:

- `gateway:north` uses the reviewed `cohere/north-mini-code:free` model.
- `gateway:nemotron` uses the reviewed `nvidia/nemotron-3-super-120b-a12b:free` model.
- `gateway:omni` uses the reviewed
  `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` model.

Availability is still checked against the current OpenRouter catalog. A selector
does not guarantee that a free model exists today. Context limits, modalities,
required tools, and zero-price eligibility come from the core policy; the
gateway configuration cannot enlarge them. An offline selection is a plan and
cannot authorize inference.

OmniRoute receives the exact `openrouter/<catalog-id>` route. The harness uses
the fixed FCC custom provider identifier
`custom_6f6d6e69726f7574656861726e657373`. It does not accept gateway `auto`, fusion,
combos, arbitrary provider IDs, arbitrary paid model IDs, or configured fallback
lists as model selectors.

The installation supplies an explicit absolute private configuration path in
`CLAUDE_HARNESS_GATEWAY_CONFIG`. A minimal configuration has this shape:

```json
{
  "schema_version": 1,
  "provider": "omniroute",
  "base_url": "http://127.0.0.1:20138/v1",
  "connection_id": "11111111-1111-4111-8111-111111111111",
  "routes": {
    "north": "openrouter/cohere/north-mini-code:free"
  },
  "auth": {
    "file": "/absolute/private/directory/gateway.key"
  }
}
```

The alternative authentication form is `{"env":"CLAUDE_HARNESS_GATEWAY_API_KEY"}`.
Environment references must use the reserved `CLAUDE_HARNESS_GATEWAY_` namespace
so worker environments can remove them even if the optional configuration is invalid.
These are references; an inline key is rejected. Configuration and credential
files must be owned regular files with mode `0600` or `0400`, in an owned private
parent directory such as mode `0700`. Symlinks, hardlinks, relative paths,
unknown fields, and duplicate JSON fields are rejected. The endpoint must use
numeric `127.0.0.1`, an explicit port, and exactly the `/v1` path.

Replace the example `connection_id` with the UUID of the one reviewed OpenRouter
connection created by the pilot. It must be a canonical lowercase UUIDv4.
The adapter pins each outgoing request to that connection; the model selector
cannot select another account. This pin bypasses OmniRoute's ordinary connection
cooldown selection. It does not increase the provider's quota: the host must
inspect observed rate limits and explicitly decide when another task may run.

The canonical configuration fingerprint binds endpoint, connection, exact model
mapping, and credential reference. A changed binding requires a new run. Credentials
are resolved only when needed for dispatch and are never put in descriptors.
Rotating a secret at the same reference does not change the route fingerprint.

Configuration validation does not prove how a running gateway is configured.
The installed gateway must also enforce its reviewed provider/model allowlist
and disable its own implicit fallback or content transformation. Keep its
installation and live acceptance evidence separate from a structural selection.
See [validation](VALIDATION.md) for the distinction between deterministic checks,
live protocol tests, and independent task acceptance.

## Install and operate the isolated pilot

This is an opt-in experiment, not the default FCC installation. The source pin
is OmniRoute `ab1abecf261594deda56ce40089e4055c40728e7` (3.8.52 development
snapshot). Do not substitute a moving branch or an unrelated npm version.
The operator needs Git, npm, and a supported Node version (22.22.2+, 24–26;
not Node 23). The project is substantial even with its dashboard omitted.

```bash
bin/gateway-pilot status
bin/gateway-pilot install
bin/gateway-pilot check
bin/gateway-pilot start
bin/gateway-pilot configure --upstream-key-file /absolute/private/openrouter-key
bin/gateway-pilot audit
```

The key file in this example is operator-provisioned, owned, private, and contains
only the existing OpenRouter key. The installer never harvests another client's
credentials. `configure` requires a fresh pilot without existing connections;
it is not an importer or reconciler for an existing OmniRoute deployment.
Its credential validation can contact OpenRouter. Use a separate limited account
when evaluating a new service; a gateway does not provide additional quota for
an existing account.

All pilot state lives in `.state/gateway-pilot/`. Installation clones the exact
source, uses a private npm configuration and direct registry connections, and
builds the backend. It does not change global npm configuration, FCC's saved
settings, other clients, or the local Ollama installation. Startup generates
private management, JWT and storage-encryption secrets and binds to
`127.0.0.1:20138`. Keep this directory private; it contains credentials and logs.

### Run installation from your own terminal

If npm works in your terminal but the agent's process receives `ENOTCONN`, run
the same pinned installer from that terminal:

```bash
cd /path/to/claude-harness
bash scripts/install-gateway-direct.sh
```

This wrapper checks direct access to the official npm registry, builds the pilot,
and runs its isolated synthetic checks. It stops at the first failure and does
not import provider credentials, start a persistent gateway, reconfigure FCC,
or start the local model. No MCP disconnection is needed for this optional build;
it does not replace the running harness source. Node, npm, Git and Python 3 must
already be available. `HARNESS_PYTHON` can select the Python executable.

DIRECT means no proxy: the wrapper removes HTTP proxy environment variables and
uses private npm configuration with `proxy=null`, `https-proxy=null` and
`NO_PROXY=*`. Do not use the literal npm option `--proxy=direct`: npm expects a URL
and warns that this value is invalid. Global npm settings are not changed.

Each invocation prints a private log directory under
`.state/gateway-pilot/terminal-runs/`. It contains `terminal.log`, `exit-code` and
`result.json`, plus `install.json` and/or `check.json` for the steps executed.
The receipt records the selected mode, last stage, exit status, direct network
mode and whether synthetic checks passed. `live_model_accepted` remains false:
this script never performs live-provider acceptance. The detailed build log
remains `.state/gateway-pilot/install.log`. Failed step output is printed with
its saved path. A failure to preserve required receipts also makes the run fail.

The synthetic check prints its retained evidence directory. A nonzero exit code
means the build or checks have not been accepted. To repeat checks after a
successful build without downloading or rebuilding:

```bash
bash scripts/install-gateway-direct.sh --check-only
```

To build without launching the temporary synthetic-check gateway:

```bash
bash scripts/install-gateway-direct.sh --install-only
```

This mode does not report synthetic acceptance. Run `--check-only` later before
a live experiment. It still requires npm/Git/Node/Python and direct registry
access; `--check-only` needs the existing build, Node/Git/Python but skips npm.

After an interrupted initial fetch, installation can resume only the owned,
empty checkout whose Git metadata matches the expected origin and exact fetched
pin. Unexpected files, refs, index state, redirects or custom Git configuration
are preserved and rejected rather than reset or removed. Inspect the saved
failure receipt and build log before repair. A log ending during fetch alone
does not establish why the earlier process was interrupted.

`check` uses a separate temporary data directory with a synthetic loopback
provider. It records tool round-trip, stream, rate-limit, truncation and content
preservation evidence. It must finish successfully before any live experiment.
A passing synthetic fixture is transport evidence, not model-quality evidence.
Failure to retain the transcript, upstream observations or final receipt makes
the check fail; inspect `evidence_errors` in its CLI report.
See [validation](VALIDATION.md) for whether this check could actually be run in
the current development environment.

Configuration creates one OpenRouter connection and a separate inference key
restricted to the three reviewed free model IDs and that connection. Readback
checks reject unexpected providers, combos, aliases or expanded permissions.
Compression, response/prompt caching, memory injection, automatic model
resolution and stream recovery are disabled in the pilot. Keep the gateway
private and under the same operator's control: a response header cannot prove
that a modified gateway honored those settings before making an upstream call.

After configuration, select the generated binding explicitly:

```bash
export CLAUDE_HARNESS_GATEWAY_CONFIG="$PWD/.state/gateway-pilot/connection.json"
bin/proxy start --gateway-only
bin/models select --profile workspace --model gateway:north
bin/doctor --profile workspace --model gateway:north
bin/models probe --model gateway:north
bin/harness run --profile workspace --model gateway:north \
  --workdir /absolute/disposable/fixture-directory \
  --only-tools Read,Grep --task-file /absolute/path/to/read-only-fixture.md
bin/models health --model gateway:north
```

`probe` consumes live inference and sends only a synthetic tool/nonce exercise.
The task-file example must identify a small public or synthetic fixture and the
acceptance criteria, without revealing the host's expected verification value.
The explicit work directory resolves relative fixture paths; it is not a filesystem
sandbox. The example is not an authorization to send private source to a new
provider. The route remains fixed throughout each run; the coordinator and the
gateway must not silently select another model after an error.

The gateway proxy uses port `18084` and `runs/gateway-vision-server/`, independently
of ordinary FCC on `18082` and the offline proxy on `18083`. It loads only its
explicit custom-provider configuration, with no saved FCC cloud credentials.
The worker receives the local proxy endpoint and fixed model; the gateway
credential and setup variables are removed from its environment. Its loopback
connection ignores ambient HTTP proxies.

Each admitted inference request can make at most one owned FCC-to-gateway
dispatch. The adapter rejects additional FCC retries, redirects, changed model
IDs and missing/mismatched `X-OmniRoute-Provider` / `X-OmniRoute-Model` metadata.
This bounds the adapter's sends, not unknown internal gateway or provider work.
The explicit connection ID is also sent as `X-OmniRoute-Connection` to suppress
the pinned gateway's otherwise implicit same-account retry and account rotation.
That forced-connection path bypasses its usual cooldown selection; the harness
therefore leaves a failed task terminal and reports retry guidance to the host.
It does not schedule another attempt. Unsuccessful gateway HTTP responses are
translated to terminal FCC errors; their original status and `Retry-After` remain
in `gateway_*` diagnostics, avoiding FCC's own potentially long recovery wait.
Context admission measures the actual FCC custom-provider projection, including
continued requests, with the same conservative capacity policy as ordinary FCC.

```bash
bin/proxy stop --gateway-only
bin/gateway-pilot stop
```

Stopping preserves configuration and evidence. It does not stop ordinary FCC or
start/stop Ollama. For source deployment, follow the shared-process drain in
[installation](INSTALLATION.md#upgrade-an-existing-installation); creating this
experimental checkout does not update running MCP clients.

## Compare useful results, then decide

Use identical small fixtures and tool allowlists for `north` and `gateway:north`.
First verify read-only extraction, then a disposable one-function edit with
host-run tests. Retain exact task/fixture hashes, selected model, result status,
wall-clock latency, the transport receipt and the independent host verdict.
Report failed and truncated runs alongside successful ones. Do not rank routes
by self-reported task completion or by an HTTP `200`.

No production routing change follows automatically from a benchmark. A second
gateway hop can add latency without increasing quota or model quality. Keep it
only if measured visibility, account isolation or provider reach justifies the
extra service. Native Claude and offline local inference remain separate choices.

A concrete read-only task for the first comparison is:

```text
Read fixture.txt once with Read. Return the exact line beginning "verification:".
Do not infer any missing content, edit files, launch commands, or claim to have
tested code. Finish through report_result, citing the file and line you read.
```

Create `fixture.txt` in a disposable directory with a new random verification
value generated by the host. The host compares the reported line to the file;
the model must not receive the expected value in its prompt. Use only `Read`
and the runner's reporting tool, and set `--workdir` to that disposable directory.
Run once per route with the same fixture and
limits. A failed report remains failed even if the final prose sounds correct.

For the second comparison, give each route a separate copy of this fixture:

```python
# arithmetic.py
def add(a, b):
    return a - b
```

The task is: "Fix `add` in arithmetic.py to add both arguments. Change only that
file; do not launch other agents or claim host tests passed. Report the change
and any checks you actually performed." Limit tools to `Read,Edit` for this
small patch. The host verifies the diff, then independently checks positive,
negative, zero and fractional inputs in each disposable directory. Compare
only independently accepted results, retaining the failures and their timings.

## Recovery

- `npm` reports `ENOTCONN` or a TLS timeout: inspect the private install log and
  direct access to `https://registry.npmjs.org`. Do not disable TLS validation,
  change the global registry or silently use another package source. Retry the
  pinned install after direct connectivity is restored.
- The binding changed: inspect the explicit config and restart only the gateway
  proxy, then start a new task. Do not reuse a stale run with a new model mapping.
- The gateway reports a missing/different route: the adapter rejects the response.
  Inspect `gateway_route_metadata` and `bin/gateway-pilot audit`; do not treat the
  rejected response as accepted work.
- `gateway_retry_blocked` is true: review the original observed status and task
  effects. The adapter will not replay work automatically.
- `audit` rejects a partially configured pilot: preserve its logs and inspect the
  failed step. Configuration does not overwrite existing accounts or keys; use a
  fresh isolated pilot after preserving evidence instead of repeatedly importing.
- No observations: verify the run ID, installation's health path and bounded
  source window. A native run correctly has no FCC transport receipt.

## Reviewed upstream ideas

This implementation uses the existing FCC custom-provider interface; it does
not import a second gateway UI into Workbench. The optional pilot pins
[OmniRoute's reviewed source](https://github.com/diegosouzapw/OmniRoute/tree/ab1abecf261594deda56ce40089e4055c40728e7).
[FreeLLMAPI's reviewed source](https://github.com/tashfeenahmed/freellmapi/tree/bf1660454fd4e1889fe0c1b5cd10f2af6605afa0)
informed the separation of requested identity from routing evidence and the
decision to expose stream failures rather than replay potentially applied work.
FreeLLMAPI is not installed or a runtime dependency. Neither gateway's popularity,
catalog signature, nor model self-report establishes free access or task quality.

## Implementation ownership

The parent selects a route; workers do not configure the gateway. Model policy
first validates the underlying catalog entry, then `gateway_policy.py` attaches
the private configuration fingerprint. Runner preflight compares that binding
to the separate proxy before starting Claude. On every request, the proxy
revalidates the binding and runs context admission against FCC's actual custom
provider projection.

`gateway_runtime.py` owns the outgoing transport and its request-scoped attempt
counter. It creates only the reviewed custom provider and resolves the credential
at dispatch. `fcc_vision_server.py` owns the Anthropic request/response boundary;
`routing_observation.py` observes bounded response framing without retaining
prompt or completion content. `model_policy.record_health` appends allowlisted
metadata under a file lock. `model_health.py` reads a bounded tail and constructs
the CLI summary and runner receipt. No health-reader action dispatches work.

`gateway_pilot.py` owns optional installation and service lifecycle separately.
It is not imported by ordinary model selection, native execution or the proxy
transport. Changes to the pinned upstream or its management APIs require a new
source review and a rebuilt-server synthetic check; unit mocks alone cannot
validate that boundary. The standalone pilot and proxy use separate credentials,
state and process lifetimes. Source deployment must still follow the shared
coordinator maintenance procedure.

## Focused regression checks

```bash
python3 -m unittest discover -s tests -p 'test_gateway_policy.py'
python3 -m unittest discover -s tests -p 'test_model_health.py'
python3 -m unittest discover -s tests -p 'test_routing_observation.py'
```

These tests use local fixtures. They do not consume provider quota or claim a
successful live model run.
