# Workbench access: this Mac and the local network

Workbench controls terminals and agents under your user account. Its access
token belongs only to this installation; it is not a Claude, OpenCode or agy
credential. Normal local use no longer needs copying this token into a browser.

Run commands from your actual Workbench checkout. Pass
`--state-dir /absolute/path` if the installation uses a custom state directory.

## 1. Open locally without copying a token

```bash
bin/workbench-service start
bin/workbench open
```

The second command opens your default browser and connects it automatically.
Afterward, bookmarking `http://127.0.0.1:18787/` is sufficient. The browser stays
signed in for a fixed 30 days, including service restarts. Opening a fresh
connection link starts a new 30-day session; background polling does not extend
the deadline. The service must be running before using `open`.

For a Mac app shortcut, first install the background service and run
`bin/workbench-service install-app`. Open
`~/Applications/Harness Workbench.app` in Finder or keep it in the Dock.
`bin/workbench-service launch` performs the same action from a terminal: it
starts the installed service if stopped, waits for the matching instance to
become ready, and opens the browser. It does not restart an active service.
Both commands require an existing service installed for the same checkout and
state directory. See [Mac app setup](WORKBENCH.md#add-the-mac-app-shortcut).

To open in another browser, run the following command locally and immediately
paste its output into that browser's address bar:

```bash
bin/workbench open --print-url
```

This is a private, single-use link, valid for 60 seconds. Do not post it in chat
or include it in logs. It contains a temporary ticket in the URL fragment, not
the permanent owner token. The page removes the fragment before exchanging it
for an HttpOnly SameSite cookie. Used, expired or pre-restart tickets cannot be
replayed. Generating tickets requires both loopback access and the owner token;
an unauthenticated page cannot mint its own sign-in link.

The CLI bypasses HTTP proxy environment variables and refuses redirects for
this local exchange. It never prints the permanent token or puts it in process
arguments. `--port 18787` selects the HTTP port when a custom port is needed.

## 2. Choose remembered or temporary access

The manual sign-in form has **Remember this browser for 30 days**, enabled by
default. For a shared browser, clear it: the session then lasts at most 12 hours
and is invalidated by a service restart. `bin/workbench open` always creates a
remembered session; use the manual form for temporary access.

Open **Access** in the header or sidebar to inspect signed-in browsers. Each
entry shows a coarse browser/platform label, whether it is remembered or
temporary, its local HTTP or LAN HTTPS transport, and its sign-in and expiration
times. **This browser** identifies the current session. Labels help distinguish
sessions; they are not verified device identities. The panel also shows the
local URL and configured LAN URL/subnet. Use **Refresh** for an updated list.

Choose **Sign out** beside another browser to revoke only that session, or
**Sign out other browsers** to preserve this browser and revoke the others.
**Sign out this browser** returns to the sign-in screen. These actions ask for
confirmation and close the revoked sessions' WebSocket attachments. Persistent
tmux terminals and running jobs continue. Clearing browser cookies removes the
local sign-in but does not revoke a copied cookie; revoke the session through
Access when removing its server-side authorization. The server retains at most
16 sessions; the soonest-expiring session is evicted when necessary.

Remembered sessions live in owner-only `browser-sessions.json` inside the state
directory. The file contains cookie hashes and server-side session data, signed
with the installation token. It does not contain usable cookie bearer values.
Never copy this file or the state directory to another user. Existing remembered
sessions from v0.3 migrate on startup without changing their cookie, CSRF token
or expiration. They receive stable session IDs and the label **Remembered
browser**. Login and revocation save the replacement session file atomically
before changing live access. If that save fails, the action reports an error
and the previous access state remains; fix the state directory and retry.

Token rotation invalidates all remembered browsers at the next start:

```bash
bin/workbench-service stop
mv "$HOME/.local/state/harness-workbench/login-token" \
   "$HOME/.local/state/harness-workbench/login-token.previous"
bin/workbench-service start
bin/workbench open
```

Keep the previous token private until you no longer need rollback. A restored
old token and old session backup can restore old access, so do not restore them
after revocation. Never delete job, plan or terminal databases to fix login.

## 3. Prepare access from another device on your LAN

By default the service listens only on `127.0.0.1:18787`. Another computer or
phone cannot use that address to reach your Mac. Direct LAN access is optional,
uses a separate HTTPS listener, and remains disabled until explicitly configured.

Choose the Mac's current private IPv4 address and the client subnet from your
network settings. Reserve the address in your router if possible. The values
below are examples, not addresses to copy unchanged:

```bash
bin/workbench lan-setup \
  --lan-host 192.168.1.40 \
  --lan-subnet 192.168.1.0/24
```

This prepares `https://192.168.1.40:18788`, a private local CA and a server
certificate. It prints the public CA certificate path. It does not change an OS
trust store, firewall, router or port-forwarding rule. Only the configured IPv4
address is bound, and clients outside the selected subnet are rejected. Wildcard,
public and loopback bind addresses are refused for this listener. There is no
plaintext LAN mode or unauthenticated remote API.

Repeating `lan-setup` with the same healthy configuration reuses its identity.
Changing the address, subnet or port requires disabling the existing LAN
configuration first. Configuration, keys and certificates must be owner-only
regular files inside private state directories; linked or unsafe files are
rejected.

Install **only `workbench-ca.crt`** on your intended client, transferring it
through a trusted local method. Keep all `.key` files on the Workbench host.
Check the certificate fingerprint against the host before trusting it:

```bash
openssl x509 -in /actual/path/to/workbench-ca.crt \
  -noout -subject -fingerprint -sha256
```

- On another Mac, import the certificate into Keychain Access and set its TLS
  trust as described in [Apple's certificate trust guide](https://support.apple.com/guide/keychain-access/change-the-trust-settings-of-a-certificate-kyca11871/mac).
- On iPhone or iPad, install the certificate profile, then enable its trust under
  Settings → General → About → Certificate Trust Settings. A manually installed
  certificate is not automatically trusted for TLS. See
  [Apple's instructions](https://support.apple.com/en-us/102390).
- For another OS or a browser with its own trust store, import the public CA
  through that device's certificate settings. Trust-store installation on those
  clients is not automated or claimed as verified here.

Do not bypass a browser certificate warning. Verify that the intended CA is
trusted and the URL IP matches the certificate. The generated server certificate
lasts 365 days; renewal is an operator action, not an automatic background task.
The local HTTP workflow does not require any certificate installation.

## 4. Enable and pair the remote browser

After preparing client trust, finish active agent jobs before restarting:

```bash
bin/workbench-service stop
bin/workbench-service start
bin/workbench open --lan --print-url
```

Paste that private one-use URL into the client browser within 60 seconds. Bookmark
the plain HTTPS address after sign-in. Alternatively, open the HTTPS address and
use the token from `bin/workbench token` once. LAN sessions use a separate Secure
HttpOnly cookie and cannot authenticate the local HTTP endpoint. LAN tickets are
bound to the exact configured HTTPS origin and cannot be redeemed locally.

`bin/workbench open --lan` opens the HTTPS page in the host's default browser;
that browser also needs to trust the certificate. The server's certificate and
the Workbench login serve different purposes: TLS protects the connection,
while the login authorizes control of the workspace.

This remains a single-owner service. Anyone you authorize has your Workbench
permissions; it is not multi-user access control. Do not port-forward it to the
Internet. A guest Wi-Fi network may block device-to-device connections. The Mac
must be awake and its firewall must permit the configured listener.

## 5. Disable LAN or recover access

Inspect configuration and certificate health before changing it:

```bash
bin/workbench doctor
bin/workbench doctor --json
bin/workbench lan-status
```

`doctor` checks configuration, built UI assets, the local health endpoint and
whether its PID holds the selected state's HTTP-owner lock. It includes LAN
diagnostics. It does not start or restart a service, create a login ticket,
repair state, or probe provider accounts and quota. `--json` includes structured
details and the responding PID. Use the matching `--state-dir`, `--config` and
`--port` when diagnosing a custom local instance.

Malformed or excessively nested JSON in configuration or health responses is
reported as invalid/unavailable rather than escaping as a parser error. The
original configuration is left intact. A malformed connection-ticket response
produces a bounded diagnostic without copying the response body into the error.

`lan-status` always prints JSON with enabled configuration, origin, allowed
subnet, certificate dates and SHA-256 fingerprints for the leaf and CA. It
reports unsafe files, invalid certificates and upcoming expiry without printing
private keys or login tokens. This inspects saved configuration and certificates;
it does not prove that a remote device can reach the listener or trusts its CA.
Both diagnostic commands exit with status 1 when a reported health check fails.

Renew an enabled LAN certificate while retaining the trusted CA:

```bash
bin/workbench lan-renew
bin/workbench lan-status
```

After active work finishes, stop and start Workbench to load the renewed
certificate. Existing clients keep the same CA trust. New leaf certificates and
keys are staged in `tls-<address>/leaf-<id>/`; an atomic configuration update
selects the complete pair. The CA certificate and key stay at the root of
`tls-<address>/`. Previous leaf files remain available rather than being
overwritten. A failed generation or activation preserves the enabled pair.
Do not move or replace the CA directory for routine renewal.

To disable LAN access:

```bash
bin/workbench lan-disable
bin/workbench-service stop
bin/workbench-service start
bin/workbench open
```

This removes the LAN listener configuration and retains certificates, workspace
data and local access. Revoke individual LAN browser sessions through **Access**,
or rotate the owner token using step 2 to invalidate all remembered browsers.
If the Mac's address changes, disable LAN,
prepare the new address, install the new address's CA on the client, then restart.
Re-enabling the same address reuses its healthy leaf, including a previously
renewed one, or prepares a replacement for a missing, damaged or expired leaf
using the retained CA. Remove an old address's CA from client trust when no
longer used.

Setup, renewal and disable operations share a lock; if another operation is in
progress, wait for it to finish and retry. New CA generation is staged before
publication, so a failed attempt can be retried. An older partial setup with an
intact CA certificate/key pair can recover a missing leaf. Missing or mismatched
CA files require restoring the original pair; an expired CA needs a deliberate
new trust setup. Neither diagnosis nor renewal installs certificates into any
OS trust store.

If a connection link expires, run `open` again. If a remembered browser loses its
cookie, reconnect it; the job and terminal history remains. Malformed session or
LAN configuration files fail startup rather than disabling access checks. Inspect
the service log, preserve the offending file privately, and restore a valid file
or move `browser-sessions.json` aside while stopped to forget remembered sessions.

For access over an existing SSH connection without installing a LAN certificate,
use the [SSH forwarding recipe](WORKBENCH.md#linux-server-deployment-through-ssh). Keep the
server's loopback binding and use its token once in the forwarded browser.

## 6. Kubernetes Pod and HTTPS reverse proxy

For a single-owner Harness Pod, see [Workbench in a Kubernetes pod](WORKBENCH_K3S.md).
Port-forward uses the local loopback login above; an HTTPS reverse proxy uses the
optional `public_origin` setting in `config.json` and requires the proxy to keep
the public `Host` and send `X-Forwarded-Proto: https`. Public-origin sessions use
a separate Secure Host-only cookie and cannot authenticate the local HTTP listener.
Do not expose either transport without TLS and access control.
