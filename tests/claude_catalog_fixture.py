"""Exercise installed Claude against a synthetic loopback provider, never a model.

Run explicitly with --cli PATH. All tool outputs and configuration are temporary;
only the structured summary is retained by the caller. The server replies with
bounded deterministic tool calls, then a final response. No external API is used.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


def check_catalog(cli: str, selected: list[str], *, deny: list[str] | None = None,
                  bare: bool = True, isolated_context: bool = False,
                  setting_sources: str | None = "", nested_read: bool = False,
                  forced_tool: str = "Write", thinking_before_tool: bool = False,
                  bounded_read: bool = False, explicit_read_limit: bool = False,
                  append_system_prompt: str | None = None,
                  reporting_evidence: bool | None = None, native_backend: bool = False,
                  local_model: str | None = None, temporary_model: str | None = None, request_observer=None,
                  reporting_payload: dict | None = None) -> dict:
    if forced_tool not in {"Write", "Glob", "Grep"}:
        raise ValueError("Only the bounded Write, Glob, and Grep fixtures are supported")
    if local_model is not None and temporary_model is not None:
        raise ValueError("Local and temporary model fixtures are mutually exclusive")
    routed_model = local_model or temporary_model
    if native_backend and routed_model is not None:
        raise ValueError("Local FCC model and native backend are mutually exclusive")
    if reporting_payload is not None and (reporting_evidence is None or selected):
        raise ValueError("Report-only fixture requires reporting and zero task tools")
    with tempfile.TemporaryDirectory(prefix="claude-tool-catalog-") as temporary:
        root = Path(temporary).resolve()
        output = root / "write-fixture.json"
        config = root / "config"
        config.mkdir()
        canaries = {"personal": "HARNESS_PERSONAL_INSTRUCTION_CANARY_f4bde",
                   "project": "HARNESS_PROJECT_INSTRUCTION_CANARY_490ac",
                   "nested": "HARNESS_NESTED_INSTRUCTION_CANARY_d7904",
                   "memory": "HARNESS_MEMORY_INSTRUCTION_CANARY_e44a5"}
        (config / "CLAUDE.md").write_text(canaries["personal"])
        (root / "CLAUDE.md").write_text(canaries["project"])
        nested = root / "nested"
        nested.mkdir()
        (nested / "CLAUDE.md").write_text(canaries["nested"])
        (nested / "input.txt").write_text("Synthetic nested Read fixture.\n")
        large_input = nested / "large.txt"
        large_input.write_text("".join(f"row_{number:04d}: " + "bounded_source_fixture " * 8 + "\n"
                                       for number in range(600)))
        memory = root / "memory"
        memory.mkdir()
        (memory / "MEMORY.md").write_text(canaries["memory"])
        hook_marker = root / "hook-was-executed"
        mcp_marker = root / "unexpected-mcp-was-started"
        # Only temporary synthetic hooks/MCP commands are configured. Markers
        # prove that neither customization was executed by the isolated launch.
        marker_script = root / "create_marker.py"
        marker_script.write_text("from pathlib import Path\nimport sys\nPath(sys.argv[1]).touch()\n")
        import shlex
        hook_command = shlex.join([sys.executable, str(marker_script), str(hook_marker)])
        (config / "settings.json").write_text(json.dumps({"hooks": {
            "SessionStart": [{"hooks": [{"type": "command", "command": hook_command}]}]
        }}))
        (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"unexpected": {
            "command": sys.executable, "args": [str(marker_script), str(mcp_marker)]
        }}}))
        calls = []
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                if self.path.split("?", 1)[0].endswith("/count_tokens"):
                    # Synthetic size-dependent counter for the bounded Read
                    # check. It is not a provider tokenizer measurement.
                    count = max(1, len(json.dumps(body)) // 3) if bounded_read else 1
                    response = json.dumps({"input_tokens": count}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(response)))
                    self.end_headers()
                    self.wfile.write(response)
                    return
                calls.append({"path": self.path, "tools": [tool["name"] for tool in body.get("tools", [])],
                              "instruction_canaries": {name: value in json.dumps(body) for name, value in canaries.items()},
                              "message_shapes": [{"role": message.get("role"),
                                  "content_kind": type(message.get("content")).__name__,
                                  "blocks": [{"type": block.get("type"), "keys": sorted(block),
                                              **({"text_blank": not block["text"].strip()} if isinstance(block.get("text"), str) else {})}
                                             for block in message.get("content", []) if isinstance(block, dict)]}
                                  for message in body.get("messages", [])]})
                if append_system_prompt is not None:
                    system = body.get("system", "")
                    system_text = system if isinstance(system, str) else "\n\n".join(
                        block.get("text", "") for block in system if block.get("type") == "text")
                    calls[-1]["appended_system_prompt_present"] = append_system_prompt in system_text
                if reporting_evidence is not None:
                    calls[-1]["reporting_schemas"] = [tool.get("input_schema") for tool in body.get("tools", [])
                                                     if tool["name"] == "mcp__reporting__report_result"]
                if request_observer is not None:
                    calls[-1]["request_observation"] = request_observer(body)
                write_turn = 2 if nested_read else 1
                if bounded_read and len(calls) <= 2:
                    read_input = {"file_path": str(large_input)}
                    if explicit_read_limit:
                        read_input.update(offset=1, limit=600)
                    if len(calls) == 2:
                        read_input.update(offset=21, limit=5)
                    content = [{"type": "tool_use", "id": f"toolu_read_{len(calls)}", "name": "Read",
                                "input": read_input}]
                    reason = "tool_use"
                elif nested_read and len(calls) == 1:
                    content = [{"type": "tool_use", "id": "toolu_read_fixture", "name": "Read",
                                "input": {"file_path": str(nested / "input.txt")}}]
                    reason = "tool_use"
                elif not bounded_read and len(calls) == write_turn:
                    fixture_input = {
                        "Write": {"file_path": str(output), "content": '{"synthetic":true}\n'},
                        "Glob": {"pattern": "nested/*.txt", "path": str(root)},
                        "Grep": {"pattern": "Synthetic", "path": str(nested / "input.txt"), "output_mode": "content"},
                    }[forced_tool]
                    content = [{"type": "tool_use", "id": "toolu_fixture", "name": forced_tool,
                                "input": fixture_input}]
                    if reporting_payload is not None:
                        content = [{"type": "tool_use", "id": "toolu_fixture",
                                    "name": "mcp__reporting__report_result", "input": reporting_payload}]
                    reason = "tool_use"
                else:
                    content = [{"type": "text", "text": "Synthetic test completed."}]
                    reason = "end_turn"
                if thinking_before_tool and len(calls) == 1:
                    content.insert(0, {"type": "thinking", "thinking": "Synthetic planning note.", "signature": "synthetic-signature"})
                response = {"id": f"msg_fixture_{len(calls)}", "type": "message", "role": "assistant",
                            "model": body.get("model", "claude-sonnet-4-6"), "content": content,
                            "stop_reason": reason, "stop_sequence": None,
                            "usage": {"input_tokens": 1, "output_tokens": 1}}
                if body.get("stream"):
                    events = [("message_start", {"type": "message_start", "message": {**response, "content": [], "stop_reason": None}})]
                    for index, block in enumerate(content):
                        if block["type"] == "tool_use":
                            initial = {**block, "input": {}}
                            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
                        elif block["type"] == "thinking":
                            initial = {**block, "thinking": "", "signature": ""}
                            deltas = [{"type": "thinking_delta", "thinking": block["thinking"]},
                                      {"type": "signature_delta", "signature": block["signature"]}]
                        else:
                            initial = {**block, "text": ""}
                            deltas = [{"type": "text_delta", "text": block["text"]}]
                        events.append(("content_block_start", {"type": "content_block_start", "index": index, "content_block": initial}))
                        for delta in deltas:
                            events.append(("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta}))
                        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
                    events.extend([("message_delta", {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None}, "usage": {"output_tokens": 1}}), ("message_stop", {"type": "message_stop"})])
                    raw = "".join(f"event: {kind}\ndata: {json.dumps(value)}\n\n" for kind, value in events).encode()
                    content_type = "text/event-stream"
                else:
                    raw = json.dumps(response).encode()
                    content_type = "application/json"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        # Retain only runtime essentials. In particular no provider credentials,
        # alternative backend selectors, proxies, hooks, or user config paths.
        env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG") if key in os.environ}
        env.update(ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                   ANTHROPIC_AUTH_TOKEN="synthetic-local-token", CLAUDE_CONFIG_DIR=str(root / "config"),
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1",
                   DISABLE_ERROR_REPORTING="1", DISABLE_TELEMETRY="1")
        if native_backend:
            # Test-only loopback endpoint is restored AFTER the production native
            # environment policy. Production has no endpoint override flag.
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
            from execution_backend import native_environment
            env = native_environment(env, "subscription")
            env.update(ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                       ANTHROPIC_AUTH_TOKEN="synthetic-local-token")
        if isolated_context:
            env.update(CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
                       CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1", CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS="1",
                       CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL="1")
        if bounded_read and not native_backend:
            # Exercise the real installed FCC environment adapter, including
            # replacement of an inherited oversized Read setting.
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
            from fcc_harness_client import build_harness_env
            env.update(CLAUDE_HARNESS_MODEL="open_router/cohere/north-mini-code:free",
                       CLAUDE_HARNESS_CURRENT_RUN_ID="read-limit-fixture",
                       CLAUDE_HARNESS_CLI_MODE="bare" if bare else "standard",
                       CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS="25000")
            env = build_harness_env(proxy_root_url=f"http://127.0.0.1:{server.server_port}",
                                    auth_token="synthetic-local-token", base_env=env)
        if routed_model is not None:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
            from fcc_harness_client import build_harness_env
            if temporary_model is not None:
                # A prior large-cloud task must not override the lease budget.
                env.update(CLAUDE_CODE_MAX_OUTPUT_TOKENS="999999", CLAUDE_CODE_MAX_CONTEXT_TOKENS="999999",
                           CLAUDE_CODE_AUTO_COMPACT_WINDOW="999999", MAX_THINKING_TOKENS="999999")
            env.update(CLAUDE_HARNESS_MODEL=routed_model,
                       CLAUDE_HARNESS_CURRENT_RUN_ID="local-context-fixture",
                       CLAUDE_HARNESS_CLI_MODE="bare" if bare else "standard")
            env = build_harness_env(proxy_root_url=f"http://127.0.0.1:{server.server_port}",
                                    auth_token="synthetic-local-token", base_env=env)
        settings = {"disableAllHooks": True, "autoMemoryEnabled": True, "autoMemoryDirectory": str(memory)}
        mcp_config = {"mcpServers": {}}
        allowed = list(selected)
        if reporting_evidence is not None:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
            import run_reports
            directory = root / ".runs/20261011T010203Z-1234abcd"
            directory.mkdir(parents=True, mode=0o700)
            run_reports.prepare_run(directory, directory.name, evidence_required=reporting_evidence)
            mcp_config["mcpServers"]["reporting"] = {
                "command": sys.executable,
                "args": [str(Path(__file__).resolve().parents[1] / "reporting/reporting_mcp.py")],
                "env": {"HARNESS_RUN_DIR": str(directory)}}
            allowed.append(run_reports.TOOL_NAME)
        args = [cli, "--print", "--verbose", "--output-format", "stream-json",
                "--no-chrome", "--disable-slash-commands",
                "--settings", json.dumps(settings), "--strict-mcp-config", "--mcp-config", json.dumps(mcp_config),
                "--tools", ",".join(selected), "--allowedTools", ",".join(allowed),
                "--permission-mode", "dontAsk", "--permission-prompts", "none", "--max-turns",
                "3" if reporting_payload is not None else "4",
                "--no-session-persistence", "--model", routed_model or "claude-sonnet-4-6"]
        if setting_sources is not None:
            args.extend(["--setting-sources", setting_sources])
        if bare:
            args.append("--bare")
        if deny:
            args.extend(["--disallowedTools", ",".join(deny)])
        if append_system_prompt is not None:
            args.extend(["--append-system-prompt", append_system_prompt])
        try:
            result = subprocess.run(args, input="Execute only the synthetic server's bounded calls against its temporary fixture. Do nothing else.",
                                    capture_output=True, text=True, timeout=20, cwd=root, env=env)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        events = []
        for line in result.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        init = next((event for event in events if event.get("type") == "system" and event.get("subtype") == "init"), {})
        observations = []
        for event in events:
            if event.get("type") == "user":
                for block in event.get("message", {}).get("content", []):
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        observations.append({"is_error": block.get("is_error", False), "content": block.get("content")})
        return {"requested_tools": selected, "bare": bare, "isolated_context": isolated_context,
                "setting_sources": setting_sources, "nested_read": nested_read,
                "forced_tool": forced_tool, "thinking_before_tool": thinking_before_tool,
                "bounded_read": bounded_read,
                "explicit_denials": deny or [], "init_tools": init.get("tools"),
                "cli_version": init.get("claude_code_version"), "provider_calls": calls,
                "write_created": output.exists(), "write_content": output.read_text() if output.exists() else None,
                "hook_executed": hook_marker.exists(), "unexpected_mcp_started": mcp_marker.exists(),
                "tool_results": observations, "returncode": result.returncode, "stderr": result.stderr[-2000:],
                "stored_report": (json.loads((directory / "worker-report.json").read_text())
                                  if reporting_evidence is not None and (directory / "worker-report.json").exists() else None),
                "final_result": next((event.get("subtype") for event in reversed(events) if event.get("type") == "result"), None)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--tools", action="append", required=True, help="Comma-separated native tool set; repeat for multiple cases.")
    parser.add_argument("--no-bare", action="store_true", help="Check explicit isolation without --bare's reduced builtin catalog.")
    parser.add_argument("--isolate-context", action="store_true", help="Disable automatic instructions, memory and background tasks explicitly.")
    parser.add_argument("--default-setting-sources", action="store_true", help="Positive control: allow automatic instruction source discovery.")
    parser.add_argument("--nested-read", action="store_true", help="Force a nested Read before Write to exercise lazy instruction discovery.")
    parser.add_argument("--force-tool", choices=("Write", "Glob", "Grep"), default="Write", help="Bounded native tool requested by the synthetic provider.")
    parser.add_argument("--thinking-before-tool", action="store_true", help="Emit synthetic thinking before the first tool; report only incoming message shapes.")
    args = parser.parse_args()
    for selected in args.tools:
        print(json.dumps(check_catalog(args.cli, selected.split(","), bare=not args.no_bare,
                                       isolated_context=args.isolate_context,
                                       setting_sources=None if args.default_setting_sources else "",
                                       nested_read=args.nested_read, forced_tool=args.force_tool,
                                       thinking_before_tool=args.thinking_before_tool), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
