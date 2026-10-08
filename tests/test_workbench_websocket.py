"""Real loopback WebSocket/PTY tests, using only private local tmux sessions."""

import asyncio
import contextlib
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from aiohttp import CookieJar, WSServerHandshakeError, WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench.server import Workbench


class NoJobs:
    async def start(self):
        pass

    async def stop(self):
        pass

    def list(self):
        return []

    def summaries(self):
        return []

    def provider_states(self):
        return {}


@unittest.skipUnless(shutil.which("tmux"), "optional WebSocket/PTY integration requires tmux")
class WorkbenchWebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wb-ws-", dir="/tmp")
        self.root = Path(self.temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.config = {
            "version": 1,
            "projects": {"fixture": {"name": "Fixture", "path": str(self.project)}},
            "commands": {"shell": {"name": "Shell", "argv": ["/bin/bash"]}},
            "providers": {},
        }
        self.clients = []
        self.owner, self.client = await self.start_server()

    async def start_server(self):
        owner = Workbench(self.root / "state", self.config, 18787, jobs=NoJobs())
        server = TestServer(owner.application())
        await server.start_server(shutdown_timeout=2)
        client = TestClient(server, cookie_jar=CookieJar(unsafe=True))
        await client.start_server()
        owner.port = client.port
        self.clients.append(client)
        return owner, client

    async def asyncTearDown(self):
        for client in reversed(self.clients):
            await client.close()
        # Only this test's private server is stopped. No default tmux socket is used.
        await asyncio.to_thread(
            subprocess.run,
            [shutil.which("tmux"), "-S", str(self.owner.terminals.socket_path), "kill-server"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.temporary.cleanup()

    async def login(self, owner=None, client=None):
        owner, client = owner or self.owner, client or self.client
        response = await client.post("/api/login", json={"token": owner.token})
        self.assertEqual(response.status, 200, await response.text())
        response = await client.get("/api/state")
        self.assertEqual(response.status, 200, await response.text())
        return (await response.json())["csrf_token"]

    async def create_terminal(self, csrf):
        response = await self.client.post(
            "/api/terminals", json={"project_id": "fixture", "command_id": "shell"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status, 201, await response.text())
        return await response.json()

    async def connect(self, terminal, csrf, client=None):
        client = client or self.client
        return await client.ws_connect(
            f"/api/terminals/{terminal['id']}/ws?csrf={csrf}",
            headers={"Origin": f"http://127.0.0.1:{client.port}"},
        )

    async def receive_until(self, websocket, marker, timeout=8):
        data = bytearray()

        async def receive():
            while marker not in data:
                message = await websocket.receive()
                if message.type == WSMsgType.BINARY:
                    data.extend(message.data)
                else:
                    self.fail(f"WebSocket closed before marker {marker!r}: {message!r}; output {data[-1000:]!r}")
            return bytes(data)

        return await asyncio.wait_for(receive(), timeout)

    async def wait_for_clients(self, expected):
        async def wait():
            while len(self.owner.websockets) != expected:
                await asyncio.sleep(.01)
        await asyncio.wait_for(wait(), 5)

    async def test_real_shell_disconnect_and_http_restart_preserve_process_and_state(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        marker = secrets.token_hex(8)
        websocket = await self.connect(terminal, csrf)
        await websocket.send_json({"type": "input", "data":
            f"WB_MARKER={marker}; printf 'READY_%s PID_%s\\n' \"$WB_MARKER\" \"$$\"\r"})
        output = await self.receive_until(websocket, f"READY_{marker} PID_".encode())
        first_pid = re.search(rb"READY_" + marker.encode() + rb" PID_([0-9]+)", output)
        self.assertIsNotNone(first_pid)
        await websocket.close()
        await self.wait_for_clients(0)

        websocket = await self.connect(terminal, csrf)
        await websocket.send_json({"type": "input", "data":
            "printf 'LIVE_%s PID_%s\\n' \"$WB_MARKER\" \"$$\"\r"})
        output = await self.receive_until(websocket, f"LIVE_{marker} PID_".encode())
        self.assertIn(f"LIVE_{marker} PID_{first_pid[1].decode()}".encode(), output)

        # Keep this attachment active during HTTP shutdown. A fresh Workbench
        # authenticates independently and recovers the existing tmux process.
        async def drain_closed():
            async for _ in websocket:
                pass

        await asyncio.wait_for(asyncio.gather(self.client.server.close(), drain_closed()), 4)
        self.assertTrue(websocket.closed)
        restarted, client = await self.start_server()
        # Restore the browser cookie rather than logging in again after restart.
        cookie = next(item.value for item in self.client.session.cookie_jar if item.key == "harness_workbench")
        client.session.cookie_jar.update_cookies({"harness_workbench": cookie})
        state = await (await client.get("/api/state")).json()
        self.assertEqual(state["csrf_token"], csrf)
        self.assertEqual(state["terminals"], [terminal])
        websocket = await self.connect(terminal, csrf, client)
        await websocket.send_json({"type": "input", "data":
            "printf 'RESTART_%s PID_%s\\n' \"$WB_MARKER\" \"$$\"\r"})
        output = await self.receive_until(websocket, f"RESTART_{marker} PID_".encode())
        self.assertIn(f"RESTART_{marker} PID_{first_pid[1].decode()}".encode(), output)
        await websocket.close()
        response = await client.delete(f"/api/terminals/{terminal['id']}", headers={"X-CSRF-Token": csrf})
        self.assertEqual(response.status, 200, await response.text())
        self.assertEqual(await asyncio.to_thread(restarted.terminals.list), [])

    async def test_websocket_auth_origin_and_csrf_fail_before_attach(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        self.client.session.cookie_jar.clear()
        path = f"/api/terminals/{terminal['id']}/ws"
        origin = f"http://127.0.0.1:{self.client.port}"
        with mock.patch.object(self.owner.terminals, "attach", wraps=self.owner.terminals.attach) as attach:
            with self.assertRaises(WSServerHandshakeError) as error:
                await self.client.ws_connect(path + f"?csrf={csrf}", headers={"Origin": origin})
            self.assertEqual(error.exception.status, 401)
            csrf = await self.login()
            for suffix, headers in (
                ("", {"Origin": origin}),
                ("?csrf=bad", {"Origin": origin}),
                (f"?csrf={csrf}", {"Origin": "https://evil.example"}),
                (f"?csrf={csrf}", {}),
            ):
                with self.subTest(suffix=suffix, headers=headers), self.assertRaises(WSServerHandshakeError) as error:
                    await self.client.ws_connect(path + suffix, headers=headers)
                self.assertEqual(error.exception.status, 403)
            attach.assert_not_called()
        self.assertEqual(await asyncio.to_thread(self.owner.terminals.list), [terminal])

    async def test_nonblocking_short_writes_retry_without_losing_input(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        actual_attach = self.owner.terminals.attach
        actual_write = os.write
        captured = {}

        def attach(session_id):
            fd, process = actual_attach(session_id)
            captured["fd"] = fd
            return fd, process

        attempts = []

        def short_write(fd, data):
            if fd == captured.get("fd"):
                attempts.append(len(data))
                if len(attempts) == 1:
                    raise BlockingIOError()
                return actual_write(fd, data[:3])
            return actual_write(fd, data)

        with mock.patch.object(self.owner.terminals, "attach", side_effect=attach), \
                mock.patch("workbench.server.os.write", side_effect=short_write):
            websocket = await self.connect(terminal, csrf)
            await websocket.send_json({"type": "resize", "cols": 91, "rows": 27})
            await websocket.send_json({"type": "input", "data": "printf 'SHORT_%s\\n' WRITES_OK\r"})
            await self.receive_until(websocket, b"SHORT_WRITES_OK")
            self.assertGreater(len(attempts), 5)
            await websocket.close()
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")

    async def test_malformed_messages_close_attachment_without_killing_terminal(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        for payload in ([], None, {"type": "resize", "cols": 0, "rows": 20}, {"type": "input", "data": "x" * 16385}):
            with self.subTest(payload=type(payload).__name__):
                websocket = await self.connect(terminal, csrf)
                await websocket.send_json(payload)

                async def consume_close():
                    async for _ in websocket:
                        pass

                await asyncio.wait_for(consume_close(), 5)
                self.assertEqual(websocket.close_code, 1008)
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")

    async def test_logout_disconnects_terminal_but_keeps_session_running(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        websocket = await self.connect(terminal, csrf)

        async def receive_close():
            async for _ in websocket:
                pass

        receiver = asyncio.create_task(receive_close())
        response = await self.client.post("/api/logout", headers={"X-CSRF-Token": csrf})
        self.assertEqual(response.status, 200)
        await asyncio.wait_for(receiver, 4)
        self.assertEqual(websocket.close_code, 1008)
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")
        self.assertEqual((await self.client.get("/api/state")).status, 401)

    async def test_slow_output_client_is_disconnected_and_attachment_is_reaped(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        actual_attach = self.owner.terminals.attach
        actual_queue = asyncio.Queue
        blocked = asyncio.Event()
        captured = {}

        def attach(session_id):
            captured["fd"], captured["process"] = actual_attach(session_id)
            return captured["fd"], captured["process"]

        async def stalled_output(socket, data):
            blocked.set()
            await asyncio.Event().wait()

        def fixture_queue(maxsize=0):
            # Use a small output buffer so actual PTY output reaches the same
            # overflow branch without generating megabytes in a fixture.
            return actual_queue(maxsize=2 if maxsize == 128 else maxsize)

        with mock.patch.object(self.owner.terminals, "attach", side_effect=attach), \
                mock.patch.object(web.WebSocketResponse, "send_bytes", stalled_output), \
                mock.patch("workbench.server.asyncio.Queue", side_effect=fixture_queue):
            websocket = await self.connect(terminal, csrf)
            await websocket.send_json({"type": "input", "data":
                "for i in {1..50}; do printf 'FLOW_%s\\n' \"$i\"; sleep 0.02; done\r"})
            await asyncio.wait_for(blocked.wait(), 4)

            async def receive_close():
                async for _ in websocket:
                    pass

            await asyncio.wait_for(receive_close(), 5)
            self.assertEqual(websocket.close_code, 1013)
            await self.wait_for_clients(0)
        await asyncio.to_thread(captured["process"].wait, timeout=3)
        with self.assertRaises(OSError):
            os.fstat(captured["fd"])
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")

    async def test_cancelled_upgrade_disposes_background_attachment(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        actual_attach = self.owner.terminals.attach
        created = threading.Event()
        release = threading.Event()
        captured = {}

        def delayed_attach(session_id):
            captured["fd"], captured["process"] = actual_attach(session_id)
            created.set()
            release.wait(timeout=5)
            return captured["fd"], captured["process"]

        with mock.patch.object(self.owner.terminals, "attach", side_effect=delayed_attach):
            request = asyncio.create_task(self.connect(terminal, csrf))
            try:
                self.assertTrue(await asyncio.to_thread(created.wait, timeout=4))
                request.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await request
            finally:
                release.set()
            await asyncio.to_thread(captured["process"].wait, timeout=4)
        with self.assertRaises(OSError):
            os.fstat(captured["fd"])
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")

    async def assert_pending_attachment_revoked(self, *, logout):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        session = next(value for value in self.owner.sessions.values() if value["csrf"] == csrf)
        actual_attach = self.owner.terminals.attach
        created = threading.Event()
        release = threading.Event()
        captured = {}

        def delayed_attach(session_id):
            captured["fd"], captured["process"] = actual_attach(session_id)
            created.set()
            release.wait(timeout=5)
            return captured["fd"], captured["process"]

        with mock.patch.object(self.owner.terminals, "attach", side_effect=delayed_attach):
            pending = asyncio.create_task(self.connect(terminal, csrf))
            try:
                self.assertTrue(await asyncio.to_thread(created.wait, timeout=4))
                if logout:
                    response = await self.client.post("/api/logout", headers={"X-CSRF-Token": csrf})
                    self.assertEqual(response.status, 200)
                else:
                    session["expires"] = 0
            finally:
                release.set()
            with self.assertRaises(WSServerHandshakeError) as caught:
                await asyncio.wait_for(pending, 5)
            self.assertEqual(caught.exception.status, 401)
        await asyncio.to_thread(captured["process"].wait, timeout=3)
        with self.assertRaises(OSError):
            os.fstat(captured["fd"])
        self.assertEqual(len(self.owner.websockets), 0)
        self.assertEqual(self.owner.pending_sockets, 0)
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")

    async def test_logout_during_attachment_rejects_upgrade_and_disposes_client(self):
        await self.assert_pending_attachment_revoked(logout=True)

    async def test_expiry_during_attachment_rejects_upgrade_and_disposes_client(self):
        await self.assert_pending_attachment_revoked(logout=False)

    async def test_logout_during_upgrade_emits_no_terminal_output(self):
        csrf = await self.login()
        terminal = await self.create_terminal(csrf)
        original_prepare = web.WebSocketResponse.prepare
        upgrading = asyncio.Event()
        release = asyncio.Event()

        async def delayed_prepare(socket, request):
            result = await original_prepare(socket, request)
            upgrading.set()
            await release.wait()
            return result

        with mock.patch.object(web.WebSocketResponse, "prepare", delayed_prepare):
            pending = asyncio.create_task(self.connect(terminal, csrf))
            try:
                await asyncio.wait_for(upgrading.wait(), 4)
                response = await self.client.post("/api/logout", headers={"X-CSRF-Token": csrf})
                self.assertEqual(response.status, 200)
            finally:
                release.set()
            websocket = await asyncio.wait_for(pending, 5)
            first_message = await websocket.receive(timeout=5)
            self.assertEqual(first_message.type, WSMsgType.CLOSE)
            self.assertEqual(first_message.data, 1008)
            await websocket.close()
        await self.wait_for_clients(0)
        self.assertEqual((await asyncio.to_thread(self.owner.terminals.list))[0]["state"], "running")


if __name__ == "__main__":
    unittest.main()
