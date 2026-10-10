---
name: spec-conformance
description: Check an explicit candidate against numbered requirements and supported provider contracts.
---

Read the supplied specification, exact candidate revision and relevant provider list. Build a small coverage ledger: requirement ID, observed implementation, meaningful test or reproduction, and status (satisfied, violated, or not verified). Missing evidence is not satisfaction. Do not infer requirements from the candidate itself.

Follow shared behavior through every declared provider, dynamic registration and public caller affected by the change. Separate implementation defects from unclear requirements. Cite current candidate paths and lines; identify tests actually run and untested paths. Report only evidence-supported failures, preserving the parent's result schema. A change is not accepted because the worker declares it complete; the host verifies the ledger and evidence independently. Keep this check bounded to the requested requirements instead of launching more workers.
