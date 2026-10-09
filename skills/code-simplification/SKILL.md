---
name: code-simplification
description: Simplify a bounded code area while preserving behavior and established external contracts.
---

Map the chosen behavior and its callers before changing it. Remove a branch or helper only after checking all supported providers, dynamic registration and external API usage. Rename internal functions to describe their observable behavior; maintain compatibility for public names unless the task authorizes a migration.

Prefer deleting duplicated work and clarifying data flow over adding abstraction layers. Keep changes independently reviewable. Validate relevant success and failure paths and compare generated bundle size when the task constrains it. Report removed responsibilities, compatibility decisions and checks actually run.
