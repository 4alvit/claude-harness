# Development and delivery

Follow [development and publishing](../DEVELOPMENT.md) for the complete process:
branch from current `main`, preserve unrelated changes, add meaningful regression
checks, inspect the diff, sign commits, push a PR and verify CI at its exact head.
Merge readiness does not install the result on a machine.

For delegated code changes, use [durable workflows](../CODE_WORKFLOWS.md) and
[repository maintenance campaigns](../REPOSITORY_MAINTENANCE.md). Keep the goal,
acceptance criteria and stop conditions explicit. Tests and independent reviewers
must inspect the actual candidate, not just an agent's self-report.

The optional [UnoRouter pilot](../UNOROUTER_PILOT.md) evaluates fixed synthetic
fixtures before considering another provider. Its protocol results do not accept
worker code, change production routes or replace an independent review.

Documentation changes include links, examples, language entry points and diagrams.
Run `python3 scripts/docs.py check`; regenerate diagram assets with
`python3 scripts/docs.py render` when their source changes. See
[wiki export](../WIKI.md) for publishing a separate GitHub Wiki without turning
that copy into a second source of truth.
