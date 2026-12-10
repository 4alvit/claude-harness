"""Worker MCP configuration is bounded, unambiguous and explicitly scoped."""
import json
import os
from pathlib import Path
import runpy
import socket
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import worker_config


class WorkerConfigTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "mcp.json"
        self.valid = {"mcpServers": {"fixture": {"command": "/fixture/server"}}}

    def write(self, value):
        self.path.write_text(json.dumps(value), encoding="utf-8")

    def load(self):
        return worker_config.load(self.path, {"fixture"})

    def test_accepts_local_process_fields_without_rewriting_them(self):
        server = {"command": "server", "type": "stdio", "args": ["", "space in argument", "中文"],
                  "env": {"RUNTIME_PATH": "/some runtime", "lower_case": ""}}
        self.write({"mcpServers": {"fixture": server}})
        self.assertEqual(self.load(), {"mcpServers": {"fixture": server}})

    def test_graphify_accepts_only_reviewed_http_endpoint(self):
        self.write({"mcpServers": {"graphify": dict(worker_config.GRAPHIFY_SERVER)}})
        self.assertEqual(worker_config.load(self.path, {"graphify"})["mcpServers"]["graphify"],
                         worker_config.GRAPHIFY_SERVER)
        variants = [
            {"type": "http", "url": "http://api.graphify.com/mcp"},
            {"type": "http", "url": "https://api.graphify.com.evil.invalid/mcp"},
            {"type": "http", "url": "https://api.graphify.com/mcp?token=private-value"},
            {"type": "http", "url": "https://private-value@api.graphify.com/mcp"},
            worker_config.GRAPHIFY_SERVER | {"headers": {"Authorization": "private-value"}},
            worker_config.GRAPHIFY_SERVER | {"command": "private-value"},
            {"command": "private-value"}, None,
        ]
        for server in variants:
            with self.subTest(server=server):
                self.write({"mcpServers": {"graphify": server}})
                with self.assertRaises(ValueError) as error:
                    worker_config.load(self.path, {"graphify"})
                self.assertNotIn("private-value", str(error.exception))
        self.write({"mcpServers": {"fixture": dict(worker_config.GRAPHIFY_SERVER)}})
        with self.assertRaises(ValueError):
            self.load()

    def test_generated_profiles_from_both_backends_preserve_service_policy(self):
        setup = runpy.run_path(str(ROOT / "bin/setup"))
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        validate = runner["validate_config"]
        with mock.patch.dict(validate.__globals__, {
                "config_path": lambda name: self.root / runner["PROFILES"][name]["config"]}):
            for backend in ("fcc", "claude-native"):
                configurations = setup["configurations"](backend)
                for profile, details in runner["PROFILES"].items():
                    with self.subTest(backend=backend, profile=profile):
                        # The generated installation paths remain the reviewed paths.
                        expected = {"mcpServers": configurations[details["config"]]}
                        (self.root / details["config"]).write_text(json.dumps(expected))
                        self.assertEqual(validate(profile), expected)

    def test_rejects_remote_unknown_and_malformed_server_fields_without_data(self):
        bad_servers = [
            {"command": "/fixture/server", "url": "https://private-value.invalid"},
            {"command": "/fixture/server", "headers": {"Authorization": "private-value"}},
            {"command": "/fixture/server", "type": "http"},
            {"command": "/fixture/server", "type": "sse"},
            {"command": "/fixture/server", "type": None},
            {"command": "/fixture/server", "private-value": True},
            {}, {"command": " "}, {"command": 3}, {"command": "private-value\0"},
            {"command": "private-value\ud800"},
            *({"command": "/fixture/server", "args": value} for value in (
                "private-value", None, [3], ["private-value\0"], ["private-value\ud800"])),
            *({"command": "/fixture/server", "env": value} for value in (
                "private-value", None, {"KEY": 1}, {"": "private-value"},
                {"BAD=NAME": "private-value"}, {"BAD\0NAME": "private-value"},
                {"KEY": "private-value\0"}, {"KEY": "private-value\ud800"})),
            None, [], "private-value",
        ]
        for server in bad_servers:
            with self.subTest(server=server):
                self.write({"mcpServers": {"fixture": server}})
                with self.assertRaises(ValueError) as error:
                    self.load()
                self.assertNotIn("private-value", str(error.exception))

    def test_rejects_top_level_extensions_and_any_unreviewed_server(self):
        for value in (None, [], {}, {"mcpServers": []},
                      {"mcpServers": {}, "hooks": {"private-value": True}},
                      {"mcpServers": {}}, {"mcpServers": {"unexpected": self.valid["mcpServers"]["fixture"]}}):
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(ValueError) as error:
                    self.load()
                self.assertNotIn("private-value", str(error.exception))

    def test_rejects_duplicate_keys_at_every_level_and_nonstandard_json(self):
        for raw in (
            '{"mcpServers":{},"mcpServers":{}}',
            '{"mcpServers":{"fixture":{},"fixture":{}}}',
            '{"mcpServers":{"fixture":{"command":"a","command":"private-value"}}}',
            '{"mcpServers":{"fixture":{"command":"a","env":{"private-value":"a","private-value":"b"}}}}',
            '{"mcpServers":{"fixture":{"command":NaN}}}',
            '{"mcpServers":{"fixture":{"command":Infinity}}}',
            '{"mcpServers":{"fixture":{"command":-Infinity}}}',
            '{"private-value":', '[' * 2000 + '"private-value"' + ']' * 2000,
        ):
            with self.subTest(raw=raw[:80]):
                self.path.write_text(raw)
                with self.assertRaises(ValueError) as error:
                    self.load()
                self.assertNotIn("private-value", str(error.exception))
        self.path.write_bytes(b'\xffprivate-value')
        with self.assertRaisesRegex(ValueError, 'valid UTF-8 JSON'):
            self.load()

    def test_rejects_symlinks_special_files_missing_files_and_oversize(self):
        self.write(self.valid)
        original = self.root / "original.json"
        self.path.rename(original)
        self.path.symlink_to(original)
        with self.assertRaisesRegex(ValueError, 'non-symlink'):
            self.load()
        self.path.unlink()
        os.mkfifo(self.path)
        with self.assertRaisesRegex(ValueError, 'regular'):
            self.load()
        self.path.unlink()
        with socket.socket(socket.AF_UNIX) as endpoint:
            endpoint.bind(str(self.path))
            with self.assertRaisesRegex(ValueError, 'regular'):
                self.load()
        self.path.unlink()
        self.path.mkdir()
        with self.assertRaisesRegex(ValueError, 'regular'):
            self.load()
        self.path.rmdir()
        with self.assertRaisesRegex(ValueError, 'readable'):
            self.load()
        raw = json.dumps(self.valid).encode()
        self.path.write_bytes(raw + b' ' * (worker_config.MAX_CONFIG_BYTES - len(raw)))
        self.assertEqual(self.load(), self.valid)
        with self.path.open('ab') as source:
            source.write(b' ')
        with self.assertRaisesRegex(ValueError, '64 KiB'):
            self.load()


if __name__ == "__main__":
    unittest.main()
