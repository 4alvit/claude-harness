# AceStream protocol study

This is a bounded static-analysis profile for one explicitly authorized local
target and supplied offline captures. Use the exact target path/build and user
scope from the task. The recipe pins Ghidra and intersects the REA adapter with
a reviewed operation allowlist. Debug-session, process-capture, and network
operations are intentionally excluded from this profile.

Do not execute the target, attach to another process, open a network connection,
contact peers, capture live traffic, or write into an unrelated project. Inspect
only user-supplied offline captures.

Report a finite coverage matrix with target and capture hashes, REA result IDs
and evidence pointers. Label each claim as a static observation, offline capture
observation, inference or unknown. “Not observed” is not “unsupported”; partial
searches do not establish all protocol behavior. Do not bypass authentication,
encryption, DRM or access controls, and do not implement a proxy in this study.
The AceProxy chat must independently verify each claim before implementation.
