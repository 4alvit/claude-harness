"""Offline protocol, bounded catalog and client configuration contracts."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import textwrap
import time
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
            ("harness_submit", {"idempotency_key": "stage", "task": "Inspect", "workdir": str(ROOT),
                                "acceptance_criteria": "Verify", "handoff_from": {"path": "/private"}}),
            ("harness_submit", {"idempotency_key": "stage", "task": "Inspect", "workdir": str(ROOT),
                                "acceptance_criteria": "Verify", "continue_browser_from": "x" * 81}),
            ("unknown", {}),
        ]:
            result = self.request("tools/call", {"name": name, "arguments": arguments})
            self.assertTrue(result["result"]["isError"])
            self.assertNotIn("secret-canary", json.dumps(result))
        self.assertEqual(self.store.mock_calls, [])

    def test_submit_wait_result_cancel_forward_exact_validated_fields(self):
        self.request("initialize")
        arguments = {"idempotency_key": "task1", "task": "Read README", "workdir": str(ROOT),
                     "acceptance_criteria": "Cite README", "handoff_from": "job-" + "a" * 32,
                     "continue_browser_from": "job-" + "b" * 32, "candidate_id": "candidate-" + "c" * 64}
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


    def test_stdio_wait_saturation_preserves_bounded_control_capacity(self):
        sys.path.insert(0, str(ROOT / "bin"))
        from mcp_client import MCPClient

        # Use the production stdio loop in a child process. Files are barriers
        # for deterministic admission checks; no job or provider is launched.
        fixture = textwrap.dedent("""
            from pathlib import Path
            import sys
            import threading
            import time
            import types

            class Store:
                def __init__(self, state_dir, **kwargs):
                    self.state = state_dir
                    self.state.mkdir()

                def hold(self, name, release, timeout):
                    marker = self.state / name
                    marker.touch()
                    deadline = time.monotonic() + timeout
                    try:
                        while not (self.state / release).exists() and time.monotonic() < deadline:
                            time.sleep(.01)
                    finally:
                        marker.unlink()

                def wait(self, job_id, timeout=20, **kwargs):
                    self.hold(job_id, 'release-waits', timeout)
                    return {'job_id': job_id}

                def result(self, job_id):
                    if job_id.startswith('hold-control-'):
                        self.hold(job_id, 'release-controls', 20)
                    return {
                        'job_id': job_id,
                        'active_waits': len(list(self.state.glob('wait-*'))),
                        'request_threads': sum(t.name.startswith('mcp-') for t in threading.enumerate()),
                    }

                def cancel(self, job_id):
                    (self.state / 'cancel-requested').touch()
                    return {'job_id': job_id, 'cancel_requested': True}

                def tick(self):
                    (self.state / 'maintenance').touch()

            sys.modules['coordinator_jobs'] = types.SimpleNamespace(Store=Store)
            sys.path.insert(0, sys.argv.pop(1))
            import coordinator_mcp
            coordinator_mcp.main()
        """)
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state"
            command = [sys.executable, "-c", fixture, str(ROOT / "lib"),
                       "--allow-root", str(ROOT), "--state-dir", str(state)]
            with MCPClient(command, timeout=5) as client:
                client.initialize()

                def send(identity, method="tools/call", **params):
                    client.process.stdin.write(json.dumps({
                        "jsonrpc": "2.0", "id": identity, "method": method, "params": params,
                    }) + "\n")
                    client.process.stdin.flush()

                def receive(identities):
                    pending = set(identities)
                    responses = {}
                    deadline = time.monotonic() + 2
                    while pending:
                        try:
                            response = client.messages.get(timeout=max(.01, deadline - time.monotonic()))
                        except queue.Empty:
                            self.fail(f"No timely stdio responses for {pending}")
                        identity = response.get("id")
                        self.assertIn(identity, pending, response)
                        responses[identity] = response
                        pending.remove(identity)
                    return responses

                def markers_ready(names):
                    deadline = time.monotonic() + 3
                    while not all((state / name).exists() for name in names):
                        self.assertLess(time.monotonic(), deadline, f"Fixture never reached barriers: {names}")
                        time.sleep(.01)

                def value(response):
                    self.assertNotIn("error", response)
                    self.assertFalse(response["result"]["isError"], response)
                    return json.loads(response["result"]["content"][0]["text"])

                wait_ids = [f"wait-{index}" for index in range(4)]
                for identity in wait_ids:
                    send(identity, name="harness_wait", arguments={"job_id": identity, "timeout": 20})
                markers_ready(wait_ids)

                send("excess-wait", name="harness_wait", arguments={"job_id": "overflow"})
                send(101, name="harness_result", arguments={"job_id": "wait-0"})
                send("cancel", name="harness_cancel", arguments={"job_id": "wait-0"})
                send("ping", method="ping")
                responses = receive(["excess-wait", 101, "cancel", "ping"])
                self.assertEqual(value(responses[101])["active_waits"], 4)
                self.assertTrue(value(responses["cancel"])["cancel_requested"])
                self.assertEqual(responses["excess-wait"]["error"]["code"], -32000)
                self.assertIn("4 wait", responses["excess-wait"]["error"]["message"])
                self.assertEqual(responses["ping"]["result"], {})
                self.assertTrue((state / "cancel-requested").exists())
                self.assertFalse((state / "overflow").exists())

                control_ids = ["hold-control-0", "hold-control-1"]
                for identity in control_ids:
                    send(identity, name="harness_result", arguments={"job_id": identity})
                markers_ready(control_ids)
                send("excess-control", name="harness_result", arguments={"job_id": "overflow"})
                send("excess-wait-again", name="harness_wait", arguments={"job_id": "overflow"})
                send("list", method="tools/list")
                send("bad-params", arguments={}, name="harness_wait")
                # Envelope errors must remain protocol errors during saturation;
                # invalid IDs must not be copied into an overload response.
                client.process.stdin.write('{"jsonrpc":"2.0","id":true,"method":"tools/call"}\n')
                client.process.stdin.write('{"jsonrpc":"2.0","id":"bad-envelope","method":"tools/call","params":[]}\n')
                client.process.stdin.write('{"jsonrpc":"2.0","method":"tools/call","params":{"name":"harness_wait"}}\n')
                client.process.stdin.flush()
                responses = receive(["excess-control", "excess-wait-again", "list", "bad-params", None, "bad-envelope"])
                self.assertEqual(responses["excess-control"]["error"]["code"], -32000)
                self.assertIn("2 control", responses["excess-control"]["error"]["message"])
                self.assertEqual(responses["excess-wait-again"]["error"]["code"], -32000)
                self.assertEqual(responses["bad-params"]["error"]["code"], -32000)
                self.assertEqual(len(responses["list"]["result"]["tools"]), 5)
                self.assertEqual(responses[None]["error"]["code"], -32600)
                self.assertEqual(responses["bad-envelope"]["error"]["code"], -32602)
                markers_ready(["maintenance"])

                (state / "release-controls").touch()
                for response in receive(control_ids).values():
                    self.assertEqual(value(response)["active_waits"], 4)
                send("reused-control", name="harness_result", arguments={"job_id": "wait-0"})
                result = value(receive(["reused-control"])["reused-control"])
                self.assertEqual(result["active_waits"], 4)
                self.assertLessEqual(result["request_threads"], 6)
                (state / "release-waits").touch()
                for identity, response in receive(wait_ids).items():
                    self.assertEqual(value(response)["job_id"], identity)
                send("reused-wait", name="harness_wait", arguments={"job_id": "reused", "timeout": 0})
                self.assertEqual(value(receive(["reused-wait"])["reused-wait"])["job_id"], "reused")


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
