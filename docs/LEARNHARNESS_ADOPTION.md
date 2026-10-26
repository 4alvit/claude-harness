# Selected LearnHarness ideas

The review used LearnHarness v0.3.7, commit
[`0795ef1`](https://github.com/amosblomqvist/learnharness/tree/0795ef197cca04f6a8e7d50d10ed4dc71bd1a0cc).
It is a learning application, not a replacement for this harness's bounded code
workers. The changes here are independent implementations of selected ideas;
no AGPL-licensed LearnHarness code, skill bundle, runtime or prompts are copied.

## Implemented scope

- Automated checks for selected architecture boundaries. Rules are narrow and
  explicit, rather than a claim that every architectural property is enforced.
- Read-only observation of retained context usage, with freshness and unknown
  states. It does not replace context admission or invent a live token meter.
- A small opt-in [project-onboarding workflow](PROJECT_ONBOARDING.md) with
  bounded source reads, an explanation and an optional exercise.

These additions do not change the default worker prompt, introduce an Electron
application or add Workbench JavaScript. Existing jobs, review, verified memory
and native/FCC separation stay in their current components. Deployment of new
source follows the usual [upgrade procedure](INSTALLATION.md#upgrade-an-existing-installation).
Standalone read-only host checks can be run from their own checkout.

## Architecture checks

```bash
python3 scripts/check-architecture.py
```

The check follows selected pure core modules, the local flat-module import
closure of the native backend, and browser JavaScript imports. Its purpose is to catch new
coupling during review: a pure policy importing orchestration, a native path
acquiring FCC dependencies, or browser code importing server modules. It is a
static check over a declared scope, not a proof of runtime isolation or all
possible dynamic behavior. The implementation and its fixture tests define the
supported syntax and exact rules. The CI fixture job invokes it explicitly.

Local Python package directories are rejected until package traversal is
explicitly supported. This includes a local package whose name matches a
standard-library module: its presence must not silently bypass the check.
Large JavaScript export lists use indexed lookahead rather than repeatedly
copying the remaining token stream.

Keep the rule list narrow and reviewed. When a dependency is genuinely needed,
first inspect whether it belongs behind an existing boundary. Do not add broad
exceptions or suppress all existing violations to make a check pass.

## Retained context observations

```bash
python3 bin/context-observation --run-dir /absolute/path/to/.runs/RUN_ID
python3 bin/context-observation --run-dir /absolute/path/to/.runs/RUN_ID --json
```

Replace the path with the exact retained run to inspect. These commands read
its `stdout.jsonl`; they do not launch a worker, compact history or contact a
provider. The default is a readable terminal report; `--json` supplies structured
evidence. No live-context meter is added to Workbench.

Only a parent assistant response with explicit completion evidence can supply
a completed-response measurement. Partial snapshots, subagent activity and
aggregate result usage are not substitutes. Duplicate blocks must not be summed
as separate replies. Compaction start (`system/status` with `compacting`),
compaction boundaries and session/model transitions invalidate the old value's
freshness. An initialization event that first identifies the model after an
unbound response also leaves that response historical; it does not assign the
new model to old usage. Only a new qualifying completed response restores
freshness. Absence of data means unknown, not zero. Current FCC block snapshots
often have no completion marker, so a successful run can correctly remain
unmeasured in this report.

The response input, cache and output buckets are reported separately with
source locations. They do not establish the size of the next model request;
`current_context_tokens` and `context_window_tokens` remain unknown. The
existing admission and tokenization logic remains authoritative for its own
purpose. No provider invoice or exact live capacity is inferred.

Reading is bounded to 16 MiB total, 1 MiB per line and 20,000 events. Incomplete
or malformed input must not be reported as a complete current observation.
Source hashes are evidence for the inspected bytes, not an attestation of
all activity that may have happened elsewhere or after the read.

## Ideas deliberately not imported

LearnHarness's graph is an extracted map of encountered propositions, not proof
of mastery or verified facts. Its current extractor sees teacher prose, and its
auditor matches proposition identities rather than checking truth against the
source. This harness keeps host acceptance and source/hash verification before
trusted memory. A future read-only relation view could derive from existing
accepted records; it does not need a second authority or store.

Unbounded teaching turns, unlimited session reads and oversized context batches
are inappropriate defaults for our workers. Character-count token estimates do
not replace the existing tokenizer/admission rules. Provider pricing estimates
must not be described as invoices or subscription charges.

## Upstream reference points

- [Import boundaries](https://github.com/amosblomqvist/learnharness/blob/0795ef197cca04f6a8e7d50d10ed4dc71bd1a0cc/eslint.config.mjs).
- [Context freshness and accounting](https://github.com/amosblomqvist/learnharness/blob/0795ef197cca04f6a8e7d50d10ed4dc71bd1a0cc/docs/compaction-accounting.md).
- [Diagnostic-to-teaching transition](https://github.com/amosblomqvist/learnharness/blob/0795ef197cca04f6a8e7d50d10ed4dc71bd1a0cc/src/agent/tools/probe.ts).
- [Graph extraction semantics](https://github.com/amosblomqvist/learnharness/blob/0795ef197cca04f6a8e7d50d10ed4dc71bd1a0cc/src/agent/subagents/extraction.ts).

See [validation records](VALIDATION.md) for the checks actually performed. A
passing fixture or recipe does not demonstrate improved teaching or code-model
quality; those require task-specific observation.
