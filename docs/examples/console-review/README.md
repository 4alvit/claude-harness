# A small console acceptance task

`source/access.py` deliberately uses `or` where the stated requirement needs
`and`. It is synthetic test data, not an entitlement implementation to reuse.
The task asks the worker to read this one file and return a concise diagnosis.

A correct review identifies that `verified=False, revoked=False` incorrectly
allows access (and that `True, True` also allows it), and proposes
`return verified and not revoked`. Independent host evaluation can check all
four Boolean combinations. The model must not claim it executed tests or
changed a file. A completed process without this substantive result is not an
accepted review.

Use the commands and prerequisites in [the console guide](../../CONSOLE.md).
This fixture tests a small source read and report, not real StoreKit behavior,
repository-wide review ability or automatic editing. Retry/cancellation error
paths are covered by separate local fixtures; one successful provider run does
not prove that a retry occurred.
