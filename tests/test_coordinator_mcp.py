"""Offline protocol, bounded catalog and client configuration contracts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import coordinator_mcp as mcp


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.capabilities.return_value = {"ok": True}
        self.server = mcp.Server(self.store)

    def request(self, method, params=None, identity=1):
        return self.server.handle({"jsonrpc": "2.0", "id": identity, "method": method, "params": params or {}})

    def test_negotiated_handshake_compact_catalog_and_discovery(self):
        self.assertEqual(self.request("tools/list")["error"]["code"], -32002)
        for protocol in mcp.PROTOCOLS:
            self.assertEqual(self.request("initialize", {"protocolVersion": protocol})["result"]["protocolVersion"], protocol)
        tools = self.request("tools/list")["result"]["tools"]
        self.assertEqual(len(tools), 5)
        self.assertLess(len(json.dumps(tools).encode()), 5000)
        self.assertTrue(all(not entry["inputSchema"]["additionalProperties"] for entry in tools))
        result = self.request("tools/call", {"name": "harness_capabilities"})
        value = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(value["ok"])
        self.assertEqual(value["max_wait_seconds"], 20)

    def test_unknown_and_oversized_inputs_do_not_dispatch(self):
        self.request("initialize")
        for name, arguments in [
            ("harness_submit", {"executable": "secret-canary"}),
            ("harness_cancel", {"job_id": "x", "force": True}),
            ("harness_wait", {"job_id": "x", "timeout": 21}),
            ("harness_wait", {"job_id": "x", "cursor": True}),
            ("harness_submit", {"task": "x" * 32769}),
            ("unknown", {}),
        ]:
            result = self.request("tools/call", {"name": name, "arguments": arguments})
            self.assertTrue(result["result"]["isError"])
            self.assertNotIn("secret-canary", json.dumps(result))
        self.assertEqual(self.store.mock_calls, [])

    def test_submit_wait_result_cancel_forward_exact_validated_fields(self):
        self.request("initialize")
        arguments = {"idempotency_key": "task1", "task": "Read README", "workdir": str(ROOT), "acceptance_criteria": "Cite README"}
        self.store.submit.return_value = {"job_id": "j1", "state": "queued"}
        self.assertFalse(self.request("tools/call", {"name": "harness_submit", "arguments": arguments})["result"]["isError"])
        self.store.submit.assert_called_once_with(**arguments)
        for name in ("wait", "result", "cancel"):
            getattr(self.store, name).return_value = {"job_id": "j1"}
            self.request("tools/call", {"name": "harness_" + name, "arguments": {"job_id": "j1"}})
            getattr(self.store, name).assert_called_once_with(job_id="j1")

    def test_notifications_bad_rpc_and_strict_json(self):
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        for value in ([], {"method": "ping"}, {"jsonrpc": "2.0", "id": True, "method": "ping"}):
            self.assertIn("error", self.server.handle(value))
        for line in ('{"id":1,"id":2}', '{"value":NaN}', '{"value":Infinity}'):
            with self.assertRaises(ValueError):
                mcp.parse_json(line)
        with self.assertRaises(ValueError):
            mcp.bounded_json({"log": "x" * mcp.MAX_RESPONSE})
        self.assertIn("error", self.request("ping", identity="x" * 129))
        self.assertIn("error", self.request("ping", identity=2 ** 53))
        envelope = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": '\\"' * 30000}]}}
        encoded = mcp.encode_response(envelope)
        self.assertLess(len(encoded.encode()), mcp.MAX_RESPONSE)
        self.assertIn("error", json.loads(encoded))
        self.assertEqual(json.loads(encoded)["id"], 1)

    def test_worker_cannot_start_coordinator(self):
        environment = dict(os.environ, HARNESS_RUN_DIR="/private/run")
        result = subprocess.run([sys.executable, str(ROOT / "bin/harness-mcp"), "--allow-root", str(ROOT), "--check"],
                                capture_output=True, text=True, env=environment, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Delegated workers cannot", result.stderr)

    def test_real_stdio_process_discovers_without_starting_a_worker(self):
        sys.path.insert(0, str(ROOT / "bin"))
        from mcp_client import MCPClient
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state"
            with MCPClient([sys.executable, str(ROOT / "bin/harness-mcp"), "--allow-root", str(ROOT),
                            "--state-dir", str(state)], timeout=5) as client:
                self.assertEqual(client.initialize()["serverInfo"]["name"], "fcc-harness")
                self.assertEqual(len(client.request("tools/list")["tools"]), 5)
                for arguments in ({}, {"topic": "profile", "profile": "workspace"},
                                  {"topic": "jobs"}, {"topic": "memory", "repo": str(ROOT)}):
                    result = client.request("tools/call", {"name": "harness_capabilities", "arguments": arguments})
                    self.assertFalse(result["isError"], result)
                rejected = client.request("tools/call", {"name": "harness_capabilities", "arguments": {"topic": "memory", "repo": "/"}})
                self.assertTrue(rejected["isError"])
            self.assertFalse((state / "jobs").exists())


class ClientConfigTests(unittest.TestCase):
    def generate(self, client, *extra):
        return subprocess.run([sys.executable, str(ROOT / "bin/coordinator-config"), "--client", client,
                               "--allow-root", str(ROOT), *extra], capture_output=True, text=True, timeout=5)

    def test_four_client_formats_share_identical_executable_and_state(self):
        configurations = {}
        for client in ("claude", "agy", "opencode"):
            result = self.generate(client)
            self.assertEqual(result.returncode, 0, result.stderr)
            configurations[client] = json.loads(result.stdout)
        base = configurations["claude"]["mcpServers"]["fcc-harness"]
        self.assertEqual(configurations["agy"], configurations["claude"])
        self.assertEqual(configurations["opencode"]["mcp"]["fcc-harness"]["command"], [base["command"], *base["args"]])
        import tomllib
        codex = tomllib.loads(self.generate("codex").stdout)["mcp_servers"]["fcc-harness"]
        self.assertEqual(codex["command"], base["command"])
        self.assertEqual(codex["args"], base["args"])

    def test_output_creation_never_overwrites_user_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            self.assertEqual(self.generate("claude", "--output", str(path)).returncode, 0)
            original = path.read_bytes()
            self.assertNotEqual(self.generate("opencode", "--output", str(path)).returncode, 0)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
