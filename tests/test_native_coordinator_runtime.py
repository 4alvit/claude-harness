"""Reject unusable native process runtimes before writing pool/client state."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_jobs as jobs
UNSUPPORTED = {"compatible": False, "requirement": "Native process controls are unavailable"}


class NativeCoordinatorRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.harness = self.root / "harness"
        (self.harness / ".state").mkdir(parents=True)
        (self.harness / ".state/installation.json").write_text(json.dumps(
            {"schema_version": 1, "backend": "claude-native", "auth": "subscription"}))
        self.work = self.root / "work"
        self.work.mkdir()
        self.state = self.root / "pool"

    def open(self, **kwargs):
        return jobs.Store(self.state, harness_root=self.harness, allowed_roots=[self.work],
                          runner_command=[sys.executable, "-c", "pass"], **kwargs)

    def test_native_new_pool_rejects_unsupported_runtime_without_creating_state(self):
        with mock.patch.object(jobs.execution_backend, "native_runtime_check", return_value=UNSUPPORTED):
            with self.assertRaisesRegex(ValueError, "process controls"):
                self.open()
        self.assertFalse(self.state.exists())

    def test_native_reopen_under_changed_runtime_preserves_existing_database(self):
        with mock.patch.object(jobs.execution_backend, "native_runtime_check", return_value={"compatible": True}):
            store = self.open()
            self.assertEqual(store.list(), [])
        database = self.state / "jobs.sqlite3"
        before = database.read_bytes()
        with mock.patch.object(jobs.execution_backend, "native_runtime_check", return_value=UNSUPPORTED):
            with self.assertRaisesRegex(ValueError, "process controls"):
                jobs.Store.reopen(self.state)
        self.assertEqual(database.read_bytes(), before)

    def test_fcc_pool_metadata_does_not_require_native_runtime(self):
        with mock.patch.object(jobs.execution_backend, "native_runtime_check", side_effect=AssertionError("Native check reached")):
            store = self.open(backend="fcc")
            self.assertEqual(store.list(), [])
            self.assertEqual(jobs.Store.reopen(self.state).list(), [])

    def test_native_client_configuration_rejects_before_output_is_written(self):
        namespace = runpy.run_path(str(ROOT / "bin/coordinator-config"))
        output = self.root / "native-client.json"
        arguments = ["coordinator-config", "--client", "claude", "--backend", "claude-native",
                     "--allow-root", str(self.work), "--output", str(output)]
        with mock.patch.object(sys, "argv", arguments), contextlib.redirect_stderr(io.StringIO()):
            with mock.patch.object(jobs.execution_backend, "native_runtime_check", return_value=UNSUPPORTED):
                with self.assertRaises(SystemExit) as error:
                    namespace["main"]()
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(output.exists())

    def test_fcc_client_configuration_does_not_require_native_runtime(self):
        namespace = runpy.run_path(str(ROOT / "bin/coordinator-config"))
        output = self.root / "fcc-client.json"
        arguments = ["coordinator-config", "--client", "claude", "--backend", "fcc",
                     "--allow-root", str(self.work), "--output", str(output)]
        with mock.patch.object(sys, "argv", arguments):
            with mock.patch.object(jobs.execution_backend, "native_runtime_check", side_effect=AssertionError("Native check reached")):
                namespace["main"]()
        entry = json.loads(output.read_text())["mcpServers"]["fcc-harness"]
        self.assertEqual(entry["command"], str(ROOT / "bin/harness-mcp"))


if __name__ == "__main__":
    unittest.main()
