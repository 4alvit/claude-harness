"""HTTP boundary tests; provider inference is never needed for these fixtures."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from aiohttp import CookieJar, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from workbench.config import read_config, write_private
from workbench.server import Workbench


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


class WorkbenchConfigTests(unittest.TestCase):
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
