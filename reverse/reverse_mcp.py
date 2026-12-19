#!/usr/bin/env python3
"""Opt-in static REA workflows over captured inputs and retained, bounded views."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from operation_contracts import dumps, parse_json, validate

VERSION = "6.9.0"
NPM_INTEGRITY = "sha512-KqDn1UR5BMqHoQ3MGAnPuWiSKwgdFaz1L/uUNgrKt+1W8kPtgYP8AWEOXIF1lDIOBVyPuYIIst2iamo1Wf3r8g=="
MAX_FILES, MAX_TREE, MAX_RESULT = 2000, 16 * 1024**2, 32 * 1024**2
MAX_OPERATIONS, MAX_RESPONSE, MAX_TOTAL_OUTPUT = 8, 16384, 256 * 1024
TIMEOUT = 90
ID = {"type": "string", "pattern": "^[0-9a-f]{32}$"}


def obj(properties, required):
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


TOOLS = [
    {"name": "rea_analyze", "description": "Statically analyze a directory or ASAR inside the task workdir using pinned REA. Captures all regular files, rejects links/oversize input, never runs target code. Retains full JSON; returns an ID and compact structural view.",
     "inputSchema": obj({"path": {"type": "string", "minLength": 1, "maxLength": 4096}}, ["path"])},
    {"name": "rea_read_result", "description": "Inspect retained REA JSON by JSON Pointer. Objects/arrays return paged child descriptors; small values are inline. Follow child pointers for details. String offsets count Unicode characters. Page completion is not full analysis coverage or proof of behavior.",
     "inputSchema": obj({"result_id": ID, "pointer": {"type": "string", "maxLength": 4096},
                        "offset": {"type": "integer", "minimum": 0, "maximum": MAX_RESULT},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 10}}, ["result_id"])},
    {"name": "rea_trace", "description": "Trace a literal feature seed through one retained JavaScript application analysis. Uses the captured graph, never reopens the target or starts a native engine. Static reachability is not runtime or causal proof.",
     "inputSchema": obj({"result_id": ID,
                        "kind": {"enum": ["node-id", "route", "string", "api", "channel", "module", "native-export"]},
                        "value": {"type": "string", "minLength": 1, "maxLength": 512},
                        "match": {"enum": ["exact", "contains"]},
                        "direction": {"enum": ["incoming", "outgoing", "both"]}},
                       ["result_id", "kind", "value"])},
    {"name": "rea_compare", "description": "Compare two retained JavaScript analyses with REA. Preserves ambiguous matches, unknowns and coverage limits in the full result. Does not execute either application or validate a replacement implementation.",
     "inputSchema": obj({"left_id": ID, "right_id": ID}, ["left_id", "right_id"])},
]
for tool in TOOLS:
    tool["annotations"] = {"readOnlyHint": True, "destructiveHint": False,
                           "idempotentHint": tool["name"] == "rea_read_result", "openWorldHint": False}
CATALOG = {tool["name"]: tool for tool in TOOLS}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_regular(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
            raise ValueError("Expected a regular file within the size limit")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(maximum + 1)
        after = os.fstat(fd)
        if len(raw) > maximum or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("File changed or exceeded its size limit")
        return raw
    finally:
        os.close(fd)


def open_directory(path):
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def capture(workdir, source, destination):
    """Pin source directories; a changing tree fails instead of omitting files."""
    path = Path(source)
    if ".." in path.parts:
        raise ValueError("Parent traversal is not allowed")
    if path.is_absolute():
        path = path.relative_to(workdir)
    if any(ord(char) < 32 for char in source):
        raise ValueError("Control characters are not allowed in paths")
    root_fd = open_directory(workdir)
    manifest, total = [], 0

    def copy(parent, name, target, relative, depth=0):
        nonlocal total
        if depth > 32 or len(manifest) >= MAX_FILES:
            raise ValueError("Input exceeds its entry or nesting limit")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if stat.S_ISDIR(before.st_mode):
                target.mkdir(mode=0o700)
                names = sorted(os.listdir(fd))
                if len(names) + len(manifest) > MAX_FILES:
                    raise ValueError("Input exceeds the entry limit; choose a smaller directory")
                manifest.append({"path": relative, "kind": "directory"})
                for child in names:
                    copy(fd, child, target / child, relative + "/" + child, depth + 1)
            elif stat.S_ISREG(before.st_mode):
                if len(manifest) >= MAX_FILES or before.st_size + total > MAX_TREE:
                    raise ValueError("Input exceeds 2000 entries or 16 MiB; choose a smaller target")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    raw = stream.read(MAX_TREE - total + 1)
                total += len(raw)
                if total > MAX_TREE:
                    raise ValueError("Input grew beyond 16 MiB")
                target.write_bytes(raw)
                target.chmod(0o600)
                manifest.append({"path": relative, "kind": "file", "bytes": len(raw), "sha256": digest(raw)})
            else:
                raise ValueError("Only directories and regular files are allowed; no links or special files")
            after = os.fstat(fd)
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError("Input changed during capture")
        finally:
            os.close(fd)

    try:
        parts = path.parts or (".",)
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            os.close(root_fd)
            root_fd = child
        info = os.stat(parts[-1], dir_fd=root_fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or path.suffix.lower() != ".asar"):
            raise ValueError("Select a directory or a regular .asar file")
        copy(root_fd, parts[-1], destination, ".")
    finally:
        os.close(root_fd)
    return {"entries": manifest, "bytes": total, "sha256": digest(dumps(manifest).encode()),
            "coverage": "All captured entries; not an atomic filesystem snapshot or complete behavioral analysis"}


def configured_node():
    configured = os.environ.get("REA_NODE_PATH")
    state_directory = ROOT / ".state"
    if not configured and state_directory.is_symlink():
        raise ValueError("Refusing to read REA runtime settings through a symlinked .state directory")
    settings_path = state_directory / "rea-extended.json"
    if not configured and (settings_path.exists() or settings_path.is_symlink()):
        settings = parse_json(read_regular(settings_path, 64 * 1024))
        env = settings.get("env", {}) if isinstance(settings, dict) else {}
        if not isinstance(env, dict):
            raise ValueError("REA runtime settings must contain an env object")
        configured = env.get("REA_NODE_PATH")
    if configured:
        candidate = Path(configured).expanduser()
        if not candidate.is_absolute() or not candidate.is_file() or not os.access(candidate, os.X_OK):
            raise ValueError("REA_NODE_PATH must be an absolute executable Node.js path")
        return str(candidate.resolve(strict=True))
    return shutil.which("node")


def runtime():
    package = ROOT / "reverse/node_modules/rea-agents"
    metadata = parse_json(read_regular(package / "package.json", 128 * 1024))
    lock = parse_json(read_regular(ROOT / "reverse/package-lock.json", 1024**2))
    pin = lock["packages"]["node_modules/rea-agents"]
    if metadata.get("version") != VERSION or pin.get("version") != VERSION or pin.get("integrity") != NPM_INTEGRITY:
        raise ValueError("REA installation or lock does not match reviewed 6.9.0; use npm ci in reverse/")
    node = configured_node()
    if not node:
        raise ValueError("Node.js is required")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=5, check=True).stdout.strip()
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise ValueError("Cannot identify Node.js")
    major, minor, patch = map(int, match.groups())
    parsed = (major, minor, patch)
    if not ((22, 23, 4) <= parsed < (23, 0, 0)
            or (24, 22, 1) <= parsed < (25, 0, 0)
            or parsed >= (26, 12, 1)):
        raise ValueError("REA 6.9.0 requires Node ^22.23.4, ^24.22.1, or >=26.12.1")
    script = package / "scripts/rea.mjs"
    read_regular(script, 65536)
    read_regular(package / "dist/cli.js", MAX_RESULT)
    return [node, str(script)]


def execute(command, directory, output, timeout=TIMEOUT):
    """No shell, package runner, inherited credentials, or target execution."""
    node_directory = str(Path(command[0]).resolve(strict=True).parent)
    environment = {"PATH": os.pathsep.join((node_directory, os.defpath)), "HOME": str(directory), "TMPDIR": str(directory),
                   "LANG": "en_US.UTF-8", "NODE_OPTIONS": "--max-old-space-size=512",
                   "NO_COLOR": "1", "DO_NOT_TRACK": "1"}
    def limits():
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_RESULT, MAX_RESULT))
    with output.open("xb") as stdout, (directory / "stderr.txt").open("xb") as stderr:
        child = subprocess.Popen(command, cwd=directory, env=environment, stdin=subprocess.DEVNULL,
                                 stdout=stdout, stderr=stderr, start_new_session=True, preexec_fn=limits)
        try:
            deadline = time.monotonic() + timeout
            while not os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, timeout)
                time.sleep(0.02)
        finally:
            # Keep the leader unreaped until its group is cleaned. This also
            # covers helper processes left behind by an exited CLI.
            try:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(child.pid, sig)
                    except ProcessLookupError:
                        break
                    except PermissionError:
                        # Darwin can return EPERM for a group containing only
                        # its unreaped zombie. Never ignore a live member.
                        rows = subprocess.check_output(
                            ["/bin/ps", "-axo", "pgid=,stat="], text=True, timeout=5)
                        if any(int(parts[0]) == child.pid and not parts[1].startswith("Z")
                               for row in rows.splitlines() if len(parts := row.split()) == 2):
                            raise
                        break
                    if sig == signal.SIGTERM:
                        time.sleep(0.05)
            finally:
                code = child.wait(timeout=5)
        if code:
            raise ValueError(f"REA exited with status {code}; retained stderr.txt is diagnostic data")


def pointer_token(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def project(value, pointer="", offset=0, limit=10):
    selected = value
    if pointer:
        if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
            raise ValueError("Use a valid JSON Pointer from the returned view")
        for token in pointer[1:].split("/"):
            token = token.replace("~1", "/").replace("~0", "~")
            if isinstance(selected, list):
                if not re.fullmatch(r"0|[1-9][0-9]*", token):
                    raise ValueError("Invalid array index")
                selected = selected[int(token)]
            elif isinstance(selected, dict):
                selected = selected[token]
            else:
                raise ValueError("Pointer descends through a scalar")
    if isinstance(selected, (dict, list)):
        keys = list(selected) if isinstance(selected, dict) else list(range(len(selected)))
        if offset > len(keys):
            raise ValueError("Offset is past the selected value")
        items = []
        for key in keys[offset:offset + limit]:
            child = selected[key]
            item = {"pointer": pointer + "/" + pointer_token(key), "key": key,
                    "type": type(child).__name__}
            if len(dumps(child).encode()) <= 768 and len(str(key).encode()) <= 512:
                item["value"] = child
            else:
                item["length"] = len(child) if isinstance(child, (dict, list, str)) else None
                item["detail_omitted"] = True
            items.append(item)
        end = offset + len(items)
        return {"pointer": pointer, "kind": "object" if isinstance(selected, dict) else "array",
                "items": items, "total_items": len(keys), "next_offset": end if end < len(keys) else None}
    if isinstance(selected, str):
        if offset > len(selected):
            raise ValueError("Offset is past the selected string")
        end = min(len(selected), offset + 2048)
        return {"pointer": pointer, "kind": "string", "text": selected[offset:end],
                "offset_unit": "Unicode characters", "next_offset": end if end < len(selected) else None}
    if offset:
        raise ValueError("A scalar has no nonzero offset")
    return {"pointer": pointer, "value": selected, "next_offset": None}


class Session:
    def __init__(self, workdir, artifacts, command=None):
        if not workdir or not artifacts or not Path(workdir).is_absolute() or not Path(artifacts).is_absolute():
            raise ValueError("Explicit absolute task workdir and run artifacts are required")
        self.workdir = Path(workdir).resolve(strict=True)
        artifacts = Path(artifacts).resolve(strict=True)
        self.command = runtime() if command is None else command
        self.directory = Path(tempfile.mkdtemp(prefix="rea-", dir=artifacts))
        self.records, self.operations, self.calls, self.output_bytes = {}, 0, 0, 0

    def record(self, identifier, analysis=False):
        record = self.records[identifier]
        if analysis and record["kind"] != "analysis":
            raise ValueError("This operation needs an analysis result, not a trace or comparison")
        raw = read_regular(record["path"], MAX_RESULT)
        if digest(raw) != record["sha256"]:
            raise ValueError("Retained result changed; refusing to use it")
        return record, parse_json(raw)

    def call(self, name, args):
        if name not in CATALOG:
            raise ValueError("Unknown REA tool")
        validate(args, CATALOG[name]["inputSchema"])
        self.calls += 1
        if self.calls > 128:
            raise ValueError("REA session call limit reached")
        if name == "rea_read_result":
            record, value = self.record(args["result_id"])
            result = {**self.reference(record), "view": project(value, args.get("pointer", ""),
                       args.get("offset", 0), args.get("limit", 10))}
        else:
            if self.operations >= MAX_OPERATIONS:
                raise ValueError("REA session permits eight analysis/trace/compare operations")
            self.operations += 1
            directory = Path(tempfile.mkdtemp(prefix="operation-", dir=self.directory))
            capture_info, parents = None, []
            if name == "rea_analyze":
                requested = Path(args["path"])
                requested = requested if requested.is_absolute() else self.workdir / requested
                if self.directory.is_relative_to(requested.absolute()):
                    raise ValueError("Input contains this run's artifacts; choose a separate application directory")
                target = directory / ("input.asar" if Path(args["path"]).suffix.lower() == ".asar" else "input")
                capture_info = capture(self.workdir, args["path"], target)
                (directory / "capture.json").write_text(dumps(capture_info))
                command, kind = ["analyze-javascript-application", str(target)], "analysis"
            elif name == "rea_trace":
                _, value = self.record(args["result_id"], analysis=True)
                parents = [args["result_id"]]
                payload = {"application": value, "seed": {"kind": args["kind"], "value": args["value"],
                           "match": args.get("match", "exact"), "case_sensitive": True},
                           "direction": args.get("direction", "both")}
                command, kind = ["trace-application-feature"], "trace"
            else:
                if args["left_id"] == args["right_id"]:
                    raise ValueError("Choose two distinct retained analyses")
                _, left = self.record(args["left_id"], analysis=True)
                _, right = self.record(args["right_id"], analysis=True)
                parents = [args["left_id"], args["right_id"]]
                payload = {"left": left, "right": right}
                command, kind = ["compare-application-versions"], "comparison"
            if name != "rea_analyze":
                input_path = directory / "request.json"
                input_path.write_text(dumps(payload))
                command.append(str(input_path))
            output = directory / "result.json"
            execute([*self.command, *command, "--json"], directory, output)
            raw = read_regular(output, MAX_RESULT)
            value = parse_json(raw)
            if not isinstance(value, dict) or "error" in value or not isinstance(value.get("evidence_id"), str):
                raise ValueError("REA did not return successful Evidence; inspect retained result.json")
            identifier = os.urandom(16).hex()
            record = {"result_id": identifier, "kind": kind, "path": str(output), "sha256": digest(raw),
                      "bytes": len(raw), "rea_version": VERSION, "parent_ids": parents,
                      "evidence_id": value["evidence_id"], "capture_sha256": capture_info["sha256"] if capture_info else None}
            self.records[identifier] = record
            (directory / "receipt.json").write_text(dumps(record))
            result = {**self.reference(record), "view": project(value)}
        result.update(ok=True, independent_acceptance=False, interpretation="Static evidence; preserve coverage, limitations and unknowns")
        size = len(dumps(result).encode())
        if size > MAX_RESPONSE or size + self.output_bytes > MAX_TOTAL_OUTPUT:
            raise ValueError("REA view output limit reached; request a smaller page or narrower pointer")
        self.output_bytes += size
        return result

    @staticmethod
    def reference(record):
        return dict(record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["mcp", "check"], nargs="?", default="mcp")
    os.umask(0o077)
    if parser.parse_args().command == "check":
        try:
            runtime()
            print(dumps({"compatible": True, "rea_version": VERSION, "tool_names": list(CATALOG),
                         "target_executed": False, "network_used": False, "max_input_bytes": MAX_TREE}))
            return 0
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            print(dumps({"compatible": False, "error": str(error), "install": "Run npm ci --ignore-scripts in reverse/"}))
            return 1
    session = None
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    while line := sys.stdin.buffer.readline(16385):
        if len(line) > 16384:
            return 2
        try:
            request = parse_json(line)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError("Invalid JSON-RPC request")
            if "id" not in request:
                continue
            response = {"jsonrpc": "2.0", "id": request["id"]}
            if type(request["id"]) not in (int, str, type(None)):
                raise ValueError("Invalid request ID")
            if request.get("method") == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "harness-rea", "version": "1"}}
            elif request.get("method") == "tools/list":
                result = {"tools": TOOLS}
            elif request.get("method") == "ping":
                result = {}
            elif request.get("method") == "tools/call":
                try:
                    params = request.get("params", {})
                    name, args = params.get("name"), params.get("arguments", {})
                    if name not in CATALOG:
                        raise ValueError("Unknown tool")
                    validate(args, CATALOG[name]["inputSchema"])
                    if session is None:
                        session = Session(os.environ.get("CLAUDE_HARNESS_WORKDIR"),
                                          os.environ.get("CLAUDE_HARNESS_ARTIFACT_DIR"))
                    payload = session.call(name, args)
                except (OSError, ValueError, KeyError, IndexError, RecursionError, subprocess.SubprocessError) as error:
                    payload = {"ok": False, "error": str(error)[:2048], "independent_acceptance": False,
                               "retry_policy": "Inspect retained artifacts; do not blindly replay analysis"}
                result = {"content": [{"type": "text", "text": dumps(payload)}], "isError": not payload["ok"]}
            else:
                print(dumps({**response, "error": {"code": -32601, "message": "Method not found"}}), flush=True)
                continue
            print(dumps({**response, "result": result}), flush=True)
        except (ValueError, TypeError, AttributeError, UnicodeError, RecursionError):
            print(dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
