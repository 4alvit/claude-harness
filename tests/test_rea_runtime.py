"""Configured REA runtime selection stays inside validated local settings."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reverse"))
import reverse_mcp


class ConfiguredNodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.patch_root = mock.patch.object(reverse_mcp, "ROOT", self.root)
        self.patch_root.start()
        self.addCleanup(self.patch_root.stop)
        self.patch_env = mock.patch.dict(os.environ, {"REA_NODE_PATH": ""})
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)
        self.node = self.root / "runtime" / "bin" / "node"
        self.node.parent.mkdir(parents=True)
        self.node.write_text("#!/bin/sh\nexit 0\n")
        self.node.chmod(0o700)

    def configure_path(self, node_path: str):
        state = self.root / ".state"
        state.mkdir(mode=0o700, exist_ok=True)
        path = state / "rea-extended.json"
        path.write_text(json.dumps({"env": {"REA_NODE_PATH": node_path}}))
        path.chmod(0o600)

    def test_reads_executable_absolute_path_from_private_settings(self):
        self.configure_path(str(self.node))
        self.assertEqual(reverse_mcp.configured_node(), str(self.node.resolve()))

    def test_refuses_symlinked_state_directory(self):
        external = self.root / "external"
        external.mkdir()
        (external / "rea-extended.json").write_text(
            json.dumps({"env": {"REA_NODE_PATH": str(self.node)}}))
        (self.root / ".state").symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinked .state"):
            reverse_mcp.configured_node()

    def test_rejects_relative_or_non_executable_configured_paths(self):
        for value in ("relative/node", str(self.root / "missing-node")):
            with self.subTest(value=value):
                self.configure_path(value)
                with self.assertRaisesRegex(ValueError, "absolute executable"):
                    reverse_mcp.configured_node()

    def test_environment_override_is_also_validated(self):
        os.environ["REA_NODE_PATH"] = "relative/node"
        with self.assertRaisesRegex(ValueError, "absolute executable"):
            reverse_mcp.configured_node()


if __name__ == "__main__":
    unittest.main()
