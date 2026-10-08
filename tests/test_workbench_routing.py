"""VM/host routing, cancellation uncertainty and HTTP integration boundaries."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from lib.run_reports import prepare_run, store_report
from workbench.execution import ExecutionRouter
from workbench.jobs import JobManager
from workbench.results import read_result
from workbench.server import Workbench


class FakeEnvironments:
    def __init__(self, root):
        self.root = root
        self.lima_home = root / "lima"
        self.row = {"id": "env-123456789abc", "project_id": "env-123456789abc", "name": "Guest",
                    "path": str(root), "guest_path": "/home/workbench/workspace", "status": "running",
                    "provisioned": True}
        self.confirmed = True
        self.cancelled = []
        self.received = None

    def list(self):
        return [dict(self.row)]

    def project(self, key):
        if key != self.row["id"]:
            raise ValueError("Unknown environment")
        return {**self.row, "environment_id": key}

    def _ready(self, key):
        self.project(key)
        if self.row["status"] != "running":
            raise ValueError("Guest stopped")

    def capability(self):
        return {"available": True}

    def host_environment(self):
        return {"PATH": "/usr/bin:/bin"}

    def execution_argv(self, key, job, argv, env, timeout):
        self.received = (key, job, argv, env, timeout)
        return [sys.executable, "-c", "print('guest fixture complete')"]

    def terminal_argv(self, key):
        self._ready(key)
        return ["/usr/bin/true"]

    def cancel(self, key, job):
        self.cancelled.append((key, job))
        return self.confirmed

    def status(self, key):
        self.project(key)
        return dict(self.row)

    def stop(self, key):
        self.project(key)
        self.row["status"] = "stopped"

    def start(self, key):
        raise ValueError("Operation lease belongs to another owner")

    def _change(self, key, **changes):
        self.project(key)
        self.row.update(changes)

    def reserve(self, source, name, *, idempotency_key=None):
        return dict(self.row)

    def read_file(self, key, path):
        self._ready(key)
        return b"<script>not executed</script>"


class NoTerminals:
    def list(self):
        return []


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.envs = FakeEnvironments(self.root)
        self.guest = self.envs.row["id"]
        self.router = ExecutionRouter(self.envs, {"host": {}, self.guest: {"environment_id": self.guest}})
        self.providers = {"vm-opencode": {"argv": ["/guest/opencode", "run"], "cost_class": "free", "prompt_style": "opencode"},
                          "host": {"argv": [sys.executable, "-c", "print('host')"], "cost_class": "free"}}
        self.jobs = JobManager(self.root / "jobs", {"host": self.root, self.guest: self.root}, self.providers, executor=self.router)
        await self.jobs.start()

    async def asyncTearDown(self):
        await self.jobs.stop()
        self.temp.cleanup()

    async def finish(self, job):
        for _ in range(200):
            row = self.jobs.get(job["id"])
            if row["status"] not in {"queued", "running"}:
                return row
            await asyncio.sleep(.02)
        self.fail("Job did not finish")

    async def test_cross_boundary_routes_and_stopped_guest_rejected_before_dispatch(self):
        for project, provider in [("host", "vm-opencode"), (self.guest, "host")]:
            with self.assertRaises(ValueError):
                await self.jobs.submit(project, provider, "test")
        self.envs.row["status"] = "stopped"
        with self.assertRaises(ValueError):
            await self.jobs.submit(self.guest, "vm-opencode", "test")
        self.assertEqual(self.jobs.list(), [])

    async def test_guest_receives_literal_prompt_no_host_env_and_cleanup_confirmation(self):
        task = "--literal task $(no execution)"
        row = await self.finish(await self.jobs.submit(self.guest, "vm-opencode", task, timeout_seconds=2.5))
        self.assertEqual(row["status"], "completed")
        self.assertEqual(self.envs.received[2], ["/guest/opencode", "run", "--", task])
        self.assertEqual(self.envs.received[3], {})
        self.assertEqual(self.envs.received[4], 3)
        self.assertEqual(self.envs.cancelled, [(self.guest, row["id"])])

    async def test_local_exit_cannot_mask_unconfirmed_guest_termination(self):
        self.envs.confirmed = False
        row = await self.finish(await self.jobs.submit(self.guest, "vm-opencode", "test"))
        self.assertEqual(row["status"], "uncertain")
        self.assertEqual(row["error_code"], "termination_unconfirmed")
        later = await self.jobs.submit(self.guest, "vm-opencode", "later")
        await asyncio.sleep(.1)
        self.assertEqual(self.jobs.get(later["id"])["status"], "queued")
        await self.jobs.cancel(later["id"])

    async def test_terminal_and_operation_gates(self):
        with self.assertRaises(ValueError):
            self.router.terminal(self.guest, "fcc")
        self.assertIsNone(self.router.terminal("host", "shell"))
        self.assertIn("LIMA_HOME=" + str(self.envs.lima_home), self.router.terminal(self.guest, "shell"))
        self.router.busy.add(self.guest)
        with self.assertRaises(ValueError):
            self.router.terminal(self.guest, "shell")
        with self.assertRaises(ValueError):
            await self.jobs.submit(self.guest, "vm-opencode", "test")

    async def test_idempotent_recovery_does_not_require_running_vm(self):
        row = await self.finish(await self.jobs.submit(self.guest, "vm-opencode", "test", idempotency_key="recover"))
        self.envs.row["status"] = "stopped"
        recovered = await self.jobs.submit(self.guest, "vm-opencode", "test", idempotency_key="recover")
        self.assertEqual(row["id"], recovered["id"])
        with self.assertRaises(ValueError):
            await self.jobs.submit(self.guest, "vm-opencode", "test", idempotency_key="new")


class ResultReaderTests(unittest.TestCase):
    def test_fcc_reader_uses_trusted_root_and_validates_integrity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            executable = root / "bin" / "harness"
            executable.parent.mkdir()
            executable.touch()
            run_id = "20261008T010203Z-12345678"
            run = root / ".runs" / run_id
            run.mkdir(parents=True, mode=0o700)
            prepare_run(run, run_id)
            store_report(run, {"outcome": "succeeded", "summary": "bounded summary", "evidence": ["fixture"], "changes": [], "blockers": []})
            providers = {"fcc": {"argv": [str(executable)], "prompt_style": "fcc"}}
            payload = {"run_id": run_id, "status": "completed", "task_outcome": "succeeded", "report_source": "report_result",
                       "artifact_directory": "/untrusted/not-followed"}
            job = {"provider_id": "fcc", "status": "completed", "stdout": json.dumps(payload)}
            self.assertEqual(read_result(job, providers), "bounded summary")
            report = run / "worker-report.json"
            report.write_text(report.read_text().replace("bounded summary", "tampered summary"))
            with self.assertRaises(ValueError):
                read_result(job, providers)
            payload["run_id"] = "../../escape"
            job["stdout"] = json.dumps(payload)
            with self.assertRaises(ValueError):
                read_result(job, providers)


class PlanHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.envs = FakeEnvironments(self.root)
        code = "import json,sys;print(json.dumps({'title':'One step','steps':[{'id':'check','title':'Check','task':'Check fixture','depends_on':[],'acceptance':'Fixture checked'}]}) if 'Prepare a plan only.' in sys.argv[-1] else 'Fixture checked')"
        cfg = {"projects": {"host": {"path": str(self.root)}}, "commands": {},
               "providers": {"fixture": {"argv": [sys.executable, "-c", code], "cost_class": "free"}}}
        self.owner = Workbench(self.root / "state", cfg, 18787, terminals=NoTerminals(), environments=self.envs)
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port
        await self.client.post("/api/login", json={"token": self.owner.token})
        self.state = await (await self.client.get("/api/state")).json()
        self.headers = {"X-CSRF-Token": self.state["csrf_token"]}

    async def asyncTearDown(self):
        await self.client.close()
        self.temp.cleanup()

    async def wait_status(self, key, status):
        for _ in range(100):
            row = await (await self.client.get("/api/plans/" + key)).json()
            if row["status"] == status:
                return row
            await asyncio.sleep(.03)
        self.fail(str(row))

    async def test_authenticated_proposal_run_review_and_accept(self):
        payload = {"project_id": "host", "provider_id": "fixture", "objective": "Check the fixture", "idempotency_key": "one"}
        self.assertEqual((await self.client.post("/api/plans", json=payload)).status, 403)
        response = await self.client.post("/api/plans", json=payload, headers=self.headers)
        self.assertEqual(response.status, 202)
        row = await response.json()
        repeated = await (await self.client.post("/api/plans", json=payload, headers=self.headers)).json()
        self.assertEqual(row["id"], repeated["id"])
        ready = await self.wait_status(row["id"], "ready")
        self.assertIsNone(ready["steps"][0]["job_id"])
        uri = "/api/plans/" + row["id"]
        self.assertEqual((await self.client.post(uri + "/accept", headers=self.headers)).status, 400)
        self.assertEqual((await self.client.post(uri + "/run", headers=self.headers)).status, 200)
        done = await self.wait_status(row["id"], "needs_review")
        self.assertFalse(done["independently_accepted"])
        accepted = await (await self.client.post(uri + "/accept", headers=self.headers)).json()
        self.assertTrue(accepted["independently_accepted"])

    async def test_vm_routing_and_power_api_guards(self):
        guest = self.envs.row["id"]
        self.assertEqual(next(x for x in self.state["projects"] if x["id"] == guest)["isolation"], "virtual-machine")
        response = await self.client.post("/api/jobs", headers=self.headers,
            json={"project_id": guest, "provider_id": "fixture", "task": "test"})
        self.assertEqual(response.status, 400)
        response = await self.client.post("/api/plans", headers=self.headers,
            json={"project_id": guest, "provider_id": "fixture", "objective": "test"})
        self.assertEqual(response.status, 400)
        self.owner.jobs._jobs["uncertain"] = {"id": "uncertain", "status": "uncertain", "project_id": guest, "created_at": 1}
        response = await self.client.post("/api/environments/" + guest + "/stop", headers=self.headers)
        self.assertEqual(response.status, 400)
        self.owner.jobs._jobs.pop("uncertain")
        response = await self.client.get("/api/environments/" + guest + "/file?path=result.txt")
        self.assertEqual((await response.json())["text"], "<script>not executed</script>")

    async def test_failed_power_action_is_visible_and_unprovisioned_start_rejected(self):
        uri = "/api/environments/" + self.envs.row["id"] + "/start"
        self.envs.row.update(status="error", provisioned=False)
        self.assertEqual((await self.client.post(uri, headers=self.headers)).status, 400)
        self.envs.row.update(status="stopped", provisioned=True)
        self.assertEqual((await self.client.post(uri, headers=self.headers)).status, 202)
        await asyncio.gather(*list(self.owner.environment_tasks.values()))
        self.assertIn("another owner", self.envs.row["last_operation_error"])
        self.assertEqual(self.envs.row["status"], "stopped")

    async def test_full_project_list_still_allows_vm_request_recovery(self):
        for i in range(30):
            self.owner.projects[str(i)] = self.root
        self.envs.row["idempotency_key"] = "existing"
        response = await self.client.post("/api/environments", headers=self.headers,
            json={"source_id": "host", "name": "Guest", "idempotency_key": "existing"})
        self.assertEqual(response.status, 202)
        self.assertEqual((await response.json())["id"], self.envs.row["id"])


if __name__ == "__main__":
    unittest.main()
