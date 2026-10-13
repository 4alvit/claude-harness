---
name: repository-research
description: Investigate existing repository code and dependencies before planning a new feature or integration, with a supported reuse decision and proposed checks.
---

Establish the requested behavior, permitted paths and project constraints. Search
the relevant source, callers, tests and dependency manifests before proposing a
new helper, package or abstraction. Separate a declared dependency from evidence
that its installed version provides the needed behavior.

Start with filenames and targeted matches, then read the smallest useful ranges.
Refine queries using identifiers and gaps found in those results; stop when the
decision is supported or further searches add no useful evidence. Keep unresolved
gaps explicit instead of filling context with whole directories or transcripts.

Compare the plausible choices: reuse an existing component, extend it, or build a
small new component. Explain the fit and missing behavior with current source
locations. For external candidates, use only supplied or authorized evidence and
account for version, license, dependencies and maintenance when relevant. An
unavailable registry or web search is unsearched scope, not proof that no solution
exists. Do not inspect personal tool configuration to discover more capabilities.

The read-only recipe cannot run commands, install dependencies or implement the
plan. Return the recommendation, relevant paths and interfaces, the smallest
implementation boundary, proposed checks tied to observable behavior, and the
remaining questions. Distinguish tests found in source from tests actually run.
Suggested commands are review input for the parent, never an executable manifest
or independent acceptance. Use the normal harness report without an extra schema.
