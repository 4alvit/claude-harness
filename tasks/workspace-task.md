# Repository task template

Run with `--profile workspace --workdir <exact project directory>`.
Before launching, the orchestrator fills in:

- Objective and observable success criteria: <description>.
- Allowed files/directories: <paths relative to workdir>.
- Behavior change: <specific before/after>.
- Validation: <command and expected result>.
- External actions: <authorized operations or "none required">.

Read the applicable project instructions and relevant source code. Complete the
bounded task, then run an appropriate check. Preserve unrelated changes. Do not
read secrets, push, deploy or control graphical applications unless the task
explicitly calls for it. UI work requires a separate full/desktop run using the
shared lock.

Record the structured report specified by `WORKER_CONTRACT.md`: changed paths, the actual
validation result, unverified parts and concrete blockers. A process exiting
without an error does not by itself prove that the requested feature works.
