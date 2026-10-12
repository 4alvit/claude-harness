"""Terminal registry tests and optional, isolated local tmux integration."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import select
import shlex
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest import mock
import fcntl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench.terminals import SessionNotFound, TerminalError, TerminalManager


class FakeTmux:
    def __init__(self):
        self.sessions = {}
        self.calls = []
        self.sockets = []
        self.inspect_error = None
        self.create_error = False

    def run(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        socket_path = argv[argv.index("-S") + 1]
        args = argv[argv.index("-f") + 2:]
        if args[0] == "-N":
            args = args[1:]
        code, output, error = 0, "", ""
        if args[0] == "new-session":
            if not Path(socket_path).exists():
                connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                connection.bind(socket_path)
                self.sockets.append(connection)
            if self.create_error:
                raise subprocess.TimeoutExpired(argv, 10)
            self.sessions[args[args.index("-s") + 1]] = True
        elif args[0] == "list-panes":
            if self.inspect_error:
                code, error = 1, self.inspect_error
            else:
                output = "".join(f"{name}\t{0 if running else 1}\n" for name, running in self.sessions.items())
        elif args[0] == "kill-session":
            self.sessions.pop(args[args.index("-t") + 1].removeprefix("="), None)
        else:
            raise AssertionError(f"Unexpected tmux call: {args}")
        return subprocess.CompletedProcess(argv, code, output, error)

    def close(self):
        for connection in self.sockets:
            connection.close()


class TerminalManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wb-t-", dir="/tmp")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / "project with spaces;"
        self.project.mkdir()
        self.projects = {"project": self.project}
        self.commands = {"shell": ["/bin/bash"]}
        self.fake = FakeTmux()
        self.addCleanup(self.fake.close)
        self.run_patch = mock.patch("workbench.terminals.subprocess.run", side_effect=self.fake.run)
        self.run_patch.start()
        self.addCleanup(self.run_patch.stop)
        self.manager = self.new_manager()

    def new_manager(self, **kwargs):
        manager = TerminalManager(self.root / "state", self.projects, self.commands, **kwargs)
        manager._tmux = "/fixture/tmux"
        return manager

    def test_restart_recovers_only_owned_sessions_and_does_not_relaunch(self):
        terminal = self.manager.create("project")
        self.fake.sessions["unrelated-session"] = True
        self.fake.sessions["wb-" + "f" * 32 + "-" + "a" * 32] = True
        restarted = self.new_manager()
        self.assertEqual(restarted.list(), [terminal])
        self.assertEqual(sum("new-session" in argv for argv, _ in self.fake.calls), 1)
        restarted.close(terminal["id"])
        self.assertEqual(restarted.list(), [])
        self.assertIn("unrelated-session", self.fake.sessions)
        with self.assertRaises(SessionNotFound):
            restarted.close(terminal["id"])

    def test_exited_missing_session_is_never_recreated_or_resurrected(self):
        terminal = self.manager.create("project")
        name = self.manager._name(terminal["id"])
        del self.fake.sessions[name]
        restarted = self.new_manager()
        self.assertEqual(restarted.list()[0]["state"], "exited")
        self.fake.sessions[name] = True
        self.assertEqual(restarted.list()[0]["state"], "exited")
        with self.assertRaisesRegex(TerminalError, "exited"):
            restarted.attach(terminal["id"])
        self.assertEqual(sum("new-session" in argv for argv, _ in self.fake.calls), 1)

    def test_dead_pane_counts_toward_limit_until_closed(self):
        manager = self.new_manager(max_sessions=1)
        terminal = manager.create("project")
        self.fake.sessions[manager._name(terminal["id"])] = False
        self.assertEqual(manager.list()[0]["state"], "exited")
        with self.assertRaisesRegex(TerminalError, "limit"):
            manager.create("project")
        manager.close(terminal["id"])
        self.assertEqual(manager.create("project")["state"], "running")

    def test_concurrent_managers_share_session_limit(self):
        managers = [self.new_manager(max_sessions=2) for _ in range(4)]

        def create(index):
            try:
                return managers[index % 4].create("project")
            except TerminalError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(create, range(8)))
        self.assertEqual(sum(item is not None for item in results), 2)
        self.assertEqual(len(self.manager.list()), 2)

    def test_dynamic_project_registration_is_visible(self):
        new_project = self.root / "new-project"
        new_project.mkdir()
        self.projects["worktree"] = new_project
        self.assertEqual(self.manager.create("worktree")["project_id"], "worktree")

    def test_identifiers_paths_and_commands_are_validated(self):
        for project_id in ("../project", "project; kill-server", "", "missing", 1):
            with self.subTest(project_id=project_id), self.assertRaises(ValueError):
                self.manager.create(project_id)
        for command_id in ("../shell", "shell; kill-server", "missing", None):
            with self.subTest(command_id=command_id), self.assertRaises(ValueError):
                self.manager.create("project", command_id)
        for session_id in ("*", "=other", "a" * 31, None):
            with self.subTest(session_id=session_id), self.assertRaises(ValueError):
                self.manager.close(session_id)
        for path in (Path("relative"), self.root / "absent", self.root / "state" / "terminals" / "tmux.conf"):
            self.projects["bad"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.manager.create("bad")
        self.assertEqual(self.fake.calls, [])
        for argv in (["/bin/bash", "-c", "bad"], ["/bin/sh"], ["/bin/bash\0"], "bash", []):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                TerminalManager(self.root / "other", self.projects, {"shell": argv})

    def test_shell_quoting_and_minimal_environment(self):
        arguments = [sys.executable, "-c", "print('safe')", "$(touch /tmp/not-executed)", ";", "a\nb"]
        self.commands["tool"] = arguments
        with mock.patch.dict(os.environ, {"SECRET_FIXTURE_TOKEN": "private", "SSH_AUTH_SOCK": "/private/socket"}):
            manager = self.new_manager()
            terminal = manager.create("project", "tool")
        argv, kwargs = next((argv, kwargs) for argv, kwargs in self.fake.calls if "new-session" in argv)
        self.assertEqual(shlex.split(argv[-1]), ["exec", *arguments])
        self.assertTrue(argv[argv.index("-c") + 1].endswith("\\;"))
        self.assertEqual(set(kwargs["env"]), {"PATH", "HOME", "USER", "TERM", "LANG"})
        self.assertFalse(kwargs.get("shell", False))
        self.assertEqual(set(terminal), {"id", "project_id", "command_id", "created_at", "state"})
        self.assertNotIn("SECRET_FIXTURE_TOKEN", json.dumps(manager.list()))

    def test_private_state_and_symlink_rejection(self):
        self.assertEqual(stat.S_IMODE((self.root / "state").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.manager.state_dir.stat().st_mode), 0o700)
        for name in ("tmux.conf", "sessions.sqlite3", "manager.lock"):
            self.assertEqual(stat.S_IMODE((self.manager.state_dir / name).stat().st_mode), 0o600)
        link = self.root / "state-link"
        link.symlink_to(self.root / "state", target_is_directory=True)
        with self.assertRaises(TerminalError):
            TerminalManager(link, self.projects, self.commands)
        self.manager.socket_path.symlink_to(self.root / "absent")
        with self.assertRaises(TerminalError):
            self.manager.create("project")

    def test_operational_inspection_error_does_not_mark_sessions_exited(self):
        terminal = self.manager.create("project")
        self.fake.inspect_error = "permission denied"
        with self.assertRaises(TerminalError):
            self.manager.list()
        self.fake.inspect_error = None
        self.assertEqual(self.manager.list(), [terminal])

    def test_uncertain_create_is_reconciled_without_replay(self):
        self.fake.create_error = True
        with self.assertRaises(TerminalError):
            self.manager.create("project")
        with closing(sqlite3.connect(self.manager._db_path)) as db, db:
            pending_id = db.execute("SELECT id FROM sessions").fetchone()[0]
        self.fake.sessions[self.manager._name(pending_id)] = True
        self.assertEqual(self.new_manager().list()[0]["state"], "running")
        self.assertEqual(sum("new-session" in argv for argv, _ in self.fake.calls), 1)

    def test_attach_uses_own_exact_session_and_returns_nonblocking_pty(self):
        terminal = self.manager.create("project")
        with mock.patch("workbench.terminals.subprocess.Popen") as popen:
            fd, process = self.manager.attach(terminal["id"])
        self.addCleanup(os.close, fd)
        self.assertIs(process, popen.return_value)
        self.assertFalse(os.get_blocking(fd))
        args, kwargs = popen.call_args
        self.assertEqual(args[0][-1], "=" + self.manager._name(terminal["id"]))
        self.assertIn("-N", args[0])
        self.assertIn("-E", args[0])
        self.assertTrue(kwargs["start_new_session"])
        self.assertNotIn("preexec_fn", kwargs)
        self.manager.resize(fd, 94, 27)
        size = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
        self.assertEqual(size[:2], (27, 94))
        for cols, rows in ((1, 10), (501, 10), (10, 0), (10, 301), (True, 10), (10, 1.5)):
            with self.subTest(cols=cols, rows=rows), self.assertRaises(ValueError):
                self.manager.resize(fd, cols, rows)


@unittest.skipUnless(shutil.which("tmux"), "optional real tmux integration requires tmux")
class RealTerminalManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wb-real-", dir="/tmp")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / "project with spaces;"
        self.project.mkdir()
        self.projects = {"p": self.project}
        self.commands = {"shell": ["/bin/bash", "-i"]}
        self.manager = TerminalManager(self.root / "state", self.projects, self.commands)
        self.addCleanup(self.clean_sessions)

    def clean_sessions(self):
        # Scope cleanup to this test's socket, which never owns user sessions.
        subprocess.run([shutil.which("tmux"), "-S", str(self.manager.socket_path), "kill-server"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def attach(self, manager, session_id):
        fd, client = manager.attach(session_id)

        def close():
            os.close(fd)
            client.terminate()
            client.wait(timeout=3)

        self.addCleanup(close)
        return fd, client

    def read_until(self, fd, token, timeout=6):
        output = b""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                output += chunk
                if token in output:
                    return output
        self.fail(f"Terminal did not produce {token!r}; output was {output[-2000:]!r}")

    def test_pty_roundtrip_restart_detach_and_explicit_close(self):
        terminal = self.manager.create("p")
        fd, first_client = self.attach(self.manager, terminal["id"])
        # Avoid matching command echo: the marker is assembled by printf.
        os.write(fd, b"printf 'WORKBENCH_%s\\n' READY\r")
        self.read_until(fd, b"WORKBENCH_READY")
        first_client.terminate()
        first_client.wait(timeout=3)
        restarted = TerminalManager(self.root / "state", self.projects, self.commands)
        self.assertEqual(restarted.list(), [terminal])
        second_fd, _ = self.attach(restarted, terminal["id"])
        restarted.resize(second_fd, 91, 29)
        os.write(second_fd, b"printf 'REATTACHED_%s\\n' OK; pwd\r")
        output = self.read_until(second_fd, b"REATTACHED_OK")
        if str(self.project).encode() not in output:
            self.read_until(second_fd, str(self.project).encode())
        restarted.close(terminal["id"])
        self.assertEqual(restarted.list(), [])

    def test_fast_exit_is_retained_and_environment_is_not_inherited(self):
        output = self.project / "environment.json"
        literal = "$(touch SHOULD_NOT_EXIST); 'quoted'\nnext"
        self.commands["fixture"] = [
            sys.executable, "-c",
            "import json,os,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps({'env':dict(os.environ),'arg':sys.argv[2]}))",
            str(output), literal,
        ]
        with mock.patch.dict(os.environ, {"SECRET_FIXTURE_TOKEN": "private", "SSH_AUTH_SOCK": "/private/socket"}):
            manager = TerminalManager(self.root / "state", self.projects, self.commands)
            terminal = manager.create("p", "fixture")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and manager.list()[0]["state"] != "exited":
            time.sleep(.025)
        self.assertEqual(manager.list()[0]["state"], "exited")
        payload = json.loads(output.read_text())
        self.assertEqual(payload["arg"], literal)
        self.assertNotIn("SECRET_FIXTURE_TOKEN", payload["env"])
        self.assertNotIn("SSH_AUTH_SOCK", payload["env"])
        self.assertFalse((self.project / "SHOULD_NOT_EXIST").exists())
        self.assertEqual(payload["env"]["PWD"], str(self.project.resolve()))
        with self.assertRaisesRegex(TerminalError, "exited"):
            manager.attach(terminal["id"])
        manager.close(terminal["id"])
        self.assertEqual(manager.list(), [])


if __name__ == "__main__":
    unittest.main()
