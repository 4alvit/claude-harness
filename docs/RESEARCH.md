# Verified design and limitations

Device observations below were checked on 2026-10-01 on macOS 26.7 (25G229).
FCC conversion and public-web compatibility were revised on 2026-10-12 for the
reviewed FCC 6.16.0 source. These source checks do not establish that an existing
proxy or parent MCP process has been upgraded; see [INSTALLATION.md](INSTALLATION.md).

## Recommended architecture

Codex receives the task and its success criteria, starts a bounded `fcc-claude` session, and Claude Code calls Peekaboo through MCP to observe and control the application. Each operation is verified through a fresh observation. Only one worker may control the shared cursor at a time; code analysis and task preparation can run in parallel.

The local MCP server provides GUI control, rather than the model itself. Claude Code using `open_router/openrouter/free` can therefore launch applications, obtain screenshots and Accessibility data, and interact with controls. Reliable execution of multiple steps still depends on the model and correct image delivery.

Prefer DOM access or an official API for web forms, and the project's API or a verified configuration file for project settings. Desktop MCP is needed for native UI and iPhone Mirroring. This reduces fragile coordinate-based actions.

## Peekaboo: the version matters

The official project moved to [openclaw/Peekaboo](https://github.com/openclaw/Peekaboo). The [installation guide](https://peekaboo.sh/install.html) uses `brew install openclaw/tap/peekaboo`; the npm package is still named `@steipete/peekaboo`. The CLI and GUI application are separate installations. Published binaries target macOS 15+.

**A release defect was reproduced locally:** Homebrew installed 4.6.0, which crashes before startup on this Mac with `dyld: Symbol not found: _swift_initBorrow`. The main-branch README already described a fix in 4.7.0, but GitHub `releases/latest` still returned 4.6.0 at the time of checking. A fix described in current documentation does not necessarily mean a working binary has been published.

The verified working alternative is the official [v4.5.0 ARM64 archive](https://github.com/openclaw/Peekaboo/releases/download/v4.5.0/peekaboo-macos-arm64.tar.gz), with SHA-256:

```text
a65323e5c79a0094c860199c86f99248c60955d9803ac2fa7a62b18494186beb
```

The 4.5.0 binary started successfully on this machine. Obtain MCP tool names and schemas from the installed server itself; docs/main may describe arguments that the pinned release does not yet support.

## Observation and input

The [MCP documentation](https://peekaboo.sh/MCP.html) describes `app`, `window`, `see`, `click`, `type`, `press`, `scroll`, `action`, and `set_value`. The working loop is: identify the exact window, call `see`, select a current element ID, perform one action, then call `see` again. For UI without semantic information, use pixels from a fresh capture and its `snapshot`/`coordinate_reference`, rather than coordinates from an older window state. Account for Retina scaling: image dimensions and logical coordinates differ.

[`peekaboo mcp`](https://peekaboo.sh/commands/mcp.html) restricts operations to the background by default. For the user's workflows with a shared cursor, the server starts with `mcp serve --allow-foreground`. Without this flag, `move`/`drag` and some synthetic actions are unavailable. The stdio transport is supported; HTTP/SSE appear in the CLI, but their server implementations are absent.

[`see`](https://peekaboo.sh/commands/see.html) can supplement Accessibility with local Apple Vision OCR (`ocr: true` in MCP or `--ocr` in the CLI). This helps when the AX tree is sparse. OCR strings are textual evidence; they do not become targets for `click on`. Clicking pixels requires choosing coordinates separately. An incomplete AX tree does not mean the screen is empty. For Tauri/WebKit, `web_focus` is a separate action that can change focus; start with ordinary observation.

## Permissions and the graphical session

The [permissions guide](https://peekaboo.sh/permissions.html) requires Screen Recording and Accessibility; synthetic input also uses Event Synthesizing. Check `permissions status --all-sources`, including the source of each permission. Permissions granted to Codex do not automatically transfer to a new Peekaboo process. A background process sometimes captures only the wallpaper even when TCC permissions appear granted; in that case, a GUI Bridge running in the user's graphical session is needed. A change to the binary's signature or path may require permission again.

`permissions grant` describes the actions a person must take. A successful CLI launch does not prove that TCC permissions or physical authentication are complete: capture the actual target window and test input. Do not try to fix this by editing TCC.db or disabling macOS protection.

## FCC native image transport and the remaining local adapter

**Historical defect:** FCC 5.15.2 serialized nested MCP image blocks into tool-result JSON text. The old harness hoisted images into user content to prevent loss of visual input and unnecessary base64 text in the context.

The reviewed FCC 6.16.0 revision, [`4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b`](https://github.com/Alishahryar1/free-claude-code/tree/4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b), handles this natively. Its converter emits a short marker as the tool result and a labeled multimodal user message containing the original text and actual `image_url` parts. All parallel tool results complete first; tool results and relocated images follow **tool-call order**, even when results arrive in reverse order. Image labels retain the associated tool-call ID. Adjacent user content is combined without dropping images. The old `hoist_tool_images` workaround has therefore been removed rather than applied twice.

`bin/fcc-vision-server` retains one **process-local** repair: whitespace-only assistant messages without tool calls become `[No visible assistant text.]` for endpoints that reject invisible assistant content. This includes reasoning-only rows and synthetic tool-turn boundaries. Reasoning fields, tool IDs, metadata, row order and the synthetic boundary type remain intact. The target converter itself associates thinking blocks with the original tool-call row, including thinking found after a tool-use block; ordinary later text remains after the tool results.

[`lib/fcc_vision.py`](../lib/fcc_vision.py) checks SHA-256 fingerprints for the converter and its native `core/openai_chat.py`, `core/anthropic/tool_results.py` and `core/anthropic/image_sources.py` helpers. Source drift fails before installing the adapter, including when a wrapper was already installed in that interpreter. Checks leave installed packages unchanged. An upstream revision change requires review and regression tests, not simply accepting a new hash. Strict base64 validation is now upstream behavior: malformed data, mismatched data-URL media types and unsupported image formats fail conversion. Harness context admission separately enforces body, decoded-image and dimension limits and refuses remote images with unknown dimensions.

```bash
~/victron/claude-harness/bin/proxy check
~/victron/claude-harness/bin/proxy start
~/victron/claude-harness/bin/proxy status
# After finishing GUI tasks:
~/victron/claude-harness/bin/proxy stop
```

`start` launches only a separate local process on port 18082, without launchd or autologin. Repeated starts are idempotent; a file lock protects concurrent starts. `stop` compares the HTTP response's random nonce, PID, process start time, and exact process command with the private state file. It stops nothing if they do not match. It uses SIGTERM without automatic SIGKILL. If the process is alive but HTTP does not respond, the controller refuses to guess whether it owns that process. `fcc-vision-server run --port 18082` remains available for manual foreground debugging; `proxy` does not automatically take ownership of a process started this way.

The service listens only on `127.0.0.1` and reads existing FCC credentials without copying or migrating them. Its current composition owns only provider requests. It does not construct FCC's shared application runtime, managed configuration store, SQLite database, messaging bots or model-catalog publisher. Only health and the validated Anthropic messages/count-tokens routes remain; other HTTP routes and WebSockets are denied. Private logging omits raw API payloads. `/_harness/status` reports native image support and `runtime_scope: inference_only`. Stopping this process removes the local placeholder adapter; no installed files need restoration. The runner passes the configured proxy host and port through its reviewed launcher, preserving the validated per-run routing headers.

The original implementation pinned all aliases to `openrouter/free`. On
2026-10-02 this was replaced with per-run named model selection. The runner
passes an explicit reviewed `--model`; a process-local FCC launcher preserves
validated routing headers that the stock environment builder would remove.
The proxy validates the fresh public catalog and rewrites every request's model
before FCC routing. Concurrent runs can use different models, including auxiliary
aliases, without mutating shared settings. Saved fallbacks are disabled and no
installed FCC file is edited. See [MODELS.md](MODELS.md) for the current contract,
metadata freshness, health records, and provenance limits. Restart only the
isolated proxy after an implementation change, with no active workers.

Offline regressions exercise native image URLs, reverse-arrival parallel results, multiple image rounds, unchanged inputs, Pydantic models, invalid base64, incomplete tool rounds and source drift. Actual FCC SSE assembler fixtures also check that reused provider indexes do not mix parallel arguments, IDs reused from earlier calls receive distinct public IDs, and ambiguous fragments fail before changing another call. These fixtures do not establish that a remote model interprets a real screen correctly; that still requires a separate vision smoke test.

## Public-web helper compatibility

The `research` profile retains exactly `web_fetch` and `web_search`; upgrading FCC does not grant access to browser cookies, authenticated accounts, private networks or server-executed web tools.

FCC 6.16.0 moved its reusable egress and HTML parsing helpers from `api/web_tools` to `runtime/web_tools`. [`web/web_mcp.py`](../web/web_mcp.py) checks the two helpers and their extracted `application/web_tools/ports.py` and `core/web_tools.py` types before loading them. It executes the checked helper bytes without constructing FCC's API, configuration services or application runtime. A fresh-process test verifies that these services are not imported; both direct-helper drift and dependent policy-type drift are rejected.

The egress algorithm and `HTMLTextParser` behavior are unchanged in this reviewed revision. The harness still adds its own stricter public-address checks, DNS pinning, manual redirect validation, empty cookie jar, ignored environment proxies, total timeout, 2 MiB response limit and bounded extracted text. Its bounded DuckDuckGo result parser remains local; the upstream parser's switch to result dataclasses does not alter the published tool response. `web/web-mcp check` reports the four source fingerprints without making network requests. These compatibility tests use synthetic responses and do not claim current availability of DuckDuckGo or any public site.

## Optional Free Models Router

The FCC route `open_router/openrouter/free` selects the OpenRouter model `openrouter/free`. [OpenRouter](https://openrouter.ai/openrouter/free/apps) describes random selection among available free models, filtered by request requirements, including images and tools. Without actual image parts, this vision filter cannot help. The selected model and quality may change between requests; retain strict turn limits and observable success criteria.

The [rate-limit documentation](https://openrouter.ai/docs/api_reference/limits) recommends checking `GET /api/v1/key`, including the `free_model_daily_requests` field, and respecting `Retry-After` and backoff after a 429 response. Limits depend on the account and provider availability; do not hard-code a free request allowance into the harness. Never automatically replace `free` with a paid model.

Because the model is remote, screenshots and UI values sent to it leave the machine for the provider. For IGW passwords, prefer a local secret reference and a minimal screenshot; do not include secret values in the task, report, or logs.

## iPhone Mirroring

[Apple](https://support.apple.com/en-us/120421) requires iOS 18+, a compatible Mac with macOS 15+, the same Apple Account with 2FA, Wi-Fi and Bluetooth, and a nearby locked iPhone. AirPlay, Sidecar, and Mac internet sharing are incompatible with active Mirroring. The camera, microphone, and Face ID are unavailable through Mirroring; physical unlocking or authentication may require the user. Unlocking the iPhone manually ends Mirroring.

Available shortcuts are Cmd-1 for Home, Cmd-2 for the app switcher, and Cmd-3 for Spotlight. Cmd-4 requires macOS 27 and therefore is unavailable on the local 26.7 system. For an application link, first identify the distribution channel: App Store, TestFlight, or a signed developer/enterprise build. Controlling the Mirroring window does not sign an IPA or make an arbitrary link installable. The iPhone workflow in this folder describes the steps.

## Useful additions after the first successful run

- Typed task definitions: goal, window or application, allowed actions, secret references, verification criteria, timeout, and turn limit.
- JSON results: `completed`, `blocked`, or `failed`, supporting evidence, and the next concrete step; an exit code alone does not prove GUI success.
- A shared desktop lock for Codex and all Claude workers, with execution stopped when the user intervenes or the window changes.
- Small captures of only the target window, with local OCR/AX before expensive image input; archive the initial and final captures with restricted access.
- Fresh observation after any error with an uncertain outcome. Never blindly repeat Install, Save, or Connect.
