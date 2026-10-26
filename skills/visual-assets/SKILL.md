---
name: visual-assets
description: Maintain approved project styling and verify local SVG deliverables; use for release cards, diagrams and consistent visual assets.
---

Read the relevant sections of `docs/VISUAL_ASSETS.md` in the harness checkout
when this workflow is selected. Use the project's supplied identity, exact copy
and requested languages. Do not invent a logo, product claim or approval. Ask
the operator to record approved palette, typography and logo values with
`bin/visual-assets`; the approval field is an attestation, not access control.

Inspect current slot revisions and artifact status before editing. Declare
only actual dependencies when registering an artifact. Refresh affected
artifacts after an approved dependency changes; keep unaffected files intact.
Preserve editable SVG sources, accessible descriptions and exact supplied text.

Run deterministic checks against the saved file. Report file hashes, source
text, dimensions, declared colors/fonts and dependency freshness separately
from visual inspection. Source checks cannot prove readability, rendered font
availability, correct layering or product accuracy. Never claim visual review
from a model's self-report alone.

Cloud generation requires separately authorized operator execution and budget;
this skill does not install a CLI, log in, upload files, grant tools or make
generation free. For that explicit task, read `docs/HIGGSFIELD.md`. After a
timeout, inspect the retained job ID or uncertain dispatch record; never create
a second paid job merely to repair a report. Native and FCC workers follow the
same selected tool restrictions. Without required file tools or command access,
report the concrete missing prerequisite.
