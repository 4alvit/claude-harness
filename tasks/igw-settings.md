# Configure IGW in Inverter Desktop

This is a task template, not permission to modify a running installation by itself.
The orchestrator supplies the task's actual inputs and requested execution mode.

## Required task inputs

- Target: installed **Inverter Desktop** application, or a specifically identified development build. Never assume the repository checkout is the installed version.
- Operation: `inspect`, `configure`, or `verify`.
- Gateway HTTPS base URL: a real URL supplied by the user or an explicitly authorized source. Never use the example hostname from the UI.
- Gateway API token: `preserve existing`, `user enters in UI`, or `empty` only when the user confirms this endpoint needs no bearer token. The current harness does not have a secret-store reader.
- Access mode: `direct HTTPS` or `Cloudflare Access`. The latter requires both the Access Client ID and Client Secret, provided through the same secret handling route.
- Transport policy: `preserve MQTT` by default; `IGW only` only when explicitly requested.
- Success target: `saved and connection tested` or `IGW active with fresh telemetry`. These are different outcomes.

If missing inputs prevent a change, inspect the relevant nonsecret UI first and return the precise missing input. Do not search unrelated projects, shell history, password stores, or cloud accounts for credentials. Existing session authorization remains valid; do not ask again for an already authorized settings save.

## What the checked-in application actually does

Source inspection on 2026-10-01, checkout `d96b2be`:

- Application name is **Inverter Desktop**, bundle identifier `com.alvit.inverter-dashboard`.
- Open the dashboard's **Settings** button. The window is titled **Configuration**. Select **Remote Gateway** in its sidebar. This is core configuration, not **Plugins → Settings**.
- The fields are **Enable remote gateway**, **Gateway URL**, **Cloudflare Access Client ID (optional)**, **Cloudflare Access Client Secret (optional)**, and **Gateway API Token**.
- A first-run **Welcome — Setup** window instead has **Main → Remote IGW**, the same connection fields, **API Bearer Token**, **Test connection**, and **Save & Continue**.
- A URL must be HTTPS with a system-trusted certificate, contain no username/password, query, or fragment, and point to the gateway base URL. Redirects are not followed. A trailing slash is allowed.
- Direct HTTPS uses empty Access fields. Cloudflare Access uses a complete ID/secret pair. The gateway bearer token and Cloudflare Access service credentials are different credentials; a Cloudflare Tunnel connector token belongs in neither field.
- **Test connection** makes an authenticated GET to `/health`. It does not save the form. `OK (...) — MQTT connected/disconnected/unknown` describes the gateway health reply; it does not prove the desktop is using IGW or receiving fresh telemetry.
- With MQTT and IGW configured, reachable MQTT wins. IGW is failover, with periodic attempts to return to MQTT. Do not clear the MQTT host merely to obtain an IGW badge.

Prefer the observed installed UI over stale selectors. Internal field IDs, when an existing authorized accessibility/DOM tool exposes them, are `gateway_enabled`, `gateway_url`, `gateway_access_client_id`, `gateway_access_client_secret`, `gateway_api_token`; the setup form adds the `setup_` prefix to text field IDs. These IDs do not imply that native accessibility exposes a DOM.

## Execution

1. Read the harness instructions and use only tools actually exposed in the current MCP session. Confirm the intended application and capture a fresh, focused UI observation. If a local authentication dialog appears, return the exact required user action without collecting its password.
2. For `inspect`, report the visible connection mode, nonsecret endpoint, enabled state, and any validation message; stop without saving. Treat credential fields as present/absent only. Avoid including screenshots or raw accessibility text containing credentials in reports.
3. For `configure`, note the public fields being changed and whether secret fields must be replaced. Never reset all settings, edit the encrypted application configuration directly, or replace unrelated MQTT, device, tariff, plugin, or control settings.
4. Open **Remote Gateway** or the first-run **Remote IGW** form. Fill the actual URL and enable the gateway. Use existing credentials unchanged when instructed to preserve them. For new secrets, prepare the relevant form and return `needs_input` for the user to enter them locally. Resume in a new run after the user finishes. Never send raw secrets to the model or place them in task text, command-line arguments, logs, or screenshots. Observe only masked secret fields after local entry.
5. For a direct endpoint, ensure both Access fields are blank when that change is part of this task. For an Access-protected endpoint, set both fields together. Do not copy a secret into a public URL or the wrong field.
6. Click **Test connection** once and wait for its result. Read the result before retrying. A failed test normally leaves the new form unsaved: diagnose the displayed error and correct only known input mistakes. Save an unreachable configuration only if that is part of the requested operation.
7. If the requested configuration passes its test, click **Save** or **Save & Continue**. Saving is included in a `configure` request. Observe **Settings saved successfully** for the normal settings window, or the completed setup transition. Reopen the section and verify the public URL/enabled state persisted without revealing the secret fields.
8. Return to the dashboard and read its transport badge and telemetry status. **IGW** plus **Live data** (or the corresponding localized label) is the relevant live-data evidence. A connected badge with **Stale data** or **Waiting for data** is not fresh telemetry. Observe a later refresh when practical; don't test by issuing physical control commands.
9. When `preserve MQTT` is requested and MQTT remains active, report that the IGW configuration was saved/tested but live IGW transport was not exercised. Only an explicitly requested `IGW only` task permits clearing the MQTT host; retain enough nonsecret information to restore it, then save and verify the new transport.

## Diagnosing without expanding the task

- Partial Access pair: complete the authorized pair, or clear both for a confirmed direct endpoint.
- HTTP 401/403: distinguish gateway bearer authentication from Cloudflare Access. Do not invent or rotate credentials.
- HTML/login page or redirect: likely the wrong endpoint or Access configuration; report the sanitized error and the known hostname.
- Certificate/DNS failure: report the error. Do not disable TLS verification or substitute a guessed host/IP.
- `/health` succeeds but reports upstream MQTT disconnected: the gateway can answer while inverter telemetry is unavailable. Preserve this distinction in the result.
- Saved successfully but no fresh data: report a partial outcome. Check visible telemetry status; do not toggle ESS, DRY, pumps, charging, or setpoints as a connection test.
- Unsaved input fails: close/discard only this task's edits if the UI supports it. If a saved change must be reverted, restore only the values known before this task. A credential-free export is not a full credential rollback.

## Completion report

Return: operation; application/build identified; public fields changed; connection test result; save/persistence evidence; active transport; telemetry freshness; unresolved blocker; next required input. Describe secrets only as `preserved`, `entered locally`, `absent by request`, or `not supplied`. Use the harness result format when one is defined.

## Repository references

- `inverter-desktop/docs/gateway-connection.md`
- `inverter-desktop/src/Config.vue`
- `inverter-desktop/src/components/SetupWizard.vue`
- `inverter-desktop/src/connectionPolicy.ts`
- `inverter-desktop/src/components/StatusBar.vue`
- `inverter-desktop/src-tauri/src/gateway.rs`
- `inverter-desktop/src-tauri/src/lib.rs` (`test_gateway_connection`)
