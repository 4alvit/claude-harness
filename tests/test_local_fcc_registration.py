"""Registration preserves model routes/secrets and never manages FCC services."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import local_fcc_registration as registration
import local_model_runtime as runtime


class FakeStore:
    def __init__(self):
        self.snapshot = SimpleNamespace(
            managed={"MODEL": "open_router/openrouter/free", "MODEL_SONNET": "open_router/example/selected",
                     "MODEL_FALLBACKS": "open_router/example/fallback", "OPENROUTER_API_KEY": "synthetic-private-value",
                     "ANTHROPIC_AUTH_TOKEN": "synthetic-auth", "CUSTOM_VALUE": "keep"}, process={})
        self.commits = []

    def read(self):
        return self.snapshot

    def commit(self, values, *, expected):
        if expected is not self.snapshot:
            raise AssertionError("Missing optimistic snapshot")
        self.commits.append(deepcopy(values))
        self.snapshot = SimpleNamespace(managed=deepcopy(values), process={})


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.enterContext(patch.object(registration, "_existing_store", return_value=self.store))
        self.verify = self.enterContext(patch.object(runtime, "verify_config", return_value={"base_url": runtime.BASE_URL, "model": runtime.MODEL}))

    def test_only_endpoint_changes_and_repeat_is_idempotent(self):
        original = deepcopy(self.store.snapshot.managed)
        result = registration.register()
        self.assertEqual(result["status"], "registered")
        self.assertEqual(self.store.commits, [{**original, "OLLAMA_BASE_URL": runtime.BASE_URL}])
        self.assertFalse(result["running_server_reloaded"])
        self.assertFalse(result["local_only_guarantee"])
        self.assertEqual(registration.register()["status"], "already_registered")
        self.assertEqual(len(self.store.commits), 1)
        self.assertNotIn("synthetic", json.dumps(result))

    def test_check_validates_but_never_writes(self):
        result = registration.register(check=True)
        self.verify.assert_called_once_with(root=registration.ROOT)
        self.assertEqual(result["status"], "would_register")
        self.assertTrue(result["would_change"])
        self.assertFalse(result["changed"])
        self.assertEqual(self.store.commits, [])

    def test_missing_local_model_never_opens_fcc_config(self):
        self.verify.side_effect = runtime.LocalModelError("Local model is not configured")
        with patch.object(registration, "_existing_store", side_effect=AssertionError("No FCC read")):
            with self.assertRaisesRegex(registration.RegistrationError, "not configured"):
                registration.register()

    def test_conflicting_environment_override_fails_without_write(self):
        self.store.snapshot.process["OLLAMA_BASE_URL"] = "http://example.invalid"
        with self.assertRaisesRegex(registration.RegistrationError, "environment override"):
            registration.register()
        self.assertEqual(self.store.commits, [])

    def test_matching_environment_override_can_be_persisted(self):
        self.store.snapshot.process["OLLAMA_BASE_URL"] = runtime.BASE_URL
        self.assertTrue(registration.register()["changed"])

    def test_conflict_is_not_retried_and_does_not_expose_values(self):
        with patch.object(self.store, "commit", side_effect=ValueError("synthetic-private-value changed")) as commit:
            with self.assertRaises(registration.RegistrationError) as caught:
                registration.register()
        self.assertEqual(commit.call_count, 1)
        self.assertNotIn("synthetic", str(caught.exception))

    def test_invalid_existing_fcc_is_not_initialized_or_overwritten(self):
        with patch.object(self.store, "read", side_effect=ValueError("synthetic-invalid-setting")):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(registration.main([]), 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "blocked")
        self.assertNotIn("synthetic", output.getvalue())
        self.assertEqual(self.store.commits, [])

    def test_module_import_has_no_fcc_dependency_or_actions(self):
        source = "import sys; sys.path.insert(0, " + repr(str(registration.ROOT)) + "); import lib.local_fcc_registration; assert not any(n.startswith('free_claude_code') for n in sys.modules)"
        result = subprocess.run([sys.executable, "-I", "-c", source], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
