# Optional ARTEMIS helper input-focus patch

This is an operator-selected source patch for Google ARTEMIS commit
`351ca8422f7b5b54e80a9c1ce03a222e02415b6b`. The full Android helper compiled,
signature and alignment checks passed, and 23 synthetic Java regression cases
passed. **Physical text entry and clearing nonempty text are not qualified on
the tested Android 9 WebView.**
This package does not change the default harness runtime pin or install an APK.

The patch changes `HierarchyDumper.java` and `GestureController.java`. It refuses
missing, ambiguous or unsafe input focus, requires `ACTION_SET_TEXT`, and
refreshes and reselects the same node before changing text. It removes the
first-editable fallback. An additional focused node, including a noneditable
keyboard root, still causes refusal. The harness retains its own strict focus,
allowed-package, window, coordinate and fresh-observation checks.

No helper endpoint, protocol, Android permission or automatic retry is added.
The existing protocol remains a best-effort boundary: another process can change
focus after the last check. This patch does not make input atomic or establish
an Android security sandbox. See [the integration guide](../../../docs/ARTEMIS.md)
for the full operating contract.

## Provenance and licensing

[provenance.json](provenance.json) records the exact upstream commit, patch hash,
before/after Java source hashes, build version and observed APK identity.
[input-focus.patch](input-focus.patch) is the reviewed source delta. It modifies
upstream ARTEMIS code under the [Apache License 2.0](LICENSE); upstream copyright
notices remain in the source files. Each modified Java file begins with a
prominent notice identifying the Claude Harness project and modification date,
October 18, 2026. Those comments are the only source difference from the earlier
reviewed behavioral patch. Google has not endorsed this modification. Keep the
upstream license and notices when redistributing source or a derived APK.

The observed APK uses package `com.artemis.helper`, version `1.2.0` / code `6`,
and protocol `2`, just like the original. **A version or `/ping` result cannot
distinguish it from the unmodified helper.** The recorded candidate APK SHA256 is
`fc4b4ef6b89211ca07d108e0c9cae67ac3b5469ec20f2f52ab619a8e6abf352f`;
the original bundled APK SHA256 is
`133e373fe03615c251cd74b03a38539c844d09a074954bca2d2dde6684561969`.
Their signing-certificate SHA256 is
`7b76b9a7d018130d9c6b752edab40c6cde27b15199853e954e3f7a0ae42b9dc4`.
The upstream development signing key is publicly distributed. Matching that
certificate establishes update compatibility, not trusted authorship; verify
the source and the particular APK hash as well.

## Build in a separate directory

Prerequisites: Git, Python 3, JDK 17, Android SDK platform 36 and build-tools
36.0.0. The recorded build used JDK 17.0.20.1 and the unchanged standalone
`build_apk.sh`, with target SDK 35. The Gradle `compileSdk 35` build was not run.
The recipe below selects exactly one platform and build-tools directory because
the upstream script otherwise chooses the highest installed versions.

Run from the harness repository root. Set `ARTEMIS_ANDROID_SDK` to your installed
SDK and `JAVA_HOME` to your JDK 17 first. The commands fetch public pinned source,
create a separate temporary build directory and build an APK; they do not contact
a device. Do not patch the harness-managed `.state/artemis/runtime` checkout.

```bash
set -euo pipefail
: "${ARTEMIS_ANDROID_SDK:?Set the absolute Android SDK path}"
: "${JAVA_HOME:?Set the absolute JDK 17 path}"
ARTEMIS_PATCH_DIR="$PWD/mobile/helper-patches/input-focus"
ARTEMIS_BUILD_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/artemis-input-focus.XXXXXX")"
export ARTEMIS_PATCH_DIR ARTEMIS_BUILD_ROOT
git init --quiet "$ARTEMIS_BUILD_ROOT/source"
git -C "$ARTEMIS_BUILD_ROOT/source" fetch --quiet --depth=1 \
  https://github.com/google/artemis.git 351ca8422f7b5b54e80a9c1ce03a222e02415b6b
git -C "$ARTEMIS_BUILD_ROOT/source" checkout --quiet --detach FETCH_HEAD

python3 - <<'PY'
import hashlib, json, os, subprocess
from pathlib import Path
p = Path(os.environ["ARTEMIS_PATCH_DIR"])
s = Path(os.environ["ARTEMIS_BUILD_ROOT"]) / "source"
m = json.loads((p / "provenance.json").read_text())
def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Unexpected source: {path.name}")
head = subprocess.check_output(["git", "-C", str(s), "rev-parse", "HEAD"], text=True).strip()
if head != m["upstream"]["commit"]:
    raise SystemExit("Unexpected upstream commit")
verify(p / m["patch"]["file"], m["patch"]["sha256"])
verify(s / "LICENSE", m["upstream"]["license_sha256"])
verify(s / m["build"]["script"], m["build"]["script_sha256"])
for entry in m["patch"]["source_files"]:
    verify(s / entry["path"], entry["upstream_sha256"])
subprocess.run(["git", "-C", str(s), "apply", "--check", str(p / m["patch"]["file"])], check=True)
subprocess.run(["git", "-C", str(s), "apply", str(p / m["patch"]["file"])], check=True)
for entry in m["patch"]["source_files"]:
    verify(s / entry["path"], entry["patched_sha256"])
PY

test -f "$ARTEMIS_ANDROID_SDK/platforms/android-36/android.jar"
test -d "$ARTEMIS_ANDROID_SDK/build-tools/36.0.0"
test -x "$JAVA_HOME/bin/javac"
mkdir -p "$ARTEMIS_BUILD_ROOT/sdk/platforms" "$ARTEMIS_BUILD_ROOT/sdk/build-tools"
ln -s "$ARTEMIS_ANDROID_SDK/platforms/android-36" "$ARTEMIS_BUILD_ROOT/sdk/platforms/android-36"
ln -s "$ARTEMIS_ANDROID_SDK/build-tools/36.0.0" "$ARTEMIS_BUILD_ROOT/sdk/build-tools/36.0.0"
export ANDROID_HOME="$ARTEMIS_BUILD_ROOT/sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export PATH="$JAVA_HOME/bin:$PATH"
export PYTHON="$(command -v python3)"
bash "$ARTEMIS_BUILD_ROOT/source/packages/artemis-accessibility-helper/build_apk.sh"
```

The script reuses the development keystore at that upstream commit and writes
`ArtemisAccessibilityHelper.apk` and `helper_manifest.json` together. It also
clears its own `build/` directory, which is why this recipe uses a fresh checkout.
No private signing key, device token, screenshot or account data belongs in this
source package.

## Verify the output before any device change

With the variables from the build shell still set:

```bash
ARTEMIS_APK_DIR="$ARTEMIS_BUILD_ROOT/source/packages/artemis-accessibility-helper"
export ARTEMIS_APK_DIR
"$ANDROID_HOME/build-tools/36.0.0/apksigner" verify --verbose --print-certs \
  "$ARTEMIS_APK_DIR/ArtemisAccessibilityHelper.apk"
"$ANDROID_HOME/build-tools/36.0.0/zipalign" -c -v -p 4 \
  "$ARTEMIS_APK_DIR/ArtemisAccessibilityHelper.apk"
"$ANDROID_HOME/build-tools/36.0.0/aapt2" dump badging \
  "$ARTEMIS_APK_DIR/ArtemisAccessibilityHelper.apk"
python3 - <<'PY'
import hashlib, json, os, zipfile
from pathlib import Path
p = Path(os.environ["ARTEMIS_APK_DIR"])
apk = p / "ArtemisAccessibilityHelper.apk"
m = json.loads((p / "helper_manifest.json").read_text())
digest = hashlib.sha256(apk.read_bytes()).hexdigest()
if (m.get("package"), m.get("version_name"), m.get("version_code"), m.get("sha256")) != (
        "com.artemis.helper", "1.2.0", 6, digest):
    raise SystemExit("Generated APK and manifest do not agree")
with zipfile.ZipFile(apk) as z:
    if z.testzip() is not None:
        raise SystemExit("APK ZIP integrity check failed")
print("Built APK SHA256:", digest)
PY
```

Compare the printed certificate with the recorded certificate above, and check
that badging reports the expected package/version, minimum SDK 24 and target SDK
35. ZIP metadata and tool versions can change rebuilt APK bytes, so the observed
candidate hash is **not a claim of reproducible binary bytes**. Record the new
APK hash and build inputs; a different hash requires its own review and device
qualification, even when source hashes match.

## Device result and operator handoff

The candidate's real input attempt with the keyboard hidden returned an
unconfirmed result. A correlated helper log showed that the first selector
returned no accepted node, before `performAction`; subsequent field observations
and screenshots remained empty. An unapproved visible keyboard was correctly
rejected before input dispatch. Neither result qualifies successful typing or
clearing a nonempty field.

A separate temporary diagnostic build, identified in `provenance.json`, observed
one root, a non-null `findFocus` result and a successful `refresh()`, followed by
`focused=false`. The selector therefore refused that node. A nearby XML snapshot
reported one focused editable field. The two observations do not prove identical
node identity or an atomic state, and do not establish a particular Android or
WebView defect. The strict guard remains necessary. The diagnostic APK and its
instrumentation are not part of this source patch; no additional input was
attempted by its read-only probe.

The default [manual provisioning recipe](../../../docs/ARTEMIS.md#new-helper-explicit-operator-installation-and-authentication)
accepts only the original bundled APK. Do not replace its hash or expect
`setup-artemis install` or a worker to select this patch automatically. This
package intentionally provides no device-install command.

Before an explicitly authorized update, the operator must bind the exact device,
save and hash its current APK, verify update-compatible signing identity, and
record the current accessibility settings. Preserve the existing private token;
do not publish it or rotate it as part of this patch. Keep a rollback APK and a
record of the exact settings to restore. Read back the installed APK identity
after any update; a successful installation or probe alone is not acceptance.

Qualification must use the actual harness adapter and its unchanged strict
guards. Record the source commit, installed APK hash, application and Android
version, keyboard state and permitted package scope. Confirm synthetic text in
the intended field using a fresh screenshot and field observation, then confirm
that clearing that nonempty field really removes it. Report keyboard-visible
and keyboard-hidden outcomes separately. Preserve refusal for unapproved
windows/keyboards and ambiguous focus; never substitute ADB text injection.
Restore the original application state and operator settings, remove temporary
transport resources, and retain sensitive receipts privately.

Further qualification must be recorded in [VALIDATION.md](../../../docs/VALIDATION.md).
The successful build and synthetic cases do not close the physical input gap.
