# Worker MCP configuration

The runner and `bin/doctor` load generated worker MCP configuration through the
standard-library validator in `lib/worker_config.py`. Both backends use the same
validation. Parent coordinator client configuration is a separate format and is
not covered by this validator.

Each operation reads one validated snapshot. The runner filters that snapshot
to the selected tools' servers, adds its reporting control server when needed,
and saves the resulting `mcp.run.json` in the private run directory. Doctor uses
its snapshot for executable checks and adapter probes. Neither operation
reopens the source configuration after validation. Changes made during an
operation apply to the next operation.

## Accepted format

The input must be a readable regular file, not a symlink, containing at most
64 KiB of UTF-8 JSON. Duplicate object keys, non-finite numeric constants,
malformed JSON and unexpected fields fail before worker launch. The only
top-level field is `mcpServers`; its keys must match the chosen profile's exact
reviewed server set, including an empty object for `workspace`.

Each server accepts these fields:

- `command`: required, nonempty local executable name or path.
- `args`: optional array of strings; an omitted array means no arguments.
- `env`: optional object with string values and names matching
  `[A-Za-z_][A-Za-z0-9_]*`.
- `type`: optional; its only accepted value is `stdio`.

Process strings must be valid UTF-8 text without NUL characters. Remote
transports, `url`, `headers` and other server fields are rejected. The stricter
services invariant still requires the exact generated command and read/write
mode; adding otherwise valid fields to that server does not bypass it.

Configuration errors identify the failed condition without echoing keys,
values or parser excerpts. Keep credentials in their separately provisioned
runtime environment, never in `args` or `env`: the effective configuration is
retained as private run evidence. See [installation](INSTALLATION.md) and
[native authentication](NATIVE_CLAUDE.md).

## Scope and recovery

This validation prevents ambiguous transport and malformed process inputs.
It does not certify an executable, authorize extra tools, or provide an OS
sandbox. Executable paths and runtime overrides remain operator-managed trust
decisions. Existing exact tool grants, omitted-tool denials, disabled hooks and
profile-specific service permissions remain in force.

If a hand-edited worker file fails validation, inspect it locally without
copying secrets into a report. From the actual installation, regenerate the
affected profile with `bin/setup --profile <profile>` and rerun
`bin/doctor --profile <profile>`. Replace `<profile>` with the intended profile;
setup may perform that profile's documented installation work. Preserve any
reviewed, non-secret runtime overrides when reconciling the generated file.

Regression fixtures cover generated configurations for both backends, malformed
and duplicate input, remote transport fields, file size and type restrictions,
and source replacement between validation and runner/doctor use. These tests do
not execute third-party hooks or contact model providers.
