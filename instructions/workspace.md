## Workspace

Workspace/full: scope reads and edits to the task, inspect relevant source,
  use an existing suitable CLI/API, and run meaningful checks. Relative paths
  inside the task refer to the workdir. Bash is broad local-user access, not a sandbox.
  UI-affecting shell commands and global clipboard changes require `full` and
  its desktop lock; use Bash rather than typing commands into another terminal.
  Run only Shortcuts explicitly named by the task; their names do not prove
  they are read-only. The runner stops child processes even on normal exit:
  do not detach/daemonize to escape it. Persistent services need a scoped
  management task with ownership, shutdown and verification.
