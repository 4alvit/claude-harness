# Optional local models for FCC

The harness can run text and tool tasks through a reviewed local model:
the original **Qwen3-Coder 30B** or the explicitly imported **Qwen3.8 27B GGUF**
described below. This is an explicit FCC route, selected with
`--backend fcc --model local`. It is optional: installing the harness does not
download model weights or start a model server.

Ollama's `:cloud` models are a different route and require internet access.
They do not replace these local weights or work offline. See
[temporary cloud-model offers](TEMPORARY_MODEL_ROUTES.md) for the evaluation
and expiry procedure.

This guide describes the reviewed **Ollama 0.40.3** runtime and two pinned model choices.
The local route remains **experimental**. It does not promise that a local
model matches Claude on arbitrary tasks.
Use bounded work, independent checks, and the existing reporting and acceptance
contracts. A successful server health check is not a successful coding task.

## Which installation needs this?

Use this route on an Apple Silicon Mac with an existing, compatible FCC harness
installation and the installed Claude Code CLI. Follow [Installation](INSTALLATION.md)
for the reviewed FCC, Python and CLI prerequisites first. The local helper does
not install FCC, Claude Code, OpenCode, agy, or their dependencies.

The initial target is a Mac with **48 GiB unified memory**. Disk capacity and
free memory are separate requirements: the model download is about 19 GB,
while inference also needs context cache, compute buffers and space for macOS
and other applications. The download helper requires at least **24 GiB free
disk space** before starting. This is a download-space check, not a memory
readiness test.

The [native Claude backend](NATIVE_CLAUDE.md) remains independent. It uses the
native CLI's configured Anthropic authentication and models; it does not require
FCC or Ollama. `--backend claude-native --model local` is not the local-model
route. Installing this optional runtime does not change the saved installation
backend, cloud defaults, or existing coordinator execution policies.

## Import the reviewed Qwen3.8 GGUF

This optional replacement accepts exactly the reviewed file, not arbitrary
models inferred from their filenames:

- Filename: `Qwen3.8-27B-TurboFCFusion-735-882-Here-Uncen-NEO-CODER-MAX-MTP-Q4_K_M.gguf`.
- SHA-256: `bc7a6cf2bcc78d1190aaf04d1ab1c5cb845b6ff23aa0e7d24fe0d2ea6d3a7c7c`.
- Size: **18,498,573,856 bytes**. GGUF architecture: `qwen35`;
  file type: **Q4_K_M**, a mixed 4-bit quantization, not uniform 4-bit tensors.
- The internal name is `Qwen3.8 27B Brainwaves NM HERETIC BR LOA1`, which differs
  from the filename. Neither name establishes the fine-tune's provenance or quality.
- Source tag: `harness-qwen3.8:27b-q4km-source`;
  active tag: `harness-qwen3.8:27b-q4km-64k`.
- The existing `--backend fcc --model local` selector follows the active saved
  configuration. The exact new reference is `ollama/harness-qwen3.8:27b-q4km-64k`.

First stop local FCC requests/proxy, leaving no active tasks. Start the owned
Ollama server, then import from the stable installation directory:

```bash
bin/proxy stop --local-only
bin/local-model serve
bin/local-model import "$HOME/Downloads/Qwen3.8-27B-TurboFCFusion-735-882-Here-Uncen-NEO-CODER-MAX-MTP-Q4_K_M.gguf"
bin/local-model verify
bin/proxy start --local-only
bin/models probe --model local
```

If the optional runtime is not installed yet, run `bin/setup-local-model install`
before `serve`. It installs the pinned runtime without downloading the old model.
Importing needs no model download: it requires a regular local file with the
exact size and SHA-256 above. On macOS it stages an **APFS copy-on-write clone**
in the private Ollama blob store and verifies the staged bytes and embedded
tool template. A clone failure stops the import; there is no full-copy fallback
and no deletion of old weights to reclaim space. Keep the download and model
store on a clone-capable volume. Clones have independent file identities; later
changes to the downloaded file do not change the staged bytes.

Progress goes to stderr immediately and every 30 seconds, including stage,
verified GiB and elapsed time. Each create request is bounded to three minutes;
the overall import has a 30-minute deadline. Failed attempts preserve the active
configuration. A completed blob/tag can be reused on an explicit retry.

Both tags are created directly from the local content-addressed blob. Before
activation, the helper verifies the owned server, both tag digests, bounded
local manifests and their exact GGUF layer, architecture, quantization, declared
tool support and context. The schema-2 configuration is then written atomically.
Ollama 0.40.3 uses `models/manifests-v2/ollama.com/library/` tag symlinks;
verification accepts only the exact relative link to the API-reported manifest
digest in `models/blobs/`, then opens that bounded regular JSON file without
following symlinks and checks its SHA-256 and pinned GGUF layer.
Routine verification checks manifests and blob size without hashing 18.5 GB on
every request; an explicit import rechecks the full blob digest. Do not modify
the private blob store outside the lifecycle commands.

The replacement keeps the existing **65,536-token context**, **4,096-token
completion cap**, text-only tool policy, one loaded model and one parallel
generation. The embedded chat template is pinned by hash. Thinking is disabled
by the local FCC request settings. `draft_num_predict=0` deliberately disables
speculative decoding: the file contains an MTP prediction block, but this is
not evidence of an MTP speedup. No vision projector is installed. The model's
256K metadata is not the configured context. Native runtime support and declared
tools do not establish live generation quality; perform the tool roundtrip and
bounded task checks in this guide, and inspect memory pressure/Metal placement.

### Roll back without downloading

The first replacement saves the old configuration as
`.state/local-model/previous-config.json` and retains its model tags and blobs.
Repeated imports/repairs of the same new model preserve that backup. To switch:

```bash
bin/proxy stop --local-only
bin/local-model serve
bin/local-model rollback
bin/local-model verify
bin/proxy start --local-only
```

Rollback verifies the retained previous tags before switching and saves the
current selection as the new previous record, so another explicit rollback can
switch back. Missing old tags prevent rollback; a saved configuration alone is
not proof that the old installation is usable. An initial import without any
prior configuration has no rollback target. Import does not delete either model.
`uninstall` removes only the two currently selected tags and the active config,
preserving the other model's tags. To keep using the previous model, roll back
and leave it installed. `uninstall` always removes the active selection; it is
not a command for deleting the inactive replacement.

After a replacement, refresh an existing ordinary FCC model-picker registration
using the [registration procedure below](#ordinary-fcc-model-picker); restart
the local-only proxy so its model fingerprint matches the new selection. An
explicit old model reference fails when the new model is active, instead of
silently changing the requested model. `install` reuses an active verified
import; if that import is damaged, it fails with an explicit repair instruction
instead of downloading or selecting the old registry model.

## Original pinned model and resource policy

The reviewed settings are deliberately fixed together:

- Source model: `qwen3-coder:30b`, Q4_K_M weights, about 19 GB.
- Source manifest digest:
  `06c1097efce0431c2045fe7b2e5108366e43bee1b4603a7aded8f21689e90bca`.
- Managed model: `harness-qwen3-coder:30b-64k`.
- Harness route: `ollama/harness-qwen3-coder:30b-64k`, or the short alias `local`.
- Context: **65,536 tokens**, configured on the managed model itself.
- Maximum requested completion: **4,096 tokens**; thinking disabled by the
  local FCC settings and Claude launcher environment.
- One loaded model and **one parallel generation**. Ollama's waiting queue is
  limited to four requests; queued requests still consume caller deadlines.
- Flash Attention enabled, with `q8_0` KV cache. Idle weights are eligible for
  unloading after five minutes.

The [official model entry](https://ollama.com/library/qwen3-coder:30b) advertises
tools and a 256K native context. The harness intentionally provisions a smaller
window. [Ollama's context guide](https://docs.ollama.com/context-length) recommends
at least 64K for coding agents and explains how to inspect the actual allocation.

The model activates only part of its mixture-of-experts parameters per token;
that does not mean only the active parameters occupy memory. From the published
attention dimensions, the attention KV cache alone at 64K is approximately
6 GiB with F16 or 3 GiB with Q8, before quantization overhead and other buffers.
Those are architectural estimates, not measured memory consumption on a
particular Mac. Cache quantization can affect output quality, so retain the
tool-roundtrip and task checks below. [Ollama cache and concurrency documentation](https://docs.ollama.com/faq)

Changing context, model or quantization is a reviewed configuration change.
The helpers do not accept an arbitrary model URL or a context-limit override.
Do not edit `config.json` to make a different model look approved.

## Install and start

Run these commands from the stable harness installation directory, not a
temporary checkout. Initial runtime and model downloads require network access;
they intentionally use **DIRECT transport**, bypassing inherited proxy settings.
No global proxy setting is changed.

```bash
bin/local-model install
bin/local-model verify
```

`bin/local-model install` performs the complete optional setup: install or
check the pinned runtime, start its owned local server, and download or verify
the pinned source and managed models. Repeating it reuses verified assets; it
does not silently upgrade the runtime or select a newer model. It leaves the
owned server running, but does not change FCC settings or start the FCC proxy.

For bounded harness tasks, continue with:

```bash
bin/proxy start --local-only
bin/doctor --backend fcc --profile workspace --model local --only-tools Read,Write
```

For the ordinary FCC model picker, use the separate
[registration steps](#ordinary-fcc-model-picker) after installation instead.
Neither setup path silently migrates an existing FCC configuration.

The lower-level commands remain available for inspecting each setup stage:

```bash
bin/setup-local-model install
bin/local-model check
bin/local-model serve
bin/setup-local-model download
bin/local-model verify
```

The runtime installation stage downloads the pinned upstream Darwin archive,
checks its exact size and SHA-256, safely extracts it, records file hashes, and
checks that both the CLI and inference runner contain native `arm64` code.
Repeating the command checks an existing installation; it does not silently
upgrade it.

`serve` starts an owned background process on **127.0.0.1:11435**, using a
private home directory, model directory and temporary directory. It refuses
to adopt or stop an unrelated process occupying that port. No login item or
system service is installed.

Installation, `start` and the lower-level `serve` require a native arm64 Python
process on macOS.
A Rosetta/x86_64 terminal is rejected before Ollama launches; use a native
terminal and arm64 Python. Read-only `status` and executable `check` remain
available without launching the runtime.

`download` is the explicit model-weight network operation. It checks the source
manifest digest, creates the managed 64K model, verifies its metadata, and only
then saves the local configuration. A digest mismatch is a failure, not an
invitation to trust a changed registry tag. When an existing configuration
passes fresh local verification, repeating `download` returns `changed: false`
without contacting the registry or pulling again. Missing or invalid assets
may be repaired by this explicit command; ordinary verification and task
execution never download them.

The model-pull loop has a **four-hour deadline**. It prints numerical progress
and an elapsed-time heartbeat every **30 seconds**, including while waiting for
new progress. Individual network reads can wait up to five minutes, so the
deadline is checked when a stream read returns rather than being an exact
wall-clock interruption. A heartbeat confirms the helper is alive; it does
not guarantee that more model data has arrived.

To pause the model-download phase, interrupt only the foreground
`bin/local-model install` or `bin/setup-local-model download` helper with Ctrl-C
and leave its owned Ollama server running. Do not delete partial model files. Run the same explicit
download command again to let Ollama resume reusable partial data. The helper
still requires the final pinned digest and metadata checks before accepting
the configuration. A controlled interruption/resume check on October 13
preserved **1,056,096,448 bytes** of partial data with the same server process;
the resumed download later completed and passed the pin checks. Download
completion and subsequent inference were checked separately; see
[Validation](VALIDATION.md) for the measured results and failed attempts.

`verify` checks the owned server, pinned version, installed model digests,
declared tool capabilities and model context settings. It does not generate text
or prove GPU use. `doctor` checks harness readiness for the selected tool subset
without requesting model inference.

The local FCC proxy uses **127.0.0.1:18083** by default. The ordinary cloud FCC
proxy continues to use port 18082. Local requests require the local proxy's
matching configuration fingerprint. Do not point `--model local` at the cloud
proxy.

Private files are stored under the installation:

- `.vendor/ollama-0.40.3/`: pinned executable, runner and installation receipt.
- `.state/local-model/`: configuration, process identity, private home,
  temporary files, model storage and `server.log`.
- `runs/local-vision-server/`: local proxy state, console output and server log.
- `.runs/<run-id>/`: normal per-run evidence and reports.

Keep this installation at its established path. These are local runtime assets;
do not add model weights, credentials, logs or run evidence to a source commit.

## Run a bounded task

Prepare a task file with an explicit target, allowed changes and acceptance
criteria. For example:

```bash
bin/harness run --backend fcc --model local --profile workspace \
  --workdir /ABSOLUTE/PATH/TO/REPOSITORY \
  --task-file /ABSOLUTE/PATH/TO/task.md \
  --only-tools Read,Write --timeout 600 --max-turns 20
```

Add `Bash`, `Edit`, or another exact tool name only when the task needs it and
the selected profile exposes it. The reporting tool remains managed by the
harness. Use `bin/harness profiles --backend fcc` to inspect profiles.

Make the final reporting step explicit in the task. The live model sometimes
used incorrect argument keys or repeated an already recorded report. This
short ending helped the fresh validation tasks:

> Call report_result with exactly these keys: outcome, summary, evidence,
> changes, blockers. Use real JSON arrays for evidence, changes and blockers,
> not strings containing arrays. A validation error is not a recorded report;
> correct its arguments before finishing. After a successful report response,
> do not call more tools: finish with the plain text DONE. If the tool returns
> REPORT_EXISTS, do not retry; finish with DONE.

Keep timeout and turn caps finite. The successful code fixture used 20 turns
and explicit report formatting; its earlier 12-turn attempt failed despite a
correct patch. More turns alone do not establish reliability. Check the saved
result independently and preserve failed attempts. An interactive local
session uses the same route:

```bash
bin/harness interactive --backend fcc --model local --profile workspace \
  --workdir /ABSOLUTE/PATH/TO/REPOSITORY --only-tools Read,Write
```

The model is text-only. Image-requiring capability selections are rejected;
installing local inference does not make screenshots, vision or image-bearing
tool results work with this model. Narrow the capability selection to text
tools when appropriate.

Read-only route checks are available separately:

```bash
bin/models select --model local --profile workspace
bin/models select --model local --profile workspace --offline
```

The first checks live local metadata. The second only reads the saved local
configuration and reports `inference_allowed: false`; it cannot establish
server availability. Here `--offline` means a structural check, not an inference
mode. `bin/models list --offline` also includes the optional local entry.
Ordinary `list` and `refresh` fetch the cloud catalog as well, so they are not
needed to choose `local`. Do not pass cloud-catalog options to local selection.

## Context is a practical limit

The complete request includes CLI instructions, tool schemas, task text,
conversation history and tool results. The admission policy measures both the
Anthropic request and its FCC Ollama projection, using conservative UTF-8 JSON
byte units rather than pretending to know an exact model token count.

At the configured 64K window, the initial allowance is **32,768 units**. A
continued request with a 4,096-token output reservation has **51,609 units**,
after the uncertainty reservation. These are complete-request allowances,
not sizes available entirely to the user prompt. A 64K model window therefore
does not mean a 64K-token task file is accepted.

Prefer a few exact tools, short file excerpts, small patches and fresh bounded
handoffs. Adding many MCP servers, skills or large tool results can exhaust the
allowance before useful work starts. Over-budget requests fail before provider
dispatch; the harness does not silently truncate them or switch to a larger
cloud model. See [Context budget](CONTEXT_BUDGET.md).

The local launcher also sets Claude's maximum-context and auto-compaction hints
to 65,536. They do not replace server-side admission: the CLI's token estimate,
model metadata and compaction behavior differ from the conservative byte-based
gate, so a request can be rejected before the CLI decides to compact it.

An installed Claude Code 2.1.267 capture against a synthetic provider measured
**15,176 bytes** for the initial request and **14,812 bytes** for its FCC
projection, below the 32,768-unit initial allowance. It included the actual
harness instructions and Read, Write and reporting schemas; all three fixture
requests passed admission. This is evidence that this bounded CLI setup fits,
not a general prompt-size guarantee or a real-model quality result.

## Verify native execution and Metal separately

```bash
bin/local-model check
bin/local-model status
```

These commands distinguish static executable checks from runtime readiness.
An upstream Darwin binary may be **universal**, containing both `arm64` and
`x86_64` slices. That is compatible with native Apple Silicon execution; it is
not an Intel-only build. The installer checks the CLI and `llama-server` for an
`arm64` slice. An `active_gpu_verified: false` field means this static check has
not demonstrated active GPU inference, even if the server is running.

After an explicit live probe or task has loaded the model, inspect allocation:

```bash
OLLAMA_HOST=http://127.0.0.1:11435 .vendor/ollama-0.40.3/ollama ps
```

Check that the managed model has `CONTEXT` 65536 and examine `PROCESSOR`, runtime
logs and macOS memory pressure. Ollama documents `100% GPU` as full GPU
placement; on this Mac, confirm Metal initialization in
`.state/local-model/server.log`. Confirm the selected cache type and Flash
Attention from the runtime's allocation/startup evidence as well. An empty
`ps` result can simply mean the five-minute idle unloading period elapsed.

Report this as **native Apple Silicon with observed Metal execution** only
after those live checks. The archive and architecture checks do not establish
an M5-specific binary, special M5 optimization, a throughput target or a
particular memory footprint. Keep measured values and their task/context
conditions in [Validation](VALIDATION.md).

The October 13 check of **Qwen3-Coder 30B** observed ARM64 `llama-server`, Metal placement of
49/49 layers, `100% GPU`, a 65,536-token allocation, Flash Attention and a
3,264 MiB Q8 KV cache. Ollama reported 22,040,029,428 bytes allocated on the
GPU. A short warm sample generated 178 tokens at about 82.29 tokens/second;
the host snapshot showed zero swap use and 22% free memory. These are measured
conditions for that sample, not guaranteed memory headroom or coding-task
throughput. The full validation record includes both passing and failing
live tasks. The lifecycle check found and corrected a port-reuse issue after
shutdown. Immediate restart, refusal while the model server was stopped,
metadata verification and a fresh protocol/tool-roundtrip probe then passed.

## Repeatable checks

The focused tests use synthetic local endpoints and temporary fixtures. Run
them with the Python interpreter that contains the reviewed FCC package:

```bash
FCC_PYTHON="${FCC_PYTHON:-$HOME/.local/share/uv/tools/free-claude-code/bin/python}"
"$FCC_PYTHON" -m unittest \
  tests.test_local_model_runtime \
  tests.test_local_model_lifecycle \
  tests.test_local_model_import \
  tests.test_local_model_policy \
  tests.test_local_fcc_server
```

These tests cover pin/configuration checks, lifecycle ownership, route isolation,
context rejection, malformed budgets, actual FCC conversion against a synthetic
endpoint, and the proxy's outbound guard. They do not download weights or prove
the real model can solve a task.

To repeat the optional installed-CLI context capture, point to an already
installed compatible Claude executable:

```bash
HARNESS_TEST_CLAUDE_CLI="$(command -v claude)" \
  "$FCC_PYTHON" -m unittest discover -s tests -p test_local_runner.py
```

This starts the real CLI against a synthetic local provider, permits Read and
Write in a temporary fixture, and measures the requests after the real local
launcher environment and harness instructions are applied. It does not invoke
a real model. The optional capture test is skipped when the environment
variable is absent or empty; a skipped test is not a successful capture.

The following command **does perform local inference**. It sends a bounded
synthetic tool call/result exchange; it does not execute a task tool:

```bash
bin/models probe --model local --profile workspace --timeout 120
```

Inspect the returned `status` and `tool_roundtrip` fields. A passing probe is
protocol evidence, not an independent code-quality assessment.

For a repeatable file-task check, create a fresh fixture:

```bash
local_check_dir="$(mktemp -d "${TMPDIR:-/tmp}/harness-local-check.XXXXXX")"
local_check_expected="$(mktemp "${TMPDIR:-/tmp}/harness-local-expected.XXXXXX")"
python3 - "$local_check_dir" "$local_check_expected" <<'PY'
import json, pathlib, secrets, sys
root = pathlib.Path(sys.argv[1])
value = {"nonce": secrets.token_hex(16), "values": [7, -3, 12, 0, 5]}
source = json.dumps(value) + "\n"
(root / "input.json").write_text(source)
pathlib.Path(sys.argv[2]).write_text(json.dumps({"input_text": source,
    "output": {"nonce": value["nonce"], "doubled": [14, -6, 24, 0, 10]}}))
PY
bin/harness run --backend fcc --model local --profile workspace \
  --workdir "$local_check_dir" --only-tools Read,Write \
  --timeout 600 --max-turns 20 \
  --prompt 'Read input.json. Write output.json with exactly two fields: nonce copied unchanged, and doubled containing each input value multiplied by two in the original order. Read output.json back and report the observed result. Leave input.json unchanged. Do not use any other task tools. Call report_result with exactly the keys outcome, summary, evidence, changes, blockers; use real JSON arrays for the last three. Correct any report validation error. After a successful report or REPORT_EXISTS, call no more tools and finish with the plain text DONE.'
python3 - "$local_check_dir" "$local_check_expected" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
expected = json.loads(pathlib.Path(sys.argv[2]).read_text())
assert (root / "input.json").read_text() == expected["input_text"]
result = json.loads((root / "output.json").read_text())
assert set(result) == {"nonce", "doubled"}
assert isinstance(result["doubled"], list)
assert all(type(value) is int for value in result["doubled"])
assert result == expected["output"]
print("Independent file-result check passed")
PY
```

Inspect the run's observed tool calls and report too. The host keeps its expected
result outside the task directory and checks the unchanged input and saved
output. This does not by itself prove tool order or general task quality, and
is not an isolation boundary against the same OS user. Preserve failures and prepare a
new fixture for a deliberate retry. Do not reinterpret a model's confident
self-report as acceptance.

The existing `bin/verify-run` workspace/services contracts currently require
OpenRouter catalog and pricing evidence. They are not the acceptance checker
for this local example. Use their documented scope in [Smoke tests](SMOKE_TESTS.md),
and keep local observations separate from cloud-model results.

## Offline boundaries

After installation and model download, the selected inference route is local:
Claude CLI → local FCC proxy → owned Ollama server. The proxy does not load
saved cloud credentials, has no configured cloud fallback, rejects other model
routes and provider overrides, and constrains its Python outbound connections
to the configured numeric loopback Ollama endpoint. The server runs with
`OLLAMA_NO_CLOUD=1`. Missing models, changed digests, mismatched context or a
stopped server produce an error; they do not trigger a download or cloud retry.

This is **local inference, not a whole-machine network sandbox**. In particular:

- The first runtime/model downloads require the internet. Keep the compatible
  Claude CLI, FCC dependencies and any selected MCP tool packages installed
  before disconnecting; a tool launcher that downloads a missing package cannot
  complete offline.
- Browser, web, Git-host, messaging and other service tools may use the network.
  Bash and other programs can also make network requests under their normal
  permissions. Choose local tools and local inputs for an offline task.
- Disabling CLI telemetry, updates and other nonessential traffic reduces
  incidental network activity; it is not an OS-level egress guarantee.
- The model server's cloud-disable setting does not forbid an operator from
  deliberately invoking its model-download API. The helper exposes downloads
  through explicit `bin/local-model install` or
  `bin/setup-local-model download`; `start`, verification and task execution
  never download weights.
- Local state and loopback endpoints are controlled by the current OS user.
  Process identity and configuration checks prevent accidental cross-routing;
  they do not defend against another program with the same user's authority.

An October 13 Qwen3-Coder file task passed with an additional macOS sandbox on the FCC launcher
and its Claude/reporting children; a non-loopback connection returned `EPERM`.
The parent harness remained outside that sandbox for process-ownership checks,
and the Mac itself remained online. This was an explicit validation fixture,
not a sandbox automatically installed by `--model local` or proof that all
optional tools work offline. The first sandboxed attempt failed after repeated
reports; a fresh task with the stop-after-report instruction completed. Details
and run identifiers are in [Validation](VALIDATION.md).

Claude CLI may display estimated USD costs even when it labels the model's
cost basis unknown or provider first-party. These CLI estimates are not actual
Ollama provider charges and do not establish cloud inference. Use route and
runtime evidence to identify where generation occurred.

### Ordinary FCC model picker

Registration in an existing ordinary FCC installation is a separate, optional
step. First complete local model setup and leave its owned server running:

```bash
bin/register-local-model --check
bin/register-local-model
```

The check verifies the local model and reports whether registration would
change anything, without writing FCC configuration. The registration command
changes only FCC's saved `OLLAMA_BASE_URL` to `http://127.0.0.1:11435`. It
preserves the default model, auxiliary aliases, fallback models and credentials;
it does not select the local model globally. A conflicting process environment
override or concurrent configuration change causes a failure instead of an
overwrite. `FCC_PYTHON` can point to the interpreter of the existing FCC
installation if it is not at the standard uv path.

Registration neither creates a missing FCC configuration nor migrates an old
schema. If it reports schema 1 while the installed FCC requires schema 2,
follow the separate [FCC configuration migration guide](LOCAL_MODEL_FCC_MIGRATION.md)
to back up and explicitly migrate first. On the reviewed installation, the
migration preserved effective settings and credential semantics; the subsequent
registration changed only the Ollama endpoint and a repeat made no changes.

The command does not start, reload or restart ordinary FCC. Start or reload that
application through its usual operator controls so it reads the new endpoint.
In its Admin UI, use the **Ollama provider test** to discover the installed
models: an unreferenced provider is not necessarily discovered automatically.
Check the actual picker after discovery; registration alone does not prove a
running UI has refreshed. The live validation exercised FCC's actual
`ProviderRuntimeManager.refresh_provider('ollama')` under a local network guard
and discovered both installed models. It did not refresh or inspect an ordinary
FCC UI.

The exact full model reference can also be passed through the ordinary FCC
launcher:

```bash
# Imported Qwen3.8 GGUF
fcc-claude --model ollama/harness-qwen3.8:27b-q4km-64k

# Original Qwen3-Coder, if its retained tag is deliberately selected
fcc-claude --model ollama/harness-qwen3-coder:30b-64k
```

This is an ordinary FCC session, not a `bin/harness` run. Its saved fallback
models, auxiliary aliases, tools and context settings may differ. It does not
inherit the isolated proxy's context admission or outbound guard and must not
be presented as proof of local-only operation. In particular, the reviewed
stock launcher configures a 190,000-token auto-compaction window, which is not
the managed model's 64K capacity. Do not rely on that setting to protect a
long local conversation. Use the explicit harness route above for its bounded
requests and documented guarantees.

## Stop, restart and troubleshoot

For a normal restart with weights already present:

```bash
bin/local-model start
bin/proxy start --local-only
```

`start` requires a saved local model configuration before launching the owned
runtime, then verifies the model. It never installs a runtime or downloads
missing weights. Use `install` for first setup or an explicit reinstall.
The lower-level `serve` command remains available when starting the runtime
before a separate model download; it does not replace model verification.

To stop the optional components after finishing their active tasks:

```bash
bin/proxy stop --local-only
bin/local-model stop
```

These commands address their owned processes; they do not kill an unrelated
Ollama application or the ordinary cloud proxy. Stopping does not delete weights.

### Remove the managed model weights

Finish active local tasks and stop new requests from ordinary FCC or other
clients of this Ollama server. Then stop the harness's local proxy and explicitly
uninstall the two model entries:

```bash
bin/proxy stop --local-only
bin/local-model uninstall
```

`uninstall` verifies ownership and model digests, unloads each present target
with an empty `keep_alive: 0` request, then uses the local Ollama DELETE API to
remove exactly `harness-qwen3-coder:30b-64k` and its pinned `qwen3-coder:30b`
source. It does not remove models by deleting their storage directory. Other
model entries, the installed runtime, logs and FCC settings are preserved.
A digest mismatch refuses deletion of a different model using one of those
names. The helper lock serializes its own lifecycle commands, not direct
requests to Ollama: do not run concurrent model retagging, deletion or inference
through another client during uninstall.

If there is no saved configuration, uninstall returns `not_configured` with
`changed: false`, takes no server action and does not delete untracked models.
A corrupt or invalid saved configuration causes a refusal before server access.

If the owned server was stopped, uninstall temporarily starts it with
`OLLAMA_NOPRUNE=1` for deletion and restores the stopped state afterward. If it
was already running, it stays running; stopping it is a separate action:

```bash
bin/local-model stop
```

The saved harness model configuration is cleared only after both entries are
confirmed absent and any temporary server has been successfully stopped.
If a DELETE response is lost, a fresh inventory can confirm that the target
was removed; a transport error alone does not decide the outcome. Failed or
uncertain deletion or temporary-server cleanup retains the configuration for
inspection and a deliberate retry. A retry can skip entries already absent.

Uninstall does not unregister or rewrite the ordinary FCC endpoint. The local
model will be unavailable until explicitly installed again; this does not
authorize cloud fallback. Run `bin/local-model install` to restore the pinned
models. Reclaimed disk space can depend on data shared with other retained
models; removing the two entries does not promise a fixed number of free bytes.

The uninstall procedure is covered with isolated fixtures. **Live deletion of
the installed model weights has not been exercised.** Do not confuse the
earlier live stop/restart checks with an uninstall test.

### Troubleshooting

- **Port occupied / owned server not ready:** inspect `bin/local-model status`
  and the private server log. Do not delete ownership state or kill a guessed
  PID to bypass the check. Resolve the unrelated listener or stop the known
  owner, then retry `start` for a configured model or `serve` for a lower-level
  setup in progress.
- **Start reports missing configuration or weights:** `start` deliberately
  does not install or download. Run `bin/local-model install` when setup or
  reinstallation is intended; do not fabricate a configuration file.
- **Uninstall fails or reports a digest mismatch:** preserve its diagnostics
  and inspect the owned server and local model inventory. Do not delete the
  model directory or change recorded digests to bypass the refusal. A partial
  failure is not proof that both entries were removed; the configuration is
  cleared only after both are confirmed absent and any temporary server is
  stopped. Inspect `bin/local-model status` if cleanup could not be confirmed.
- **Native architecture or installation hash failure:** the pinned extraction
  is incomplete or changed. Preserve diagnostics and review the isolated
  installation. Do not turn off checksum or architecture checks, or replace
  its files with a global Ollama installation.
- **Download failed or interrupted:** check free disk space, DIRECT access to
  GitHub/Ollama, the elapsed-time heartbeat and the private log. Keep partial
  files and the owned server, then repeat the explicit `download` command to
  resume. A verified ready configuration skips the registry; ordinary task
  commands never repair a missing model by fetching weights.
- **Download percentage moves backwards:** Ollama can subtract in-flight bytes
  when retrying a stalled part. A lower completed-byte count for the same layer
  produces a retry explanation at the next progress heartbeat. This is reported
  transfer progress, not final integrity verification or evidence that files
  were deleted. Keep partial files; their disk size is not a completion check.
  The final pinned digest and model metadata checks still apply.
- **Source/model digest mismatch:** the registry tag or managed model changed.
  Stop and review the pin or local modification. A new upstream release needs
  source review and repeatable validation before changing the accepted digest.
- **Local proxy mismatch:** run `bin/proxy status --local-only`. Verify the
  runtime, then restart the local proxy so its startup fingerprint matches.
  Starting only the cloud proxy on port 18082 is insufficient.
- **Context budget rejected:** inspect aggregate context evidence, reduce
  tools/skills and excerpts, or start a fresh bounded task. Do not increase
  only the reported context limit or disable admission.
- **Slow first response:** the model may be loading. Inspect actual GPU
  placement and memory pressure; avoid concurrent heavy applications and
  requests. The helper does not promise a fixed tokens-per-second rate.
- **Incorrect tool call, missing file or failed probe:** preserve the run and
  inspect actual results. Verify versions and runtime allocation before a new
  bounded attempt. A transport success or process exit zero is insufficient.

For broader launcher and coordinator issues, use [Troubleshooting](TROUBLESHOOTING.md).
Update source through the normal [development and publishing workflow](DEVELOPMENT.md);
a pushed source change is not an installed runtime upgrade.

## Why not automatically choose a newer model?

The first route intentionally stays with the selected Qwen3-Coder model.
[Qwen3.6-35B-A3B Q4_K_M](https://ollama.com/library/qwen3.6:35b-a3b-q4_K_M)
is a roughly 24 GB alternative with hybrid attention and default thinking;
its [official model card](https://huggingface.co/Qwen/Qwen3.6-35B-A3B) describes
the agentic changes and their evaluation conditions.
[Qwen3.8-27B Q4_K_M](https://ollama.com/library/qwen3.8:27b-q4_K_M)
is a roughly 18 GB dense alternative. Neither newer release dates nor vendor
benchmarks establish better behavior through this harness on this Mac.

Evaluate alternatives with the same task inputs, tool policies, context limits
and independent checks before adding another reviewed route. Record memory,
latency, correct tool use and accepted outcomes. A newer model must not silently
replace the installed one. The 52 GB Q4_K_M build of
[Qwen3-Coder-Next](https://ollama.com/library/qwen3-coder-next/tags) already exceeds
the target machine's physical memory before runtime overhead and is not an
appropriate default here.
