# Daily and weekly upstream review — 24 October 2026

## Scope and evidence

The official [daily](https://github.com/trending?since=daily) and
[weekly](https://github.com/trending?since=weekly) GitHub Trending feeds were
captured at **18:54 PDT on 24 October 2026** (01:54 UTC on 25 October).
The daily feed returned ten cards; the weekly feed returned fifteen.
[Snapshot metadata and counts](assets/trending-2026-10-24.json) retain the exact
capture times and SHA-256 hashes of the source HTML. The raw capture and pinned
reference files remain in the local research evidence bundle.

These are GitHub's selected daily/weekly windows, not an independently computed
calendar-day or seven-day census. Preserve feed order: it is visibly different
from sorting by stars gained. Stars are discovery signals, not proof of quality.
Source review concentrated on Cloudflare's reporting, OpenCode's context
management, OpenShell isolation, Hallmark UI contracts, Orca fleet operations
and ai-memory context tiers. Other rows below are fit decisions from their
published purpose, not claims of a complete code audit.

## Daily: all ten returned cards

| Feed order | Repository | Stars in window | Total stars | Fit for this harness |
| --- | --- | ---: | ---: | --- |
| 1 | [cloudflare/security-audit-skill](https://github.com/cloudflare/security-audit-skill) | 2,264 | 44,660 | Adopt compact field/rule diagnostics in the existing report validator. |
| 2 | [NVIDIA/OpenShell](https://github.com/NVIDIA/OpenShell) | 896 | 19,495 | Useful isolation reference; adding another runtime is not justified by this change. |
| 3 | [aws/agent-toolkit-for-aws](https://github.com/aws/agent-toolkit-for-aws) | 13 | 3,143 | Task-specific AWS tools; no AWS adapter requirement established for this iteration. |
| 4 | [Nutlope/hallmark](https://github.com/Nutlope/hallmark) | 455 | 32,196 | Useful design-contract and before/after UI reference; defer a separate design integration. |
| 5 | [luongnv89/claude-howto](https://github.com/luongnv89/claude-howto) | 392 | 44,588 | Example-driven documentation reference; do not inject a broad tutorial into worker context. |
| 6 | [pbakaus/impeccable](https://github.com/pbakaus/impeccable) | 619 | 86,453 | Design-quality reference; choose individual guidance only for a concrete UI task. |
| 7 | [pollen-robotics/microduck](https://github.com/pollen-robotics/microduck) | 319 | 11,020 | Robotics project; outside the code-maintenance need. |
| 8 | [google-gemini/gemini-cli](https://github.com/google-gemini/gemini-cli) | 44 | 108,079 | Provider and CLI reference; existing backend routing already covers orchestration. |
| 9 | [jbiaojerry/ebook-treasure-chest](https://github.com/jbiaojerry/ebook-treasure-chest) | 227 | 22,644 | Book-link collection; no demonstrated harness capability gap. |
| 10 | [makecindy/cindy](https://github.com/makecindy/cindy) | 477 | 4,123 | Another agent application; no focused replacement justified by the feed description. |

## Weekly: first ten cards

| Feed order | Repository | Stars in window | Total stars | Fit for this harness |
| --- | --- | ---: | ---: | --- |
| 1 | [cloudflare/security-audit-skill](https://github.com/cloudflare/security-audit-skill) | 12,680 | 44,660 | Adopt compact field/rule diagnostics in the existing report validator. |
| 2 | [morluto/rea](https://github.com/morluto/rea) | 78,562 | 378,968 | Existing optional REA profiles cover this integration; no duplicate installation. |
| 3 | [anthropics/claude-plugins-official](https://github.com/anthropics/claude-plugins-official) | 3,232 | 44,366 | Inspect and pin a plugin when needed; do not enable the entire catalog. |
| 4 | [ruvnet/ruflo](https://github.com/ruvnet/ruflo) | 3,241 | 79,058 | Orchestration and memory overlap with the existing coordinator. |
| 5 | [stablyai/orca](https://github.com/stablyai/orca) | 9,828 | 104,991 | Useful fleet-status reference; avoid a second orchestration and notification stack. |
| 6 | [anomalyco/opencode](https://github.com/anomalyco/opencode) | 6,857 | 221,102 | Adopt explicit input sizing before dispatch; keep complete evidence rather than silent truncation. |
| 7 | [cursor/plugins](https://github.com/cursor/plugins) | 1,729 | 13,917 | Plugin reference; no blanket catalog load or implicit tools. |
| 8 | [android/skills](https://github.com/android/skills) | 1,317 | 9,602 | Potential Android task guidance; existing ARTEMIS/scrcpy remain the runtime integration. |
| 9 | [anthropics/knowledge-work-plugins](https://github.com/anthropics/knowledge-work-plugins) | 2,631 | 32,646 | Select only when a knowledge-work task needs the capability. |
| 10 | [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) | 5,633 | 71,509 | Video generation; outside the current reliability work. |

The weekly feed returned five further cards:

- **11. [Comfy-Org/ComfyUI](https://github.com/Comfy-Org/ComfyUI)** — +4,648 this week, 142,644 total. Image-generation workloads; no default dependency needed.
- **12. [akitaonrails/ai-memory](https://github.com/akitaonrails/ai-memory)** — +3,541 this week, 13,285 total. Useful tiered-context reference; avoid another persistent memory service.
- **13. [Graphify-Labs/graphify](https://github.com/Graphify-Labs/graphify)** — +6,868 this week, 134,493 total. Separate graph integration work already exists; do not duplicate it here.
- **14. [HKUDS/CLI-Anything](https://github.com/HKUDS/CLI-Anything)** — +3,069 this week, 56,859 total. Possible future adapter source; inspect each generated CLI before adoption.
- **15. [vllm-project/vllm](https://github.com/vllm-project/vllm)** — +1,371 this week, 95,350 total. Serving infrastructure; no change to the explicit local-model route justified here.

## What we adopted and why

![Explicit input budgets and bounded report correction](assets/audit-feedback.svg)

### An explicit budget for complete input files

OpenCode's pinned [compaction guide](https://github.com/anomalyco/opencode/blob/097a93e511e2cd7d4fbfc12e0623b721b02f23b9/services/www/src/docs/content/compaction.mdx)
and [implementation](https://github.com/anomalyco/opencode/blob/097a93e511e2cd7d4fbfc12e0623b721b02f23b9/packages/core/src/session/compaction.ts)
make context reserves and the lossiness of summaries explicit. The smaller
transferable idea for this harness is to choose the input size deliberately
before dispatch. ai-memory's [tiered brief design](https://github.com/akitaonrails/ai-memory/blob/7bd7cf0055e4c25b6fb315d460d4057b260c4194/docs/design-tiered-session-brief.md)
also supports selecting relevant context before loading detail.

`harness-source-audit prepare --max-input-bytes 32768` now refuses a package
larger than 32 KiB, including the scope manifest and copied previous report.
It rejects before creating output, without cutting off a file or starting a
worker. The optional budget defaults to the existing 2 MiB ceiling. See
[usage, byte accounting and recovery](SOURCE_AUDITS.md#set-an-input-budget-before-dispatch).
This is a byte limit, not OpenCode compaction or a token estimate; full-request
admission and runtime limits still apply.

This addresses a concrete observed problem: an earlier broad source-review
package exceeded request admission while a narrower package could run. It does
not prove that 32 KiB is safe for every model or that smaller input produces
better judgments. Source selection remains the operator's responsibility.

### Actionable report errors without repeating actions

Cloudflare's pinned [findings validator](https://github.com/cloudflare/security-audit-skill/blob/c1c8a8c1471069fb0e188eeaff69b8e8db6564a8/skills/security-audit/validate-findings.cjs)
and [report schema](https://github.com/cloudflare/security-audit-skill/blob/c1c8a8c1471069fb0e188eeaff69b8e8db6564a8/skills/security-audit/report-schema.json)
show a useful generic pattern: structured findings and localized validation
feedback. We adapted that pattern to our existing worker report contract.

Recognized argument errors now return fixed `field` and `rule` hints, scoped to
report arguments. They instruct the worker to preserve observed facts and not
replay task actions. A success claim with missing evidence must become an accurate
non-success report if no evidence exists. An unresolved blocker cannot be
removed just to pass validation. See [error examples and limits](RESULTS.md#bounded-correction-hints).

Previous source-review runs spent several turns submitting malformed reports.
Better diagnostics address that failure mode, but no new live-model success
rate is claimed. Schema validity, checked citations and independent acceptance
remain separate. Identity, receipt-integrity and already-written-report errors
are not turned into invitations to retry. Existing correction guidance and
hard turn/time budgets remain in force.
The hints do not themselves enforce the truth of revised prose or prevent a
worker from calling an otherwise permitted tool; host review remains necessary.

## Why not install more frameworks now?

OpenShell's [runtime](https://github.com/NVIDIA/OpenShell/tree/c4688aa8715ea75d6c39fe468361dbbc16c691fa)
is relevant when a task needs an additional isolation boundary, but introducing
another runtime is larger than the gap demonstrated here. Hallmark's
[design workflow](https://github.com/Nutlope/hallmark/tree/7ec868225c6caa040558c321ee0fefa0e73f83a8)
is worth revisiting for explicit before/after UI acceptance. Orca's
[fleet application](https://github.com/stablyai/orca/tree/c415f0c171b55c4f722b0038dd85cab924ad44ac)
overlaps with our existing coordinator, Workbench and notifications. These are
future task-specific references, not installed capabilities.

The harness already has immutable evidence, per-file review coverage,
model-routing diagnostics, bounded retries and report recovery. Adding another
orchestrator, memory service or broad plugin catalog would duplicate these and
increase maintenance and startup context. This iteration instead extends two
existing Python boundaries. REA and the separate graph integration are not
reinstalled or represented as new work here.

## Provenance, verification and delivery limits

The inspected Cloudflare, OpenCode and ai-memory revisions carry MIT licenses;
OpenShell is Apache-2.0. This is not a license statement about every repository
or nested plugin in the tables. No upstream code, prompts, packages or runtime
are vendored in this change. The two adaptations are original changes to this
repository's existing implementation.

Focused tests cover exact byte boundaries, manifest/prior-report overhead,
Unicode, invalid budget types, CLI rejection without partial output, fixed
report-error metadata, fact-preserving corrections and exclusive report writes.
An independent reviewer checked each implementation. One review tightened an
old total-size test so it still exercises size rejection instead of stopping
earlier at argument validation. Full validation results are recorded in the
[validation log](VALIDATION.md#2026-10-24--upstream-input-budgets-and-report-feedback).

No JavaScript, dependency, default worker instructions or reporting tool schemas
change. Correction hints appear only in applicable error responses. This is
source implementation, not proof of improved model accuracy, cloud availability,
remote CI qualification or installation. Publishing and upgrading still follow
[development](DEVELOPMENT.md) and [installation](INSTALLATION.md) procedures.
