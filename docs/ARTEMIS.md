# Optional Android tools through ARTEMIS

The `mobile-observe` and `mobile` profiles let a bounded Claude worker inspect
or operate one explicitly configured Android device. They work with FCC and
`claude-native`. The parent remains the coordinator: it supplies the task,
selects tools, checks evidence and decides whether the result is accepted.

This integration uses the Android helper and protocol from
[Google ARTEMIS](https://github.com/google/artemis/tree/351ca8422f7b5b54e80a9c1ce03a222e02415b6b),
pinned to `351ca8422f7b5b54e80a9c1ce03a222e02415b6b`. It provides individual
device operations, not the separate ARTEMIS autonomous planner. No extra model
key is needed by this adapter; the selected Claude/FCC route still needs its
own authentication and availability. Upstream benchmark results do not prove
reliability on your device or application.

An optional [helper input-focus patch](../mobile/helper-patches/input-focus/README.md)
has separate source provenance and build instructions. Its offline build and
synthetic regressions passed; text input remains unqualified on the tested
Android 9 WebView. It is not included by `setup-artemis install`, does not alter the adapter's focus guards,
and must not be confused with the original bundled APK because both retain the
same package version.

## Scope and architecture

![Optional ARTEMIS workflow and its evidence boundaries](assets/mobile-artemis.svg)

```mermaid
flowchart LR
    P[Parent coordinator] --> W[Bounded Claude worker]
    W --> M[Selected ARTEMIS MCP tools]
    M --> L[Exclusive device session lock]
    L --> I[Verify target identity]
    I --> A[Explicit loopback ADB endpoint]
    A --> D[Bound Android transport]
    D --> H[ARTEMIS helper HTTP]
    D --> S[ADB screenshot and app commands]
    H --> E[Bounded observations and action results]
    S --> E
    E --> W
    W --> R[Report for independent acceptance]
```

The helper connection travels through the same selected ADB transport as the
device checks. There is no separately configured helper port that could point
to another phone. A remote installation must supply its own authenticated
loopback tunnel to its dedicated ADB server; the harness does not create, repair
or stop that tunnel. Never expose ADB on a public or shared LAN interface.

`mobile-observe` exposes only `take_screenshot` and `get_ui_hierarchy`.
`mobile` additionally exposes `tap`, `long_press_on`, `swipe`, `back`,
`launch_app`, `stop_app`, `open_link`, `focus_and_input_text`,
`focus_and_clear_text`, `erase_one_char` and `press_key`.
There is no arbitrary shell or APK installation tool in either profile.

These profiles are excluded from `full` and default setup. An ordinary workspace
task does not start the adapter, load its schemas or receive Android instructions.
Selecting only `mcp__artemis__get_ui_hierarchy` does not require an image-capable
FCC route. Selecting `take_screenshot` does. The parent MCP catalog stays at
five tools; normal capability discovery exposes the optional profiles on demand.
Documentation and diagrams are not worker context or browser JavaScript.

Measured on October 17, 2026, the compact JSON tool catalog is **681 UTF-8
bytes** for the two observation tools and **5,074 bytes** for all thirteen
tools. Shared worker instructions plus the selected mobile instructions total
**4,301 bytes**. These are byte counts, not a tokenizer estimate or the entire
provider request: Claude's own system prompt, reporting schema, task and later
observations are additional. Workspace instructions remain **4,627 bytes** and
full-profile instructions **12,873 bytes**, byte-for-byte unchanged from the
pre-integration revision. No JavaScript or browser asset code is added.

## Prerequisites

- A working harness backend on macOS or Linux. Run the lifecycle installer with
  Python 3.13+ on macOS or Python 3.11+ on Linux, providing `waitid`/`WNOWAIT`
  process controls. Missing controls are rejected before installation writes or
  command launch. The separate ARTEMIS runtime uses managed Python 3.12; it does
  not replace the Python interpreter running `setup-artemis`.
- Git and `uv` for the pinned optional installation. Installation is explicit
  and may download upstream dependencies; ordinary setup does not do so.
- An authorized Android device or emulator running API 24 or newer. Android
  5.1/API 22 is unsupported by this helper; there is no silent legacy fallback.
- A dedicated loopback ADB endpoint and exact target identity. USB serial alone
  is insufficient: some devices ship with the same placeholder serial. Record
  the model and Android ID as well, and reject ambiguous transports.
- The compatible ARTEMIS helper already installed and explicitly enabled by
  its operator, with its bearer token held in a private file. Runtime discovery,
  health checks and observation never install an APK, change accessibility
  settings, revive a service or stop another automation framework.

The optional installer owns only its recorded local runtime. It does not change
global agent rules, existing MCP entries, device applications or other projects.
Do not use upstream `start.sh` or `mcp --install all` as a substitute: those have
broader installation and configuration behavior.

## Install, configure, start and remove

Install into the current checkout, separately from the primary FCC/native
environment:

```bash
# First obtain the matching CPython 3.12 wheel from the official Pillow release.
# Supply an absolute path; the installer verifies the reviewed filename/hash/size.
python3 bin/setup-artemis install \
  --pillow-wheel "$HOME/Downloads/pillow-13.0.0-cp312-cp312-macosx_11_0_arm64.whl"
python3 bin/setup-artemis status
```

The installer checks out the exact revision above under
`.state/artemis/runtime`, uses the committed `uv.lock` and an isolated managed
Python 3.12 environment, then applies a separate reviewed **Pillow 13.0.0**
wheel overlay. The pinned upstream lock contains Pillow 12.3.0; the overlay
updates only Pillow and preserves the upstream source and lockfile. The
upstream `pillow>=10.0.0` constraint permits this version. Installation does not
accept the old locked version as a completed, qualified runtime.

Download the matching CPython 3.12 wheel for the target macOS/Linux architecture
from the [official Pillow 13.0.0 release](https://pypi.org/project/pillow/13.0.0/#files).
The [versioned installer metadata](../mobile/pillow-overlay/manifest.json) is the
authority for accepted filenames, sizes and SHA-256 hashes. The command above
uses the Apple Silicon wheel; choose the listed wheel for your target platform. Other wheels, source archives, missing files and
incorrect hashes are rejected before runtime changes. The OS, architecture,
libc and minimum platform version must also be confirmed; an unknown or
incompatible platform is refused before changing an existing installation.
The overlay install is
offline and does not resolve or update other dependencies. A receipt records
its exact identity. Local launch/check refuses an old installation without the
reviewed overlay; follow the explicit install procedure after closing its
sessions. This affects only the Harness-managed runtime, not a separately
installed ARTEMIS checkout or running pilot.
`status` reports recorded installation state; `check` and actual launch also
verify the selected runtime. Neither command establishes device acceptance.
Direct MCP initialization and catalog discovery remain available without
Pillow or a target configuration. Direct text-only helper operations do not use
the image decoder. Screenshot operations require the reviewed Pillow version
before configuration/dispatch and again before image transport and decoding;
failure must not be reported as an uncertain dispatched action. The managed
launcher still requires its complete reviewed runtime, even for a text-only
task.
Its local cache, interpreter and ownership receipt stay under `.state/artemis`.
It does not use npm, start a device service or register an MCP server globally.

Installation commands have time and output limits. In the main-thread CLI,
Ctrl-C or SIGTERM during a command's launch or execution requests cancellation
without abandoning the newly created child. Cleanup verifies that the child is
still owned, signals its process group before reaping the leader, and waits at
most three seconds for that child. Repeated signals do not interrupt this
cleanup. After successful cleanup, Ctrl-C exits with status 130 and SIGTERM with
143; an unconfirmed cleanup reports an error instead.

These guarantees cover the installer's own command process groups. They do not
cover SIGKILL, descendants that detach into another group, or uninterruptible OS
processes. Library callers running installation in another thread must manage
process signals in their main thread. Installation is not transactional:
interruption can leave a partial managed runtime and a failure receipt. Check
`setup-artemis status` before retrying; do not infer device provisioning from a
successful local installation or cleanup.

### Prepare the helper and its credential explicitly

Skip device provisioning when another ARTEMIS installation already owns the
helper. Reuse its existing token and transport. A different token pushed to the
same helper invalidates the other client's authentication.

#### Existing helper: locate its token without displaying it

The pinned upstream defaults to
`Path(tempfile.gettempdir()) / "artemis/helper-token/session.token"` on both
macOS and Linux. Run this under the same user and with the same `TMPDIR` as the
ARTEMIS process that provisioned the helper. A launcher that supplied its own
`AccessibilityHelperManager(token_path=...)` uses that path instead; consult
that launcher's configuration. Do not generate a replacement token merely
because the default path is absent.

This command prints only the existing file's path and sets owner-only access.
It does not read, copy or rotate the token:

```bash
set -euo pipefail
ARTEMIS_CREDENTIAL_FILE="$(python3 -I - <<'PY'
import os
from pathlib import Path
import stat
import tempfile

path = Path(tempfile.gettempdir()) / "artemis/helper-token/session.token"
info = path.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
    raise SystemExit("Expected an existing regular token file owned by this user")
path.chmod(0o600)
print(path)
PY
)"
test -n "$ARTEMIS_CREDENTIAL_FILE"
export ARTEMIS_CREDENTIAL_FILE
```

For a custom existing path, assign `ARTEMIS_CREDENTIAL_FILE` to that absolute
path, verify that it is your regular file, and apply `chmod 600` to it. Never
`cat` the token into a chat, command argument or issue. Pass the file path to
`configure --credential-file`, then run `check` and the explicit `probe` below.
If the token is absent or rejected, reconcile it with the process that owns
the helper. Our worker does not push authentication or revive that service.

#### New helper: explicit operator installation and authentication

This is a one-time **device-changing procedure**, separate from
`setup-artemis install`: it may install or upgrade `com.artemis.helper` to the
bundled version, enables its accessibility service, creates a private host
token if absent, and pushes that token to the selected device. If Android
rejects enabling the service, upstream opens Accessibility settings so you can
enable it manually. It does not call `attach`, create a forwarding port, stop
UIAutomator or run the autonomous planner. Close other clients of this device
before proceeding; do not use this procedure to take over an existing shared
helper with a different credential.

Install Android Platform Tools (`adb`) on the operator's machine first. Supply
the exact identity you have independently checked, not values copied from the
first available device. The snippet rejects duplicate serials, binds to the
selected transport ID and rechecks model, Android ID and API level before each
upstream device operation. It verifies the bundled APK's fixed SHA-256 before
any device query. Replace every example value, and run from the harness root:

```bash
set -euo pipefail
export ARTEMIS_SETUP_HOST=127.0.0.1
export ARTEMIS_SETUP_PORT=5037
export ARTEMIS_SETUP_SERIAL=YOUR_EXACT_SERIAL
export ARTEMIS_SETUP_MODEL='YOUR EXACT MODEL'
export ARTEMIS_SETUP_ANDROID_ID=0123456789abcdef
export ARTEMIS_CREDENTIAL_FILE="$HOME/.config/claude-harness/artemis-helper.token"

ARTEMIS_KEEP_DEVICE_AWAKE=false ARTEMIS_HELPER_AUTO_INSTALL=false \
ARTEMIS_HIERARCHY_BACKEND=helper \
  .state/artemis/runtime/.venv/bin/python -I - <<'PY'
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

def require(ok, message):
    if not ok:
        raise SystemExit(message)

host = os.environ["ARTEMIS_SETUP_HOST"]
port = os.environ["ARTEMIS_SETUP_PORT"]
serial = os.environ["ARTEMIS_SETUP_SERIAL"]
model = os.environ["ARTEMIS_SETUP_MODEL"]
android_id = os.environ["ARTEMIS_SETUP_ANDROID_ID"]
require(host in ("127.0.0.1", "::1"), "Use an explicit loopback ADB endpoint")
require(port.isdecimal() and 1 <= int(port) <= 65535, "Invalid ADB port")
require(serial and not any(c.isspace() for c in serial), "Invalid serial")
require(re.fullmatch(r"[0-9a-f]{16}", android_id), "Invalid Android ID")
adb = shutil.which("adb")
require(adb is not None, "Install Android Platform Tools first")
base = [adb, "-H", host, "-P", port]
runtime = Path.cwd() / ".state/artemis/runtime"
apk = runtime / "packages/artemis-accessibility-helper/ArtemisAccessibilityHelper.apk"
require(hashlib.sha256(apk.read_bytes()).hexdigest() ==
        "133e373fe03615c251cd74b03a38539c844d09a074954bca2d2dde6684561969",
        "Bundled APK differs from the reviewed version")

def run(argv):
    # Capture output; never print commands or a possible bearer token on errors.
    try:
        return subprocess.run(argv, text=True, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise SystemExit("ADB operation unavailable or timed out; inspect before retrying") from None

listing = run(base + ["devices", "-l"])
require(listing.returncode == 0, "Cannot query the selected ADB endpoint")
rows = [line.split() for line in listing.stdout.splitlines()
        if line.split() and line.split()[0] == serial]
require(len(rows) == 1 and rows[0][1:2] == ["device"], "Target absent, ambiguous or unauthorized")
ids = [item.split(":", 1)[1] for item in rows[0] if item.startswith("transport_id:")]
require(len(ids) == 1 and ids[0].isdecimal(), "A unique transport ID is required")
bound = base + ["-t", ids[0]]

def verify_identity():
    for query, expected in ((["getprop", "ro.product.model"], model),
                            (["settings", "get", "secure", "android_id"], android_id)):
        reply = run(bound + ["shell", *query])
        require(reply.returncode == 0 and reply.stdout.strip() == expected, "Target identity changed")
    reply = run(bound + ["shell", "getprop", "ro.build.version.sdk"])
    require(reply.returncode == 0 and reply.stdout.strip().isdecimal()
            and int(reply.stdout.strip()) >= 24, "Android API 24 or newer is required")

def bound_adb(arguments):
    require(arguments[:2] == ["-s", serial], "Refusing an unexpected upstream target")
    verify_identity()
    return run(bound + arguments[2:])

verify_identity()
token = Path(os.environ["ARTEMIS_CREDENTIAL_FILE"])
require(token.is_absolute(), "Use an absolute credential path")
token.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
parent = token.parent.lstat()
require(token.parent.resolve() == token.parent and stat.S_ISDIR(parent.st_mode)
        and parent.st_uid == os.getuid() and not parent.st_mode & 0o077,
        "Credential directory must be private, owned and not symlinked")
if token.exists() or token.is_symlink():
    info = token.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and info.st_nlink == 1 and not info.st_mode & 0o077,
            "Existing credential must be a private regular file owned by you")
    require(re.fullmatch(r"[0-9a-f]{32,128}", token.read_text().strip()),
            "Existing credential is invalid; refusing to replace it")

from artemis.runtime.helper_manager import AccessibilityHelperManager
manager = AccessibilityHelperManager(run_adb=bound_adb, token_path=token)
version = manager.installed_version(serial)
require(version is None or version <= 6, "A newer helper is installed; reconcile versions manually")
# Upstream can fall back to an in-memory token when persistence fails.
# Refuse provisioning/delivery unless the exact token is retained privately.
try:
    token_value = manager.host_token()
    info = token.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and info.st_nlink == 1 and not info.st_mode & 0o077,
            "Persisted credential must be a private regular file owned by you")
    require(token.read_text().strip() == token_value,
            "Credential persistence mismatch; no token was delivered")
except (OSError, UnicodeError):
    raise SystemExit("Credential persistence failed; no token was delivered") from None
result = manager.provision(serial, force=False, install=True)
require(result.ok, "Enable the helper in Android Accessibility settings, then inspect and retry")
require(manager.push_token(serial), "Token delivery unconfirmed; preserve the file and inspect before retrying")
print("Helper provisioned; credential preserved privately. Run configure, check and probe next.")
PY
```

`bound_adb` is the pinned manager's supported `run_adb` callback; it replaces
the manager's serial selector with the verified transport and supplies the
explicit host and port on every call. The token is never present in shell
history or printed by the snippet. Upstream `push_token` does pass it briefly
as an argument to the `adb` child process, so privileged local process
inspection can see it during that operation. Perform provisioning only on the
trusted operator machine. Do not enable shell tracing around credentials.

An existing valid token file is reused byte-for-byte; an invalid one is not
replaced. The snippet verifies that the exact token is stored in a private file
before provisioning or delivery, and refuses an upstream in-memory fallback.
If setup fails after creating the file, keep it for inspection and
resume with the same path. Do not delete it to force a new token. No success
message here establishes application correctness; the explicit adapter probe
still needs to confirm the expected helper version and authentication.

### Configure the target

Create a target only after the operator has verified these identifiers. Replace
all example values; the command validates local inputs and never discovers a
device or copies its credentials:

```bash
python3 bin/setup-artemis configure \
  --adb-host 127.0.0.1 --adb-port 5037 \
  --serial YOUR_EXACT_SERIAL --model YOUR_EXACT_MODEL \
  --android-id 0123456789abcdef --min-api 24 \
  --package com.example.authorizedapp \
  --credential-file "$ARTEMIS_CREDENTIAL_FILE"
python3 bin/setup-artemis check
python3 bin/setup-artemis probe
```

The credential file must contain the existing helper session's token, be owned
by you, and have private permissions. `--package` is repeatable. Add
`--origin https://example.com` only when the task needs that exact HTTPS origin.
Extra numeric keys require explicit repeated `--keycode` options, for example
`--keycode 26` for Power. Do not enable it for an ordinary menu test. Permission
for a key does not bypass foreground-window checks: Power cannot automatically
wake or unlock a device whose active lock screen is outside the configured
application scope. Restore that state manually; do not add SystemUI merely to
bypass the check.
The generated target is `.state/artemis-target.json`; `--config` selects a
different absolute private path. Invalid configuration preserves the old file.

`check` is local. `probe` is the explicit read-only connection test: it acquires
the target lock, verifies identity and helper authentication/version, and sends
no input or screenshot request. A failed probe performs no repair.

There is no permanent ARTEMIS daemon. A selected worker starts a stdio process
through `bin/artemis-mcp` and closes it when the session ends. Stop a worker with
the ordinary harness cancellation command; do not kill an unrelated ADB server
or tunnel. To remove the optional installation after closing its sessions:

```bash
python3 bin/setup-artemis uninstall
```

Uninstall refuses an active installation lease or unrecognized ownership. It
removes only its managed runtime/cache/interpreter and preserves the target
configuration, external credential file, existing device helper and transport.
A small retained lock directory prevents concurrent lifecycle operations from
silently acquiring different lock files. Remove unused profile configuration
separately if desired; uninstall does not rewrite other MCP entries.

### Explicit targeted input mode

Targeted input is **experimental, opt-in and not device-qualified**. Software
validation and source delivery do not establish physical text-entry or clearing
acceptance. No helper is provisioned automatically.

The optional `targeted_input_v1` protocol binds text input to a helper-selected
field before attempting a change. The [targeted-input source package](../mobile/helper-patches/targeted-input/README.md)
provides the optional helper patch, pinned build recipe and portable regressions.
It requires a separately reviewed helper that advertises this capability in its authenticated `/ping` response. The
original bundled APK and the optional legacy input-focus patch do **not**
provide it. `setup-artemis install` does not provision such a helper. Physical
typing and clearing with this new protocol still require device qualification;
synthetic protocol tests are not application acceptance.

To opt in, add this object to the private target configuration, then start a new
adapter session. Use the exact package of the operator-approved keyboard:

```json
{
  "targeted_input": {
    "protocol": 1,
    "ime_packages": ["org.example.keyboard"]
  }
}
```

This is an addition to the existing configuration, not a complete configuration
file. The IME list may be empty and is separate from `packages`: keyboard names
must not appear in both lists. Without this object, the existing strict legacy
behavior is unchanged. Missing or incompatible helper capabilities cause a
refusal before any preparatory tap; there is no fallback to legacy text input.

The separate IME list permits observation of a current `input_method` window
alongside the allowed application. It does not authorize launching the keyboard,
typing into it, or targeting it with gestures. Hierarchy results filter out its
nodes; full-display screenshots can still contain the keyboard and suggestions.
Ordinary tap, key, navigation and application controls retain their existing
window rules.

For `focus_and_input_text` and `focus_and_clear_text`, a visible keyboard requires
the intended application field to be already focused. The adapter will not hide
the keyboard or tap another field as a repair. When no keyboard is visible, the
existing strict-scope initial tap remains available. The subsequent input flow
is:

1. Check a fresh hierarchy for one requested, enabled, visible, non-password
   application field and exact window, bounds and coordinates.
2. Prepare a short-lived, one-use ticket in the helper. The helper must verify
   the complete live window scope and a refreshed focused editable node with
   `ACTION_SET_TEXT` support. Only an explicitly allowed, noneditable focus in
   an actual input-method window may accompany it.
3. Commit once using that ticket and the same helper instance and authorization
   generation. The helper revalidates the retained node, window, focus and field
   contents before one text action. A changed, expired or ambiguous target is
   rejected without substituting another field.
4. Obtain a fresh hierarchy or screenshot to verify the application result.

Tickets and field contents are not exposed in worker receipts. Tickets expire
after five seconds and cannot be replayed. A confirmed refusal before text
dispatch is distinguished from an unknown outcome after a possible action; an
earlier preparatory tap still counts as a dispatched operation. Neither outcome
triggers an automatic retry. A successful commit confirms dispatch only.

The helper still requires `refresh()` to succeed and the refreshed node to remain
focused. This mode does not bypass the previously observed Android 9 focus
inconsistency. The initial scope is one visible application field with bounded,
unchanged geometry; split-screen, overlays and ambiguous windows are refused.
Repeated node and focus checks are not atomic with Android application changes
and do not create an Android security sandbox.

## Select the profile

After installing the optional runtime and configuring its explicit target,
generate only the profiles you need:

```bash
python3 bin/setup --backend claude-native --profile mobile-observe --profile mobile
# For an existing FCC installation, use --backend fcc instead.
python3 bin/doctor --profile mobile-observe
```

`doctor` verifies local adapter prerequisites. It does not prove that a phone is
currently reachable, that a model request succeeds or that an application test
passes. Run an explicit target probe before the first task. Keep credentials and
generated configuration out of Git and out of prompts.

## Bounded task examples

Read only the accessibility hierarchy with a native worker:

```bash
python3 bin/harness run --backend claude-native --profile mobile-observe \
  --only-tools mcp__artemis__get_ui_hierarchy --model sonnet \
  --workdir "$PWD" --timeout 90 --max-turns 4 \
  --prompt 'Inspect the configured application hierarchy once. Summarize visible controls. Do not claim visual verification or perform any action.'
```

Inspect a screen with FCC, using a currently admitted image-capable route:

```bash
python3 bin/harness run --backend fcc --profile mobile-observe \
  --only-tools mcp__artemis__take_screenshot --model qwen \
  --workdir "$PWD" --timeout 90 --max-turns 4 \
  --prompt 'Inspect the configured application once. Describe only what is visible; do not transmit private screen details elsewhere or infer hidden state.'
```

For an authorized interaction, select `mobile` and only its required tools.
For example, a menu smoke test needs screenshot, tap and hierarchy; it does not
need application launch, text entry or power keys. A useful task states the
starting application, exact menu to open, expected evidence, maximum actions,
and the state to restore. The coordinator can submit the same profile and exact
tool names in `act` mode. A read-only subset also admits `read` mode.

Start with `--dry-run` to inspect the planned route and context without a model
or device operation. Do not interpret a successful dry run as a passed test.

## Observations, actions and privacy

The device lock covers the MCP session so two harness workers cannot interleave
a multi-step interaction on the same target. Independent software outside this
adapter is not covered by that lock. Target changes or transport replacement
must fail closed; do not substitute the first connected device.
The lock uses Android identity across checkouts, endpoints and USB/TCP serial
aliases. Devices with a cloned Android ID serialize conservatively rather than
risk simultaneous control. Serial, model and transport verification still
apply independently; the lock is not proof of identity or an OS sandbox.
Each isolated worker also checks a digest of every validated configuration
field against the configuration used to acquire that lock. If configuration
is replaced between the parent read and worker startup, the worker refuses
before any device connection and the session closes. This comparison includes
the credential file path, never the credential contents. Start a new session
after changing target configuration.

An input command returning successfully establishes dispatch, not the intended
screen outcome. Verify with a fresh observation. If a deadline expires after
dispatch, the outcome is unknown; there is no automatic action replay. Resolve
the state before retrying. Power is especially sensitive because a repeated
toggle can undo the intended result; it requires explicit key permission and
independent state evidence.

Screenshots capture the **full display**, including system bars; they are not
cropped to the allowed application. Results report their actual pixel dimensions,
`capture_scope: full_display` and `app_isolated: false`. They may contain camera
images, account details or messages. They are bounded image results, not
unbounded base64 text. The selected worker model can receive those images:
local ADB transport does not imply local model inference.

Hierarchy is different: the adapter filters nodes outside configured packages
and reports `filtered_nodes` and `full_system_hierarchy: false`. It rejects a
truncated source snapshot instead of claiming a complete observation. A fresh
snapshot must identify an allowed active window before a scoped action; text
entry additionally requires a unique focused, editable field at the requested
coordinates. It does not deliberately fall back to the first editable field.
An already focused field is not tapped again before typing or clearing: an
extra tap can change application state. The adapter still obtains another
hierarchy and validates the field immediately before sending text. In legacy
mode, focus on a second node, including a noneditable keyboard container, remains
ambiguous and is rejected: the pinned helper selects the first focused node
without checking that it is editable. Allowlisting a keyboard does not make that
legacy selection safe. [Explicit targeted input](#explicit-targeted-input-mode)
instead permits one noneditable focused node in a verified, separately approved
IME window while binding the operation to the exact application field.
Hierarchy can still contain private text. Retained run evidence follows the
ordinary harness privacy and retention rules; do not publish raw device output.

These checks are a best-effort application boundary, **not an Android security
sandbox**. Another process or the user can change focus between verification,
capture and input. The helper itself has broad accessibility privileges.
Unexpected windows fail closed, while identifiable nonfocused SystemUI bars
may remain visible in screenshots. Use dedicated test devices and independently
observe consequential actions; a package allowlist cannot eliminate this race.

The runtime does not enable keep-awake. A screen-off or traffic test needs
independent OS/server counters; requesting screenshots can perturb the test.
An absent accessibility element does not prove an absent control. WebViews may
expose only a shell, so image coordinates may be needed. Use the returned
dimensions and do not assume a previous screenshot still matches the screen.
On one Android 9 WebView, the inner hierarchy retained channel-list nodes while
the screenshot showed a changed menu. A newly requested hierarchy therefore
does not guarantee that the application refreshed every accessibility node.
Compare screenshots and field state before accepting an interaction; do not
use stale semantics as proof of the application's current state.

## Troubleshooting

- **Optional runtime missing:** install it explicitly; workspace and other
  profiles remain usable without it. Do not redirect the command to an ambient
  Python environment just to hide a failed dependency check.
- **Installation cleanup unconfirmed:** the installer could not prove child
  ownership, stop its process group, or reap the child within three seconds.
  Inspect the retained local installation state and relevant command before
  retrying. Do not delete ownership locks or stop an unrelated ADB service.
- **Target mismatch or multiple transports:** check the dedicated endpoint and
  the configured serial, model and Android ID. Reconcile the physical device;
  do not weaken checks or pick a different device automatically.
- **API below 24:** use a separate, explicitly designed legacy adapter. The
  ARTEMIS helper is not supported on that Android release.
- **Unauthorized/offline ADB:** restore authorization or the operator-owned
  tunnel outside the worker. Existing applications and transports are preserved.
- **Helper missing, disabled or token rejected:** reconcile installation,
  accessibility consent and the private token explicitly. Observation performs
  no automatic reinstallation, token push or accessibility rebind.
- **Accessibility enabled but helper unavailable:** an enabled-services setting
  does not prove that Android bound the helper service or that it is healthy.
  Preserve the original accessibility settings and installed APK identity;
  retain a verified APK backup before changing installation. Check the actual
  bound-service state and the helper's `/ping` response through the same verified
  device transport, including authentication separately. Neither a setting nor
  a skipped broadcast identifies the cause. If ordinary operator recovery still
  leaves it unbound, reboot only with authorization for that test device and
  after preserving its state. Recheck binding and `/ping` afterwards, and restore
  the recorded settings when testing ends. Workers never perform this repair.
- **Vendor background manager stops the helper:** on the tested Android 9 device,
  a system-server `DSEventThread` force-stopped the helper while DuraSpeed was on.
  Temporary operator-controlled DuraSpeed disablement, service enablement and
  restoration of the existing credential allowed authenticated observations.
  This does not isolate which change restored service or qualify the default
  configuration. Prefer a supported per-app background exception when available;
  recheck the current list after package replacement (the helper appeared in
  the refreshed list in this test), and restore any temporary test settings.
  Never change device-wide
  policy automatically from a worker.
- **Device busy:** finish or cancel the owning task. Do not unlink its lock;
  doing so can allow simultaneous control of the same device.
- **Hierarchy or screenshot timeout:** treat the observation as unavailable.
  The adapter must not replace a failed capture with a synthetic 1×1 image.
  A command timeout does not establish whether an earlier action happened.
- **Menu key accepted but no menu:** key dispatch is not feature success. Use a
  fresh screenshot and the application's visible menu control, within scope.
- **Application/origin rejected:** adjust operator configuration only when the
  requested task actually needs that application or exact HTTPS origin.
- **Typing stops after focusing a field:** the on-screen keyboard can introduce
  a separate input-method (IME) window. An unapproved keyboard package makes
  the next operation fail closed, including text entry and observation. Check
  keyboard-hidden and keyboard-visible states during real-device acceptance;
  do not automatically broaden package permissions or replay the input.
  For a helper supporting [explicit targeted input](#explicit-targeted-input-mode),
  add an operator-approved keyboard's verified package only to
  `targeted_input.ime_packages`, separately from application `packages`, and
  start a new adapter session. This mode permits one noneditable focused node
  in that verified IME window; foreground, field identity and coordinates still
  require validation. Legacy mode rejects a second focused node. Do not bypass
  either mode's checks or silently replace helper input with an ADB command.

## Validation and limitations

Offline fixtures exercise configuration, target binding, request boundaries,
locking, timeouts, read-only behavior and lifecycle ownership. Their results
must be recorded separately from real-device qualification. A private earlier
pilot verified individual operations and a sleep/wake scenario on one Android 9
device; that pilot used a different local wrapper and does not qualify this
new adapter. Its identifiers, camera screenshots and raw logs are not public
fixtures. No device or global MCP configuration is changed by adding this source.

On October 18, the actual adapter passed bounded identity, authentication,
screenshot, hierarchy, navigation and cross-application rejection checks on one
Android 9 device. It also rejected operations with an unapproved visible keyboard.
This is **partial device qualification**: the existing helper could not confirm
text input into the application's WebView with the keyboard visible or hidden,
and clearing nonempty text was not qualified. Retesting the optional helper
patch did not qualify text input either. A separate read-only diagnostic build
found that `findFocus` returned a node and `refresh()` succeeded, but the refreshed
node reported `focused=false`; the strict selector refused it. A nearby XML
snapshot still reported one focused editable field. These observations identify
the failed guard, not the underlying platform or application cause, and are not
an atomic comparison of node identity. The final adapter retains strict focus
checks and has no alternative text-input fallback. See the detailed
[validation record](VALIDATION.md#2026-10-18--bounded-artemis-device-checks-and-remaining-text-input-gap)
before selecting tools for a real mobile task.

For publishing and installing a new source version, follow the existing
[development](DEVELOPMENT.md) and [upgrade](INSTALLATION.md#upgrade-an-existing-installation)
procedures. Source publication alone does not update a running coordinator or
claim that its current chat has reconnected.
