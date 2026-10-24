# Telegram result delivery

The host can deliver a compact task result to **your private Telegram chat**.
Delivery is separate from execution and acceptance: a Telegram acknowledgement
does not prove that a model's answer is correct, tests passed, or a PR merged.
The scheduler supplies the host-owned task status and a safe occurrence reference when available; it
must not forward raw worker transcripts, credentials, or private source files.

Automatic model-report notifications do not publish the model's narrative,
even when it is labeled unverified or claims to be accepted. For compact GitHub
triage, the notice contains only host-recomputed sample counts, scanning
availability, scope, and a reminder that the draft needs separate review. If
those facts cannot be verified, the notice only reports that the draft was
retained and requires review. A failed run without an attached draft does not
claim that a report exists. The full model report remains in the local run
record, unchanged. A successful task status means that the bounded task completed;
it does not mean the repository is healthy or that the draft is correct.

To inspect an occurrence, use `harness-schedule --state-dir
/ABSOLUTE/PRIVATE/schedules runs --limit 20` or the corresponding local run
artifacts. Host-generated GitHub maintenance and social-change notices keep
their existing content. Independently reviewed advice can be sent separately
using the explicit reviewed-summary workflow below.

`lib/telegram_delivery.py` uses Python's standard library. The token remains in
a private file, outside worker inputs and Git. The outbox stores a summary and
delivery receipts in SQLite. It adds no model startup context or JavaScript.

## Set up a destination

1. Create a bot with Telegram's official [@BotFather](https://t.me/BotFather),
   or select a bot you already control. Start a private conversation with it.
2. Confirm the numeric **private chat ID** belongs to you. Do not substitute an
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

The example ID is a placeholder. Configuration and token files must be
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

Reuse the same key when checking the same test. A confirmed `sent` receipt
includes the Telegram message ID; repeating that key does not send it again.
`test` returns exit code 2 when delivery is not confirmed. `status` prints
redacted configuration status and the latest 20 delivery receipts:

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
Duplicate keys with changed text or destinations are rejected. Existing outbox
entries and receipts are not rewritten when notification wording changes.
Messages are plain text, at most 4,000 UTF-16 units, with link previews disabled.
Long reports remain in the local run artifacts; send a concise summary and a
useful reference. This implementation does not upload source files or attachments.

Python callers use:

```python
from telegram_delivery import TelegramOutbox

outbox = TelegramOutbox(private_state_dir, private_config_path)
outbox.enqueue(run_id, verified_summary)
receipts = outbox.flush(limit=5)
```

Enqueue, send reservation, receipt and operator decisions persist separately.
An exclusive host lock prevents two processes from sending the same pending
notification concurrently. The outbox binds each queued message to the
configured recipient; changing the recipient does not redirect old messages.

## Retries and uncertain delivery

The transport uses verified HTTPS to `api.telegram.org` and an overall child
process deadline of 15 seconds by default (configurable by Python callers from
1 to 30 seconds). Tokens travel over private stdin, never command-line arguments.
No redirects, environment proxy routing, or paid broadcast mode are enabled.
Only a successful Telegram acknowledgement for the configured private chat is
marked `sent`.

- A confirmed HTTP 429 rejection with a valid `retry_after` schedules another
  attempt after that delay and pauses the entire outbox until that time, even
  across process restarts. Later flushes perform it; there is no hidden sleep
  loop. Five attempts is the per-notification ceiling.
- A confirmed 4xx rejection is `failed`; correct the bot/destination before an
  explicit retry. Invalid 429 metadata fails instead of guessing a delay.
- Timeout, 5xx, malformed success, wrong-chat acknowledgement, or a crash after
  reserving the send is **`uncertain`**. Telegram may have delivered the message.
  The outbox never automatically resends it.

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

This operator action makes no network request. It requires the replacement and
every original to target the same recipient, validates the whole batch before
changing anything, and is idempotent for the same mapping. Originals become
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
progress in another process.

Back up the entire private outbox directory with the service stopped, plus the
separate token/config files through your usual secret backup procedure. Keep
`outbox.sqlite3`; deleting it discards deduplication and audit history. On restart,
a retained `sending` record becomes `uncertain` for inspection. Do not erase the
database or invent a new key to bypass that state.

Common failures:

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
secret redaction, locking and private-file validation using synthetic transport
receipts. Those tests do not demonstrate real Telegram availability or delivery.
The CLI also rejects invocations from delegated worker environments; the host
owns notification policy and credentials.

Recurring GitHub jobs enqueue star, fork and follower changes individually before
the overall summary. Each notice has a stable occurrence/event digest, preserving
those events even when the general summary is shortened. Pending notices survive
partial enqueue or delivery failures and drain across later service ticks.

Social changes retained by an earlier attempt are included even when a later
retry reports no changes. Identical events within that occurrence are sent once;
the completion summary describes the final outcome without turning a failed
attempt into a claimed success.
