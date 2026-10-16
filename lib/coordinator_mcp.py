"""Small, client-neutral stdio MCP control plane; worker catalogs stay unchanged."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
MAX_REQUEST = 128 * 1024
MAX_RESPONSE = 64 * 1024
MAX_WAIT_REQUESTS = 4
MAX_CONTROL_REQUESTS = 2
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")


from coordinator_operations import MCP_NAMES, build_registry, mcp_tools, schema, string, integer
from operation_contracts import parse_json, validate
from coordinator_maintenance import MaintenanceLease

TOOLS = mcp_tools()
BY_NAME = {entry["name"]: entry for entry in TOOLS}


class Server:
    def __init__(self, store):
        self.store = store
        self.operations = build_registry(store)
        self.initialized = False

    def dispatch(self, name, arguments):
        if not isinstance(name, str) or name not in MCP_NAMES:
            raise ValueError("Tool is absent from the coordinator catalog")
        return self.operations.execute(MCP_NAMES[name], arguments)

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-root", type=Path, action="append", required=True, help="Trusted host-configured workspace root; repeatable")
    parser.add_argument("--state-dir", type=Path, default=ROOT / ".state/coordinator")
    parser.add_argument("--max-running", type=int, default=2, choices=range(1, 9))
    parser.add_argument("--check", action="store_true", help="Print protocol/catalog metadata without starting workers")
    parser.add_argument("--backend", choices=("fcc", "claude-native"), help="Execution policy; defaults to the installation")
    parser.add_argument("--auth", choices=("subscription", "api"), help="Native authentication policy")
    args = parser.parse_args()
    os.umask(0o077)
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        parser.error("Delegated workers cannot host a coordinator; launch from the trusted parent CLI")
    if args.check:
        print(json.dumps({"tool_names": list(BY_NAME), "catalog_bytes": len(json.dumps(TOOLS).encode()),
                          "protocol_versions": PROTOCOLS, "transport": "stdio", "worker_inheritance": False}))
        return
    from coordinator_jobs import Store
    from runtime_identity import RuntimeMismatchError
    store = Store(args.state_dir, harness_root=ROOT, allowed_roots=args.allow_root, max_running=args.max_running,
                  backend=args.backend, auth=args.auth)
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
        # A permanent kernel lock elects one maintainer across every stdio
        # client sharing this pool. A closed/crashed owner releases it without
        # PID guessing, lease expiry or another daemon process.
        lease = None
        next_warning = 0
        try:
            while not stop.wait(2):
                if not server.initialized:
                    continue
                try:
                    if lease is None:
                        lease = MaintenanceLease(store.state_dir)
                    if lease.acquire():
                        result = store.tick()
                        if result and result.get("deferred_jobs") and time.monotonic() >= next_warning:
                            print("Coordinator job reconciliation deferred; inspect local job evidence.", file=sys.stderr)
                            next_warning = time.monotonic() + 60
                except RuntimeMismatchError:
                    print("Coordinator runtime changed; reconnect this client before mutations.", file=sys.stderr)
                    break
                except Exception:
                    if time.monotonic() >= next_warning:
                        print("Coordinator reconciliation deferred; inspect local state.", file=sys.stderr)
                        next_warning = time.monotonic() + 60
        finally:
            if lease is not None:
                lease.close()

    maintenance = threading.Thread(target=maintain, daemon=True, name="coordinator-maintenance")
    maintenance.start()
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
            # Release ownership before waiting for in-flight protocol workers.
            # A maintainer already reconciling must finish before its lock can
            # be released; its thread owns that lifetime, never the reader.
            maintenance.join(timeout=1)


if __name__ == "__main__":
    main()
