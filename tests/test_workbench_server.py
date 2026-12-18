"""HTTP boundary tests; provider inference is never needed for these fixtures."""
import asyncio
import json
import os
from pathlib import Path
import signal
import socket
import ssl
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import ClientSession, CookieJar, WSServerHandshakeError, WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from workbench.config import read_config, write_private
from workbench.auth import OwnerAuth, fingerprint
from workbench.server import Workbench, serve


class FakeTerminals:
    def __init__(self):
        self.items = []

    def list(self):
        return self.items

    def create(self, project, command):
        if project != "demo" or command != "shell":
            raise ValueError("Unknown configured terminal")
        item = {"id": "one", "project_id": project, "command_id": command, "state": "running"}
        self.items.append(item)
        return item

    def close(self, session):
        self.items = [value for value in self.items if value["id"] != session]

    def attach(self, session):
        raise ValueError("No fixture PTY")


class FakeJobs:
    async def start(self):
        pass

    async def stop(self):
        pass

    def list(self):
        return [{"id": "j1", "status": "completed", "stdout": "private body", "stderr": ""}]

    def summaries(self):
        return self.list()

    def get(self, job):
        return self.list()[0]

    def provider_states(self):
        return {"fixture": {"name": "Fixture", "cost_class": "free", "status": "ready", "quota_remaining": None}}


class WorkbenchHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        config = {"version": 1, "projects": {"demo": {"path": str(self.root), "name": "Demo"}},
                  "commands": {"shell": {"argv": ["/bin/bash"]}},
                  "providers": {"fixture": {"argv": ["/bin/echo"], "cost_class": "free"}}}
        self.owner = Workbench(self.root / "state", config, 18787, terminals=FakeTerminals(), jobs=FakeJobs())
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        self.origin = f"http://127.0.0.1:{self.client.port}"

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def login(self):
        response = await self.client.post("/api/login", json={"token": self.owner.token}, headers={"Origin": self.origin})
        self.assertEqual(response.status, 200)
        cookie = response.cookies["harness_workbench"]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        state = await self.client.get("/api/state")
        self.assertEqual(state.status, 200)
        return await state.json()

    async def test_host_origin_login_and_csrf_boundaries(self):
        self.assertEqual((await self.client.get("/api/state")).status, 401)
        self.assertEqual((await self.client.post("/api/login", json={"token": self.owner.token}, headers={"Origin": "https://evil.example"})).status, 403)
        self.assertEqual((await self.client.get("/", headers={"Host": "evil.example"})).status, 403)
        self.assertEqual((await self.client.post("/api/login", json={"token": "incorrect"})).status, 401)
        state = await self.login()
        self.assertNotIn("stdout", state["jobs"][0])
        self.assertNotIn("output", state["jobs"][0])
        request = {"project_id": "demo", "command_id": "shell"}
        self.assertEqual((await self.client.post("/api/terminals", json=request)).status, 403)
        response = await self.client.post("/api/terminals", json=request, headers={"X-CSRF-Token": state["csrf_token"]})
        self.assertEqual(response.status, 201)
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual((await self.client.post("/api/logout", headers={"X-CSRF-Token": state["csrf_token"]})).status, 200)
        self.assertEqual((await self.client.get("/api/state")).status, 401)

    async def test_ws_requires_session_origin_and_csrf(self):
        with self.assertRaises(WSServerHandshakeError) as error:
            await self.client.ws_connect("/api/terminals/one/ws", headers={"Origin": self.origin})
        self.assertEqual(error.exception.status, 401)
        state = await self.login()
        for suffix, origin in [("", self.origin), ("?csrf=" + state["csrf_token"], "https://evil.example")]:
            with self.assertRaises(WSServerHandshakeError) as error:
                await self.client.ws_connect("/api/terminals/one/ws" + suffix, headers={"Origin": origin})
            self.assertEqual(error.exception.status, 403)

    async def test_login_throttling_expiry_and_bounded_request(self):
        state = await self.login()
        self.owner.sessions[next(iter(self.owner.sessions))]["expires"] = 0
        self.assertEqual((await self.client.get("/api/state")).status, 401)
        for _ in range(19):
            response = await self.client.post("/api/login", json={"token": "bad"})
            self.assertEqual(response.status, 401)
        response = await self.client.post("/api/login", json={"token": self.owner.token})
        self.assertEqual(response.status, 429)

    async def test_authenticated_job_detail_and_unknown_project(self):
        state = await self.login()
        detail = await (await self.client.get("/api/jobs/j1")).json()
        self.assertEqual(detail["output"], "private body")
        response = await self.client.post("/api/terminals", json={"project_id": "../../tmp", "command_id": "shell"}, headers={"X-CSRF-Token": state["csrf_token"]})
        self.assertEqual(response.status, 400)

    async def test_failure_acknowledgement_requires_owner_csrf_and_records_inspection(self):
        path = "/api/jobs/j1/acknowledge"
        note = "Inspected the failure output and workspace effects."
        acknowledge = AsyncMock(return_value={"id": "j1", "status": "failed", "stdout": "original error",
            "stderr": "", "reason": "Original failure", "independently_accepted": False,
            "attention_acknowledged_at": 123, "attention_note": note})
        self.owner.jobs.acknowledge = acknowledge
        self.assertEqual((await self.client.post(path, json={"note": note})).status, 401)
        state = await self.login()
        self.assertEqual((await self.client.post(path, json={"note": note})).status, 403)
        acknowledge.assert_not_awaited()
        headers = {"X-CSRF-Token": state["csrf_token"]}
        response = await self.client.post(path, json={"note": note}, headers=headers)
        self.assertEqual(response.status, 200)
        value = await response.json()
        self.assertEqual(value["status"], "failed")
        self.assertEqual(value["output"], "original error")
        self.assertEqual(value["attention_note"], note)
        self.assertFalse(value["independently_accepted"])
        acknowledge.assert_awaited_once_with("j1", note)
        acknowledge.side_effect = ValueError("Only failed or timed-out jobs can be acknowledged")
        response = await self.client.post(path, json={"note": note}, headers=headers)
        self.assertEqual(response.status, 400)
        self.assertIn("Only failed", (await response.json())["error"])

    async def test_remembered_login_survives_restart_and_logout_revokes_on_disk(self):
        state = await self.login()
        from workbench.auth import OwnerAuth
        restored = OwnerAuth(self.owner.state, self.owner.token)
        self.owner.auth = restored
        self.owner.sessions = restored.sessions
        self.assertEqual((await self.client.get("/api/state")).status, 200)
        await self.client.post("/api/logout", headers={"X-CSRF-Token": state["csrf_token"]})
        self.assertFalse(OwnerAuth(self.owner.state, self.owner.token).sessions)

    async def test_browser_handoff_requires_owner_token_and_cannot_be_replayed(self):
        self.assertEqual((await self.client.post("/api/open-ticket", json={})).status, 401)
        response = await self.client.post("/api/open-ticket", json={"token": self.owner.token})
        self.assertEqual(response.status, 200)
        ticket = (await response.json())["ticket"]
        self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket},
                                               headers={"Origin": "https://evil.example"})).status, 403)
        self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket})).status, 200)
        self.assertEqual((await self.client.get("/api/state")).status, 200)
        self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket})).status, 401)

    async def test_remember_requires_boolean(self):
        response = await self.client.post("/api/login", json={"token": self.owner.token, "remember": "false"})
        self.assertEqual(response.status, 400)

    async def test_health_is_public_and_still_host_and_origin_guarded(self):
        response = await self.client.get("/healthz")
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"service": "harness-workbench", "version": "0.4", "status": "ready", "pid": os.getpid()})
        self.assertFalse(self.owner.sessions)
        for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}):
            self.assertEqual((await self.client.get("/healthz", headers=headers)).status, 403)

    async def test_occupied_local_port_fails_before_job_or_plan_startup(self):
        with patch.object(self.owner.jobs, "start", new_callable=AsyncMock) as jobs, \
                patch.object(self.owner.plans, "start", new_callable=AsyncMock) as plans:
            with self.assertRaises(OSError):
                await serve(self.owner)
            jobs.assert_not_awaited()
            plans.assert_not_awaited()
        self.assertEqual((await self.client.get("/healthz")).status, 200)

    async def test_occupied_lan_port_releases_local_listener_without_starting_work(self):
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        old_port = self.owner.port
        self.owner.port = port
        self.owner.lan = Mock(host="127.0.0.1", port=old_port)
        self.owner.lan.ssl_context.return_value = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        try:
            with patch.object(self.owner.jobs, "start", new_callable=AsyncMock) as jobs, \
                    patch.object(self.owner.plans, "start", new_callable=AsyncMock) as plans:
                with self.assertRaises(OSError):
                    await serve(self.owner)
                jobs.assert_not_awaited()
                plans.assert_not_awaited()
            with socket.socket() as reclaimed:
                reclaimed.bind(("127.0.0.1", port))
        finally:
            self.owner.port = old_port
            self.owner.lan = None

    async def test_access_metadata_and_session_ids_never_grant_authentication(self):
        self.assertEqual((await self.client.get("/api/access")).status, 401)
        await self.client.post("/api/login", json={"token": self.owner.token},
            headers={"User-Agent": "Mozilla/5.0 (iPhone) Version/18.0 Mobile Safari/604.1 private-identifier"})
        access = await (await self.client.get("/api/access")).json()
        self.assertEqual(access["local_url"], self.origin)
        self.assertEqual(access["lan"], {"configured": False})
        session, = access["sessions"]
        self.assertEqual(session["label"], "Safari on iOS")
        self.assertEqual(session["transport"], "local")
        self.assertTrue(session["current"])
        self.assertTrue(session["remember"])
        self.assertEqual(session["id"], access["current_session_id"])
        self.assertLess(session["created_at"], session["expires_at"])
        cookie = next(item.value for item in self.client.session.cookie_jar if item.key == "harness_workbench")
        row = self.owner.sessions[fingerprint(cookie)]
        for secret in (cookie, fingerprint(cookie), row["csrf"], self.owner.token, "private-identifier"):
            self.assertNotIn(secret, json.dumps(access))
        self.client.session.cookie_jar.clear()
        self.client.session.cookie_jar.update_cookies({"harness_workbench": session["id"]})
        self.assertEqual((await self.client.get("/api/access")).status, 401)

    async def test_access_lan_metadata_is_configuration_only(self):
        await self.login()
        self.owner.lan = Mock(origin="https://192.168.1.2:18788", subnet="192.168.1.0/24")
        access = await (await self.client.get("/api/access")).json()
        self.assertEqual(access["lan"], {"configured": True, "url": "https://192.168.1.2:18788", "allowed_subnet": "192.168.1.0/24"})

    async def test_access_mutations_require_csrf_and_current_revocation_expires_cookie(self):
        state = await self.login()
        session_id = (await (await self.client.get("/api/access")).json())["current_session_id"]
        path = "/api/access/sessions/" + session_id
        self.assertEqual((await self.client.delete(path)).status, 403)
        self.assertEqual((await self.client.post("/api/access/revoke-others")).status, 403)
        headers = {"X-CSRF-Token": state["csrf_token"]}
        self.assertEqual((await self.client.delete("/api/access/sessions/missing", headers=headers)).status, 404)
        response = await self.client.delete(path, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"ok": True, "current": True})
        self.assertEqual(response.cookies["harness_workbench"]["max-age"], "0")
        self.assertFalse(OwnerAuth(self.owner.state, self.owner.token).sessions)
        self.assertEqual((await self.client.get("/api/access")).status, 401)

    async def test_relogin_replaces_cookie_and_old_session(self):
        old_state = await self.login()
        cookie = next(item.value for item in self.client.session.cookie_jar if item.key == "harness_workbench")
        response = await self.client.post("/api/login", json={"token": self.owner.token, "remember": False})
        self.assertEqual(response.status, 200)
        self.assertEqual(len(self.owner.sessions), 1)
        self.assertNotIn(fingerprint(cookie), self.owner.sessions)
        self.assertFalse(OwnerAuth(self.owner.state, self.owner.token).sessions)
        state = await (await self.client.get("/api/state")).json()
        self.assertNotEqual(state["csrf_token"], old_state["csrf_token"])
        self.assertEqual((await self.client.post("/api/logout", headers={"X-CSRF-Token": old_state["csrf_token"]})).status, 403)

    async def test_individual_remote_revocation_rejects_old_cookie_and_preserves_owner(self):
        await self.login()
        old_cookie = next(item.value for item in self.client.session.cookie_jar if item.key == "harness_workbench")
        old_id = (await (await self.client.get("/api/access")).json())["current_session_id"]
        self.client.session.cookie_jar.clear()
        current = await self.login()
        headers = {"X-CSRF-Token": current["csrf_token"]}
        response = await self.client.delete("/api/access/sessions/" + old_id, headers=headers)
        self.assertEqual(await response.json(), {"ok": True, "current": False})
        self.assertFalse(response.cookies)
        self.assertEqual((await self.client.get("/api/access")).status, 200)
        self.assertNotIn(fingerprint(old_cookie), OwnerAuth(self.owner.state, self.owner.token).sessions)
        self.client.session.cookie_jar.clear()
        self.client.session.cookie_jar.update_cookies({"harness_workbench": old_cookie})
        self.assertEqual((await self.client.get("/api/access")).status, 401)

    async def test_failed_access_persistence_keeps_cookie_and_sessions_usable(self):
        state = await self.login()
        session_id = (await (await self.client.get("/api/access")).json())["current_session_id"]
        headers = {"X-CSRF-Token": state["csrf_token"]}
        with patch("workbench.auth.write_private", side_effect=OSError("private path")):
            for method, path, kwargs in (
                (self.client.delete, "/api/access/sessions/" + session_id, {"headers": headers}),
                (self.client.post, "/api/access/revoke-others", {"headers": headers}),
                (self.client.post, "/api/logout", {"headers": headers}),
                (self.client.post, "/api/login", {"json": {"token": self.owner.token}}),
            ):
                response = await method(path, **kwargs)
                self.assertEqual(response.status, 409)
                self.assertIn("no access changes", (await response.json())["error"])
                self.assertFalse(response.cookies)
                self.assertEqual((await self.client.get("/api/access")).status, 200)
        self.assertEqual(len(OwnerAuth(self.owner.state, self.owner.token).sessions), 1)

    async def test_revoke_others_closes_existing_socket_and_preserves_current_browser(self):
        original = await self.login()
        cookie = next(item.value for item in self.client.session.cookie_jar if item.key == "harness_workbench")
        fd, writer = os.pipe()
        process = Mock()
        process.poll.return_value = 0
        try:
            with patch.object(self.owner.terminals, "attach", return_value=(fd, process)):
                socket = await self.client.ws_connect("/api/terminals/one/ws?csrf=" + original["csrf_token"],
                    headers={"Origin": self.origin})
            self.client.session.cookie_jar.clear()
            current = await self.login()
            receiver = asyncio.create_task(socket.receive(timeout=5))
            response = await self.client.post("/api/access/revoke-others", headers={"X-CSRF-Token": current["csrf_token"]})
            self.assertEqual(await response.json(), {"ok": True, "revoked": 1})
            message = await receiver
            self.assertEqual(message.type, WSMsgType.CLOSE)
            self.assertEqual(message.data, 1008)
            await socket.close()
            self.assertNotIn(fingerprint(cookie), self.owner.sessions)
            self.assertEqual(len(OwnerAuth(self.owner.state, self.owner.token).sessions), 1)
            access = await (await self.client.get("/api/access")).json()
            self.assertEqual(len(access["sessions"]), 1)
            self.assertTrue(access["sessions"][0]["current"])
        finally:
            os.close(writer)

    async def test_access_revocation_during_attachment_rejects_pending_socket(self):
        state = await self.login()
        session_id = (await (await self.client.get("/api/access")).json())["current_session_id"]
        created, release = threading.Event(), threading.Event()
        fd, writer = os.pipe()
        process = Mock()
        process.poll.return_value = 0

        def attach(session):
            created.set()
            release.wait(timeout=5)
            return fd, process

        try:
            with patch.object(self.owner.terminals, "attach", side_effect=attach):
                pending = asyncio.ensure_future(self.client.ws_connect("/api/terminals/one/ws?csrf=" + state["csrf_token"],
                    headers={"Origin": self.origin}))
                try:
                    self.assertTrue(await asyncio.to_thread(created.wait, timeout=4))
                    response = await self.client.delete("/api/access/sessions/" + session_id,
                        headers={"X-CSRF-Token": state["csrf_token"]})
                    self.assertEqual(response.status, 200)
                finally:
                    release.set()
                with self.assertRaises(WSServerHandshakeError) as error:
                    await asyncio.wait_for(pending, 5)
                self.assertEqual(error.exception.status, 401)
            self.assertEqual(self.owner.pending_sockets, 0)
            self.assertFalse(self.owner.websockets)
            with self.assertRaises(OSError):
                os.fstat(fd)
            process.wait.assert_called()
        finally:
            release.set()
            os.close(writer)

    async def test_cli_opener_gets_single_use_link_without_printing_owner_token(self):
        import contextlib
        import io
        from unittest.mock import patch
        from workbench.access import open_browser
        output = io.StringIO()
        with patch("workbench.access.webbrowser.open", return_value=True) as browser, contextlib.redirect_stdout(output):
            await asyncio.to_thread(open_browser, self.owner.state, self.owner.port)
        url = browser.call_args.args[0]
        self.assertTrue(url.startswith(self.origin + "/#connect="))
        self.assertNotIn(self.owner.token, url)
        self.assertNotIn(url, output.getvalue())
        ticket = url.split("#connect=")[1]
        self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket})).status, 200)
        self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket})).status, 401)


class ReverseProxyHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.origin = "https://workbench.example.test"
        config = {"version": 1, "projects": {"demo": {"path": str(self.root), "name": "Demo"}},
                  "commands": {"shell": {"argv": ["/bin/bash"]}},
                  "providers": {"fixture": {"argv": ["/bin/echo"], "cost_class": "free"}},
                  "public_origin": self.origin}
        self.owner = Workbench(self.root / "state", config, 18787, terminals=FakeTerminals(), jobs=FakeJobs())
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        self.options = {"headers": {"Host": "workbench.example.test", "X-Forwarded-Proto": "https", "Origin": self.origin}}

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def test_proxy_requires_exact_host_origin_and_https_header(self):
        headers = {"Host": "workbench.example.test", "X-Forwarded-Proto": "https"}
        self.assertEqual((await self.client.get("/api/state", headers=headers)).status, 401)
        for invalid in ({"Host": "workbench.example.test"},
                        {"Host": "workbench.example.test", "X-Forwarded-Proto": "http"},
                        {"Host": "evil.example.test", "X-Forwarded-Proto": "https"}):
            self.assertEqual((await self.client.get("/api/state", headers=invalid)).status, 403)
            self.assertEqual((await self.client.post("/api/login", json={"token": self.owner.token}, headers=invalid)).status, 403)
        self.assertEqual((await self.client.post("/api/login", json={"token": self.owner.token},
            headers={**headers, "Origin": "https://evil.example.test"})).status, 403)
        self.assertEqual((await self.client.post("/api/login", json={"token": "incorrect"}, headers=headers)).status, 401)

    async def test_proxy_accepts_traefik_wss_only_on_websocket_upgrade(self):
        websocket_headers = {"Host": "workbench.example.test", "X-Forwarded-Proto": "wss", "Upgrade": "websocket"}
        self.assertEqual((await self.client.get("/api/state", headers=websocket_headers)).status, 401)
        self.assertEqual((await self.client.get("/api/state", headers={
            "Host": "workbench.example.test", "X-Forwarded-Proto": "wss"})).status, 403)
        self.assertEqual((await self.client.get("/api/state", headers={
            "Host": "evil.example.test", "X-Forwarded-Proto": "wss", "Upgrade": "websocket"})).status, 403)
        login = await self.client.post("/api/login", json={"token": self.owner.token}, **self.options)
        cookie = login.cookies["__Host-harness_workbench"].value
        proxy_headers = {"Host": "workbench.example.test", "X-Forwarded-Proto": "https",
                         "Cookie": f"__Host-harness_workbench={cookie}"}
        csrf = (await (await self.client.get("/api/state", headers=proxy_headers)).json())["csrf_token"]
        with self.assertRaises(WSServerHandshakeError) as error:
            await self.client.ws_connect("/api/terminals/one/ws?csrf=" + csrf, headers={
                **proxy_headers, "X-Forwarded-Proto": "wss", "Origin": self.origin})
        self.assertEqual(error.exception.status, 400)

    async def test_proxy_login_uses_host_cookie_and_rejects_public_tickets(self):
        response = await self.client.post("/api/login", json={"token": self.owner.token}, **self.options)
        self.assertEqual(response.status, 200, await response.text())
        cookie = response.cookies["__Host-harness_workbench"]
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertFalse(cookie["domain"])
        proxy_headers = {key: value for key, value in self.options["headers"].items() if key != "Origin"}
        proxy_headers["Cookie"] = f"__Host-harness_workbench={cookie.value}"
        state = await self.client.get("/api/state", headers=proxy_headers)
        self.assertEqual(state.status, 200)
        csrf = (await state.json())["csrf_token"]
        access = await (await self.client.get("/api/access", headers=proxy_headers)).json()
        session, = access["sessions"]
        self.assertEqual(session["transport"], "public")
        self.assertEqual(access["public_url"], self.origin)
        self.assertEqual((await self.client.post("/api/open-ticket", json={"token": self.owner.token},
            headers=proxy_headers)).status, 403)
        self.assertEqual((await self.client.post("/api/terminals", json={"project_id": "demo", "command_id": "shell"},
            headers=proxy_headers)).status, 403)
        created = await self.client.post("/api/terminals", json={"project_id": "demo", "command_id": "shell"},
            headers={**proxy_headers, "X-CSRF-Token": csrf})
        self.assertEqual(created.status, 201)
        self.assertEqual((await self.client.post("/api/logout", headers={**proxy_headers, "X-CSRF-Token": csrf})).status, 200)
        self.assertEqual((await self.client.get("/api/state", headers=proxy_headers)).status, 401)
        self.assertEqual((await self.client.get("/api/state")).status, 401)


class WorkbenchServeTests(unittest.IsolatedAsyncioTestCase):
    async def exercise_server(self, context=None, public_origin=None):
        ports = []
        reservations = [socket.socket() for _ in range(2 if context else 1)]
        try:
            for reservation in reservations:
                reservation.bind(("127.0.0.1", 0))
                ports.append(reservation.getsockname()[1])
        finally:
            for reservation in reservations:
                reservation.close()
        lifecycle = []
        app = web.Application()

        async def lifetime(app):
            lifecycle.append("started")
            yield
            lifecycle.append("stopped")

        async def handle(request):
            return web.json_response({"secure": request.secure})

        app.cleanup_ctx.append(lifetime)
        app.add_routes([web.get("/", handle)])
        owner = Mock(port=ports[0], lan=None, public_origin=public_origin)
        owner.application.return_value = app
        if context:
            owner.lan = Mock(host="127.0.0.1", port=ports[1], origin=f"https://127.0.0.1:{ports[1]}", subnet="127.0.0.0/8")
            owner.lan.ssl_context.return_value = context
        loop = asyncio.get_running_loop()
        callbacks = {}
        ready = asyncio.Event()
        with patch.object(loop, "add_signal_handler", side_effect=lambda name, callback: callbacks.setdefault(name, callback)), \
                patch.object(loop, "remove_signal_handler") as remove, \
                patch("builtins.print", side_effect=lambda *args, **kwargs: ready.set()):
            task = asyncio.create_task(serve(owner))
            try:
                await asyncio.wait_for(ready.wait(), 4)
                async with ClientSession() as client:
                    response = await client.get(f"http://127.0.0.1:{ports[0]}/")
                    self.assertEqual(await response.json(), {"secure": False})
                    if context:
                        response = await client.get(f"https://127.0.0.1:{ports[1]}/", ssl=False)
                        self.assertEqual(await response.json(), {"secure": True})
                callbacks[signal.SIGTERM]()
                await asyncio.wait_for(task, 4)
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self.assertEqual({call.args[0] for call in remove.call_args_list}, {signal.SIGINT, signal.SIGTERM})
        self.assertEqual(lifecycle, ["started", "stopped"])
        for port in ports:
            with socket.socket() as reclaimed:
                reclaimed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                reclaimed.bind(("127.0.0.1", port))

    async def test_prebound_local_listener_serves_and_releases_on_shutdown(self):
        await self.exercise_server()

    async def test_prebound_public_listener_serves_and_releases_on_shutdown(self):
        await self.exercise_server(public_origin="https://workbench.example.test")

    @unittest.skipUnless(shutil.which("openssl"), "TLS listener fixture requires OpenSSL")
    async def test_prebound_tls_listener_preserves_https_and_releases_on_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            cert, key = Path(directory) / "cert.pem", Path(directory) / "key.pem"
            await asyncio.to_thread(subprocess.run, [shutil.which("openssl"), "req", "-x509", "-newkey", "rsa:2048",
                "-nodes", "-days", "1", "-subj", "/CN=localhost", "-out", str(cert), "-keyout", str(key)],
                check=True, capture_output=True, timeout=15)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            await self.exercise_server(context)


class WorkbenchConfigTests(unittest.TestCase):
    def test_public_origin_accepts_exact_https_origins_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            base = {"version": 1, "projects": {"demo": {"path": directory}}, "commands": {},
                    "providers": {}, "public_origin": "https://WorkBench.Example.test:443"}
            write_private(path, json.dumps(base))
            self.assertEqual(read_config(path)["public_origin"], "https://workbench.example.test")
            for value in ("http://workbench.example.test", "https://workbench.example.test/",
                          "https://workbench.example.test/path", "https://user@workbench.example.test",
                          "https://workbench.example.test?query=1", "https://workbench.example.test#fragment",
                          "https://workbench.example.test:99999", "https://workbench.example.test:",
                          "https://bad_host.example.test", ""):
                write_private(path, json.dumps({**base, "public_origin": value}))
                with self.assertRaisesRegex(ValueError, "public_origin"):
                    read_config(path)

    def test_no_paid_provider_configuration_and_private_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            value = {"version": 1, "projects": {"demo": {"path": directory}}, "commands": {},
                     "providers": {"p": {"argv": ["echo"], "cost_class": "paid"}}}
            write_private(path, json.dumps(value))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(ValueError, "free or existing subscription"):
                read_config(path)


if __name__ == "__main__":
    unittest.main()
