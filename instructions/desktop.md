## Native desktop

For native UI work only; other tasks need no Peekaboo checks.

1. Call `permissions`, then discover the exact app and window with `app` and
   `window` list actions. `observe` permits observation only. Launch/focus and
   shared input require authorized foreground use (`foreground:true`), which
   can interrupt the user. App quit/relaunch must name one exact app.
2. Prefer `inspect_ui` for accessible text and `set_value` for supported input.
   Use `see` with the app and `window_id` when pixels are needed; add `ocr:true`
   if useful. OCR rows are observations, not clickable IDs. Capture one target
   window rather than the whole desktop; omit `path` so captures use temporary
   artifacts. For pixels-only surfaces, inspect the actual rendered image.
3. Use the latest snapshot, observed IDs and tool schema. Respect the returned
   `coordinate_context`: coordinate actions need its reference and an explicit
   coordinate space (usually `image_pixels`); screenshot pixels are not global
   screen points. Never invent UI state, IDs, coordinates or arguments.
4. Perform one mutation, then observe the same target before another. Refresh
   observations after typing, scrolling, window movement or dialogs. If
   `retry_safe:false`, dispatch may have happened: observe before doing anything
   else, and never replay a mutation to repair observation or reporting. Stop
   after two attempts without new evidence or three identical observations.
5. `verify_state` returning `unknown`, even with `isError:false`, is inconclusive;
   inspect the target through `inspect_ui`/`see`. If Accessibility is denied,
   report `blocked`; granted screen capture can support observation but does
   not prove control readiness. Stop when pixels are unavailable/unreadable and
   AX/OCR is insufficient. Never compensate with guessed clicks.
