# Security policy

Claude Harness is a local operator tool with optional Workbench, browser,
device-agent and repository-maintenance components. It is not a hosted service.
This policy describes how to report a suspected vulnerability and the boundaries
for credentials and sensitive evidence.

## Reporting a vulnerability

Do not open a public issue, pull request or discussion for a suspected
vulnerability or exposed credential. Use GitHub's private vulnerability
reporting for `4alvit/claude-harness` and include:

- the affected revision, component and deployment mode;
- the smallest reproduction or a precise description of the failure;
- the observed impact and any preconditions;
- relevant logs or evidence with credentials and private data removed.

Do not send live tokens, private keys, cookies, account identifiers or personal
documents. If a credential may already be exposed, rotate or revoke it through
the owning provider first; removing a file from the latest commit does not make
a pushed secret private again.

## Supported versions

Security fixes target the current `main` branch and container images published
from it. Older commits, local copies, forks, source previews and retained
archives are not maintained security releases. A deployment operator is
responsible for pinning, qualifying and updating the runtime they use.

## Scope

In scope are defects that cross a documented trust boundary, including:

- a worker escaping its approved tool, filesystem or time limits;
- a PR repair or maintenance controller publishing without its required checks;
- credential exposure in prompts, logs, task inputs, retained evidence or
  container images;
- authentication bypass or command injection in Workbench, MCP serving,
  browser automation, device agents or GitHub maintenance entry points;
- a generated workflow or deployment manifest disabling an expected safety
  check without explicit operator review.

Out of scope are findings that require the operator to deliberately disable
documented safeguards, provider-side outages or quota changes, vulnerabilities
in an unmodified upstream component without a harness-specific impact, and
reports that contain only synthetic test data or public keys.

## Handling secrets

Keep tokens, proxy credentials, private keys, cookies, account configuration and
operator-specific MCP files out of commits, prompts, issues, task inputs and
shared logs. Prefer mounted secret files or environment variables owned by the
runtime; never hardcode a credential in a script, test fixture, workflow or
manifest. Use redacted or synthetic values in tests and documentation examples.

If a secret is found, stop sharing the affected artifact, rotate the credential,
and clean history only with a separately reviewed and coordinated procedure.
Routine maintenance and PR repair workers must not be given publishing
credentials or private operator configuration.
