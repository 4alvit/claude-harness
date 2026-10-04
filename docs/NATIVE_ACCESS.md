# Native access audit and implemented gaps

Checked against the installed Peekaboo 4.5.0 MCP catalog on 2026-10-01. The audit
used tool inventory and CLI help, without reading the clipboard, listing personal
Shortcuts, or quitting applications. All harness launches explicitly pass
a reviewed model selected for the profile; see [MODELS.md](MODELS.md).

## Changes implemented

The `desktop` and `full` profiles now expose text clipboard access and graceful
application quit/relaunch. They use the existing Peekaboo MCP process; another
native bridge or a second shell server is unnecessary. `observe` does not expose
clipboard access or lifecycle mutations.

These capabilities make narrow desktop tasks possible without granting Bash.
They do not expand task authorization: the worker must use clipboard or lifecycle
operations only when the task explicitly requests them.

### Explicit clipboard text

The harness publishes only `clipboard` actions `get` and `set`:

```json
{"action":"get","prefer":"public.utf8-plain-text"}
```

```json
{"action":"set","text":"Text explicitly supplied for this task"}
```

- `get` requires exactly `action` and `prefer`. The two accepted preferences are
  `public.utf8-plain-text` and `public.plain-text`.
- `set` requires exactly `action` and `text`, with at most 100,000 characters.
  Empty text is permitted when explicitly supplied. Setting text replaces the
  shared clipboard; the harness does not silently save or restore its old value.
- Native `prefer` is a preferred UTI, not a strict macOS MIME guarantee. The proxy
  retains only MCP text blocks, strips images, resources, structured content,
  arbitrary metadata, and extra block fields, and caps total returned text at
  32,768 characters including its notice and action receipt. It preserves native
  `isError` and the bounded action receipt fields. Literal base64-looking text
  remains text; the proxy does not infer what ordinary text means.
- `HARNESS_CLIPBOARD_OUTPUT` reports truncation and omitted blocks. Truncation is
  incomplete evidence: do not claim to have read the entire clipboard. Native
  JSON-RPC errors retain only their code and a bounded message.
- File, binary, save, restore, clear, output-path, alternate-text, and large-read
  options are rejected before native dispatch. In-flight request IDs cannot be
  reused to replace the response policy for a clipboard read.

Clipboard reading exposes whatever is currently copied to the model and run logs.
It must never be part of `doctor`, startup, or a generic environment inspection.
Do not use it to retrieve passwords or tokens. For ordinary text entry, use
explicit `paste/text` or `set_value`; there is no need to inspect the clipboard
first. A proposed secret broker is a separate, unimplemented capability.

An explicit task can now run with the narrower desktop profile:

```bash
~/victron/claude-harness/bin/harness run --profile desktop --prompt 'Set the clipboard to exactly: IGW setup ready. Do not read the previous clipboard contents. Report the tool result.'
```

This is an example command, not a record of an executed operation.

### Graceful application lifecycle

Native `app` uses the `name` field for quit/relaunch targets. `bundleId` is a
launch-only field in the installed schema. Accepted lifecycle target syntax is an
explicit application name, bundle identifier, or positive `PID:<number>`:

```json
{"action":"quit","name":"Harness Demo"}
```

```json
{"action":"relaunch","name":"com.example.harness-demo","foreground":true,"wait":2}
```

Relaunch requires `foreground:true`; optional `wait` is a finite number from 0 to
10 seconds. Both actions permit only the named target and optional `foreground`;
`wait` is relaunch-only. Native Peekaboo resolves the selected application.

The policy rejects implicit targets, bare numeric PIDs, zero/negative PIDs,
wildcards, paths, control characters, leading/trailing whitespace, and broad or
focus aliases such as `all`, `frontmost`, and `current`. It rejects `all`, `force`,
and `except` even when supplied as false or empty, and rejects unrelated launch
or switch arguments on lifecycle calls.

Graceful quit may produce an unsaved-document dialog. Observe the exact app after
dispatch; a tool response is not proof that termination succeeded. Do not discard
documents, force termination, or repeat a relaunch to resolve an uncertain result.
Use these operations only for a task that names the application and requests its
quit or restart. Launching an app does not itself authorize quitting it later.

## Existing access that does not need a new adapter

- **Files, builds, processes, and command output:** `workspace` already provides
  Claude's Read, Edit, Write, Glob, Grep, and Bash tools. `full` combines these with
  desktop and browser control. The work directory is not a filesystem sandbox.
  This is equivalent to running independent shell commands; it does not attach
  automatically to a user's existing interactive iTerm2 session.
- **Screenshots and UI:** Peekaboo already provides window capture, Accessibility
  and OCR inspection, pointer/keyboard operations, exact-window text entry, app
  launch/open, window layout, Spaces, and Dock operations. Native permission
  attribution still belongs to the actual host process, such as iTerm2.
- **File dialogs:** `dialog/file` can select the explicitly authorized path in a
  native open/save panel. A confirming button can upload, overwrite, or save a
  file, so task authorization must cover that result, not just text entry.
- **Named Shortcuts:** macOS `/usr/bin/shortcuts` already supports a reviewed name
  or identifier and explicit file input/output. CLI availability and help were
  checked; no personal shortcut inventory or workflow was run. A workflow that
  controls apps belongs in `full`, which holds the desktop lease. Independent
  file conversion can use `workspace`. See the concrete syntax in
  [CAPABILITIES.md](CAPABILITIES.md).
- **Clipboard through Bash:** `/usr/bin/pbcopy` and `/usr/bin/pbpaste` remain
  possible in `full`. The new MCP path exists so that an ordinary desktop task
  need not receive a shell. `workspace` does not hold the desktop lease and must
  not use Bash to control shared desktop state.
- **Chrome tabs and groups:** the separate Chrome bridge provides task-owned
  tabs, tab groups, and permitted page operations. Permission to organize tabs
  does not by itself grant DOM access. See [the browser guide](../browser/README.md).

## Interfaces that do not transfer with a terminal permission

Codex task/sidebar operations, connected account tools, and its first-party
session authentication belong to the installed Codex environment. Granting
Accessibility to iTerm2 does not export these tools or their credentials to
Claude. A service with a public API or MCP endpoint can be integrated separately
using its own authorization; private sessions must not be copied as a shortcut.
OpenAI's portable Claude Code developer plugin explicitly excludes the
Codex-specific Platform connector.
[Portable plugin scope](https://developers.openai.com/learn/developers-codex-plugin),
[MCP authentication](https://learn.chatgpt.com/docs/extend/mcp).

Image generation is also a separate service capability. The public OpenAI image
API requires its own API access; the free FCC model route does not provide the
Codex image-generation tool or its authentication.
[Image API guide](https://developers.openai.com/api/docs/guides/image-generation).

Apple login, biometric approval, Screen Recording/Accessibility consent, and
iPhone Mirroring connection requirements remain system boundaries. More tools do
not turn a permission error or a locked phone into a successful action. Report
the concrete missing step and retain the task state for continuation.

## Verification

Policy and transport tests use fake native responses. They verify invalid calls
never dispatch; graceful lifecycle requires explicit selectors; clipboard reads
are bounded and stripped of alternate payloads; out-of-order replies retain the
correct policy; duplicate request IDs cannot bypass it; and ordinary screenshots
and clipboard-set replies retain their original response behavior. No clipboard
read/write or application quit/relaunch was performed for these tests.

Native reference documentation:
[Peekaboo app](https://peekaboo.sh/commands/app.html),
[Peekaboo clipboard](https://peekaboo.sh/commands/clipboard.html),
[Apple Shortcuts CLI](https://support.apple.com/en-gb/guide/shortcuts-mac/apd455c82f02/mac).
The installed 4.5.0 schema takes precedence where current web documentation differs.
