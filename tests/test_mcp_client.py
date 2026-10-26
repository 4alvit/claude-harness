"""Bounded diagnostic transport fixtures; no installed services or providers."""
import io
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import mcp_client


class DiagnosticClientTests(unittest.TestCase):
    def test_explicit_environment_overrides_only_child_and_default_inherits(self):
        source = ("import json,os,sys; request=json.loads(sys.stdin.readline()); "
                  "print(json.dumps({'id':request['id'],'result':{'marker':os.environ['MCP_ENV_FIXTURE']}}),flush=True)")
        with mock.patch.dict(os.environ, {'MCP_ENV_FIXTURE': 'parent'}):
            for environment, expected in ((None, 'parent'), (dict(os.environ, MCP_ENV_FIXTURE='selected'), 'selected')):
                with self.subTest(expected=expected), mcp_client.MCPClient(
                        [sys.executable, '-u', '-c', source], timeout=2, env=environment) as client:
                    self.assertEqual(client.request('test')['marker'], expected)
                self.assertEqual(os.environ['MCP_ENV_FIXTURE'], 'parent')

    def client(self, code, timeout=2):
        client = mcp_client.MCPClient([sys.executable, "-u", "-c", code], timeout=timeout)
        self.addCleanup(client.close)
        return client

    def pipe_client(self, timeout=.05):
        # Both unused peer ends stay open, so neither EOF nor EPIPE can disguise
        # a stalled send. There is no process or orphan descendant in this test.
        input_read, input_write = os.pipe()
        output_read, output_write = os.pipe()
        peers = [input_read, output_write]

        def close_peers():
            while peers:
                os.close(peers.pop())

        # A text wrapper also reproduces the previous blocking writer. The new
        # client uses only its descriptor; no test text is buffered here.
        process = mock.Mock(stdin=os.fdopen(input_write, "w", buffering=1),
                            stdout=os.fdopen(output_read, "rb", buffering=0))
        process.wait.return_value = 0
        with mock.patch.object(mcp_client.subprocess, "Popen", return_value=process):
            client = mcp_client.MCPClient(["synthetic-pipes"], timeout=timeout)
        self.addCleanup(client.close)
        self.addCleanup(close_peers)
        return client, close_peers

    def assert_send_times_out(self, action, close_peers):
        outcomes = []

        def send():
            try:
                action()
            except Exception as error:
                outcomes.append(error)

        writer = threading.Thread(target=send, daemon=True)
        try:
            writer.start()
            writer.join(1)
            self.assertFalse(writer.is_alive(), "request timeout did not include blocked stdin")
            self.assertEqual(len(outcomes), 1)
            self.assertIsInstance(outcomes[0], TimeoutError)
            return outcomes[0]
        finally:
            close_peers()
            writer.join(2)

    def test_silent_server_reports_timeout_and_is_reaped(self):
        client = self.client("import sys; sys.stdin.read()", timeout=.05)
        with self.assertRaisesRegex(TimeoutError, "tools/list"):
            client.request("tools/list")
        client.close()
        self.assertIsNotNone(client.process.poll())

    def test_nonobject_response_is_a_protocol_error(self):
        client = self.client("import sys; sys.stdin.readline(); print('[]'); sys.stdin.read()")
        with self.assertRaisesRegex(RuntimeError, "object"):
            client.request("tools/list")

    def test_response_before_eof_is_delivered(self):
        client = self.client("import sys; sys.stdin.readline(); print('{\"id\":1,\"result\":{\"ok\":true}}')")
        send = client._send

        def send_and_wait_for_eof(*args, **kwargs):
            send(*args, **kwargs)
            self.assertTrue(client.reader_done.wait(2))

        # A queued complete response must remain readable after the reader sees EOF.
        with mock.patch.object(client, "_send", side_effect=send_and_wait_for_eof):
            self.assertEqual(client.request("probe"), {"ok": True})

    def test_partial_writes_deliver_a_complete_utf8_request(self):
        client = self.client("import json,sys; q=json.loads(sys.stdin.readline()); "
                             "print(json.dumps({'id':q['id'],'result':{'size':len(q['params']['text'])}}))")
        self.assertEqual(client.request("probe", {"text": "текст" * 16000}), {"size": 80000})

    def test_stalled_input_times_out_and_closes_the_incomplete_frame(self):
        client, close_peers = self.pipe_client()
        self.assert_send_times_out(lambda: client.request("probe", {"payload": "x" * (256 * 1024)}), close_peers)
        self.assertTrue(client.process.stdin.closed)
        with self.assertRaisesRegex(RuntimeError, "input is closed"):
            client.request("another-frame")

    def test_response_wait_uses_the_deadline_from_before_sending(self):
        client, _ = self.pipe_client()
        clock = [0.0]

        def slow_send(*args, **kwargs):
            clock[0] = 1.0

        with mock.patch.object(client, "_send", side_effect=slow_send), \
             mock.patch.object(mcp_client.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(client.messages, "get", side_effect=AssertionError("Deadline was restarted")):
            with self.assertRaisesRegex(TimeoutError, "probe"):
                client.request("probe")

    def test_initialized_notification_has_a_bounded_send(self):
        client, close_peers = self.pipe_client()
        descriptor = client.process.stdin.fileno()
        os.set_blocking(descriptor, False)
        with self.assertRaises(BlockingIOError):
            while True:
                os.write(descriptor, b"x" * 65536)
        os.set_blocking(descriptor, True)
        with mock.patch.object(client, "request", return_value={"ready": True}):
            error = self.assert_send_times_out(client.initialize, close_peers)
            self.assertIn("notifications/initialized", str(error))

    def test_observed_protocol_error_overrides_a_queued_response(self):
        client = self.client("import sys; sys.stdin.readline(); "
                             "sys.stdout.write('{\"id\":1,\"result\":{\"ok\":true}}\\n[]\\n'); "
                             "sys.stdout.flush(); sys.stdin.read()")
        send = client._send

        def send_and_wait_for_error(*args, **kwargs):
            send(*args, **kwargs)
            self.assertTrue(client.reader_done.wait(2))
            self.assertEqual(client.messages.qsize(), 1)

        with mock.patch.object(client, "_send", side_effect=send_and_wait_for_error):
            with self.assertRaisesRegex(RuntimeError, "object"):
                client.request("probe")

    def test_protocol_error_observed_during_get_overrides_that_response(self):
        client, _ = self.pipe_client()

        def receive(*args, **kwargs):
            client._reader_error = "synthetic protocol failure"
            return {"id": 1, "result": {"ok": True}}

        with mock.patch.object(client, "_send"), mock.patch.object(client.messages, "get", side_effect=receive):
            with self.assertRaisesRegex(RuntimeError, "synthetic protocol failure"):
                client.request("probe")

    def test_json_recursion_limit_is_a_bounded_protocol_failure(self):
        with mock.patch.object(mcp_client.json, "loads", side_effect=RecursionError()), \
             mock.patch.object(threading, "excepthook") as unhandled:
            client = self.client("import sys; sys.stdin.readline(); print('{}'); sys.stdin.read()")
            with self.assertRaisesRegex(RuntimeError, "Invalid MCP server output"):
                client.request("probe")
            client.close()
            unhandled.assert_not_called()

    def test_oversized_line_without_newline_is_rejected(self):
        with mock.patch.object(mcp_client, "MAX_MESSAGE_BYTES", 1024, create=True):
            client = self.client("import sys; sys.stdin.readline(); sys.stdout.write('x'*2048); sys.stdout.flush(); sys.stdin.read()")
            with self.assertRaisesRegex(RuntimeError, "limit"):
                client.request("tools/list")

    def test_notification_flood_is_rejected_without_unbounded_queue(self):
        with mock.patch.object(mcp_client, "MAX_PENDING_MESSAGES", 4, create=True):
            client = self.client("import sys; print('{\"method\":\"notice\"}\\n'*20, end=''); sys.stdin.read()")
            # No consumer: the reader must stop rather than keep allocating.
            self.assertTrue(client.reader_done.wait(2))
            self.assertLessEqual(client.messages.qsize(), 4)
            with self.assertRaisesRegex(RuntimeError, "limit"):
                client.request("tools/list")

    def test_close_ignores_broken_input_and_reaps_direct_child(self):
        client = self.client("import sys; sys.stdin.read()")
        original = client.process.stdin
        original.close()
        client.process.stdin = mock.Mock()
        client.process.stdin.close.side_effect = BrokenPipeError()
        client.close()
        self.assertIsNotNone(client.process.poll())
        client.close()

    def test_close_does_not_wait_for_an_inherited_stdout_writer(self):
        # The server has exited, but another owner still holds its stdout pipe.
        # Use a real pipe without creating an orphan descendant process.
        read_fd, write_fd = os.pipe()
        stream = os.fdopen(read_fd, "r")
        process = mock.Mock(stdin=io.StringIO(), stdout=stream)
        process.wait.return_value = 0
        with mock.patch.object(mcp_client.subprocess, "Popen", return_value=process):
            client = mcp_client.MCPClient(["synthetic-server"])
        closer = threading.Thread(target=client.close, daemon=True)
        try:
            closer.start()
            closer.join(1)
            self.assertFalse(closer.is_alive(), "close waited for an unrelated stdout writer")
        finally:
            os.close(write_fd)
            closer.join(2)
            stream.close()


if __name__ == "__main__":
    unittest.main()
