"""Owner-authenticated local control plane with optional private-LAN HTTPS."""
from __future__ import annotations

import argparse
import asyncio
import base64
from collections import deque
import contextlib
import copy
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import time

from aiohttp import web, WSMsgType

# A close scheduled from a reader callback has no caller to await it; hold the reference so the loop
# cannot collect the task mid-flight.
_CLOSING = set()

from .auth import OwnerAuth, fingerprint
from .network import read_lan, setup_lan
from .config import harness_script, identifier, initialize, private_dir, read_config, validate_installation, validate_public_origin, write_private
from .jobs import JobManager
from .environments import DisabledEnvironments, EnvironmentManager, guest_provider
from .execution import ExecutionRouter
from .captains import CaptainManager
from .pr_repair import PrRepairClient
from .plans import PlanManager
from .comparisons import ComparisonManager
from .results import read_result
from .operations import build_registry, job_view
from lib.operation_contracts import parse_json
from .terminals import TerminalManager
from .workspaces import create_worktree

ROOT = Path(__file__).resolve().parents[1]
COOKIE = "harness_workbench"


async def object_body(request):
    value = await request.json()
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


async def dispose_attachment(fd, process):
    with contextlib.suppress(OSError):
        os.close(fd)
    if process.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
    try:
        await asyncio.to_thread(process.wait, timeout=3)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await asyncio.to_thread(process.wait)


class Workbench:
    def __init__(self, state_dir, config, port, *, terminals=None, jobs=None, environments=None, plans=None, captains=None, comparisons=None):
        self.state = private_dir(state_dir)
        self.config = copy.deepcopy(config)
        self.public_origin = validate_public_origin(self.config.get("public_origin"))
        self.public_host = self.public_origin.split("://", 1)[1] if self.public_origin else None
        self.native_only = self.config.get("backend") == "claude-native"
        if not self.native_only:
            self.config["providers"]["vm-opencode"] = guest_provider()
        self.port = port
        self.lan = read_lan(self.state)
        self.projects = {key: Path(value["path"]) for key, value in config["projects"].items()}
        self.project_info = {key: dict(value) for key, value in config["projects"].items()}
        self.registry = self.state / "workspaces.json"
        if self.registry.exists():
            if self.registry.is_symlink() or self.registry.stat().st_size > 128 * 1024:
                raise ValueError("Invalid workspace registry")
            for key, value in json.loads(self.registry.read_text()).items():
                identifier(key)
                path = Path(value["path"]).resolve(strict=True)
                if path.parent != (self.state / "workspaces").resolve():
                    raise ValueError("Invalid persisted workspace path")
                self.projects[key] = path
                self.project_info[key] = value
        self.environments = DisabledEnvironments() if self.native_only else environments or EnvironmentManager(self.state / "environments")
        for row in self.environments.list():
            self.register_environment(row["id"])
        self.executor = ExecutionRouter(self.environments, self.project_info)
        self.environment_tasks = {}
        token_path = self.state / "login-token"
        if token_path.is_symlink():
            raise ValueError("Login token must not be a symlink")
        if not token_path.exists():
            write_private(token_path, secrets.token_urlsafe(32) + "\n")
        token_path.chmod(0o600)
        self.token = token_path.read_text().strip()
        if len(self.token) < 32 or len(self.token) > 256:
            raise ValueError("Login token must contain 32..256 characters")
        self.auth = OwnerAuth(self.state, self.token)
        self.sessions = self.auth.sessions
        self.login_attempts = deque(maxlen=30)
        self.websockets = set()
        self.pending_sockets = 0
        self.project_lock = asyncio.Lock()
        self.terminals = terminals or TerminalManager(self.state / "terminals", self.projects,
            {key: item["argv"] for key, item in config["commands"].items()}, command_resolver=self.executor.terminal)
        self.jobs = jobs or JobManager(self.state / "jobs", self.projects, self.config["providers"],
            max_running=config.get("max_running", 2), executor=self.executor)
        self.plans = plans or PlanManager(self.state / "plans", self.jobs,
            result_reader=lambda job: read_result(job, self.config["providers"]))
        self.captains = captains or CaptainManager(self.state / "captains",
            pool=self.config.get("coordinator_state_dir"), harness_root=ROOT)
        self.comparisons = comparisons or ComparisonManager(self.state / "comparisons", self.jobs,
            result_reader=lambda job: read_result(job, self.config["providers"]))
        self.pr_repair = PrRepairClient(self.config["pr_repair"]) if self.config.get("pr_repair") else None
        self.operations = build_registry(self.jobs, self.config["providers"])

    def register_environment(self, environment_id):
        info = self.environments.project(environment_id)
        if environment_id in self.project_info and not self.project_info[environment_id].get("environment_id"):
            raise ValueError("VM project conflicts with a configured host project")
        self.project_info[environment_id] = info
        self.projects[environment_id] = Path(info["path"])

    def public_request(self, request):
        """Recognize the configured HTTPS proxy origin without trusting other hosts."""
        proto = request.headers.get("X-Forwarded-Proto", "").strip().lower()
        websocket_upgrade = request.headers.get("Upgrade", "").strip().lower() == "websocket"
        return bool(self.public_origin and not request.secure
                    and str(request.headers.get("Host", "")).lower() == self.public_host
                    and (proto == "https" or (websocket_upgrade and proto == "wss")))

    def secure_request(self, request):
        return bool(request.secure or self.public_request(request))

    def valid_origin(self, origin, request):
        if self.public_request(request):
            return origin == self.public_origin
        if request.secure:
            return self.lan is not None and origin == self.lan.origin
        return origin in {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}

    def cookie_name(self, request):
        return "__Host-harness_workbench" if self.secure_request(request) else COOKIE

    def audience(self, request):
        if self.public_request(request):
            return self.public_origin
        return self.lan.origin if request.secure and self.lan else "local"

    def session(self, request):
        session = self.sessions.get(fingerprint(request.cookies.get(self.cookie_name(request), "")))
        if not session or session["expires"] <= time.time() or session["audience"] != self.audience(request):
            raise web.HTTPUnauthorized(text="Sign in to Workbench")
        return session

    @web.middleware
    async def security(self, request, handler):
        if request.secure:
            if (not self.lan or request.headers.get("Host") != f"{self.lan.host}:{self.lan.port}"
                    or not self.lan.accepts_peer(request.remote)):
                raise web.HTTPForbidden(text="Unrecognized LAN host or client subnet")
        elif not self.public_request(request) and request.headers.get("Host") not in {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}:
            raise web.HTTPForbidden(text="Unrecognized host")
        if request.headers.get("Origin") and not self.valid_origin(request.headers["Origin"], request):
            raise web.HTTPForbidden(text="Unrecognized origin")
        if request.path.startswith("/api/") and request.path not in {"/api/login", "/api/connect", "/api/open-ticket"}:
            session = self.session(request)
            if request.method not in {"GET", "HEAD"}:
                if not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), session["csrf"]):
                    raise web.HTTPForbidden(text="Invalid CSRF token")
        try:
            response = await handler(request)
        except (ValueError, KeyError, TypeError) as error:
            response = web.json_response({"error": str(error)}, status=400)
        except RuntimeError as error:
            response = web.json_response({"error": str(error)}, status=409)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"})
        return response

    def login_rate_limit(self):
        # Applies to all clients together: this remains a single-owner service.
        now = time.monotonic()
        while self.login_attempts and self.login_attempts[0] < now - 60:
            self.login_attempts.popleft()
        if len(self.login_attempts) >= 20:
            raise web.HTTPTooManyRequests(text="Wait before trying again")
        self.login_attempts.append(now)

    async def login(self, request):
        self.login_rate_limit()
        data = await object_body(request)
        token = data.get("token")
        if not isinstance(token, str) or not hmac.compare_digest(token, self.token):
            raise web.HTTPUnauthorized(text="Invalid login token")
        return await self.login_response(request, data.get("remember", True))

    async def login_response(self, request, remember):
        key, seconds = self.auth.create_session(remember, self.audience(request),
            user_agent=request.headers.get("User-Agent", ""),
            replace_cookie=request.cookies.get(self.cookie_name(request), ""))
        await self.close_revoked_sockets(b"Session replaced")
        response = web.json_response({"ok": True})
        response.set_cookie(self.cookie_name(request), key, httponly=True, secure=self.secure_request(request),
                            samesite="Strict", max_age=seconds, path="/")
        return response

    async def open_ticket(self, request):
        self.login_rate_limit()
        data = await object_body(request)
        if request.secure or self.public_request(request) or request.remote not in {"127.0.0.1", "::1"}:
            raise web.HTTPForbidden(text="Open Workbench from the host computer")
        if not isinstance(data.get("token"), str) or not hmac.compare_digest(data["token"], self.token):
            raise web.HTTPUnauthorized(text="Invalid owner token")
        target = data.get("target", "local")
        if target == "lan" and not self.lan:
            raise ValueError("LAN access is not configured")
        if target not in {"local", "lan"}:
            raise ValueError("Unknown connection target")
        audience = self.lan.origin if target == "lan" else "local"
        return web.json_response({"ticket": self.auth.issue_ticket(audience), "expires_in": 60})

    async def connect_browser(self, request):
        self.login_rate_limit()
        data = await object_body(request)
        remember = data.get("remember", True)
        if type(remember) is not bool:
            raise ValueError("remember must be a boolean")
        if not self.auth.consume_ticket(data.get("ticket"), self.audience(request)):
            raise web.HTTPUnauthorized(text="This connection link expired or was already used. Run bin/workbench open again.")
        return await self.login_response(request, remember)

    async def logout(self, request):
        self.auth.revoke(request.cookies.get(self.cookie_name(request), ""))
        await self.close_revoked_sockets(b"Signed out")
        response = web.json_response({"ok": True})
        response.del_cookie(self.cookie_name(request), secure=self.secure_request(request), httponly=True, samesite="Strict")
        return response

    async def close_revoked_sockets(self, message=b"Session revoked"):
        await asyncio.gather(*(socket.close(code=1008, message=message)
            for socket, key in list(self.websockets) if key not in self.sessions))

    async def access_view(self, request):
        current_id = self.session(request)["id"]
        lan = {"configured": self.lan is not None}
        if self.lan:
            lan.update(url=self.lan.origin, allowed_subnet=str(self.lan.subnet))
        return web.json_response({"current_session_id": current_id,
            "sessions": self.auth.list_sessions(current_id, self.public_origin),
            "local_url": f"http://127.0.0.1:{self.port}", "public_url": self.public_origin, "lan": lan})

    async def health_view(self, request):
        return web.json_response({"service": "harness-workbench", "version": "0.4", "status": "ready", "pid": os.getpid()})

    async def revoke_session(self, request):
        current = self.session(request)["id"] == request.match_info["id"]
        if not self.auth.revoke_id(request.match_info["id"]):
            raise web.HTTPNotFound(text="Browser session not found")
        await self.close_revoked_sockets()
        response = web.json_response({"ok": True, "current": current})
        if current:
            response.del_cookie(self.cookie_name(request), secure=self.secure_request(request), httponly=True, samesite="Strict")
        return response

    async def revoke_other_sessions(self, request):
        count = self.auth.revoke_others(self.session(request)["id"])
        await self.close_revoked_sockets()
        return web.json_response({"ok": True, "revoked": count})

    async def state_view(self, request):
        providers = []
        capability = self.environments.capability()
        for key, state in self.jobs.provider_states().items():
            item = dict(state)
            item["id"] = key
            argv = self.config["providers"][key]["argv"]
            item["project_types"] = ["vm"] if key == "vm-opencode" else ["host"]
            executable = self.config["providers"][key].get("required_executable")
            item["available"] = (capability["available"] if key == "vm-opencode"
                else bool(shutil.which(argv[0])) and (not executable or bool(shutil.which(executable))))
            item["readiness"] = ("Provision a VM to use its anonymous free route; quota not probed" if key == "vm-opencode"
                else "Executable found; account and quota not probed" if item["available"] else "Executable missing")
            if self.config["providers"][key].get("prompt_style") == "harness":
                try:
                    item["available"] = item["available"] and harness_script(self.config["providers"][key]).is_file()
                except ValueError:
                    item["available"] = False
                if not item["available"]:
                    item["readiness"] = "Executable missing"
            providers.append(item)
        return web.json_response({"version": "0.4", "csrf_token": self.session(request)["csrf"],
            "projects": [{"id": key, "name": item.get("name", key), "path": str(self.projects[key]),
                "environment_id": item.get("environment_id"), "guest_path": item.get("guest_path"),
                "isolation": "virtual-machine" if item.get("environment_id") else "git-worktree" if item.get("managed") else "host-directory"}
                for key, item in self.project_info.items()],
            "backend": "claude-native" if self.native_only else "fcc",
            "providers": providers, "commands": [{"id": key, "name": item.get("name", key),
                "project_types": ["host", "vm"] if key == "shell" else ["host"]} for key, item in self.config["commands"].items()],
            "terminals": await asyncio.to_thread(self.terminals.list), "jobs": [job_view(job) for job in self.jobs.summaries()],
            "plans": self.plans.summaries(),
            "captains": await asyncio.to_thread(self.captains.summaries),
            "captain_pool": await asyncio.to_thread(self.captains.capability),
            "environments": await asyncio.to_thread(self.environments.list),
            "environment_capability": capability,
            "pr_repair": {"configured": self.pr_repair is not None}})

    async def create_project(self, request):
        data = await object_body(request)
        source = identifier(data["source_id"])
        name = data["name"]
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
            raise ValueError("Workspace name must contain 1..64 characters")
        async with self.project_lock:
            if len(self.projects) >= 32:
                raise ValueError("At most 32 workspaces may be registered")
            root = self.projects[source]
            if self.executor.environment_id(source):
                raise ValueError("Choose a host project as the worktree source")
            key = "ws-" + secrets.token_hex(6)
            target = private_dir(self.state / "workspaces") / key
            await create_worktree(root, target)
            info = {"name": name.strip(), "path": str(target), "managed": True, "source_id": source}
            managed = {k: v for k, v in self.project_info.items() if v.get("managed")}
            managed[key] = info
            write_private(self.registry, json.dumps(managed, indent=2))
            self.project_info[key] = info
            self.projects[key] = target
            return web.json_response({"id": key, **info, "isolation": "git-worktree"}, status=201)

    async def create_terminal(self, request):
        data = await object_body(request)
        async with self.project_lock:
            value = await asyncio.to_thread(self.terminals.create, data["project_id"], data.get("command_id", "shell"))
        return web.json_response(value, status=201)

    async def close_terminal(self, request):
        await asyncio.to_thread(self.terminals.close, request.match_info["id"])
        return web.json_response({"ok": True})

    async def terminal_socket(self, request):
        session = self.session(request)
        if not self.valid_origin(request.headers.get("Origin"), request) or not hmac.compare_digest(request.query.get("csrf", ""), session["csrf"]):
            raise web.HTTPForbidden(text="WebSocket requires same-origin session and CSRF token")
        if self.pending_sockets >= 16:
            raise web.HTTPTooManyRequests(text="Too many terminal connections")
        self.pending_sockets += 1
        try:
            return await self._terminal_socket(request, session)
        finally:
            self.pending_sockets -= 1

    async def _terminal_socket(self, request, session):
        attachment = asyncio.create_task(asyncio.to_thread(self.terminals.attach, request.match_info["id"]))
        try:
            fd, process = await asyncio.shield(attachment)
        except asyncio.CancelledError:
            # to_thread keeps running after its caller is cancelled; collect its resources.
            with contextlib.suppress(Exception):
                fd, process = await attachment
                await dispose_attachment(fd, process)
            raise
        socket = web.WebSocketResponse(heartbeat=20, max_msg_size=32768, compress=False)
        key = fingerprint(request.cookies[self.cookie_name(request)])
        loop = asyncio.get_running_loop()
        outbound = asyncio.Queue(maxsize=128)

        def readable():
            try:
                data = os.read(fd, 16384)
            except BlockingIOError:
                return
            except OSError:
                data = b""
            if not data:
                loop.remove_reader(fd)
            try:
                outbound.put_nowait(data)
            except asyncio.QueueFull:
                loop.remove_reader(fd)
                task = asyncio.create_task(socket.close(code=1013, message=b"Terminal output exceeded client speed; reconnect"))
                _CLOSING.add(task)
                task.add_done_callback(_CLOSING.discard)

        async def output():
            while True:
                data = await outbound.get()
                if self.sessions.get(key) is not session or session["expires"] <= time.time():
                    await socket.close(code=1008, message=b"Session no longer valid")
                    return
                if not data:
                    await socket.close()
                    return
                await socket.send_bytes(data)

        async def expire():
            await asyncio.sleep(max(0, session["expires"] - time.time()))
            await socket.close(code=1008, message=b"Session expired")

        sender = timer = None
        try:
            # Attachment runs in a worker thread. A logout, eviction or expiry
            # during that wait must revoke this pending upgrade as well.
            if self.session(request) is not session:
                raise web.HTTPUnauthorized(text="Sign in to Workbench")
            await socket.prepare(request)
            self.websockets.add((socket, key))
            # prepare() can also yield after sending the upgrade headers. Close
            # without emitting PTY bytes if authorization changed in that gap.
            if self.sessions.get(key) is not session or session["expires"] <= time.time():
                await socket.close(code=1008, message=b"Session no longer valid")
                return socket
            os.set_blocking(fd, False)
            loop.add_reader(fd, readable)
            sender = asyncio.create_task(output())
            timer = asyncio.create_task(expire())
            async for message in socket:
                if self.sessions.get(key) is not session or session["expires"] <= time.time():
                    await socket.close(code=1008)
                    break
                if message.type != WSMsgType.TEXT:
                    if message.type == WSMsgType.ERROR:
                        break
                    continue
                try:
                    value = json.loads(message.data)
                    if not isinstance(value, dict):
                        raise ValueError("Expected a JSON object")
                    if value.get("type") == "resize":
                        self.terminals.resize(fd, value["cols"], value["rows"])
                    elif value.get("type") == "input" and isinstance(value.get("data"), str):
                        data = value["data"].encode()
                        if len(data) > 16384:
                            raise ValueError("Input frame exceeds 16 KiB")
                        # Backpressure: do not silently drop partially written terminal input.
                        deadline = time.monotonic() + 5
                        while data:
                            if self.sessions.get(key) is not session or session["expires"] <= time.time():
                                raise ValueError("Session no longer valid")
                            try:
                                written = os.write(fd, data)
                                data = data[written:]
                            except BlockingIOError:
                                if time.monotonic() >= deadline:
                                    raise ValueError("Terminal is not consuming input")
                                await asyncio.sleep(0.01)
                    else:
                        raise ValueError("Unknown terminal message")
                except (ValueError, KeyError, TypeError, OSError):
                    await socket.close(code=1008, message=b"Invalid terminal input")
                    break
        finally:
            loop.remove_reader(fd)
            self.websockets.discard((socket, key))
            for task in (sender, timer):
                if task:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
            await dispose_attachment(fd, process)
        return socket

    async def submit_job(self, request):
        data = await object_body(request)
        if set(data) - {"project_id", "provider_id", "task", "timeout_seconds", "idempotency_key", "origin_job_id"}:
            raise ValueError("Unknown job fields")
        async with self.project_lock:
            value = await self.jobs.submit(data["project_id"], data["provider_id"], data["task"],
                timeout_seconds=data.get("timeout_seconds", 600), idempotency_key=data.get("idempotency_key"),
                origin_job_id=data.get("origin_job_id"))
        return web.json_response(job_view(value, True), status=201)

    async def list_deliveries(self, request):
        return web.json_response(self.jobs.deliveries(request.match_info["id"]))

    async def acknowledge_delivery(self, request):
        if await object_body(request):
            raise ValueError("Delivery acknowledgement takes no fields")
        return web.json_response(await self.jobs.acknowledge_delivery(request.match_info["id"]))

    async def list_comparisons(self, request):
        return web.json_response(self.comparisons.summaries())

    async def create_comparison(self, request):
        data = await object_body(request)
        if set(data) - {"job_ids", "criterion", "idempotency_key"}:
            raise ValueError("Unknown comparison fields")
        return web.json_response(await self.comparisons.create(**data), status=201)

    async def get_comparison(self, request):
        return web.json_response(self.comparisons.get(request.match_info["id"]))

    async def vote_comparison(self, request):
        data = await object_body(request)
        if set(data) - {"choice", "note"}:
            raise ValueError("Unknown vote fields")
        return web.json_response(await self.comparisons.vote(request.match_info["id"], **data))

    async def list_plans(self, request):
        return web.json_response(self.plans.summaries())

    async def create_plan(self, request):
        data = await object_body(request)
        allowed = {"project_id", "provider_id", "objective", "planner_provider_id", "max_steps", "max_jobs",
                   "timeout_seconds", "total_timeout_seconds", "idempotency_key"}
        if set(data) - allowed:
            raise ValueError("Unknown plan fields")
        async with self.project_lock:
            value = await self.plans.create(**data)
        return web.json_response(value, status=202)

    async def get_plan(self, request):
        return web.json_response(self.plans.get(request.match_info["id"]))

    async def run_plan(self, request):
        async with self.project_lock:
            value = await self.plans.run(request.match_info["id"])
        return web.json_response(value)

    async def cancel_plan(self, request):
        return web.json_response(await self.plans.cancel(request.match_info["id"]))

    async def accept_plan(self, request):
        return web.json_response(self.plans.accept(request.match_info["id"]))

    async def list_pr_repair_attempts(self, request):
        if self.pr_repair is None:
            raise web.HTTPNotFound(text="PR repair is not configured")
        try:
            payload = await asyncio.to_thread(self.pr_repair.attempts)
            attempts = payload["attempts"]
            notice = None
        except Exception:
            attempts, notice = [], "PR repair session feed is unavailable."
        return web.json_response({"schema_version": 1, "untrusted": True, "private": True,
                                  "acceptance_evidence": False, "attempts": attempts, "notice": notice})

    async def get_pr_repair_session(self, request):
        if self.pr_repair is None:
            raise web.HTTPNotFound(text="PR repair is not configured")
        task_id = request.match_info["task_id"]
        if not re.fullmatch(r"[0-9a-f]{32}", task_id):
            raise ValueError("Invalid PR repair task identity")
        try:
            payload = await asyncio.to_thread(self.pr_repair.session, task_id)
        except Exception:
            raise web.HTTPBadGateway(text="PR repair session is unavailable") from None
        return web.json_response({"schema_version": 1, "untrusted": True, "private": True,
                                  "acceptance_evidence": False,
                                  "attempt": payload["attempt"], "session": payload["session"]})

    async def list_captains(self, request):
        return web.json_response(await asyncio.to_thread(self.captains.summaries))

    async def create_captain(self, request):
        data = await object_body(request)
        project_id = identifier(data.get("project_id"))
        if project_id not in self.projects or self.executor.environment_id(project_id):
            raise ValueError("Choose a host workspace for this captain")
        async with self.project_lock:
            value = await asyncio.to_thread(self.captains.create, project_id,
                self.projects[project_id], data)
        return web.json_response(value, status=201)

    async def get_captain(self, request):
        return web.json_response(await asyncio.to_thread(self.captains.detail, request.match_info["id"]))

    async def run_captain(self, request):
        return web.json_response(await self.captains.run(request.match_info["id"]))

    async def cancel_captain(self, request):
        return web.json_response(await asyncio.to_thread(self.captains.cancel, request.match_info["id"]))

    def environment_operation(self, environment_id, operation):
        if environment_id in self.environment_tasks:
            raise ValueError("Wait for the current environment operation to finish")
        self.executor.busy.add(environment_id)

        async def perform():
            try:
                await asyncio.to_thread(self.environments._change, environment_id, last_operation_error=None)
                await asyncio.to_thread(operation, environment_id)
            except Exception as error:
                # Lease/validation failures can occur before the manager changes
                # its lifecycle state. Preserve those too, without clobbering a
                # separate owner's in-progress operation.
                await asyncio.to_thread(self.environments._change, environment_id,
                    last_operation_error=str(error)[:2000])
            finally:
                self.executor.busy.discard(environment_id)
                self.environment_tasks.pop(environment_id, None)

        self.environment_tasks[environment_id] = asyncio.create_task(perform(), name=environment_id)

    def require_environments(self):
        if self.native_only:
            raise ValueError("Virtual environments are disabled in a Claude-native installation")

    async def create_environment(self, request):
        self.require_environments()
        data = await object_body(request)
        source = identifier(data["source_id"])
        async with self.project_lock:
            if self.executor.environment_id(source):
                raise ValueError("Choose a host Git project as the VM snapshot source")
            existing = any(row.get("idempotency_key") == data.get("idempotency_key")
                for row in self.environments.list()) if data.get("idempotency_key") else False
            if len(self.projects) >= 32 and not existing:
                raise ValueError("At most 32 projects may be registered")
            row = await asyncio.to_thread(self.environments.reserve, self.projects[source], data["name"],
                idempotency_key=data.get("idempotency_key"))
            self.register_environment(row["id"])
            if row["status"] == "creating" and row["id"] not in self.environment_tasks:
                self.environment_operation(row["id"], self.environments.provision)
        return web.json_response(row, status=202)

    async def get_environment(self, request):
        self.require_environments()
        return web.json_response(await asyncio.to_thread(self.environments.status, request.match_info["id"]))

    async def change_environment(self, request):
        self.require_environments()
        environment_id = request.match_info["id"]
        action = request.match_info["action"]
        if action not in {"start", "stop"}:
            raise ValueError("Unknown environment action")
        async with self.project_lock:
            self.environments.project(environment_id)
            row = next(item for item in self.environments.list() if item["id"] == environment_id)
            if row["status"] in {"creating", "starting"}:
                raise ValueError("Wait for the current environment operation to finish")
            if action == "start" and not row.get("provisioned"):
                raise ValueError("Provisioning did not complete; inspect the VM's recorded error")
            if any(job.get("project_id") == environment_id and job["status"] in {"queued", "running", "uncertain"}
                   for job in self.jobs.summaries()):
                raise ValueError("Cancel jobs and resolve uncertain effects before changing VM power state")
            if any(plan["project_id"] == environment_id and plan["status"] in {"planning", "running"}
                   for plan in self.plans.summaries()):
                raise ValueError("Cancel the active plan before changing VM power state")
            if any(item["project_id"] == environment_id and item["state"] != "exited"
                   for item in await asyncio.to_thread(self.terminals.list)):
                raise ValueError("End this VM's terminal sessions before changing its power state")
            self.environment_operation(environment_id, getattr(self.environments, action))
        return web.json_response({"id": environment_id, "operation": action}, status=202)

    async def environment_file(self, request):
        self.require_environments()
        path = request.query.get("path", "")
        content = await asyncio.to_thread(self.environments.read_file, request.match_info["id"], path)
        return web.json_response({"path": path, "text": content.decode("utf-8", "replace")})

    async def get_job(self, request):
        return web.json_response(self.operations.execute("workbench.job.inspect", {"job_id": request.match_info["id"]}))

    async def get_result(self, request):
        value = await asyncio.to_thread(self.operations.execute, "workbench.job.result", {"job_id": request.match_info["id"]})
        return web.json_response(value)

    async def get_artifact(self, request):
        value = await asyncio.to_thread(self.operations.execute, "workbench.artifact.read",
            {"job_id": request.match_info["id"], "artifact_id": request.match_info["artifact_id"]})
        # Browsers must never execute worker HTML, SVG or other active content.
        # Raster image previews and inert text are rendered by the lazy UI.
        disposition = "inline" if value["preview_kind"] == "image" else "attachment"
        from urllib.parse import quote
        return web.Response(body=base64.b64decode(value["data"], validate=True), content_type=value["media_type"],
            headers={"Content-Disposition": disposition + "; filename*=UTF-8''" + quote(Path(value["name"]).name, safe="")})

    async def list_operations(self, request):
        if set(request.query) - {"query", "limit", "offset"}:
            raise ValueError("Unknown operation query field")
        return web.json_response(self.operations.list(query=request.query.get("query", ""),
            limit=int(request.query.get("limit", 10)), offset=int(request.query.get("offset", 0))))

    async def describe_operation(self, request):
        return web.json_response(self.operations.describe(request.match_info["operation"]))

    async def execute_operation(self, request):
        arguments = parse_json(await request.text())
        value = await asyncio.to_thread(self.operations.execute, request.match_info["operation"], arguments)
        return web.json_response(value)

    async def cancel_job(self, request):
        await self.jobs.cancel(request.match_info["id"])
        return web.json_response(job_view(self.jobs.get(request.match_info["id"]), True))

    async def accept_job(self, request):
        return web.json_response(job_view(self.jobs.accept(request.match_info["id"]), True))

    async def resolve_job(self, request):
        data = await object_body(request)
        return web.json_response(job_view(await self.jobs.resolve(request.match_info["id"], data.get("note")), True))

    async def acknowledge_job(self, request):
        data = await object_body(request)
        return web.json_response(job_view(await self.jobs.acknowledge(request.match_info["id"], data.get("note")), True))

    async def asset(self, request):
        name = request.match_info.get("name", "index.html")
        directory = ROOT / "workbench" / "ui" / "dist"
        allowed = {"index.html", "app.js", "app.css"}
        manifest = directory / "asset-manifest.json"
        if manifest.is_file() and not manifest.is_symlink() and manifest.stat().st_size < 32768:
            try:
                value = json.loads(manifest.read_text())
                assets = value.get("assets", [])
                if (value.get("version") == 1 and isinstance(assets, list) and len(assets) <= 64
                        and all(isinstance(item, str) and re.fullmatch(r"[a-zA-Z0-9_-]+\.(js|css)", item) for item in assets)):
                    allowed.update(assets)
            except (ValueError, AttributeError):
                pass
        if name not in allowed:
            raise web.HTTPNotFound()
        path = directory / name
        if path.is_symlink():
            raise web.HTTPNotFound()
        if not path.is_file():
            return web.Response(status=503, text="Build the UI: cd workbench/ui && npm ci && npm run build")
        return web.FileResponse(path)

    async def lifecycle(self, app):
        # Validate saved review state before a job scheduler can dispatch work.
        await self.comparisons.start()
        try:
            async with self.execution_lifecycle():
                yield
        finally:
            await self.comparisons.stop()

    @contextlib.asynccontextmanager
    async def execution_lifecycle(self):
        await self.jobs.start()
        try:
            if hasattr(self.environments, "recover_interrupted"):
                await asyncio.to_thread(self.environments.recover_interrupted)
            await self.plans.start()
            try:
                yield
            finally:
                # Stop captain drivers before the job queue they dispatch into.
                await self.captains.stop()
                await self.plans.stop()
        finally:
            try:
                # Stop scheduling jobs before waiting for slow provisioning.
                await self.jobs.stop()
            finally:
                # Do not drop a thread while it is creating or stopping a VM.
                await asyncio.gather(*list(self.environment_tasks.values()), return_exceptions=True)

    async def shutdown(self, app):
        for socket, _ in list(self.websockets):
            await socket.close(code=1001, message=b"Server restarting; terminal session persists")

    def application(self):
        app = web.Application(middlewares=[self.security], client_max_size=32768)
        app.cleanup_ctx.append(self.lifecycle)
        app.on_shutdown.append(self.shutdown)
        app.add_routes([web.post("/api/login", self.login), web.post("/api/logout", self.logout),
            web.get("/healthz", self.health_view),
            web.post("/api/open-ticket", self.open_ticket), web.post("/api/connect", self.connect_browser),
            web.get("/api/access", self.access_view),
            web.delete("/api/access/sessions/{id}", self.revoke_session),
            web.post("/api/access/revoke-others", self.revoke_other_sessions),
            web.get("/api/state", self.state_view), web.post("/api/projects", self.create_project),
            web.get("/api/pr-repair/attempts", self.list_pr_repair_attempts),
            web.get("/api/pr-repair/attempts/{task_id}/session", self.get_pr_repair_session),
            web.get("/api/operations", self.list_operations),
            web.get("/api/operations/{operation}", self.describe_operation),
            web.post("/api/operations/{operation}", self.execute_operation),
            web.post("/api/terminals", self.create_terminal), web.delete("/api/terminals/{id}", self.close_terminal),
            web.get("/api/terminals/{id}/ws", self.terminal_socket), web.post("/api/jobs", self.submit_job),
            web.get("/api/jobs/{id}", self.get_job), web.post("/api/jobs/{id}/cancel", self.cancel_job),
            web.get("/api/jobs/{id}/result", self.get_result),
            web.get("/api/jobs/{id}/artifacts/{artifact_id}", self.get_artifact),
            web.post("/api/jobs/{id}/accept", self.accept_job), web.post("/api/jobs/{id}/resolve", self.resolve_job),
            web.post("/api/jobs/{id}/acknowledge", self.acknowledge_job),
            web.get("/api/jobs/{id}/deliveries", self.list_deliveries),
            web.post("/api/deliveries/{id}/acknowledge", self.acknowledge_delivery),
            web.get("/api/comparisons", self.list_comparisons), web.post("/api/comparisons", self.create_comparison),
            web.get("/api/comparisons/{id}", self.get_comparison),
            web.post("/api/comparisons/{id}/vote", self.vote_comparison),
            web.get("/api/plans", self.list_plans), web.post("/api/plans", self.create_plan),
            web.get("/api/plans/{id}", self.get_plan), web.post("/api/plans/{id}/run", self.run_plan),
            web.post("/api/plans/{id}/cancel", self.cancel_plan), web.post("/api/plans/{id}/accept", self.accept_plan),
            web.get("/api/captains", self.list_captains), web.post("/api/captains", self.create_captain),
            web.get("/api/captains/{id}", self.get_captain), web.post("/api/captains/{id}/run", self.run_captain),
            web.post("/api/captains/{id}/cancel", self.cancel_captain),
            web.post("/api/environments", self.create_environment),
            web.get("/api/environments/{id}", self.get_environment),
            web.get("/api/environments/{id}/file", self.environment_file),
            web.post("/api/environments/{id}/{action}", self.change_environment),
            web.get("/", self.asset), web.get("/{name}", self.asset)])
        return app


async def serve(owner):
    import socket

    public_origin = owner.public_origin
    tls = owner.lan.ssl_context() if owner.lan else None
    endpoints = [("0.0.0.0" if public_origin else "127.0.0.1", owner.port, None)]
    if owner.lan:
        endpoints.append((owner.lan.host, owner.lan.port, tls))
    # Reserve every listener before the application lifecycle can recover or
    # dispatch work. A bind failure must leave both the jobs and plans idle.
    with contextlib.ExitStack() as resources:
        listeners = []
        for host, port, context in endpoints:
            listener = resources.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((host, port))
            listener.listen(socket.SOMAXCONN)
            listener.setblocking(False)
            listeners.append((listener, context))
        runner = web.AppRunner(owner.application(), access_log=None)
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        registered_signals = []
        try:
            for name in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(name, stopped.set)
                registered_signals.append(name)
            await runner.setup()
            for listener, context in listeners:
                await web.SockSite(runner, listener, ssl_context=context).start()
            print(f"Workbench ready at http://127.0.0.1:{owner.port}. Use bin/workbench open.", flush=True)
            if public_origin:
                print(f"HTTPS reverse proxy ready at {public_origin}; preserve Host and send X-Forwarded-Proto: https.", flush=True)
            if owner.lan:
                print(f"LAN ready at {owner.lan.origin}; allowed subnet {owner.lan.subnet}", flush=True)
            await stopped.wait()
        finally:
            try:
                await runner.cleanup()
            finally:
                for name in registered_signals:
                    loop.remove_signal_handler(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "serve", "token", "open", "doctor", "lan-setup", "lan-disable", "lan-status", "lan-renew"], nargs="?", default="serve")
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".local/state/harness-workbench")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--harness-root", type=Path, default=ROOT)
    parser.add_argument("--port", type=int, default=18787)
    parser.add_argument("--lan", action="store_true", help="Open the configured HTTPS LAN URL")
    parser.add_argument("--print-url", action="store_true", help="Print a private, one-use connection URL instead of opening it")
    parser.add_argument("--lan-host", help="This Mac's private IPv4 address")
    parser.add_argument("--lan-subnet", help="Allowed client IPv4 subnet in CIDR notation")
    parser.add_argument("--lan-port", type=int, default=18788)
    parser.add_argument("--json", action="store_true", help="Print structured diagnostics")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be 1024..65535")
    if args.command == "doctor":
        from .diagnostics import diagnose, summary
        report = diagnose(args.state_dir, args.port, config=args.config)
        print(json.dumps(report, indent=2) if args.json else summary(report))
        raise SystemExit(0 if report["healthy"] else 1)
    if args.command == "lan-status":
        from .network import lan_status
        report = lan_status(args.state_dir.expanduser())
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["healthy"] else 1)
    if args.command == "lan-renew":
        from .network import renew_lan
        try:
            ca, origin = renew_lan(args.state_dir.expanduser())
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            parser.error(str(error))
        print(f"Renewed {origin}; the trusted CA is unchanged: {ca}")
        print("Restart Workbench after active work finishes to load the renewed certificate.")
        return
    if args.command == "open":
        from .access import open_browser
        try:
            open_browser(args.state_dir.expanduser(), args.port, lan=args.lan, print_url=args.print_url)
        except (OSError, RuntimeError, ValueError) as error:
            parser.error(str(error))
        return
    if args.command == "lan-setup":
        if not args.lan_host or not args.lan_subnet:
            parser.error("lan-setup requires --lan-host and --lan-subnet")
        if args.lan_port == args.port:
            parser.error("Choose a separate LAN port")
        try:
            ca, origin = setup_lan(args.state_dir, args.lan_host, args.lan_subnet, args.lan_port)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            parser.error(str(error))
        print(f"Prepared {origin}. Trust only this public CA certificate on your client device: {ca}")
        print("Restart Workbench to enable LAN access. Private .key files must stay on this Mac.")
        return
    if args.command == "lan-disable":
        from .network import disable_lan
        try:
            disable_lan(args.state_dir.expanduser())
        except (OSError, ValueError, RuntimeError) as error:
            parser.error(str(error))
        print("LAN configuration disabled; restart Workbench. Certificates are retained for reuse.")
        return
    if args.command == "init":
        print(initialize(args.state_dir, args.harness_root))
        return
    if args.command == "token":
        token = args.state_dir / "login-token"
        if token.is_symlink() or not token.is_file():
            parser.error("Start Workbench once to generate its login token")
        print(token.read_text().strip())
        return
    from .runtime import instance_lock
    try:
        with instance_lock(args.state_dir):
            config = read_config(args.config or args.state_dir / "config.json")
            validate_installation(config, args.harness_root)
            owner = Workbench(args.state_dir, config, args.port)
            asyncio.run(serve(owner))
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
