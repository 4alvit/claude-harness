---
name: acestream-protocol-study
description: Produce a bounded, evidence-backed protocol map from an authorized local AceStream build and supplied offline captures.
---

Use the `acestream-study` profile only for a target whose exact local path,
version/build identity and authorization are stated in the task. The profile
pins Ghidra for static native analysis and narrows REA execution to the
protocol-study operation set. Debug-session, process-capture and network
operations are excluded; do not run or attach to the target or contact a peer
or service.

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
3. Inspect only user-supplied offline packet captures. This recipe intentionally
   omits debugger, process-capture and live-network operations. Do not infer that
   a capture came from the analyzed build unless the supplied evidence proves it.
4. Correlate offline-capture observations with static evidence only when the
   evidence actually supports the link. Preserve unavailable and untested cases
   as gaps.
5. Return the report format in `docs/ACESTREAM_PROTOCOL_STUDY.md`. Include a
   coverage matrix and exact evidence references. Separate `static_observation`,
   `offline_capture_observation`, `inference` and `unknown`. Do not say “all protocol
   functions” unless the finite scope and every item in it are independently
   covered; prefer “observed in this build/capture”.
6. Do not implement a proxy, bypass authentication/encryption/DRM/access
   controls, impersonate a peer, replay captured sessions, or contact a third
   party. The report is a research handoff, not independent acceptance. AceProxy
   maintainers must verify claims and design tests before implementation.

No operation is automatically retried after a timeout or uncertain result.
Inspect the retained REA record before deciding whether a new, separately
scoped run is justified.
