# Slack, Confluence, and HCP Terraform

These local adapters expose bounded workplace operations through the harness services MCP server. The `services` profile contains read tools; `services-write` separately enables the two write tools described below. Tool names in Claude are prefixed with `mcp__services__`. General configuration and credential setup are in [Services](SERVICES.md).

The adapters do not reuse Codex connector sessions, inspect browser profiles, or extract browser cookies. Every API request obtains its credential from the explicitly configured local reference. A connected Codex app and a configured Claude harness adapter are separate connections.

## Authentication state and dynamic credentials

Each service has a `*_status` tool accepting `{ "probe": false }` by default. This checks local configuration and credential availability without making an API request. `ready: false` is expected until a probe succeeds. `state` distinguishes an unconfigured service, an unconfigured credential, a missing credential, an available but unverified credential, and a failed probe.

Keychain references report availability as unknown during an offline check, because retrieving a secret may open a macOS authorization prompt. `probe: true` resolves that reference and attempts an identity-only API request. A successful probe sets `ready: true` and `verified: true`, but leaves `read_scope_verified: false`: identity access does not establish channel, page, or workspace permissions.

The shared broker supports these explicit references:

```json
{"kind":"env","name":"SLACK_TOKEN"}
```

```json
{"kind":"keychain","service":"claude-harness/slack","account":"work"}
```

```json
{"kind":"terraform_cli","host":"app.terraform.io"}
```

The Terraform CLI reference first uses the documented environment variable for that exact host, then the exact host's entry in `~/.terraform.d/credentials.tfrc.json`. It does not enumerate other hosts or execute credential-helper programs. The reference hostname must equal the configured API hostname.

Dynamic resolution means that a changed environment, replaced Keychain item, or refreshed CLI credential is read on the next request. It does **not** turn an expiring API token into a renewable OAuth session. These adapters do not store refresh tokens, run OAuth token exchanges, or silently fall back to another account.

## Slack

Configure the exact base URL `https://slack.com/api`, `auth_type: "bearer"`, and one explicit credential reference. Optional `team_id` binds calls to an expected workspace; each read or send then checks `auth.test` first. Optional `channel_ids` limits read targets and is mandatory for sending.

A service entry in `.state/services.json` can look like this, with real nonsecret IDs substituted by the operator:

```json
{
  "base_url": "https://slack.com/api",
  "auth_type": "bearer",
  "credential": {"kind":"keychain","service":"claude-harness/slack","account":"work"},
  "team_id": "T0123456789",
  "channel_ids": ["C0123456789"]
}
```

`slack_status` with `probe: true` calls only `POST /auth.test` and returns a small workspace/user identity summary. Slack documents this method as an authentication and identity check with no required scopes. It does not read chat history. [Slack auth.test](https://docs.slack.dev/reference/methods/auth.test/)

`slack_read` supports three operations:

- `channel_info`: requires `channel`; returns selected channel metadata, topic, and purpose.
- `history`: requires `channel`; accepts `limit` and `cursor` for one page of recent messages.
- `thread`: requires `channel` and `thread_ts`; accepts `limit` and `cursor` for one page of replies.

The default limit is 20 and the maximum is 50. A channel must be an explicit Slack ID. Message text is capped at 4,000 characters per item and 24,000 characters across the result; truncation is explicit. Files, attachments, profile objects, and unrelated response fields are omitted. The adapter never follows a cursor automatically or searches the whole workspace.

```json
{"operation":"history","channel":"C0123456789","limit":10}
```

An app token must have the relevant conversation scopes and access to the selected conversation. History access depends on token type, membership, and the appropriate `*:history` scope; service rate limits also apply even when the requested local limit is higher. [Slack conversations.history](https://docs.slack.dev/reference/methods/conversations.history/)

For an OAuth-managed connection, use Slack's official MCP integration through an OAuth-capable client and the approved app installation flow. Slack publishes OAuth discovery metadata and requires eligible internal or Marketplace apps; organization restrictions still apply. This is a separate connection from the local API adapter. [Slack MCP authentication](https://docs.slack.dev/ai/slack-mcp-server)

For a custom OAuth app using token rotation, Slack supplies expiring access tokens and rotating refresh tokens. Renewal requires the app's OAuth credentials and the documented refresh-token exchange; replacing a token in the configured local source is supported here, but performing that exchange is not implemented by this adapter. [Slack token rotation](https://docs.slack.dev/authentication/using-token-rotation)

## Confluence

Configure an exact HTTPS base URL, an explicit `deployment` of `cloud` or `data_center`, and the selected authentication reference. Cloud bases include `/wiki`; Data Center bases include any installation context path. The adapter does not infer a site from browser sessions, email addresses, or an account name.

Confluence Cloud can use an Atlassian email plus an API token with `auth_type: "basic"` and `username` set to that email. Bearer authentication is appropriate for a supported OAuth access token. Scoped Cloud API tokens use Atlassian's gateway URL with the exact cloud ID, such as the documented `/ex/confluence/{cloudId}/wiki` prefix; use the URL required by the token you actually created. [Cloud basic authentication](https://developer.atlassian.com/cloud/confluence/basic-auth-for-rest-apis/), [scoped API token URLs](https://support.atlassian.com/confluence/kb/scoped-api-tokens-in-confluence-cloud/)

For Data Center, a supported personal access token is sent as a bearer token. Its lifetime and permissions are controlled by the Confluence installation. A PAT is not automatically refreshable by this adapter. [Data Center personal access tokens](https://confluence.atlassian.com/enterprise/using-personal-access-tokens-1026032365.html)

`confluence_status` with `probe: true` requests only `/rest/api/user/current` and rejects an anonymous response. The identity endpoint requires its own user-read permission or scope, so a failed identity probe can coexist with access to a particular page. [Current-user API](https://developer.atlassian.com/cloud/confluence/rest/v1/api-group-users/#api-wiki-rest-api-user-current-get)

`confluence_read` supports:

- `page`: requires a positive numeric `page_id`; accepts `space_key` and `max_chars`.
- `search`: requires `space_key` and a plain `query`; accepts `limit`, `cursor`, and `max_chars`.

`max_chars` defaults to 12,000 and is capped at 24,000. Search returns at most 50 results, default 20. The adapter constructs a fixed CQL expression for pages in the selected space, quoting the search phrase; callers cannot supply raw CQL. It returns selected metadata and inert extracted text, without fetching attachments or executing scripts, macros, or links. Search snippets and page markup are not a full rendering of a Confluence page.

Optional `space_keys` limits read targets and is mandatory for updates. When an allowlist exists, a page read must explicitly name its space; the adapter verifies page membership before fetching the body and rejects a body response indicating a changed space. Cloud uses the page and space APIs for this check, requiring their corresponding read scopes. [Cloud page API](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-page/), [Confluence search API](https://developer.atlassian.com/cloud/confluence/rest/v1/api-group-search/)

```json
{"operation":"page","page_id":"12345","space_key":"OPS","max_chars":12000}
```

For a managed interactive connection, Atlassian's official Rovo MCP server supports OAuth 2.1 browser consent, subject to organization policy. An OAuth-capable client owns its authorization session and credential renewal. The local adapter does not import that client's stored tokens. [Rovo MCP authentication](https://developer.atlassian.com/cloud/rovo-mcp/guides/authentication-and-authorization/)

A separately implemented Confluence Cloud 3LO app can request offline access and use Atlassian's documented rotating refresh tokens. Such an app needs its own consent, client configuration, and secure token lifecycle. Those token exchanges are not part of these local read/write adapters. [Confluence OAuth 2.0 3LO](https://developer.atlassian.com/cloud/confluence/oauth-2-3lo-apps/)

## HCP Terraform

Configure the exact API base, normally `https://app.terraform.io/api/v2`, with bearer authentication. A Terraform Enterprise deployment needs its own explicit HTTPS host and matching credential. Use `organizations` to restrict organization names and optional `workspace_names` entries in `organization/workspace` form to restrict workspace targets and returned workspace lists.

```json
{
  "base_url": "https://app.terraform.io/api/v2",
  "auth_type": "bearer",
  "credential": {"kind":"terraform_cli","host":"app.terraform.io"},
  "organizations": ["example-organization"],
  "workspace_names": ["example-organization/example-workspace"]
}
```

An interactive `terraform login` obtains a token for the selected host. Terraform normally stores it in its CLI credentials file; the harness reads that file only when this exact provider and hostname are explicitly configured. Terraform's login protocol does not promise unattended refresh for expiring tokens; a new login may be needed after expiry. [terraform login](https://developer.hashicorp.com/terraform/cli/commands/login), [login protocol](https://developer.hashicorp.com/terraform/internals/login-protocol)

User, team, and organization API tokens have different permissions. A narrowly permitted team token can be more suitable for workspace operations than a broad user or organization token. Choose the service-side permissions deliberately; local tool restrictions do not reduce what the underlying token can do outside the harness. [HCP Terraform API tokens](https://developer.hashicorp.com/terraform/cloud-docs/users-teams-organizations/api-tokens)

`terraform_status` with `probe: true` requests only `/account/details` and returns a user ID and username. A team or organization token may not support this user endpoint even if it can read a workspace; a failed probe therefore does not prove every workspace request will fail. [Account API](https://developer.hashicorp.com/terraform/cloud-docs/api-docs/account)

`terraform_read` supports four operations:

- `workspaces`: requires `organization`; accepts `limit` and `page` for one metadata page.
- `workspace`: requires `organization` and `workspace`.
- `runs`: requires `organization` and `workspace`; accepts `limit` and `page`.
- `run`: requires `organization`, `workspace`, and `run_id`.

Limits default to 20 and are capped at 50; page numbers are capped at 1,000. A workspace is resolved by organization and name before run access, and run relationships must match that workspace. Results contain an explicit metadata whitelist. The API's default workspace run listing can exclude plan-only runs; the response records this limitation. [Workspace API](https://developer.hashicorp.com/terraform/cloud-docs/api-docs/workspaces), [Runs API](https://developer.hashicorp.com/terraform/cloud-docs/api-docs/run)

```json
{"operation":"runs","organization":"example-organization","workspace":"example-workspace","limit":10}
```

No tool fetches state, variable endpoints, plan JSON, logs, or export URLs. The remote run JSON can itself contain additional attributes, including run variables; those attributes are discarded before the adapter returns data. No Terraform tool creates a run, plans, applies, cancels, changes a workspace, or mutates infrastructure.

## Optional writes

Write tools are absent from the default read catalog and require `services-write`. The orchestrator should enable only the exact needed tool for an authorized task. Being installed or configured is not an instruction to send a message or replace a page.

`slack_send` accepts `channel`, `text`, and optional `thread_ts`. Text is limited to 4,000 characters. A nonempty configured `channel_ids` allowlist is required. The adapter sends one `chat.postMessage` request, disables automatic link-name parsing and unfurling, and returns only its channel/timestamp receipt. It does not retry, update, or delete messages. A failed response after transmission can leave delivery uncertain; check the target before deciding whether to resend.

`confluence_update_page` accepts `page_id`, `space_key`, `expected_version`, `title`, and `body`. A nonempty configured `space_keys` allowlist is required. The title is limited to 300 characters; the entire replacement body is plain text limited to 24,000 characters. Markup is escaped into ordinary storage paragraphs. The adapter verifies the existing published page, its space, and its current version, then sends one PUT with the next version. It preserves service errors and HTTP version conflicts without retrying. This replaces the complete body; it is not a patch or a rich-layout editor. [Cloud page update API](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-page/), [Data Center page updates](https://developer.atlassian.com/server/confluence/rest/latest/)

## Validation and evidence

The adapter tests mock the shared transport and never contact a live account:

```bash
cd ~/victron/claude-harness
python3 -m unittest discover -s tests -p test_work_services.py -v
```

They cover catalog separation, credential state changes, identity-only probes, host binding, target allowlists, bounded output, CQL quoting, inert HTML extraction, forbidden Terraform operations, sensitive-field removal, changed page membership, and write version/receipt handling. Live authenticated probes are separate evidence and must be reported as performed or not performed; passing mocked tests alone does not establish account readiness.
