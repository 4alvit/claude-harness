#!/usr/bin/env python3
"""Read-only, bounded semantic queries against a private source snapshot."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

SERENA_REVISION = "262c0e3f12184bb874e66885c835a9635e625042"
MAX_FILES, MAX_FILE, MAX_TREE = 5000, 2 * 1024**2, 64 * 1024**2
MAX_RESPONSE, TOTAL_RESPONSE = 32768, 128 * 1024
SUPPORTED = {".py", ".pyi", ".go", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
CONFIGS = {"go.mod"}
BACKEND_TOOLS = {"get_symbols_overview", "find_symbol", "find_referencing_symbols"}


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


COMMON = {"path": {"type": "string", "description": "Source file relative to the workdir; no symlinks."},
          "offset": {"type": "integer", "minimum": 0, "maximum": MAX_RESPONSE},
          "limit": {"type": "integer", "minimum": 256, "maximum": 8000}}
TOOLS = [
    {"name": "semantic_outline", "description": "List source symbols in an immutable task snapshot using Serena LSP. Bounded text pages with snapshot and query hashes; no edits.",
     "inputSchema": obj({**COMMON, "depth": {"type": "integer", "minimum": 0, "maximum": 2}}, ("path",))},
    {"name": "semantic_definition", "description": "Find a named symbol definition in one snapshot source file. Symbol name paths use Class/method. No external project access or edits.",
     "inputSchema": obj({**COMMON, "symbol": {"type": "string"}, "include_body": {"type": "boolean"}}, ("path", "symbol"))},
    {"name": "semantic_references", "description": "Find references within the captured project to a symbol defined in path. Coverage is limited to captured source and available LSP dependencies; inspect completeness before acceptance.",
     "inputSchema": obj({**COMMON, "symbol": {"type": "string"}}, ("path", "symbol"))},
]


def digest(value):
    return hashlib.sha256(value).hexdigest()


def regular_bytes(root, relative):
    """Open through pinned directory descriptors without following symlinks."""
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(x in {".", ".."} for x in parts):
        raise ValueError("Invalid relative source path")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        source = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
                raise ValueError("Source must be regular and at most 2 MiB")
            data = stream.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError("Source exceeds 2 MiB")
        return data
    finally:
        os.close(fd)


def source_files(root):
    """Only Git-visible supported sources; never copy project execution settings."""
    # Git's filesystem monitor can execute a command from repository config even
    # for ls-files. This inventory must not run project-provided hooks/helpers.
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    command = ["git", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
               "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env=environment, bufsize=0)
    output, deadline = bytearray(), time.monotonic() + 10
    try:
        with selectors.DefaultSelector() as ready:
            ready.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not ready.select(remaining):
                    raise ValueError("Source inventory timed out")
                block = os.read(process.stdout.fileno(), 65536)
                if not block:
                    break
                output.extend(block)
                if len(output) > 2 * 1024**2:
                    raise ValueError("Source inventory exceeds 2 MiB")
        if process.wait(timeout=max(.001, deadline - time.monotonic())):
            raise ValueError("Source inventory requires a readable Git workdir")
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
    names = sorted(set(bytes(output).decode("utf-8").rstrip("\0").split("\0")))
    selected = []
    for name in names:
        path = Path(name)
        if any(part.startswith(".") or part in {"node_modules", "vendor", "dist", "build"} for part in path.parts):
            continue
        if path.suffix in SUPPORTED or path.name in CONFIGS:
            selected.append(name)
    if not selected or len(selected) > MAX_FILES:
        raise ValueError("Snapshot needs 1–5000 supported Git-visible source files")
    return selected


def capture(root):
    files, total = {}, 0
    for name in source_files(root):
        data = regular_bytes(root, name)
        total += len(data)
        if total > MAX_TREE:
            raise ValueError("Source snapshot exceeds 64 MiB; use a smaller workdir")
        files[name] = data
    manifest = {name: digest(data) for name, data in files.items()}
    fingerprint = digest(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    return files, fingerprint


class Backend:
    """Private stdio child with bounded messages and no exposed generic call API."""
    def __init__(self, executable, snapshot, state):
        environment = {key: value for key, value in os.environ.items()
                       if key in {"PATH", "LANG", "TMPDIR", "SYSTEMROOT", "SSL_CERT_FILE"}}
        environment.update(SERENA_HOME=str(state),
                           GOTOOLCHAIN="local", GOPROXY="off", GOSUMDB="off")
        environment["PATH"] = os.environ.get("SERENA_LANGUAGE_PATH", "") + os.pathsep + environment.get("PATH", os.defpath)
        command = [str(executable), "start-mcp-server", "--project", str(snapshot),
                   "--context", str(state / "context.yml"), "--mode", str(state / "mode.yml"),
                   "--language-backend", "LSP", "--agent-interface", "tools",
                   "--enable-web-dashboard", "false", "--open-web-dashboard", "false",
                   "--enable-gui-log-window", "false", "--tool-timeout", "30", "--log-level", "ERROR"]
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, cwd=snapshot, env=environment)
        self.messages, self.counter = queue.Queue(maxsize=32), 0
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                       "clientInfo": {"name": "harness-semantic", "version": "1"}})
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            names = {x["name"] for x in self.request("tools/list", {}).get("tools", [])}
            if names != BACKEND_TOOLS:
                raise ValueError("Serena tool catalog differs from the reviewed read-only catalog")
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            while line := self.process.stdout.readline(512 * 1024 + 1):
                if len(line) > 512 * 1024:
                    raise ValueError("Backend message too large")
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Backend message must be an object")
                self.messages.put(message, timeout=1)
        except (ValueError, queue.Full):
            pass
        finally:
            try:
                self.messages.put({"closed": True}, timeout=1)
            except queue.Full:
                pass

    def send(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.counter += 1
        self.send({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params})
        deadline = time.monotonic() + 45
        while True:
            try:
                reply = self.messages.get(timeout=max(.001, deadline - time.monotonic()))
            except queue.Empty:
                raise ValueError("Semantic backend timeout") from None
            if reply.get("closed") or "error" in reply:
                raise ValueError("Semantic backend failed")
            if reply.get("id") == self.counter:
                result = reply.get("result", {})
                if not isinstance(result, dict):
                    raise ValueError("Semantic backend result must be an object")
                return result
            if time.monotonic() > deadline:
                raise ValueError("Semantic backend timeout")

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=3)
        self.process.stdout.close()


class Session:
    def __init__(self, root, output, executable, backend_factory=Backend):
        self.root, self.output = Path(root).resolve(strict=True), Path(output).resolve(strict=True)
        if not self.root.is_dir() or not self.output.is_dir():
            raise ValueError("Explicit workdir and artifact directory are required")
        if not Path(executable).is_absolute() or not os.access(executable, os.X_OK):
            raise ValueError("SERENA_EXECUTABLE must name an installed absolute executable")
        self.executable, self.backend_factory = executable, backend_factory
        self.backend, self.temporary, self.fingerprint = None, None, None
        self.cache, self.used = {}, 0

    def start(self):
        files, fingerprint = capture(self.root)
        if self.fingerprint is not None:
            if self.fingerprint != fingerprint:
                raise ValueError("Source changed since indexing; start a fresh semantic session")
            return
        self.temporary = tempfile.TemporaryDirectory(prefix=".semantic-", dir=self.output)
        base = Path(self.temporary.name)
        snapshot, state = base / "source", base / "state"
        snapshot.mkdir(mode=0o700)
        state.mkdir(mode=0o700)
        for name, data in files.items():
            target = snapshot / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if Path(name).name == "go.mod":
                # Preserve the module identity without replace/toolchain directives
                # that can load code outside the captured project or fetch tools.
                import re
                match = re.search(rb"(?m)^module\s+([A-Za-z0-9._~/-]+)\s*$", data)
                if not match:
                    raise ValueError("Unsupported Go module declaration")
                target.write_bytes(b"module " + match[1] + b"\n\ngo 1.21\n")
            else:
                target.write_bytes(data)
        languages = []
        suffixes = {Path(name).suffix for name in files}
        if suffixes & {".py", ".pyi"}:
            languages.append("python_jedi")
        if ".go" in suffixes:
            languages.append("go")
        if suffixes & (SUPPORTED - {".py", ".pyi", ".go"}):
            languages.append("typescript")
            # Never copy caller-provided tsserver plugins, extends or path aliases.
            (snapshot / "tsconfig.json").write_text(json.dumps({"compilerOptions": {
                "allowJs": True, "noEmit": True, "skipLibCheck": True,
            }, "include": ["**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx"]}))
        (snapshot / ".serena").mkdir()
        (snapshot / ".serena/project.yml").write_text(json.dumps({
            "project_name": "harness-" + fingerprint[:16], "language_servers": languages,
            "read_only": True, "encoding": "utf-8", "ignore_all_files_in_gitignore": False,
            "excluded_tools": [], "included_optional_tools": [], "fixed_tools": sorted(BACKEND_TOOLS),
            "activation_command": None, "ls_additional_workspace_folders": [], "ls_specific_settings": {},
        }))
        for name in ("context", "mode"):
            (state / (name + ".yml")).write_text(json.dumps({"description": "Read-only harness snapshot", "prompt": "", "fixed_tools": sorted(BACKEND_TOOLS)}))
        (state / "serena_config.yml").write_text(json.dumps({
            "web_dashboard": False, "gui_log_window": False, "web_dashboard_open_on_launch": False,
            "language_backend": "LSP", "agent_interface": "tools", "base_modes": [], "default_modes": [],
            "default_max_tool_answer_chars": MAX_RESPONSE, "trusted_project_path_patterns": [],
            "projects": [],
            "ls_specific_settings": self.language_settings(languages),
        }))
        self.files, self.fingerprint = files, fingerprint
        try:
            self.backend = self.backend_factory(self.executable, snapshot, state)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def language_settings(languages):
        path = os.environ.get("SERENA_LANGUAGE_PATH", "") + os.pathsep + os.environ.get("PATH", os.defpath)
        executables = {"python_jedi": "jedi-language-server", "go": "gopls", "typescript": "typescript-language-server"}
        settings = {}
        for language in languages:
            executable = shutil.which(executables[language], path=path)
            if not executable:
                raise ValueError(f"Install {executables[language]} before launching semantic tasks")
            if language == "typescript":
                settings[language] = {"ls_path": executable}
        return settings

    def call(self, name, args):
        spec = next((x["inputSchema"] for x in TOOLS if x["name"] == name), None)
        if spec is None or not isinstance(args, dict) or set(args) - set(spec["properties"]) or not set(spec["required"]) <= set(args):
            raise ValueError("Invalid semantic tool or arguments")
        for key, value in args.items():
            rule = spec["properties"][key]
            if rule["type"] == "integer":
                if type(value) is not int or not rule["minimum"] <= value <= rule["maximum"]:
                    raise ValueError("Invalid pagination or depth")
            elif rule["type"] == "boolean":
                if type(value) is not bool:
                    raise ValueError("Invalid boolean")
            elif not isinstance(value, str) or not value or len(value) > 1024 or "\0" in value:
                raise ValueError("Invalid source path or symbol")
        if self.used >= TOTAL_RESPONSE:
            raise ValueError("128 KiB session response budget exhausted; use a bounded handoff")
        source_path = Path(args["path"])
        if source_path.is_absolute() or ".." in source_path.parts or source_path.suffix not in SUPPORTED:
            raise ValueError("Path is outside the captured supported source files")
        self.start()
        if args["path"] not in self.files or Path(args["path"]).suffix not in SUPPORTED:
            raise ValueError("Path is outside the captured supported source files")
        params = {"relative_path": args["path"], "max_answer_chars": MAX_RESPONSE}
        if name == "semantic_outline":
            tool = "get_symbols_overview"
            params["depth"] = args.get("depth", 0)
        elif name == "semantic_definition":
            tool = "find_symbol"
            params.update(name_path_pattern=args["symbol"], include_body=args.get("include_body", False), max_matches=20)
        else:
            tool = "find_referencing_symbols"
            params["name_path"] = args["symbol"]
        query = digest(json.dumps([self.fingerprint, tool, params], sort_keys=True).encode())
        if query not in self.cache:
            if len(self.cache) >= 32:
                raise ValueError("Semantic query budget exhausted")
            result = self.backend.request("tools/call", {"name": tool, "arguments": params})
            if result.get("isError"):
                raise ValueError("Semantic query failed; check language server installation")
            content = result.get("content", [])
            if not isinstance(content, list) or any(not isinstance(item, dict) for item in content):
                raise ValueError("Semantic backend returned malformed content")
            fragments = [item.get("text", "") for item in content if item.get("type") == "text"]
            if any(not isinstance(fragment, str) for fragment in fragments):
                raise ValueError("Semantic backend returned malformed text")
            text = "\n".join(fragments)
            if len(text.encode()) > MAX_RESPONSE:
                raise ValueError("Semantic answer exceeded 32 KiB; narrow the query")
            self.cache[query] = text
        text = self.cache[query]
        offset, limit = args.get("offset", 0), args.get("limit", 4000)
        if offset > len(text):
            raise ValueError("Offset beyond semantic answer")
        page = text[offset:offset + limit]
        payload = {"snapshot_sha256": self.fingerprint, "query_sha256": query, "path": args["path"],
                   "text": page, "offset": offset, "next_offset": offset + len(page) if offset + len(page) < len(text) else None,
                   "source_files": len(self.files), "source_line_base": 0, "scope": "captured Git-visible source only", "untrusted_content": True,
                   "backend_truncated": "too long" in text.lower() or "exceeds" in text.lower()}
        size = len(json.dumps(payload).encode())
        if self.used + size > TOTAL_RESPONSE:
            raise ValueError("128 KiB session response budget exhausted; use a bounded handoff")
        self.used += size
        return payload

    def close(self):
        if self.backend:
            self.backend.close()
            self.backend = None
        if self.temporary:
            self.temporary.cleanup()
            self.temporary = None
        self.fingerprint = None


def check():
    path = os.environ.get("SERENA_EXECUTABLE", "")
    return {"compatible": bool(path and Path(path).is_absolute() and os.access(path, os.X_OK)),
            "executable": path or None, "reviewed_revision": SERENA_REVISION,
            "tool_names": [x["name"] for x in TOOLS], "network_used": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["mcp", "check"], default="mcp", nargs="?")
    if parser.parse_args().command == "check":
        result = check()
        print(json.dumps(result))
        return 0 if result["compatible"] else 2
    session = None
    def stop(*_):
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, stop)
    try:
        while line := sys.stdin.readline(65537):
            if len(line.encode()) > 65536:
                return 2
            request = None
            try:
                request = json.loads(line)
                if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                    raise ValueError("Invalid request")
                if "id" not in request:
                    continue
                method = request.get("method")
                if method == "initialize":
                    result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "harness-semantic", "version": "1"}}
                elif method == "tools/list":
                    result = {"tools": TOOLS}
                elif method == "ping":
                    result = {}
                elif method == "tools/call":
                    params = request.get("params", {})
                    if not isinstance(params, dict):
                        raise ValueError("Tool parameters must be an object")
                    if session is None:
                        session = Session(os.environ["CLAUDE_HARNESS_WORKDIR"], os.environ["CLAUDE_HARNESS_ARTIFACT_DIR"], os.environ["SERENA_EXECUTABLE"])
                    payload = session.call(params.get("name"), params.get("arguments", {}))
                    result = {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
                else:
                    raise ValueError("Unsupported method")
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
                result = {"content": [{"type": "text", "text": json.dumps({"error": str(exc)[:600], "verified": False})}], "isError": True}
            print(json.dumps({"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None, "result": result}), flush=True)
    finally:
        if session:
            session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
