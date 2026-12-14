"""Exercise the REA stdio boundary with owned, local fake server processes."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reverse"))
import rea_transport


PRELUDE = """
import json, os, signal, subprocess, sys, time

def send(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)

def read():
    return json.loads(sys.stdin.readline())

request = read()
"""


class ReaTransportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.log_number = 0

    def server(self, body, *, timeout=2):
        self.log_number += 1
        transport = rea_transport.ReaTransport(
            [sys.executable, "-u", "-c", PRELUDE + textwrap.dedent(body)],
            cwd=self.directory,
            env={"PATH": os.defpath, "HOME": str(self.directory)},
            stderr_path=self.directory / f"stderr-{self.log_number}.log",
            timeout=timeout,
        )
        self.addCleanup(transport.close)
        return transport

    def assert_closed(self, transport):
        self.assertTrue(transport.closed)
        self.assertIsNotNone(transport.process.returncode)
        self.assertTrue(transport.process.stdin.closed)
        self.assertTrue(transport.process.stdout.closed)
        self.assertTrue(transport.process.stderr.closed)
        self.assertTrue(transport.stderr.closed)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            transport.request("tools/list")

    def test_round_trip_and_split_utf8_response_preserve_content(self):
        transport = self.server("""
            response = json.dumps({"jsonrpc": "2.0", "id": request["id"],
                                   "result": {"label": "Grüße — анализ", "params": request["params"]}},
                                  ensure_ascii=False).encode() + b"\\n"
            for offset in range(0, len(response), 3):
                os.write(sys.stdout.fileno(), response[offset:offset + 3])
            sys.stdin.read()
        """)
        self.assertEqual(transport.request("tools/call", {"name": "example", "arguments": {"path": "a b"}}),
                         {"label": "Grüße — анализ", "params": {"name": "example", "arguments": {"path": "a b"}}})
        transport.close()
        self.assert_closed(transport)

    def test_progress_notifications_and_unadvertised_client_requests(self):
        transport = self.server("""
            send({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}})
            send({"jsonrpc": "2.0", "id": "server-request", "method": "sampling/createMessage", "params": {}})
            rejection = read()
            assert rejection["id"] == "server-request"
            assert rejection["error"]["code"] == -32601
            send({"jsonrpc": "2.0", "id": request["id"], "result": {"ok": True}})
            sys.stdin.read()
        """)
        self.assertEqual(transport.request("tools/list"), {"ok": True})

    def test_initialize_notifies_server_before_next_request(self):
        transport = self.server("""
            assert request["method"] == "initialize"
            assert request["params"]["capabilities"] == {}
            send({"jsonrpc": "2.0", "id": request["id"], "result": {"protocolVersion": "2024-11-05"}})
            notification = read()
            assert notification == {"jsonrpc": "2.0", "method": "notifications/initialized"}
            followup = read()
            send({"jsonrpc": "2.0", "id": followup["id"], "result": {"tools": []}})
            sys.stdin.read()
        """)
        self.assertEqual(transport.initialize(), {"protocolVersion": "2024-11-05"})
        self.assertEqual(transport.request("tools/list"), {"tools": []})

    def test_initialize_write_failure_closes_session(self):
        transport = self.server("""
            send({"jsonrpc": "2.0", "id": request["id"], "result": {"protocolVersion": "2024-11-05"}})
            sys.stdin.read()
        """)
        original = transport._write
        def fail_notification(message, deadline):
            if message.get("method") == "notifications/initialized":
                raise BrokenPipeError("upstream ended after initialization")
            return original(message, deadline)
        with mock.patch.object(transport, "_write", side_effect=fail_notification):
            with self.assertRaises(BrokenPipeError):
                transport.initialize()
        self.assert_closed(transport)

    def test_timeout_terminates_process_and_prevents_replay(self):
        transport = self.server("""
            time.sleep(60)
        """, timeout=.15)
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            transport.request("tools/call", {"name": "mutating-operation"})
        self.assertLess(time.monotonic() - started, 5)
        self.assert_closed(transport)

    def test_cancellation_terminates_process_and_prevents_replay(self):
        transport = self.server("""
            time.sleep(60)
        """)
        with mock.patch.object(transport, "_pump", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                transport.request("tools/call")
        self.assert_closed(transport)

    def test_malformed_or_mismatched_responses_close_session(self):
        responses = [
            "not JSON", "[]", '{"jsonrpc":"1.0","id":1,"result":{}}',
            '{"jsonrpc":"2.0","id":99,"result":{}}',
            '{"jsonrpc":"2.0","id":1}',
            '{"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"bad input"}}',
        ]
        for response in responses:
            with self.subTest(response=response):
                transport = self.server(f"print({response!r}, flush=True)\nsys.stdin.read()\n")
                with self.assertRaises((ValueError, RuntimeError)):
                    transport.request("tools/list")
                self.assert_closed(transport)

    def test_boolean_response_id_is_not_numeric_request_identity(self):
        transport = self.server("""
            send({"jsonrpc": "2.0", "id": True, "result": {}})
            sys.stdin.read()
        """)
        with self.assertRaises(ValueError):
            transport.request("tools/list")
        self.assert_closed(transport)

    def test_nonfinite_and_duplicate_key_json_are_rejected(self):
        responses = [
            '{"jsonrpc":"2.0","id":1,"result":{"value":NaN}}',
            '{"jsonrpc":"2.0","id":1,"result":{"value":1e999}}',
            '{"jsonrpc":"2.0","id":99,"id":1,"result":{}}',
        ]
        for response in responses:
            with self.subTest(response=response):
                transport = self.server(f"print({response!r}, flush=True)\nsys.stdin.read()\n")
                with self.assertRaises(ValueError):
                    transport.request("tools/list")
                self.assert_closed(transport)

    def test_invalid_utf8_frame_closes_session(self):
        transport = self.server("""
            os.write(sys.stdout.fileno(), bytes([255, 10]))
            sys.stdin.read()
        """)
        with self.assertRaises(UnicodeDecodeError):
            transport.request("tools/list")
        self.assert_closed(transport)

    def test_truncated_frame_and_peer_eof_fail_without_hanging(self):
        transport = self.server("""
            os.write(sys.stdout.fileno(), b'{"jsonrpc":"2.0","id":1,"result":')
        """)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            transport.request("tools/list")
        self.assert_closed(transport)

    def test_oversize_request_is_never_dispatched(self):
        transport = self.server("""
            open("dispatched", "w").write(request["method"])
            sys.stdin.read()
        """)
        with mock.patch.object(rea_transport, "MAX_FRAME", 256):
            with self.assertRaisesRegex(ValueError, "request.*frame"):
                transport.request("tools/call", {"content": "x" * 1024})
        self.assertFalse((self.directory / "dispatched").exists())
        self.assert_closed(transport)

    def test_oversize_unterminated_response_closes_session(self):
        transport = self.server("""
            os.write(sys.stdout.fileno(), b'x' * 8192)
            sys.stdin.read()
        """)
        with mock.patch.object(rea_transport, "MAX_FRAME", 4096):
            with self.assertRaisesRegex(ValueError, "output.*frame"):
                transport.request("tools/list")
        self.assert_closed(transport)

    def test_stderr_flood_is_drained_and_retention_is_bounded(self):
        transport = self.server("""
            chunk = b'e' * 4096
            for _ in range(100):
                os.write(sys.stderr.fileno(), chunk)
            send({"jsonrpc": "2.0", "id": request["id"], "result": {"ok": True}})
            sys.stdin.read()
        """)
        with mock.patch.object(rea_transport, "MAX_STDERR", 2048):
            self.assertEqual(transport.request("tools/list"), {"ok": True})
        self.assertTrue(transport.stderr_truncated)
        self.assertEqual(transport.stderr_bytes, 2048)
        self.assertEqual(Path(transport.stderr.name).read_bytes(), b"e" * 2048)

    def test_notification_flood_closes_session(self):
        transport = self.server("""
            for _ in range(4097):
                send({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
            sys.stdin.read()
        """, timeout=5)
        with self.assertRaisesRegex(ValueError, "notification limit"):
            transport.request("tools/list")
        self.assert_closed(transport)

    def test_close_reaps_leader_and_kills_owned_descendants(self):
        transport = self.server("""
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            send({"jsonrpc": "2.0", "id": request["id"], "result": {"child_pid": child.pid}})
            sys.stdin.read()
        """)
        child_pid = transport.request("tools/list")["child_pid"]
        os.kill(child_pid, 0)
        transport.close()
        self.assert_closed(transport)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            result = subprocess.run(["ps", "-p", str(child_pid), "-o", "stat="],
                                    capture_output=True, text=True, check=False)
            if not result.stdout.strip() or result.stdout.strip().startswith("Z"):
                break
            time.sleep(.02)
        else:
            self.fail(f"Owned descendant {child_pid} remained live after close")
        transport.close()  # Idempotent; no reused PID signaling.

    def test_spawn_failure_closes_diagnostic_and_selector(self):
        log = self.directory / "failed-spawn.log"
        selector = rea_transport.selectors.DefaultSelector()
        with mock.patch.object(rea_transport.selectors, "DefaultSelector", return_value=selector):
            with self.assertRaises(FileNotFoundError):
                rea_transport.ReaTransport([str(self.directory / "missing")], cwd=self.directory,
                                           env={}, stderr_path=log)
        self.assertFalse(selector.get_map())
        self.assertTrue(log.exists())


@unittest.skipUnless(os.environ.get("HARNESS_TEST_REA") == "1", "optional installed REA protocol fixture")
class InstalledReaTransportTests(unittest.TestCase):
    def test_real_catalog_matches_pinned_contract_without_opening_target(self):
        import reverse_mcp
        pin = json.loads((ROOT / "reverse/extended-contract.json").read_text())
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            client = rea_transport.ReaTransport(
                [*reverse_mcp.runtime(), "mcp"], cwd=directory,
                env={"PATH": os.environ.get("PATH", os.defpath), "HOME": temporary,
                     "TMPDIR": temporary, "REA_LOG_LEVEL": "silent"},
                stderr_path=directory / "stderr.log", timeout=30)
            try:
                initialized = client.initialize()
                self.assertEqual(initialized["serverInfo"], {"name": "rea", "version": pin["version"]})
                catalog = client.request("tools/list")
                canonical = json.dumps(catalog, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":"), allow_nan=False).encode()
                self.assertEqual(hashlib.sha256(canonical).hexdigest(), pin["catalog_sha256"])
                self.assertEqual(sorted(tool["name"] for tool in catalog["tools"]), sorted(pin["tool_names"]))
                self.assert_capture_timestamp_contract(catalog, directory)
                status = client.request("tools/call", {"name": "binary_session", "arguments": {}})
                parsed = status.get("structuredContent") or json.loads(status["content"][0]["text"])
                self.assertFalse(parsed["result"]["open"])
                self.assertIsNone(parsed["result"]["analysis_provider_binding"])
                self.assertEqual(parsed["result"]["server_identity"]["skill"]["expected_version"],
                                 str(pin["skill_version"]))
            finally:
                client.close()
            self.assertTrue(client.closed)
            self.assertIsNotNone(client.process.returncode)

    def assert_capture_timestamp_contract(self, catalog, directory):
        """Check compact catalog shape and the pinned package's Zod timestamps."""
        import reverse_mcp
        schema = next(tool["inputSchema"] for tool in catalog["tools"]
                      if tool["name"] == "compare_web_captures")
        self.assertEqual(schema["type"], "object")
        self.assertEqual(set(schema["properties"]), {
            "before", "after", "before_scenario", "after_scenario", "normalization"})
        script = """
            import path from 'node:path';
            import { createRequire } from 'node:module';
            import { pathToFileURL } from 'node:url';
            const runtime = createRequire(process.argv[1]);
            const packageRoot = path.dirname(runtime.resolve('rea-agents/package.json'));
            const contracts = await import(pathToFileURL(path.join(packageRoot,
                'dist/domain/browserObservationSchemas.js')).href);
            const inspection = contracts.webPageInspectionSchema.shape;
            const fields = [
                ['capture_window.started_at', inspection.capture_window.shape.started_at],
                ['capture_window.ended_at', inspection.capture_window.shape.ended_at],
                ['console.coverage_started_at', inspection.console.shape.coverage_started_at],
                ['network.coverage_started_at', inspection.network.shape.coverage_started_at]
            ];
            const values = ['2026-10-25T12:30:00Z', '2026-10-25T12:30:00.123Z',
                            '2026-10-25T12:30Z', '2026-10-25T12:30:00'];
            const records = fields.flatMap(([name, schema]) => ['before', 'after'].map(side => ({
                name: `${side}.${name}`, valid: values.map(value => schema.safeParse(value).success)
            })));
            console.log(JSON.stringify(records));
        """
        result = subprocess.run(
            [reverse_mcp.runtime()[0], "--input-type=module", "-e", script,
             str(ROOT / "reverse/package.json")],
            text=True, capture_output=True, timeout=10,
            cwd=directory, env={"PATH": os.defpath, "HOME": str(directory)})
        self.assertEqual(result.returncode, 0, result.stderr)
        records = json.loads(result.stdout)
        self.assertEqual(len(records), 8)
        for record in records:
            with self.subTest(timestamp_field=record["name"]):
                self.assertEqual(record["valid"], [True, True, True, False])


if __name__ == "__main__":
    unittest.main()
