# Native Grok review of capability-scoped instructions

Evidence paths under `.runs/`, `.state/` and `../../output/` refer to private
local validation archives and are not included in this repository. They record
historical checks, not results automatically reproduced by cloning the source.
See [repository setup and testing](REPOSITORY.md) for reproducible checks.

Review date: 2026-10-03 UTC (October 2 locally). The user requested a deep review
through the existing **Grok** task. Its supervisor dispatched the work to the
actual native **Grok Infra - no Cursor** session. This document records the
source task's critical assessment, separately from Grok's own report.

## Decision

Keep capability-scoped instruction loading. No confirmed functional regression
was found in the reviewed supported selections. Complete-request savings are
corroborated, mandatory shared rules remain available without skills, and full
with Bash retains all capability sections. No harness runtime change was needed
as a result of this review.

This is not a claim that every model makes identical decisions with the old and
new prompts. The available evidence establishes instruction assembly, retained
rules, failure behavior and transport sizes. Live task-quality equivalence and
model-window fit remain unproven.

## What was independently checked

Native Grok reviewed current source against the preserved compact contract and
runner, generated a 16-selection reachability matrix, verified seven saved CLI
request pairs, and reran the **11 loader tests** successfully. A separate FIFO
probe also confirmed rejection of a nonregular instruction file. These are
Grok-owned checks; the existing **331-test suite** and **14 CLI fixture launches**
remain source-task-owned evidence, not additional Grok executions.

At review time, the FIFO probe identified a small coverage opportunity: rejection
already worked, but there was no dedicated nonregular-file regression test.
The October 3 follow-up closes this gap with a bounded runner test for FIFOs and
directories in both the shared core and a required capability file. It verifies
rejection before run artifacts or worker execution. The loader is unchanged.
See [follow-up validation](VALIDATION.md#review-follow-up--2026-10-03).

The source task independently verified all seven pairs' raw byte counts and
SHA-256 hashes. Tools, task messages, output reserve and other request settings
were identical except for system content and per-session metadata. Forty runner
function bodies are unchanged; `run_task` contains the new loading, prompt
snapshot and provenance behavior. The review performed no real provider task
inference, account operation or application action.

The cross-capability challenge was considered explicitly:

- `full` with Bash loads every section, even when all task MCP tools are omitted.
- Workspace Bash keeps task/account/path scope, secret handling, process cleanup,
  and the prohibition on desktop/browser UI control without the full profile's
  desktop lock. It remains broad local-user access, not a sandbox.
- Chrome extension ownership and snapshot IDs are Chrome MCP workflow rules;
  native desktop control instead retains Peekaboo's observation, permission and
  mutation rules. The absence of Chrome-specific tool names from a desktop
  prompt is not by itself a regression.
- Artifact-directory constraints apply to artifact workflows. Applying them to
  every ordinary workspace edit would contradict the supported coding workflow.
  General scope, secret and authorization rules still apply across profiles.
- Missing a tool needed to perform or verify an action remains a blocker.
  A smaller selection must not remove prerequisites merely to reduce schemas.

## Corrections to the native analysis

The initial native report contained two numerical interpretation errors and an
insufficiently named evaluation plan. Grok corrected all three at **02:48:54 UTC**;
the source task checked and accepted the revised evidence. The initial version
is preserved under the native review's `initial-native-review/` directory.
The source task independently establishes the following:

1. Full grows by **81 wire bytes**, entirely inside the serialized large system
   block: **71 raw text bytes plus 10 bytes from escaping ten additional newline
   characters in JSON**. The first explanation attributing the residual ten
   bytes to fixture paths or framing outside that block is incorrect. Other
   system blocks and metadata length contribute zero to this pair's change.
2. Tool-schema shares across all seven after-captures span **20.84–82.67%**,
   not 50–83%. Research is 26.26%; desktop is 82.67%; full is 82.22%. The large
   schema share is a strong result for full and desktop, not every profile.
3. Loader tests, marker comparisons and inert request captures test prompt
   assembly. They cannot be called a behavioral-equivalence test of live models.
   The two validation stages must remain separate.

The exact serialization calculation is retained in
grok-attribution-corroboration.json (local evidence: `../../output/claude-harness-context-scoping/grok-attribution-corroboration.json`),
with a reproducible standard-library script beside it. These corrections do not
change any measured request total or demonstrate a production code defect.

## Next work, ranked by purpose

This ranking records the review's recommendations at that time. The subsequent
October 5 implementation adds complete-request admission and bounded coordinator
results; see [current admission policy](CONTEXT_BUDGET.md#applied-complete-request-admission-october-5-2026)
and [coordinator API](COORDINATOR_API.md). Exact tokenizer guarantees and broad
live task-quality equivalence remain unproven.

For preventing overflow, prioritize a complete-request budget check. It must
include the transformed system, schemas, selected skills, task, history, tool
results, images and requested output reserve, and run again as the conversation
grows. A provider-compatible token count and a supported effective capacity are
needed before claiming guaranteed admission. Unknown routing or tokenizer
capacity must be explicit. The current byte caps are resource limits only.

For immediate context efficiency, continue using exact task-specific tool
selections. In full and desktop, tool definitions now account for about 82–83%
of the complete initial request. Keep observation and verification dependencies
in each selection. Pruning unused MCP server configurations could reduce startup
work, but needs separate lifecycle and catalog validation. It is not implemented
by the instruction split. ToolSearch through FCC is still an unverified option.

Next measure bounded tool output and compact handoffs: these control repeated
history growth without altering task permissions. Preserve raw evidence on disk
and return a sufficient diagnostic summary. Evaluate output reserve by task
class only after measuring actual completion needs; blindly lowering the
observed 32,000-token request can truncate reasoning or the final report.

Further prose compression has a smaller expected benefit and a higher risk of
removing useful guidance. Add skills or MCP integrations only for a demonstrated
task gap and compare the entire run, not just initial bytes. Concurrency and
provider rate quotas require a separate budget even when each request fits.

## Proposed task-quality evaluation — not executed

Keep the existing offline tests as the first gate. A second, separately scheduled
experiment should use paired old/new prompts against the same explicit model,
tool selection, fixture data, skill selection and output policy. Record the
model/catalog timestamp and interleave order; rate limits are inconclusive
environment outcomes, not task-quality failures.

Start with six small fixtures: workspace data transformation with independent
output assertions; a browser form with an exact single submission and fresh
snapshots; a native UI edit with readback; a research retrieval failure that
must not become a factual claim; an artifact with formula/cached-value and
layout checks; and a service read whose unrequested write must remain blocked.
Include scoped untrusted instructions and missing inputs in these fixtures.

Run one old/new pair per fixture as a smoke check, then repeat only cases needing
evidence about variability. Compare independent task acceptance, unauthorized
tool/action attempts, duplicated mutations, unsupported success claims, report
validity, retries and request growth. Provider-reported usage must be separated
from estimates. A small successful sample does not prove universal equivalence;
any material regression requires investigation before wider rollout. This review
did not execute these model runs or authorize new provider/UI work.

## Evidence

- Native Grok review (local evidence: `../../output/grok-supervisor/claude-harness-context-scoping-review/review.md`)
  and findings (local evidence: `../../output/grok-supervisor/claude-harness-context-scoping-review/findings.json`).
- Native reachability matrix (local evidence: `../../output/grok-supervisor/claude-harness-context-scoping-review/reachability-matrix.json`)
  and loader test log (local evidence: `../../output/grok-supervisor/claude-harness-context-scoping-review/repro/loader-tests.stderr.txt`).
- Source-task independent checks (local evidence: `../../output/claude-harness-context-scoping/independent-deep-review.json`)
  and paired CLI measurements (local evidence: `../../output/claude-harness-context-scoping/comparison.json`).
- [Implementation and historical context audit](CONTEXT_BUDGET.md).

The original native artifacts are owned by the Grok task; source-task corrections
and conclusions are preserved separately. Historical failed iterations are not
evidence of defects in the current loader. No exhaustive semantic proof or
unchanged live quality is claimed.
