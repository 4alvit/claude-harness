"""Persistent terminals for the local, single-owner workbench.

This is not a sandbox: terminal commands have the owner's host privileges.
Only the named, server-configured argv may start a terminal. Shell startup files
and the commands themselves may load the owner's normal credentials.

The manager owns a private tmux socket and a small SQLite registry. It never
restarts a missing command, and has no shutdown method that kills sessions.
An attachment's caller owns the returned nonblocking PTY fd and Popen client;
closing the fd and terminating/reaping that client leaves the tmux session alive.
Exited entries count toward max_sessions until explicitly closed.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import pty
import pwd
import re
import shlex
import shutil
import sqlite3
import stat
import struct
import subprocess
import sys
import termios
import threading
import uuid


_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_SESSION_ID = re.compile(r"[0-9a-f]{32}\Z")
_CONFIG = """set-option -g default-shell /bin/sh
set-option -g default-terminal xterm-256color
set-option -g update-environment ''
set-option -g destroy-unattached off
set-option -g remain-on-exit on
set-option -g history-limit 10000
set-option -g status off
"""
# Acquire a controlling terminal after setsid without preexec_fn in a threaded
# HTTP process. This interpreter is immediately replaced with the tmux client.
_ATTACH_BOOTSTRAP = (
    "import fcntl,os,sys,termios;"
    "fcntl.ioctl(0,termios.TIOCSCTTY,0);"
    "os.execv(sys.argv[1],sys.argv[1:])"
)


class TerminalError(RuntimeError):
    """A terminal operation could not complete safely."""


class SessionNotFound(ValueError):
    """The supplied session does not belong to this manager."""


def _identifier(value: str, kind: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"Invalid {kind} ID")
    return value


def _private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    details = path.lstat()
    if not stat.S_ISDIR(details.st_mode) or details.st_uid != os.getuid():
        raise TerminalError("Terminal state directory must be an owner-owned directory")
    path.chmod(0o700)


def _private_file(path: Path) -> int:
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    details = os.fstat(fd)
    if (not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid()
            or details.st_nlink != 1):
        os.close(fd)
        raise TerminalError("Terminal state file must be an owner-owned regular file")
    os.fchmod(fd, 0o600)
    return fd


def _tmux_argument(value: str) -> str:
    # tmux interprets an unescaped trailing semicolon as a command separator,
    # even when it arrived as one subprocess argv element (e.g. a directory).
    return value[:-1] + "\\;" if value.endswith(";") else value


class TerminalManager:
    def __init__(self, state_dir: Path, projects: dict[str, Path],
                 commands: dict[str, list[str]], max_sessions: int = 12, *, command_resolver=None):
        if (isinstance(max_sessions, bool) or not isinstance(max_sessions, int)
                or not 1 <= max_sessions <= 100):
            raise ValueError("max_sessions must be between 1 and 100")
        self.projects = projects  # Worktree projects can be registered at runtime.
        self.command_resolver = command_resolver
        self.commands = {}
        for command_id, argv in commands.items():
            _identifier(command_id, "command")
            if (not isinstance(argv, list) or not argv or len(argv) > 128
                    or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
                    or not argv[0] or sum(map(len, argv)) > 65536):
                raise ValueError("Terminal commands must be nonempty, bounded argv lists")
            if command_id == "shell" and (
                argv[0] not in ("/bin/bash", "/bin/zsh")
                or any(arg not in ("-l", "-i", "-il", "-li") for arg in argv[1:])
            ):
                raise ValueError("Shell must be /bin/bash or /bin/zsh with interactive/login flags")
            if "/" in argv[0] and not Path(argv[0]).is_absolute():
                raise ValueError("Command executables must be absolute paths or names on PATH")
            self.commands[command_id] = list(argv)
        self.max_sessions = max_sessions
        self._thread_lock = threading.RLock()
        root = Path(state_dir).expanduser().absolute()
        _private_directory(root)
        self.state_dir = root.resolve() / "terminals"
        _private_directory(self.state_dir)
        self.socket_path = self.state_dir / "tmux.sock"
        if len(os.fsencode(self.socket_path)) > 103:
            raise ValueError("Terminal state path is too long for a Unix socket; use a shorter state directory")
        self._db_path = self.state_dir / "sessions.sqlite3"
        self._lock_path = self.state_dir / "manager.lock"
        self._config_path = self.state_dir / "tmux.conf"
        account = pwd.getpwuid(os.getuid())
        self._environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": account.pw_dir,
            "USER": account.pw_name,
            "TERM": "xterm-256color",
            "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        }
        self._tmux = shutil.which("tmux", path=self._environment["PATH"])
        with self._locked():
            with os.fdopen(_private_file(self._config_path), "w") as config:
                config.write(_CONFIG)
                config.truncate()
            os.close(_private_file(self._db_path))
            with self._database() as db:
                db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('namespace', ?)", (uuid.uuid4().hex,))
                self._namespace = db.execute("SELECT value FROM metadata WHERE key='namespace'").fetchone()[0]
                if not _SESSION_ID.fullmatch(self._namespace):
                    raise TerminalError("Invalid terminal registry namespace")
                db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, command_id TEXT NOT NULL,
                    created_at TEXT NOT NULL, state TEXT NOT NULL
                    CHECK (state IN ('starting', 'running', 'exited')))
                """)

    @contextlib.contextmanager
    def _locked(self):
        with self._thread_lock:
            fd = _private_file(self._lock_path)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)

    @contextlib.contextmanager
    def _database(self):
        db = sqlite3.connect(self._db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        except sqlite3.Error as exc:
            raise TerminalError("Terminal registry operation failed") from exc
        finally:
            db.close()

    def _name(self, session_id: str) -> str:
        return f"wb-{self._namespace}-{session_id}"

    def _tmux_argv(self, *arguments: str) -> list[str]:
        if not self._tmux:
            raise TerminalError("tmux is required for persistent terminals; install tmux and restart the workbench")
        if self.socket_path.exists() or self.socket_path.is_symlink():
            details = self.socket_path.lstat()
            if not stat.S_ISSOCK(details.st_mode) or details.st_uid != os.getuid():
                raise TerminalError("Refusing a terminal socket that is not owned by this user")
        return [self._tmux, "-S", str(self.socket_path), "-f", str(self._config_path), *arguments]

    def _run_tmux(self, *arguments: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(self._tmux_argv(*arguments), env=self._environment,
                                  stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TerminalError("tmux operation failed or timed out") from exc

    def _live_sessions(self) -> dict[str, bool]:
        if not self.socket_path.exists() and not self.socket_path.is_symlink():
            return {}
        result = self._run_tmux("-N", "list-panes", "-a", "-F", "#{session_name}\t#{pane_dead}")
        if result.returncode:
            # An empty server exits itself; its socket may remain on disk.
            if any(message in result.stderr.lower() for message in (
                "no server running", "connection refused", "no such file or directory",
            )):
                return {}
            raise TerminalError("Unable to inspect persistent terminal sessions")
        sessions = {}
        prefix = f"wb-{self._namespace}-"
        for line in result.stdout.splitlines():
            name, separator, dead = line.partition("\t")
            if separator and name.startswith(prefix) and _SESSION_ID.fullmatch(name[len(prefix):]):
                if dead not in ("0", "1"):
                    raise TerminalError("Unexpected terminal state from tmux")
                sessions[name] = sessions.get(name, False) or dead == "0"
        return sessions

    def _reconcile(self, db, live: dict[str, bool]) -> None:
        for row in db.execute("SELECT id, state FROM sessions WHERE state != 'exited'").fetchall():
            state = "running" if live.get(self._name(row["id"]), False) else "exited"
            db.execute("UPDATE sessions SET state=? WHERE id=?", (state, row["id"]))

    def _session(self, db, session_id: str):
        if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
            raise ValueError("Invalid terminal session ID")
        row = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise SessionNotFound("Terminal session not found")
        return row

    def list(self) -> list[dict]:
        with self._locked(), self._database() as db:
            if not db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
                return []
            self._reconcile(db, self._live_sessions())
            return [dict(row) for row in db.execute("SELECT * FROM sessions ORDER BY created_at, id")]

    def create(self, project_id: str, command_id: str = "shell") -> dict:
        _identifier(project_id, "project")
        _identifier(command_id, "command")
        if project_id not in self.projects:
            raise ValueError("Unknown terminal project ID")
        if command_id not in self.commands:
            raise ValueError("Unknown terminal command ID")
        configured_path = Path(self.projects[project_id]).expanduser()
        if not configured_path.is_absolute():
            raise ValueError("Terminal project paths must be absolute")
        try:
            project = configured_path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("Terminal project directory does not exist") from exc
        if not project.is_dir() or not os.access(project, os.R_OK | os.X_OK):
            raise ValueError("Terminal project path must be an accessible directory")
        argv = list(self.commands[command_id])
        if self.command_resolver:
            argv = self.command_resolver(project_id, command_id) or argv
        executable = shutil.which(argv[0], path=self._environment["PATH"])
        if executable is None:
            raise TerminalError(f"Executable for terminal command '{command_id}' is unavailable")
        argv[0] = executable
        with self._locked():
            with self._database() as db:
                if db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] >= self.max_sessions:
                    raise TerminalError("Terminal session limit reached; close an existing terminal first")
                session = {
                    "id": uuid.uuid4().hex, "project_id": project_id, "command_id": command_id,
                    "created_at": datetime.now(timezone.utc).isoformat(), "state": "starting",
                }
                db.execute("INSERT INTO sessions VALUES (:id, :project_id, :command_id, :created_at, :state)", session)
            # Persist intent before starting: interrupted launches can be found,
            # but are never replayed during reconciliation after an HTTP restart.
            try:
                result = self._run_tmux(
                    "new-session", "-d", "-s", self._name(session["id"]),
                    "-c", _tmux_argument(str(project)), "-x", "120", "-y", "32",
                    "exec " + shlex.join(argv),
                )
                if result.returncode:
                    raise TerminalError("Unable to create persistent terminal session")
                live = self._live_sessions()
                if self._name(session["id"]) not in live:
                    raise TerminalError("New terminal session could not be confirmed")
                session["state"] = "running" if live[self._name(session["id"])] else "exited"
                with self._database() as db:
                    db.execute("UPDATE sessions SET state=? WHERE id=?", (session["state"], session["id"]))
                return session
            except (TerminalError, OSError):
                # A timeout is an uncertain launch. Retain its intent so list()
                # can recover it and close() can clean it up without replaying.
                raise

    def close(self, session_id: str) -> None:
        with self._locked(), self._database() as db:
            self._session(db, session_id)
            live = self._live_sessions()
            name = self._name(session_id)
            if name in live:
                result = self._run_tmux("-N", "kill-session", "-t", "=" + name)
                if result.returncode and name in self._live_sessions():
                    raise TerminalError("Unable to close terminal session")
            db.execute("DELETE FROM sessions WHERE id=?", (session_id,))

    def attach(self, session_id: str) -> tuple[int, subprocess.Popen]:
        """Return a nonblocking PTY master and its independently disposable client."""
        with self._locked(), self._database() as db:
            self._session(db, session_id)
            self._reconcile(db, self._live_sessions())
            session = self._session(db, session_id)
            if session["state"] != "running":
                raise TerminalError("Terminal has exited; create a new terminal to run another command")
            tmux_argv = self._tmux_argv("-N", "attach-session", "-E", "-t", "=" + self._name(session_id))
            master, slave = pty.openpty()
            try:
                self.resize(master, 120, 32)
                os.set_blocking(master, False)
                client = subprocess.Popen(
                    [sys.executable, "-I", "-c", _ATTACH_BOOTSTRAP, *tmux_argv],
                    stdin=slave, stdout=slave, stderr=slave, env=self._environment,
                    start_new_session=True, close_fds=True,
                )
            except BaseException:
                os.close(master)
                raise
            finally:
                os.close(slave)
            return master, client

    @staticmethod
    def resize(fd: int, cols: int, rows: int) -> None:
        if (isinstance(cols, bool) or isinstance(rows, bool)
                or not isinstance(cols, int) or not isinstance(rows, int)
                or not 2 <= cols <= 500 or not 1 <= rows <= 300):
            raise ValueError("Terminal dimensions must be 2..500 columns and 1..300 rows")
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
