# Workflows for the orchestrator and Claude

The [README](../README.md) describes launch commands, MCP configuration and
environment checks. The parent specifies a bounded task; an explicitly selected
FCC worker inspects the permitted files or application, performs the scoped
work and returns a verifiable result. A template's existence does not start an
installation or change settings.

## Choose and follow a complete example

1. **Check an updated installation:** follow the [MCP acceptance walkthrough](examples/post-upgrade/README.md).
   Prepare a private three-row fixture, reconnect the current parent, submit
   North with only `Read`, retain the job/run IDs and independently check the
   arithmetic and actual calls. Preparation/discovery makes no model request;
   submission does.
2. **Deliver a bounded code fix:** follow the [code workflow walkthrough](examples/code-workflow/README.md).
   Establish the failing baseline, resolve and review the host manifest, create
   the workflow and run North → host checks → Nemotron. Inspect the candidate
   diff, receipts and original checkout. `ready` is a checkpoint for host
   acceptance, not a merge or deployment.
3. **Continue a browser task:** follow the [MCP stage recipes](TASK_RECIPES.md#continue-a-completed-stage-through-mcp).
   Inspect the successful source job and current browser ownership, then submit
   a fresh bounded task with `continue_browser_from`. Add `handoff_from` only
   when compact prior observations help. Preserve job IDs/cursors after a
   disconnect and inspect partial effects before any deliberate retry.

Choose a current reviewed free route with `bin/models list` and check the
selected profile with `bin/doctor`. The visual examples below explicitly select
Omni because the default Qwen route was unavailable in the dated catalog check;
availability still needs verification at launch. North's code result and Omni's
UI result demonstrate different workloads. Neither model replaces Peekaboo's
macOS observation/action tools; the model chooses actions and the tool executes
and verifies them. See [native access](NATIVE_ACCESS.md).

## Specifying a task

Give the worker the complete text of the relevant template, the goal, the exact application or device, real inputs, authorized changes, and an observable success criterion. Read the result, not just the CLI exit code. The worker's final response must distinguish completion, partial progress, missing input, and failure. Runner status `completed` means Claude finished its response; it does not prove that an application was installed or settings were saved.

Do not put passwords, tokens, secret URLs, or a complete settings export in the task text. The current harness does not read a secret store: Claude prepares the form and returns `needs_input`, the user enters the secret locally, and a new run continues verification. The selected OpenRouter model is a remote route: observation text and supplied images may leave the Mac. Select the target window and minimal context; avoid screenshots with exposed secrets. OCR also converts visible content into transmitted text, so it does not conceal data by itself.

After completing the README setup, run a short check from the harness directory:

```bash
bin/harness run --profile observe --model omni --prompt 'List available applications. Return their names without opening or changing anything.' --timeout 180 --max-turns 8
bin/harness status
```

`observe` is the default profile. Opening an application, switching windows, clicking, and typing require `--profile desktop` or `full`. For a real task, pass `--task-file` with the complete template text and concrete inputs, or supply the full text through `--stdin`. Built-in file tools are disabled in observe/desktop/browser, so merely mentioning a path is insufficient: the runner reads the file and passes its contents to the model. In workspace/full, Read/Edit/Write/Glob/Grep/Bash and `--workdir` are available; this is not a filesystem sandbox. The runner adds the root `WORKER_CONTRACT.md` automatically, while the worker reads the selected project's instructions explicitly. Choose exactly one of `--task-file`, `--prompt`, and `--stdin`. `--dry-run` checks command preparation without calling the model; it does not verify interface operation.

For a direct conversation in iTerm2, use `bin/harness interactive --profile full --model omni --workdir ~/victron/inverter-desktop`. For automation, Codex uses `run`, reads `.runs/<run-id>/result.json`, and independently checks the artifact or target application. [Browser smoke](../tasks/browser-smoke.md) checks task-owned tabs and a group without DOM access; [browser DOM smoke](../tasks/browser-dom-smoke.md) exercises a disposable local form; the [workspace template](../tasks/workspace-task.md) defines repository work. Chrome setup is documented in [browser/README.md](../browser/README.md).

For a follow-up, use `--continue-browser RUN_ID` to reuse a finished browser/full
run's ownership namespace. Add `--context-from RUN_ID` to include bounded previous
task/report text; supply a complete new task with current acceptance criteria.
This is a fresh Claude session. Reloading the extension or restarting Chrome may
clear ownership, so first inspect the actual session and owned tabs. Do not silently
adopt existing personal tabs. Use `bin/harness list` for IDs and `bin/harness stop
RUN_ID` for cooperative cancellation; verify partially completed actions afterward.

For public research, select `research` and use [the web task](../tasks/web-research.md).
The MCP tools retrieve public text without Chrome authentication. A provider
challenge or retrieval failure must remain an explicit limitation in the report.
Never infer successful tool use from the model's prose: check actual calls and
returned sources. Local/private service work needs a separately scoped profile.

Start by checking tool availability, Accessibility/Screen Recording permissions, and the selected model's ability to use observations. Codex having access to its internal tools does not automatically expose the same APIs to an `fcc-claude` process.

## One worker controls the screen

Select an exact per-run tool subset with `--only-tools` for bounded automation.
For example, a Chrome group rename requires status, tab listing and group update;
it does not require close, navigation or submission tools. The runner explicitly
denies omitted tools. This is stronger than a prompt-only instruction, but broad
tools such as Bash or native clicking still require task scope and independent
verification. Never count a model's success report as proof of compliance.

An interactive Mac should have one active sequence of mouse and keyboard operations. Delegate code research, documentation checks, and analysis of collected data to parallel agents. Do not let them switch windows or change the clipboard concurrently. Codex must also avoid manipulating the UI while Claude controls the screen.

Every step follows this sequence: a freshly observed target → one meaningful action → verification. Use semantic elements when a window has good Accessibility support. For iPhone Mirroring or a canvas without accessible elements, use a current screenshot, OCR, and coordinates in the specific tool's coordinate system. Retina scaling, window movement, and resizing require a new observation. If an element cannot be identified, report why rather than guessing coordinates.

After an error, retry an action only when new information is available. If Save or Install may already have taken effect, inspect the state first. A network response or process exit code does not replace application-level verification.

## IGW: configuration and verification

Template: [tasks/igw-settings.md](../tasks/igw-settings.md).

Add this initial task context to the complete template: "Inspect mode. Open the installed Inverter Desktop and find Configuration → Remote Gateway. Report whether the gateway is enabled, which transport is currently active, and whether data is fresh. Do not reveal secret fields or save settings." Even this inspection requires the `desktop` profile if a window or tab must be opened.

Context for a configuration task: "Configure mode. Set the HTTPS endpoint I provided, preserve existing MQTT settings, save the secrets I entered, and verify Test connection, persistence, and dashboard status. If MQTT is active, report that; do not disable it to test IGW."

Supply a real endpoint and a method for entering tokens in the template. A successful `/health` response, saved settings, and **IGW + Live data** are three separate facts. Testing failover itself requires a separate authorized task because it affects the running transport. Changing DRY, ESS, charging, pumps, or setpoints is not a connection test.

## iPhone: installation from a link

Template: [tasks/iphone-install.md](../tasks/iphone-install.md).

Add this initial task context to the complete template: "Check whether iPhone Mirroring is available and shows the intended phone. Report the available observation method and the exact next step if physical user action is required. Do not install anything."

Operational task: "Install the application from the provided link on the selected iPhone through iPhone Mirroring. Verify the publisher and distribution type, wait for installation to finish, and open the application. Preserve data from any existing installation. If physical Face ID, a button press, or unlocking is required, report the current step for the user."

The current `inverter-desktop` release workflow produces an **unsigned IPA** and requires iOS 26.0. That file still needs a valid signing and installation method. Mirroring controls the phone's interface but does not remove this requirement. A downloaded `.ipa` is not an installed application.

## Other useful tasks to delegate

- **Environment check before a UI task:** confirm that the required application is installed, its window is visible, Accessibility/Screen Recording are available, the phone is connected, and the worker lock is free.
- **Error collection:** capture one dialog's text, the application version, specific reproduction steps, and a minimal screenshot without secrets or unrelated windows.
- **Post-update verification:** launch the application, check its version, confirm that public settings were preserved and live telemetry is available, and collect observed regressions.
- **Form inspection without saving:** identify fields, labels, validation, and button availability, then report missing inputs before a specific write task.
- **Small UI settings changes:** change the theme, section visibility, or selected view only under an exact instruction, and verify persistence.
- **Developer report preparation:** connect an observed failure to a specific source file. Perform code changes separately from the active clicking session and verify them on an appropriate build.
- **Onboarding on a test profile or simulator:** identify the environment explicitly and do not reset the primary installed instance.

## Repeatable local acceptance

Use [SMOKE_TESTS.md](SMOKE_TESTS.md) for prepared workspace and offline service
fixtures. Their manifests are created before the run; `bin/verify-run` checks
real calls, fresh reporting evidence, and independently calculated file outputs.
Use [RESULTS.md](RESULTS.md) to distinguish worker reports from acceptance and
[MODELS.md](MODELS.md) for current catalog and routing checks.

## Acceptance criteria for the harness itself

1. Diagnostics distinguish "the CLI starts," "MCP is connected," and "the target UI is visible."
2. A trial task without mutations retrieves the application name and observed text.
3. A control action in an authorized test application is verified by a fresh observation.
4. Secrets do not enter prompts, process arguments, screenshots, or shared logs.
5. The result includes actual changes, observed confirmation, the remaining issue, and the exact next step.

These workflows are based on local source code and primary Apple documentation as of 2026-10-01. They do not record a successful iPhone installation or IGW configuration: those tests require a concrete link, endpoint, and available device.
