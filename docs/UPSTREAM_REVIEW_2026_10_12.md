# Upstream review — 12 October 2026

This is a source review and a prioritized compatibility plan, not an installation
report. The inspected harness baseline is `48defc5` (Workbench attention), with
FCC pinned by `requirements-test.txt` to
`af59bc08b1f9265cee941aaa703fe6280aa69274`. No upstream package, worker instruction,
MCP catalog or frontend dependency was added by this review.

## Snapshot and scope

[GitHub Trending / Today](https://github.com/trending?since=daily) was captured at
**2026-10-12 13:52:04 America/Los_Angeles**. The official response contained nine
repositories, in this order. It did not contain a tenth entry. These are GitHub's
`stars today` values, not independently measured rolling 24-hour gains; Trending
order is not a descending sort on that metric.

1. [morluto/rea](https://github.com/morluto/rea): **+45,495**, 150,841 total stars.
2. [bilawalsidhu/gods-eye-view](https://github.com/bilawalsidhu/gods-eye-view): **+1,903**, 53,398 total stars.
3. [mksglu/context-mode](https://github.com/mksglu/context-mode): **+394**, 27,182 total stars.
4. [storytold/artcraft](https://github.com/storytold/artcraft): **+4,106**, 21,472 total stars.
5. [open-webui/open-webui](https://github.com/open-webui/open-webui): **+142**, 154,854 total stars.
6. [cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design): **+2,100**, 52,392 total stars.
7. [lyogavin/airllm](https://github.com/lyogavin/airllm): **+886**, 37,412 total stars.
8. [microsoft/BitNet](https://github.com/microsoft/BitNet): **+134**, 40,859 total stars.
9. [Alishahryar1/free-claude-code](https://github.com/Alishahryar1/free-claude-code): **+705**, 58,919 total stars.

New relative to our 11 October snapshot: `context-mode`, `open-webui`, `BitNet`
and `free-claude-code`. A new appearance in our snapshot does not mean that a
repository or feature was created today.

The raw HTML SHA-256 is
`2eeadbbe34a0f5fc0d9c846341c9d662b8162a75e99384dbf07075201c968d12`.
The retained private evidence bundle is named `github-trending-20261012` and
contains the HTML, HTTP date, parsed JSON, fixed-commit README/license/source
captures and a file-hash manifest. Two parsers counted nine repository cards.
Private evidence paths and credentials are not required to use this document.

## First priority: update FCC through a compatibility boundary

The inspected [FCC HEAD](https://github.com/Alishahryar1/free-claude-code/blob/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b/pyproject.toml) is
`4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b`.
[Comparison with our pin](https://github.com/Alishahryar1/free-claude-code/compare/af59bc08b1f9265cee941aaa703fe6280aa69274...4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b)
reports **212 commits ahead** and none behind. GitHub's compare response returned
300 file entries, its limit; that is not proof that exactly 300 files changed.
The target requires **Python `==3.14.7`**. Its manifest has 30 direct dependency
entries, including platform-conditional entries, not a full transitive count.

The current [license](https://github.com/Alishahryar1/free-claude-code/blob/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b/LICENSE) is
**AGPL-3.0-only**. The comparison contains the explicit license change in commit
`81cc4e0d`; do not carry forward an earlier license label when evaluating a new
pin. Keep upstream attribution and license treatment separate from technical
compatibility.

Useful changes in the comparison include image preservation across protocol
translations, cache usage accounting, model capability/token-limit propagation,
terminal handling of upstream HTTP 413, and preservation of parallel tool-call
identities. These are promising regression targets, not proof that our overlay
can already use the new release correctly. Native browser Code sessions are a
separate interface; they do not automatically provide our host acceptance rules.

### Concrete incompatibilities found

1. [`lib/fcc_harness_client.py`](../lib/fcc_harness_client.py) imports
   `free_claude_code.cli.claude_env.build_claude_proxy_env`. The target source tree
   has no `cli/claude_env.py` or matching package. Its
   [Claude launcher](https://github.com/Alishahryar1/free-claude-code/blob/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b/src/free_claude_code/cli/launchers/claude.py)
   instead imports `build_claude_proxy_env` from `free_claude_code.harnesses.claude`
   and uses `launch_harness`. The old launcher-level `get_settings` and
   `run_client_process` interception contract is absent. Changing only the import
   would not establish PID/lease ownership or sanitized environment behavior.
2. [`lib/fcc_vision.py`](../lib/fcc_vision.py) pins the reviewed converter SHA-256
   to `44d2b4131ba4f4d1067dbd74949c2d73ff7cb9263579a2bdbe78949b34488d34`.
   The downloaded target
   [converter](https://github.com/Alishahryar1/free-claude-code/blob/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b/src/free_claude_code/core/anthropic/conversion.py)
   hashes to
   `2359440773063f55bb2e935a132e7645e8cc82c4e26d52418a7290bac9e4236d`.
   The existing guard would reject that source. Merely replacing the expected
   hash would bypass the purpose of the review.

These findings come from source-tree comparison and deterministic hashing. This
review did not install the target or claim a failed live target run. The scan
covered 23 direct FCC import statements in harness `lib/`; a present module path
is not a successful symbol/API or behavioral compatibility test.

### Required acceptance before changing the installed pin

- Build an isolated target environment; leave the working installation intact.
  Adapt the launcher at its actual extension point while preserving two routing
  headers, removal of unrelated credentials/provider selectors, and runner-owned
  PID/process-group/lease lifetime. Exercise timeout, cancellation and stale PID
  cases as well as an ordinary successful launch.
- Replay image-bearing tool results, parallel tool calls, reasoning-only history,
  Unicode schema patterns and usage fields through the real target converter.
  Establish whether each vision workaround remains necessary; do not duplicate
  an upstream fix or discard a still-required overlay by name alone.
- Verify initial and continued requests through the same conversion path used
  for dispatch. Preserve explicit model selection, request limits and rejection
  behavior. Newly configurable fallbacks or output-saving helpers must not
  silently change the selected route, replay side effects, or rewrite evidence.
- Run the pinned fixture suite and installed-CLI catalog checks, then a small
  independently checked live task. Record actual tools, complete request bytes,
  citations and acceptance outcome; a model's self-report remains insufficient.
- Update the pin and its archive hash, installation instructions and compatibility
  records together. Drain and upgrade the proxy, launcher and coordinators using
  [the installation procedure](INSTALLATION.md), including rollback. A source
  push alone is not deployment.

## Context-mode: retain bounded evidence, avoid a second memory authority

The inspected [manifest](https://github.com/mksglu/context-mode/blob/1a1bed139906ecc048233583bb2fd29290603b7a/package.json) is version
**1.0.169**, commit `1a1bed139906ecc048233583bb2fd29290603b7a`,
requiring Node **>=22.5.0** with eight direct runtime dependencies, including
native `better-sqlite3`. Its [license](https://github.com/mksglu/context-mode/blob/1a1bed139906ecc048233583bb2fd29290603b7a/LICENSE) is
**Elastic License 2.0**, not MIT. The text includes restrictions on providing
substantial functionality as a hosted/managed service and on removing notices
or bypassing license controls.

The [server](https://github.com/mksglu/context-mode/blob/1a1bed139906ecc048233583bb2fd29290603b7a/src/server.ts) and
[README](https://github.com/mksglu/context-mode/blob/1a1bed139906ecc048233583bb2fd29290603b7a/README.md) describe 11 MCP tools, indexed
large outputs, ranked retrieval and hook-based routing. MCP-only use lacks
that automatic routing. Hook-dependent behavior is not a drop-in fit for our
workers, which deliberately disable hooks and select strict tool subsets.
The main upstream skill is 16,683 UTF-8 bytes. That source-file measurement is
not a token count or a measurement of the full injected request.

Our [evidence adapter](EVIDENCE_SEARCH.md) already implements the useful core:
immutable snapshots, bounded literal searches/pages, exact byte/line citations
and retained receipts. Its completeness semantics are intentionally distinct
from relevance-ranked retrieval. The upstream advertised 98% reduction is not
our benchmark, and smaller output does not establish a correct conclusion.

The next useful experiment is measuring admitted output bytes and independently
accepted answers on the same fixed evidence tasks. Preserve source hashes,
continuation coordinates and explicit truncation. Do not add automatic session
memory or treat retrieved previous conclusions as accepted facts. This can be
done without adding an always-loaded skill, new database or new frontend code.

## Small follow-up: measure individual converted tool schemas

[REA's MCP contracts](https://github.com/morluto/rea/blob/3ee6ff43c1696a5a5269bd4aa5de72f7e5f40627/docs/mcp-contracts.md) and
[compact schema implementation](https://github.com/morluto/rea/blob/3ee6ff43c1696a5a5269bd4aa5de72f7e5f40627/src/contracts/compactInputSchema.ts)
remain useful as a testing pattern: account for schemas at the consuming client
boundary. Inspected REA **6.4.0**, commit
`3ee6ff43c1696a5a5269bd4aa5de72f7e5f40627`, has 37 direct runtime dependencies and
requires Node `^22.19.0 || ^24.11.0 || >=26.0.0`. Its source is MIT; bundled/native
analysis providers carry separate terms.

A bounded harness improvement would report the largest actual tool schema and
its serialized byte size alongside whole-request admission, after the relevant
client/FCC conversion. Test Unicode and escaping as well as many small tools.
REA's optional 13,312-byte compact-schema cap is not a universal provider limit;
do not copy it into our rejection policy without a verified client constraint.
This is diagnostic work with no new worker tools or startup instructions.

## Diagram registry: useful when tied to source facts

The inspected MIT [diagram-design registry checker](https://github.com/cathrynlavery/diagram-design/blob/dd20721177e78feecd01b4d5a791edc664e660fa/scripts/verify-block-registry.py)
is at `dd20721177e78feecd01b4d5a791edc664e660fa`.
Its main skill is 30,725 UTF-8 bytes and the registry reference adds 6,319 bytes.
The harness already has four deterministic diagram layouts. The useful next
step is an optional bounded registry of node/edge IDs linked to supplied
architecture facts, validated against missing or duplicate references.
Geometry, visual readability and factual coverage need separate checks.
Importing the entire skill does not itself add those guarantees.

## Other entries: separate products or experiments

- **BitNet**, MIT framework at
  `0b341e582afbf9e1011f24744b554c96a3477eb5`, may support an isolated local
  classification experiment. Its
  [server wrapper](https://github.com/microsoft/BitNet/blob/0b341e582afbf9e1011f24744b554c96a3477eb5/run_inference_server.py) launches
  `llama-server` on the CPU path and defaults to a context size of 2048. This is
  a configurable wrapper default, not every model's maximum. Models need their
  own license and task-quality review. Kernel speed is not evidence of coding
  quality or tool-call reliability; no local benchmark was run here.
- **Open WebUI 0.12.0**, at
  `f8ae8a6c328946dc62cd0712961a0632574581bf`, has 106 direct frontend
  dependencies plus a Python backend. Its
  [license](https://github.com/open-webui/open-webui/blob/f8ae8a6c328946dc62cd0712961a0632574581bf/LICENSE) has a branding condition
  and specified exceptions, including deployments with at most 50 end users in
  a rolling 30-day period. It is a separate chat product, not a small Workbench
  component. No frontend import is proposed.
- **AirLLM**, Apache-2.0 framework at
  `7bb8a8600937ff15b81016f286142bcdac7ee2d2`, remains a possible local inference
  experiment. Reduced VRAM requirements do not establish acceptable latency,
  disk use, model licensing or tool-calling quality for our tasks.
- **ArtCraft**, at `d4e4ac69bbd93d237eaf5d0260bc6a5ff3a5e373`, is an independent
  media application with MIT/Apache-2.0 source terms and third-party exceptions.
  Keep it outside the coordinator until a concrete media task needs it.
- **God's Eye View**, at
  `8b8ccc9a81379e8b40d4be67610570ee5b159512`, is a geospatial visualization
  product. Source-code terms and third-party dataset/asset terms are distinct.
  No current FCC acceptance problem requires its 3D application stack.

## Delivery boundary

This document adds no runtime capability and does not enlarge initial worker
context. It is an operator reference, not a capability instruction. Proposed
experiments remain unimplemented until their own changes and acceptance evidence
are recorded. Workbench attention, its tests and deployment state are documented
separately in [WORKBENCH_ATTENTION.md](WORKBENCH_ATTENTION.md) and
[VALIDATION.md](VALIDATION.md).
