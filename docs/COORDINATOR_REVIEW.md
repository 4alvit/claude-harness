# Coordinator design review and implementation decisions

Reviewed on October 5, 2026. The source owner requested a separate architecture
review through the existing Grok task, which consulted the native **Grok Infra -
no Cursor** session. Its recommendation was to proceed with a narrow trusted
local-user implementation, conditional on explicit recovery, admission and
acceptance contracts. It was not a release approval or an audit of the final
implementation. Source-agent reviews and executable checks are separate.

Private native evidence lives under
`../../output/grok-supervisor/claude-harness-mcp-review/`. These local artifacts
are not published with the repository. The review packet captured a changing
working tree; do not describe it as a clean final-commit review.

## Decisions accepted

- **Durable intent before execution.** SQLite records a normalized caller spec,
  idempotency key, preassigned run identity and dispatch reservation before a
  worker starts. Identical retries reuse the original job even after the source
  checkout changes. Conflicting payloads are rejected.
- **No automatic replay after uncertain dispatch.** A missing supervisor/status
  file cannot prove that no mutation occurred. A per-job lease is inherited by
  the runner, so supervisor death before status publication still holds the
  reservation. Ambiguous state requires inspection; host resolution preserves
  uncertainty, records evidence and never declares success.
- **One shared execution policy.** All clients sharing a pool use the same
  canonical state directory, allowed roots, model policy and pool limits.
  Detached per-job supervisors hold claims; stdio connections are replaceable.
  SQLite transactions serialize job transitions and events. The existing
  owner-mediated runner cancellation and desktop lock remain authoritative.
- **Control-plane tools stay with coordinators.** Worker catalogs do not include
  the five coordinator tools, parent conversations or memory receipts. Exact
  capability selection remains in force. This is not hostile-worker isolation:
  Bash and same-user filesystem access require a genuinely separate OS boundary
  if that threat model becomes necessary.
- **Every full request gets an admission check.** Measure the incoming Claude
  request and its actual installed FCC OpenRouter projection; reserve output
  and uncertainty. Initial requests have additional headroom. Unknown capacity
  and excessive requests fail before provider dispatch. A conservative estimate
  is not advertised as an exact model tokenizer.
- **Acceptance is external.** Process success and a worker report remain
  observations. A trusted verifier must perform concrete checks before recording
  immutable, hash-bound memory. Changed evidence invalidates retrieval.

## Findings closed during implementation

Independent source review reproduced an idempotency problem when the original
Git checkout became dirty or HEAD changed. Lookup now uses the caller's stable
spec before mutable Git validation; resolved execution provenance remains
separate. Tests cover both dirty-source and advanced-HEAD retries.

Review also found permanently occupied uncertain slots, a mismatch between
advertised and accepted wait time, and synchronous recovery work exceeding a
wait deadline. Host-only inspected resolution now releases uncertain slots;
MCP advertises its actual 20-second maximum; wait/result do not run unrelated
recovery subprocesses. Background reconciliation services recovery and queued
work while a coordinator is connected.

The final JSON-RPC envelope is bounded after nested JSON escaping, including
oversized request IDs. Runner evidence is bound to the intended run, task,
workspace, profile, exact tools, model and limits. The lease survives the
supervisor-to-runner handoff. These checks address concrete implementation
risks; they do not create exactly-once semantics for external services.

Context tests initially polluted the process-global FCC adapter used by later
baseline tests. The new tests now restore the adapter state after each case;
the stock-converter baseline remains tested. This was test isolation, not an
excuse to weaken a production assertion.

## Limits retained deliberately

No multi-machine scheduler, hostile-worker sandbox, provider rate-quota manager,
automatic worktree merging/cleanup, broad browser authority or global memory
hooks were introduced. Client configuration does not transfer authentication
or tools between products. A connected MCP catalog is weaker evidence than a
live model task; validation reports them separately. Code, browser and artifact
acceptance still require checks appropriate to the actual task.

See [operator and client contract](COORDINATOR.md),
[context policy](CONTEXT_BUDGET.md), and [validation](VALIDATION.md).
