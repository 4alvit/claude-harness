"""Workbench captain panel over the real captain CLI; no model dispatch."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from lib import coordinator_captain as captain_store
from lib import coordinator_jobs as jobs
from workbench.config import initialize, read_config
from workbench.server import Workbench


class NoTerminals:
    def list(self):
        return []


def body(**changes):
    value = {"project_id": "one", "goal": "Read the retry module and report its cap.",
             "acceptance_criteria": "The report names the cap line and its value.",
             "idempotency_key": "captain-workbench-1"}
    value.update(changes)
    return value


class CaptainConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / "instance"

    def config(self, **extra):
        value = {"version": 1, "projects": {"one": {"path": str(self.root)}},
                 "commands": {}, "providers": {}, **extra}
        path = self.root / "config.json"
        path.write_text(json.dumps(value))
        return path

    def test_coordinator_state_dir_is_optional_absolute_text(self):
        self.assertNotIn("coordinator_state_dir", read_config(self.config()))
        self.assertEqual(read_config(self.config(coordinator_state_dir=str(self.root / "pool")))["coordinator_state_dir"],
                         str(self.root / "pool"))
        for bad in (1, "", "relative/pool", ["/tmp/pool"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                read_config(self.config(coordinator_state_dir=bad))

    def test_initialize_writes_default_coordinator_pool(self):
        harness = self.root / "harness"
        with patch("workbench.config.subprocess.run"):
            path = initialize(self.state, harness)
        self.assertEqual(read_config(path)["coordinator_state_dir"],
                         str(harness.resolve() / ".state/coordinator"))
        harness.mkdir()
        other = self.state / "second"
        with patch("workbench.config.subprocess.run"):
            path = initialize(other, harness)
        self.assertEqual(read_config(path)["coordinator_state_dir"],
                         str(harness.resolve() / ".state/coordinator"))


class CaptainHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.pool = self.root / "pool"
        self.store = jobs.Store(self.pool, allowed_roots=[self.repo],
                                backend="claude-native", auth="subscription")
        captain_store.CaptainStore(self.store)
        self.owner = Workbench(self.root / "state", {
            "version": 1, "projects": {"one": {"path": str(self.repo)}},
            "commands": {}, "providers": {}, "coordinator_state_dir": str(self.pool),
        }, 18787, terminals=NoTerminals())
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        self.headers = {"Origin": f"http://127.0.0.1:{self.client.port}"}
        response = await self.client.post("/api/login", json={"token": self.owner.token}, headers=self.headers)
        self.assertEqual(response.status, 200)
        state = await (await self.client.get("/api/state")).json()
        self.headers["X-CSRF-Token"] = state["csrf_token"]

    async def asyncTearDown(self):
        await self.owner.captains.stop()
        await self.client.close()
        self.tmp.cleanup()

    async def post(self, path, value, status=200):
        response = await self.client.post(path, json=value, headers=self.headers)
        payload = await response.json()
        self.assertEqual(response.status, status, payload)
        return payload

    async def test_create_state_detail_cancel_and_idempotency(self):
        created = await self.post("/api/captains", body(
            max_steps=4, max_jobs=9, max_retries_per_step=2, max_replans=0,
            max_turns=12, per_job_timeout=300, total_timeout=1800, model="sonnet"), 201)
        captain_id = created["captain_id"]
        self.assertTrue(captain_id.startswith("captain-"))
        self.assertEqual(created["project_id"], "one")
        self.assertEqual(created["goal"], "Read the retry module and report its cap.")
        self.assertEqual(created["acceptance_criteria"], "The report names the cap line and its value.")
        self.assertEqual(created["workdir"], str(self.repo))
        self.assertFalse(created["allow_code"])
        self.assertEqual(created["state"], "running")
        self.assertEqual(created["limits"], {
            "max_steps": 4, "max_jobs": 9, "max_retries_per_step": 2, "max_replans": 0,
            "max_turns": 12, "per_job_timeout": 300, "total_timeout": 1800})
        self.assertFalse(created["driver_running"])
        spec = json.loads(next((self.owner.state / "captains/specs").iterdir()).read_text())
        self.assertEqual(spec["planner_model"], "sonnet")
        self.assertEqual(spec["decider_model"], "sonnet")
        self.assertEqual(spec["allow_code"], False)
        self.assertNotIn("checks", spec)

        again = await self.post("/api/captains", body(
            max_steps=4, max_jobs=9, max_retries_per_step=2, max_replans=0,
            max_turns=12, per_job_timeout=300, total_timeout=1800, model="sonnet"), 201)
        self.assertEqual(again["captain_id"], captain_id)
        await self.post("/api/captains", body(
            max_steps=4, max_jobs=9, max_retries_per_step=2, max_replans=0,
            max_turns=12, per_job_timeout=300, total_timeout=1800, model="sonnet",
            goal="A different goal under the same key."), 400)

        state = await (await self.client.get("/api/state")).json()
        self.assertEqual(state["captain_pool"], {
            "available": True, "pool": str(self.pool), "allowed_roots": [str(self.repo)], "reason": None})
        self.assertEqual(len(state["captains"]), 1)
        self.assertEqual(state["captains"][0]["captain_id"], captain_id)
        self.assertEqual(state["captains"][0]["project_id"], "one")
        self.assertEqual(state["captains"][0]["max_jobs"], 9)
        listing = await (await self.client.get("/api/captains")).json()
        self.assertEqual([row["captain_id"] for row in listing], [captain_id])

        detail = await (await self.client.get(f"/api/captains/{captain_id}")).json()
        self.assertEqual(detail["steps"], [])
        self.assertEqual(detail["decisions"], [])
        self.assertFalse(detail["driver_running"])
        self.assertEqual(detail["goal"], "Read the retry module and report its cap.")

        cancelled = await self.post(f"/api/captains/{captain_id}/cancel", {})
        self.assertEqual(cancelled["state"], "cancelled")
        await self.post(f"/api/captains/{captain_id}/cancel", {})
        await self.post("/api/captains/captain-" + "0" * 32 + "/cancel", {}, 400)
        await self.post("/api/captains/not-a-captain/cancel", {}, 400)

    async def test_form_validation_and_pool_boundaries(self):
        outside = self.root / "outside"
        outside.mkdir()
        cases = [
            body(max_steps=0), body(max_steps=9), body(max_jobs=2), body(max_jobs=41),
            body(max_retries_per_step=3), body(max_replans=-1), body(max_turns=0),
            body(per_job_timeout=0), body(total_timeout=86401), body(timeout=5),
            body(goal=""), body(goal="x" * 8193), body(acceptance_criteria="y" * 2049),
            body(project_id="missing"), body(idempotency_key="bad key!"),
            body(model="z-ai/not-a-model"), body(goal="\0bad"),
        ]
        for index, value in enumerate(cases):
            with self.subTest(index=index, value=str(value)[:60]):
                await self.post("/api/captains", value, 400)
        with self.assertRaisesRegex(ValueError, "outside"):
            self.owner.captains.create("one", outside, body(idempotency_key="outside-1"))
        with self.assertRaisesRegex(ValueError, "Model route"):
            self.owner.captains.create("one", self.repo, body(idempotency_key="bad-model-1",
                                                               model="unknown/model"))

    async def test_pool_missing_or_unconfigured_reports_off(self):
        for config, reason in (
                ({"version": 1, "projects": {}, "commands": {}, "providers": {}}, "not_configured"),
                ({"version": 1, "projects": {}, "commands": {}, "providers": {},
                  "coordinator_state_dir": str(self.root / "absent")}, "missing_pool")):
            owner = Workbench(self.root / "other-state", config, 18787, terminals=NoTerminals())
            capability = owner.captains.capability()
            self.assertFalse(capability["available"])
            self.assertEqual(capability["reason"], reason)
            self.assertEqual(owner.captains.summaries(), [])
            with self.assertRaises(ValueError):
                owner.captains.create("one", self.repo, body(idempotency_key="off-" + reason))

    async def test_empty_index_does_not_call_the_cli(self):
        with patch.object(self.owner.captains, "_invoke") as invoke:
            self.assertEqual(self.owner.captains.summaries(), [])
            invoke.assert_not_called()

    async def test_run_starts_one_driver_and_terminal_captain_is_not_driven(self):
        captain_id = (await self.post("/api/captains", body(), 201))["captain_id"]
        started, release, calls = asyncio.Event(), asyncio.Event(), []

        async def fake_drive(identifier, wait):
            calls.append((identifier, wait))
            started.set()
            await release.wait()

        self.owner.captains._driver_errors[captain_id] = "Stale driver error"
        with patch.object(self.owner.captains, "_drive", side_effect=fake_drive):
            running = await self.post(f"/api/captains/{captain_id}/run", {})
            self.assertTrue(running["driver_running"])
            self.assertNotIn("driver_error", running)
            await asyncio.wait_for(started.wait(), 2)
            again = await self.post(f"/api/captains/{captain_id}/run", {})
            self.assertTrue(again["driver_running"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], captain_id)
            self.assertGreaterEqual(calls[0][1], 30)
            release.set()
            await self.owner.captains.stop()

        await self.post(f"/api/captains/{captain_id}/cancel", {})
        with patch.object(self.owner.captains, "_drive") as drive:
            done = await self.post(f"/api/captains/{captain_id}/run", {})
            self.assertEqual(done["state"], "cancelled")
            self.assertFalse(done["driver_running"])
            drive.assert_not_called()

    async def test_captain_routes_require_session_and_csrf(self):
        client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await client.start_server()
        try:
            self.assertEqual((await client.get("/api/captains")).status, 403)
            self.assertEqual((await client.post("/api/captains", json=body())).status, 403)
            denied = await self.client.post("/api/captains", json=body(),
                                            headers={"Origin": self.headers["Origin"]})
            self.assertEqual(denied.status, 403)
            state = await (await self.client.get("/api/state")).json()
            allowed = await self.client.post("/api/captains", json=body(),
                                             headers={**self.headers, "X-CSRF-Token": state["csrf_token"]})
            self.assertEqual(allowed.status, 201)
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
