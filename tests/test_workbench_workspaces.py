"""Real Git and inert subprocess coverage for bounded worktree creation."""

import asyncio
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import workspaces


class WorktreeProcessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wb-worktree-", dir="/tmp")
        self.root = Path(self.temporary.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.target = self.root / "target"
        self.children = []

    async def asyncTearDown(self):
        for pid in self.children:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        self.temporary.cleanup()

    def fake_git(self, body):
        executable = self.root / "fake-git"
        executable.write_text("#!" + sys.executable + "\n" + body)
        executable.chmod(0o700)
        return mock.patch("workbench.workspaces.shutil.which", return_value=str(executable))

    async def wait_file(self, path):
        deadline = time.monotonic() + 4
        while True:
            try:
                value = path.read_text()
            except FileNotFoundError:
                value = ""
            if value.strip():
                return value
            if time.monotonic() > deadline:
                self.fail(f"Fixture did not create {path.name}")
            await asyncio.sleep(.01)

    async def assert_stopped(self, pid):
        # Reaped orphan children can briefly remain as zombies on Linux.
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            status = Path(f"/proc/{pid}/stat")
            if status.exists() and status.read_text().split()[2] == "Z":
                return
            await asyncio.sleep(.02)
        self.fail(f"Owned fixture process {pid} is still running")

    def child_fixture(self, *, leader_exits=False):
        marker = self.root / "child.pid"
        child = (f"import os,pathlib,time;path=pathlib.Path({str(marker)!r});"
                 "temporary=path.with_suffix('.tmp');temporary.write_text(str(os.getpid()));"
                 "temporary.replace(path);time.sleep(60)")
        body = (
            "import os,pathlib,subprocess,sys,time\n"
            f"subprocess.Popen([sys.executable,'-c',{child!r}])\n"
            f"while not pathlib.Path({str(marker)!r}).exists():time.sleep(.005)\n"
            "sys.stderr.write('fixture child holds stderr open\\n');sys.stderr.flush()\n"
            + ("sys.exit(0)\n" if leader_exits else "time.sleep(60)\n")
        )
        return marker, body

    async def test_success_cleans_descendant_without_waiting_for_stderr_eof(self):
        marker, body = self.child_fixture(leader_exits=True)
        started = time.monotonic()
        with self.fake_git(body):
            await asyncio.wait_for(workspaces.create_worktree(self.source, self.target, timeout=5), 3)
        pid = int(marker.read_text())
        self.children.append(pid)
        await self.assert_stopped(pid)
        self.assertLess(time.monotonic() - started, 3)

    async def test_timeout_kills_leader_and_descendant(self):
        marker, body = self.child_fixture()
        clock = {"now": 1000.0}
        # Control only the supervisor's clock; the event loop and fixture startup
        # use real time. Expire the budget after the child explicitly signals ready.
        with self.fake_git(body), mock.patch.object(
            workspaces, "time", SimpleNamespace(monotonic=lambda: clock["now"])
        ):
            request = asyncio.create_task(workspaces.create_worktree(self.source, self.target, timeout=30))
            try:
                pid = int(await self.wait_file(marker))
                self.children.append(pid)
                clock["now"] += 31
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    await asyncio.wait_for(request, 5)
            finally:
                if not request.done():
                    request.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await request
        await self.assert_stopped(pid)

    async def test_cancellation_kills_descendant_and_propagates(self):
        marker, body = self.child_fixture()
        with self.fake_git(body):
            request = asyncio.create_task(workspaces.create_worktree(self.source, self.target))
            pid = int(await self.wait_file(marker))
            self.children.append(pid)
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(request, 3)
        await self.assert_stopped(pid)

    async def test_cancellation_during_spawn_collects_and_closes_child(self):
        marker = self.root / "leader.pid"
        body = f"import os,pathlib,time\npathlib.Path({str(marker)!r}).write_text(str(os.getpid()))\ntime.sleep(60)\n"
        original = subprocess.Popen
        started = threading.Event()
        release = threading.Event()
        captured = {}

        def delayed_spawn(*args, **kwargs):
            captured["process"] = original(*args, **kwargs)
            started.set()
            release.wait(timeout=4)
            return captured["process"]

        with self.fake_git(body), mock.patch("workbench.workspaces.subprocess.Popen", side_effect=delayed_spawn):
            request = asyncio.create_task(workspaces.create_worktree(self.source, self.target))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, timeout=3))
                request.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(request, 3)
        self.assertIsNotNone(captured["process"].poll())
        self.assertTrue(captured["process"].stderr.closed)

    async def test_failure_keeps_only_bounded_stderr_tail(self):
        body = "import os,sys\nos.write(2,b'x'*65536+b'\\nLAST_ERROR');sys.exit(3)\n"
        with self.fake_git(body), self.assertRaises(RuntimeError) as caught:
            await workspaces.create_worktree(self.source, self.target, timeout=5)
        message = str(caught.exception)
        self.assertIn("LAST_ERROR", message)
        self.assertLessEqual(len(message.encode()), workspaces.MAX_STDERR_BYTES + 40)

    async def test_prompt_environment_is_minimal_and_noninteractive(self):
        output = self.root / "environment.json"
        body = f"import os,json,pathlib,sys\npathlib.Path({str(output)!r}).write_text(json.dumps({{'env':dict(os.environ),'args':sys.argv[1:]}}))\n"
        with self.fake_git(body), mock.patch.dict(os.environ, {"WORKTREE_SECRET_FIXTURE": "private"}):
            await workspaces.create_worktree(self.source, self.target)
        data = json.loads(output.read_text())
        self.assertNotIn("WORKTREE_SECRET_FIXTURE", data["env"])
        self.assertEqual(data["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(data["env"]["GCM_INTERACTIVE"], "never")
        self.assertIn("core.hooksPath=/dev/null", data["args"])
        self.assertEqual(data["args"][-3:], ["--", str(self.target), "HEAD"])

    async def test_invalid_timeout_never_spawns(self):
        for timeout in (0, -1, True, float("inf"), float("nan"), 3601, "30"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                await workspaces.create_worktree(self.source, self.target, timeout=timeout)


@unittest.skipUnless(shutil.which("git"), "real Git integration requires git")
class RealWorktreeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wb-git-", dir="/tmp")
        self.root = Path(self.temporary.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.target = self.root / "worktree with spaces;"
        self.git("init", "-q")
        (self.source / "fixture.txt").write_text("committed\n")
        self.git("add", "fixture.txt")
        self.git("-c", "commit.gpgsign=false", "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "fixture")

    async def asyncTearDown(self):
        self.temporary.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.source), *args], capture_output=True, check=True, text=True)

    async def test_real_git_creates_detached_head_and_never_runs_checkout_hook(self):
        marker = self.root / "hook-ran"
        hook = self.source / ".git/hooks/post-checkout"
        hook.write_text(f"#!{sys.executable}\nimport pathlib,sys\npathlib.Path({str(marker)!r}).write_text('ran')\nsys.exit(1)\n")
        hook.chmod(0o700)
        (self.source / "fixture.txt").write_text("uncommitted\n")
        await workspaces.create_worktree(self.source, self.target)
        self.assertEqual((self.target / "fixture.txt").read_text(), "committed\n")
        self.assertFalse(marker.exists())
        result = subprocess.run(["git", "-C", str(self.target), "symbolic-ref", "-q", "HEAD"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    async def test_existing_target_is_preserved_on_failure(self):
        self.target.mkdir()
        marker = self.target / "keep"
        marker.write_text("existing content")
        with self.assertRaisesRegex(RuntimeError, "Could not create Git worktree"):
            await workspaces.create_worktree(self.source, self.target)
        self.assertEqual(marker.read_text(), "existing content")


if __name__ == "__main__":
    unittest.main()
