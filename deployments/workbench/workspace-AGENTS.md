# Shared workspace preferences

## Git workflow

- Work in each repository's primary checkout using ordinary named Git branches and its existing GitHub remote.
- Do not create linked Git worktrees unless the user explicitly requests one for that task. Delegate read-only reviews or non-overlapping file ownership within the primary checkout.
- This records the user's current workspace preference and supersedes older repository guidance that requires separate worktrees by default.
- Before switching branches, coordinate with active writers and preserve all tracked, untracked, and ignored user data. Do not reset or overwrite another task's changes.
- Push reviewed work to an appropriate branch. Merge only compatible, validated changes; preserve unfinished work on a separate branch instead of forcing it into the main branch.
- Retire existing worktrees only after verifying commit preservation, private-file backups, and active process or path dependencies. Never delete primary checkouts or prune shared objects as part of ordinary cleanup.

## Reports

- Do not use Canvas (`.canvas.tsx`) unless the user explicitly requests it again; it does not render in this setup.
- Present essential results in chat. Use standard Markdown or standalone HTML, with SVG/PNG where helpful.

## Temporary artifacts and cleanup

- Keep the top level of `~/victron` for primary repositories and established shared directories. Do not create dated task folders, disposable clones, test environments, or exported source snapshots there.
- Put new task reports and temporary material under `~/.codex/artifacts/<task>/`; use a temporary directory for reproducible scratch data. Reuse a task directory instead of creating numbered copies.
- At delivery, remove the task's unused virtual environments, downloaded build inputs, disposable source copies, and empty folders after checking active processes and path dependencies. Keep the final concise report and any genuinely necessary evidence.
- Completed one-time configuration changes do not require a recovery archive of their scratch folders. Preserve only unique unfinished work, current operational configuration/state, needed recovery material, or a concrete active dependency. Record the specific reason when retaining a temporary directory.
- Never move or delete primary checkouts, live runtime paths, secrets, or another task's working data merely because a name or timestamp looks old.
