# Telegram result delivery

The host can deliver a compact task result to **up to ten confirmed private
Telegram chats through one bot**. Each recipient has an independent delivery
receipt, attempt count and audit history.
Delivery is separate from execution and acceptance: a Telegram acknowledgement
does not prove that a model's answer is correct, tests passed, or a PR merged.
The scheduler supplies the host-owned task status and a safe occurrence reference when available; it
must not forward raw worker transcripts, credentials, or private source files.

Successful factory GitHub model reviews stay local. The inventory owns automatic
repository alerts, so rereading the same facts does not send another generic
`succeeded` message. A useful alert identifies a new problem, a next step and a
canonical link, for example:

```text
owner/repo — CI Tests failed (attempt 2).
Inspect the failed job log:
https://github.com/owner/repo/actions/runs/123
```

The host validates the repository and numeric identifier and constructs the
link; it never republishes an arbitrary URL from model prose. Notices omit old
failure counters and routine successful/pending CI changes. Changed GitHub
findings, observation failures and requested social updates remain visible.
New review-execution notices explain the host-observed failure, attempts used,
whether retries are paused or finished, and the next recovery step. Intermediate
model attempts and successful factory reviews stay quiet. Repeated identical
incidents for one schedule remain suppressed until their reason changes or a
successful review clears that schedule's incident baseline. See the complete
[notification policy](RECURRING_TASKS.md#quiet-notifications-with-useful-links).

The full model draft stays in the local run record and requires review before
its advice is acted upon. A successful task status is not a repository-health
assessment. To inspect an exact occurrence, use `harness-schedule --state-dir
/ABSOLUTE/PRIVATE/schedules inspect OCCURRENCE_ID` or its local run artifacts.
Independently reviewed advice can be sent separately with the explicit
reviewed-summary workflow below.

`lib/telegram_delivery.py` uses Python's standard library. The token remains in
a private file, outside worker inputs and Git. The outbox stores a summary and
delivery receipts in SQLite. It adds no model startup context or JavaScript.

## Review incident delivery

Version 3 factory-review notices group recognized uncertain worker/connection
stop failures across repositories for one hour. The grouping key is the host
reason plus recognized cleanup subtype; an absent subtype remains distinct.
Eligible reasons are `worker_closure_unverified`,
`proxy_stream_closure_unverified`, `missing_runner_receipt`,
`runner_receipt_mismatch`, `launcher_deadline` and `interrupted_attempt`.
Unknown reasons or subtypes bypass grouping. GitHub inventory findings and
their social notices are unaffected. A shared notice means matching recorded
codes, not proof that the repositories have the same underlying problem.

The private scheduler file `review-alerts/journal.sqlite3` reserves each eligible
occurrence's alert or suppression decision before outbox enqueue. It freezes
the representative occurrence, `schedule:OCCURRENCE_ID` key and notice text.
The notice includes its exact local inspection command and a recent-run command
for finding other affected occurrences. An uncompleted handoff continues to
reserve that group; after enqueue, the one-hour window starts once. Replaying
the handoff reuses the saved bytes and does not extend the window. A later
eligible occurrence may notify after the window expires, subject to the
schedule's existing incident suppression.

The journal does not rewrite run results, resume schedules, or retry model work.
Version 2 historical notices retain their previous format and bytes. Already
reserved notices retain their decisions across restarts and code changes.
Outbox enqueue is separate from Telegram acknowledgement: normal uncertain-send
reconciliation still applies, and clearing the grouping window is not a reason
to resend an uncertain message.

## PR repair publication notices

The bounded PR repair controller (`bin/github-pr-repair`, see
[PR_REPAIR.md](PR_REPAIR.md)) uses the same outbox: pass
`--telegram-config <path>` and, after a fix commit is verified and published,
the controller enqueues a host-built notice (PR title/link, commit link,
changed file count, failing check names) under the idempotency key
`pr-repair:{repository}/{number}:{commit}` and flushes pending rows each tick.
Delivery failures are logged as `telegram_failed` and never affect repair
state; omitting the flag disables notices.

## Set up destinations

1. Create a bot with Telegram's official [@BotFather](https://t.me/BotFather),
   or select a bot you already control. Each intended recipient must start a
   private conversation with that bot.
2. Confirm each numeric **private chat ID** belongs to its intended recipient. Do not substitute an
   IRC bridge, group, channel, or a destination copied from an unrelated project.
   The [Telegram bot tutorial](https://core.telegram.org/bots/tutorial#echo-bot)
   explains incoming updates and chat IDs. Inspect only the required chat
   metadata; do not publish the token-bearing API URL or raw update contents.
3. Store the token using hidden input. Run this locally, not in a worker:

```bash
python3 - <<'PY'
from pathlib import Path
import getpass, os
directory = Path.home() / '.config/claude-harness/telegram'
directory.mkdir(parents=True, exist_ok=True, mode=0o700)
directory.chmod(0o700)
token = getpass.getpass('Telegram bot token: ').strip()
fd = os.open(directory / 'bot.token', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as stream:
    stream.write(token + '\n')
print('Private token file created.')
PY
```

The creation example refuses to overwrite an existing token. Rotate an existing
token deliberately through BotFather and replace its private file; do not paste
it into chat, shell arguments, issue bodies, or logs.

From the installed harness directory, replace `YOUR_PRIVATE_CHAT_ID` below:

```bash
python3 lib/telegram_delivery.py \
  --config "$HOME/.config/claude-harness/telegram/config.json" \
  --state-dir "$HOME/.local/state/claude-harness/telegram" \
  configure \
  --token-file "$HOME/.config/claude-harness/telegram/bot.token" \
  --chat-id YOUR_PRIVATE_CHAT_ID
```

The resulting configuration is:

```json
{
  "version": 1,
  "enabled": true,
  "token_file": "/ABSOLUTE/PRIVATE/bot.token",
  "chat_id": "123456789"
}
```

The version 1 configuration and existing single-recipient Python calls remain
supported. To configure two recipients, repeat `--chat-id` in the same command,
including the existing recipient:

```bash
python3 lib/telegram_delivery.py \
  --config "$HOME/.config/claude-harness/telegram/config.json" \
  --state-dir "$HOME/.local/state/claude-harness/telegram" \
  configure \
  --token-file "$HOME/.config/claude-harness/telegram/bot.token" \
  --chat-id FIRST_PRIVATE_CHAT_ID \
  --chat-id SECOND_PRIVATE_CHAT_ID
```

This writes a version 2 configuration:

```json
{
  "version": 2,
  "enabled": true,
  "token_file": "/ABSOLUTE/PRIVATE/bot.token",
  "chat_ids": ["123456789", "987654321"]
}
```

The list must contain 1–10 distinct positive numeric strings. All recipients
use the same bot token. Configuration does not send a message. It replaces the
configured recipient list, so include every recipient that should continue
receiving future notifications. Group, channel and bot-to-bot destinations are
not supported.

The example IDs are placeholders. Configuration and token files must be
user-owned regular files with mode `600`; the outbox/config directory must have
mode `700`. Final-path symlinks and FIFOs are rejected. Keep all parent
directories host-owned and outside worker-editable workspaces; these checks are
not a sandbox against another process running as your OS user.

## Test, inspect and send

This command explicitly sends a synthetic message containing no project data:

```bash
python3 lib/telegram_delivery.py \
  --config "$HOME/.config/claude-harness/telegram/config.json" \
  --state-dir "$HOME/.local/state/claude-harness/telegram" \
  test --key first-install-test
```

Reuse the same key when checking the same test and recipient list. A confirmed
`sent` receipt includes that recipient's Telegram message ID; repeating that key
does not send it again. `test` checks every recipient in its saved list and
returns exit code 2 unless all deliveries are confirmed. If the configured
recipient list changes, use a new key for the new configuration test; reusing
the old key returns exit code 2 without sending to the newly added recipient.
`status` prints the configured recipient count and latest 20 delivery receipts.
Each receipt identifies its recipient by a SHA-256 `destination` fingerprint,
without printing the chat ID or token:

```bash
python3 lib/telegram_delivery.py \
  --config "$HOME/.config/claude-harness/telegram/config.json" \
  --state-dir "$HOME/.local/state/claude-harness/telegram" status
```

To queue a reviewed summary, save it as a private UTF-8 file and use `enqueue
--key reviewed:OCCURRENCE_ID:REVISION --text-file /ABSOLUTE/PRIVATE/summary.txt`.
Identify the source occurrence and distinguish verified facts from remaining
proposals in that text. This is a separate host-reviewed message, not permission
to mark the stored model report accepted. Then run `flush
--limit 5` with the same global options. The scheduler uses its persisted run ID
as the stable automatic-message key; do not reuse that key for reviewed advice.
Duplicate keys with changed text or a completely different recipient list are
rejected. Repeating a key after adding or removing some recipients retains its
original recipient snapshot. Existing outbox entries and receipts are not
rewritten when notification wording changes.
Messages are plain text, at most 4,000 UTF-16 units, with link previews disabled.
Long reports remain in the local run artifacts; send a concise summary and a
useful reference. This implementation does not upload source files or attachments.

Python callers use:

```python
from telegram_delivery import TelegramOutbox, configure

# Existing configure(config_path, token_path, single_chat_id) also remains valid.
configure(private_config_path, private_token_path,
          chat_ids=[first_private_chat_id, second_private_chat_id])

outbox = TelegramOutbox(private_state_dir, private_config_path)
outbox.enqueue(run_id, verified_summary)
receipts = outbox.flush(limit=5)
recipient_receipts = outbox.get(run_id, chat_id=first_private_chat_id)
```

`enqueue` returns the existing receipt dictionary for a single-recipient
notification. With multiple recipients it returns `{key, state, deliveries}`;
`deliveries` contains the independent receipt dictionaries. The aggregate state
is the common state when all recipients match, or `mixed` otherwise. `flush`,
`list` and `get` return lists of individual receipts. A flush limit counts
recipient deliveries, not logical notifications. Use `flush --key KEY --chat-id
PRIVATE_CHAT_ID` to limit an explicit flush to one existing recipient delivery.

The first enqueue atomically saves all configured recipients for that key.
Enqueue, send reservation, receipt and operator decisions persist separately.
An exclusive host lock prevents two processes from sending the same pending
delivery concurrently. Changing configuration never redirects old messages.
Adding a recipient applies to newly enqueued notifications only; it does not
copy retained or delivered notifications to that chat. Recurring services keep
their existing completion cursor. Send a separate, explicitly reviewed summary
with a new key when a new recipient needs historical context.

Removing a recipient leaves its history intact. Its pending deliveries become
`failed` with reason `destination_changed` when selected by a flush, while
deliveries to still-configured recipients continue independently.

## Retries and uncertain delivery

The transport uses verified HTTPS to `api.telegram.org` and an overall child
process deadline of 15 seconds by default (configurable by Python callers from
1 to 30 seconds). Tokens travel over private stdin, never command-line arguments.
No redirects, environment proxy routing, or paid broadcast mode are enabled.
Only a successful Telegram acknowledgement for the exact private chat selected
for that delivery is marked `sent`.

- A confirmed HTTP 429 rejection with a valid `retry_after` schedules another
  attempt after that delay and pauses the entire outbox until that time, even
  across process restarts. Later flushes perform it; there is no hidden sleep
  loop. The cooldown is shared because every recipient uses the same bot.
  Five attempts is the ceiling for each notification/recipient pair.
- A confirmed 4xx rejection is `failed`; correct the bot/destination before an
  explicit retry. Invalid 429 metadata fails instead of guessing a delay.
- Timeout, 5xx, malformed success, wrong-chat acknowledgement, or a crash after
  reserving the send is **`uncertain`**. Telegram may have delivered the message.
  The outbox never automatically resends it. This ends the current flush;
  later flushes can still send pending deliveries to the other recipients.

Telegram's [sendMessage API](https://core.telegram.org/bots/api#sendmessage)
returns a Message on success;
[ResponseParameters](https://core.telegram.org/bots/api#responseparameters)
defines the flood-control delay. There is no application idempotency key in this
method. Local deduplication cannot establish exactly-once delivery after a lost
network acknowledgement.

Inspect the actual private chat, then record the decision, with the same global
options as above:

```text
reconcile STABLE_RUN_ID --decision mark_sent --message-id OBSERVED_MESSAGE_ID
reconcile STABLE_RUN_ID --decision retry
reconcile STABLE_RUN_ID --decision abandon
```

For a notification with multiple recipients, add `--chat-id PRIVATE_CHAT_ID`.
An omitted selector is accepted only when the key identifies exactly one
delivery. Python callers use `reconcile(key, decision, message_id=None,
chat_id=private_chat_id)`. A reconciliation changes only the selected recipient.

`mark_sent` is an operator assertion with an observed message ID; the audit trail
distinguishes it from an API acknowledgement. Explicit `retry` retains the old
attempt count and can still duplicate a message if the inspection was wrong.
Only `failed` or `uncertain` notifications can be reconciled; the five-attempt
ceiling remains in force.

When the original delivery cannot be established, the host can instead send a
reviewed **new summary** that explicitly explains the old delivery is unknown.
After that summary receives an actual Telegram API acknowledgement, link the
old notices to it with the same global options:

```text
supersede ORIGINAL_KEY ANOTHER_ORIGINAL_KEY --replacement-key REVIEWED_SUMMARY_KEY
```

Add `--chat-id PRIVATE_CHAT_ID` when the replacement has multiple recipients
(`supersede(keys, replacement_key, chat_id=private_chat_id)` in Python).

This operator action makes no network request. It requires the replacement and
every original to target the same recipient, validates the whole batch before
changing anything, and is idempotent for the same mapping. Other recipients of
those keys remain unchanged. Originals become
`superseded`, never `sent`; their unknown-delivery events and attempt counters
remain, and status includes the replacement key and acknowledged message ID.
An operator-asserted `mark_sent` receipt cannot serve as the replacement's API
acknowledgement. This resolves notification follow-up without claiming the old
messages were lost or automatically replaying them. Read the replacement's
content before linking: the program cannot establish that a summary is complete.

## Disable, recover and back up

Repeat `configure` with `--disabled` to stop sending while retaining pending
messages. This changes only the Telegram configuration, not the scheduled task.
Stop the recurring task separately when execution should also stop. Reconfigure
without `--disabled` to resume. Disabling does not interrupt a send already in
progress in another process. Include the complete recipient list when disabling
or re-enabling delivery.

The first open of an existing outbox, including `status`, transactionally
upgrades its SQLite schema to track each recipient separately. Existing
destination fingerprints, states, attempts, events, supersessions and cooldown
remain intact; an interrupted `sending` record still becomes `uncertain`.
Stop older scheduler processes and back up the private state before upgrading.
Do not open the upgraded database with an older binary. A rollback requires the
matching pre-upgrade database/configuration and recurring-service state backup,
with the service stopped; replacing only a completion cursor can lose or replay
notifications.

Back up the entire private outbox directory with the service stopped, plus the
separate token/config files through your usual secret backup procedure. Keep
`outbox.sqlite3`; deleting it discards deduplication and audit history. On restart,
a retained `sending` record becomes `uncertain` for inspection. Do not erase the
database or invent a new key to bypass that state.
For recurring-service delivery, preserve the scheduler's `review-alerts`
directory and `delivery.cursor` in the same stopped-state backup. Deleting or
restoring only one part can lose the saved notice or its suppression history.

Common failures:

- **GitHub inventory needs attention:** one source-level notice explains why
  dependent reviews are deferred and includes an exact local inspection command.
  The same source and reason are not repeated on every timer tick or for every
  repository. A changed reason may produce a new notice. A successful refresh
  clears the incident silently; a later recurrence can notify again. Pending
  notice bytes and their delivery key survive restart or enqueue interruption.
  Keep the `source_health` and `source_notices` tables in the existing
  `review-alerts/journal.sqlite3` with the scheduler/outbox backup. Disabling the
  review factory intentionally does not generate this warning.

- **Cannot read private input:** check the exact path, ownership, mode `600`, and
  that it is a regular file. Re-create the token outside the repository if needed.
- **403:** start/unblock the bot in the intended private chat; verify that the bot
  and chat ID match. Never fall back to an unrelated group.
- **Delivery is busy:** another flush holds the lock. Inspect the active host
  service; retry the same operation after it completes.
- **Destination changed:** old pending content belongs to the original chat.
  Review and abandon it, then deliberately enqueue a new reviewed notification.
- **Uncertain after timeout:** inspect Telegram before any explicit retry. A
  longer timeout for future sends does not prove whether the old send arrived.

`tests/test_telegram_delivery.py` verifies durable deduplication, restart and
crash recovery, bounded 429 retries, explicit reconciliation, destination binding,
recipient snapshots, partial failures, atomic migration/rollback, secret
redaction, locking and private-file validation using synthetic transport
receipts. Those tests do not demonstrate real Telegram availability or delivery.
The CLI also rejects invocations from delegated worker environments; the host
owns notification policy and credentials.

Recurring GitHub jobs enqueue star, fork and follower changes individually before
the overall summary. Each notice has a stable occurrence/event digest, preserving
those events even when the general summary is shortened. Pending notices survive
partial enqueue or delivery failures and drain across later service ticks.
For separate inventory and mutation schedules, use the host-owned
`notification_scope: "actions_only"` on the mutation task to avoid delivering the
same observations twice. Action results, blockers, errors and uncertain outcomes
remain eligible; the inventory task keeps the default `all` scope.

Social changes retained by an earlier attempt are included even when a later
retry reports no changes. Identical events within that occurrence are sent once;
the completion summary describes the final outcome without turning a failed
attempt into a claimed success.
