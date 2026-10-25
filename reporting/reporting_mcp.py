"""Stdio MCP control tool for a bounded worker's final self-report."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import run_reports

MAX_REQUEST = 128 * 1024
TOOL = {"name": "report_result", "description": (
    "Record the final worker self-report once for this run. Call only after all task actions and checks. "
    "Supply observed evidence; a recorded report is not independent acceptance. "
    "Never include passwords, tokens, authorization URLs or other credentials. "
    "Use partial when a dispatched change has an uncertain outcome; do not retry the action to fix reporting."
), "inputSchema": run_reports.REPORT_SCHEMA,
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}}


def tool_definition():
    required = False
    directory = os.environ.get("HARNESS_RUN_DIR")
    if directory:
        try:
            required = run_reports.evidence_required(Path(directory))
        except run_reports.ReportError:
            pass  # Calls fail closed on invalid/missing context; discovery stays read-only.
    return {**TOOL, "inputSchema": run_reports.report_schema(required)}


def dispatch(name: object, arguments: object) -> dict:
    try:
        if name != TOOL["name"]:
            raise run_reports.ReportError("TOOL_DENIED", "Tool is absent from the reporting catalog.")
        directory = os.environ.get("HARNESS_RUN_DIR")
        if not directory:
            raise run_reports.ReportError("MISSING_CONTEXT", "HARNESS_RUN_DIR is required; launch with the harness runner.")
        return run_reports.store_report(Path(directory), arguments)
    except run_reports.ReportError as error:
        result = {"ok": False, "code": error.code, "error": str(error), "recorded": False}
        if error.correction is not None:
            result["correction"] = error.correction
        return result
    except Exception:
        return {"ok": False, "code": "REPORT_FAILED", "error": "Reporting failed; inspect the run record before retrying.", "recorded": None}


def handle(request: object) -> dict | None:
    if not isinstance(request, dict) or "id" not in request:
        return None
    if (request.get("jsonrpc") != "2.0" or type(request["id"]) not in (str, int, type(None))
            or not isinstance(request.get("method"), str)):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    response = {"jsonrpc": "2.0", "id": request["id"]}
    method = request["method"]
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "claude-harness-reporting", "version": "1.0.0"}}
    elif method == "tools/list":
        result = {"tools": [tool_definition()]}
    elif method == "ping":
        result = {}
    elif method == "tools/call":
        params = request.get("params")
        value = dispatch(params.get("name"), params.get("arguments")) if isinstance(params, dict) else {
            "ok": False, "code": "INVALID_REQUEST", "error": "Tool parameters must be an object.", "recorded": False}
        result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, allow_nan=False)}],
                  "isError": value.get("ok") is not True}
    else:
        response["error"] = {"code": -32601, "message": "Method not found"}
        return response
    response["result"] = result
    return response


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Show the exact local tool catalog without creating a report.")
    args = parser.parse_args()
    os.umask(0o077)
    if args.check:
        print(json.dumps({"compatible": True, "tool_names": [TOOL["name"]], "network_used": False,
                          "run_directory_required_for_calls": True, "independent_acceptance": False}))
        return
    while True:
        line = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if not line:
            break
        if len(line) > MAX_REQUEST:
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32600, "message": "Request exceeds 128 KiB limit"}}), flush=True)
            break
        try:
            def no_duplicates(pairs):
                output = {}
                for key, value in pairs:
                    if key in output:
                        raise ValueError("duplicate key")
                    output[key] = value
                return output
            request = json.loads(line, object_pairs_hook=no_duplicates,
                                 parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
            response = handle(request)
        except (ValueError, UnicodeError, RecursionError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON request"}}
        if response is not None:
            print(json.dumps(response, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
