---
name: desktop-workflows
description: Inspect and operate an explicitly named macOS app or mirrored iPhone through Peekaboo with precise targets and verified readback.
---

# Desktop workflows

Use `observe` for inspection, `desktop` for native UI changes, or `full` when
the authorized task also needs shell/files or Chrome. Peekaboo tools use the
`mcp__peekaboo__` prefix. Read their current schemas; GUI targets and tool receipts
are session-specific.

Call `permissions`, identify the actual app and window with `app`/`window` list
actions, then prefer `inspect_ui`. Use `see` for a specific window when AX cannot
answer the question. Screenshot pixels, global screen points, and OCR rows are
different representations. Coordinates require the returned image reference and
coordinate space; OCR text is not an actionable element ID. Never guess a click
when the image is missing or unreadable.

Perform one targeted mutation, then inspect the same app/window again. A resize,
navigation, scroll, or dialog invalidates old geometry. Prefer `set_value` for a
supported field or explicit-text `paste` with an observed window ID. Read the
action receipt even when `isError` is true: dispatch may already have occurred.
`verify_state: unknown` is inconclusive; inspect the target instead of repeating
the preceding action. Stop an unchanged loop after the contract's retry limit.

Native file-dialog confirmation can save, overwrite, or upload. Use only the
file/directory and resulting operation authorized by the task. Clipboard get/set
requires an explicit clipboard task; never read the current clipboard for
diagnostics or secrets. Graceful quit/relaunch requires a specifically requested
application lifecycle change; opening an app does not imply permission to quit it.

## Mirrored iPhone

Identify the phone and connection state from the actual iPhone Mirroring window.
Open the supplied installation URL inside the phone's UI; a URL opened on the Mac
does not prove phone navigation. Establish the legitimate distribution route:
App Store, TestFlight, identified managed distribution, or another specifically
authorized signing mechanism. Mirroring cannot make an unsigned IPA installable.
Authentication, physical unlock, pairing, and trust requirements need their actual
user/system step, not repeated clicks. Verify the expected app identity,
installation completion, and launch separately.

## Inverter Desktop and IGW

Identify the installed app/build and the actual settings form. Use the supplied
HTTPS gateway endpoint and credential handling instruction; never guess values
from examples or read secret stores. Preserve MQTT and unrelated controls unless
the task explicitly requests changes. A successful `/health` test, saved settings,
active IGW transport, and fresh telemetry are four different observations. Verify
the task's exact success target, reopening settings for persistence when relevant.
Do not change inverter setpoints or infrastructure to test connectivity.

Use Bash for authorized shell work in the proper profile, not keystrokes into
another terminal. A denied iTerm2 app surface or browser setup page remains
denied; this skill adds no terminal-injection or permission-bypass helper. Report
the concrete blocker, already completed changes, and verified app evidence in the
harness JSON format without credentials or unrelated screen content.
