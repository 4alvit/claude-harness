---
name: acestream-protocol-study
description: Produce a bounded, evidence-backed protocol map from an authorized local AceStream build and supplied offline captures.
---

Use the `acestream-study` profile only for a target whose exact local path,
version/build identity and authorization are stated in the task. The profile
pins Ghidra for static native analysis and narrows REA execution to the
protocol-study operation set. It does not authorize running the target or
contacting a peer or service.

1. Start with the target hash, architecture, version/build, file inventory and
   the requested protocol feature. Discover exact operation schemas through
   `rea_catalog`; use Ghidra-backed `open_binary`, `binary_overview`, string and
   procedure searches to find dispatch tables, framing code and candidate
   handlers. Analyze and trace only relevant paths. Record the operation result
   IDs and evidence pointers as they are returned.
2. Build a finite inventory of candidate messages, states, flags and handlers.
   For each item, record direction, framing/length evidence, fields, relevant
   state transition, supporting function/address and confidence. An absent
   search result is not proof that the feature does not exist.
3. Treat dynamic work as a separate phase. Run Rizin only when the user
   explicitly authorizes execution of the named local target and supplies a
   bounded scenario. Keep arguments, files and expected effects explicit.
   Inspect only user-supplied offline packet captures unless the user separately
   authorizes a specific owned test endpoint. Never connect to public peers or
   streaming services as part of this workflow.
4. Correlate runtime observations with static evidence only when the evidence
   actually supports the link. Mark a handler as runtime-confirmed only when a
   retained observation identifies the target and event. Preserve failed,
   unavailable and untested cases as gaps.
5. Return the report format in `docs/ACESTREAM_PROTOCOL_STUDY.md`. Include a
   coverage matrix and exact evidence references. Separate `static_observation`,
   `runtime_observation`, `inference` and `unknown`. Do not say “all protocol
   functions” unless the finite scope and every item in it are independently
   covered; prefer “observed in this build/capture”.
6. Do not implement a proxy, bypass authentication/encryption/DRM/access
   controls, impersonate a peer, replay captured sessions, or contact a third
   party. The report is a research handoff, not independent acceptance. AceProxy
   maintainers must verify claims and design tests before implementation.

No operation is automatically retried after a timeout or uncertain result.
Inspect the retained REA record before deciding whether a new, separately
scoped run is justified.
