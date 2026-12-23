"""Offline FCC-to-worker-to-report integration through loopback fixtures."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "bin" / "harness"
LIB = ROOT / "lib"
FREE_MODEL = "loopback/synthetic-fallback:free"
ZENMUX_KEY = "synthetic-zenmux-key"
OPENROUTER_KEY = "synthetic-openrouter-key"

sys.path.insert(0, str(LIB))
import temporary_model_policy as temporary_policy


class SyntheticProvider(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _respond(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/zenmux/v1/chat/completions":
            status = 403
            body = json.dumps({"error": {"message": "synthetic ZenMux denial"}}).encode()
            content_type = "application/json"
        elif self.path == "/openrouter/v1/chat/completions":
            status = 200
            chunks = [
                {"id": "synthetic-response", "object": "chat.completion.chunk",
                 "model": FREE_MODEL,
                 "choices": [{"index": 0, "delta": {"role": "assistant",
                                                        "content": "Synthetic FCC response"},
                              "finish_reason": None}]},
                {"id": "synthetic-response", "object": "chat.completion.chunk",
                 "model": FREE_MODEL,
                 "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"id": "synthetic-response", "object": "chat.completion.chunk",
                 "model": FREE_MODEL, "choices": [],
                 "usage": {"prompt_tokens": 19, "completion_tokens": 4,
                           "total_tokens": 23}},
            ]
            body = ("".join("data: " + json.dumps(item) + "\n\n" for item in chunks)
                    + "data: [DONE]\n\n").encode()
            content_type = "text/event-stream"
        else:
            status = 404
            body = b'{"error":"unknown synthetic endpoint"}'
            content_type = "application/json"
        self.server.requests.append({
            "path": self.path,
            "status": status,
            "model": payload.get("model"),
            "authorization": self.headers.get("Authorization"),
            "client_host": self.client_address[0],
        })
        self._respond(status, body, content_type)


FCC_STATUS_APP = r'''import json
import datetime as dt
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["FCC_E2E_SOURCE_LIB"])
import functools
import temporary_model_policy as temporary_policy
import temporary_model_runtime as temporary_runtime
import model_policy
from fcc_vision import install
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, harness_settings
from free_claude_code.config.loader import settings_from_env

install()
lease = temporary_policy.find("temporary:" + os.environ["FCC_E2E_LEASE_ID"])
provider_port = int(os.environ["FCC_E2E_PROVIDER_PORT"])
temporary_runtime.BASE_URLS.update({
    "zenmux": f"http://127.0.0.1:{provider_port}/zenmux/v1",
    "open_router": f"http://127.0.0.1:{provider_port}/openrouter/v1",
})
free_model = os.environ["FCC_E2E_FREE_MODEL"]
snapshot = {
    "schema_version": 1,
    "source": model_policy.CATALOG_URL,
    "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    "sha256": "b" * 64,
    "data": [{
        "id": free_model,
        "pricing": {"prompt": "0", "completion": "0", "request": "0", "image": "0"},
        "architecture": {"input_modalities": ["text", "image"],
                         "output_modalities": ["text"]},
        "supported_parameters": ["tools", "tool_choice"],
        "context_length": 65536,
        "top_provider": {"context_length": 65536,
                         "max_completion_tokens": 4096},
    }],
}
model_policy._cached_catalog = lambda *_args, **_kwargs: snapshot
model_policy.load_catalog = lambda *_args, **_kwargs: snapshot

settings = settings_from_env({
    "PROXY_AUTH_ENABLED": True,
    "ANTHROPIC_AUTH_TOKEN": "synthetic-fcc-token",
    "ZENMUX_API_KEY": ["synthetic-zenmux-key"],
    "OPENROUTER_API_KEY": ["synthetic-openrouter-key"],
    "MESSAGING_PLATFORM": "none",
    "VOICE_NOTE_ENABLED": False,
})
settings = temporary_runtime.augment_settings(settings, [lease])
settings = harness_settings(settings)
app = build_inference_app(
    settings,
    runtime_factory=functools.partial(temporary_runtime.runtime_factory, leases=[lease]),
)
wrapped = ModelRoutingMiddleware(
    app,
    health_path=Path(os.environ["FCC_E2E_HEALTH_PATH"]),
    temporary_lease_ids=[lease["lease_id"]],
)
status = {
    "harness": "victron-claude",
    "vision_adapter": True,
    "context_admission_policy": 1,
    "model_routing_protocol": 1,
    "routing_headers": [model_policy.MODEL_HEADER, model_policy.RUN_HEADER],
    "configured_fallbacks": [],
    "gateway_only": False,
    "local_only": False,
    "temporary_model_protocol": 1,
    "temporary_lease_ids": [lease["lease_id"]],
}

class StatusAndInferenceApp:
    def __init__(self, inference_app):
        self.inference_app = inference_app

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope.get("path") == "/_harness/status"
                and scope.get("method") == "GET"):
            body = json.dumps(status).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.inference_app(scope, receive, send)

import uvicorn
uvicorn.run(StatusAndInferenceApp(wrapped), host="127.0.0.1",
            port=int(os.environ["FCC_E2E_SERVER_PORT"]), log_level="critical",
            access_log=False)
'''

FAKE_WORKER = r'''#!{python}
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request

print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
try:
    task = sys.stdin.read()
    arguments = sys.argv[1:]
    model_argument = arguments[arguments.index("--model") + 1]
    custom_headers = os.environ["ANTHROPIC_CUSTOM_HEADERS"]
    routed_headers = {
        key.strip(): value.strip()
        for key, value in (line.split(":", 1) for line in custom_headers.splitlines())
    }
    headers = {
        "Authorization": "Bearer " + "synthetic-fcc-token",
        "Anthropic-Version": "2023-06-01",
        "Content-Type": "application/json",
    }
    headers.update(routed_headers)
    payload = {
        "model": "haiku",
        "max_tokens": 128,
        "messages": [{"role": "user", "content": "Return a synthetic acknowledgement."}],
    }
    request = urllib.request.Request(
        f"http://{os.environ['HOST']}:{os.environ['PORT']}/v1/messages",
        data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            fcc_status = response.status
            fcc_body = json.loads(response.read())
    except urllib.error.HTTPError as error:
        fcc_status = error.code
        fcc_body = {"error": error.read().decode("utf-8", "replace")}

    if fcc_status != 200:
        raise RuntimeError("synthetic FCC request did not return HTTP 200")
    report = {
        "outcome": "succeeded",
        "summary": "Synthetic FCC loopback request and reporting call completed",
        "evidence": ["Actual FCC ASGI app returned HTTP 200 with synthetic assistant content."],
        "changes": [],
        "blockers": [],
    }
    mcp_requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "report_result", "arguments": report}},
    ]
    mcp_process = subprocess.run(
        [str(Path(__file__).resolve().parents[1] / "reporting" / "reporting-mcp")],
        input="".join(json.dumps(item) + "\n" for item in mcp_requests),
        capture_output=True, text=True, timeout=10, env=os.environ.copy())
    mcp_responses = [json.loads(line) for line in mcp_process.stdout.splitlines()]
    tools = mcp_responses[1]["result"]["tools"]
    call = next(item for item in mcp_responses if item.get("id") == 3)
    recorded = json.loads(call["result"]["content"][0]["text"])
    receipt = {
        "task": task,
        "model_argument": model_argument,
        "model_environment": os.environ["CLAUDE_HARNESS_MODEL"],
        "route_header": routed_headers.get("X-Harness-Model"),
        "run_header": routed_headers.get("X-Harness-Run-ID"),
        "fcc_status": fcc_status,
        "fcc_body": fcc_body,
        "reporting_exit_code": mcp_process.returncode,
        "reporting_tools": [item["name"] for item in tools],
        "reporting_recorded": recorded.get("recorded"),
        "reporting_independently_verified": recorded.get("independently_verified"),
    }
    Path(os.environ["FCC_E2E_WORKER_RECEIPT"]).write_text(
        json.dumps(receipt), encoding="utf-8")
    if fcc_status != 200 or mcp_process.returncode != 0 or not recorded.get("recorded"):
        raise RuntimeError("synthetic FCC or reporting protocol did not complete")
except Exception as error:
    print(f"synthetic worker failed: {type(error).__name__}", file=sys.stderr, flush=True)
    raise

print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "Synthetic FCC and report tool flow completed"}), flush=True)
'''

NETWORK_GUARD = r'''import os
import sys

log_path = os.environ.get("FCC_E2E_NETWORK_GUARD_LOG")
allowed = {"127.0.0.1", "::1"}

def host_of(address):
    if isinstance(address, tuple) and address:
        host = address[0]
        return host.decode() if isinstance(host, bytes) else host
    return None

def audit(event, args):
    if event in {"socket.connect", "socket.bind", "socket.sendto"}:
        address = args[1] if len(args) > 1 else None
        host = host_of(address)
        if host not in allowed:
            if log_path:
                with open(log_path, "a", encoding="utf-8") as output:
                    output.write(event + ":" + repr(address) + "\n")
            raise OSError("offline FCC integration permits loopback sockets only")
    elif event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        host = args[0] if args else None
        if isinstance(host, bytes):
            host = host.decode()
        if host not in allowed:
            if log_path:
                with open(log_path, "a", encoding="utf-8") as output:
                    output.write(event + ":" + repr(host) + "\n")
            raise OSError("offline FCC integration denies DNS and non-loopback destinations")

sys.addaudithook(audit)
'''


class LoopbackASGIServer:
    def __init__(self, script: Path, environment: dict[str, str], port: int):
        self.script = script
        self.environment = environment
        self.port = port
        self.process: subprocess.Popen[str] | None = None

    def start(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, str(self.script)], env=self.environment,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 10
        last_error = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                stdout, stderr = self.process.communicate()
                raise AssertionError(f"FCC ASGI server exited early: {stdout}\n{stderr}")
            try:
                with urllib_request(f"http://127.0.0.1:{self.port}/_harness/status") as response:
                    status = json.loads(response.read())
                if status.get("temporary_model_protocol") == 1:
                    return
            except OSError as error:
                last_error = error
                time.sleep(0.025)
        raise AssertionError(f"FCC ASGI server did not become ready: {last_error}")

    def stop(self) -> tuple[str, str]:
        if self.process is None:
            return "", ""
        if self.process.poll() is None:
            self.process.terminate()
        try:
            return self.process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            return self.process.communicate(timeout=5)


def urllib_request(url: str):
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(url, timeout=0.5)


class HarnessWorkerE2ETests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fcc-worker-e2e-")
        self.root = Path(self.temporary.name).resolve()
        self._copy_runner()
        self._prepare_synthetic_lease()
        self._start_provider()

    def tearDown(self):
        if getattr(self, "provider", None) is not None:
            self.provider.shutdown()
            self.provider.server_close()
            self.provider_thread.join(timeout=5)
        if getattr(self, "fcc_server", None) is not None:
            _stdout, _stderr = self.fcc_server.stop()
        self.temporary.cleanup()

    def _copy_runner(self):
        (self.root / "bin").mkdir()
        self.runner = self.root / "bin" / "harness"
        shutil.copy2(SOURCE, self.runner)
        (self.root / "lib").mkdir()
        modules = (
            "skills.py", "nofollow.py", "model_policy.py", "context_budget.py",
            "run_reports.py", "service_profiles.py", "kronos_profile.py", "gateway_policy.py",
            "temporary_model_policy.py", "routing_observation.py", "model_health.py",
            "provider_error_metadata.py",
            "local_model_runtime.py", "run_liveness.py", "liveness_store.py",
            "worker_instructions.py", "launch_lifetime.py", "stage_handoff.py",
            "verified_memory.py", "token_accounting.py", "tool_capabilities.py",
            "evidence_receipts.py", "evidence_task_contracts.py",
            "operation_contracts.py", "execution_backend.py", "worker_config.py",
        )
        for name in modules:
            shutil.copy2(LIB / name, self.root / "lib" / name)
        shutil.copytree(ROOT / "integrations", self.root / "integrations",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "reporting", self.root / "reporting",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "instructions", self.root / "instructions",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "mcp.workspace.json").write_text('{"mcpServers": {}}', encoding="utf-8")
        (self.root / "WORKER_CONTRACT.md").write_text("Synthetic offline integration fixture.\n", encoding="utf-8")
        (self.root / "home").mkdir(mode=0o700)
        self.guard_dir = self.root / "python-guard"
        self.guard_dir.mkdir(mode=0o700)
        (self.guard_dir / "sitecustomize.py").write_text(NETWORK_GUARD, encoding="utf-8")

    def _prepare_synthetic_lease(self):
        route_dir = self.root / "temporary-routes"
        route_dir.mkdir(mode=0o700)
        self.lease_path = route_dir / "leases.json"
        expires_at = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5))
        expires_at = expires_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        created = temporary_policy.enable_zenmux(
            ["workspace"], expires_at, provider_credit_limit_usd="0.00",
            confirm_provider_credit_limit=True, path=self.lease_path)
        self.lease = temporary_policy.find(created["selector"], path=self.lease_path)
        self.selector = created["selector"]
        self.fcc_model = created["fcc_model"]

    def _start_provider(self):
        self.provider = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticProvider)
        self.provider.requests = []
        self.provider_thread = threading.Thread(target=self.provider.serve_forever, daemon=True)
        self.provider_thread.start()

    def _reserve_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return listener.getsockname()[1]

    def _environment(self, server_port: int) -> dict[str, str]:
        guard_log = self.root / "network-guard.log"
        return {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
            "HOME": str(self.root / "home"),
            "TMPDIR": str(self.root),
            "PYTHONPATH": str(self.guard_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "NO_PROXY": "127.0.0.1,::1",
            "no_proxy": "127.0.0.1,::1",
            "CLAUDE_HARNESS_TEMPORARY_MODELS": str(self.lease_path),
            "HARNESS_REPORTING_PYTHON": sys.executable,
            "FCC_E2E_SOURCE_LIB": str(LIB),
            "FCC_E2E_PROVIDER_PORT": str(self.provider.server_port),
            "FCC_E2E_SERVER_PORT": str(server_port),
            "FCC_E2E_HEALTH_PATH": str(self.root / "fcc-health.jsonl"),
            "FCC_E2E_LEASE_ID": self.lease["lease_id"],
            "FCC_E2E_FREE_MODEL": FREE_MODEL,
            "FCC_E2E_NETWORK_GUARD_LOG": str(guard_log),
        }

    def _start_fcc_app(self, environment: dict[str, str], server_port: int) -> None:
        self.fcc_server = LoopbackASGIServer(self.root / "fcc-asgi.py", environment, server_port)
        self.fcc_server.script.write_text(FCC_STATUS_APP, encoding="utf-8")
        self.fcc_server.start()

    def test_real_runner_routes_worker_through_fcc_and_reporting_mcp_offline(self):
        server_port = self._reserve_port()
        environment = self._environment(server_port)
        self._start_fcc_app(environment, server_port)

        worker_path = self.root / "bin" / "fake-worker"
        worker_path.write_text(FAKE_WORKER.replace("{python}", sys.executable), encoding="utf-8")
        worker_path.chmod(0o700)
        worker_receipt = self.root / "worker-receipt.json"
        environment["FCC_E2E_WORKER_RECEIPT"] = str(worker_receipt)

        command = [
            sys.executable, str(self.runner), "run", "--prompt",
            "Synthetic request: route to the local FCC app and record a report.",
            "--model", self.selector, "--profile", "workspace", "--report-only",
            "--max-turns", "1", "--timeout", "30", "--proxy-port", str(server_port),
            "--executable", str(worker_path), "--lock-file", str(self.root / "desktop.lock"),
        ]
        process = subprocess.run(command, cwd=self.root, env=environment,
                                 capture_output=True, text=True, timeout=45)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(process.stderr, "")
        runner_result = json.loads(process.stdout)
        run_dir = Path(runner_result["artifacts"])
        status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
        result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
        worker = json.loads(worker_receipt.read_text(encoding="utf-8"))

        self.assertEqual(runner_result["status"], "completed")
        self.assertEqual(status["status"], "completed")
        self.assertEqual(status["task_outcome"], "succeeded")
        self.assertEqual(result["task_outcome"], "succeeded")
        self.assertEqual(status["report_source"], "report_result")
        self.assertEqual(result["report_source"], "report_result")
        self.assertEqual(result["worker_report"]["outcome"], "succeeded")
        self.assertFalse(result["independently_accepted"])

        expected_fcc_model = self.fcc_model
        self.assertEqual(expected_fcc_model,
                         "custom_" + self.lease["lease_id"] + "/" + temporary_policy.ZENMUX_MODEL)
        selection = runner_result["model_selection"]
        self.assertEqual(selection["requested_model"], self.selector)
        self.assertEqual(selection["fcc_model"], expected_fcc_model)
        self.assertEqual(selection["catalog_id"], temporary_policy.ZENMUX_MODEL)
        self.assertEqual(selection["temporary_runtime"]["provider"], "zenmux")
        self.assertEqual(runner_result["model"], expected_fcc_model)
        self.assertEqual(worker["model_argument"], expected_fcc_model)
        self.assertEqual(worker["model_environment"], expected_fcc_model)
        self.assertEqual(worker["route_header"], expected_fcc_model)
        self.assertEqual(worker["run_header"], runner_result["run_id"])

        self.assertEqual(worker["fcc_status"], 200)
        self.assertEqual(worker["fcc_body"]["content"], [
            {"type": "text", "text": "Synthetic FCC response"}])
        self.assertEqual(worker["reporting_exit_code"], 0)
        self.assertEqual(worker["reporting_tools"], ["report_result"])
        self.assertTrue(worker["reporting_recorded"])
        self.assertFalse(worker["reporting_independently_verified"])
        self.assertEqual(runner_result["control_tools"], ["mcp__reporting__report_result"])
        run_mcp = json.loads((run_dir / "mcp.run.json").read_text(encoding="utf-8"))
        self.assertEqual(run_mcp["mcpServers"]["reporting"]["command"],
                         str(self.root / "reporting" / "reporting-mcp"))

        self.assertEqual([item["path"] for item in self.provider.requests], [
            "/zenmux/v1/chat/completions", "/openrouter/v1/chat/completions"])
        primary, fallback = self.provider.requests
        self.assertEqual(primary["status"], 403)
        self.assertEqual(primary["model"], temporary_policy.ZENMUX_MODEL)
        self.assertEqual(primary["authorization"], "Bearer " + ZENMUX_KEY)
        self.assertEqual(fallback["status"], 200)
        self.assertEqual(fallback["model"], FREE_MODEL)
        self.assertEqual(fallback["authorization"], "Bearer " + OPENROUTER_KEY)
        self.assertTrue(all(item["client_host"] in {"127.0.0.1", "::1"}
                            for item in self.provider.requests))
        guard_log = self.root / "network-guard.log"
        self.assertFalse(guard_log.exists() and guard_log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
