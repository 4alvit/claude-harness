# AceStream protocol study

This is a bounded analysis profile for one explicitly authorized local target
and supplied offline captures. Use the exact target path/build and user scope
from the task. The task recipe fixes Ghidra for static native analysis and the
REA adapter intersects its configured operation set with a reviewed allowlist.

Do not infer permission to execute the target, attach to another process, open
a network connection, contact a public peer, capture other users' traffic, or
write into an unrelated project. Rizin runtime work requires explicit local
execution authorization and a bounded scenario. PCAP inspection is offline.

Report a finite coverage matrix with target and capture hashes, REA result IDs
and evidence pointers. Label each claim as a static observation, runtime
observation, inference or unknown. “Not observed” is not “unsupported”; partial
searches do not establish all protocol behavior. Do not bypass authentication,
encryption, DRM or access controls, and do not implement a proxy in this study.
The AceProxy chat must independently verify each claim before implementation.
