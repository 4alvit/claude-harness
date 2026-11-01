# Human-mediated Freebuff handoff

This optional macOS workflow prepares a complete analysis prompt, copies it to
the clipboard, notifies the operator with the exact report path, and waits for
the report to be written. The operator starts and observes the visible
Freebuff session and manually pastes the prompt. Harness does not open Freebuff,
paste into its UI, submit requests, or read its live session. After the local
report is complete, Harness validates and retains a private snapshot. Automatic
model review is currently disabled because the workspace profile's built-in
file tools are not confined to the selected project; the captured report remains
unreviewed.

## Flow

```mermaid
flowchart LR
    A[Harness builds and saves prompt] --> B[Copies prompt to macOS clipboard]
    B --> C[Telegram or persistent macOS dialog gives path and marker]
    C --> D[Operator manually pastes into visible Freebuff]
    D --> E[Freebuff writes report or operator saves visible answer]
    E --> F[Watcher checks marker, stable contents and saves a private snapshot]
    F --> G[report_ready_unreviewed; no model is started]
    G --> H[Operator reviews the retained report manually]
```

## Start a handoff

Run this in the macOS user session where Freebuff and the Harness checkout are
available. The task can be supplied from a UTF-8 file or standard input:

```bash
bin/freebuff-handoff start \
  --workdir /absolute/path/to/project \
  --task-file /absolute/path/to/task.md
```

Or:

```bash
cat /absolute/path/to/task.md | \
  bin/freebuff-handoff start --workdir /absolute/path/to/project --task-stdin
```

By default, the helper sends a short Telegram notification through the
configured Harness outbox. The notice contains the handoff ID, report path, and
completion marker; it never contains the task prompt or report contents. If
Telegram is disabled or unavailable before a send is attempted, `--notify auto`
shows a persistent macOS dialog instead. An uncertain Telegram delivery does
not trigger a second channel, to avoid duplicate notices. Select one channel
explicitly with `--notify telegram` or `--notify macos`.

The complete prompt is saved under
`~/.local/state/claude-harness/freebuff-handoffs/<id>/prompt.md` with mode 600,
and copied using `/usr/bin/pbcopy`. The response goes to:

```text
<project>/.harness-freebuff/<handoff-id>/analysis.md
```

The prompt requests a UTF-8 Markdown report with evidence, file paths and line
references, recommendations, scope limits, and unresolved questions. It
requires the unique marker shown in the notification to be the final non-empty
line of the file and the final visible Freebuff response. Paste the prompt
manually into the visible session, keep the session in view, and let Freebuff
finish writing the report. If Freebuff cannot write the path, it must say the
report is unsaved, return the full report ending with the marker, and you can
save that visible answer to the notified path. Do not paste the notification
text; the full prompt is already on the clipboard.

The response directory has mode 700. In a Git checkout, the helper adds it to
that checkout's local `.git/info/exclude`, so the report is not staged or
committed with project changes. For a non-Git directory there is no Git exclude
to update. The prompt, watcher state, and Harness stdout/stderr logs stay in
the private state directory. The report itself remains in the project folder
for inspection.

## File completion and review status

The watcher accepts the report only if it is a regular, user-owned, non-symlink
file no larger than 512 KiB, valid UTF-8, and ends with the exact per-handoff
marker. It checks that the inode, size, timestamps, and SHA-256 remain stable
for at least three polls and five seconds (or two poll intervals, if longer)
before continuing. The marker distinguishes a finished report from a partial
file; stability checks catch a write still in progress. The accepted bytes are
copied from a verified file descriptor into a private mode-400 snapshot, and
the copy's SHA-256 is verified against the accepted file. The snapshot is kept
for local inspection and is not sent to a Harness model.

Automatic follow-up review is disabled until Harness has a reader that enforces
the selected project root for every file access. The previous implementation
selected Claude's built-in `Read`, `Glob`, and `Grep` tools and passed
`--workdir`; this filters tool names and sets the working directory, but it does
not confine absolute paths, `..`, or symlink traversal. Prompt instructions and
the private report snapshot are not a filesystem sandbox. The helper therefore
does not send the captured report or project source to a model in the current
release.

When the report is safely captured, the state becomes
`report_ready_unreviewed`. `start` and `watch` print the report path and return
exit status 3 to distinguish a saved report from an independent review. Use
`status HANDOFF_ID` to inspect the retained snapshot metadata. Review the report
manually; do not describe it as verified by Harness.

## Resume, inspect, or stop

`start` remains in the foreground while watching, by default for up to 12 hours.
Ctrl-C saves state and stops only the watcher. If the wait expires or the
terminal closes, use the handoff ID printed at startup:

```bash
bin/freebuff-handoff status HANDOFF_ID
bin/freebuff-handoff watch HANDOFF_ID
bin/freebuff-handoff copy HANDOFF_ID
bin/freebuff-handoff cancel HANDOFF_ID
```

`watch` resumes the file wait or reconciles a Harness run that was already
assigned by an older installation. It never creates a new model review in the
current release and never starts a second run for a handoff whose run may exist.
Older active reviews were not path-confined; the helper can only inspect their
existing run and does not stop it. Treat their outputs as potentially based on
out-of-project reads. If a legacy review is uncertain, inspect its exact run;
there is no automatic retry. `cancel` only cancels a handoff still waiting for
Freebuff. It does not close Freebuff or stop a legacy Harness run.

## Upgrade from a pre-fix version

Before replacing an older checkout, stop every old `freebuff-handoff start` or
`watch` process with Ctrl-C and confirm it has exited:

```bash
ps -axo pid=,command= | grep -E '[f]reebuff-handoff (start|watch)' || true
```

An old watcher keeps its old code in memory. If it races with the new watcher
while a report arrives, it could still launch the unconfined review. After the
old watcher exits, the new version can safely resume a waiting handoff and
retain the report without starting a model. If the old version already assigned
a Harness run, inspect it with `bin/harness status RUN_ID`; use
`bin/harness stop RUN_ID` only when you intend to request cooperative
cancellation, then check its final status. Stopping the watcher does not stop a
separately launched `bin/harness` review. The new helper does not stop an
already-running legacy review automatically.

The `report_ready_unreviewed` state is not understood by pre-fix versions. Do
not roll back the helper and run an older `watch`/`status` against that state.
Keep the new checkout for status inspection, or review the retained report
manually from its recorded `response_path` before restoring older source.

Compatibility options are accepted on `start` and `watch` but currently ignored:

```text
--wait-timeout SECONDS       default 43200 (12 hours)
--poll-interval SECONDS      default 2, maximum 30
--analysis-timeout SECONDS   accepted for compatibility; ignored
--max-turns N                accepted for compatibility; ignored
```

## Safety and limits

- This is a manual handoff, not a Freebuff provider. No Freebuff UI or session
  API is controlled, and no prompt is submitted automatically.
- The watcher does not inspect Freebuff's terminal or screen. The exact marker
  in the saved report is the completion contract; the final visible response is
  requested as an operator-facing cue only.
- The operator must follow the Freebuff terms and plan conditions that apply
  on the date of use, including any human-presence requirement.
- Freebuff may write the requested local report path, or the operator may save
  its finished visible response there. The watcher does not infer file
  completion from a visible answer alone.
- Clipboard contents are replaced with the complete task prompt. Review the
  task for sensitive data before starting. The prompt remains on the clipboard
  until another copy replaces it. The prompt and report are local files; the
  Telegram notice carries only handoff instructions.
- Report contents are untrusted. A saved report has not been independently
  checked by Harness and does not establish that Freebuff's claims are true.
- `report_ready_unreviewed` means the file and marker passed local integrity
  checks; it does not mean the report's claims were checked or accepted.
- The helper is host-only and refuses to run from a delegated Harness worker.

## Troubleshooting

| State or symptom | Next step |
| --- | --- |
| `clipboard_failed` | Resolve macOS clipboard access, run `copy HANDOFF_ID`, then `watch HANDOFF_ID`; the saved prompt is reused and the notification is sent after the copy succeeds. |
| Still `waiting_for_freebuff` | Check the exact response path and final marker from `status HANDOFF_ID`; then resume with `watch HANDOFF_ID`. |
| Response file rejected | Ensure it is a regular file owned by this macOS user, valid UTF-8, under 512 KiB, in the private handoff directory, with the exact marker on its final non-empty line. |
| `report_ready_unreviewed` | The stable report snapshot was saved, but automatic review is disabled. Inspect `response_path` manually; exit status 3 is expected. |
| Legacy `analysis_started` | This is a review launched by an older installation. `watch HANDOFF_ID` only follows its existing run; file reads were not path-confined. |
| Legacy `analysis_unconfirmed` | Inspect `bin/harness status RUN_ID` and `.runs/RUN_ID/`. Do not retry automatically; path confinement cannot be added to an already-started review. |
| Telegram notification uncertain | Check the configured outbox with `python3 lib/telegram_delivery.py --help`; do not resend through macOS until the Telegram outcome is resolved. |

The local handoff state is stored under
`~/.local/state/claude-harness/freebuff-handoffs/`. It contains the original
task, prompt and verified report snapshot. Remove an individual handoff
directory only after retaining anything needed for manual review; do not delete
an active legacy Harness `.runs/<id>`.
