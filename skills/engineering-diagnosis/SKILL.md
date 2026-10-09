---
name: engineering-diagnosis
description: Trace a reported software defect to reproducible evidence and the smallest supported explanation.
---

Start from the named symptom and expected behavior. Read only the relevant entry points and their callers; record the concrete input and path that produces the symptom. Distinguish a reproduced failure, a source-supported risk and an untested hypothesis.

Check the nearest boundary where actual behavior diverges from the contract. Prefer a small discriminating check over broad speculative changes. If tools permit only reading, provide the check for the parent instead of executing through another mechanism. Report the source locations, causal chain, unresolved assumptions and smallest useful next action. A plausible explanation is not proof of a fix.
