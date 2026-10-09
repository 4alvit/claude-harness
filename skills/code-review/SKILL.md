---
name: code-review
description: Review a specified code change for actionable defects with candidate-specific source evidence.
---

Establish the exact base and candidate being reviewed and the files included. Follow changed behavior into relevant callers and tests. Prioritize regressions in correctness, data handling, permissions and failure recovery; omit unsupported style preferences.

Each finding needs a concrete trigger, observable consequence and a current candidate path/line or diff hunk. Do not cite line numbers from a different revision. State which files were inspected, omitted or unavailable. An empty findings list means no supported defects found within the inspected scope, not a guarantee of correctness. Preserve the parent-provided output schema when one is supplied.
