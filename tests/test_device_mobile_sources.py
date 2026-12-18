"""Static checks for the Android and iOS Harness Device Agent companions."""
from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "agent/android"
IOS = ROOT / "agent/ios"
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class AndroidCompanionTests(unittest.TestCase):
    def setUp(self):
        self.manifest_path = ANDROID / "app/src/main/AndroidManifest.xml"
        self.manifest = ET.parse(self.manifest_path).getroot()
        self.sources = "\n".join(
            read(path) for path in sorted(ANDROID.rglob("*.kt"))
        )
        self.all_text = self.sources + "\n" + read(self.manifest_path)

    def test_gradle_project_has_bounded_platform_without_third_party_deps(self):
        app = read(ANDROID / "app/build.gradle.kts")
        self.assertIn('namespace = "xyz.harness.deviceagent"', app)
        self.assertIn("applicationId = \"xyz.harness.deviceagent\"", app)
        self.assertIn("compileSdk = 35", app)
        self.assertIn("minSdk = 26", app)
        self.assertIn("targetSdk = 35", app)
        self.assertIn("JavaVersion.VERSION_17", app)
        dependencies = app.split("dependencies {", 1)[1]
        self.assertNotRegex(dependencies, r'implementation\s*\(')
        self.assertIn("include(\":app\")", read(ANDROID / "settings.gradle.kts"))
        self.assertIn("com.android.application", read(ANDROID / "build.gradle.kts"))

    def test_manifest_declares_least_permissions_and_services(self):
        permissions = {
            element.get(f"{ANDROID_NS}name")
            for element in self.manifest.findall("uses-permission")
        }
        for required in (
            "android.permission.INTERNET",
            "android.permission.FOREGROUND_SERVICE",
            "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
        ):
            self.assertIn(required, permissions)
        self.assertNotIn("android.permission.SYSTEM_ALERT_WINDOW", permissions)
        self.assertNotIn("android.permission.READ_SMS", permissions)
        application = self.manifest.find("application")
        self.assertIsNotNone(application)
        self.assertEqual(application.get(f"{ANDROID_NS}allowBackup"), "false")
        services = {item.get(f"{ANDROID_NS}name"): item for item in application.findall("service")}
        accessibility = services[".AgentAccessibilityService"]
        self.assertEqual(
            accessibility.get(f"{ANDROID_NS}permission"),
            "android.permission.BIND_ACCESSIBILITY_SERVICE",
        )
        actions = [
            element.get(f"{ANDROID_NS}name")
            for element in accessibility.findall("intent-filter/action")
        ]
        self.assertIn("android.accessibilityservice.AccessibilityService", actions)
        meta = accessibility.find("meta-data")
        self.assertEqual(meta.get(f"{ANDROID_NS}name"), "android.accessibilityservice")
        self.assertEqual(meta.get(f"{ANDROID_NS}resource"), "@xml/accessibility_service_config")
        agent = services[".AgentService"]
        self.assertEqual(agent.get(f"{ANDROID_NS}exported"), "false")
        self.assertEqual(agent.get(f"{ANDROID_NS}foregroundServiceType"), "dataSync")
        activity = application.find("activity")
        self.assertEqual(activity.get(f"{ANDROID_NS}name"), ".MainActivity")
        self.assertEqual(activity.get(f"{ANDROID_NS}exported"), "true")

    def test_accessibility_config_requests_only_needed_capabilities(self):
        config_path = ANDROID / "app/src/main/res/xml/accessibility_service_config.xml"
        config = ET.parse(config_path).getroot()
        self.assertEqual(config.get(f"{ANDROID_NS}canRetrieveWindowContent"), "true")
        self.assertEqual(config.get(f"{ANDROID_NS}canPerformGestures"), "true")
        self.assertEqual(config.get(f"{ANDROID_NS}canTakeScreenshot"), "true")
        flags = config.get(f"{ANDROID_NS}accessibilityFlags", "")
        self.assertIn("flagRetrieveInteractiveWindows", flags)
        self.assertIn("flagReportViewIds", flags)

    def test_pairing_and_wire_protocol_strings(self):
        for path in (
            "/api/agent/register",
            "/api/agent/token",
            "/api/agent/poll?wait=",
            "/api/agent/result",
        ):
            self.assertIn(path, self.sources)
        self.assertIn('"platform" to "android"', self.sources)
        self.assertIn("Authorization", self.sources)
        self.assertIn("Bearer $token", self.sources)
        self.assertIn("user_code", self.sources)
        self.assertIn("verification_url", self.sources)
        self.assertRegex(self.sources, r"length == 4|count == 4|4-letter")
        self.assertNotIn("Log.d(", self.sources)
        self.assertNotIn("println(", self.sources)

    def test_accessibility_backend_actions_are_present_and_honest(self):
        for marker in (
            "TYPE_ACCESSIBILITY_OVERLAY",
            "takeScreenshot",
            "dispatchGesture",
            "ACTION_SET_TEXT",
            "ACTION_CLICK",
            "ACTION_SCROLL_BACKWARD",
            "performGlobalAction",
            "GLOBAL_ACTION_BACK",
            "arbitrary hardware keys",
            "background window",
            "DeviceActionException",
            '"ui_tree"', '"screenshot"', '"click"', '"type"', '"set_value"',
            '"launch_app"', '"open_url"', '"cursor"', '"info"',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.sources)
        service = read(ANDROID / "app/src/main/java/xyz/harness/deviceagent/AgentAccessibilityService.kt")
        self.assertIn("Build.VERSION.SDK_INT < 30", service)
        self.assertIn("HardwareBuffer", service)
        self.assertIn("Bitmap.createScaledBitmap", service)
        self.assertIn("dispatch_state", service)

    def test_android_contains_no_hardcoded_credentials(self):
        for path in sorted(ANDROID.rglob("*")):
            if not path.is_file() or path.suffix not in {".kt", ".xml", ".kts", ".md", ".properties"}:
                continue
            text = read(path)
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertNotRegex(text, r"\bhda_[A-Za-z0-9_-]{20,}")
                self.assertNotRegex(text, r"\bhha_[A-Za-z0-9_-]{20,}")
                self.assertNotRegex(text, r"\b[0-9a-f]{64}\b")

    def test_android_rejects_malformed_command_ids_with_an_error(self):
        client = read(ANDROID / "app/src/main/java/xyz/harness/deviceagent/PairingClient.kt")
        service = read(ANDROID / "app/src/main/java/xyz/harness/deviceagent/AgentService.kt")
        self.assertIn("const val MAX_COMMAND_ID_LENGTH = 64", client)
        self.assertIn("fun isValidCommandId(id: String): Boolean", client)
        self.assertIn("id.codePointCount(0, id.length) > MAX_COMMAND_ID_LENGTH", client)
        self.assertIn("codePoint in 0xD800..0xDFFF", client)
        self.assertIn("fun parseCommand(body: String): JSONObject?", client)
        self.assertIn('throw IOException("Hub returned a command with an invalid id")', client)
        self.assertIn("client.parseCommand(reply.body)", service)
        self.assertIn('command.getString("id")', service)
        self.assertNotIn('if (id.isEmpty() || id.length > 64) continue', service)

    def test_android_readme_documents_build_and_limits(self):
        readme = read(ANDROID / "README.md")
        for marker in ("gradle assembleDebug", "adb install", "Accessibility", "four-letter",
                       "No arbitrary key injection", "Android 11", "best-effort"):
            self.assertIn(marker, readme)


class IosCompanionTests(unittest.TestCase):
    def setUp(self):
        self.sources = "\n".join(
            read(path) for path in sorted((IOS / "HarnessDeviceAgent").glob("*.swift"))
        )

    def test_swift_sources_exist_and_pair_with_the_same_protocol(self):
        app = IOS / "HarnessDeviceAgent/HarnessDeviceAgentApp.swift"
        self.assertIn("@main", read(app))
        for path in (
            "/api/agent/register",
            "/api/agent/token",
            "/api/agent/poll?wait=",
            "/api/agent/result",
        ):
            self.assertIn(path, self.sources)
        self.assertIn('"platform": "ios"', self.sources)
        self.assertIn('"Bearer \\(token)"', self.sources)
        self.assertIn("user_code", self.sources)
        self.assertIn("verification_url", self.sources)
        self.assertIn('"open_url"', self.sources)
        self.assertIn('"info"', self.sources)
        self.assertIn("DeviceSettings", self.sources)

    def test_ios_is_explicitly_limited_and_does_not_claim_control(self):
        for marker in (
            "Unsupported on iOS",
            "Apple's sandbox",
            "iPhone Mirroring",
            "XCTest/Appium",
            '"screen_control": false',
            '"ui_tree": false',
            '"screenshot": false',
            '"background_input": false',
            '"virtual_cursor": false',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.sources)
        self.assertNotIn("CGEvent", self.sources)
        self.assertNotIn("AXUIElement", self.sources)

    def test_ios_rejects_malformed_command_ids_with_an_error(self):
        loop = read(IOS / "HarnessDeviceAgent/AgentLoop.swift")
        client = read(IOS / "HarnessDeviceAgent/PairingClient.swift")
        self.assertIn("static let maxCommandIDLength = 64", client)
        self.assertIn("static func isValidCommandID(_ id: String) -> Bool", client)
        self.assertIn("scalars.count <= maxCommandIDLength", client)
        self.assertIn('throw PairingError.invalidResponse("command id")', client)
        self.assertIn('self.status = "Hub sent a command with an invalid id."', loop)
        self.assertNotIn("!id.isEmpty, id.count <= 64", loop)

    def test_ios_uses_keychain_and_never_hardcodes_tokens(self):
        self.assertIn("SecItemAdd", self.sources)
        self.assertIn("SecItemCopyMatching", self.sources)
        self.assertIn("kSecClassGenericPassword", self.sources)
        self.assertIn("kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly", self.sources)
        for path in sorted(IOS.rglob("*")):
            if not path.is_file() or path.suffix not in {".swift", ".plist", ".yml", ".md"}:
                continue
            text = read(path)
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertNotRegex(text, r"\bhda_[A-Za-z0-9_-]{20,}")
                self.assertNotRegex(text, r"\bhha_[A-Za-z0-9_-]{20,}")
                self.assertNotRegex(text, r"\b[0-9a-f]{64}\b")

    def test_info_plist_and_project_definition_are_valid(self):
        info = plistlib.loads((IOS / "Info.plist").read_bytes())
        self.assertEqual(info["CFBundleIdentifier"], "$(PRODUCT_BUNDLE_IDENTIFIER)")
        self.assertTrue(info["LSRequiresIPhoneOS"])
        self.assertIn("NSLocalNetworkUsageDescription", info)
        self.assertTrue(info["NSAppTransportSecurity"]["NSAllowsArbitraryLoads"])
        project = read(IOS / "project.yml")
        self.assertIn("PRODUCT_BUNDLE_IDENTIFIER: xyz.harness.deviceagent", project)
        self.assertIn("deploymentTarget:", project)
        self.assertIn('iOS: "16.0"', project)

    def test_ios_readme_states_the_platform_limit_plainly(self):
        readme = read(IOS / "README.md")
        for marker in ("does not allow", "iPhone Mirroring", "XCTest", "Keychain",
                       "four-letter", "foreground", "Xcode"):
            self.assertIn(marker, readme)

    def test_ios_swift_typechecks_when_ios_sdk_is_available(self):
        if not shutil.which("xcrun"):
            self.skipTest("xcrun is unavailable on this host")
        try:
            sdk = subprocess.run(
                ["xcrun", "--sdk", "iphoneos", "--show-sdk-path"],
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            self.skipTest("iOS SDK path is unavailable")
        if sdk.returncode != 0 or not sdk.stdout.strip():
            self.skipTest("iOS SDK is not installed")
        files = sorted(str(path) for path in (IOS / "HarnessDeviceAgent").glob("*.swift"))
        result = subprocess.run(
            ["xcrun", "swiftc", "-typecheck", "-target", "arm64-apple-ios16.0",
             "-sdk", sdk.stdout.strip(), *files],
            capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
