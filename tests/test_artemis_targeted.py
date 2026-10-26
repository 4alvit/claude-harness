"""Offline contract tests for explicitly selected, one-shot targeted text input."""
import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("targeted_artemis", Path(__file__).resolve().parents[1] / "mobile/artemis_mcp.py")
mobile = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mobile)
APP = "org.example.app"
IME = "org.example.keyboard"
CAP = {"version": 1, "instance": "1" * 32, "generation": 7, "ttl_ms": 5000}
FIELD = ('<node package="' + APP + '" class="android.widget.EditText" resource-id="search" '
         'editable="true" focused="true" enabled="true" visible-to-user="true" password="false" '
         'bounds="[10,10][200,60]"/>')
APPLICATION = ('<node package="' + APP + '" window-type="application" window-id="9" '
               'window-active="true" window-focused="true" bounds="[0,0][300,600]">' + FIELD + '</node>')
KEYBOARD = ('<node package="' + IME + '" window-type="input_method" window-id="10" '
            'window-active="false" window-focused="false" bounds="[0,300][300,600]">'
            '<node package="' + IME + '" focused="true" editable="false" bounds="[0,300][300,600]"/></node>')


class Peer(mobile.Target):
    """Use real scope/input code; replace only device and HTTP endpoints with fixtures."""
    def __init__(self, config):
        super().__init__(config)
        self.transport_id = "17"
        self.capability = copy.deepcopy(CAP)
        self.xml = '<hierarchy>' + APPLICATION + KEYBOARD + '</hierarchy>'
        self.calls = []
        self.prepare_change = None
        self.commit_change = None
        self.prepare_error = None
        self.commit_error = None

    def verify(self, expected=None):
        return {"targeted_input_v1": self.capability}

    def helper(self, path, payload=None):
        self.calls.append((path, copy.deepcopy(payload)))
        if path == "/dump?fields=xml":
            return {"success": True, "truncated": False, "width": 300, "height": 600, "xml": self.xml}
        if path == "/action":
            return {"success": True}
        if path == "/input/prepare":
            if self.prepare_error:
                raise self.prepare_error
            response = {"success": True, "protocol": 1, "instance": CAP["instance"], "generation": CAP["generation"],
                        "ticket": "2" * 64, "ttl_ms": 5000, "target": copy.deepcopy(payload["target"]),
                        "dispatch_state": "not_dispatched"}
            if self.prepare_change:
                self.prepare_change(response)
            return response
        if path == "/input/commit":
            if self.commit_error:
                raise self.commit_error
            response = {"success": True, "protocol": 1, "instance": CAP["instance"], "generation": CAP["generation"],
                        "dispatch_state": "dispatched", "code": "applied"}
            if self.commit_change:
                self.commit_change(response)
            return response
        raise AssertionError("unexpected helper operation")


class TargetedInputTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        token = Path(self.directory.name) / "token"
        token.write_text("a" * 64)
        token.chmod(0o600)
        self.path = Path(self.directory.name) / "config.json"
        self.config = {"schema_version": 1, "adb": {"host": "127.0.0.1", "port": 5037},
                       "target": {"serial": "fixture", "model": "Fixture", "android_id": "0123456789abcdef", "min_api": 24},
                       "packages": [APP], "origins": [], "credential_file": str(token),
                       "targeted_input": {"protocol": 1, "ime_packages": [IME]}}
        self.peer = Peer(self.config)

    def run_tool(self, name="focus_and_input_text", args=None):
        if args is None:
            args = {"coordinates": [50, 30], "text": "synthetic🟢"}
        reply = mobile.execute(self.config, name, args, target_factory=lambda _: self.peer)["result"]
        return reply, json.loads(reply["content"][0]["text"])

    def endpoints(self):
        return [path for path, _ in self.peer.calls]

    def test_configuration_is_explicit_and_digest_bound(self):
        def load(config):
            self.path.write_text(json.dumps(config))
            self.path.chmod(0o600)
            return mobile.load_config(self.path)
        self.assertEqual(load(self.config), self.config)
        legacy = {k: v for k, v in self.config.items() if k != "targeted_input"}
        self.assertEqual(load(legacy), legacy)
        self.assertNotEqual(mobile.config_digest(legacy), mobile.config_digest(self.config))
        for invalid in [None, {}, {"protocol": True, "ime_packages": []}, {"protocol": 2, "ime_packages": []},
                        {"protocol": 1, "ime_packages": [APP]}, {"protocol": 1, "ime_packages": [IME, IME]},
                        {"protocol": 1, "ime_packages": ["*"]}, {"protocol": 1, "ime_packages": [], "extra": True}]:
            with self.subTest(invalid=invalid), self.assertRaises(mobile.MobileError):
                load({**self.config, "targeted_input": invalid})

    def test_capability_gate_precedes_any_tap_or_input(self):
        for cap in [None, {}, {**CAP, "version": 2}, {**CAP, "version": True}, {**CAP, "generation": True},
                    {**CAP, "instance": "unknown"}, {**CAP, "ttl_ms": 5001}, {**CAP, "extra": True}]:
            with self.subTest(cap=cap):
                self.peer = Peer(self.config)
                self.peer.capability = cap
                reply, body = self.run_tool()
                self.assertTrue(reply["isError"])
                self.assertEqual(body["dispatch_state"], "not_dispatched")
                self.assertEqual(self.peer.calls, [])

    def test_replace_append_and_clear_with_visible_known_ime_never_tap_or_fallback(self):
        for name, args, operation in [
            ("focus_and_input_text", {"coordinates": [50, 30], "text": "🟢", "clear_before_input": True}, "replace"),
            ("focus_and_input_text", {"coordinates": [50, 30], "text": "🟢"}, "append"),
            ("focus_and_clear_text", {"coordinates": [50, 30]}, "clear")]:
            with self.subTest(operation=operation):
                self.peer = Peer(self.config)
                reply, body = self.run_tool(name, args)
                self.assertFalse(reply["isError"])
                self.assertEqual(body["dispatch_state"], "dispatched")
                self.assertFalse(body["application_outcome_verified"])
                self.assertNotIn("/action", self.endpoints())
                self.assertEqual(self.endpoints().count("/input/prepare"), 1)
                self.assertEqual(self.endpoints().count("/input/commit"), 1)
                prepare, commit = self.peer.calls[-2][1], self.peer.calls[-1][1]
                self.assertEqual(prepare["target"], {"package": APP, "window_id": 9, "class": "android.widget.EditText",
                                                   "resource_id": "search", "bounds": [10, 10, 200, 60], "coordinates": [50, 30]})
                self.assertEqual(prepare["ime_packages"], [IME])
                self.assertEqual(commit["operation"], operation)
                self.assertEqual(commit["text"], "" if operation == "clear" else "🟢")
                self.assertNotIn("2" * 64, str(reply))
                self.assertNotIn("🟢", str(reply))

    def test_known_ime_observation_is_filtered_and_does_not_authorize_gestures(self):
        reply, body = self.run_tool("get_ui_hierarchy", {})
        self.assertFalse(reply["isError"])
        self.assertNotIn(IME, body["xml"])
        self.peer.calls.clear()
        reply, body = self.run_tool("tap", {"coordinates": [50, 30]})
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("/action", self.endpoints())

    def test_legacy_mode_still_rejects_even_known_keyboard(self):
        del self.config["targeted_input"]
        reply, body = self.run_tool()
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("/input/prepare", self.endpoints())

    def test_unapproved_fake_or_ambiguous_ime_and_app_scope_are_rejected(self):
        cases = [KEYBOARD.replace(IME, "org.other.ime"), KEYBOARD.replace('window-type="input_method"', 'window-type="application"'),
                 KEYBOARD + KEYBOARD, KEYBOARD.replace('editable="false"', 'editable="true"'),
                 KEYBOARD.replace('[0,300][300,600]', '[0,0][300,600]'),
                 KEYBOARD.replace('<node package="' + IME + '" focused=', '<node package="org.foreign.app" focused='),
                 KEYBOARD + APPLICATION,
                 '<node package="com.android.systemui" window-type="system" window-active="true"/>']
        for extra in cases:
            with self.subTest(extra=extra):
                self.peer = Peer(self.config)
                self.peer.xml = '<hierarchy>' + APPLICATION + extra + '</hierarchy>'
                reply, body = self.run_tool()
                self.assertTrue(reply["isError"])
                self.assertEqual(body["dispatch_state"], "not_dispatched")
                self.assertNotIn("/input/prepare", self.endpoints())

    def test_missing_stale_ambiguous_or_unsafe_field_never_prepares(self):
        cases = [APPLICATION.replace('focused="true" enabled', 'focused="false" enabled'),
                 APPLICATION.replace(FIELD, FIELD + FIELD), APPLICATION.replace('editable="true"', 'editable="false"'),
                 APPLICATION.replace('enabled="true"', 'enabled="false"'),
                 APPLICATION.replace('visible-to-user="true"', 'visible-to-user="false"'),
                 APPLICATION.replace('password="false"', 'password="true"'),
                 APPLICATION.replace('window-id="9"', 'window-id="-1"'),
                 APPLICATION.replace('[0,0][300,600]', '[0,0][100,600]'),
                 APPLICATION.replace('class="android.widget.EditText"', ''),
                 APPLICATION.replace('[10,10][200,60]', '[100,100][200,160]')]
        for application in cases:
            with self.subTest(application=application):
                self.peer = Peer(self.config)
                self.peer.xml = '<hierarchy>' + application + KEYBOARD + '</hierarchy>'
                reply, body = self.run_tool()
                self.assertTrue(reply["isError"])
                self.assertEqual(body["dispatch_state"], "not_dispatched")
                self.assertNotIn("/input/prepare", self.endpoints())
                self.assertNotIn("/action", self.endpoints())

    def test_field_focus_is_rechecked_after_the_initial_observation(self):
        original = self.peer.helper
        dumps = 0
        def helper(path, payload=None):
            nonlocal dumps
            if path == "/dump?fields=xml":
                dumps += 1
                if dumps == 2:
                    self.peer.xml = self.peer.xml.replace('focused="true" enabled', 'focused="false" enabled')
            return original(path, payload)
        self.peer.helper = helper
        reply, body = self.run_tool()
        self.assertTrue(reply["isError"])
        self.assertEqual(dumps, 2)
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("/action", self.endpoints())
        self.assertNotIn("/input/prepare", self.endpoints())

    def test_prepare_response_drift_or_failure_never_commits(self):
        changes = [lambda r: r.update(success=False), lambda r: r.update(instance="3" * 32),
                   lambda r: r.update(generation=8), lambda r: r.update(protocol=True), lambda r: r.update(ticket="short"),
                   lambda r: r.update(ttl_ms=6000), lambda r: r.update(extra=True),
                   lambda r: r["target"].update(window_id=10), lambda r: r["target"].update(bounds=[11, 10, 200, 60]),
                   lambda r: r["target"].update(coordinates=[True, 30])]
        for change in changes:
            with self.subTest(change=change):
                self.peer = Peer(self.config)
                self.peer.prepare_change = change
                reply, body = self.run_tool()
                self.assertTrue(reply["isError"])
                self.assertEqual(body["dispatch_state"], "not_dispatched")
                self.assertNotIn("/input/commit", self.endpoints())

    def test_prepare_timeout_and_expiry_do_not_retry_or_commit(self):
        self.peer.prepare_error = TimeoutError("private token and text")
        reply, body = self.run_tool()
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("private", str(reply))
        self.assertEqual(self.endpoints().count("/input/prepare"), 1)
        self.assertNotIn("/input/commit", self.endpoints())
        self.peer = Peer(self.config)
        with patch.object(mobile.time, "monotonic", side_effect=[100.0, 105.0]):
            reply, body = self.run_tool()
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("/input/commit", self.endpoints())

    def test_commit_timeout_false_unknown_and_malformed_never_replay(self):
        changes = [lambda r: r.update(success=False, dispatch_state="unknown", code="action_unconfirmed"),
                   lambda r: r.update(success=False, code="private secret"), lambda r: r.update(generation=8),
                   lambda r: r.update(protocol=True), lambda r: r.update(dispatch_state="not_dispatched", code="unknown_reason"),
                   lambda r: r.update(extra=True)]
        for change in changes + [None]:
            with self.subTest(change=change):
                self.peer = Peer(self.config)
                self.peer.commit_change = change
                if change is None:
                    self.peer.commit_error = TimeoutError("private token and text")
                reply, body = self.run_tool()
                self.assertTrue(reply["isError"])
                self.assertEqual(body["dispatch_state"], "unknown")
                self.assertFalse(body["retry_safe"])
                self.assertNotIn("private", str(reply))
                self.assertEqual(self.endpoints().count("/input/commit"), 1)
                self.assertNotIn("/action", self.endpoints())

    def test_explicit_commit_refusal_is_not_dispatched(self):
        self.peer.commit_change = lambda r: r.update(success=False, dispatch_state="not_dispatched", code="focus_rejected")
        reply, body = self.run_tool()
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertFalse(body["retry_safe"])

    def test_prior_tap_is_still_dispatched_when_later_text_refused(self):
        self.peer.xml = '<hierarchy>' + APPLICATION.replace('focused="true" enabled', 'focused="false" enabled') + '</hierarchy>'
        original = self.peer.helper
        def helper(path, payload=None):
            response = original(path, payload)
            if path == "/action":
                self.peer.xml = '<hierarchy>' + APPLICATION + KEYBOARD + '</hierarchy>'
            return response
        self.peer.helper = helper
        self.peer.commit_change = lambda r: r.update(success=False, dispatch_state="not_dispatched", code="target_changed")
        reply, body = self.run_tool()
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "unknown")
        self.assertEqual(self.endpoints().count("/action"), 1)
        self.assertEqual(self.endpoints().count("/input/commit"), 1)

    def test_unpaired_surrogate_is_never_sent_to_commit(self):
        reply, body = self.run_tool(args={"coordinates": [50, 30], "text": "\ud800"})
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("/input/commit", self.endpoints())

    def test_invalid_text_cannot_trigger_a_preparatory_tap(self):
        self.peer.xml = '<hierarchy>' + APPLICATION.replace('focused="true" enabled', 'focused="false" enabled') + '</hierarchy>'
        reply, body = self.run_tool(args={"coordinates": [50, 30], "text": "\ud800"})
        self.assertTrue(reply["isError"])
        self.assertEqual(body["dispatch_state"], "not_dispatched")
        self.assertNotIn("/action", self.endpoints())
        self.assertNotIn("/input/prepare", self.endpoints())
        self.assertNotIn("/input/commit", self.endpoints())


if __name__ == "__main__":
    unittest.main()
