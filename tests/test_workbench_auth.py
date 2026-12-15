"""Authentication lifetime and replay tests without provider requests."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench.auth import OwnerAuth, browser_label, fingerprint, MAX_SESSIONS, REMEMBER_SECONDS, SESSION_SECONDS


class OwnerAuthTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.token = "owner-token-" * 5
        self.auth = OwnerAuth(self.root, self.token)

    def tearDown(self):
        self.temporary.cleanup()

    def test_remembered_cookie_survives_restart_without_storing_bearer(self):
        cookie, lifetime = self.auth.create_session(True, "local")
        self.assertEqual(lifetime, REMEMBER_SECONDS)
        stored = self.auth.path.read_text()
        self.assertNotIn(cookie, stored)
        self.assertNotIn(self.token, stored)
        self.assertEqual(self.auth.path.stat().st_mode & 0o777, 0o600)
        restored = OwnerAuth(self.root, self.token)
        self.assertEqual(restored.sessions, self.auth.sessions)
        self.assertIn(fingerprint(cookie), restored.sessions)

    def test_temporary_cookie_does_not_survive_restart(self):
        cookie, _ = self.auth.create_session(False, "local")
        self.assertIn(fingerprint(cookie), self.auth.sessions)
        self.assertFalse(OwnerAuth(self.root, self.token).sessions)

    def test_logout_rotation_expiry_and_tampering_revoke_access(self):
        cookie, _ = self.auth.create_session(True, "local")
        self.assertFalse(OwnerAuth(self.root, self.token + "rotated").sessions)
        self.auth.revoke(cookie)
        self.assertFalse(OwnerAuth(self.root, self.token).sessions)
        cookie, _ = self.auth.create_session(True, "local")
        self.auth.sessions[fingerprint(cookie)]["expires"] = time.time() - 1
        self.auth.save()
        self.assertFalse(OwnerAuth(self.root, self.token).sessions)
        self.auth.create_session(True, "local")
        data = json.loads(self.auth.path.read_text())
        data["payload"] = data["payload"].replace('"local"', '"attacker"')
        self.auth.path.write_text(json.dumps(data))
        self.assertFalse(OwnerAuth(self.root, self.token).sessions)

    def test_session_and_ticket_stores_are_bounded(self):
        first, _ = self.auth.create_session(True, "local")
        for _ in range(MAX_SESSIONS + 2):
            self.auth.create_session(True, "local")
            self.auth.issue_ticket("local")
        self.assertEqual(len(self.auth.sessions), MAX_SESSIONS)
        self.assertEqual(len(self.auth.tickets), MAX_SESSIONS)
        self.assertNotIn(fingerprint(first), OwnerAuth(self.root, self.token).sessions)

    def test_ticket_is_short_lived_audience_bound_single_use_and_not_persisted(self):
        ticket = self.auth.issue_ticket("local")
        self.assertFalse(self.auth.consume_ticket(ticket, "lan"))
        self.assertTrue(self.auth.consume_ticket(ticket, "local"))
        self.assertFalse(self.auth.consume_ticket(ticket, "local"))
        ticket = self.auth.issue_ticket("local")
        self.auth.tickets[fingerprint(ticket)]["expires"] = 0
        self.assertFalse(self.auth.consume_ticket(ticket, "local"))
        self.assertFalse(OwnerAuth(self.root, self.token).tickets)

    def test_refuses_symlink_store(self):
        self.auth.path.symlink_to(self.root / "elsewhere")
        with self.assertRaisesRegex(ValueError, "Invalid browser session"):
            OwnerAuth(self.root, self.token)

    def test_legacy_sessions_migrate_once_without_changing_cookie_or_csrf(self):
        cookie, _ = self.auth.create_session(True, "local")
        key = fingerprint(cookie)
        legacy = {name: self.auth.sessions[key][name] for name in ("csrf", "expires", "remember", "audience")}
        payload = json.dumps({key: legacy})
        self.auth.path.write_text(json.dumps({"payload": payload, "signature": self.auth.signature(payload)}))
        restored = OwnerAuth(self.root, self.token)
        row = restored.sessions[key]
        self.assertEqual({name: row[name] for name in legacy}, legacy)
        self.assertEqual(row["created_at"], legacy["expires"] - REMEMBER_SECONDS)
        self.assertEqual(row["label"], "Remembered browser")
        self.assertNotIn(row["id"], {cookie, key, row["csrf"]})
        self.assertEqual(OwnerAuth(self.root, self.token).sessions, restored.sessions)

    def test_session_replacement_and_revocation_are_transactional(self):
        cookie, _ = self.auth.create_session(True, "local")
        for _ in range(MAX_SESSIONS - 1):
            self.auth.create_session(True, "local")
        old_sessions = dict(self.auth.sessions)
        disk = self.auth.path.read_bytes()
        current_id = self.auth.sessions[fingerprint(cookie)]["id"]
        operations = (
            lambda: self.auth.create_session(True, "local", replace_cookie=cookie),
            lambda: self.auth.create_session(True, "local"),
            lambda: self.auth.revoke(cookie),
            lambda: self.auth.revoke_id(current_id),
            lambda: self.auth.revoke_others(current_id),
        )
        with patch("workbench.auth.write_private", side_effect=OSError("private path")):
            for operation in operations:
                with self.subTest(operation=operation), self.assertRaisesRegex(RuntimeError, "no access changes"):
                    operation()
                self.assertEqual(self.auth.sessions, old_sessions)
                self.assertEqual(self.auth.path.read_bytes(), disk)
                for key, row in old_sessions.items():
                    self.assertIs(self.auth.sessions[key], row)

    def test_repeated_browser_login_replaces_only_that_browser(self):
        cookie, _ = self.auth.create_session(True, "local")
        other, _ = self.auth.create_session(True, "https://192.168.1.2:18788")
        replacement, lifetime = self.auth.create_session(False, "local", replace_cookie=cookie)
        self.assertEqual(lifetime, SESSION_SECONDS)
        self.assertNotIn(fingerprint(cookie), self.auth.sessions)
        self.assertEqual(set(self.auth.sessions), {fingerprint(other), fingerprint(replacement)})
        self.assertEqual(set(OwnerAuth(self.root, self.token).sessions), {fingerprint(other)})

    def test_session_listing_hides_credentials_and_raw_user_agent(self):
        agent = 'Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/123.0 secret-device <script>'
        cookie, _ = self.auth.create_session(True, "local", user_agent=agent)
        other, _ = self.auth.create_session(False, "https://192.168.1.2:18788", user_agent="unknown <script>")
        public, _ = self.auth.create_session(False, "https://workbench.example.test")
        row = self.auth.sessions[fingerprint(cookie)]
        values = self.auth.list_sessions(row["id"], "https://workbench.example.test")
        self.assertEqual({item["transport"] for item in values}, {"local", "lan", "public"})
        self.assertEqual(sum(item["current"] for item in values), 1)
        self.assertEqual(row["label"], "Chrome on macOS")
        self.assertEqual(browser_label("unknown <script>"), "Browser")
        serialized = json.dumps(values)
        for secret in (cookie, other, public, fingerprint(cookie), row["csrf"], self.token, "secret-device", "<script>"):
            self.assertNotIn(secret, serialized)

    def test_corrupt_store_errors_are_actionable_and_preserve_file(self):
        invalid_payloads = [[], {"bad-hash": {}}]
        invalid_payloads.extend({"a" * 64: {"remember": True, "csrf": "a" * 43,
            "expires": invalid, "audience": "local"}} for invalid in (float("nan"), 10 ** 500, True))
        invalid_files = ["not json", "[]", '{"payload": null, "signature": false}']
        invalid_files.extend(json.dumps({"payload": json.dumps(payload),
            "signature": self.auth.signature(json.dumps(payload))}) for payload in invalid_payloads)
        for contents in invalid_files:
            with self.subTest(contents=contents):
                self.auth.path.write_text(contents)
                with self.assertRaisesRegex(ValueError, "Invalid browser session store; restore a valid backup"):
                    OwnerAuth(self.root, self.token)
                self.assertEqual(self.auth.path.read_text(), contents)


if __name__ == "__main__":
    unittest.main()
