"""Small, client-neutral stdio MCP control plane; worker catalogs stay unchanged."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
MAX_REQUEST = 128 * 1024
MAX_RESPONSE = 64 * 1024
MAX_WAIT_REQUESTS = 4
MAX_CONTROL_REQUESTS = 2
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")


def schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def string(limit=512, **extra):
    return {"type": "string", "minLength": 1, "maxLength": limit, **extra}


def integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def tool(name, description, properties, required=(), read=False, idempotent=False):
    return {"name": name, "description": description, "inputSchema": schema(properties, required),
            "annotations": {"readOnlyHint": read, "destructiveHint": not read,
                            "idempotentHint": idempotent, "openWorldHint": not read}}


TOOLS = [
    tool("harness_capabilities", "Discover profiles/tools, models, jobs, memory, skills or recipes on demand. Start with summary.", {
        "topic": string(enum=["summary", "profile", "models", "jobs", "memory", "skills", "recipes"]),
        "profile": string(40), "repo": string(4096), "query": string(256), "limit": integer(1, 10), "offset": integer(0, 10000)}, read=True),
    tool("harness_submit", "Queue a bounded FCC worker. Reuse the same idempotency key for retries. Read workspace tasks cannot edit; edit tasks use a clean Git worktree. Results need independent acceptance.", {
        "idempotency_key": string(128), "task": string(32768), "workdir": string(4096),
        "profile": string(40), "mode": string(enum=["read", "edit", "act"]),
        "only_tools": {"type": "array", "items": string(120), "minItems": 1, "maxItems": 32, "uniqueItems": True},
        "model": string(160), "timeout": {"type": "number", "minimum": 1, "maximum": 7200},
        "skills": {"type": "array", "items": string(63), "minItems": 0, "maxItems": 8, "uniqueItems": True},
        "recipe": string(63),
        "max_turns": integer(1, 100), "acceptance_criteria": string(8192), "base_commit": string(64),
        "continue_browser_from": string(80), "handoff_from": string(80), "candidate_id": string(80)},
        ("idempotency_key", "task", "workdir", "acceptance_criteria"), idempotent=True),
    tool("harness_wait", "Wait up to 20 seconds for job events after cursor. Keep the returned cursor; reconnect using the same job ID.", {
        "job_id": string(80), "cursor": integer(0, 2147483647), "timeout": {"type": "number", "minimum": 0, "maximum": 20}},
        ("job_id",)),
    tool("harness_result", "Read a bounded job report and artifact references. Process completion and worker success are not independent acceptance.", {
        "job_id": string(80)}, ("job_id",)),
    tool("harness_cancel", "Request cooperative cancellation. Already dispatched actions may be partial; inspect evidence before retrying.", {
        "job_id": string(80)}, ("job_id",), idempotent=True),
]
BY_NAME = {entry["name"]: entry for entry in TOOLS}


def validate(value, definition):
    """Validate this deliberately small schema subset without an extra dependency."""
    kind = definition["type"]
    if kind == "object":
        if not isinstance(value, dict) or set(value) - set(definition["properties"]):
            raise ValueError("Expected an object with documented fields only")
        if not set(definition["required"]).issubset(value):
            raise ValueError("Missing required fields")
        for key, item in value.items():
            validate(item, definition["properties"][key])
    elif kind == "string":
        if not isinstance(value, str) or not definition.get("minLength", 0) <= len(value) <= definition["maxLength"] or "\x00" in value:
            raise ValueError("String is empty, invalid or exceeds its bound")
        if "enum" in definition and value not in definition["enum"]:
            raise ValueError("Unsupported selection")
    elif kind in {"integer", "number"}:
        if type(value) not in ((int,) if kind == "integer" else (int, float)) or not definition["minimum"] <= value <= definition["maximum"]:
            raise ValueError("Number is outside its documented bound")
    elif kind == "array":
        if not isinstance(value, list) or not definition["minItems"] <= len(value) <= definition["maxItems"]:
            raise ValueError("Array is outside its documented bound")
        for item in value:
            validate(item, definition["items"])
        if definition.get("uniqueItems") and len(set(value)) != len(value):
            raise ValueError("Array must contain unique items")


class Server:
    def __init__(self, store):
        self.store = store
        self.initialized = False

    def dispatch(self, name, arguments):
        if name not in BY_NAME:
            raise ValueError("Tool is absent from the coordinator catalog")
        validate(arguments, BY_NAME[name]["inputSchema"])
        if name == "harness_capabilities":
            topic = arguments.get("topic", "summary")
            if topic == "summary":
                return {**self.store.capabilities(), "max_wait_seconds": 20,
                        "queue_progress": "Connected MCP servers reconcile every two seconds; reconnect to resume queued dispatch."}
            if topic in {"skills", "recipes"}:
                import skills
                import task_recipes
                page = {"query": arguments.get("query", ""), "limit": arguments.get("limit", 10),
                        "offset": arguments.get("offset", 0)}
                return (skills.discover(self.store.harness_root / "skills", **page)
                        if topic == "skills" else task_recipes.discover(**page))
            if topic == "jobs":
                return {"jobs": self.store.list(limit=arguments.get("limit", 10))}
            if topic == "models":
                import model_policy
                return {"models": model_policy.REGISTRY, "default_policy": "exact-tool modality and profile default; explicit route; no paid fallback",
                        "availability": "Registry only. Submission/runner checks a fresh public catalog before inference."}
            if topic == "profile":
                # Import the runner as definitions only: it never executes main here.
                import runpy
                runner = runpy.run_path(str(ROOT / "bin/harness"), run_name="coordinator_catalog")
                profile = arguments.get("profile", "workspace")
                if profile not in runner["PROFILES"]:
                    raise ValueError("Unknown profile")
                import tool_capabilities
                names = runner["permitted_tools"](profile)
                return {"profile": profile, "tools": names,
                        "tool_capabilities": [tool_capabilities.describe(name, profile) for name in names],
                        "exact_tool_requirements": tool_capabilities.requirements(profile, names),
                        "desktop_lock": runner["uses_desktop_lock"](profile),
                        "filesystem_not_sandbox": True}
            if topic == "memory":
                import verified_memory
                repo = Path(arguments.get("repo", "")).expanduser().resolve()
                if not arguments.get("repo") or not any(repo.is_relative_to(root) for root in self.store.allowed_roots):
                    raise ValueError("Memory requires a repository within the configured roots")
                return verified_memory.search(ROOT, repo=str(repo), query=arguments.get("query", ""), limit=arguments.get("limit", 5))
        if name == "harness_submit":
            return self.store.submit(**arguments)
        if name == "harness_wait":
            return self.store.wait(**arguments)
        if name == "harness_result":
            return self.store.result(**arguments)
        if name == "harness_cancel":
            return self.store.cancel(**arguments)
        raise ValueError("Unsupported operation")

    def handle(self, request):
        invalid = request_error(request)
        if invalid is not None:
            return invalid
        if "id" not in request:
            return None  # Notifications never have responses.
        identity = request["id"]
        method = request["method"]
        params = request.get("params", {})
        if method == "initialize":
            requested = params.get("protocolVersion")
            self.initialized = True
            result = {"protocolVersion": requested if requested in PROTOCOLS else PROTOCOLS[-1],
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "fcc-harness", "version": "1.0.0"}}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return rpc_error(identity, -32002, "Initialize first")
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                value = self.dispatch(params.get("name"), params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": bounded_json(value)}], "isError": False}
            except ValueError as error:
                result = {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(error)[:800]})}], "isError": True}
            except Exception:
                # Logs and tasks may contain private inputs. Do not echo exceptions.
                result = {"content": [{"type": "text", "text": '{"ok":false,"error":"Coordinator operation failed. Inspect local job evidence before retrying."}'}], "isError": True}
        else:
            return rpc_error(identity, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": identity, "result": result}


def bounded_json(value):
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(text.encode("utf-8")) > MAX_RESPONSE:
        raise ValueError("Result exceeds 64 KiB; inspect local evidence instead")
    return text


def rpc_error(identity, code, message):
    return {"jsonrpc": "2.0", "id": identity, "error": {"code": code, "message": message}}


def request_error(request):
    """Validate the envelope before admission, including overloaded connections."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return rpc_error(None, -32600, "Invalid request")
    if "id" not in request:
        return None
    identity = request["id"]
    if (type(identity) not in (str, int) or isinstance(identity, str) and len(identity) > 128
            or type(identity) is int and not -(2 ** 53 - 1) <= identity <= 2 ** 53 - 1):
        return rpc_error(None, -32600, "Invalid request ID")
    if not isinstance(request.get("params", {}), dict):
        return rpc_error(identity, -32602, "Invalid parameters")
    return None


def encode_response(response):
    text = json.dumps(response, ensure_ascii=False, allow_nan=False)
    if len(text.encode("utf-8")) > MAX_RESPONSE:
        identity = response.get("id")
        if not (type(identity) is str and len(identity) <= 128 or type(identity) is int and abs(identity) < 2 ** 53):
            identity = None
        return json.dumps(rpc_error(identity, -32000, "Response exceeds 64 KiB; inspect local evidence instead"))
    return text


def parse_json(line):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate key")
            result[key] = value
        return result
    return json.loads(line, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite number")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-root", type=Path, action="append", required=True, help="Trusted host-configured workspace root; repeatable")
    parser.add_argument("--state-dir", type=Path, default=ROOT / ".state/coordinator")
    parser.add_argument("--max-running", type=int, default=2, choices=range(1, 9))
    parser.add_argument("--check", action="store_true", help="Print protocol/catalog metadata without starting workers")
    args = parser.parse_args()
    os.umask(0o077)
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        parser.error("Delegated workers cannot host a coordinator; launch from the trusted parent CLI")
    if args.check:
        print(json.dumps({"tool_names": list(BY_NAME), "catalog_bytes": len(json.dumps(TOOLS).encode()),
                          "protocol_versions": PROTOCOLS, "transport": "stdio", "worker_inheritance": False}))
        return
    from coordinator_jobs import Store
    store = Store(args.state_dir, harness_root=ROOT, allowed_roots=args.allow_root, max_running=args.max_running)
    server = Server(store)
    output_lock = threading.Lock()
    wait_slots = threading.BoundedSemaphore(MAX_WAIT_REQUESTS)
    control_slots = threading.BoundedSemaphore(MAX_CONTROL_REQUESTS)
    stop = threading.Event()

    def emit(response):
        if response is not None:
            with output_lock:
                print(encode_response(response), flush=True)

    def serve(request, slots):
        try:
            emit(server.handle(request))
        finally:
            slots.release()

    def maintain():
        while not stop.wait(2):
            if server.initialized:
                try:
                    store.tick()
                except Exception:
                    print("Coordinator reconciliation deferred; inspect local state.", file=sys.stderr)

    threading.Thread(target=maintain, daemon=True).start()
    # Admission matches each pool's capacity: excess requests are rejected, not
    # queued, and long polls cannot consume the control tools' reserved workers.
    with (
        ThreadPoolExecutor(max_workers=MAX_WAIT_REQUESTS, thread_name_prefix="mcp-wait") as wait_pool,
        ThreadPoolExecutor(max_workers=MAX_CONTROL_REQUESTS, thread_name_prefix="mcp-control") as control_pool,
    ):
        try:
            while True:
                line = sys.stdin.buffer.readline(MAX_REQUEST + 1)
                if not line:
                    break
                if len(line) > MAX_REQUEST:
                    emit(rpc_error(None, -32600, "Request exceeds 128 KiB"))
                    break
                try:
                    request = parse_json(line)
                except (ValueError, UnicodeError, RecursionError):
                    emit(rpc_error(None, -32700, "Invalid JSON request"))
                    continue
                invalid = request_error(request)
                if invalid is not None:
                    emit(invalid)
                    continue
                if "id" not in request:
                    continue
                if request["method"] == "tools/call" and server.initialized:
                    waiting = request.get("params", {}).get("name") == "harness_wait"
                    pool, slots, limit, lane = (
                        (wait_pool, wait_slots, MAX_WAIT_REQUESTS, "wait") if waiting else
                        (control_pool, control_slots, MAX_CONTROL_REQUESTS, "control")
                    )
                    if slots.acquire(blocking=False):
                        pool.submit(serve, request, slots)
                    else:
                        emit(rpc_error(request["id"], -32000, f"{limit} {lane} requests are already in flight; retry later"))
                else:
                    emit(server.handle(request))
        finally:
            stop.set()


if __name__ == "__main__":
    main()
