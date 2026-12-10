# Service profiles, configuration, and verified access

The harness services MCP server supplies bounded API operations using explicitly
selected local credentials. `services` publishes 14 read/diagnostic tools.
`services-write` adds five write tools. The `full` profile includes only the
service read catalog; service MCP writes require the separate profile and a
task authorizing the particular target and change. `full` also contains general
workspace Bash access, so its service catalog is not a sandbox against all
possible external writes. No Terraform infrastructure mutation or IRC connection
tool exists in the services adapter.

The shared definitions live in `lib/service_profiles.py`. The runner and setup
use these definitions so that MCP configurations and exact tool allowlists stay
in agreement. `bin/harness profiles` is the authoritative launch-time list.

## Pending connections: requirements and current limits

The local status check on 2026-10-02 reported Slack, Confluence, Terraform,
Telegram, and IRC as `unconfigured`. This describes the harness configuration,
not whether the operator already has accounts. Existing browser logins, desktop
application sessions, and Codex connector authorization are not imported.

Four of these services have implemented API adapters awaiting configuration and
live access verification. **IRC has only a local prerequisite checker: account
configuration alone will not enable an IRC connection.**

### Slack

Required inputs are an explicitly selected Slack app credential with permissions
for the intended operations and access to the selected conversations. Configure
the official API base and credential reference; `team_id` can pin the workspace,
and `channel_ids` can restrict read access and must be nonempty for sending.

Implemented operations are channel information, one page of recent messages,
one page of thread replies, and separately enabled text sending. Conversation
access depends on token type, permissions, and membership. Workspace-wide
search, attachment downloads, and automatic OAuth token refresh are not
implemented. This connection can support summarizing a selected channel or
thread once its actual read access has been verified.

### Confluence

Required inputs are the exact site/API base, deployment type (`cloud` or
`data_center`), a supported credential, and the intended spaces. Cloud Basic
authentication also needs the account email; the API base must match the token
type. Configure `space_keys` to restrict reads; a nonempty list is required for
page updates.

Implemented operations are reading a page, searching within a selected space,
and separately enabled page replacement with an expected-version check. The
write operation replaces the complete body with escaped plain-text paragraphs;
it is not a rich-layout editor or a partial content patch. Attachments are not
fetched. A connection can support answering questions from selected internal
documentation, subject to verified page and space access.

### HCP Terraform or Terraform Enterprise

Required inputs are the exact API hostname/base, a matching credential, and the
intended organization and workspaces. `organizations` and `workspace_names`
can restrict those targets. An explicitly selected Terraform CLI credential
source can be reused for its exact configured hostname.

Implemented operations return workspace metadata, workspace lists, run lists,
and details of a selected run. There are no operations for starting plan/apply,
changing infrastructure, or fetching state, variables, plan JSON, or logs. This
connection is for HCP Terraform or Terraform Enterprise metadata; it is not
required merely to use local Terraform files. A user identity probe can fail
for a team token that still has workspace access, so target access requires
its own check.

### Telegram

Required inputs are a Telegram bot token and exact numeric `chat_ids` for the
intended targets. Both chat information and sending require an allowlisted ID.
The adapter uses the official Bot API and does not log into a personal account.

Implemented operations are bot identity verification, selected chat metadata,
and separately enabled text sending. Personal conversations, message history,
update polling, and webhook management are not implemented. A bot connection
can support an explicitly requested notification; it does not provide access
to the operator's Telegram inbox. A personal-account/history workflow would
require a separate receiving client and authorization flow.

### IRC

The prerequisite checker accepts an explicit server, direct-TLS port, nickname,
SASL PLAIN username, and credential reference. It checks only local fields and
credential availability. It does not connect, authenticate, join channels,
read history, or send messages.

A usable IRC integration therefore needs connection code as well as an account:
TLS verification, SASL negotiation, an authorized server/channel scope, and
explicit read/send operations. History would additionally require a selected
server, bouncer, or log source that provides it. The current checker never
establishes authenticated access.

### Connection sequence and credential handling

1. Select the intended service, host/account, and exact task targets. Save their
   nonsecret settings using `bin/services configure SERVICE --from-file PATH`;
   the input is one service object, and other configured services are preserved.
2. Bind an explicit credential source: macOS Keychain, a named environment
   variable, or the supported host-specific Terraform CLI source. The private
   `.state/services.json` file stores the reference, not an inline token.
3. Check local configuration, then run `bin/services status SERVICE --probe`
   for one of the four implemented network adapters. IRC has no network probe.
4. Verify a read against the exact intended channel, page, workspace, or chat.
   Identity success alone does not prove target access. Expose write tools only
   for a task that authorizes the particular destination and change.

For example, after saving the Slack service settings, run the following in an
interactive terminal from the harness directory:

```bash
bin/services credential slack --account work
bin/services status slack --probe
```

The credential command prompts without echo and stores the token in the
dedicated Keychain item. Do not put a token in a task prompt or command-line
argument. This example verifies identity only; it does not read a conversation
or send a message. Expiring credentials must be renewed through their selected
source because these adapters do not implement OAuth refresh exchanges.

Field schemas and operation details are in [Workplace APIs](WORK_SERVICES.md)
for Slack, Confluence, and Terraform, and [Messaging](MESSAGING.md) for Telegram
and IRC. The following sections describe the shared configuration and checks.

## Check readiness without reading workplace content

Run these commands from the harness directory:

```bash
bin/services status
bin/services status github
integrations/services-mcp check
bin/doctor --profile services
```

These commands are offline with respect to service APIs. They inspect only
explicit service configuration, CLI availability, and configured credential
references. An environment reference checks that named variable. A Terraform
CLI reference checks the selected hostname's standard credential source.
Keychain references remain unknown until an explicitly selected probe, avoiding
an unexpected Keychain authorization prompt during ordinary diagnostics.

`compatible` and `catalog_ready` describe the adapter, while `config_valid`
describes the private configuration file. These fields do not establish account
authentication. An entirely unconfigured adapter can be compatible.
`local_prerequisites_present` is only a per-service prerequisite check. The
offline summary always reports `authentication_verified:false` and
`network_used:false`; it does not preserve a previous probe as fresh evidence.
Per-service `read_access_verified` and `write_access_verified` remain false
after an identity probe because access to an actual task target has not been
tested. IRC explicitly reports that its connection adapter is not implemented.

The worker can obtain the same summary with `services_status {}`. For example:

```bash
bin/harness run --profile services \
  --only-tools mcp__services__services_status \
  --prompt 'Call services_status once. Report the configured service prerequisites and what remains unverified. Do not claim authenticated resource access from this offline summary.'
```

The status tool never lists repositories, searches pages, reads conversations,
or sends messages. It returns configured hostnames and scope counts rather than
credential values or an account inventory.

## Verify exactly one account

After choosing the intended configured service, run a separate identity probe:

```bash
bin/services status github --probe
bin/services status gitlab --probe
```

Each command targets its configured hostname and account pin. `status --probe`
without a service is rejected: diagnostics never fan out across all accounts.
The selected probe exits 0 only when it verifies identity, and exits 1 if it
cannot. Invalid local setup or command use exits 2. A failed Terraform or
Confluence identity probe may reflect identity-endpoint permissions rather than
failure of every possible resource request.

The fixed probe operations are GitHub/GitLab `GET /user`, Slack `auth.test`,
Confluence current user, Terraform account details, and Telegram `getMe`.
IRC has no network probe. `github_status` and `gitlab_status` MCP tools always
perform their identity checks; the other network-capable service status tools
require `probe:true`. Use the generic `services_status` for an entirely offline
worker check.

Identity success confirms the selected host/account at that moment. A later
task must still read or verify its exact repository, page, channel, workspace,
or chat. A successful write receipt likewise does not prove a recipient read
a message or that the task's other acceptance conditions hold.

## Configure exact targets without inline credentials

Configuration defaults to `.state/services.json`, with schema version 1 and a
`services` object. `HARNESS_SERVICES_CONFIG` selects a different absolute or
caller-relative path; prefer an absolute path when launching from other working
directories. The file must be a regular file owned by the current user and have
no group/other permissions (`chmod 600`). The writer creates it atomically with
private permissions and refuses a symlink or foreign-owned destination.

An example complete file, with operator-selected values, is:

```json
{
  "schema_version": 1,
  "services": {
    "github": {
      "host": "github.com",
      "account": "YOUR_SELECTED_LOGIN",
      "repositories": ["YOUR_OWNER/YOUR_REPOSITORY"]
    },
    "gitlab": {
      "host": "gitlab.example.com",
      "account": "YOUR_SELECTED_LOGIN",
      "projects": ["YOUR_GROUP/YOUR_PROJECT"]
    }
  }
}
```

Alternatively, save only one service object to a secrets-free JSON file and use:

```bash
bin/services configure github --from-file /absolute/path/github-service.json
```

The command replaces that service object and preserves other service entries.
Do not pass the complete configuration document as the service object. Unknown
fields and inline tokens are rejected. Partial objects can be saved while
setting up a connection; the readiness summary identifies incomplete service
requirements. Any service can be disabled with `"enabled": false`.

GitHub/GitLab hostnames must be selected explicitly. The CLI's current account
is checked against the optional configured account pin on every operation;
writes require a pin. The adapter does not switch accounts. An optional
repository/project allowlist restricts both reads and writes, including an empty
list that denies all targets. Writes require a nonempty allowlist. Without a
list, reads still require an exact task-supplied repository/project identifier.
GitHub identifiers are compared case-insensitively; GitLab identifiers retain
their configured spelling.

Other service bindings are:

- Slack: the fixed official API URL, optional workspace `team_id`, and optional
  `channel_ids` for reads; a nonempty channel list is required for sending.
- Confluence: exact HTTPS site/base path and deployment type, with optional
  `space_keys` for reads and a nonempty space list for page replacement.
- Terraform: exact HTTPS API hostname and path, optional `organizations` and
  `workspace_names`; workspace names are scoped as `organization/workspace`.
- Telegram: fixed official Bot API URL and exact numeric `chat_ids` for both
  chat metadata and sending. Personal-account history is not implemented.
- IRC: explicit offline TLS/SASL prerequisites only.

See [Git hosting](GIT_HOSTS.md), [Workplace APIs](WORK_SERVICES.md), and
[Messaging](MESSAGING.md) for supported operations and service-specific fields.

## Credential sources and login

Git hosting uses the installed official `gh` or `glab` command with its normal
selected-host authentication. The harness never extracts or copies those CLI
tokens. Existing CLI environment credentials retain their documented precedence;
they can override stored login. GitLab environment tokens naming a different
host are rejected before dispatch. A login or account switch must be performed
for the selected host in the operator's terminal.

```bash
bin/services login github
bin/services login gitlab
```

These operator-only commands launch the provider login for the configured host
and require an interactive terminal. If the provider CLI fails or is interrupted,
the wrapper exits with status 1 and retains the provider's original
`login_exit_code` in its JSON result. A successful login command still leaves
`authenticated` unverified; check the selected service afterward with
`bin/services status SERVICE --probe`.

Slack, Confluence, Terraform, Telegram, and IRC use explicit references. An
environment reference stores only a variable name:

```bash
bin/services credential slack --env HARNESS_SLACK_TOKEN
```

The variable must already exist in the environment that starts the server.
Changing another terminal's environment cannot update a running process. The
private reference file, dedicated Keychain item, and selected Terraform CLI
credential file are read afresh by each tool worker. Environment values are
inherited from the server when each worker starts.

To store a credential in a dedicated macOS Keychain item, run the following in
an unlogged interactive terminal; it prompts with echo disabled:

```bash
bin/services credential slack --account work
```

The stored reference contains only `kind`, dedicated `claude-harness/SERVICE`
item name, and account alias. The secret is passed to Security.framework rather
than a command-line argument. Status checks do not enumerate Keychain items or
inspect other application sessions.

Terraform can use `{"kind":"terraform_cli","host":"app.terraform.io"}`.
That hostname must match the configured API URL. The adapter checks the standard
host-specific `TF_TOKEN_...` variable, then exactly that host's entry in
`~/.terraform.d/credentials.tfrc.json`. It does not execute credential helpers
or infer another host. `bin/services login terraform` invokes the official
interactive login for the configured hostname.

Token refresh is source-specific. A replaced credential is read on the next
request, but the adapters do not implement OAuth refresh exchanges or import
Codex connectors, browser cookies, or personal messaging sessions.

## Tool boundary and failure handling

The read catalog is `services_status`, `github_status`, `github_read`,
`gitlab_status`, `gitlab_read`, `slack_status`, `slack_read`,
`confluence_status`, `confluence_read`, `terraform_status`, `terraform_read`,
`telegram_status`, `telegram_read`, and `irc_status`. Claude tool names use the
`mcp__services__` prefix. The separate write additions are `github_write`,
`gitlab_write`, `slack_send`, `confluence_update_page`, and `telegram_send`.
Use `--only-tools` to restrict a real task to its exact required tools.

The MCP server itself rejects writes in read mode. Every tool call reloads local
configuration and runs in a bounded child process, with its own known import
path independent of task workdir. Input writing and output reading are bounded
concurrently: a child that refuses stdin cannot escape the request timeout.
Temporary nonblocking-pipe backpressure preserves the pending bytes and the
original deadline while output continues to drain. Retrying a local pipe write
does not launch another worker or repeat a service API request.
Requests are capped at 300 KiB and worker output at 2 MiB; adapters impose smaller
operation-specific limits. Raw CLI errors and token-bearing URLs are suppressed.

The shared HTTP adapter verifies declared response lengths, including when a
truncated prefix happens to be valid JSON. It checks its 30-second operation
budget between incremental body reads and retains the socket timeout for
`Connection: close` responses. This is not a hard deadline for DNS, TLS or header
processing; the outer service worker has a separate 55-second request bound.
Incomplete responses are failures, with `retrySafe:false` for writes, and all
owned response resources are closed.

No adapter retries writes automatically. A network timeout or unusable receipt
can follow an accepted write. Preserve the failure and inspect the exact target
before deciding whether to retry. `retrySafe:false` forbids treating a missing
success report as permission to send again. Service permissions and user task
authorization remain required even when a write tool is available.

## Validation recorded on 2026-10-02

The local contract checks passed: 16 service-profile tests, 13 Git-host tests,
21 workplace-service tests, and 15 messaging tests. They include a real stdio
MCP handshake/catalog/offline status call, read-mode write rejection, fresh
configuration loading, explicit selected-service probes, target-list enforcement
before network calls, malformed credential handling, and subprocess backpressure
and timeout tests. Service responses in these tests are mocked; they do not
establish remote account permissions.

Separate live `bin/services status github --probe` and
`bin/services status gitlab --probe` calls succeeded against the preexisting
configured hosts and pinned accounts using the normal installed CLI sessions.
Only identity endpoints were called. No configuration/account change was made,
and no repository, page, conversation, Terraform workspace, or external write
was exercised. Specific private host/account identifiers remain local.

Slack, Confluence, Terraform, Telegram, and IRC were unconfigured in the local
summary. Their live authentication, target access, and task completion remain
unverified. A service catalog passing tests is not evidence that these
connections are ready for real work.

To rerun the contract checks using the installed FCC interpreter:

```bash
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_service_profiles.py'
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_git_hosts.py'
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_work_services.py'
~/.local/share/uv/tools/free-claude-code/bin/python -m unittest discover -s tests -p 'test_messaging.py'
```
