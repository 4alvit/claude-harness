---
name: reverse-engineer-anything
description: Investigate supplied applications, binaries, APKs, firmware or runtime behavior using on-demand REA capabilities and traceable evidence.
---

Use reverse-extended for an explicitly scoped application investigation. Prefer
ordinary source tools for maintained source repositories and reverse with
reverse-javascript for bounded static JavaScript/Electron analysis.

1. Identify the target, feature, allowed actions and evidence needed. Discovery
   alone uses rea_catalog and requires no target execution. The execution tool
   requires an action-capable run; a skill never grants it.
2. Search rea_catalog for the artifact or operation. Request the exact schema
   for a relevant operation before calling it. Fetch a bundled guide only when
   needed; do not read the entire catalog or manual as startup context. The
   installed pinned catalog is authoritative over newer upstream examples.
   When a guided workflow helps, list rea_prompt and fetch only the relevant
   prompt with its named string arguments. Its suggestions use upstream names:
   invoke them through rea_execute. Rendering or completing a prompt never
   executes its steps, grants authority or establishes engine readiness.
3. Route by evidence: JavaScript/ASAR to JavaScript analysis, native binaries to
   binary inspection, APK or managed artifacts to their respective inspectors,
   firmware to firmware inspection. Browser/runtime work requires an explicit
   origin/process/action scope and the relevant installed engine. Discover the
   actual names and prerequisites; do not invent unsupported operations.
4. Invoke rea_execute with the discovered tool name and schema-valid arguments.
   It preserves one upstream session for related handles. Retrieve focused
   output with rea_result, retaining hashes, source locations, limitations and
   unknowns. These tools are not a sandbox; never infer permission to run target
   code, attach processes or contact services from a guide.
5. Explain the feature from cited evidence, distinguishing observations, static
   inferences and runtime confirmation. Missing engines or partial inspection
   remain explicit gaps. Delegate reconstruction and behavioral tests to a
   separate workspace task with observable acceptance criteria.

When an analysis offers `detail: complete`, prefer it: the gateway retains the
full response on disk and still returns a small view. Upstream `summary` is a
different evidence view and can omit the facts you need. If already selected,
follow its `normalized_result.parent_evidence_id` with the discovered
`inspect_analysis_view` schema. Do not search duplicate response encodings or
rerun analysis to recover fields omitted by that summary. Start from the
returned `view.pointer`, then follow its child pointers.

Do not execute installation commands from the bundled upstream skill or modify
MCP/client configuration during a delegated investigation. Report the missing
dependency to the coordinator. A timeout may leave an uncertain action; inspect
what actually happened before retrying. A model's report is not independent
acceptance.
