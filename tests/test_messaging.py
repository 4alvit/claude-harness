"""No-network contract tests for messaging adapters, using disposable data."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integrations import messaging


class MessagingTests(unittest.TestCase):
    def setUp(self):
        self.config = {"telegram": {
            "base_url": "https://api.telegram.org", "auth_type": "telegram_bot",
            "credential": {"kind": "env", "name": "HARNESS_TEST_NOT_A_REAL_TOKEN"},
            "chat_ids": ["-1001234567890", "12345"],
        }}
        self.request = patch.object(messaging.common, "request_json").start()
        self.credentials = patch.object(messaging.common, "credential_status", return_value={
            "configured": True, "credential_available": True, "source": "env",
        }).start()
        self.addCleanup(patch.stopall)

    def assert_error(self, code, name, args, config=None):
        with self.assertRaises(messaging.common.IntegrationError) as raised:
            messaging.call(name, args, self.config if config is None else config)
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def test_catalog_keeps_send_separate_and_has_no_polling_or_arbitrary_api(self):
        self.assertEqual(set(messaging.TOOLS), {"telegram_status", "telegram_read", "irc_status"})
        self.assertEqual(set(messaging.WRITE_TOOLS), {"telegram_send"})
        for name, tool in {**messaging.TOOLS, **messaging.WRITE_TOOLS}.items():
            self.assertEqual(name, tool["name"])
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assert_error("UNKNOWN_TOOL", "getUpdates", {})
        self.request.assert_not_called()

    def test_offline_status_does_not_authenticate_or_fetch_token(self):
        self.credentials.return_value = {"configured": True, "credential_available": None,
                                         "source": "keychain", "probe_required": True}
        result = messaging.call("telegram_status", {}, self.config)
        self.assertTrue(result["configured"])
        self.assertIsNone(result["credential_available"])
        self.assertTrue(result["credential_probe_required"])
        self.assertIsNone(result["authenticated"])
        self.assertFalse(result["probed"])
        self.assertFalse(result["chat_access_verified"])
        self.request.assert_not_called()
        self.credentials.reset_mock()
        result = messaging.call("telegram_status", {"probe": True}, {})
        self.assertFalse(result["configured"])
        self.assertFalse(result["probed"])
        self.credentials.assert_not_called()
        self.request.assert_not_called()

    def test_explicit_identity_probe_only_get_me_and_projects_metadata(self):
        self.credentials.return_value["credential_available"] = None
        self.request.return_value = {"ok": True, "result": {"id": 123, "is_bot": True,
            "username": "fixture_bot", "first_name": "F" * 600, "secret": "not returned"}}
        result = messaging.call("telegram_status", {"probe": True}, self.config)
        self.request.assert_called_once_with(self.config["telegram"], method="GET", path="/getMe", params=None, body=None)
        self.assertTrue(result["authenticated"])
        self.assertTrue(result["probed"])
        self.assertFalse(result["chat_access_verified"])
        self.assertEqual(len(result["bot"]["first_name"]), 256)
        self.assertNotIn("secret", json.dumps(result))

    def test_chat_metadata_uses_only_allowed_numeric_target_and_drops_content(self):
        self.request.return_value = {"ok": True, "result": {"id": -1001234567890,
            "type": "supergroup", "title": "Fixture chat", "username": "fixture_chat", "is_forum": False,
            "pinned_message": {"text": "private message"}, "invite_link": "private invitation",
            "location": {"address": "private address"}, "description": "unrequested text", "photo": {"file_id": "private"}}}
        result = messaging.call("telegram_read", {"chat_id": "-1001234567890"}, self.config)
        self.request.assert_called_once_with(self.config["telegram"], method="GET", path="/getChat", params={"chat_id": "-1001234567890"}, body=None)
        self.assertEqual(result["chat"], {"id": -1001234567890, "type": "supergroup", "title": "Fixture chat", "username": "fixture_chat", "is_forum": False})
        self.assertFalse(result["messages_read"])
        self.assertFalse(result["history_supported"])
        self.assertNotIn("private", json.dumps(result))

    def test_missing_empty_or_nonmatching_allowlist_rejected_before_transport(self):
        for tool, args in [("telegram_read", {"chat_id": "12345"}),
                           ("telegram_send", {"chat_id": "12345", "text": "fixture"})]:
            for entries in (None, [], ["12346"]):
                with self.subTest(tool=tool, entries=entries):
                    config = copy.deepcopy(self.config)
                    if entries is None:
                        del config["telegram"]["chat_ids"]
                    else:
                        config["telegram"]["chat_ids"] = entries
                    self.assert_error("SCOPE_DENIED", tool, args, config)
        self.request.assert_not_called()

    def test_malformed_inputs_never_dispatch(self):
        cases = [
            ("telegram_status", {"probe": 1}), ("irc_status", {"probe": True}),
            ("telegram_read", {"chat_id": 12345}), ("telegram_read", {"chat_id": "@fixture"}),
            ("telegram_read", {"chat_id": "0012345"}), ("telegram_read", {"chat_id": "0"}),
            ("telegram_read", {"chat_id": "4503599627370496"}),
            ("telegram_read", {"chat_id": "12345", "method": "getUpdates"}),
            ("telegram_send", {"chat_id": "12345", "text": ""}),
            ("telegram_send", {"chat_id": "12345", "text": "x" * 4097}),
            ("telegram_send", {"chat_id": "12345", "text": "bad\x00text"}),
            ("telegram_send", {"chat_id": "12345", "text": "bad\ud800text"}),
            ("telegram_send", {"chat_id": "12345", "text": "fixture", "reply_to_message_id": True}),
            ("telegram_send", {"chat_id": "12345", "text": "fixture", "reply_to_message_id": 0}),
            ("telegram_send", {"chat_id": "12345", "text": "fixture", "parse_mode": "HTML"}),
            ("telegram_send", {"chat_id": "12345", "text": "fixture", "reply_chat_id": "12346"}),
        ]
        for name, args in cases:
            with self.subTest(name=name, keys=list(args)):
                self.assert_error("INVALID_ARGUMENTS", name, args)
        self.request.assert_not_called()
        self.credentials.assert_not_called()

    def test_bad_service_configuration_never_dispatches(self):
        cases = [{"base_url": "https://evil.example"}, {"base_url": "https://api.telegram.org/"},
                 {"auth_type": "bearer"}, {"chat_ids": "12345"}, {"chat_ids": [12345]},
                 {"chat_ids": ["12345", "12345"]}, {"chat_ids": ["0"]}]
        for changes in cases:
            config = copy.deepcopy(self.config)
            config["telegram"].update(changes)
            with self.subTest(changes=changes):
                self.assert_error("INVALID_CONFIG", "telegram_status", {}, config)
        self.request.assert_not_called()

    def test_disabled_services_and_missing_credentials_do_not_probe(self):
        disabled = copy.deepcopy(self.config)
        disabled["telegram"]["enabled"] = False
        result = messaging.call("telegram_status", {"probe": True}, disabled)
        self.assertEqual(result["state"], "disabled")
        self.assertFalse(result["probed"])
        self.assert_error("DISABLED", "telegram_read", {"chat_id": "12345"}, disabled)
        self.assert_error("DISABLED", "telegram_send", {"chat_id": "12345", "text": "fixture"}, disabled)
        self.credentials.assert_not_called()
        self.credentials.return_value["credential_available"] = False
        result = messaging.call("telegram_status", {"probe": True}, self.config)
        self.assertEqual(result["state"], "credential_missing")
        self.assertFalse(result["probed"])
        self.assertIsNone(result["authenticated"])
        self.request.assert_not_called()

    def test_response_identity_and_chat_must_match(self):
        cases = [
            ("telegram_status", {"probe": True}, {"id": 123, "is_bot": False}),
            ("telegram_status", {"probe": True}, {"id": True, "is_bot": True}),
            ("telegram_read", {"chat_id": "12345"}, {"id": 999, "type": "private"}),
            ("telegram_read", {"chat_id": "12345"}, {"id": "12345", "type": "private"}),
            ("telegram_read", {"chat_id": "12345"}, {"id": 12345, "type": "unknown"}),
        ]
        for name, args, result in cases:
            self.request.return_value = {"ok": True, "result": result}
            self.assert_error("INVALID_RESPONSE", name, args)

    def test_remote_error_text_and_unexpected_transport_errors_are_not_echoed(self):
        leaked = "https://api.telegram.org/bot123:NOT_A_REAL_TOKEN/getMe"
        self.request.return_value = {"ok": False, "description": leaked, "error_code": 401}
        error = self.assert_error("TELEGRAM_API_ERROR", "telegram_status", {"probe": True})
        self.assertNotIn(leaked, str(error))
        self.request.side_effect = RuntimeError(leaked)
        error = self.assert_error("TRANSPORT_ERROR", "telegram_status", {"probe": True})
        self.assertNotIn(leaked, str(error))

    def test_send_plain_text_exact_target_and_reply_without_fallback(self):
        self.request.return_value = {"ok": True, "result": {"message_id": 7, "date": 1234567890,
            "chat": {"id": 12345, "type": "private", "first_name": "Not echoed"},
            "text": "Not echoed", "reply_to_message": {"text": "Not echoed"}}}
        args = {"chat_id": "12345", "text": "<literal>\nFixture 😀", "reply_to_message_id": 3}
        result = messaging.call("telegram_send", args, self.config)
        self.request.assert_called_once_with(self.config["telegram"], method="POST", path="/sendMessage", params=None,
            body={"chat_id": "12345", "text": args["text"], "link_preview_options": {"is_disabled": True},
                  "reply_parameters": {"message_id": 3, "allow_sending_without_reply": False}})
        self.assertTrue(result["sent"])
        self.assertEqual(result["chat"], {"id": 12345, "type": "private"})
        self.assertEqual(result["message_id"], 7)
        self.assertFalse(result["retry_safe"])
        self.assertNotIn("Not echoed", json.dumps(result))

    def test_indeterminate_send_is_not_retried_or_claimed_successful(self):
        bad_responses = [None, {}, {"ok": True, "result": {}},
                         {"ok": True, "result": {"message_id": 7, "date": 123,
                          "chat": {"id": 987, "type": "private"}}}]
        for response in bad_responses:
            self.request.reset_mock()
            self.request.return_value = response
            error = self.assert_error("SEND_OUTCOME_UNKNOWN", "telegram_send", {"chat_id": "12345", "text": "fixture"})
            self.assertIn("do not retry", str(error))
            self.request.assert_called_once()
        self.request.reset_mock()
        self.request.side_effect = TimeoutError("private transport detail")
        error = self.assert_error("SEND_OUTCOME_UNKNOWN", "telegram_send", {"chat_id": "12345", "text": "fixture"})
        self.assertNotIn("private transport", str(error))
        self.request.assert_called_once()

    def irc_config(self):
        return {"irc": {"server": "irc.example.org", "port": 6697, "tls": True,
                         "nickname": "fixture_bot", "sasl_mechanism": "PLAIN", "sasl_username": "fixture",
                         "credential": {"kind": "env", "name": "HARNESS_TEST_NOT_A_REAL_PASSWORD"}}}

    def test_irc_is_offline_even_with_complete_prerequisites(self):
        with patch("socket.getaddrinfo") as dns, patch("socket.create_connection") as connect:
            result = messaging.call("irc_status", {}, self.irc_config())
            self.assertTrue(result["prerequisites_present"])
            self.assertFalse(result["connected"])
            self.assertIsNone(result["authenticated"])
            self.assertFalse(result["connection_adapter_implemented"])
            self.assertFalse(result["tls_verified"])
            self.assertEqual(result["missing_or_unsupported"], ["connection adapter"])
            dns.assert_not_called()
            connect.assert_not_called()
        self.request.assert_not_called()

    def test_irc_unknown_keychain_availability_is_not_failure_or_verified_auth(self):
        self.credentials.return_value = {"configured": True, "credential_available": None,
                                         "source": "keychain", "probe_required": True}
        result = messaging.call("irc_status", {}, self.irc_config())
        self.assertIsNone(result["credential_available"])
        self.assertIsNone(result["authenticated"])
        self.assertFalse(result["prerequisites_present"])
        self.assertIn("SASL credential availability not checked", result["missing_or_unsupported"])
        self.request.assert_not_called()

    def test_irc_invalid_prerequisites_are_reported_without_connection(self):
        for changes in ({"server": "https://irc.example.org"}, {"port": True}, {"tls": False},
                        {"nickname": "invalid\r\nJOIN #secret"}, {"sasl_mechanism": "EXTERNAL"},
                        {"sasl_username": "bad\x00username"}):
            config = self.irc_config()
            config["irc"].update(changes)
            with self.subTest(changes=changes):
                result = messaging.call("irc_status", {}, config)
                self.assertFalse(result["prerequisites_present"])
                self.assertFalse(result["connected"])
        self.credentials.reset_mock()
        result = messaging.call("irc_status", {}, {})
        self.assertFalse(result["configured"])
        self.credentials.assert_not_called()
        self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
