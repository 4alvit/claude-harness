# AceStream protocol study and Freebuff boundary

## What the current Harness can do

Harness has an opt-in REA 6.8 profile for evidence-backed native analysis. The
`acestream-study` profile uses Ghidra for static inspection and can inspect
supplied packet captures offline. It does not execute or attach to the target,
start a debugger, capture processes, or contact network peers. Static findings
and offline packet observations are separate evidence sources; a packet capture
does not by itself identify the code path that produced each packet.

Harness can also launch and inspect ordinary desktop apps through its generic
Peekaboo profile. That is not a Freebuff integration: Harness has no Freebuff
session/provider adapter, and it will not drive Freebuff's UI or submit prompts.

## Freebuff: manual use only

Freebuff's official CLI loads local MCP configuration from `.agents/mcp.json`;
Freebuff is the MCP client that starts those configured tool servers. It does
not expose the already-running Freebuff session as an MCP server for Harness.
The current CLI documentation describes interactive use and provides no
supported Harness provider contract. REA's
current client-configuration page says its Freebuff registration and actual
client loading are not verified against an installed Freebuff version. Support
in Freebuff Desktop is also not verified here. Do not treat a generated config
or a successful REA doctor check as proof that Freebuff exposes the tools.

The Freebuff Terms page was updated October 13, 2026 and says the new terms take
effect November 12, 2026. In its “Free Access and Human Use” section, it both
requires a human to initiate each session and remain actively present and,
unless Freebuff gives written permission, prohibits bots, scripts, macros,
headless browsers and autonomous agents from operating Freebuff or submitting
requests. These are separate requirements: a person starting and watching the
session satisfies the presence condition, but does not itself authorize an
external Harness agent to control the UI or send prompts. The section is about
free access; the page does not make the paid-plan scope clear. As of October 29,
2026, the stated effective date is still in the future and the prior terms have
not been verified here. Check the terms that apply on the date and plan you use.
Until Freebuff provides written permission and a supported provider contract,
Harness does not launch Freebuff, type or paste into its UI, submit requests,
poll its live session, or use third-party wrappers as a model route. The optional
host-side handoff below only prepares a prompt, copies it to the clipboard,
notifies the operator, and watches a local report file after the operator
manually submits the prompt. It does not automate any Freebuff interaction.

The supported manual workflow is: Harness prepares a bounded task and prompt;
the operator manually submits it in the visible Freebuff session; Freebuff
writes the report to a private local path (or the operator saves the finished
response there); a host watcher accepts it only after the unique final marker
and stable file checks, then retains a private snapshot. Automatic Harness
review is disabled because the built-in file tools are not path-confined to the
selected project. The saved report remains unreviewed and is not sent to a
Harness model. For the command, lifecycle, local-file boundary and recovery
steps, see [Human-mediated Freebuff handoff](FREEBUFF_HANDOFF.md).

The official `@codebuff/sdk` can start a separate Codebuff agent run with a
`CODEBUFF_API_KEY`; its documented `client.run` flow is not an attachment to a
live Freebuff CLI/Desktop session and is not equivalent to Freebuff's normal
free UI access. It could be evaluated as a separate provider only after
reviewing API access, pricing, data handling and the applicable terms.

Primary references: [Freebuff Terms](https://freebuff.com/terms-of-service),
[Freebuff MCP loader](https://github.com/CodebuffAI/freebuff/blob/main/sdk/src/agents/load-mcp-config.ts),
[REA client configuration](https://github.com/morluto/rea/blob/main/docs/client-configuration.md),
[Freebuff CLI README](https://github.com/CodebuffAI/freebuff/blob/main/freebuff/cli/release/README.md),
[official Codebuff SDK](https://github.com/CodebuffAI/freebuff/blob/main/sdk/README.md).

## Configure the Harness profile

The profile is opt-in and is not added to the default profile set. Use a
compatible REA 6.8 installation, Ghidra 12.1.x and JDK 21 on this Mac; confirm
the current host pairing in [REA native binary providers](REA_EXTENDED.md#native-binary-providers).
The AceStream profile pins the Python interpreter used by `bin/setup`, pins
Ghidra for each `open_binary` call and exposes only reviewed static-analysis and
offline-capture REA operations. Debug-session and process-capture operations are
excluded from this profile. Run setup and Harness with the same Python
interpreter; rerun setup after changing it.

```bash
bin/setup --profile acestream-study
bin/rea-engines configure \
  --provider ghidra \
  --ghidra-dir /absolute/path/to/ghidra \
  --java-home /absolute/path/to/jdk-21
bin/rea-engines status
python3 bin/doctor --profile acestream-study --model north
```

For a native Claude installation, run:

```bash
python3 bin/doctor --backend claude-native --profile acestream-study --model sonnet
```

`doctor` verifies the pinned REA adapter and configured profile. It does not
run an analysis against a target or test a protocol. For this profile,
`doctor` also runs REA's target-free engine check and only marks it ready when
Ghidra 12.1.x and its required JDK/decompiler checks pass. The separate
`bin/rea-engines status` command reports every configured binary provider and
can exit nonzero because an unrelated provider such as IDA is absent. Do not
weaken the exact operation allowlist or point the profile at a live/public
service. The profile's operation allowlist is an additional restriction; it is
not a filesystem or network sandbox.

## Run a scoped study

Use `harness_capabilities` with `topic: "recipes"` and `query: "acestream"` to
discover the frozen `acestream-protocol-study` recipe. Submit a task with the
exact authorized local target, its version/build, the requested features, and
any supplied offline PCAP. This recipe is limited to static analysis and offline
capture inspection. Its `act` mode allows the REA wrapper to create analysis
artifacts; the profile's exact allowlist excludes debug-session, process-capture
and network operations.

Example task text for `harness_submit`:

> Study only `/absolute/path/to/authorized/acestream-binary` (build/version
> …) and `/absolute/path/to/supplied-capture.pcap` (SHA-256 …). I own or am
> authorized to analyze these files. Do not contact peers or public services.
> First map candidate message handlers and protocol state transitions with
> Ghidra. Do not execute the binary, attach to a process, start a debugger,
> capture a live scenario, or make network connections. Inspect only the supplied
> offline capture. Return the report in the documented format with REA result
> IDs, hashes, pointers, a finite coverage matrix and unresolved questions. Do
> not implement anything.

When a run finishes, inspect it with `harness_result`. A completed worker is not
independent acceptance. The REA adapter itself does not automatically replay a
failed operation; Harness-level recovery and retries are separately bounded and
must not be described as an REA guarantee. The report must disclose missing
engines, incomplete searches, truncation and any uncertainty before another run
is considered.

## Report format for AceProxy review

Include these fields in the retained result or a Markdown file copied from it:

| Field | Required content |
| --- | --- |
| Target identity | Exact path, SHA-256, build/version, architecture and supplied authorization scope. |
| Capture identity | Each supplied capture's SHA-256, source, time window and known omissions. |
| Environment | Harness commit, REA version/catalog hash, Ghidra/JDK versions and which static engines actually ran. |
| Protocol item | Message/state/handler name or stable address; direction; observed framing/fields; transition; conditions. |
| Evidence | REA result ID, evidence ID/pointer and source function/address or packet/frame range. Include hashes when present. |
| Evidence class | Exactly one of `static_observation`, `offline_capture_observation`, `inference` or `unknown`; explain competing interpretations. |
| Coverage | `examined`, `observed`, `not observed`, `not available` or `not attempted`, with a reason for gaps. |
| Review questions | Claims that AceProxy agents should verify against their own implementation and fixtures. |

Do not convert “not observed” to “unsupported”. Do not claim exhaustive
protocol coverage from one binary, one capture, or a partial run. Do not include
tokens, account data, private stream URLs or unrelated user files. Before
forwarding the report, redact local path components that contain a personal
account name; retain the target hash, build/version and architecture so the
AceProxy reviewers can still identify the analyzed artifact.

### Copy/paste handoff to the AceProxy chat

> This is a Harness/REA research report for AceStream build `<version>`; target
> SHA-256 `<hash>`, run `<job-id>`, REA evidence `<result IDs>`. Please have agents
> independently check each proposed message, state transition and field against
> the AceProxy source and tests. Mark claims as confirmed, contradicted or still
> unknown with file/test evidence. Only implement findings that are independently
> confirmed and in scope; add protocol fixtures and regression tests, and keep
> unsupported behavior explicit. The report is not an acceptance decision.

## Validation limits

The profile and test suite validate routing, allowlists, report instructions and
retained evidence contracts. They do not analyze the AceStream executable, prove
network interoperability, or establish the complete protocol. A real study
requires an authorized target and, for dynamic claims, a bounded local scenario
or supplied offline capture.
