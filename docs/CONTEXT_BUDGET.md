# Context budget and integration audit

For the separate measurement of admitted evidence responses, see
[receipt-derived output efficiency](EVIDENCE_EFFICIENCY.md). It measures payload
bytes, not whole-request token usage or this admission policy.

Evidence paths under `.runs/`, `.state/` and `../../output/` refer to private
local validation archives and are not included in this repository. They record
historical checks, not results automatically reproduced by cloning the source.
See [repository setup and testing](REPOSITORY.md) for reproducible checks.

For executable CLI recipes, MCP payloads, minimal tool/skill selections and
host-side size inspection, see [task recipes](TASK_RECIPES.md). The
[portable evaluation prompts](examples/delivery-evaluation/README.md) provide
small repeatable tasks without loading this audit into worker context.

Audit date: 2026-10-02; capability-scoping update: 2026-10-03 UTC (October 2 locally). Target: the installed Claude Code 2.1.267 runner and FCC 5.15.2, not a generic Claude subscription. Worker-context reductions below are implemented. The October 5 admission update added conservative model-aware request checks. Merged PR #4 added optional pinned tokenizer diagnostics and an offline preview, deployed on October 6 and described below.

The subsequent [native Grok review and critical assessment](CONTEXT_REVIEW.md)
corroborate the implementation and measurements, correct the review's initial
interpretation errors, and separate static validation from proposed task-quality
evaluation.

The [October 12 FCC 6.16.0 upgrade](FCC_UPGRADE_2026_10.md) preserves these
admission limits. FCC now transports nested tool-result images natively; the
harness retains only neutral text repair for empty assistant boundaries. The
preview uses the same OpenRouter structured-reasoning flag as the provider.
These are host-side changes and add no instructions or tools to worker context.

## Applied complete-request admission (October 5, 2026)

`lib/context_budget.py` and the isolated proxy now enforce a budget before **every**
upstream inference request, including later tool results and retained history.
This code runs in the proxy; it adds no instruction file or tool schema to worker
prompts. The existing small tool profiles and capability-scoped instructions
remain the first way to reduce the initial request.

The gate reads the fresh reviewed model selection's `context_limits`. Capacity
is the lower of the model and `top_provider.context_length` advertisements when
both are available. An invalid or missing model context fails closed. A missing
provider completion limit remains explicitly unknown; it is not replaced with
an invented output limit. These fields come from the public
[OpenRouter catalog schema](https://openrouter.ai/docs/api/api-reference/models/get-models).
They describe advertisements, not an independently identified runtime endpoint.

The gate measures the **whole Claude request**, including system text, tools,
task/skills, message history, retained results, reasoning fields and other JSON
fields. For inference it also runs the installed FCC OpenRouter conversion
locally without provider IO: the fingerprint-checked native image conversion,
synthetic assistant boundaries, tool-name encoding and structured reasoning
replay are included. Admission uses the larger estimate of the incoming and
converted bodies. Saved per-provider reasoning settings and the upstream chat
template are not reproduced exactly; they are covered by an explicit uncertainty
reserve. A conversion failure blocks dispatch with a fixed message, never its
possibly sensitive exception contents.

Policy version 1 deliberately favors spare capacity:

- One UTF-8 byte of complete compact JSON text counts as one estimated token unit.
  This is conservative for ordinary text/code, **not an exact tokenizer count or
  a universal upper-bound proof**. Non-ASCII text is measured in UTF-8 bytes.
- Inline still PNG, JPEG and WebP images receive a separate reservation of
  `4096 + 4 * ceil(width / 16) * ceil(height / 16)` units per image. This is an
  intentionally generous policy heuristic, not the model's visual tokenizer.
  Base64 bytes are excluded from text estimation. Remote images, GIF and detected
  animated PNG/WebP fail with actionable guidance; dimensions over 16 megapixels
  or a 16,384-pixel edge are rejected. No remote image is fetched or decompressed.
- Requested output is reserved unchanged and checked against the advertised
  completion maximum. Reviewed FCC 6.16.0 turns absent/null/zero `max_tokens`
  into **81,920**, so those cases reserve 81,920 rather than zero. The tested
  Claude CLI normally sends 32,000. Token-count-only requests reserve zero output
  and use incoming-body estimation; their answer is not promoted to a verified
  tokenizer for the selected OpenRouter route.
- An uncertainty reserve of `max(4096, ceil(context_length * 0.15))` covers
  provider encoding, framing and estimation uncertainty. Initial input is also
  limited to half the advertised window, leaving room for execution. Requests
  containing assistant history use the remaining capacity after output and
  uncertainty reserves. After compaction removes assistant history, the stricter
  initial limit applies again. These percentages are local policy, not a
  guarantee about provider behavior.

For the October 5 North advertisement (256,000 context / 64,000 completion),
a 32,000 output request allows an initial estimate up to **128,000** and a
continued estimate up to **185,600**. Small scoped runs fit comfortably; a
large retained result can block a later request even if launch was admitted.
The 24 MiB HTTP body cap and static instruction/task file caps remain independent
resource limits and must not be described as token budgets.

Rejection returns HTTP 400 with `error.context_budget`: stage, component byte
counts, image reservation, context/output limits, estimated allowance and excess.
For a continued conversation that approaches the limit, the proxy now tries to
finish from retained evidence when the conservative headroom reaches 8% of the
advertised context window, bounded between 8,192 and 32,768 input units. It
reduces the response cap to at most 4,096, adds a fixed stop-and-report
instruction, removes every task tool, and forces only the run's existing
`mcp__reporting__report_result` tool. If a report has already been recorded, the
proxy instead removes all tools and permits a brief final response of at most
256 tokens. When a request is already over budget, it tries the same constrained
finalization once; if that still does not fit, it returns the original hard
rejection. `context_pressure_mode` in the private health record distinguishes
`report_only` and `final_response_only` interventions.

This does not truncate messages, discard evidence, change models, replay task
tools, or claim task acceptance. Initial oversized requests, runs without the
reporting tool, and conversations that already exhausted the bounded report
correction attempts still fail closed. Inspect the saved partial effects and
start a narrower handoff when recovery cannot fit. The pressure threshold is a
byte-like policy estimate, not a token guarantee.
Aggregate numeric metrics and the estimator name are saved to private
`.state/models/health.jsonl` for admitted and rejected requests, with no prompt,
image, tool arguments or credential contents. `/_harness/status` advertises
`context_admission_policy: 1`; finish active runs before restarting an older proxy.

The policy has focused offline regressions for initial/continued overflow, output
limits (including FCC's implicit default), Unicode, nested tool-result images,
converted-body expansion, real installed FCC conversion, route isolation and
content-free errors/audits. The metrics remain estimates; passing the gate is
neither a provider availability claim nor independent task acceptance. The
request-file preview below adds real model-tokenizer text measurements; a complete
launcher-generated preview and exact hosted-provider accounting remain future work.

## Pinned tokenizer diagnostics and offline preview

The primary installation was updated to merged PR #4 on 2026-10-06. Its optional
backend and both reviewed assets were installed, and six health events for one
bounded North read reported `tokenizer_status: ready`. These were dispatch and
response records for three requests, not six independent tasks. See the
[deployment evidence](VALIDATION.md#2026-10-06-working-installation-and-mcp-reconnection)
and [step-by-step measurement example](examples/post-upgrade/README.md).

`lib/token_accounting.py` measures the complete canonical, image-redacted JSON
strings already used by admission: incoming Anthropic request and, when present,
the installed FCC OpenRouter projection. It uses `tokenizers==0.22.2` and official
North/Nemotron tokenizer JSON pinned by immutable revision, exact byte length and
SHA-256. The live catalog's Hugging Face model identity must match the reviewed
mapping. A route/model echo alone does not identify the actual serving checkpoint.

The optional diagnostics expose `tokenizer_status`, backend, source revision,
asset fingerprint, incoming/converted JSON token counts and
`tokenizer_exact_request: false`. JSON punctuation, tool schemas and history are
included; provider chat templates, hidden settings and visual encoding are not
reproduced. These are actual tokenizer counts of the measured strings, **not
exact provider input, usage or billing**. The admission estimate, initial-window
cap, output and image/uncertainty reserves are unchanged. A smaller tokenizer
number never authorizes a request rejected by the conservative gate.

Only `bin/tokenizers fetch north|nemotron` downloads assets, after explicit setup
of the optional backend; see [installation](INSTALLATION.md#optional-offline-model-tokenizers).
Request-time diagnostics and `status` have no downloader path. Missing/wrong
backend, missing/changed asset, mismatched catalog identity, unsupported route,
input limit or timeout produces a named fallback, not a guessed count. Each
serialization is bounded to 256 KiB and assets to 32 MiB. Each measurement checks
the bytes actually read, runs encoding in a disposable process with a three-second
timeout and retains neither prompt nor tokenizer objects. The proxy performs
admission outside its event loop. Health logs retain only reviewed scalar metrics;
request text, images, arguments and credentials are never diagnostic log fields.

For a saved Anthropic request JSON, run this **offline** preview using explicit
capacity assumptions (the numbers below are illustrative, not fresh metadata):

```bash
FCC_PYTHON="$PWD/.venv/bin/python" bin/context-count \
  --model north --context-length 256000 --max-completion-tokens 64000 \
  --request /absolute/path/to/private-request.json
```

The preview applies the installed FCC conversion and the same admission policy.
`--request -` reads stdin; `--anthropic-only` omits FCC conversion and reports the
narrower measurement. Output contains numeric diagnostics and fixed errors, not
the supplied task. It never performs inference, queries a model catalog, downloads
an asset or changes the request to make it fit. It always returns
`inference_allowed: false` and labels capacity as caller-supplied. Exit 0 means
admitted **under those assumptions**, while exit 2 means rejected/invalid.
This previews an existing full request; it does not synthesize the installed
Claude CLI's complete startup request from a task file.

A coordinator `handoff_from` additionally bounds injected prior observations to
12 KiB and avoids copying the full previous conversation. Hashes bind provenance,
not truth; reports remain untrusted and the new stage must independently verify
material claims. Candidate transport adds a separate `candidate_id` field;
text handoff alone cannot deliver code changes. In merged PR #4, the five-tool
parent metadata grew from 3,540 to 3,756 bytes overall (+216); the last candidate
addition contributed 69 bytes over the intermediate 3,687-byte catalog.
`CLAUDE.md` stayed at 3,020 bytes. These sizes are UTF-8 bytes, not token counts.
Workflow manifests load through the host CLI on demand. None of these features
adds worker MCP catalogs or shared startup instructions; keep the long operator
manuals out of task prompts.

## Applied capability-scoped instructions

The runner now loads the **3,020-byte shared `CLAUDE.md`** plus only the trusted
workflow sections needed by the selected tools. The previous compact contract
was 7,681 bytes. This is conditional instruction loading, not removal of required
workflow guidance: the six extracted capability bodies are unchanged, and scope,
secrets, missing-input handling, evidence and completion remain in the shared core.
Optional skills remain separate user context; no skill is required to obtain
these mandatory rules.

`lib/worker_instructions.py` maps native tools to workspace instructions and each
known MCP server to its reviewed section in `instructions/`. Exact tool selection
is validated by the runner first. Browser continuation also selects browser
ownership rules. **`full` with Bash retains every section**, including when all
task MCP tools are omitted, because shell access can cross capability boundaries.
Workspace Bash retains its existing prohibition on desktop/browser UI control.

The later optional `reverse` profile is separate from this measured `full`
catalog. REA instructions and tools load only when selected; see its
[context controls and examples](REVERSE_ENGINEERING.md#example-calls-and-context-control).

Default assembled static-contract sizes, before dynamic instructions and CLI
framing, are: workspace **3,722 bytes**, research **3,352**, browser **4,240**,
desktop/observe **4,877**, artifacts **3,329**, services/services-write **3,332**,
and full **7,752**. Full narrowed to `Read` and `browser_status` needs **4,942**.
The shared-file reduction alone must not be presented as the complete request
reduction: required sections are still transmitted.

Seven paired installed-CLI cases (14 inert local launches) measured these complete
first-request changes against the previous 7,681-byte contract:

- Workspace: **25,755 → 21,736 bytes**, 15.60% smaller.
- Research: **13,003 → 8,609 bytes**, 33.79% smaller.
- Desktop: **50,861 → 48,013 bytes**, 5.60% smaller.
- Browser: **19,794 → 16,302 bytes**, 17.64% smaller.
- Services: **21,234 → 16,820 bytes**, 20.79% smaller.
- Full: **91,583 → 91,664 bytes**, 81 bytes larger (0.09%).
- Full narrowed to `Read` and `browser_status`: **12,824 → 10,046 bytes**,
  21.66% smaller.

Tools, task messages, requested output reserve (32,000) and all other request
fields except system text and per-session metadata were identical within each
pair. Dynamic run instructions were identical after normalizing the fixture
workdir. Full deliberately retains its guards; its small increase is the shared
loading explanation and section formatting. The six-byte difference from the
previous compression experiment's baseline requests is fixture-path length.
These are transport bytes, not token counts or a live quality benchmark.

Each run privately saves the exact harness append prompt as `system-prompt.md`.
`command.json`, `status.json` and emitted run metadata record selected sections, source byte
counts and hashes, and assembled prompt size/hash. Required source files are
loaded before model/proxy work or worker launch. Missing, empty, malformed,
oversized, nonregular or symlinked required files stop the run; unused sections
are not read. Directory descriptors are pinned during reads to prevent a parent
symlink swap. The aggregate 64 KiB static-instruction cap is a file resource
bound, not model-aware context admission or an OS sandbox.

All **331 tests passed**, including 11 instruction-loader tests and three new
runner integration tests. Independent review found no remaining material
instruction loss or selection defect after the implementation fixes. Source
snapshots, exact captures, measurements, the review and test log are preserved
under `../../output/claude-harness-context-scoping/`; see the verified
comparison.json (local evidence: `../../output/claude-harness-context-scoping/comparison.json`).
No real provider inference or application action was performed by this validation.

## Applied worker-contract compression

On 2026-10-02 at 23:25 UTC, `CLAUDE.md` was reduced from **20,728 to 7,681 UTF-8 bytes**: **13,047 bytes removed from every initial contract injection (62.94%)**. Harness operation and maintenance guidance moved to [MAINTENANCE.md](MAINTENANCE.md), with a conditional pointer for actual harness work. Ordinary workers do not load that guide. Repeated capability catalogs, launch examples, implementation history and report-schema prose were removed or consolidated; the runner still injects exact tools, model, scope and automated reporting rules.

An independent semantic review found no essential instruction loss or authorization expansion when the compact contract is read with the unchanged runner prompt and schemas. The retained rules cover task scope, secrets, permission boundaries, native/browser ownership and observation, uncertain actions, process lifecycle, artifact validation and truthful reporting. The two transferred maintenance sections retain their requirements; a dangling profile-list reference was corrected.

Four paired installed-CLI scenarios (eight local fixture launches) checked the actual request before and after compression. Tool definitions and task messages were identical, and each request retained the report correction limit, single-report tool, model pin and non-sandbox notice. Complete request sizes changed as follows:

- Workspace: **39,015 → 25,761 bytes** (33.97% smaller).
- Research: **26,263 → 13,009 bytes** (50.47% smaller).
- Full: **104,843 → 91,589 bytes** (12.64% smaller).
- Narrow full subset: **26,084 → 12,830 bytes** (50.81% smaller).

Each pair saved 13,254 wire bytes; JSON escaping makes that differ from the raw Markdown saving. These tests use an inert local provider and perform no task actions. They establish prompt/catalog consistency and size savings, not identical live model behavior. Evidence, preserved before/after files and the independent checklist are in `../../output/claude-harness-prompt-compression/`; exact comparison is in comparison.json (local evidence: `../../output/claude-harness-prompt-compression/comparison.json`).

This section records the first compression stage; the capability-scoped section above supersedes its current sizes. The original audit measurements below and the earlier dashboard remain the **pre-compression baseline**. Their saved evidence is unchanged; the 10-byte difference between earlier and paired baseline requests comes from the new fixture directory length. At that historical stage, model-aware admission was still proposed; the October 5 section above describes its implementation.

## Decision

Keep the existing small task profiles. Select the smallest sufficient exact tool subset and at most one relevant workflow by default. Prefer existing native tools and explicit local CLI commands before adding an MCP server. Do not enable a large plugin bundle, memory observer, or second agent orchestrator globally.

Installation, activation, first-request context, and cumulative inference input are different costs:

- A local executable sitting on disk adds no model context by itself. Instructions, command arguments and command output do add context when used.
- An unselected harness skill adds no body text to a run. A selected skill is fully inserted by `lib/skills.py`; this custom loader has no lazy section loading.
- A server absent from the strict run configuration contributes no MCP catalog through this runner. A configured server can initialize even when its tools are denied. The current runner removes unused MCP servers from each run configuration before launch.
- Tool definitions, instructions, previous messages and retained results contribute again to subsequent model requests. A prompt-cache hit may reduce provider work or billing; it does not create a larger context window. FCC cache behavior and provider quota accounting are not verified here.
- Parallel workers have separate windows but share upstream request/token quotas. Copying a large brief to many workers multiplies aggregate traffic. Delegate a bounded question, necessary files and a compact result contract.

For a retained fixed prefix of `B` bytes over `N` requests, its cumulative wire contribution is approximately `N*B`, plus request framing and changing history. If each turn adds `G` retained bytes, that history adds roughly `G*N*(N-1)/2` before compaction. These are illustrative transport formulas, not token accounting; they explain why bounded results and short handoffs matter as much as startup size.

## What is measured

Evidence is preserved in `../../output/claude-harness-context-audit/`. Exact UTF-8 byte counts are not tokenizer counts, paid usage or latency measurements. Static normalized MCP JSON is also not identical to the installed CLI's rewritten wire schema.

Baseline static measurements, including the automated reporting tool but excluding native tool schemas, are:

- `workspace`: 1,055 bytes of MCP schemas, plus the selected native schemas.
- `research`: 2,261 bytes; `artifacts`: 3,829 bytes; `browser`: 8,624 bytes.
- `services`: 10,112 bytes; `services-write`: 14,532 bytes.
- `observe`: 23,643 bytes; `desktop`: 44,862 bytes.
- `full`: 65,468 bytes, plus six native schemas. Its task MCP schemas are 68% Peekaboo by bytes.

Before compression, the explicitly injected `CLAUDE.md` added 20,728 bytes to every profile before the dynamic run instructions. Its orchestration and maintenance sections alone accounted for 7,147 bytes. The applied split above moves those sections out of ordinary worker context while retaining applicable boundaries and reporting requirements.

Selecting one skill at that baseline adds 2,582–3,669 bytes including its wrapper. Selecting all five adds 14,965 bytes, with another 14 bytes for the automated task marker. `full` schemas, the original `CLAUDE.md`, and all five skills therefore summed to 101,161 known component bytes before native schemas, CLI framing, dynamic instructions, task, history or observations. With the first compact contract the corresponding sum was 88,114 bytes; with all scoped sections at that stage it is 88,185 bytes. These are component sums, not exact request measurements.

See `catalog-footprint.md`, `catalog-footprint.json`, `prompt-sections.json` and the separate `cli-wire/` experiment for provenance, individual tools and reproduction commands. Each measurement has its own scope; do not substitute a source-catalog total for a wire-request total.

### Complete first-request loopback measurements

The 30-case run `cli-wire/run-20261002T222556Z/results.json` uses the installed Claude binary, the relevant FCC launcher environment defaults, inert MCP servers replaying current schemas, the actual contract and copied run instructions, and a fixed 64-byte task. It records Claude-to-provider request bodies before FCC conversion. No task tool was executed. Complete body sizes for representative launches are:

- Research: **26,253 bytes**; browser: **33,044**; services: **34,484**.
- Workspace: **39,005 bytes**, or **41,961** with `repository-work`.
- Desktop: **64,111 bytes**.
- Full: **104,833 bytes**, or **120,096** with all five skills.
- Full narrowed to `Read`, `browser_status` and mandatory reporting: **26,074 bytes**, about 75% smaller than full, with correspondingly fewer capabilities.
- Adding `Write` to that narrow selection: **31,455 bytes**. It also switches from bare to standard mode, so the difference is not just the Write schema.

All standard-mode cases attempted `GET /v1/models?limit=1000`; the synthetic endpoint returned 404. Bare cases made no discovery request. Each case then sent one inference request with `max_tokens: 32000`. This is a measured discovery-unavailable baseline, not proof of the exact output budget when a real gateway advertises model metadata. Fixture usage counters are placeholders, not token measurements. Gateway discovery and subsequent FCC transformations must be included before extrapolating to a production token budget.

Two additional positive discovery controls in `cli-wire/run-20261002T222818Z/` replayed a reduced, source-faithful FCC model catalog with HTTP 200 for workspace and full. Both still requested 32,000 output tokens, and tool/message sizes were unchanged. Their total bodies were 20 bytes larger because a longer fixture workdir appeared twice in the instructions. Installed FCC discovery exposes IDs/names/thinking support, but discards the OpenRouter context and completion limits. This confirms behavior with the tested discovery shape; it is still a synthetic local-provider observation, not a live upstream capacity test.

## Loading behavior that matters here

The installed CLI loopback experiment confirms that exact MCP denials remove the omitted schemas from the first request in the tested configuration. An `--allowedTools` list alone did not remove them. The runner's `--only-tools` therefore saves context through the explicit denials it generates. Native tools are independently selected with `--tools`. Both configured fake servers still initialized; removal of schemas is not removal of processes or every possible initialization cost.

In the synthetic comparison, three MCP schemas occupied 739 wire bytes; selecting one and explicitly denying two reduced that to 250 bytes. Bare mode omitted server initialization instructions. Standard mode retained both selected and unused fake server instructions. Current real harness servers publish no such instructions, so this particular residual cost is presently zero.

Current official [MCP documentation](https://code.claude.com/docs/en/mcp#scale-with-mcp-tool-search) describes deferred tool discovery and its proxy fallback. A custom `ANTHROPIC_BASE_URL` normally causes upfront loading; forcing tool search requires support for `tool_reference`. The current harness's explicit native catalog does not expose `ToolSearch`, and the loopback experiment did not defer schemas even when the environment flag was forced. Do not treat that flag as a verified FCC optimization.

Native Claude skills normally publish a discovery listing and load a body on invocation, as described in the [skills documentation](https://code.claude.com/docs/en/skills). Our explicit skill loader behaves differently: it inserts the selected bodies immediately. Global native plugin/skill loading and hooks are deliberately isolated by the launcher.

## A useful launch budget

The desired invariant is:

`input tokens + requested output reserve + uncertainty margin <= effective context capacity`

Input includes system instructions, selected tool schemas, task, selected skills, history, retained tool results, model messages and images. Count after every relevant transformation, not just the task file. Image transport bytes are not visual tokens; base64-as-text estimates are unsuitable.

Use two gates:

1. **Launch preview:** show component bytes and a clearly labeled estimate before starting the worker. Include the selected profile/tools/skills, inherited-history size, model-catalog timestamp, advertised capacity and configured output reserve. A heuristic estimate may warn but cannot prove fit.
2. **Per-request admission:** at the proxy, inspect the complete current request before upstream dispatch, including later tool results. Enforce model-specific output bounds and budget against a supported tokenizer/provider counter. When the counter or routed capacity is unknown, expose that limitation and use an explicitly conservative policy. Do not label an estimate an exact guarantee.

A smaller output reserve should be an explicit, tested model/task configuration. The observed CLI request asks for 32,000 output tokens; reserving that much for a short structured report can reduce usable input unnecessarily. The FCC fallback cap is a separate conditional behavior and is not evidence that this run requested that cap. Verify the value after launcher sanitization and FCC translation.

At the time of the original audit, the implementation checked free pricing and capabilities but did not enforce this combined context invariant. The October 5 implementation above now enforces a conservative estimated budget. The 1,000,000-byte task/skill/history limit and the proxy's 24 MiB body limit are transport safeguards, not context admission. Historical handoff JSON alone may approach 192 KiB; its source task may approach 128 KiB. Do not use these maxima as recommended prompt sizes.

Start policy experiments with an explicit headroom allocation rather than a universal percentage advertised as safe. For example, North's saved advertisement is 256,000 context tokens. With 8,192 output tokens and 25,600 tokens of execution headroom, the nominal initial-input allowance is 222,208; with the observed 32,000 output request it is 198,400. Neither calculation proves upstream fit: correct counting, actual endpoint capacity and later per-request admission remain necessary. These were illustrative policy choices, not provider guarantees. The implemented October 5 policy above uses different explicit reserves.

Keep a separate concurrency and rate-limit budget. A request can fit the window and still fail with 429. Schedule shared free-provider calls conservatively, honor observed retry guidance, and distinguish provider exhaustion from a failed task or a model-quality result.

## Prevent growth after launch

- The FCC launcher sets `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS=4096` after
  environment sanitization, replacing inherited values. Installed Claude 2.1.267
  can return a bounded prefix instead of a complete file, or a size error.
  Request explicit `offset`/`limit` ranges and inspect only what was returned;
  a prefix does not prove that the rest of the file lacks a condition. This is
  the CLI's per-read token calculation, not an exact provider measurement,
  universal byte ceiling, or aggregate conversation budget. It does not cap
  Grep, Bash, images, or other MCP results. Complete-request admission still
  checks accumulated history and remains unchanged.
- Read exact files and bounded line ranges; search first when the target is unknown. Return filenames/counts before full content where practical.
- Keep full logs and artifacts on disk. Return a bounded diagnostic summary, exit status and evidence paths; retain a way to inspect omitted failure detail.
- For public web/document extraction, request only the necessary `max_chars`. Current tools default to 12,000 characters and permit 24,000; neither is a token count.
- Prefer Accessibility text for an accessible native target. Use a scoped screenshot when pixels are necessary, and retain the observation needed for safe action verification. Never save tokens by acting on stale state or removing receipts.
- Carry a compact handoff with verified facts, unresolved questions, exact targets and evidence references. `--context-from` starts a new session and does not resume the complete conversation; its report remains a self-report.
- Preserve mandatory report publication, model pinning, permission boundaries, task ownership and post-action observation. These are not optional overhead.

## Integration sequence

**First: small explicit CLI experiments.** `ast-grep` can answer structural code questions without an extra tool catalog. RTK can shorten selected shell output, with raw logs and exit status preserved. Neither needs a global rewrite hook for a pilot. Use existing `rg`, native file tools and scoped commands as the baseline.

**Conditional repository packing.** Repomix is useful for a deliberately bounded handoff. Packing a whole repository before knowing the question can increase context dramatically. Require a manifest, whitelist, exclusions and a comparison against targeted reads; do not automatically prepend the pack to every task.

**One measured MCP addition at a time.** Serena is a candidate for recurring symbol/reference navigation; Context7 for version-specific library documentation. Measure their actual activated schemas, instructions and returned excerpts before enabling a task-specific bundle. Their present cost in this harness is unmeasured, not zero. Service accounts/quotas remain separate from free model inference.

**One browser test backend when needed.** Playwright CLI is a candidate for isolated web fixtures. Compare with the existing Chrome bridge before adding Playwright MCP or agent-browser. CLI syntax and returned page snapshots still cost context; CLI packaging alone does not guarantee smaller total input. Keep Peekaboo for native macOS work.

**Selective workflow adaptation.** Superpowers, Anthropic skills, ECC and gstack contain workflows worth reviewing individually. Import only a specific useful procedure after fitting it to our loader and permissions. OpenSpec or Spec Kit can organize durable specifications outside the worker context; pick one if a project needs that workflow and pass only the current task's files.

**Defer overlapping infrastructure.** Do not add claude-mem, Ruflo/Claude Flow, GSD's full orchestrator, or Claude Code Router to the default harness. Memory observers, nested orchestration, hooks and a second gateway need separate lifecycle, quota, routing and context evaluation. An archived predecessor is not an installation target. Codegraph and Graphify should compete with the simpler search baseline on an actual navigation workload before adding indexes/daemons. ccusage and statusline are observational aids, not context guards or authoritative free-provider billing.

**Reference material stays outside the startup prompt.** `learn-claude-code` is an implementation-learning resource; `claude-plugins-official` is a discovery catalog. Read a relevant example or plugin contract when needed instead of loading either collection into every worker.

GitHub popularity is a discovery signal. It is not proof of FCC compatibility, net token savings, safe lifecycle behavior, or task acceptance. The earlier ecosystem inventory remains a source catalog; this audit narrows its rollout priority.

## Evidence and rollout order

At the time of the October 2 audit, the recommended order was to implement and verify context accounting before benchmarking a candidate against the existing task bundle. The October 5 update above implements that admission guard. Candidate comparisons still need task correctness, actual request bytes, defensible estimates/usage, tool calls, elapsed time and failure recovery on the same fixtures, with exact versions and evidence retained.

The separate Grok acceptance review found a terminal-event chronology issue in `lib/smoke_acceptance.py`. It was unresolved during this historical audit; the subsequent coordinator implementation fixed it with negative ordering coverage, as recorded in [validation](VALIDATION.md). The earlier audit itself did not rerun or invalidate already observed named runs.

## Native Grok review and critical comparison

The task was delivered to native **Grok Infra - no Cursor** at 22:18 UTC. Grok published a completed review at 22:25 UTC in `../../output/grok-supervisor/claude-harness-context-review/`. Its own guarded static measurements agree on the 20,728-byte contract and 14,965-byte five-skill injection. It read our wire measurements rather than independently rerunning that experiment. This is a useful second assessment, not another independent model benchmark.

We agree with Grok on narrow profiles, explicit schema denials, eager custom skills, uncertainty of token estimates, and the need to prove FCC support before relying on ToolSearch. We identified three claims requiring correction in the first version:

- Grok described RTK as an LLM routing proxy that might introduce paid providers. The reviewed [RTK repository](https://github.com/rtk-ai/rtk) describes a local command/output reducer. Its relevant risks are omitted diagnostic detail and integration fidelity. It is distinct from Claude Code Router; keep an explicit-command pilot on the shortlist.
- The skill limit is eight selected names and 64 KiB of aggregate raw files, not eight times 64 KiB. Selected-body wrappers are additional.
- Static normalized catalog bytes are not a universal lower bound for wire schemas: CLI filtering and rewriting can shrink them. Compare the actual complete request with the actual complete request, and retain static counts for catalog attribution only.

These precision corrections were accepted in Grok's updated review at 22:27 UTC. That revision also removes unsupported claims that Superpowers/ECC necessarily exceed the skill cap: README length is not the size of a selected skill pack. Actual candidate packs remain unmeasured.

The completed Grok supervisor assessment (local evidence: `../../output/grok-supervisor/claude-harness-context-review/supervisor-assessment.json`) accepts the corrected measurements and conditional recommendations. It separately corroborates 19 source fingerprints and static accounting, and records its review of our final 30-case baseline plus two discovery controls. It does not claim an independent rerun of the CLI experiment or live upstream/token-limit verification. The original Grok measurement script was not retained; its command provenance remains explicitly incomplete, with independent static corroboration kept separate.

The October 2 audit ranked model-aware admission higher than Grok's optional category because preventing overflow before work was the user's explicit objective. A smaller first request alone could not establish that guarantee. The guard was a recommendation at that point; the October 5 implementation and its estimation limits are documented in [applied complete-request admission](#applied-complete-request-admission-october-5-2026) above.

Browser CLI suggestions need the existing ownership and lock rules. Do not run UI-affecting browser operations through `workspace` Bash to save a tool schema. A dedicated isolated headless-test profile is a future design, not a currently authorized bypass.

## Audit verification

The final evidence comprises 30 baseline CLI cases and two positive model-discovery controls. All 32 processes exited successfully and made no task tool calls. The root review independently checked the saved request lengths and SHA-256 fingerprints, and checked the ten displayed dashboard measurements against their final source captures. The English documentation is linked from the project README. `../../output/claude-harness-context-audit/validation.json` records the checks and limitations.

The original interactive dashboard passed an esbuild TSX syntax transformation; no runtime rendering or TypeScript typecheck is claimed. That audit left runtime source and installed integrations unchanged and did not rerun the harness suite. The subsequent capability-scoping implementation and its 331-test run are recorded above; the dashboard remains a historical baseline.
