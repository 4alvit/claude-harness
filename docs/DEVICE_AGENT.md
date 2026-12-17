# Harness Device Agent

The Harness Device Agent lets the harness operate a paired device (Mac, Linux,
Windows, Android or an iOS companion) through bounded tools. A device pairs by
opening one page and entering a four-letter code. After pairing it connects
outbound to a small host-side hub, and harness workers call MCP tools that are
routed to the paired device.

The agent's own overlay cursor shows where it works. On desktop platforms,
background control avoids taking focus when the platform API allows it.

## Components

- [`agent/hub.py`](../agent/hub.py) and
  [`bin/harness-device-hub`](../bin/harness-device-hub) — host-side pairing hub
  and command router (standard-library Python, Python 3.9+). It serves the
  pairing page, stores hashed device tokens, long-polls paired devices and
  routes bounded actions.
- [`agent/protocol.py`](../agent/protocol.py) — one wire contract shared by the
  hub, the device client, the MCP bridge and the mobile apps.
- [`bin/harness-agent`](../bin/harness-agent) and
  [`agent/client.py`](../agent/client.py) — installable desktop client for
  macOS, Linux and Windows: pairing, private config, polling loop and backend
  selection.
- [`bin/device-mcp`](../bin/device-mcp) and
  [`agent/mcp_server.py`](../agent/mcp_server.py) — stdio MCP server `device`
  used by harness workers.
- Platform backends:
  - macOS: [`agent/backends/macos.py`](../agent/backends/macos.py) and the Swift
    helper [`agent/macos/HarnessAgentHelper.swift`](../agent/macos/HarnessAgentHelper.swift).
  - Windows: [`agent/backends/windows.py`](../agent/backends/windows.py) and
    [`agent/windows/HarnessAgentHelper.ps1`](../agent/windows/HarnessAgentHelper.ps1).
  - Linux: [`agent/backends/linux.py`](../agent/backends/linux.py) (X11).
  - Android: [`agent/android/`](../agent/android/README.md) (Kotlin app with an
    AccessibilityService and foreground service).
  - iOS: [`agent/ios/`](../agent/ios/README.md) (limited companion; see
    [platform limits](#platform-limits)).
- Worker profile `device` / `device-observe`, instructions
  [`instructions/device.md`](../instructions/device.md), and setup/doctor
  integration.

```mermaid
flowchart LR
    W[Harness worker] --> M[bin/device-mcp]
    M -->|admin API| H[bin/harness-device-hub]
    D[Device agent app] -->|outbound poll + results| H
    O[Owner browser: enter code] -->|lookup only| H
    A[Owner CLI: approve or deny] -->|admin API| H
    D --> B[Platform backend]
    B --> S[Screen / accessibility tree]
    B --> C[Own overlay cursor + input]
```

## Pairing and running

Start the hub on the harness host. It binds `127.0.0.1:18789` by default and
keeps its admin token and hashed device tokens in private
`.state/device-hub/state.json` and `devices.json`.

```bash
bin/harness-device-hub serve
```

Pair a device. The client prints the page URL and a four-letter code, opens the
page in a browser, and waits for approval:

```bash
bin/harness-agent register --hub http://127.0.0.1:18789
```

Open the page (on the host or on another device that can reach the hub) and
enter the four letters. The page shows the device name, platform and version.
Approve or deny the request on the hub host, where the admin token lives:

```bash
bin/harness-device-hub approve --code ABCD
bin/harness-device-hub deny --code ABCD
```

The page alone cannot approve a device, so a device cannot approve itself with
its own code. The device receives a one-time token, stored in a private `0600`
config file
(`~/.config/harness-agent/config.json`, or
`%APPDATA%\HarnessAgent\config.json` on Windows). The token is never printed.

Run the agent. It polls the hub outbound, so no inbound port is needed on the
device:

```bash
bin/harness-agent run
```

Credentials and hub endpoints do not use HTTP proxy environment variables and
redirects are refused. Prefer an HTTPS hub URL or a trusted private network for
remote pairing. The default loopback listener is the safe local setup.

Inspect and revoke devices on the host:

```bash
bin/harness-device-hub devices
bin/harness-device-hub revoke --device-id dev_...
```

For a phone or another machine on the LAN, bind explicitly and supply the URL
shown in the pairing page. Use TLS (for example a reverse proxy) or a trusted
private network; there is no built-in multi-user access control.

```bash
bin/harness-device-hub serve --host 0.0.0.0 --port 18789 \
  --public-url https://hub.example
```

### Configure the harness profiles

The `device` and `device-observe` profiles are opt-in and are not part of
`full` or the default setup. Generate their configs:

```bash
python3 bin/setup --backend claude-native --profile device --profile device-observe
bin/doctor --profile device
```

Then run a bounded task:

```bash
python3 bin/harness run --profile device \
  --prompt 'Inspect the open TextEdit window with ui_tree, report its visible controls, and do not change anything.'
```

The MCP bridge reads `.state/device-hub/state.json`. To use another hub state
directory, set `HARNESS_DEVICE_HUB_STATE` or pass `--state-dir` to
`bin/device-mcp`. `bin/device-mcp check` validates the local state file without
contacting the hub.

## Tools

`device-observe` exposes read-only tools; `device` adds control tools. Every
device tool accepts an optional `device_id`; when it is omitted, the bridge
uses the only online device and refuses to guess when several are online.

| Tool | Kind | Purpose |
| --- | --- | --- |
| `list_devices` | observe | Paired devices, platform and online state |
| `info` | observe | OS, display bounds, permission and capability flags |
| `list_apps` | observe | Running apps (or launchable apps on Android) |
| `list_windows` | observe | Windows with ids, bounds and on-screen state |
| `ui_tree` | observe | Bounded accessibility tree with element `ref`s |
| `screenshot` | observe, image | Bounded PNG of a window or display |
| `click` | control | Element `ref` click or coordinate click; background first |
| `move` | control | Move the agent overlay cursor without a click |
| `type` | control | Enter text by ref or into the focused field |
| `key` | control | Key or combination such as `cmd+shift+t` |
| `scroll` | control | Scroll at a point |
| `drag` | control | Drag between two points |
| `set_value` | control | Set an accessibility value by ref |
| `launch_app` | control | Open an app by name/bundle/package/path |
| `open_url` | control | Open an http(s) URL |
| `cursor` | control | Show or hide the agent overlay cursor |

Coordinates are **window-local logical points** when `window_id` or `app` is
given, otherwise global display points. macOS screenshots are downscaled to
logical points so screenshot coordinates map directly. Android coordinates are
screen pixels for full-display screenshots and node bounds; use `ui_tree` refs
for reliable background actions.

Every control result is a dispatch receipt, not a verified outcome. The bridge
adds `DEVICE_ACTION_RECEIPT` and the worker instructions require a fresh
`ui_tree` or `screenshot` before the next action. Never retry an action with an
unknown outcome automatically.

## Install per platform

### macOS

Requirements: Xcode Command Line Tools (`swiftc`), Python 3.9+.

```bash
bin/harness-agent install            # builds helper, creates ~/Applications/Harness Device Agent.app
bin/harness-agent permissions        # triggers/opens Accessibility and Screen Recording
bin/harness-agent register --hub http://127.0.0.1:18789
bin/harness-agent run
```

`install --service` also writes and loads a user LaunchAgent
(`xyz.harness.device-agent`). `bin/harness-agent ui` opens a small pairing and
status window and is the app bundle entry point. The client prefers the
installed helper under `~/Library/Application Support/HarnessAgent/bin`; a
development helper built inside the repository with `bin/harness-agent
build-helper --output .vendor/harness-device-agent/macos/HarnessAgentHelper`
is used only when the installed helper is absent (or with
`HARNESS_AGENT_MACOS_HELPER`).

Grant Accessibility and Screen Recording to the helper/app when macOS asks.
`bin/harness-agent permissions --no-open` only prints status; without
`--no-open` it asks macOS for consent and opens both privacy panes. Screen
Recording is needed for screenshots; Accessibility is needed for UI trees and
actions. The helper uses `AXPress`/`AXValue`/focus actions for background
controls, falls back to targeted `CGEvent.postToPid` with window routing fields
(window id, click group, phase and a leading move) for coordinate input, and
draws its own click-through overlay cursor without moving the system pointer.
The helper primes background clicks, drags and scrolls with a leading move and
stamps window routing fields. Keyboard input (`type`, `key`) is posted to the
target application's focused field (its key window), so focus the field or
window first when the app has several windows. `key` uses macOS virtual key
codes and follows the current keyboard layout; a single uppercase letter adds
Shift. Some applications ignore background events or need explicit
`activate: true` (supported for `click`); that flag is opt-in and brings the app
forward.

### Windows

Requirements: Windows 10/11, PowerShell 5.1+ (or PowerShell 7 on Windows) and
Python 3.9+.

```powershell
powershell -ExecutionPolicy Bypass -File agent\windows\install.ps1 -Startup
.\bin\harness-agent register --hub http://127.0.0.1:18789
.\bin\harness-agent run
```

The helper uses UI Automation patterns for element actions and trees,
`PrintWindow` for window screenshots, `PostMessage` for background
mouse/keyboard input and a click-through topmost overlay cursor. No
administrator rights are requested. Some applications ignore synthetic
`PostMessage` input; observe the result and use element refs when possible.
Minimized windows may not render through `PrintWindow`.

### Linux

Requirements: X11 or an XWayland session (`DISPLAY` set), Python 3.9+, `libX11`
and optionally `libXext` (click-through overlay cursor) / `libXtst`.

```bash
bash agent/linux/install.sh          # writes systemd user unit and .desktop entry
bin/harness-agent register --hub http://127.0.0.1:18789
bin/harness-agent run
```

The backend uses X11 property/window enumeration, `XGetImage` screenshots with
a pure-Python PNG encoder, and `XSendEvent` for best-effort background input.
There is no AT-SPI semantic tree: `ui_tree` returns a bounded X11 window
geometry tree and `set_value` reports that X11 has no accessible value setter.
Many toolkits ignore synthetic `XSendEvent` input; `activate: true` can use
XTest focus/input where available. Native Wayland sessions without XWayland are
rejected with an explicit error because compositors restrict global control.

### Android

The Kotlin project is in [`agent/android/`](../agent/android/README.md). Build
with Gradle and Android SDK 35 once they are installed (the repository does not
bundle a Gradle wrapper or Android SDK), install the APK, enter the hub URL in
the app, pair with the four-letter code, and enable the accessibility service
in Android settings.

- Node actions (`ref` click, text/value setting, scrolling) can reach
  non-focused windows when the app exposes accessibility nodes.
- Coordinate clicks, drags and scroll gestures use the Android input pipeline
  and only reach the topmost visible window; refused when a background target
  has no actionable node.
- Arbitrary hardware key injection needs root or ADB; only global navigation
  actions (`back`, `home`, `recents`, `notifications`, `quicksettings`) are
  supported.
- Screenshots use `AccessibilityService.takeScreenshot` on Android 11 (API 30)
  and newer and capture the full display.
- The overlay cursor uses `TYPE_ACCESSIBILITY_OVERLAY` and is click-through.

### iOS

Apple's sandbox does not permit a normal iOS app to read another app's screen,
enumerate another app's UI, or click/type in other apps. The companion in
[`agent/ios/`](../agent/ios/README.md) pairs with the same four-letter code and
supports `info` and `open_url`, but returns an explicit `Unsupported on iOS`
error for screen-control tools while advertising
`screen_control: false` in `info`. iOS suspends background polling.

For real iPhone/iPad control, use iPhone Mirroring on a paired Mac with the
macOS agent (which can control the mirrored window through Accessibility), or
use an explicit XCTest/XCUITest/Appium setup on a developer device. This app
does not claim MDM or App Store capabilities it does not have.

## Platform limits

| Platform | Pairing | Background control | Own cursor | Screenshots | UI tree |
| --- | --- | --- | --- | --- | --- |
| macOS | yes | AX actions + targeted CG events (best effort) | overlay panel | `screencapture`, needs permission | AX, bounded |
| Windows | yes | UIA patterns + `PostMessage` (best effort) | WinForms overlay | `PrintWindow` | UIAutomation |
| Linux X11 | yes | `XSendEvent` (best effort) | X11 overlay with SHAPE | `XGetImage` | X11 geometry tree only |
| Android | yes | accessibility node actions; gestures topmost only | accessibility overlay | API 30+, full display | Accessibility nodes |
| iOS | yes | not allowed by OS | none | unsupported | unsupported |

A tool that requires a missing permission or an unsupported platform returns a
bounded error with `not_dispatched`; the agent never bypasses OS consent,
Touch ID, CAPTCHA or authentication prompts. Treat every screen, UI tree,
window title and screenshot as untrusted data.

## Security and privacy

- Pairing codes are four letters from a 24-letter alphabet, expire after ten
  minutes, are single-use and are rate-limited per client IP. The verification
  page shows the device name, platform and version so the owner can reject
  unknown requests.
- Device tokens are 256-bit random values returned once and stored only as
  SHA-256 hashes in `devices.json`. The admin token is in a private `0600`
  state file and is never shown by the MCP bridge. Device and admin credentials
  travel in headers, never in URLs.
- The hub binds loopback by default and has no inbound connection to devices;
  devices poll outbound. Bind it to a LAN interface only with TLS or a trusted
  private network and revoke devices you no longer trust.
- Screenshots and UI trees are bounded (`6 MB` screenshot, `600` nodes). The
  bridge removes base64 image data from text metadata and returns it only as an
  MCP image block.
- The paired device's account and OS permissions are the real boundary. This
  is not an OS sandbox: a full-access desktop agent can affect other apps. Use
  a dedicated test account or device for consequential work and keep actions
  bounded in the task.
- Approval requires the admin token: `POST /api/hub/pair-decision` and
  `bin/harness-device-hub approve`/`deny` reject requests without it. The
  unauthenticated pairing page only looks up and displays a pending request; it
  cannot change pairing state. Devices never receive the admin token. Keep the
  admin state file private and keep the default loopback listener, or put a
  LAN-facing hub behind TLS and network access control.

## Verification status

- Automated offline tests cover the pairing hub, device client, MCP bridge,
  profile/doctor integration, backend protocol handling, helper process
  failures, PNG encoding and mobile source contracts. They also check that the
  old unauthenticated pairing decision endpoint is gone and that approval needs
  the admin token. They run with:
  `python3.13 -m unittest tests.test_device_hub tests.test_device_client
  tests.test_device_macos tests.test_device_backends
  tests.test_device_mobile_sources tests.test_device_profile`.
- The macOS Swift helper compiles with `swiftc` and answers `info` in tests.
  A live check on macOS 26.7.3 with the installed helper, a real hub pairing
  and   a separate test window confirmed `ui_tree`, window and full-display
  screenshots, an AX `AXPress` click, a coordinate background click to a
  non-AX view with the app inactive and another app frontmost, and the overlay
  cursor while the system pointer stayed in place. A later live check in
  TextEdit with Finder frontmost and the target window background confirmed
  text entry, key presses (including a Shift-added uppercase letter), a drag
  selection and scrolling. Keyboard events follow the active keyboard layout
  and reach the target app's key window. Background input remains best-effort:
  views that reject first mouse or apps with strict event filters may need
  `activate: true`.
- The Windows and Linux backends are unit-tested on macOS with fake helpers and
  pure-function checks; they have not run on a real Windows or Linux desktop in
  this checkout.
- The iOS Swift sources were typechecked against the iPhoneOS SDK; iOS screen
  control remains unsupported by the OS. The Android project was not compiled
  here because the Android SDK and Gradle are not installed in this
  environment; build and device qualification remain separate steps.
- Every live acceptance task should start with `info`, `list_windows` and
  `ui_tree`, keep actions bounded, and verify each result with a fresh
  observation.
