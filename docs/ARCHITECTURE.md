# Architecture and operational boundaries

This is a map of the implemented harness, not a claim that every optional
integration is installed. Start with [installation](INSTALLATION.md), the
[native-only guide](NATIVE_CLAUDE.md), or the [wiki](wiki/Home.md). The precise
CLI and MCP contracts remain in their component references.

![Parents, execution routes and independent evidence review](assets/architecture.svg)

## Two control surfaces, explicit execution routes

The stdio MCP coordinator and Workbench are different control surfaces. They
reuse execution and validation components but have separate job stores and
lifecycles. A Workbench job ID is not automatically a coordinator job ID.

The coordinator in `lib/coordinator_mcp.py` exposes five compact tools. Its
operation registry validates inputs and outputs; detailed schemas, recipes,
skills and runtime information are discovered on demand. A parent may be
Claude CLI, Codex, OpenCode or agy. A native-only installation needs only Claude
CLI, not the other clients. Multiple parents can share one pool only when their
saved root, runner, backend, interpreter and concurrency policy agree.

`lib/coordinator_jobs.py` owns the SQLite job/event store, idempotency bindings,
queue claims and recovery. `bin/harness` assembles a bounded worker invocation:
explicit workdir, task, tool subset, model/backend, time/turn limits and report
destination. A worker does not inherit the parent's conversation or coordinator
catalog. It receives the compact contract and instructions for selected
capabilities. The host remains responsible for decomposition and acceptance.

Workbench adds authenticated HTTP, browser terminals, project workspaces,
reviewed plans and result panels. Its configured provider adapters can launch
native Claude or the FCC harness; other provider routes are optional in FCC
installations. Workbench is not required for stdio delegation. See
[operations/runtime](OPERATIONS_AND_RUNTIME.md), [coordinator](COORDINATOR.md)
and [Workbench](WORKBENCH.md).

## Execution and model identity

Native Claude uses the installed Claude CLI and the installation's selected
authentication mode. It does not start FCC or depend on an OpenRouter model
catalog. The native workspace core supports macOS and Linux, with Python and
process-control requirements documented in [NATIVE_CLAUDE.md](NATIVE_CLAUDE.md).
macOS desktop automation is a separate optional capability.

FCC uses a dedicated loopback proxy, normally port 18082. Selection and
preflight pin a reviewed model and exact tool requirements. The proxy checks
the complete initial and continued requests before provider dispatch. Saved
fallbacks cannot silently substitute a different paid model.

Two independent optional routes exist: the managed local FCC proxy uses port
18083 and forwards to the owned Ollama service on port 11435; the experimental
gateway adapter uses port 18084 and an explicit private
binding to a separately installed OmniRoute service. They do not change the
ordinary FCC route, native backend or one another. Starting the harness does not
download model weights, launch the local model or install the gateway.

A requested model, a gateway-reported model and a proven serving checkpoint are
different facts. HTTP 200 does not prove a complete stream or a correct answer.
Routing observations retain bounded metadata, completion/error state and retry
guidance; they do not record prompt bodies or certify model quality. See
[model routing](MODEL_ROUTING.md) and [local models](LOCAL_MODELS.md).

## Dispatch, recovery and acceptance

![Bounded delivery loop and inspection after uncertain execution](assets/delivery-cycle.svg)

An idempotency key binds a coordinator submission to its normalized task. Reuse
the same key to inspect an uncertain response. A new key represents a new
logical request; it is not a safe workaround for a missing acknowledgement.
An uncertain launch remains uncertain until inspected, rather than being
automatically replayed. Cancellation is cooperative and cannot undo external
effects already produced by a worker.

The process lifecycle and independent acceptance are separate. Coordinator
terminal states include `completed`, `failed`, `cancelled` and
`resolved_uncertain`; `uncertain` still requires attention. A completed process
may have a failed task outcome or an invalid report. Report validation checks
the retained run identity and evidence binding. Optional evidence contracts
check specific pinned-source predicates. None proves arbitrary model prose.

Host checks execute against the retained candidate and record observable
results. An independent reviewer inspects the code and those results. Only
then should the host record acceptance and perform authorized publication.
Finite repair rounds, explicit stop conditions and retained checkpoints prevent
a maintenance loop from silently redefining its goal. See
[code workflows](CODE_WORKFLOWS.md), [campaigns](CAMPAIGNS.md) and
[repository maintenance](REPOSITORY_MAINTENANCE.md).

## Compare strategies within a fixed contract

The optional [harness experiment controller](HARNESS_EXPERIMENTS.md) sits above
the same workflow engine. A reviewed finite plan supplies the common task,
source revision, checks and limits, plus short strategy variants. Each trial
uses a fresh workflow; implementation, review and permitted repairs remain
subject to the existing job and evidence machinery. The unchanged baseline
remains eligible for selection. A composed strategy receives a new trial
rather than inheriting its parents' results.

The controller retains trial results and job reservations for an explicit host
decision. It neither ranks model prose as truth nor promotes instructions,
accepts a code change, pushes or deploys. Reusable lessons pass through the
existing [learning review](LEARNING_REVIEW.md) and ordinary reviewed edits.
External parent calls used to propose or discuss strategies are outside its
job counter and must be included separately in cost comparisons. The module
adds no browser payload or default worker instruction pack.

## Keep context and browser payload bounded

![Illustrative complete-request admission budget](assets/context-budget.svg)

The diagram is an illustrative 200,000-unit capacity calculation for the FCC
proxy, not a live model advertisement or measured tokenizer result. Policy version 1 reserves
requested output and `max(4096, ceil(capacity * 0.15))` for uncertainty. Initial
input also has a half-window ceiling. In the example, output is 32,000 units,
uncertainty is 30,000, initial input is at most 100,000, and 38,000 remains.
Continued input can use the remaining 138,000-unit allowance. Image reservations
and converted request size still count toward input. The estimator is
conservative policy, not a universal token-count guarantee.

Native Claude instead caps explicit initial instructions at 64 KiB UTF-8 and
delegates later context management to Claude CLI. That limit excludes Claude's
own system prompt and tool schemas; native mode does not use the FCC proxy's
per-request admission checks. See [native context limits](NATIVE_CLAUDE.md#direct-task-and-minimal-context).

Skills and optional tool schemas are loaded when selected, rather than putting
every manual into startup context. A bounded handoff carries selected evidence
between stages. [Evidence output accounting](EVIDENCE_EFFICIENCY.md) reconstructs
response counts and canonical UTF-8 payload sizes from verified receipts. It
does not add fields to worker tool responses or count model tokens. The repository's documentation, wiki, translations and SVGs
are operator resources and are not injected into worker prompts.

Workbench's result/comparison panels and non-default locale data are separate
browser assets. Documentation assets do not belong in the UI bundle. Translation
changes presentation, not API identifiers, task content, terminal output or
retained evidence. See [context budgets](CONTEXT_BUDGET.md) and
[internationalization](INTERNATIONALIZATION.md).
The [measured UI payload comparison](UI_PERFORMANCE.md) records the initial
bundle cost separately from the optional locale catalog.

## Optional Android adapter

[ARTEMIS](ARTEMIS.md) runs in a separate, explicitly installed Python environment. The `mobile-observe` and `mobile` profiles start a stdio adapter for one configured Android target. A session lock, repeated identity checks and a bound ADB transport connect both helper HTTP and screenshots to that target. The adapter does not use upstream discovery, automatic helper repair, global rules or the autonomous planner.

Only the selected mobile tools add schema and instruction context. `full`, workspace jobs, the five parent MCP tools and browser JavaScript gain no mobile payload. Device ownership is separate from the desktop lock; external ADB clients are outside this coordination boundary. See the operator guide for timeouts, evidence limits and private image handling.

## State and authority

Tracked source includes implementation, public examples, tests and operator
documentation. `.state`, `.runs`, `runs`, generated `mcp*.json`, credentials,
downloaded tools and local evidence are private installation state. A clone is
not a restored installation. Backups must preserve the relevant database and
referenced artifacts together.

Allowed roots limit eligible workspaces. They do not sandbox a CLI with Bash or
the privileges of the same OS user. Ordinary Git worktrees isolate changes,
not processes or credentials. A separate VM is an explicit optional boundary.
Browser grants, desktop permissions, authenticated Workbench sessions and
provider credentials retain their own authority checks. User-facing locale
selection cannot alter those checks.

## Upgrade without mixed versions

Publishing a commit, installing its files and reconnecting a client are three
separate events. Runtime fingerprints cover the declared Python source scope;
they do not attest every dependency, documentation file or UI asset. A stale
guarded coordinator refuses writes, but old unguarded processes cannot be
retroactively fenced.

Drain work, disconnect every parent sharing the pool, stop owned services and
back up state before replacing runtime source. Then regenerate configuration
where needed, rebuild the UI, restart services and verify runtime identity from
each real client. A separate successful stdio client does not prove a previously
open chat reconnected. The authoritative sequence is
[the upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation).

## Maintaining these diagrams

Run `python3 scripts/docs.py render` to regenerate the scripted SVGs, then
`python3 scripts/docs.py check` to validate links, diagram structure and language
entry points. The [strategy-experiment diagram](assets/harness-experiments.svg)
is maintained directly as SVG; the renderer leaves it unchanged. Sources are
ordinary Python/SVG, with no graphics package, CDN or runtime dependency.
Review changed labels against the implementation; a diagram is explanatory
documentation, not an executable policy.
