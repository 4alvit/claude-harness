# DeepSeek Harness: targeted adoption

Reviewed on 23 October 2026 at upstream commit
[`687f282e8625c6b8d11ff58211a90524be2e4317`](https://github.com/deepseek-ai/deepseek-harness/tree/687f282e8625c6b8d11ff58211a90524be2e4317).
The review used source and documentation without executing or installing the
upstream project. DeepSeek Harness is MIT-licensed and describes itself as a
developer preview with compatibility-breaking changes in its
[pinned README](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/README.md).

The useful contribution here is a small diagnostic for repeated evidence
responses. We keep the existing runner, backend choices, capability contracts
and review boundaries. No DeepSeek model, account, service, npm dependency or
general plugin loader is required.

## Adopted: observable repetition with an operator decision

DeepSeek's
[repeat-tool reminder](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/packages/guard/repeat-tool-reminder/src/index.ts)
tracks consecutive calls using the tool name and canonical JSON arguments,
scoped to an agent. Its reminders are advisory and leave the tool result intact.
We implemented the idea independently in the existing evidence receipt replay.

Our variant also requires the same immutable source identity and verified
response digest. Changed content therefore does not become a false repeated-result
warning just because the call arguments remained the same. The counter restarts
for every evidence session and after any different admitted evidence response.
Identity uses the validated arguments saved by the evidence adapter, including
its normalized defaults. Canonicalization ignores JSON object property order
but does not equate different saved values. An omitted default and the same
explicit default therefore have the same identity.

The coordinator's existing `evidence_verification.usage.repetition` reports the
repeat count, longest chain and `inspect_repeated_evidence` advisory after three
identical admitted responses. The first response belongs to the chain but is not
a repeat. For example, four identical responses produce a longest run of four
and three repeats. Totals can sum across sessions; chains cannot cross sessions.

An operator can inspect the same facts without reading machine JSON:

```bash
bin/harness-console evidence --run RUN_ID
```

The summary includes only fixed labels, a validated run ID and verified counters.
Source content, source paths, queries and arguments stay out of the display.
No source-derived text becomes a new instruction. The command verifies retained
receipts; it does not trust usage claimed by a model or saved result JSON.
See [evidence efficiency](EVIDENCE_EFFICIENCY.md) for field definitions and
[console usage](CONSOLE.md) for operation and exit codes.

The observation is deliberately limited to admitted, persisted evidence responses.
Denied or failed calls, unpersisted responses and other tools are not visible and
neither increment nor reset a chain. Repetition is not proof of stalled work;
`task_progress_inferred` stays false. Unlike the upstream in-memory reminder,
this diagnostic survives restart through receipt replay and sends no automatic
message to a worker. It neither cancels nor retries work. A parent can make a
bounded follow-up decision using the actual evidence and task requirements.

## Existing capabilities retained

- **Bounded, recoverable evidence:** upstream
  [spill policy](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/packages/spill/spill-policy/README.md)
  keeps oversized results recoverable while limiting inline content. Our evidence
  tools already retain immutable snapshots, expose bounded search/read operations
  and verify exact source ranges. A second storage system would duplicate this
  path. We retain [evidence contracts](EVIDENCE_TASK_CONTRACTS.md) and the separate
  [context admission guard](CONTEXT_BUDGET.md).
- **Small capability selection:** upstream
  [capability seams](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/docs/capability-seams.md)
  separate optional services. Our [capability catalog](CAPABILITIES.md) already
  discovers exact tool requirements on demand, limits worker profiles and keeps
  the parent MCP surface at five tools. Importing a full plugin framework would
  not improve those guarantees by itself.
- **Independent worker lifecycles:** upstream
  [subagent package](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/packages/subagent/README.md)
  separates subagent backends and continuation. Our
  [coordinator](COORDINATOR.md) already owns persistent jobs, explicit delegation,
  native/FCC execution choices and reviewable results.
- **Explicit timeout ownership:** upstream
  [tool timeout policy](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/packages/guard/timeout-policy/README.md)
  waits for cooperative cancellation to settle and cannot forcibly stop an
  uncooperative tool. We keep our [liveness and retry rules](RUN_LIVENESS.md),
  including bounded attempts, positive local closure evidence and finite retry
  budgets. A repeat advisory is never closure evidence.

## What we did not import

The upstream
[tool-result pruner](https://github.com/deepseek-ai/deepseek-harness/blob/687f282e8625c6b8d11ff58211a90524be2e4317/packages/compaction/compaction-tool-result-pruner/README.md)
can keep the head and tail of older results. Blindly removing their middle here
could discard a required quotation or obscure a complete-read contract. We
instead keep recoverable snapshots and explicit range coverage. The new
diagnostic leaves every receipt, result and acceptance predicate unchanged.

The broader Cordis plugin architecture is an alternative application runtime,
not a drop-in collection of harmless prompts. Loading its plugins would require
separate compatibility, permissions, lifecycle and dependency reviews. No
upstream installation command or repository instruction was executed as part
of this adoption. The implemented change adds no JavaScript and no worker
startup context, and ordinary console refreshes do not replay the evidence store.

## Verification

Offline regression tests cover exact repetition, reordered JSON properties,
changed snapshots, intervening evidence calls, separate sessions, nonpersisted
attempts, corrupt receipts and a content-free console summary. They also check
that saved forged counters are ignored, inspection leaves files unchanged,
and normal `watch` does not invoke evidence replay.

```bash
PYTHONPATH=lib:tests/offline_network python3 -m unittest discover -s tests -p 'test_evidence_usage.py'
PYTHONPATH=lib:tests/offline_network python3 -m unittest discover -s tests -p 'test_harness_console.py'
```

These tests establish deterministic local behavior. They do not establish better
model answers, reduced model tokens or successful task delivery. Such claims
require a separate, controlled [delivery evaluation](DELIVERY_EVALUATION.md).
