"""Offline evidence binding, inert artifact delivery, and operation parity."""
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer
from lib.run_reports import prepare_run, store_report
from workbench.artifacts import artifact_view, result_view
from workbench.jobs import policy_hash
from workbench.operations import ReadOnlyJobs, build_registry
from workbench.server import Workbench
import test_workbench_server as fixtures

ROOT = Path(__file__).resolve().parents[1]


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.run_id = "20261009T010203Z-1234abcd"
        self.run = self.root / ".runs" / self.run_id
        self.run.mkdir(parents=True, mode=0o700)
        self.artifacts = self.run / "artifacts"
        self.artifacts.mkdir()
        (self.root / "bin").mkdir()
        (self.root / "bin/harness").touch()
        self.provider = {"argv": [str(self.root / "bin/harness"), "run"], "prompt_style": "fcc", "cost_class": "free"}
        self.providers = {"fcc": self.provider}
        self.job = {"id": "job-fixture", "status": "completed", "task": "Inspect fixture",
                    "provider_id": "fcc", "workdir": str(self.root), "independently_accepted": False,
                    "provider_policy_sha256": policy_hash(self.provider)}
        status = {"run_id": self.run_id, "status": "completed", "workdir": str(self.root), "report_source": "report_result"}
        self.job["stdout"] = json.dumps(status)
        (self.run / "status.json").write_text(json.dumps(status))
        (self.run / "status.json").chmod(0o600)
        (self.run / "task.md").write_text(self.job["task"])
        prepare_run(self.run, self.run_id)
        store_report(self.run, {"outcome": "succeeded", "summary": "Fixture verified",
            "evidence": ["Read exact fixture bytes"], "changes": [], "blockers": []})
        (self.artifacts / "hello.txt").write_text("Hello fixture")

    def tearDown(self):
        self.tmp.cleanup()

    def test_verified_report_content_and_explicit_acceptance(self):
        registry = build_registry(type("Jobs", (), {"get": lambda _, job_id: self.job})(), self.providers)
        result = registry.execute("workbench.job.result", {"job_id": self.job["id"]})
        self.assertEqual(result["report"]["summary"], "Fixture verified")
        self.assertFalse(result["independently_accepted"])
        artifact = registry.execute("workbench.artifact.read", {"job_id": self.job["id"], "artifact_id": result["artifacts"][0]["id"]})
        self.assertEqual(base64.b64decode(artifact["data"]), b"Hello fixture")
        self.assertEqual(artifact["encoding"], "base64")
        with self.assertRaises(ValueError):
            registry.execute("workbench.job.result", {"job_id": self.job["id"], "path": "/etc/passwd"})

    def test_binding_rejects_wrong_job_policy_workdir_and_task(self):
        for change in ({"status": "running"}, {"task": "Other task"}, {"workdir": "/elsewhere"},
                       {"provider_policy_sha256": "0" * 64}, {"stdout": '{"run_id":"../private"}'}):
            with self.subTest(change=change):
                result = result_view({**self.job, **change}, self.providers)
                self.assertEqual(result["artifacts"], [])
                self.assertIsNone(result["report"])
                self.assertTrue(result["notices"])

    def test_changed_content_requires_refresh(self):
        identity = result_view(self.job, self.providers)["artifacts"][0]["id"]
        (self.artifacts / "hello.txt").write_text("Replacement")
        with self.assertRaisesRegex(ValueError, "changed"):
            artifact_view(self.job, self.providers, identity)

    def test_symlinks_hardlinks_fifo_and_oversized_files_are_not_delivered(self):
        secret = self.root / "secret.txt"
        secret.write_text("private value")
        (self.artifacts / "symbolic.txt").symlink_to(secret)
        os.link(secret, self.artifacts / "hard.txt")
        os.mkfifo(self.artifacts / "fifo.txt")
        with (self.artifacts / "large.txt").open("wb") as stream:
            stream.truncate(2 * 1024 * 1024 + 1)
        result = result_view(self.job, self.providers)
        self.assertEqual([x["name"] for x in result["artifacts"]], ["hello.txt"])
        self.assertTrue(result["artifacts_truncated"])
        self.assertNotIn("private value", json.dumps(result))

    def test_active_formats_are_downloads_and_count_is_bounded(self):
        for name in ("active.html", "active.svg"):
            (self.artifacts / name).write_text("<script>untrusted()</script>")
        result = result_view(self.job, self.providers)
        for row in result["artifacts"]:
            if row["name"].startswith("active"):
                self.assertEqual(row["preview_kind"], "download")
                self.assertEqual(row["media_type"], "application/octet-stream")
        for index in range(140):
            (self.artifacts / f"many-{index}.txt").touch()
        result = result_view(self.job, self.providers)
        self.assertLessEqual(len(result["artifacts"]), 32)
        self.assertTrue(result["artifacts_truncated"])

    def test_broken_report_does_not_hide_valid_artifacts(self):
        (self.run / "worker-report.json").write_text("{}")
        result = result_view(self.job, self.providers)
        self.assertIsNone(result["report"])
        self.assertEqual(len(result["artifacts"]), 1)

    def test_cli_discovery_is_side_effect_free_and_execution_is_read_only(self):
        state = self.root / "state"
        cli = [sys.executable, str(ROOT / "bin/workbench-operations"), "--state-dir", str(state)]
        result = subprocess.run([*cli, "list"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout), build_registry().list())
        self.assertFalse(state.exists())
        (state / "jobs").mkdir(parents=True)
        dbpath = state / "jobs/jobs.sqlite3"
        with closing(sqlite3.connect(dbpath)) as db:
            db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, data TEXT)")
            db.execute("INSERT INTO jobs VALUES (?,?)", (self.job["id"], json.dumps(self.job)))
            db.commit()
        config = {"version": 1, "projects": {"fixture": {"path": str(self.root)}}, "commands": {}, "providers": self.providers}
        (state / "config.json").write_text(json.dumps(config))
        payload = self.root / "input.json"
        payload.write_text(json.dumps({"job_id": self.job["id"]}))
        before = dbpath.read_bytes()
        result = subprocess.run([*cli, "execute", "workbench.job.result", "--input-file", str(payload)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout), result_view(self.job, self.providers))
        self.assertEqual(dbpath.read_bytes(), before)
        self.assertEqual(ReadOnlyJobs(state).get(self.job["id"]), self.job)
        nested = subprocess.run([*cli, "list"], env={**os.environ, "HARNESS_RUN_DIR": str(self.run)}, capture_output=True, text=True)
        self.assertNotEqual(nested.returncode, 0)

    def test_maximum_raw_control_output_remains_readable(self):
        job = {**self.job, "stdout": "\x00" * (256 * 1024), "stderr": "\x01" * (256 * 1024)}
        registry = build_registry(type("Jobs", (), {"get": lambda _, job_id: job})(), self.providers)
        value = registry.execute("workbench.job.inspect", {"job_id": job["id"]})
        self.assertEqual(value["output"], job["stdout"] + "\n" + job["stderr"])
        state = self.root / "state"
        (state / "jobs").mkdir(parents=True)
        with closing(sqlite3.connect(state / "jobs/jobs.sqlite3")) as db:
            db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, data TEXT)")
            db.execute("INSERT INTO jobs VALUES (?,?)", (job["id"], json.dumps(job)))
            db.commit()
        self.assertEqual(ReadOnlyJobs(state).get(job["id"]), job)


class OperationsHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        config = {"projects": {"demo": {"path": str(self.root)}}, "commands": {},
                  "providers": {"fixture": {"argv": ["/bin/echo"], "cost_class": "free"}}}
        self.owner = Workbench(self.root / "state", config, 18787, terminals=fixtures.FakeTerminals(), jobs=fixtures.FakeJobs())
        self.client = TestClient(TestServer(self.owner.application()), cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.port = self.client.port

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def test_auth_csrf_strict_input_and_http_registry_parity(self):
        self.assertEqual((await self.client.get("/api/operations")).status, 401)
        self.assertEqual((await self.client.get("/api/jobs/j1/result")).status, 401)
        await self.client.post("/api/login", json={"token": self.owner.token})
        state = await (await self.client.get("/api/state")).json()
        listing = await (await self.client.get("/api/operations")).json()
        self.assertEqual(listing, self.owner.operations.list())
        self.assertEqual((await self.client.post("/api/operations/workbench.job.inspect", json={"job_id": "j1"})).status, 403)
        headers = {"X-CSRF-Token": state["csrf_token"]}
        response = await self.client.post("/api/operations/workbench.job.inspect", json={"job_id": "j1"}, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), await (await self.client.get("/api/jobs/j1")).json())
        response = await self.client.post("/api/operations/workbench.job.inspect", data='{"job_id":"j1","job_id":"j2"}', headers=headers)
        self.assertEqual(response.status, 400)
        self.assertEqual((await self.client.get("/api/operations?path=secret")).status, 400)
        result = await (await self.client.get("/api/jobs/j1/result")).json()
        self.assertIsNone(result["report"])
        self.assertTrue(result["notices"])
        self.owner.jobs.get = lambda _: {"id": "j1", "status": "completed", "stdout": "before\x00after"}
        response = await self.client.get("/api/jobs/j1")
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["output"], "before\x00after")

    async def test_only_manifest_build_assets_are_served(self):
        dist = self.root / "workbench/ui/dist"
        dist.mkdir(parents=True)
        (dist / "chunk-approved.js").write_text("approved")
        (dist / "chunk-unlisted.js").write_text("unlisted")
        (dist / "asset-manifest.json").write_text(json.dumps({"version": 1, "assets": ["chunk-approved.js"]}))
        with patch("workbench.server.ROOT", self.root):
            self.assertEqual((await self.client.get("/chunk-approved.js")).status, 200)
            self.assertEqual((await self.client.get("/chunk-unlisted.js")).status, 404)
            self.assertEqual((await self.client.get("/asset-manifest.json")).status, 404)

    async def test_authenticated_artifact_bytes_are_inert_and_content_bound(self):
        fixture = ArtifactTests()
        fixture.setUp()
        try:
            (fixture.artifacts / "active.html").write_text("<script>untrusted()</script>")
            jobs = type("Jobs", (), {"get": lambda _, job_id: fixture.job})()
            self.owner.operations = build_registry(jobs, fixture.providers)
            await self.client.post("/api/login", json={"token": self.owner.token})
            result = await (await self.client.get("/api/jobs/job-fixture/result")).json()
            item = next(x for x in result["artifacts"] if x["name"] == "active.html")
            url = "/api/jobs/job-fixture/artifacts/" + item["id"]
            response = await self.client.get(url)
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.read(), b"<script>untrusted()</script>")
            self.assertEqual(response.headers["Content-Type"], "application/octet-stream")
            self.assertTrue(response.headers["Content-Disposition"].startswith("attachment;"))
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            (fixture.artifacts / "active.html").write_text("replacement")
            self.assertEqual((await self.client.get(url)).status, 400)
            self.client.session.cookie_jar.clear()
            self.assertEqual((await self.client.get(url)).status, 401)
        finally:
            fixture.tearDown()
