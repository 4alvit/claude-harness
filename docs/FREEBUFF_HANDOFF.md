# Human-mediated Freebuff handoff

This optional macOS workflow prepares a complete analysis prompt, copies it to
the clipboard, notifies the operator with the exact report path, and waits for
the report to be written. The operator starts and observes the visible
Freebuff session and manually pastes the prompt. Harness does not open Freebuff,
paste into its UI, submit requests, or read its live session. After the local
report file is complete, Harness runs a separate, read-only review against the
selected project.

## Flow

```mermaid
flowchart LR
    A[Harness builds and saves prompt] --> B[Copies prompt to macOS clipboard]
    B --> C[Telegram or persistent macOS dialog gives path and marker]
    C --> D[Operator manually pastes into visible Freebuff]
    D --> E[Freebuff writes report or operator saves visible answer]
    E --> F[Watcher checks final marker and stable file contents]
    F --> G[Harness independently reviews report and project read-only]
    G --> H[Run ID, summary, evidence and retained result]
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

## File completion and independent review

The watcher accepts the report only if it is a regular, user-owned, non-symlink
file no larger than 512 KiB, valid UTF-8, and ends with the exact per-handoff
marker. It checks that the inode, size, timestamps, and SHA-256 remain stable
for at least three polls and five seconds (or two poll intervals, if longer)
before continuing. The marker distinguishes a finished report from a partial
file; stability checks catch a write still in progress. The accepted bytes are
copied from a verified file descriptor into a private mode-400 snapshot, and
the copy's SHA-256 is checked before and after the Harness review. The review
reads that snapshot, not the mutable project response path.

Harness then launches a separate review with the `workspace` profile and the
exact `Read,Glob,Grep` tool allowlist. `Edit`, `Write`, `Bash`, desktop, browser,
network, and REA tools are not selected. The reviewer treats the Freebuff report
as untrusted claims, checks them against the project source, and records its
own run under `.runs/<run-id>/`. It does not modify the project or accept the
Freebuff conclusions automatically. The console prints handoff and review
status; the final JSON includes the review summary and the retained result path.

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

`watch` resumes the file wait or reconciles the already assigned Harness run ID.
It never starts a second analysis for a handoff whose run may already exist.
If the review run is active, `watch` waits and reports its status. If its final
state cannot be confirmed, inspect the retained run before deciding what to do;
there is no automatic retry. `cancel` only cancels a handoff still waiting for
Freebuff. It does not close Freebuff or stop an active Harness run.

Optional bounds are available on `start` and `watch`:

```text
--wait-timeout SECONDS       default 43200 (12 hours)
--poll-interval SECONDS      default 2, maximum 30
--analysis-timeout SECONDS   default 900, maximum 3600
--max-turns N                default 16, allowed 4–40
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
- Report contents are untrusted. The Harness review can still miss defects and
  does not establish that Freebuff's claims are true.
- The helper is host-only and refuses to run from a delegated Harness worker.

## Troubleshooting

| State or symptom | Next step |
| --- | --- |
| `clipboard_failed` | Resolve macOS clipboard access, run `copy HANDOFF_ID`, then `watch HANDOFF_ID`; the saved prompt is reused and the notification is sent after the copy succeeds. |
| Still `waiting_for_freebuff` | Check the exact response path and final marker from `status HANDOFF_ID`; then resume with `watch HANDOFF_ID`. |
| Response file rejected | Ensure it is a regular file owned by this macOS user, valid UTF-8, under 512 KiB, in the private handoff directory, with the exact marker on its final non-empty line. |
| `analysis_started` | `watch HANDOFF_ID` follows the existing Harness run. Check `bin/harness status RUN_ID` if needed. |
| `analysis_unconfirmed` | Inspect `bin/harness status RUN_ID` and `.runs/RUN_ID/` before retrying. The handoff does not replay an uncertain analysis. |
| Telegram notification uncertain | Check the configured outbox with `python3 lib/telegram_delivery.py --help`; do not resend through macOS until the Telegram outcome is resolved. |

The local handoff state is stored under
`~/.local/state/claude-harness/freebuff-handoffs/`. It contains the original
task and prompt. Remove an individual handoff directory only after retaining
anything needed for the review; do not delete an active Harness `.runs/<id>`.
