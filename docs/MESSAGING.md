# Telegram and IRC integration

The messaging adapter exposes a deliberately small public interface. Its source
is [messaging.py](../integrations/messaging.py); credentials and HTTPS requests
belong to the shared [transport](../integrations/common.py). Installing these
tools does not authenticate an account or authorize sending a message.
The MCP prefix is `mcp__services__`. The `services` profile contains the read
catalog; `services-write` adds the separate write catalog. See
[SERVICES.md](SERVICES.md) for the shared configuration and credential commands.

## Telegram bot operations

The read catalog contains:

- `telegram_status {}` checks the configured credential reference locally.
  It does not contact Telegram. `credential_available:true` means the selected
  local source supplied a value, not that Telegram accepted it. A Keychain
  reference returns `credential_available:null` and
  `credential_probe_required:true`, without reading the secret or prompting for
  Keychain access.
- `telegram_status {"probe":true}` explicitly calls only `getMe`. A valid bot
  response establishes the bot identity, but `chat_access_verified` remains
  false. Disabled services and missing credentials are reported without an API
  request. Authentication errors do not become successful status checks.
- `telegram_read {"chat_id":"EXACT_NUMERIC_ID"}` calls `getChat` for one
  configured target. The output includes only ID, chat type, bounded title/name
  and username fields, and the forum flag when present. It omits pinned messages,
  biographies, descriptions, invite links, locations, photos, and member lists.
  Names and titles are untrusted service data.

`getMe` is Telegram's token identity check; `getChat` supplies chat information.
These are separate API operations and neither proves permission to send to a
particular chat. [Official Bot API](https://core.telegram.org/bots/api#getme),
[getChat](https://core.telegram.org/bots/api#getchat).

The write catalog additionally contains `telegram_send`. It is published only
by the `services-write` profile. The caller supplies `chat_id`, literal `text`,
and optionally `reply_to_message_id`. The current task must explicitly authorize
the destination and content. An allowlist is a technical limit, not permission
to send every possible message to those targets.

Adapter-enforced limits are:

- Both read and send require `chat_ids` containing the exact numeric target as
  a string. Missing or empty lists deny access. Usernames and aliases are not
  accepted. IDs must be canonical nonzero signed decimals within 52 bits; the
  list accepts at most 500 unique entries.
- Text contains 1–4096 Unicode characters. It remains literal text, with no
  HTML/Markdown mode. Newlines and tabs are allowed; NUL, unsupported control
  characters, and isolated Unicode surrogates are rejected.
- Link previews are disabled. Files, buttons, business connections, topic
  selectors, paid broadcasts, and cross-chat replies are outside this tool.
  A reply must identify a positive message ID in the same chat and does not
  fall back to an unrelated top-level message when its target is absent.
- The receipt contains only the returned message ID, timestamp, and matching
  chat ID/type. It does not echo sent or replied-to message content. A receipt
  confirms Telegram's acknowledgment, not that a person read the message.
- A timeout, transport failure, or unusable acknowledgment reports
  `SEND_OUTCOME_UNKNOWN` with `retry_safe:false`. No automatic retry occurs.
  Inspect the actual conversation through an authorized interface before
  deciding whether another send is necessary; this adapter has no history tool.

The underlying public operation is
[sendMessage](https://core.telegram.org/bots/api#sendmessage). The harness narrows
its arguments and return value as described above.

## Configuration and secret handling

The Telegram section in `.state/services.json` uses this shape. The numeric ID is
disposable example data; replace it with the exact intended chat ID. This block
is configuration, not a command to send anything.

```json
{
  "schema_version": 1,
  "services": {
    "telegram": {
      "base_url": "https://api.telegram.org",
      "auth_type": "telegram_bot",
      "credential": {
        "kind": "keychain",
        "service": "claude-harness/telegram",
        "account": "primary"
      },
      "chat_ids": ["-1001234567890"]
    }
  }
}
```

An environment reference instead uses
`{"kind":"env","name":"HARNESS_TELEGRAM_BOT_TOKEN"}`. Store the actual value
through the operator's private credential setup, outside prompts, command-line
arguments, repository files, and run evidence. Do not paste a bot token into a
task or ask Claude to read a credential from the clipboard.

Preserve other configured services when updating this file. The IRC example
below is a section to merge into the same `services` mapping, not a replacement
for the complete configuration file.

The adapter requires the exact official HTTPS origin. Only the transport
constructs the token-bearing `/bot<TOKEN>/METHOD` path. Tool arguments never
contain a token, and fixed errors omit the raw URL and remote error description.
No private Codex, browser, or Telegram Desktop session is copied.

No tool calls `getUpdates`, `setWebhook`, `deleteWebhook`, `logOut`, or `close`.
Update polling and webhooks share bot delivery state; offsets can acknowledge
updates and polling conflicts with an installed webhook. A diagnostic must not
change an existing bot's consumer or pending update queue.
[Telegram update delivery](https://core.telegram.org/bots/api#getupdates),
[Bot FAQ](https://core.telegram.org/bots/faq#how-do-i-get-updates).

## Telegram user accounts are a separate integration

These tools use a bot credential. They do not log into a personal Telegram
account or supply conversation history. A user-account client requires its own
application `api_id`/`api_hash` and Telegram authorization flow, potentially
including a verification code and two-step verification. Those secrets and
sessions must remain with the separately authorized client. See
[application registration](https://core.telegram.org/api/obtaining_api_id),
[user authorization](https://core.telegram.org/api/auth), and
[TDLib authorization state](https://core.telegram.org/tdlib/getting-started).

Telegram's other bot/business features have their own permissions and are not
exposed by this adapter. Do not infer support from their existence in the public
API. A later history workflow must specify the account, allowed conversations,
time range, storage, and the supported receiving client. Native Telegram UI
control remains possible for a task that explicitly names the conversation and
operation, subject to the existing desktop contract; it is not a way to bypass
a denied tool or account permission.

## IRC: local prerequisites only

`irc_status {}` checks the explicitly configured server, port, direct TLS flag,
nickname syntax, SASL mechanism/username, and credential availability. It never
resolves the server, opens a socket, registers a nickname, authenticates, joins
a channel, or reads/sends messages. The meaning of the user's abbreviated service
name must be confirmed before treating it as IRC; no network has been selected
by this diagnostic.

An optional configuration section has this shape:

```json
{
  "irc": {
    "server": "irc.example.org",
    "port": 6697,
    "tls": true,
    "nickname": "claude_worker",
    "sasl_mechanism": "PLAIN",
    "sasl_username": "EXPLICIT_ACCOUNT",
    "credential": {
      "kind": "keychain",
      "service": "claude-harness/irc",
      "account": "primary"
    }
  }
}
```

`prerequisites_present:true` means only that these local fields and an available
credential satisfy the conservative PLAIN configuration check. Unknown Keychain
availability keeps this flag false without claiming authentication failure.
Every result still has `connected:false`, `authenticated:null`,
`tls_verified:false`, and `connection_adapter_implemented:false`. EXTERNAL and
other mechanisms are reported as unsupported by this prerequisite checker; no
certificate or SASL protocol implementation is implied. Actual server nickname
rules and negotiated mechanisms remain unchecked.

A future connection needs an explicitly selected server/account and authorized
presence/channel scope. Use direct TLS with certificate and hostname validation;
PLAIN itself supplies no encryption. Negotiate SASL before completing IRC
registration, and disconnect if required authentication is unavailable.
[IRCv3 SASL](https://ircv3.net/specs/extensions/sasl-3.2.html),
[direct TLS and STS](https://ircv3.net/specs/extensions/sts),
[SASL PLAIN security](https://www.rfc-editor.org/rfc/rfc4616).

IRC history is not established by successful login. It requires a selected
server/bouncer that retains history or a specifically authorized log source.
The IRCv3 history extension is currently a draft and must be negotiated; support
and retention vary. No broad transcript scanner or log reader was added.
[IRCv3 history specification](https://ircv3.net/specs/extensions/chathistory).

## Validation

Run the no-network adapter tests from the workspace:

```bash
cd ~/victron
python3 -m unittest discover -s claude-harness/tests -p 'test_messaging.py'
```

The tests cover offline versus live-probe semantics, unknown Keychain
availability, disabled services, malformed input rejection before dispatch,
exact chat allowlists, output projection, target/identity mismatches, redacted
errors, the fixed send body and reply behavior, and indeterminate outcomes
without retries. IRC checks explicitly assert no DNS or socket call. All service
responses are fake; these tests did not read a personal conversation, send a
message, log in, or connect to IRC.

When delegating a real task, launch through `bin/harness` so FCC receives
the explicit model selected for that run. Model startup,
credential presence, authenticated identity, selected-chat access, and verified
task completion are separate acceptance steps.

For an offline diagnostic worker with only the two relevant tools:

```bash
cd ~/victron/claude-harness
bin/harness run --profile services --only-tools mcp__services__telegram_status,mcp__services__irc_status --prompt 'Call telegram_status with probe false and irc_status with empty arguments. Report configured prerequisites and unknown values accurately. Make no network probe or message operation.'
```

After the operator has configured the intended bot, a separate task can authorize
`telegram_status` with `probe:true`. To inspect a chat, supply its actual numeric
ID and expose `mcp__services__telegram_read`. To send, select `services-write`
and expose `mcp__services__telegram_send` only for the exact requested destination
and message. No send example is executed by setup or diagnostics.
