"""Authentication lifetime and replay tests without provider requests."""
import json
from pathlib import Path
import tempfile
import time
import unittest

from workbench.auth import OwnerAuth, fingerprint, MAX_SESSIONS, REMEMBER_SECONDS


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


if __name__ == "__main__":
    unittest.main()
