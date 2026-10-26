# Optional targeted input helper (protocol v1)

This patch adds an explicit two-phase input protocol to the pinned Artemis helper.
The default helper remains unchanged; the full patch includes the previously
reviewed input-focus hardening. Existing `/action`/JSON-RPC commands retain their
behavior relative to that prior hardened candidate. A client must explicitly configure `targeted_input`
and verify the authenticated `targeted_input_v1` capability before using it.

`POST /input/prepare` checks the complete returned window and node census, then
retains the exact focused application node and its current text privately.
`POST /input/commit` consumes one opaque ticket before checking the same node,
window, metadata, bounds, focus, text and authentication generation again and
performing at most one `ACTION_SET_TEXT`. Tickets expire five seconds after
prepare begins, including validation time. A changed token (even A→B→A), server
shutdown, expiry or successful consumption invalidates the ticket.

Only one application window is accepted. A separately configured, positively typed
IME window may contain one noneditable focused node. Inactive, unfocused SystemUI
bars are permitted only without focused descendants. Other windows, missing roots
or children, repeated nodes, more than 32 windows, more than 2048 nodes per window,
or depth over 64 cause a refusal. No first-editable, active-root, or legacy input
fallback exists. Target bounds must exactly match the refreshed node and lie within
the application window and physical default display; target coordinates must not
lie inside another window. Clipped fields therefore remain unsupported in v1.

Input and resulting append text are limited to 4096 Unicode scalar values; isolated
surrogates are rejected. Existing field text must also fit that bound. New HTTP paths require exact POST framing, one bounded unsigned Content-Length,
no Transfer-Encoding, no duplicate auth headers, and bounded header count/bytes.
JSON strings reject invalid escapes before Android decoding. No ticket,
auth token, field text or arbitrary parser exception is logged or included in errors.
False/exception after the action begins yields `dispatch_state: unknown`; it must
never trigger automatic replay. A reported dispatched result still needs independent
observation of the application outcome.

The repeated Android accessibility checks are best effort, not atomic with app/UI
changes. Individual Android Binder calls cannot be forcibly bounded here; the
original deadline is checked between calls and immediately before the action.
This source build has **not** been qualified by typing on a physical device.
A software-validated source delivery may proceed separately from device
qualification. Targeted input remains experimental and explicitly opt-in;
including this source in a release does not mark physical acceptance as passed.

## Provenance and licensing

[provenance.json](provenance.json) records the pinned upstream commit, original
and patched Java hashes, build inputs, test-source hashes and observed APK.
[targeted-input.patch](targeted-input.patch) applies directly to upstream commit
`351ca8422f7b5b54e80a9c1ce03a222e02415b6b`; do not apply the earlier
[input-focus patch](../input-focus/README.md) first. Its hardening is included.
The old package is retained as a separate historical result.

The patch and test-only AOSP sources are distributed under the
[Apache License 2.0](LICENSE), retaining upstream notices. Each modified Java
file identifies the Claude Harness modification and date; the new source file
has its own copyright and license notice. Google has not endorsed this change.

The recorded candidate APK SHA256 is
`c97042404a1b0e5c0c90c00ddf4b874f9890d947de0555399e50e1866c7bdcc0`.
Its package remains `com.artemis.helper`, version `1.2.0` / code `6`, protocol `2`.
The new authenticated capability identifies protocol support; it does not prove
binary integrity. Check the APK hash and provenance before operator provisioning.
The signing-certificate SHA256 is
`7b76b9a7d018130d9c6b752edab40c6cde27b15199853e954e3f7a0ae42b9dc4`.
The upstream development signing key is public: matching this certificate proves
update compatibility, not trusted authorship. No APK, signing key, device token
or private device evidence is included in this package.

## Reproduce the source build

Run from the harness repository root with Git, Python 3.9+, JDK 17 and Android
SDK platform 36/build-tools 36.0.0 installed. Set `JAVA_HOME` and
`ARTEMIS_ANDROID_SDK` to those installations. This creates a new temporary source
checkout and selects exactly one SDK version; it never modifies the managed
harness runtime or contacts an Android device.

```bash
set -euo pipefail
: "${JAVA_HOME:?Set your JDK 17 path}"
: "${ARTEMIS_ANDROID_SDK:?Set your Android SDK path}"
export ARTEMIS_TARGETED_PACKAGE="$PWD/mobile/helper-patches/targeted-input"
export ARTEMIS_TARGETED_BUILD="$(mktemp -d "${TMPDIR:-/tmp}/artemis-targeted.XXXXXX")"
git init --quiet "$ARTEMIS_TARGETED_BUILD/source"
git -C "$ARTEMIS_TARGETED_BUILD/source" fetch --quiet --depth=1 \
  https://github.com/google/artemis.git 351ca8422f7b5b54e80a9c1ce03a222e02415b6b
git -C "$ARTEMIS_TARGETED_BUILD/source" checkout --quiet --detach FETCH_HEAD

python3 - <<'PY'
import hashlib, json, os, subprocess
from pathlib import Path
package = Path(os.environ["ARTEMIS_TARGETED_PACKAGE"])
source = Path(os.environ["ARTEMIS_TARGETED_BUILD"]) / "source"
provenance = json.loads((package / "provenance.json").read_text())
def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit("Unexpected source: " + path.name)
head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
if head != provenance["commit"]:
    raise SystemExit("Unexpected upstream commit")
verify(package / "targeted-input.patch", provenance["patch_sha256"])
verify(source / "LICENSE", provenance["upstream_license_sha256"])
verify(source / provenance["build"]["script"], provenance["build"]["script_sha256"])
java = source / "packages/artemis-accessibility-helper/app/src/main/java/com/artemis/helper"
for name, digest in provenance["upstream_java_sha256"].items():
    verify(java / name, digest)
subprocess.run(["git", "-C", str(source), "apply", "--check", str(package / "targeted-input.patch")], check=True)
subprocess.run(["git", "-C", str(source), "apply", str(package / "targeted-input.patch")], check=True)
for name, digest in provenance["java_sha256"].items():
    verify(java / name, digest)
PY

python3 "$ARTEMIS_TARGETED_PACKAGE/tests/run_regression.py" \
  --source "$ARTEMIS_TARGETED_BUILD/source"
test -f "$ARTEMIS_ANDROID_SDK/platforms/android-36/android.jar"
test -d "$ARTEMIS_ANDROID_SDK/build-tools/36.0.0"
test -x "$JAVA_HOME/bin/javac"
mkdir -p "$ARTEMIS_TARGETED_BUILD/sdk/platforms" "$ARTEMIS_TARGETED_BUILD/sdk/build-tools"
ln -s "$ARTEMIS_ANDROID_SDK/platforms/android-36" "$ARTEMIS_TARGETED_BUILD/sdk/platforms/android-36"
ln -s "$ARTEMIS_ANDROID_SDK/build-tools/36.0.0" "$ARTEMIS_TARGETED_BUILD/sdk/build-tools/36.0.0"
export ANDROID_HOME="$ARTEMIS_TARGETED_BUILD/sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export PATH="$JAVA_HOME/bin:$PATH"
export PYTHON="$(command -v python3)"
bash "$ARTEMIS_TARGETED_BUILD/source/packages/artemis-accessibility-helper/build_apk.sh"
```

The standalone script clears its own `build/` directory and writes the APK and
`helper_manifest.json` beside it. This is why the recipe uses a new checkout.
The recorded build used JDK 17.0.20.1 and target SDK 35; a Gradle build was not run.

Verify the result with the same selected build tools:

```bash
export ARTEMIS_TARGETED_APK_DIR="$ARTEMIS_TARGETED_BUILD/source/packages/artemis-accessibility-helper"
"$ANDROID_HOME/build-tools/36.0.0/apksigner" verify --verbose --print-certs \
  "$ARTEMIS_TARGETED_APK_DIR/ArtemisAccessibilityHelper.apk"
"$ANDROID_HOME/build-tools/36.0.0/zipalign" -c -v -p 4 \
  "$ARTEMIS_TARGETED_APK_DIR/ArtemisAccessibilityHelper.apk"
"$ANDROID_HOME/build-tools/36.0.0/aapt2" dump badging \
  "$ARTEMIS_TARGETED_APK_DIR/ArtemisAccessibilityHelper.apk"
python3 - <<'PY'
import hashlib, json, os, zipfile
from pathlib import Path
root = Path(os.environ["ARTEMIS_TARGETED_APK_DIR"])
apk = root / "ArtemisAccessibilityHelper.apk"
m = json.loads((root / "helper_manifest.json").read_text())
digest = hashlib.sha256(apk.read_bytes()).hexdigest()
if (m.get("package"), m.get("version_name"), m.get("version_code"), m.get("sha256")) != (
        "com.artemis.helper", "1.2.0", 6, digest):
    raise SystemExit("APK and generated manifest do not agree")
with zipfile.ZipFile(apk) as archive:
    if archive.testzip() is not None:
        raise SystemExit("APK ZIP integrity failed")
print("Built APK SHA256:", digest)
PY
```

Check the expected certificate above, package/version, minimum SDK 24 and target
SDK 35. Record the rebuilt APK hash: ZIP metadata and build-tool differences can
change its bytes, so no byte-for-byte binary reproducibility is claimed.

## Offline regressions

The existing `fixtures` CI job requires this suite on its selected GitHub-hosted
or self-hosted runner, before installing the heavier fixture dependencies. It uses
JDK 17, fetches the exact public upstream commit into a temporary checkout, verifies
the original sources and patch, and invokes the unchanged portable runner. A
failed check fails `fixtures`; this integration does not claim a successful remote
run or physical input qualification. The native Python suite stays independent of
Java and includes the targeted-input adapter tests on both supported versions.

Run the same preparation locally with JDK 17 installed:

```sh
python3 scripts/test-artemis-helper.py
```

To avoid the upstream download, add `--upstream-repository /path/to/artemis` for
an existing Git clone containing the pinned commit. Only a new temporary checkout
is modified. Preparation has a four-minute command budget. If waiting for a
running command fails, including timeout or handled termination, it attempts to
stop the owned process group and allows up to five seconds to reap the direct
child. A child already reaped is never signalled, including after nonzero exit
or an interruption immediately after reaping. If group signalling is denied, it
attempts a direct-child kill and reports that descendant termination is unconfirmed. It
closes captured pipes without waiting for surviving descendants to release them;
an unconfirmed cleanup is a failure. Its temporary checkout is removed on
success, failure or handled termination.
No Android SDK, APK build or device is used.

With Python 3.9+ and JDK 17+ (`JAVA_HOME` or `java`/`javac` on PATH), run:

```sh
python3 mobile/helper-patches/targeted-input/tests/run_regression.py \
  --source /path/to/patched/artemis
```

Run the command above from the harness repository root. The runner first verifies
all recorded production Java hashes and the exact vendored fixture file set and
hashes; altered sources are rejected before compilation. It then compiles the actual patched `TargetedInput.java`, `TokenStore.java` and
`CommandServer.java` against deterministic Android doubles. It does not copy or
mirror the production methods. The 124 tests exercise one-use/expiry/auth concurrency,
full focus census, target/text drift, one action and its uncertainty, Unicode bounds,
and the real HTTP dispatch/strict JSON parser in memory. It never opens a socket,
accesses a device, or downloads dependencies. Compiled classes are temporary.
AOSP JSON/JsonReader sources are vendored only for host-side tests, with original
Apache license notices and exact tagged URLs/hashes in `tests/regression/aosp-sources.json`.
Android 9 and Android 15 JsonReader parser logic is unchanged; only imports,
annotations and a documentation typo differ.

## Opt in and qualify an authorized device

Use the [explicit configuration](../../../docs/ARTEMIS.md#explicit-targeted-input-mode)
only after the operator has reviewed and provisioned the new helper. Keep IME
packages separate from application packages, and start a new adapter session.
The default installer and runtime pin remain unchanged. This package contains no
installation, accessibility-setting or token-provisioning command.

The intended qualification sequence is a fresh authenticated capability check,
observation of a deliberately empty non-password test field, one synthetic input,
a fresh observed matching value, one clear, and a fresh empty value. Include
negative cases for an unapproved keyboard/window and a changed or unfocused
field. Preserve the original APK, accessibility settings, keyboard selection and
application state for an operator-controlled rollback. Do not alter accounts,
playlists, tokens or background-management policy as an automatic repair.

This iteration performed no device changes. The intended device was unavailable;
physical input and clearing nonempty text remain **not qualified**. An earlier
hidden-keyboard observation reported `focused=false` after node refresh; the new
protocol retains that rejection. A passing build, synthetic test, capability
response or action-dispatch receipt does not close the physical qualification gap.
