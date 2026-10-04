# Verified design and limitations

Checked on 2026-10-01. Local system: macOS 26.7 (25G229).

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

## FCC image defect and local fix

Inspection of the installed FCC 5.15.2 confirmed that `serialize_tool_result_content()` serializes nested MCP `image` blocks into a JSON string. OpenRouter receives base64 as ordinary text, with no actual `image_url` parts. This both removes the model's visual input and increases context usage. The converter already supports images in top-level `user` messages.

`bin/fcc-vision-server` fixes the defect **only inside its own Python process**. The adapter moves images from tool results into a subsequent multimodal user message, retains text and labels associating them with tool IDs, and preserves the order of the complete tool round. The standard FCC ledger inserts its expected assistant boundary before the new user message. Parallel tool results finish before the images are sent. The installed package, existing FCC service, and other Claude sessions remain unchanged.

The original `conversion.py` is pinned by SHA-256; after an FCC update, startup refuses to apply an unverified compatibility patch. This is an intentional version check, not a requirement to reinstall FCC. Recheck conversion after an update; if upstream has fixed the defect, remove the adapter after a successful test.

```bash
~/victron/claude-harness/bin/proxy check
~/victron/claude-harness/bin/proxy start
~/victron/claude-harness/bin/proxy status
# After finishing GUI tasks:
~/victron/claude-harness/bin/proxy stop
```

`start` launches only a separate local process on port 18082, without launchd or autologin. Repeated starts are idempotent; a file lock protects concurrent starts. `stop` compares the HTTP response's random nonce, PID, process start time, and exact process command with the private state file. It stops nothing if they do not match. It uses SIGTERM without automatic SIGKILL. If the process is alive but HTTP does not respond, the controller refuses to guess whether it owns that process. `fcc-vision-server run --port 18082` remains available for manual foreground debugging; `proxy` does not automatically take ownership of a process started this way.

The service listens only on `127.0.0.1`, reads existing FCC credentials without copying them, blocks its own `/admin`, and writes a separate log without raw API payloads. Telegram, Discord, and voice are disabled in its copy of the settings, and its model catalog is local, so the existing FCC service does not acquire a second bot instance. `/_harness/status` confirms that the adapter is active. Stopping this process completely removes the fix; no installed files need restoration. The runner must set `HOST=127.0.0.1 PORT=18082`: `fcc-claude` rebuilds `ANTHROPIC_BASE_URL` itself, so overriding that variable alone is insufficient.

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

Offline regression tests cover actual image URLs, parallel tool calls, multiple images, text results, input immutability, Pydantic, invalid images, incomplete tool rounds, and refusal when the source code fingerprint differs. They do not prove that the selected remote model correctly understands a real screen; that requires a separate vision smoke test.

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
