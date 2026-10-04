"""Do not signal a recycled, unrelated, or unauthenticated process."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import proxy_control as proxy


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.state_path = Path(self.directory.name) / "proxy.json"
        self.path_patch = patch.object(proxy, "STATE", self.state_path)
        self.path_patch.start()
        self.state = {"pid": 12345, "port": 18082, "nonce": "test-nonce", "identity": {"command": proxy.SERVER_SCRIPT, "started": "today"}}

    def tearDown(self):
        self.path_patch.stop()
        self.directory.cleanup()

    def marker(self, **changes):
        return {"harness": "victron-claude", "vision_adapter": True, "pid": 12345, "port": 18082, "control_nonce": "test-nonce", **changes}

    def test_marker_requires_all_identity_fields(self):
        self.assertTrue(proxy.marker_matches(self.state, self.marker()))
        for change in [{"pid": 99}, {"port": 8082}, {"control_nonce": "other"}, {"vision_adapter": False}, {"harness": "other"}]:
            self.assertFalse(proxy.marker_matches(self.state, self.marker(**change)))

    def test_state_permissions(self):
        proxy.write_state(self.state)
        self.assertEqual(self.state_path.stat().st_mode & 0o777, 0o600)

    def test_process_reuse_does_not_match(self):
        with patch.object(proxy, "process_identity", return_value={**self.state["identity"], "started": "tomorrow"}):
            self.assertFalse(proxy.same_process(self.state))

    def test_stale_pid_never_signalled(self):
        proxy.write_state(self.state)
        with patch.object(proxy, "same_process", return_value=False), patch.object(proxy.os, "kill") as kill, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(proxy.stop(), 0)
            kill.assert_not_called()

    def test_wrong_nonce_never_signalled(self):
        proxy.write_state(self.state)
        with patch.object(proxy, "same_process", return_value=True), patch.object(proxy, "endpoint", return_value=self.marker(control_nonce="wrong")), patch.object(proxy.os, "kill") as kill:
            with self.assertRaises(RuntimeError):
                proxy.stop()
            kill.assert_not_called()

    def test_verified_process_gets_only_sigterm(self):
        proxy.write_state(self.state)
        with patch.object(proxy, "same_process", side_effect=[True, True, False]), patch.object(proxy, "endpoint", return_value=self.marker()), patch.object(proxy.os, "kill") as kill, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(proxy.stop(), 0)
            kill.assert_called_once_with(12345, proxy.signal.SIGTERM)

    def test_existing_unready_owner_blocks_duplicate(self):
        proxy.write_state(self.state)
        with patch.object(proxy, "running", return_value=False), patch.object(proxy, "same_process", return_value=True), patch.object(proxy.subprocess, "Popen") as popen:
            with self.assertRaises(RuntimeError):
                proxy.start(18082)
            popen.assert_not_called()

    def test_unowned_live_endpoint_not_adopted(self):
        with patch.object(proxy, "endpoint", return_value=self.marker()), patch.object(proxy.subprocess, "Popen") as popen:
            with self.assertRaises(RuntimeError):
                proxy.start(18082)
            popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
