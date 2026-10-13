# Selected Odysseus ideas in the harness

The review used the upstream `dev` snapshot
[`a8c147b238db01dbd00b57774ed8b453f1e43971`](https://github.com/odysseus-dev/odysseus/tree/a8c147b238db01dbd00b57774ed8b453f1e43971)
on 13 October 2026. Odysseus is a broader self-hosted AI workspace. This change
independently implements three useful interaction patterns in the existing
harness; it does not import its source, install its runtime or add it as a
dependency. Upstream is AGPL-3.0-or-later; its source is a research reference,
not code incorporated into this repository.

## What was implemented

- [Result comparison](WORKBENCH_COMPARISONS.md): freeze two existing results,
  present randomized A/B labels, record a criterion and immutable vote, then
  reveal provider/job identities and evidence hashes. The upstream
  [comparison routes](https://github.com/odysseus-dev/odysseus/blob/a8c147b238db01dbd00b57774ed8b453f1e43971/routes/compare/compare_routes.py)
  motivated the interaction. Our version uses existing Workbench job evidence
  and never launches a model to judge or synthesize the results.
- [Finite campaigns](CAMPAIGNS.md): a standard-library host CLI schedules
  bounded code workflows with a fixed objective, persisted attempt/job limits,
  absolute deadline, pause/cancel and explicit review between attempts. The
  upstream [scheduler](https://github.com/odysseus-dev/odysseus/blob/a8c147b238db01dbd00b57774ed8b453f1e43971/src/task_scheduler.py)
  motivated durable scheduling. Our engine preserves the coordinator's
  uncertain-execution boundary and does not install a background service.
- [Background result return](WORKBENCH_DELIVERIES.md): a child job carries a
  host-selected origin. Its first terminal observation and a deterministic
  delivery record commit together. The upstream
  [background job contract](https://github.com/odysseus-dev/odysseus/blob/a8c147b238db01dbd00b57774ed8b453f1e43971/docs/BACKGROUND_TOOL_JOBS.md)
  motivated origin binding and duplicate prevention. Our inbox links to
  retained evidence instead of inserting model-generated text into a chat.

These are separate capabilities. Workbench jobs and coordinator workflows use
their existing stores and execution policies; the comparison screen does not
implicitly start campaigns, and a delivery does not trigger another model.
Campaigns are operated through the host CLI, not a new Workbench campaign screen.

## Native architecture and context

One native Claude CLI parent can remain the coordinator on macOS or Linux.
It calls the host campaign CLI and reviews its returned workflow IDs, then
uses the existing coordinator evidence/candidate operations. Implementers and
reviewers are separate Claude CLI sessions on the same machine. The native
core does not acquire an FCC, OpenCode, agy, Node or Workbench dependency.

None of these additions changes `CLAUDE.md`, worker MCP catalogs, default skills
or capability instructions. No upstream manual or historical transcript is
added to every worker prompt. Campaign status includes only the five most
recent attempts; full history remains in local state. Workbench loads comparison
code only when the owner opens it, and delivery controls extend the existing
lazy job panel. See [validation](VALIDATION.md) for measured asset sizes.

## What the result does not establish

Blind presentation can reduce visible branding bias, but answers can identify
their author and the owner can inspect other job pages. Matching prompts and
timeouts do not prove matching initial code or tool permissions. A preference
vote is neither a quality benchmark nor task acceptance.

Campaigns automate bounded scheduling and persistence, not the full maintenance
policy. The parent still checks evidence, decides the next iteration, integrates
reviewed changes, signs commits, handles forge CI and merges under existing
authorization. The separate [maintenance protocol](REPOSITORY_MAINTENANCE.md)
defines those duties. A running host driver is required; no machine can continue
this local process while powered off. Finite epochs do not become an unbounded
budget when restarted.

Delivery acknowledgment means “seen.” It does not verify a claim, accept a job,
resume a parent model or send an external message. Native account readiness and
real model quality remain separate live checks; fixture results do not establish
either of them.

## Install, upgrade and publish

For a fresh native machine, follow [NATIVE_CLAUDE.md](NATIVE_CLAUDE.md). The
campaign CLI is part of the checkout and uses the existing initialized pool.
For browser controls, also follow the optional [Workbench setup](WORKBENCH.md).
No new Python or npm package was added for this change. Rebuild Workbench assets
after updating source; use the documented direct npm environment if packages
must be installed.

An existing installation requires the normal coordinated upgrade: drain work,
stop Workbench and disconnect all parent coordinator processes, retain a
coherent private-state backup, update the approved source, run setup/build and
restart/reconnect. New tables are created on first use. Do not run mixed source
versions against a live pool. Compare source, installed checkout and process
identity separately as described in [INSTALLATION.md](INSTALLATION.md).

Changes are published through a signed feature-branch commit, reviewed PR,
required fixture/native checks and normal branch protection. See
[DEVELOPMENT.md](DEVELOPMENT.md). Publishing source is not an automatic upgrade
of another running installation or deployment of Odysseus.
