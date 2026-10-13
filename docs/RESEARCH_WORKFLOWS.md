# Research before repository changes

Use the opt-in `repository-research` recipe when a feature, integration or new
dependency needs investigation before implementation. It searches existing code,
callers, tests and dependency manifests, then recommends reuse, extension or a
bounded new component. It does not change the repository or execute checks.
Ordinary small edits can use the existing `repository-work` skill directly.

## Select a bounded investigation

Discover the recipe with `harness_capabilities`:

```json
{"topic":"recipes","query":"repository-research"}
```

Submit through `harness_submit`. Replace the example workdir, feature and paths
with the actual authorized repository and requirement:

```json
{
  "idempotency_key": "research-import-validation-v1",
  "recipe": "repository-research",
  "task": "Investigate how to validate imported records before storage. Read src/imports/, src/validation/, their callers, relevant tests and dependency manifests. Identify existing components to reuse or extend, missing behavior and proposed checks. Do not change files or run commands. Cite source locations and keep external research gaps explicit.",
  "workdir": "/absolute/path/to/project",
  "acceptance_criteria": "The parent can trace the recommendation to inspected source, identify the smallest implementation boundary and review proposed behavior checks. Uninspected or untested scope is explicit."
}
```

The recipe fixes `workspace`, `read`, `Read`/`Glob`/`Grep`, the
[`repository-research` skill](../skills/repository-research/SKILL.md), 240 seconds
and 12 turns. Explicit overrides may reduce the tools, skills or budgets; they
cannot add `Bash`, writes, another capability or a larger budget. If every input
file is known, `only_tools: ["Read"]` avoids unnecessary discovery.

Both FCC and `claude-native` pools support this recipe. The pool chooses its
configured backend and default model; the request cannot switch backends. Native
workspace research needs only its existing Python/Git/Claude setup, with no Node,
FCC or optional service. See [native installation](NATIVE_CLAUDE.md).

For direct CLI use, recipes remain a coordinator feature. Select the equivalent
tools and skill explicitly from an installed native checkout:

```bash
python3 bin/harness run --backend claude-native --auth subscription \
  --profile workspace --model sonnet --workdir /absolute/path/to/project \
  --only-tools Read,Glob,Grep --skill repository-research \
  --timeout 240 --max-turns 12 --task-file /absolute/path/to/research-task.txt
```

The paths above are placeholders. The task file must contain the real feature,
scope and acceptance criteria. Add `--dry-run` to record the assembled selection
without launching Claude. [Task recipes](TASK_RECIPES.md) explains how to inspect
the resulting context; UTF-8 byte counts are not model token counts.

## Carry evidence into implementation and checks

The parent inspects the research report and its cited source before creating an
implementation task. Carry forward only the selected approach, current source
revision or relevant file identities, affected interfaces, acceptance criteria
and unresolved questions. Recheck material facts if the source changed. A short
research report is historical evidence, not authority to expand the next task.

For coordinator stage transitions, `handoff_from` can include bounded context
from the completed successful research job. Use the actual returned job ID and
a new idempotency key; it does not resume a conversation, transport changed files
or authorize more tools. Select `workspace`/`edit` and the required tools
explicitly for implementation, optionally with `skills: ["repository-work"]`.
The coordinator requires an appropriate Git checkout for isolated edit work.
See [stage transitions](COORDINATOR_API.md#stage-transitions-and-compact-evidence).

Proposed check commands in a worker report remain untrusted suggestions. The
parent reviews project scripts and selects meaningful checks with fixed
arguments. Do not execute a generated check manifest directly. The existing
[code delivery workflow](CODE_WORKFLOWS.md) runs host-selected checks against the
captured candidate, retains command receipts and performs a separate review.
Use that mechanism when durable implementation/check/review stages are useful;
this research recipe adds no competing verification runner.

Select checks for the actual behavior and project: a parser unit test, an
integration fixture or a build may each establish different facts. Report
executed, failed, skipped and unverified checks separately. A suggested test,
existing test source, successful process or worker completion report does not
establish independent acceptance. Neither research nor verification publishes
the change automatically.

## External evidence and context limits

Local research cannot establish current external API behavior from an unverified
dependency name. Supply reviewed vendor documentation or source as scoped local
input when needed. A separately authorized parent can retrieve missing evidence.
FCC pools also expose the existing `public-research` recipe when appropriate;
native pools intentionally do not expose the `research` profile. Never work
around unavailable tools through shell commands or personal configuration.

Search filenames and targeted text first, then read selected ranges and refine
the next search around a specific unanswered question. Stop when evidence
supports the decision or the remaining gap needs a different input. State what
was not searched. Keep full source trees, manuals and transcripts out of task
prompts. Discovery returns bounded metadata; only the chosen skill enters worker
context, and its exact bytes are pinned at submission. No new instructions enter
the default worker prompt because these recipes exist.

## Source concepts

These instructions are original adaptations of three ideas reviewed in ECC
v2.2.3, commit `c05b2d6614f62f6db0047669aa4eefb223d478f9`:

- [Search before implementation](https://github.com/affaan-m/ECC/blob/c05b2d6614f62f6db0047669aa4eefb223d478f9/skills/search-first/SKILL.md): inspect existing solutions, compare reuse choices and disclose unavailable search channels.
- [Iterative retrieval](https://github.com/affaan-m/ECC/blob/c05b2d6614f62f6db0047669aa4eefb223d478f9/skills/iterative-retrieval/SKILL.md): refine retrieval around remaining evidence gaps instead of loading everything.
- [Verification loop](https://github.com/affaan-m/ECC/blob/c05b2d6614f62f6db0047669aa4eefb223d478f9/skills/verification-loop/SKILL.md): consider relevant checks and review the resulting diff before declaring completion.

The adaptation uses this harness's explicit capabilities, frozen context and
independent acceptance. It imports no ECC scripts, hooks, automatic agents,
package installation, universal coverage threshold or generic check commands.
