"""Review and background delivery routes against real local job persistence."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from workbench.server import Workbench


class NoTerminals:
    def list(self):
        return []


class ReviewStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_comparison_store_cannot_dispatch_queued_jobs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = root / "state"
            state.mkdir()
            # A file where the private review directory should be is invalid.
            (state / "comparisons").write_text("invalid review store")
            jobs = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
            config = {"version": 1, "projects": {}, "commands": {}, "providers": {}}
            owner = Workbench(state, config, 18787, jobs=jobs, terminals=NoTerminals())
            lifecycle = owner.lifecycle(None)
            try:
                with self.assertRaises(OSError):
                    await lifecycle.__anext__()
            finally:
                await lifecycle.aclose()
            jobs.start.assert_not_awaited()


class ReviewHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        config = {"version": 1, "projects": {name: {"path": str(self.root)} for name in ("one", "two")},
                  "commands": {}, "providers": {
                      name: {"argv": ["/bin/echo", name], "cost_class": "free", "prompt_style": "arg"}
                      for name in ("first", "second")}}
        self.owner = Workbench(self.root / "state", config, 18787, terminals=NoTerminals())
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        self.headers = {"Origin": f"http://127.0.0.1:{self.client.port}"}
        response = await self.client.post("/api/login", json={"token": self.owner.token}, headers=self.headers)
        self.assertEqual(response.status, 200)
        state = await (await self.client.get("/api/state")).json()
        self.headers["X-CSRF-Token"] = state["csrf_token"]

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def post(self, path, body, status=200):
        response = await self.client.post(path, json=body, headers=self.headers)
        value = await response.json()
        self.assertEqual(response.status, status, value)
        return value

    async def job(self, provider="first", **extra):
        row = await self.post("/api/jobs", {"project_id": "one", "provider_id": provider,
                                            "task": "Evaluate the fixture", "timeout_seconds": 3, **extra}, 201)
        for _ in range(200):
            row = await (await self.client.get(f'/api/jobs/{row["id"]}')).json()
            if row["status"] == "completed":
                return row
            await asyncio.sleep(.02)
        self.fail(f"Fixture process did not complete: {row}")

    async def test_blind_vote_routes_do_not_accept_jobs_and_enforce_mutation_boundary(self):
        left, right = await self.job(), await self.job("second")
        body = {"job_ids": [left["id"], right["id"]], "criterion": "Check fixture evidence", "idempotency_key": "pair-1"}
        denied = await self.client.post("/api/comparisons", json=body)
        self.assertEqual(denied.status, 403)
        before = await self.post("/api/comparisons", body, 201)
        self.assertNotIn("reveal", before)
        self.assertEqual(set(c["label"] for c in before["candidates"]), {"A", "B"})
        self.assertFalse(before["independently_accepted"])
        self.assertEqual(before, await self.post("/api/comparisons", body, 201))
        summaries = await (await self.client.get("/api/comparisons")).json()
        self.assertNotIn("reveal", summaries[0])
        self.assertNotIn("candidates", summaries[0])
        vote = {"choice": "tie", "note": "Both echo processes returned their exact task."}
        path = f'/api/comparisons/{before["id"]}/vote'
        result = await self.post(path, vote)
        self.assertEqual({item["job_id"] for item in result["reveal"].values()}, {left["id"], right["id"]})
        self.assertEqual(result, await self.post(path, vote))
        await self.post(path, {**vote, "choice": "A"}, 400)
        await self.post(path, {**vote, "accept": True}, 400)
        for row in (left, right):
            current = await (await self.client.get(f'/api/jobs/{row["id"]}')).json()
            self.assertEqual(current["status"], "completed")

    async def test_background_result_routes_retain_origin_and_acknowledge_without_acceptance(self):
        origin = await self.job()
        child = await self.job("second", origin_job_id=origin["id"], idempotency_key="child-1")
        path = f'/api/jobs/{origin["id"]}/deliveries'
        deliveries = await (await self.client.get(path)).json()
        self.assertEqual(len(deliveries), 1)
        delivery = deliveries[0]
        self.assertEqual(delivery["child_job_id"], child["id"])
        self.assertEqual(delivery["origin_job_id"], origin["id"])
        ack = f'/api/deliveries/{delivery["id"]}/acknowledge'
        await self.post(ack, {"accept": True}, 400)
        first = await self.post(ack, {})
        self.assertEqual(first, await self.post(ack, {}))
        self.assertTrue(first["acknowledged_at"])
        self.assertFalse(first["independently_accepted"])
        self.assertEqual(self.owner.jobs.get(child["id"])["status"], "completed")
        await self.post("/api/jobs", {"project_id": "two", "provider_id": "first", "task": "Wrong origin",
                                      "origin_job_id": origin["id"]}, 400)
        await self.post("/api/jobs", {"project_id": "one", "provider_id": "first", "task": "Unknown field",
                                      "origin_chat_id": "external"}, 400)

    async def test_all_new_read_routes_require_owner_session(self):
        await self.post("/api/logout", {})
        for path in ("/api/comparisons", "/api/comparisons/example", "/api/jobs/example/deliveries"):
            response = await self.client.get(path)
            self.assertEqual(response.status, 401)
