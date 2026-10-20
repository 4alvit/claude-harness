# Weekly upstream review — 19 October 2026

## Scope and selection

The official [GitHub weekly Trending feed](https://github.com/trending?since=weekly)
was captured at **19:04 PDT on 19 October 2026**. It contained fourteen cards.
This is GitHub's rolling weekly view, not an independently measured calendar-week
ranking or a quality benchmark. Feed order is preserved below; it is not sorted
by stars gained. Deep source review focused on the four agent-tooling candidates.
The other rows are scope decisions based on their advertised purpose, not audits.

| Feed order | Repository | Stars this week | Total stars | Harness decision |
| --- | --- | ---: | ---: | --- |
| 1 | [morluto/rea](https://github.com/morluto/rea) | 201,065 | 337,434 | Already available through the optional REA profiles; no duplicate installation. |
| 2 | [anthropics/claude-plugins-official](https://github.com/anthropics/claude-plugins-official) | 5,441 | 43,194 | Inspect selected plugins and repository boundaries; do not enable a whole catalog implicitly. |
| 3 | [storytold/artcraft](https://github.com/storytold/artcraft) | 13,572 | 33,774 | Creative production; outside this repository-maintenance iteration. |
| 4 | [MadsLorentzen/ai-job-search](https://github.com/MadsLorentzen/ai-job-search) | 9,073 | 57,469 | Domain workflow; no new core capability needed here. |
| 5 | [boykopovar/AnyPS5](https://github.com/boykopovar/AnyPS5) | 12,389 | 44,544 | Specialized porting; outside current harness scope. |
| 6 | [NationalSecurityAgency/ghidra](https://github.com/NationalSecurityAgency/ghidra) | 7,152 | 91,624 | Relevant to optional reverse engineering, not a default worker dependency. |
| 7 | [mksglu/context-mode](https://github.com/mksglu/context-mode) | 4,224 | 31,102 | Adopt explicit output measurement through existing verified receipts. |
| 8 | [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) | 5,945 | 67,714 | Video production; keep as a possible explicit future profile. |
| 9 | [cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design) | 6,638 | 58,467 | Useful presentation reference; keep documentation SVGs outside worker context. |
| 10 | [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) | 4,355 | 52,949 | Select individual scientific skills only when a task needs them. |
| 11 | [cursor/plugins](https://github.com/cursor/plugins) | 1,975 | 13,065 | Compare orchestration and recovery concepts; existing coordinator already covers the core need. |
| 12 | [debpalash/VoiceStudio](https://github.com/debpalash/VoiceStudio) | 17,291 | 77,584 | Local voice workloads; no evidence of a core harness gap in this review. |
| 13 | [YuJunZhiXue/dsh-purge](https://github.com/YuJunZhiXue/dsh-purge) | 2,933 | 9,069 | Not selected: bypass prompts do not establish reliable task execution. |
| 14 | [ruvnet/ruflo](https://github.com/ruvnet/ruflo) | 2,543 | 77,222 | Useful diagnostic and retrieval references; avoid a second orchestration/memory stack. |

The raw HTML SHA-256 is
`e71d534583b4b76696276898eb8eb246310f6f99f63d4335d9457f7ff2c338fc`.
The dated local evidence bundle retains that HTML, its HTTP date and parsed
numbers. The snapshot is a discovery aid; stars do not establish trust, licensing
compatibility or whether a feature works in our environment.

## What the source review established

**Context Mode.** Reviewed commit
[`b31c7ee`](https://github.com/mksglu/context-mode/tree/b31c7ee853cb9ea76121e24d368599390972a997).
Its [retrieval marker](https://github.com/mksglu/context-mode/blob/b31c7ee853cb9ea76121e24d368599390972a997/src/session/retrieval-marker.ts)
measures retrieval responses directly because its own MCP calls are not always
observed by hooks. This mechanism predates this week; recent popularity is not
its release date. The inspected license is
[Elastic License 2.0](https://github.com/mksglu/context-mode/blob/b31c7ee853cb9ea76121e24d368599390972a997/LICENSE).
No upstream code is copied and no package or hooks are installed. Our existing
immutable snapshots, bounded search and replayed receipts provide the better
integration point. The advertised 98% reduction is not adopted as our result.

**Official Claude plugins.** The
[19 October nested-repository change](https://github.com/anthropics/claude-plugins-official/commit/7a151516fa58fd0160bacaf8fb5966931170bb9c)
reinforces an important boundary: reviewing one checkout should not execute Git
inside another untrusted nested checkout. The inspected `security-guidance`
component has its own Apache-2.0 license; this is not a blanket license statement
about all plugins. Existing harness candidate checks already reject unsupported
file types and gitlinks. A model confidence score is not substituted for our
host checks. No additional model-calling plugin is automatically enabled.

**Cursor plugins.** Reviewed
[`orchestrate`](https://github.com/cursor/plugins/tree/ddf824aff1e55ba14bd666b30bce3fc69962abe6/orchestrate)
uses explicit planner/worker roles and disk/Git recovery. Its module is MIT;
that does not establish one license for the entire catalog. Our coordinator
already has durable jobs, bounded handoffs and independent review. Adopting the
other runtime and its credentials would duplicate those facilities. The useful
follow-up here is making the same factual evaluation available to both of our
existing backends.

**Ruflo.** The
[read-only memory diagnostic](https://github.com/ruvnet/ruflo/commit/e86134e45bde244e94b4a9b535d405f2e5f768da)
added on 19 October PDT distinguishes unavailable information from zero and
avoids initializing state during inspection. We retain that principle for usage
reporting and evaluation planning. A separate memory-inspection command remains
a possible later change, not an implemented claim. The reviewed
[retrieval guard](https://github.com/ruvnet/ruflo/blob/f6aacd57eaf4bca845964bfe025ccc440de400ff/v3/%40claude-flow/memory/src/agentdb-retrieval-guard.ts)
also demonstrates why byte limits need careful verification: JavaScript string
length is not UTF-8 byte length. We do not install its memory stack.

## Implemented in this iteration

1. [Receipt-derived output accounting](EVIDENCE_EFFICIENCY.md): successful response
   counts, exact canonical UTF-8 payload sizes and unique returned source bytes.
   Missing or invalid receipts produce unavailable usage, not invented zeros.
2. An offline comparison that verifies the same source line through complete
   reading and focused retrieval. It measures payload bytes without calling a
   model and preserves the distinction between finding a line and reading all text.
3. [Delivery evaluator v3](DELIVERY_EVALUATION.md): explicitly selected FCC or
   native Claude, pinned requested authentication, and a zero-execution plan of
   the complete matrix before any attempt. The twelve-case corpus and prompt
   contract stay unchanged. This enables future comparisons; it does not claim a
   new model benchmark was run today.

These are independent changes to the existing Python implementation. No new
worker tool, default instruction, external dependency, JavaScript bundle,
provider route or installation is introduced. Existing pending Android and
runner qualification work remains separate. Publishing source is not upgrading
a running installation; follow the normal [upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation).
