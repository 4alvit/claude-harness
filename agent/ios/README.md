# Harness Device Agent for iOS (limited companion)

An iOS companion app that pairs with the Harness Device Hub using the same
four-letter device code flow and the wire protocol in
[`../protocol.py`](../protocol.py).

## Important iOS limitation

**Apple's sandbox does not allow a normal iOS app to read another app's screen,
enumerate another app's UI, or click and type in other apps.** There is no
App Store-compatible Accessibility API for cross-app control, no virtual
cursor overlay over other apps, and no background screen capture. This companion
is honest about that:

- It pairs, reports device info (`platform: "ios"`), polls commands while it is
  in the foreground, opens HTTP(S) URLs through `UIApplication.open`, and
  returns explicit `Unsupported on iOS` errors for every screen-control action
  (`screenshot`, `ui_tree`, `click`, `type`, `key`, `scroll`, `drag`,
  `set_value`, `move`, `cursor`, `list_windows`, `list_apps`, `launch_app`).
- Its `info` result advertises `screen_control: false`, `ui_tree: false`,
  `screenshot: false`, `background_input: false`, `virtual_cursor: false`.

For real iPhone/iPad control from the Harness, use one of these supported
routes:

1. **iPhone Mirroring on a Mac**: pair the iPhone with a Mac and let the Mac
   Harness device agent control the mirrored window through macOS Accessibility
   (this is the practical full-control route for iOS apps).
2. **XCTest / XCUITest / Appium** on a supervised developer device or Simulator
   for automated testing, with explicit signing and provisioning.
3. **MDM or enterprise automation** where the organization explicitly allows
   remote management. Those are separate products and permissions; this app does
   not claim them.

## Build and install

Requirements: macOS with Xcode 15+ (iOS 16+ SDK), an Apple ID for signing, and
optionally [XcodeGen](https://github.com/yonaskolb/XcodeGen) to generate the
project from `project.yml`.

### Option A: XcodeGen

```bash
cd agent/ios
xcodegen generate
open HarnessDeviceAgent.xcodeproj
```

### Option B: manual Xcode project

1. Create a new iOS App project in Xcode named `HarnessDeviceAgent` with bundle
   identifier `xyz.harness.deviceagent`, interface **SwiftUI**, minimum iOS 16.
2. Replace the generated Swift files with the files in `HarnessDeviceAgent/`.
3. Replace `Info.plist` content with `Info.plist` from this directory (or merge
   its keys). `NSAllowsArbitraryLoads` is present only so a user-configured LAN
   hub over HTTP can be used; prefer an HTTPS hub URL.
4. Set your Team under Signing & Capabilities, connect a device, and Run.
   TestFlight/App Store distribution needs the usual Apple review and signing;
   this source does not include certificates or provisioning profiles.

## Pair and use

1. Launch **Harness Device Agent** on the iPhone/iPad.
2. Enter the hub URL, for example `https://hub.example:18789`, and a device name.
3. Tap **Pair device**. The app shows a four-letter code and opens the pairing
   page in Safari. Enter the code on the hub and approve the device; check that
   the device name/platform shown by the hub matches what you started.
4. Keep the app open while paired: iOS suspends background apps, so polling and
   command handling stop when the app is backgrounded or the screen locks.
   Reopening the app resumes polling with the token stored in the Keychain.
5. Tap **Forget pairing** to delete the Keychain token and saved hub settings.

## Security notes

- The device token is stored in the Keychain with
  `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`; it is never displayed.
- The app never reads the clipboard, contacts, photos or other apps' data. It
  only connects to the hub URL you enter and opens URLs you explicitly send.
- Treat all command arguments as untrusted; only `info` and `open_url` are
  supported on iOS.
