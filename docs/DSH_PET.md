# dsh-pet and a harness status companion

[dsh-pet](https://github.com/PC2005-cloud/dsh-pet) is a desktop/browser companion
for DeepSeek Harness, with animated pets and a separate standalone mode. The
review used MIT-licensed source commit
[`2fa04a5133988a1ca901558e9a18f55845128b41`](https://github.com/PC2005-cloud/dsh-pet/tree/2fa04a5133988a1ca901558e9a18f55845128b41),
package version **0.3.8**, on 23 October 2026. Reading that code does not qualify
its runtime or install it in this harness.

## What is useful here

The useful part is a quiet, visible indication of work, waiting and attention.
Its [status reducer](https://github.com/PC2005-cloud/dsh-pet/blob/2fa04a5133988a1ca901558e9a18f55845128b41/dsh-pet/src/host/work-status.ts)
keeps the displayed state and task text together per session, chooses a
priority across sessions, and suppresses unchanged observations. That avoids
showing one job's label with another job's activity. These ideas fit our
existing [task progress view](WORKBENCH_TASK_FLOW.md) and Attention workflow.

A companion must preserve our stronger completion meaning:

- Queued work maps to waiting, and observed running work maps to working.
- A completed process with an unaccepted report maps to result/review.
- Failed, timed-out or uncertain work maps to attention, with its original
  outcome visible. An animation must not hide a failed task behind other work.
- Success is appropriate only after our independent host acceptance record.
  A model's confident text or a successful tool call is insufficient.
- Disconnected or stale observations become unknown, rather than a permanently
  busy or successful pet. Animation activity is not evidence of worker progress.

This is presentation. It must not start jobs, approve commands, infer reasoning
quality, replay failed tasks, or send source/report content to another model.
It should add no tokens to ordinary worker startup context.

## Optional use of the actual desktop pet

Upstream provides `dsh-pet-standalone`; it does not need the complete DeepSeek
Harness application. It does need its reviewed Node/Electron runtime and
animation assets. These are substantial optional desktop dependencies, so we
do not vendor them into Workbench or add them to its default browser payload.
The current harness does not install or run this external companion automatically.

A separately reviewed bridge could export a bounded, content-free status to
`POST /dsh-pet-7340/work-status` on an explicitly selected loopback instance.
The bridge would own that external status slot and clear it on normal exit;
upstream's slot uses last-writer-wins, so multiple harness writers must not
silently share it. A watchdog is needed for crash/disconnect expiry because
normal exit cleanup alone cannot guarantee that the pet stops showing old work.

The pinned standalone implementation's
[request boundary](https://github.com/PC2005-cloud/dsh-pet/blob/2fa04a5133988a1ca901558e9a18f55845128b41/dsh-pet/src/standalone/request-security.ts)
requires a process capability in `x-dsh-pet-token` for mutations and validates
local Host/Origin information. This is more restrictive than the repository's
root `API.md` sentence claiming all loopback APIs are unauthenticated. Inspect
the implementation for the specific installed mode/version. Do not expose
its listener externally, copy its capability into a worker prompt, disable
its authorization to make a bridge work, or assume DSH-hosted mode has the
same boundary as standalone mode.

Pet conversation, balance requests and generated chatter are independent
features. Keep them disabled for a status-only companion; no provider key or
model request is necessary for displaying host-observed work state. Reusing
the design principles does not require running its Electron application.
