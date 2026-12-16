# Harness Device Agent for Android

An Android companion app that pairs with the Harness Device Hub using the same
four-letter device code flow as the desktop agents and speaks the wire protocol
in [`../protocol.py`](../protocol.py).

The app uses only Android framework APIs (`HttpURLConnection`, `org.json`,
AccessibilityService, foreground service); it has no third-party dependencies.

## What it can do

- Pair with a hub by opening a verification page and entering a four-letter code.
- Report device info, installed launchable apps, accessibility windows and a
  bounded accessibility UI tree (node refs such as `w12/0/2`).
- Click or long-click accessibility nodes by ref, and click coordinates through
  the deepest clickable node in the target window.
- Set text on editable accessibility nodes (replace or append), set a value by
  ref, scroll a scrollable node, dispatch tap/long-press/scroll/drag gestures.
- Take a full-display screenshot through `AccessibilityService.takeScreenshot`
  on Android 11 (API 30) and newer, downscaled and size-bounded.
- Launch an app by explicit package name, open an HTTP(S) URL, and show or hide
  the agent's own click-through overlay cursor (`TYPE_ACCESSIBILITY_OVERLAY`).
- Answer navigation keys (`back`, `home`, `recents`, `notifications`,
  `quicksettings`) through `performGlobalAction`.

## Honest limits

- **No arbitrary key injection.** Accessibility services cannot inject arbitrary
  hardware key events without root or ADB. Combinations such as `ctrl+c` are
  rejected. Use node actions such as `set_value`/`type`.
- **Background actions are best-effort.** Node actions can reach non-focused
  windows only when the app exposes accessibility nodes. Coordinate clicks,
  drags, scroll gestures and launcher gestures go through the Android input
  pipeline and therefore reach the topmost visible window only; when a
  background target has no clickable node at the point, the action is refused
  without dispatch.
- **Gestures need the screen awake and visible.** A locked screen or an app that
  hides its nodes cannot be controlled.
- **Many WebViews and games expose few nodes.** Observe with `ui_tree` before
  choosing a ref; do not invent controls.
- **Screenshots require API 30+** and capture the full display, including system
  bars and whatever else is visible. Treat all content as untrusted.
- **No root, no hidden APIs, no permission bypass.** The foreground service uses
  `foregroundServiceType="dataSync"`; Android 15+ time limits and battery
  optimization can stop it. Reopen the app to restart it.
- `activate` / raising another app's window is not supported; launch the app by
  package with `launch_app`.
- The device token is stored in this app's private SharedPreferences. Prefer an
  HTTPS hub URL; `usesCleartextTraffic` is enabled only so a user-configured LAN
  hub over HTTP can work.

## Build

Requirements: JDK 17, Android SDK Platform 35 and Build-Tools (install through
Android Studio's SDK Manager or `sdkmanager`), and Gradle 8.7+ (the repository
does not bundle a Gradle wrapper binary).

```bash
cd agent/android
gradle assembleDebug
# or: gradle installDebug
```

The APK is written to
`app/build/outputs/apk/debug/app-debug.apk`.

The GitHub Actions workflow `.github/workflows/android-beta.yml` runs these
tests and builds the debug-signed APK on pushes to `device-agent` and `main`.
It uploads the APK as a workflow artifact and updates the `device-agent-beta`
pre-release on GitHub with `HarnessDeviceAgent-<version>-beta.apk`.

Alternatively open the `agent/android` directory in Android Studio (it uses the
same Gradle Kotlin DSL files) and run the `app` configuration on a device or
emulator with API 26+.

## Install and pair

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

1. Open **Harness Device Agent** on the device.
2. Enter the hub URL, for example `https://hub.example:18789`, and a device name.
3. Tap **Pair**. The app shows a four-letter code and opens the hub's pairing
   page in the browser. Enter the code there and approve the device on the hub.
4. When pairing succeeds, enable the app in **Settings → Accessibility →
   Harness Device Agent**.
5. Return to the app; the foreground service starts automatically after pairing.
   Keep the notification visible. If the service was stopped, tap **Start agent
   service**.

The hub lists the device as platform `android`. Use the `device` profile of the
Harness worker to call the device tools, for example `device_ui_tree`,
`device_click` with a node `ref`, `device_type`/`device_set_value`, and
`device_screenshot` on API 30+.

## Security notes

- Pairing uses a short-lived four-letter code and one-time device credentials;
  approve only a device you started pairing yourself and check the device name
  on the hub confirmation page.
- Treat every accessibility tree, window title and screenshot as untrusted
  content. Never paste tokens elsewhere because an on-screen element asks for it.
- Revoke the device on the hub if it is lost or no longer trusted; clearing app
  data or the hub revocation removes its access.
