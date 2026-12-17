"""Workbench owner-auth PR repair proxy endpoints and safe display boundary."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from workbench.server import Workbench


class FakeTerminals:
    def list(self):
        return []


class FakeJobs:
    async def start(self):
        pass

    async def stop(self):
        pass

    def list(self):
        return []

    def summaries(self):
        return []

    def get(self, job):
        return None

    def provider_states(self):
        return {}


class ControllerHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        ControllerHandler.requests.append((self.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "Bearer " + "T" * 43:
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/dashboard/v1/attempts":
            payload = {"schema_version": 1, "untrusted": True, "private": True, "acceptance_evidence": False,
                       "attempts": [{"schema_version": 1, "untrusted": True, "private": True,
                                     "acceptance_evidence": False, "task_id": "a" * 32,
                                     "repository": "owner/repo", "pull_request": 7,
                                     "attempt": 1, "pr_url": "https://github.com/owner/repo/pull/7",
                                     "session": {"available": True, "truncated": True, "retained_bytes": 10,
                                                 "raw_byte_limit": 100, "runs": [], "untrusted": True}}]}
        elif self.path == "/dashboard/v1/attempts/" + "a" * 32 + "/session":
            payload = {"schema_version": 1, "untrusted": True, "private": True, "acceptance_evidence": False,
                       "attempt": {"schema_version": 1, "untrusted": True, "private": True,
                                   "acceptance_evidence": False, "task_id": "a" * 32,
                                   "repository": "owner/repo", "pull_request": 7, "attempt": 1},
                       "session": {"schema_version": 1, "private": True, "untrusted": True,
                                   "acceptance_evidence": False, "task_id": "a" * 32, "repository": "owner/repo",
                                   "pull_request": 7, "base_sha": "b" * 40, "raw_byte_limit": 100,
                                   "retained_bytes": 0, "truncated": False,
                                   "capture": {"status": "empty", "matched_receipts": 0, "unmatched_receipts": 0,
                                               "collection_error_type": None},
                                   "runs": [], "outcome": {"status": "blocked", "diagnostic": None, "rounds": None,
                                                           "review_verdict": None, "candidate_sha256": None,
                                                           "failed_check_count": 0, "failure_diagnostic": None,
                                                           "independently_accepted": False}}}
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class WorkbenchPrRepairTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.token_file = self.root / "pr-repair-token"
        self.token_file.write_text("T" * 43 + "\n")
        ControllerHandler.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ControllerHandler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.upstream = "http://127.0.0.1:" + str(self.server.server_port)
        self.config = {"version": 1, "projects": {"demo": {"path": str(self.root), "name": "Demo"}},
                       "commands": {"shell": {"argv": ["/bin/bash"]}},
                       "providers": {"fixture": {"argv": ["/bin/echo"], "cost_class": "free"}},
                       "pr_repair": {"url": self.upstream, "token_file": str(self.token_file)}}
        self.owner = Workbench(self.root / "state", self.config, 18787,
                               terminals=FakeTerminals(), jobs=FakeJobs())
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        self.origin = f"http://127.0.0.1:{self.client.port}"

    async def asyncTearDown(self):
        await self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.temp.cleanup()

    async def login(self):
        response = await self.client.post("/api/login", json={"token": self.owner.token}, headers={"Origin": self.origin})
        self.assertEqual(response.status, 200)
        state = await self.client.get("/api/state")
        self.assertEqual(state.status, 200)
        return await state.json()

    async def test_routes_require_owner_and_forward_untrusted_marking(self):
        self.assertEqual((await self.client.get("/api/pr-repair/attempts")).status, 401)
        self.assertEqual((await self.client.get("/api/pr-repair/attempts/" + "a" * 32 + "/session")).status, 401)
        state = await self.login()
        self.assertEqual(state["pr_repair"], {"configured": True})
        response = await self.client.get("/api/pr-repair/attempts")
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertIs(payload["untrusted"], True)
        self.assertIs(payload["acceptance_evidence"], False)
        self.assertEqual(payload["attempts"][0]["pr_url"], "https://github.com/owner/repo/pull/7")
        self.assertIn(("/dashboard/v1/attempts", "Bearer " + "T" * 43), ControllerHandler.requests)
        detail = await self.client.get("/api/pr-repair/attempts/" + "a" * 32 + "/session")
        self.assertEqual(detail.status, 200)
        detail_payload = await detail.json()
        self.assertIs(detail_payload["untrusted"], True)
        self.assertIs(detail_payload["private"], True)
        self.assertEqual(detail_payload["session"]["task_id"], "a" * 32)
        self.assertEqual((await self.client.get("/api/pr-repair/attempts/not-a-task/session")).status, 400)
        self.assertEqual((await self.client.get("/api/pr-repair/attempts/" + "f" * 32 + "/session")).status, 502)

    async def test_unavailable_feed_lists_notice_and_unconfigured_is_hidden(self):
        await self.login()
        self.token_file.write_text("invalid-token\n")
        response = await self.client.get("/api/pr-repair/attempts")
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertEqual(payload["attempts"], [])
        self.assertEqual(payload["notice"], "PR repair session feed is unavailable.")
        self.assertNotIn("too-short", json.dumps(payload))
        config = dict(self.config)
        config.pop("pr_repair")
        other = Workbench(self.root / "other-state", config, 18787,
                          terminals=FakeTerminals(), jobs=FakeJobs())
        client = TestClient(TestServer(other.application()), cookie_jar=CookieJar(unsafe=True))
        await client.start_server()
        try:
            other.port = client.port
            origin = f"http://127.0.0.1:{client.port}"
            await client.post("/api/login", json={"token": other.token}, headers={"Origin": origin})
            state = await (await client.get("/api/state")).json()
            self.assertEqual(state["pr_repair"], {"configured": False})
            self.assertEqual((await client.get("/api/pr-repair/attempts")).status, 404)
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
