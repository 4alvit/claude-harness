"""Offline runner contract tests; never invoke a model or desktop application."""

import fcntl
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import runpy
from types import SimpleNamespace


SOURCE = Path(__file__).resolve().parents[1] / "bin/harness"
FIXTURE = r'''#!/usr/bin/env python3
import json, os, pathlib, sys, time
if '--print' in sys.argv:
    task = sys.stdin.read()
else:
    print('INTERACTIVE_READY', flush=True)
    task = sys.stdin.readline().strip()
pathlib.Path("received.json").write_text(json.dumps({"argv": sys.argv[1:], "task": task,
                                                    "host": os.environ.get("HOST"), "port": os.environ.get("PORT"),
                                                    "run_id": os.environ.get("CLAUDE_HARNESS_RUN_ID"),
                                                    "workdir_env": os.environ.get("CLAUDE_HARNESS_WORKDIR"),
                                                    "artifact_dir_env": os.environ.get("CLAUDE_HARNESS_ARTIFACT_DIR"),
                                                    "report_dir_env": os.environ.get("HARNESS_RUN_DIR"),
                                                    "model_env": os.environ.get("CLAUDE_HARNESS_MODEL"),
                                                    "output_budget_env": os.environ.get("CLAUDE_HARNESS_OUTPUT_TOKEN_BUDGET"),
                                                    "cli_output_budget_env": os.environ.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS"),
                                                    "bash_output_budget_env": os.environ.get("BASH_MAX_OUTPUT_LENGTH"),
                                                    "read_output_budget_env": os.environ.get("CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS"),
                                                    "read_host_budget_env": os.environ.get("CLAUDE_HARNESS_READ_TOKEN_BUDGET"),
                                                    "cli_mode_env": os.environ.get("CLAUDE_HARNESS_CLI_MODE"),
                                                    "custom_headers": os.environ.get("ANTHROPIC_CUSTOM_HEADERS"),
                                                    "cwd": str(pathlib.Path.cwd())}))
print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
if task.startswith("structured"):
    sys.path.insert(0, str(pathlib.Path(__file__).parent / "lib"))
    import run_reports
    run_dir = pathlib.Path(os.environ["HARNESS_RUN_DIR"])
    report = {"outcome": "succeeded", "summary": "Structured fixture completed",
              "evidence": ["Read back fixture state: ready"], "changes": [], "blockers": []}
    if task == "structured_zero_findings":
        report.update(summary="No findings in the inspected fixture scope.",
                      evidence=["Read the requested fixture and observed no findings."], changes=[])
    if task.startswith("structured_evidence"):
        sys.path.insert(0, str(pathlib.Path(__file__).parent / "evidence"))
        import evidence_mcp
        pathlib.Path("source.log").write_text("008888 ERROR packet=4819\n")
        session = evidence_mcp.Session(str(pathlib.Path.cwd()), str(run_dir / "artifacts"))
        source = session.call("evidence_index", {"path": "source.log"})
        page = session.call("evidence_search", {"source_id": source["source_id"], "query": "packet=4819"})
        report["evidence_claims"] = [{"source_id": source["source_id"], "read_complete": False,
            "citations": [{"byte_start": 0, "byte_end": 25, "quote": "008888 ERROR packet=4819\n"}]}]
        if task == "structured_evidence_legacy_substring":
            report["evidence_claims"][0]["citations"] = [{"byte_start": 13, "byte_end": 24}]
    if task == "structured_invalid":
        (run_dir / run_reports.REPORT_FILE).write_text('{broken')
        (run_dir / run_reports.REPORT_FILE).chmod(0o600)
    elif task != "structured_evidence_legacy_substring":
        run_reports.store_report(run_dir, report)
    if task == "structured_evidence_contract_swap":
        import evidence_task_contracts
        path = run_dir / run_reports.CONTRACT_FILE
        contract = json.loads(path.read_text())
        contract["requirements"][0]["contains"] = "ERROR"
        path.write_text(json.dumps(contract))
        context_path = run_dir / run_reports.CONTEXT_FILE
        context = json.loads(context_path.read_text())
        context["evidence_contract_sha256"] = evidence_task_contracts.contract_digest(contract)
        context_path.write_text(json.dumps(context))
    if task in {"structured_failure", "structured_evidence_failure"}:
        sys.exit(7)
    if task == "structured_evidence_stale":
        session.call("evidence_read", {"source_id": source["source_id"]})
    if task == "structured_no_event":
        sys.exit(0)
    if task == "structured_timeout":
        time.sleep(60)
if task == "orphan":
    import subprocess
    child_code = "import os,pathlib,signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); pathlib.Path('orphan-ready').write_text(str(os.getpid())); time.sleep(60) # claude-harness-orphan-fixture"
    child = subprocess.Popen([sys.executable, "-c", child_code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 3
    while not pathlib.Path('orphan-ready').exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    pathlib.Path('orphan.json').write_text(json.dumps({"pid": child.pid, "pgid": os.getpgid(child.pid)}))
if task == "timeout":
    print("fixture waiting", file=sys.stderr, flush=True)
    time.sleep(60)
elif task == "invalid":
    print("not a Claude result")
elif task == "failure":
    print("fixture provider error", file=sys.stderr)
    sys.exit(7)
else:
    result = {"type": "result", "subtype": "success", "is_error": False, "result": "Fixture task completed"}
    if task in {"structured_invalid", "structured_evidence_legacy_substring"}:
        result["result"] = json.dumps(report)
    if task in {"denied", "structured_denied"}:
        result["permission_denials"] = [{"tool_name": "Bash", "tool_input": {"command": "example"}}]
    elif task == "max_turns":
        result.update(subtype="error_max_turns", is_error=True)
    elif task == "context_budget":
        result.update(is_error=True, api_error_status=400,
                      result="API Error: 400 Complete request exceeds the harness context budget; narrow tools/skills, shorten the task or tool results, or start a fresh bounded handoff")
    elif task == "api_error_result":
        result.update(is_error=True, result="API Error: provider rejected the request")
    elif task.startswith("report:"):
        result["result"] = task[len("report:"):]
    elif task.startswith("prose:"):
        result["result"] = task[len("prose:"):]
    print(json.dumps(result), flush=True)
    if task == "context_budget":
        sys.exit(1)
    if task == "prose_failure":
        sys.exit(7)
'''


PROXY_FIXTURE = r'''import json, pathlib, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class FixtureProxy(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/_harness/status":
            self.send_error(404)
            return
        body = pathlib.Path(sys.argv[1]).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureProxy)
print(server.server_port, flush=True)
server.serve_forever(poll_interval=0.01)
'''


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        (self.root / "bin").mkdir()
        self.runner = self.root / "bin/harness"
        shutil.copy2(SOURCE, self.runner)
        (self.root / "lib").mkdir()
        for module in ("skills.py", "nofollow.py", "model_policy.py", "context_budget.py", "run_reports.py", "service_profiles.py", "kronos_profile.py",
                       "gateway_policy.py", "temporary_model_policy.py", "routing_observation.py", "model_health.py", "provider_error_metadata.py", "local_model_runtime.py",
                       "run_liveness.py", "liveness_store.py",
                       "worker_instructions.py", "launch_lifetime.py", "stage_handoff.py", "verified_memory.py",
                       "token_accounting.py", "tool_capabilities.py", "evidence_receipts.py",
                       "evidence_task_contracts.py", "operation_contracts.py", "execution_backend.py", "worker_config.py"):
            shutil.copy2(SOURCE.parents[1] / "lib" / module, self.root / "lib" / module)
        shutil.copytree(SOURCE.parents[1] / "integrations", self.root / "integrations", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(SOURCE.parents[1] / "reporting", self.root / "reporting", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(SOURCE.parents[1] / "evidence", self.root / "evidence", ignore=shutil.ignore_patterns("__pycache__"))
        self.catalog = self.root / "catalog.json"
        self.catalog.write_text(json.dumps({
            "schema_version": 1, "source": "https://openrouter.ai/api/v1/models",
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "sha256": "a" * 64,
            "data": [{"id": name, "pricing": {"prompt": "0", "completion": "0"},
                      "architecture": {"input_modalities": ["text"] + (["image"] if image else []),
                                       "output_modalities": ["text"]},
                      "supported_parameters": ["tools", "tool_choice"], "context_length": 256000, "top_provider": {"context_length": 256000, "max_completion_tokens": 64000}}
                     for name, image in (("qwen/qwen3.8-27b:free", True), ("cohere/north-mini-code:free", False),
                                         ("nvidia/nemotron-3-super-120b-a12b:free", False), ("openrouter/free", True))]}))
        self.proxy_status = {"harness": "victron-claude", "vision_adapter": True,
                             "context_admission_policy": 1,
                             "model_routing_protocol": 1, "configured_fallbacks": [],
                             "routing_headers": ["X-Harness-Model", "X-Harness-Run-ID"]}
        self.proxy_status_file = self.root / "proxy-status.json"
        self.proxy_status_file.write_text(json.dumps(self.proxy_status))
        self.proxy = subprocess.Popen([sys.executable, "-c", PROXY_FIXTURE, str(self.proxy_status_file)],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.proxy_port = int(self.proxy.stdout.readline())
        (self.root / "WORKER_CONTRACT.md").write_text("Never invent successful UI actions.\n")
        shutil.copytree(SOURCE.parents[1] / "instructions", self.root / "instructions")
        for filename in ("mcp.json", "mcp.observe.json"):
            (self.root / filename).write_text(json.dumps({"mcpServers": {"peekaboo": {"command": "/fixture/peekaboo"}}}))
        (self.root / "mcp.workspace.json").write_text('{"mcpServers": {}}')
        (self.root / "mcp.browser.json").write_text(json.dumps({"mcpServers": {"chrome": {"command": "/fixture/chrome"}}}))
        (self.root / "mcp.research.json").write_text(json.dumps({"mcpServers": {"web": {"command": "/fixture/web"}}}))
        (self.root / "mcp.artifacts.json").write_text(json.dumps({"mcpServers": {"artifacts": {"command": "/fixture/artifacts"}}}))
        (self.root / "mcp.reverse.json").write_text(json.dumps({"mcpServers": {"rea": {"command": "/fixture/rea"}}}))
        (self.root / "mcp.evidence.json").write_text(json.dumps({"mcpServers": {"evidence": {"command": "/fixture/evidence"}}}))
        (self.root / "mcp.full.json").write_text(json.dumps({"mcpServers": {
            "peekaboo": {"command": "/fixture/peekaboo"}, "chrome": {"command": "/fixture/chrome"},
            "web": {"command": "/fixture/web"}, "artifacts": {"command": "/fixture/artifacts"},
            "services": {"command": str(self.root / "integrations/services-mcp"), "args": ["--mode", "read"]},
            "semantic": {"command": "/fixture/semantic"}, "headless": {"command": "/fixture/headless"},
            "evidence": {"command": "/fixture/evidence"}}}))
        for profile, mode in (("services", "read"), ("services-write", "write")):
            (self.root / f"mcp.{profile}.json").write_text(json.dumps({"mcpServers": {"services": {
                "command": str(self.root / "integrations/services-mcp"), "args": ["--mode", mode]}}}))
        self.fixture = self.root / "mock-fcc"
        self.fixture.write_text(FIXTURE)
        self.fixture.chmod(0o700)
        self.lock = self.root / "desktop.lock"

    def tearDown(self):
        self.proxy.terminate()
        self.proxy.communicate(timeout=5)
        self.temporary.cleanup()

    def runner_command(self, mode, *extra):
        return [sys.executable, str(self.runner), mode, "--catalog-file", str(self.catalog),
                "--proxy-port", str(self.proxy_port), *extra]

    def command(self, task="success", *extra):
        return self.runner_command('run', "--prompt", task,
                "--executable", str(self.fixture), "--lock-file", str(self.lock), *extra)

    def run_task(self, task="success", *extra):
        process = subprocess.run(self.command(task, *extra), capture_output=True, text=True, timeout=15)
        self.assertEqual(process.stderr, "")
        return process, json.loads(process.stdout)

    def test_kronos_fcc_dry_run_preserves_exact_subset_and_deadline(self):
        (self.root / 'mcp.kronos.json').write_text('{"mcpServers":{"kronos":{"command":"/unused/ssh"}}}')
        process, result = self.run_task('saved research', '--profile', 'kronos', '--dry-run',
            '--only-tools', 'mcp__kronos__watchlist_brief', '--timeout', '75')
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result['profile'], 'kronos')
        command = json.loads((self.root / '.runs' / result['run_id'] / 'command.json').read_text())
        self.assertEqual(command['environment_overrides']['MCP_TIMEOUT'], '180000')
        self.assertEqual(command['selected_tools'], ['mcp__kronos__watchlist_brief'])
        self.assertIn('mcp__kronos__forecast', command['disallowed_tools'])

    def add_skill(self, name="fixture-workflow", body="Inspect the file and verify the output."):
        directory = self.root / "skills" / name
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "SKILL.md"
        path.write_text(f"---\nname: {name}\ndescription: A local fixture workflow.\n---\n\n{body}\n", encoding="utf-8")
        return path

    def test_report_only_retains_control_without_any_task_tool(self):
        process, result = self.run_task("structured", "--profile", "workspace", "--report-only", "--max-turns", "3")
        self.assertEqual(process.returncode, 0)
        self.assertTrue(result["report_only"])
        self.assertEqual(result["permitted_tools"], [])
        self.assertFalse(result["uses_desktop_lock"])
        self.assertEqual(result["task_outcome"], "succeeded")
        received = json.loads((self.root / "received.json").read_text())
        argv = received["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "mcp__reporting__report_result")
        config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {"reporting"})
        for extra in (("--only-tools", "Read"), ("--skill", "unloaded"), ("--max-turns", "4"),
                      ("--profile", "full"), ("--context-from", "unused"), ("--continue-browser", "unused")):
            with self.subTest(extra=extra):
                rejected = subprocess.run(self.command("structured", "--profile", "workspace", "--report-only", "--max-turns", "3", *extra),
                                          capture_output=True, text=True, timeout=15)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("report-only requires", json.loads(rejected.stdout)["error"])

    def test_evidence_report_only_preserves_profile_with_zero_task_tools(self):
        process, result = self.run_task("structured", "--profile", "evidence", "--report-only", "--max-turns", "3")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["profile"], "evidence")
        self.assertEqual(result["permitted_tools"], [])
        self.assertTrue(result["report_only"])
        self.assertFalse(result["independently_accepted"])
        config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {"reporting"})
        args = json.loads((self.root / "received.json").read_text())["argv"]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--allowedTools") + 1], "mcp__reporting__report_result")

    def test_narrow_full_starts_only_required_servers_and_accepts_text_model(self):
        process, result = self.run_task("success", "--profile", "full", "--only-tools", "Read", "--model", "north")
        self.assertEqual(process.returncode, 0)
        self.assertFalse(result["uses_desktop_lock"])
        self.assertEqual(result["model_selection"]["required_capabilities"], ["text", "tools"])
        config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {"reporting"})

    def test_reverse_subset_keeps_exact_tools_and_separate_instructions(self):
        selected = "mcp__rea__rea_analyze,mcp__rea__rea_read_result"
        process, result = self.run_task("structured_success", "--profile", "reverse", "--only-tools", selected)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(result["worker_instructions"]["sections"], ["reverse"])
        self.assertFalse(result["capability_requirements"]["requires_image"])
        config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {"rea", "reporting"})

    def test_evidence_subset_has_only_requested_tools_scoped_roots_and_text_context(self):
        workdir = self.root / "scoped evidence inputs"
        workdir.mkdir()
        selected = "mcp__evidence__evidence_index,mcp__evidence__evidence_search"
        process, result = self.run_task("structured_evidence", "--profile", "evidence", "--only-tools", selected,
                                        "--workdir", str(workdir), "--model", "north")
        self.assertEqual(process.returncode, 0)
        self.assertFalse(result["uses_desktop_lock"])
        self.assertEqual(result["model_selection"]["required_capabilities"], ["text", "tools"])
        self.assertEqual(result["worker_instructions"]["sections"], ["evidence"])
        received = json.loads((workdir / "received.json").read_text())
        argv = received["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--allowedTools") + 1].split(","),
                         selected.split(",") + ["mcp__reporting__report_result"])
        self.assertIn("mcp__evidence__evidence_read", argv[argv.index("--disallowedTools") + 1])
        self.assertEqual(received["workdir_env"], str(workdir))
        self.assertEqual(received["artifact_dir_env"], result["artifact_directory"])
        config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {"evidence", "reporting"})
        self.assertEqual(result["task_outcome"], "succeeded")
        self.assertTrue(result["evidence_verification"]["claims_verified"])
        self.assertFalse(result["evidence_verification"]["narrative_verified"])

    def test_evidence_claims_rechecked_at_finish_and_never_override_failure(self):
        for task, status in (("structured_evidence_failure", "failed"),
                             ("structured_evidence_stale", "invalid_output")):
            with self.subTest(task=task):
                process, result = self.run_task(task, "--profile", "evidence", "--model", "north")
                self.assertNotEqual(process.returncode, 0, process.stderr)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["task_outcome"], "unverified")
                self.assertFalse(result["independently_accepted"])

    def test_evidence_legacy_report_cannot_bypass_required_claims(self):
        report = {"outcome": "succeeded", "summary": "Entire log read",
                  "evidence": ["Trust this claim"], "changes": [], "blockers": []}
        process, result = self.run_task("report:" + json.dumps(report), "--profile", "evidence", "--model", "north")
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(result["status"], "invalid_output")
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertIn("evidence_claims is required", result["report_error"])

    def evidence_contract_file(self, *, kind="complete_line", source=None):
        requirement = {"id": "requested-fact", "kind": kind,
                       "source_path": str(source or self.root / "source.log"),
                       "source_sha256": hashlib.sha256(b"008888 ERROR packet=4819\n").hexdigest()}
        if kind == "complete_line":
            requirement["contains"] = "packet=4819"
        elif kind == "literal_search":
            requirement["query"] = "packet=4819"
        path = self.root / "host-contract.json"
        path.write_text(json.dumps({"version": 1, "requirements": [requirement]}))
        return path

    def test_pinned_contract_is_opt_in_and_preserves_canonical_facts(self):
        contract = self.evidence_contract_file()
        process, result = self.run_task("structured_evidence", "--profile", "evidence", "--model", "north",
                                        "--evidence-contract", str(contract))
        self.assertEqual(process.returncode, 0, result)
        task = result["task_verification"]
        self.assertTrue(task["contract_passed"])
        self.assertTrue(task["requirements_passed"])
        self.assertFalse(task["narrative_verified"])
        self.assertFalse(task["independently_accepted"])
        self.assertEqual(task["requirements"][0]["byte_end"], 25)
        self.assertEqual(task["contract_sha256"], result["evidence_contract_sha256"])
        pinned = Path(result["artifacts"]) / "evidence-contract.json"
        self.assertEqual(json.loads(pinned.read_text()), json.loads(contract.read_text()))
        self.assertEqual(stat.S_IMODE(pinned.stat().st_mode), 0o600)
        prompt = (pinned.parent / "system-prompt.md").read_text()
        self.assertIn("Host evidence requirements", prompt)
        self.assertNotIn(json.loads(contract.read_text())["requirements"][0]["source_sha256"], prompt)
        process, ordinary = self.run_task("structured_evidence", "--profile", "evidence", "--model", "north")
        self.assertEqual(process.returncode, 0)
        self.assertNotIn("task_verification", ordinary)
        self.assertNotIn("evidence_contract_sha256", ordinary)

    def test_contract_rejects_truthful_substring_in_legacy_final_report(self):
        contract = self.evidence_contract_file()
        process, result = self.run_task("structured_evidence_legacy_substring", "--profile", "evidence", "--model", "north",
                                        "--evidence-contract", str(contract))
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertTrue(result["evidence_verification"]["claims_verified"])
        self.assertFalse(result["task_verification"]["contract_passed"])
        self.assertEqual(result["task_verification"]["requirements"][0]["code"], "complete_line_not_cited")

    def test_contract_cannot_override_process_failure_or_private_context_change(self):
        for scenario, status in (("failure", "failed"), ("contract_swap", "invalid_output")):
            with self.subTest(scenario=scenario):
                contract = self.evidence_contract_file()
                process, result = self.run_task("structured_evidence_" + scenario, "--profile", "evidence", "--model", "north",
                                                "--evidence-contract", str(contract))
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["task_outcome"], "unverified")
                self.assertFalse(result["task_verification"]["contract_passed"])
                if scenario == "failure":
                    self.assertTrue(result["task_verification"]["requirements_passed"])

    def test_contract_configuration_rejected_before_worker_launch(self):
        cases = [(self.evidence_contract_file(source=self.root.parent / "outside.log"), ()),
                 (None, ("--only-tools", "mcp__evidence__evidence_index"))]
        for path, extra in cases:
            with self.subTest(extra=extra):
                path = path or self.evidence_contract_file()
                process, result = self.run_task("structured_evidence", "--profile", "evidence", "--model", "north",
                                                "--evidence-contract", str(path), *extra)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(result["status"], "configuration_error")
                self.assertFalse((self.root / "received.json").exists())

    def test_frozen_skills_do_not_read_the_replaced_source(self):
        namespace = runpy.run_path(str(self.runner))
        module = namespace["local_skills"]
        path = self.add_skill(body="PINNED_WORKFLOW_CANARY")
        pinned = module.snapshot(module.load_selected(self.root / "skills", ["fixture-workflow"]))
        frozen = self.root / "skills.json"
        frozen.write_text(json.dumps(pinned))
        path.write_text("REPLACED_WORKFLOW_CANARY")
        process, result = self.run_task("success", "--profile", "workspace", "--only-tools", "Read", "--skills-file", str(frozen))
        self.assertEqual(process.returncode, 0)
        task = json.loads((self.root / "received.json").read_text())["task"]
        self.assertIn("PINNED_WORKFLOW_CANARY", task)
        self.assertNotIn("REPLACED_WORKFLOW_CANARY", task)
        self.assertEqual(result["loaded_skills"][0]["sha256"], pinned[0]["sha256"])

    def test_preassigned_run_identity_is_exclusive_and_rejects_path_escape(self):
        assigned = "20261005T220000Z-abcdef12"
        process, result = self.run_task("success", "--run-id", assigned)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["run_id"], assigned)
        original = (self.root / ".runs" / assigned / "result.json").read_bytes()
        duplicate = subprocess.run(self.command("different task", "--run-id", assigned),
                                   capture_output=True, text=True, timeout=15)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertEqual((self.root / ".runs" / assigned / "result.json").read_bytes(), original)
        for invalid in ("../escape", "/tmp/escape", "20261005T220000Z-ABCDEF12"):
            rejected = subprocess.run(self.command("success", "--run-id", invalid),
                                      capture_output=True, text=True, timeout=15)
            self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(len(list((self.root / ".runs").iterdir())), 1)

    def test_artifacts_profile_has_scoped_tools_private_output_and_no_gui_lock(self):
        workdir = self.root / "office project"
        workdir.mkdir()
        with self.lock.open("w") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            process, result = self.run_task("create a file", "--profile", "artifacts", "--workdir", str(workdir))
        self.assertEqual(process.returncode, 0)
        self.assertFalse(result["uses_desktop_lock"])
        received = json.loads((workdir / "received.json").read_text())
        argv = received["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--allowedTools") + 1].split(","), [
            "mcp__artifacts__artifact_inspect", "mcp__artifacts__artifact_create",
            "mcp__artifacts__artifact_sheet_read", "mcp__artifacts__artifact_render_pdf",
            "mcp__artifacts__artifact_office_convert", "mcp__artifacts__artifact_diagram", "mcp__reporting__report_result"])
        self.assertEqual(received["workdir_env"], str(workdir))
        output = Path(result["artifacts"]) / "artifacts"
        self.assertEqual(result["artifact_directory"], str(output))
        self.assertEqual(received["artifact_dir_env"], str(output))
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
        command = json.loads((Path(result["artifacts"]) / "command.json").read_text())
        self.assertEqual(command["environment_overrides"]["CLAUDE_HARNESS_ARTIFACT_DIR"], str(output))

    def test_scoped_instructions_and_private_prompt_match_actual_worker_argv(self):
        process, result = self.run_task("Inspect a public URL", "--profile", "research",
                                        "--only-tools", "mcp__web__web_fetch")
        self.assertEqual(process.returncode, 0)
        received = json.loads((self.root / "received.json").read_text())
        argv = received["argv"]
        prompt = argv[argv.index("--append-system-prompt") + 1]
        metadata = result["worker_instructions"]
        self.assertEqual(metadata["sections"], ["research"])
        self.assertIn("primary sources", prompt)
        self.assertNotIn("browser_status", prompt)
        self.assertNotIn("Call `permissions`", prompt)
        self.assertIn("at most two corrections", prompt)
        self.assertIn("Do not change the model or launch another worker", prompt)
        saved = Path(metadata["system_prompt_file"])
        self.assertEqual(saved.read_text(), prompt)
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(metadata["system_prompt_utf8_bytes"], len(prompt.encode()))
        self.assertEqual(metadata["system_prompt_sha256"], hashlib.sha256(prompt.encode()).hexdigest())
        command = json.loads((Path(result["artifacts"]) / "command.json").read_text())
        self.assertEqual(command["worker_instructions"], metadata)

    def test_missing_required_instructions_prevent_artifacts_and_worker_launch(self):
        (self.root / "instructions/desktop.md").unlink()
        process, result = self.run_task("Do not launch")
        self.assertEqual(process.returncode, 2)
        self.assertEqual(result["status"], "configuration_error")
        self.assertFalse((self.root / ".runs").exists())
        self.assertFalse((self.root / "received.json").exists())

    def _assert_nonregular_instructions_rejected(self, relative, kind):
        # Each case uses a fresh fixture path, without restoring and retyping a
        # previous case's source before checking another required instruction.
        path = self.root / relative
        path.unlink()
        if kind == "fifo":
            os.mkfifo(path, 0o600)
        else:
            path.mkdir()
        # A FIFO with no writer must fail, not hang in open().
        # The subprocess deadline also catches that regression.
        process = subprocess.run(self.command("Do not launch"),
                                 capture_output=True, text=True, timeout=5)
        self.assertEqual(process.returncode, 2, process.stdout + process.stderr)
        self.assertEqual(process.stderr, "")
        result = json.loads(process.stdout)
        self.assertEqual(result["status"], "configuration_error")
        self.assertIn("regular files", result["error"])
        self.assertFalse((self.root / ".runs").exists())
        self.assertFalse((self.root / "received.json").exists())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires POSIX named pipes")
    def test_fifo_core_instructions_fail_without_blocking_or_launching(self):
        self._assert_nonregular_instructions_rejected("WORKER_CONTRACT.md", "fifo")

    def test_directory_core_instructions_fail_without_blocking_or_launching(self):
        self._assert_nonregular_instructions_rejected("WORKER_CONTRACT.md", "directory")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires POSIX named pipes")
    def test_fifo_profile_instructions_fail_without_blocking_or_launching(self):
        self._assert_nonregular_instructions_rejected("instructions/desktop.md", "fifo")

    def test_directory_profile_instructions_fail_without_blocking_or_launching(self):
        self._assert_nonregular_instructions_rejected("instructions/desktop.md", "directory")

    def test_interactive_scoped_context_has_no_automated_reporting_publication(self):
        process = subprocess.run(self.runner_command('interactive', "--dry-run", "--profile", "research",
                                  "--executable", str(self.fixture)), capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        prompt = Path(result["worker_instructions"]["system_prompt_file"]).read_text()
        self.assertEqual(result["worker_instructions"]["sections"], ["research"])
        self.assertIn("Wait for the user's tasks", prompt)
        self.assertNotIn("On completion publish exactly one report", prompt)
        self.assertEqual(result["control_tools"], [])

    def test_selected_skills_are_user_context_with_hashes_and_unchanged_permissions(self):
        canary = self.root / "must-not-be-created"
        marker = f"literal `touch {canary}` $(touch {canary}) workflow"
        path = self.add_skill(body=marker)
        task = self.root / "file-task.md"
        task.write_text("Inspect only the requested artifact.")
        args = self.runner_command('run', "--task-file", str(task),
                "--profile", "artifacts", "--skill", "fixture-workflow", "--only-tools", "mcp__artifacts__artifact_inspect",
                "--executable", str(self.fixture))
        process = subprocess.run(args, capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        received = json.loads((self.root / "received.json").read_text())
        argv = received["argv"]
        self.assertIn(marker, received["task"])
        self.assertTrue(received["task"].endswith(task.read_text()))
        self.assertNotIn(marker, argv[argv.index("--append-system-prompt") + 1])
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "mcp__artifacts__artifact_inspect,mcp__reporting__report_result")
        self.assertEqual(set(argv[argv.index("--disallowedTools") + 1].split(",")), {
            "mcp__artifacts__artifact_create", "mcp__artifacts__artifact_sheet_read",
            "mcp__artifacts__artifact_render_pdf", "mcp__artifacts__artifact_office_convert",
            "mcp__artifacts__artifact_diagram"})
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertIn("--bare", argv)
        self.assertIn("--disable-slash-commands", argv)
        selected = result["loaded_skills"]
        self.assertEqual([item["name"] for item in selected], ["fixture-workflow"])
        self.assertEqual(selected[0]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        directory = Path(result["artifacts"])
        self.assertEqual((directory / "input.md").read_text(), received["task"])
        self.assertIn(marker, (directory / "loaded-skills.md").read_text())
        self.assertEqual(stat.S_IMODE((directory / "loaded-skills.md").stat().st_mode), 0o600)
        self.assertEqual(json.loads((directory / "command.json").read_text())["loaded_skills"], selected)
        self.assertFalse(canary.exists())

    def test_skills_list_is_explicit_and_does_not_load_without_flag(self):
        path = self.add_skill(body="UNSELECTED_SKILL_MARKER")
        process = subprocess.run([sys.executable, str(self.runner), "skills"], capture_output=True, text=True, check=True)
        entries = json.loads(process.stdout)["skills"]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["name"], "fixture-workflow")
        self.assertEqual(entry["description"], "A local fixture workflow.")
        self.assertEqual(entry["bytes"], len(path.read_bytes()))
        self.assertEqual(entry["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertGreater(entry["standalone_context_utf8_bytes"], len("UNSELECTED_SKILL_MARKER"))
        self.assertNotIn("UNSELECTED_SKILL_MARKER", process.stdout)
        process, result = self.run_task("unchanged user task")
        received = json.loads((self.root / "received.json").read_text())
        self.assertEqual(received["task"], "unchanged user task")
        self.assertEqual(result["loaded_skills"], [])
        self.assertFalse((Path(result["artifacts"]) / "loaded-skills.md").exists())

    def test_interactive_skills_use_initial_user_prompt_with_recorded_redaction(self):
        self.add_skill(body="SELECTED_INTERACTIVE_WORKFLOW")
        process = subprocess.run(self.runner_command('interactive', "--dry-run", "--profile", "artifacts",
                                  "--skill", "fixture-workflow", "--executable", str(self.fixture)), capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        directory = Path(result["artifacts"])
        command = json.loads((directory / "command.json").read_text())
        self.assertEqual(command["stdin"], "terminal")
        self.assertEqual(command["initial_user_prompt"], "input.md")
        self.assertEqual(command["argv"][-2], "--")
        self.assertNotIn("SELECTED_INTERACTIVE_WORKFLOW", json.dumps(command))
        self.assertIn("SELECTED_INTERACTIVE_WORKFLOW", (directory / "input.md").read_text())
        self.assertIn("Wait for the user's task", (directory / "input.md").read_text())
        self.assertIn("Do not call any tool", (directory / "input.md").read_text())
        self.assertEqual(command["argv"][command["argv"].index("--model") + 1], "sonnet")

    def test_invalid_selected_skills_rejected_before_run_artifacts_or_launch(self):
        self.add_skill()
        for names in [("../outside",), ("fixture-workflow", "fixture-workflow"), ("missing",), ("fixture-workflow/SKILL.md",)]:
            with self.subTest(names=names):
                extra = [argument for name in names for argument in ("--skill", name)]
                process, result = self.run_task("ignored", *extra)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(result["status"], "configuration_error")
                self.assertFalse((self.root / ".runs").exists())
                self.assertFalse((self.root / "received.json").exists())

    def test_success_uses_exact_model_isolation_and_private_artifacts(self):
        runs = self.root / ".runs"
        runs.mkdir()
        runs.chmod(0o2700)
        process, result = self.run_task("task with unicode: настройки IGW")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["task_outcome"], "unverified")
        received = json.loads((self.root / "received.json").read_text())
        argv = received["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn("--bare", argv)
        self.assertEqual(received["cli_mode_env"], "bare")
        self.assertEqual(result["cli_mode"], "bare")
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertEqual(received["task"], "task with unicode: настройки IGW")
        self.assertEqual(received["host"], "127.0.0.1")
        self.assertEqual(received["port"], str(self.proxy_port))
        self.assertEqual(received["run_id"], result["run_id"])
        self.assertNotIn(received["task"], argv)
        self.assertEqual(argv[argv.index("--mcp-config") + 1], str(Path(result["artifacts"]) / "mcp.run.json"))
        directory = Path(result["artifacts"])
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((directory / "artifacts").stat().st_mode), 0o700)
        for name in ("status.json", "result.json", "stdout.jsonl", "stderr.log", "task.md", "command.json"):
            self.assertEqual(stat.S_IMODE((directory / name).stat().st_mode), 0o600)
        native = json.loads((directory / "result.json").read_text())["claude_result"]
        self.assertEqual(native["result"], "Fixture task completed")

    def test_auto_free_accepts_a_bounded_per_response_output_budget(self):
        process, result = self.run_task("success", "--model", "auto-free",
                                        "--max-output-tokens", "32768")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(result["output_token_budget"], 32768)
        self.assertEqual(result["model_selection"]["requested_output_tokens"], 32768)
        self.assertGreaterEqual(result["model_selection"]["automatic_selection"]["eligible_count"], 1)
        received = json.loads((self.root / "received.json").read_text())
        self.assertEqual(received["output_budget_env"], "32768")
        selected_model = result["model_selection"]["fcc_model"]
        self.assertTrue(selected_model.startswith("open_router/") and selected_model.endswith(":free"))
        self.assertEqual(received["argv"][received["argv"].index("--model") + 1], "sonnet")
        self.assertEqual(received["model_env"], selected_model)
        self.assertIn("X-Harness-Model: " + selected_model, received["custom_headers"])

    def test_exact_free_route_accepts_output_budget_and_keeps_exact_proxy_binding(self):
        exact = "cohere/north-mini-code:free"
        process, result = self.run_task("success", "--profile", "workspace", "--model", exact,
                                        "--max-output-tokens", "16384")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(result["model_selection"]["catalog_id"], exact)
        self.assertEqual(result["output_token_budget"], 16384)
        received = json.loads((self.root / "received.json").read_text())
        self.assertEqual(received["output_budget_env"], "16384")
        self.assertEqual(received["model_env"], "open_router/" + exact)
        self.assertEqual(received["argv"][received["argv"].index("--model") + 1], "sonnet")
        self.assertIn("X-Harness-Model: open_router/" + exact, received["custom_headers"])

    def test_reviewed_free_alias_output_budget_reaches_actual_fcc_environment(self):
        # Real launcher environment construction, followed only by the local
        # fixture: no Claude executable, model, desktop or provider request.
        self.fixture.write_text(
            f'#!{sys.executable}\nimport os, sys\n'
            f'sys.path.insert(0, {str(SOURCE.parents[1] / "lib")!r})\n'
            'from fcc_harness_client import build_harness_env\n'
            'env = build_harness_env(proxy_root_url="http://127.0.0.1:" + os.environ["PORT"], '
            'auth_token="fixture", base_env=dict(os.environ))\n'
            'os.environ.clear(); os.environ.update(env)\n' + FIXTURE)
        for alias, exact in (("qwen", "qwen/qwen3.8-27b:free"),
                             ("nemotron", "nvidia/nemotron-3-super-120b-a12b:free")):
            with self.subTest(alias=alias), mock.patch.dict(os.environ, {
                    "BASH_MAX_OUTPUT_LENGTH": "8192", "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "65536"}):
                process, result = self.run_task("success", "--profile", "workspace", "--model", alias,
                                               "--max-output-tokens", "8192")
                self.assertEqual(process.returncode, 0, result)
                self.assertEqual(result["model_selection"]["alias"], alias)
                self.assertEqual(result["model_selection"]["catalog_id"], exact)
                self.assertEqual(result["output_token_budget"], 8192)
                received = json.loads((self.root / "received.json").read_text())
                self.assertEqual(received["cli_output_budget_env"], "8192")
                self.assertEqual(received["bash_output_budget_env"], "8192")
                self.assertEqual(received["read_output_budget_env"], "4096")
                self.assertIsNone(received["output_budget_env"])
                self.assertEqual(received["model_env"], "open_router/" + exact)
                self.assertIn("X-Harness-Model: open_router/" + exact, received["custom_headers"])

    def install_fcc_environment_fixture(self):
        # Exercise the real launcher overlay, then only the local fake CLI.
        self.fixture.write_text(
            f'#!{sys.executable}\nimport os, sys\n'
            f'sys.path.insert(0, {str(SOURCE.parents[1] / "lib")!r})\n'
            'from fcc_harness_client import build_harness_env\n'
            'env = build_harness_env(proxy_root_url="http://127.0.0.1:" + os.environ["PORT"], '
            'auth_token="fixture", base_env=dict(os.environ))\n'
            'os.environ.clear(); os.environ.update(env)\n' + FIXTURE)

    def test_lower_read_budget_reaches_fcc_cli_and_internal_marker_is_removed(self):
        self.install_fcc_environment_fixture()
        for budget in ("1024", "2048", "4096"):
            with self.subTest(budget=budget), mock.patch.dict(os.environ, {
                    "CLAUDE_HARNESS_READ_TOKEN_BUDGET": budget,
                    "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS": "999999",
                    "BASH_MAX_OUTPUT_LENGTH": "2048"}):
                process, result = self.run_task("success", "--profile", "workspace", "--model", "north")
                self.assertEqual(process.returncode, 0, result)
                received = json.loads((self.root / "received.json").read_text())
                self.assertEqual(received["read_output_budget_env"], budget)
                self.assertEqual(received["bash_output_budget_env"], "2048")
                self.assertIsNone(received["read_host_budget_env"])

    def test_raw_read_environment_cannot_raise_or_lower_default(self):
        self.install_fcc_environment_fixture()
        for spoof in ("999999", "1"):
            with self.subTest(spoof=spoof), mock.patch.dict(os.environ, {
                    "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS": spoof}):
                os.environ.pop("CLAUDE_HARNESS_READ_TOKEN_BUDGET", None)
                process, result = self.run_task("success", "--profile", "workspace", "--model", "north")
                self.assertEqual(process.returncode, 0, result)
                received = json.loads((self.root / "received.json").read_text())
                self.assertEqual(received["read_output_budget_env"], "4096")
                self.assertIsNone(received["read_host_budget_env"])

    def test_invalid_read_budget_rejects_before_fake_cli_launch(self):
        self.install_fcc_environment_fixture()
        for invalid in ("", "1023", "4097", "8192", "1" * 5000, "1024\n", " 1024", "1e3", "１０２４"):
            with self.subTest(value=invalid[:20]), mock.patch.dict(os.environ, {
                    "CLAUDE_HARNESS_READ_TOKEN_BUDGET": invalid}):
                process, result = self.run_task("must not launch", "--profile", "workspace", "--model", "north")
                self.assertNotEqual(process.returncode, 0, result)
                self.assertFalse((self.root / "received.json").exists())

    def test_read_budget_parser_is_typed_and_validates_before_fcc_environment(self):
        with mock.patch.object(sys, "path", [str(SOURCE.parents[1] / "lib"), *sys.path]):
            namespace = runpy.run_path(str(SOURCE.parents[1] / "lib/fcc_harness_client.py"))
        build = namespace["build_harness_env"]
        base = {"CLAUDE_HARNESS_MODEL": "open_router/cohere/north-mini-code:free",
                "CLAUDE_HARNESS_CURRENT_RUN_ID": "read-budget-fixture"}
        constructor = mock.Mock(side_effect=AssertionError("Must validate before FCC environment construction"))
        with mock.patch.dict(build.__globals__, {"fcc_build_env": constructor}):
            for invalid in (True, 1024, 1024.0, [], {}, "4097"):
                with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "Read-token budget"):
                    build(proxy_root_url="http://127.0.0.1:18082", auth_token="fixture",
                          base_env={**base, "CLAUDE_HARNESS_READ_TOKEN_BUDGET": invalid})
        constructor.assert_not_called()
        self.assertEqual(namespace["read_token_budget"]({}), 4096)
        self.assertEqual(namespace["read_token_budget"]({"CLAUDE_HARNESS_READ_TOKEN_BUDGET": "01024"}), 1024)

    def test_output_budget_rejects_router_nonfree_and_non_fcc_routes(self):
        for route in ("free", "open_router/openrouter/free", "vendor/paid", "local", "gateway:north", "temporary:fixture"):
            with self.subTest(route=route):
                process, result = self.run_task("must not launch", "--profile", "workspace", "--model", route,
                                               "--max-output-tokens", "8192")
                self.assertEqual(process.returncode, 2, result)
                self.assertIn("--max-output-tokens requires FCC", result["error"])
                self.assertFalse((self.root / "received.json").exists())
        process, result = self.run_task("must not launch", "--backend", "claude-native", "--model", "sonnet",
                                       "--max-output-tokens", "8192")
        self.assertEqual(process.returncode, 2, result)
        self.assertIn("--max-output-tokens requires FCC", result["error"])
        self.assertFalse((self.root / ".runs").exists())

    def test_reviewed_alias_budget_preserves_catalog_price_and_completion_guards(self):
        original = json.loads(self.catalog.read_text())
        for change, message in (({"pricing": {"prompt": "0.01", "completion": "0"}}, "zero"),
                                ({"top_provider": {"context_length": 256000, "max_completion_tokens": 4096}}, "completion limit"),
                                ({"supported_parameters": ["tools"]}, "tool_choice")):
            with self.subTest(change=change):
                catalog = json.loads(json.dumps(original))
                next(row for row in catalog["data"] if row["id"] == "nvidia/nemotron-3-super-120b-a12b:free").update(change)
                self.catalog.write_text(json.dumps(catalog))
                process, result = self.run_task("must not launch", "--profile", "workspace", "--model", "nemotron",
                                               "--max-output-tokens", "8192")
                self.assertEqual(process.returncode, 2, result)
                self.assertIn(message, result["error"])
                self.assertFalse((self.root / "received.json").exists())
                self.assertFalse((self.root / ".runs").exists())

    def test_alias_resolving_to_nonfree_id_cannot_use_output_budget(self):
        policy = self.root / "lib/model_policy.py"
        policy.write_text(policy.read_text().replace('"nemotron": {"id": "nvidia/nemotron-3-super-120b-a12b:free"',
                                                     '"nemotron": {"id": "nvidia/nemotron-3-super-120b-a12b"'))
        process, result = self.run_task("must not launch", "--profile", "workspace", "--model", "nemotron",
                                       "--max-output-tokens", "8192")
        self.assertEqual(process.returncode, 2, result)
        self.assertIn("--max-output-tokens requires FCC", result["error"])
        self.assertFalse((self.root / "received.json").exists())

    def test_output_budget_remains_bounded(self):
        command = self.command("success", "--model", "auto-free", "--max-output-tokens", "81921")
        rejected = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("max-output-tokens must be between", rejected.stderr)
        self.assertFalse((self.root / "received.json").exists())

    def test_desktop_profile_selects_desktop_mcp(self):
        process, result = self.run_task("success", "--profile", "desktop", "--max-turns", "3", "--proxy-port", str(self.proxy_port))
        self.assertEqual(process.returncode, 0)
        argv = json.loads((self.root / "received.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("--mcp-config") + 1], str(Path(result["artifacts"]) / "mcp.run.json"))
        self.assertEqual(argv[argv.index("--max-turns") + 1], "3")
        self.assertEqual(result["proxy_port"], self.proxy_port)

    def test_workspace_profile_uses_explicit_native_tools_and_requested_cwd(self):
        workdir = self.root / "project with spaces"
        workdir.mkdir()
        with self.lock.open("w") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            process, result = self.run_task("success", "--profile", "workspace", "--workdir", str(workdir))
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["workdir"], str(workdir))
        self.assertFalse(result["uses_desktop_lock"])
        self.assertIsNone(result["lock_file"])
        received = json.loads((workdir / "received.json").read_text())
        self.assertEqual(received["cwd"], str(workdir))
        argv = received["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Edit,Write,Glob,Grep,Bash")
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "Read,Edit,Write,Glob,Grep,Bash,mcp__reporting__report_result")
        self.assertEqual(argv[argv.index("--mcp-config") + 1], str(Path(result["artifacts"]) / "mcp.run.json"))
        self.assertNotIn("--bare", argv)
        self.assertEqual(received["cli_mode_env"], "standard")
        self.assertEqual(result["cli_mode"], "standard")
        command = json.loads((Path(result["artifacts"]) / "command.json").read_text())
        self.assertEqual(command["cwd"], str(workdir))

    def test_browser_and_full_profiles_pin_browser_tools(self):
        for profile in ("browser", "full"):
            with self.subTest(profile=profile):
                process, result = self.run_task("success", "--profile", profile)
                self.assertEqual(process.returncode, 0)
                self.assertTrue(result["uses_desktop_lock"])
                argv = json.loads((self.root / "received.json").read_text())["argv"]
                allowed = argv[argv.index("--allowedTools") + 1].split(",")
                chrome = [name for name in allowed if name.startswith("mcp__chrome__")]
                self.assertEqual(len(chrome), 17)
                self.assertIn("mcp__chrome__browser_group", chrome)
                self.assertIn("mcp__chrome__browser_snapshot", chrome)
                self.assertIn("mcp__chrome__browser_submit", chrome)
                self.assertTrue(all("*" not in name for name in allowed))
                self.assertEqual("Bash" in allowed, profile == "full")
                self.assertEqual("--bare" in argv, profile != "full")
                self.assertEqual(result["cli_mode"], "standard" if profile == "full" else "bare")
                self.assertEqual("mcp__peekaboo__click" in allowed, profile == "full")
                self.assertEqual("mcp__peekaboo__clipboard" in allowed, profile == "full")
                self.assertEqual("mcp__web__web_fetch" in allowed, profile == "full")
                self.assertEqual("mcp__artifacts__artifact_create" in allowed, profile == "full")
                self.assertEqual(argv[argv.index("--mcp-config") + 1], str(Path(result["artifacts"]) / "mcp.run.json"))

    def test_only_tools_narrows_mcp_catalog_and_explicitly_disallows_close(self):
        selected = ["mcp__chrome__browser_status", "mcp__chrome__browser_tabs", "mcp__chrome__browser_group_update"]
        process, result = self.run_task("preserve tabs", "--profile", "browser", "--only-tools", ",".join(selected))
        self.assertEqual(process.returncode, 0)
        received = json.loads((self.root / "received.json").read_text())
        argv = received["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--allowedTools") + 1].split(","), selected + ["mcp__reporting__report_result"])
        disallowed = argv[argv.index("--disallowedTools") + 1].split(",")
        self.assertIn("mcp__chrome__browser_close", disallowed)
        self.assertEqual(len(disallowed), 14)
        self.assertFalse(set(selected) & set(disallowed))
        self.assertEqual(result["permitted_tools"], selected)
        self.assertEqual(result["only_tools"], selected)
        command = json.loads((Path(result["artifacts"]) / "command.json").read_text())
        self.assertEqual(command["selected_tools"], selected)
        self.assertEqual(command["disallowed_tools"], disallowed)
        self.assertEqual(result["disallowed_tools"], disallowed)
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")

    def test_only_tools_narrows_native_and_mixed_profile_tools(self):
        for profile, selected, expected_native in [
            ("workspace", ["Read", "Grep"], "Read,Grep"),
            ("full", ["Read", "mcp__chrome__browser_tabs"], "Read"),
        ]:
            with self.subTest(profile=profile):
                process, result = self.run_task("inspect only", "--profile", profile, "--only-tools", ",".join(selected))
                self.assertEqual(process.returncode, 0)
                argv = json.loads((self.root / "received.json").read_text())["argv"]
                self.assertEqual(argv[argv.index("--tools") + 1], expected_native)
                self.assertEqual(argv[argv.index("--allowedTools") + 1].split(","), selected + ["mcp__reporting__report_result"])
                disallowed = argv[argv.index("--disallowedTools") + 1].split(",") if "--disallowedTools" in argv else []
                self.assertTrue(all(name.startswith("mcp__") for name in disallowed))
                self.assertNotIn("Bash", disallowed)
                self.assertNotIn("Write", disallowed)
                self.assertIn("Bash", result["omitted_tools"])
                self.assertIn("Write", result["omitted_tools"])
                self.assertEqual(result["disallowed_tools"], disallowed)
                self.assertEqual(result["permitted_tools"], selected)

    def test_native_subsets_choose_compatible_mode_and_exact_catalog_narrowing(self):
        # The installed CLI omits Write/Glob/Grep from bare mode's catalog. Native omissions
        # are enforced by --tools; explicit denials are needed only for MCP tools.
        for selected in (["Read", "Write"], ["Write"], ["Read", "Edit"], ["Read", "Grep"], ["Glob"]):
            with self.subTest(selected=selected):
                process, result = self.run_task("native subset", "--profile", "workspace", "--only-tools", ",".join(selected))
                self.assertEqual(process.returncode, 0, result)
                received = json.loads((self.root / "received.json").read_text())
                argv = received["argv"]
                self.assertEqual(argv[argv.index("--tools") + 1].split(","), selected)
                self.assertEqual(argv[argv.index("--allowedTools") + 1].split(","), selected + ["mcp__reporting__report_result"])
                self.assertNotIn("--disallowedTools", argv)
                standard_mode = bool({"Write", "Glob", "Grep"}.intersection(selected))
                self.assertEqual("--bare" in argv, not standard_mode)
                self.assertEqual(result["cli_mode"], "standard" if standard_mode else "bare")
                self.assertEqual(received["cli_mode_env"], result["cli_mode"])
                self.assertEqual(result["disallowed_tools"], [])
                omitted = [name for name in ["Read", "Edit", "Write", "Glob", "Grep", "Bash"] if name not in selected]
                self.assertEqual(result["omitted_tools"], omitted)
                self.assertFalse(set(result["omitted_tools"]) & set(selected))
                command = json.loads((Path(result["artifacts"]) / "command.json").read_text())
                self.assertEqual(command["omitted_tools"], omitted)
                self.assertEqual(command["disallowed_tools"], [])
                self.assertEqual(command["environment_overrides"]["CLAUDE_HARNESS_CLI_MODE"], result["cli_mode"])

    def test_only_tools_rejects_empty_duplicates_unknown_patterns_and_cross_profile(self):
        cases = [("workspace", value) for value in ("", " ", "Read,", "Read,,Edit", "Read,Read", "Read, Read", "Read,Unknown", "Bash(*)", "*", "mcp__chrome__browser_tabs")]
        cases += [("browser", "Bash"), ("browser", "mcp__chrome__browser_*"), ("observe", "mcp__peekaboo__click")]
        for profile, names in cases:
            with self.subTest(profile=profile, names=names):
                process, result = self.run_task("must not launch", "--profile", profile, "--only-tools", names)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(result["status"], "configuration_error")
                self.assertIn("--only-tools", result["error"])
                self.assertFalse((self.root / "received.json").exists())
                self.assertFalse((self.root / ".runs").exists())

    def test_interactive_only_tools_and_omission_preserve_expected_flags(self):
        command = self.runner_command('interactive', "--profile", "full", "--dry-run",
                   "--only-tools", "Read,mcp__chrome__browser_tabs", "--executable", str(self.fixture))
        process = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        argv = json.loads((Path(result["artifacts"]) / "command.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "Read")
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "Read,mcp__chrome__browser_tabs")
        self.assertIn("mcp__chrome__browser_close", argv[argv.index("--disallowedTools") + 1].split(","))
        self.assertNotIn("--print", argv)
        process, result = self.run_task("unchanged default", "--profile", "workspace")
        self.assertEqual(process.returncode, 0)
        argv = json.loads((self.root / "received.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Edit,Write,Glob,Grep,Bash")
        self.assertNotIn("--disallowedTools", argv)
        self.assertIsNone(result["only_tools"])
        self.assertEqual(result["disallowed_tools"], [])

    def test_profile_configs_reject_unselected_mcp_servers(self):
        (self.root / "mcp.workspace.json").write_text('{"mcpServers":{"peekaboo":{"command":"x"}}}')
        process, result = self.run_task("success", "--profile", "workspace")
        self.assertEqual(process.returncode, 2)
        self.assertEqual(result["status"], "configuration_error")
        (self.root / "mcp.browser.json").write_text('{"mcpServers":{"chrome":{"url":"http://localhost"}}}')
        process, _ = self.run_task("success", "--profile", "browser")
        self.assertEqual(process.returncode, 2)
        self.assertFalse((self.root / "received.json").exists())

    def test_research_profile_has_only_public_web_mcp_and_no_desktop_lock(self):
        with self.lock.open("w") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            process, result = self.run_task("research", "--profile", "research")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["permitted_tools"], ["mcp__web__web_fetch", "mcp__web__web_search"])
        self.assertFalse(result["uses_desktop_lock"])
        argv = json.loads((self.root / "received.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--mcp-config") + 1], str(Path(result["artifacts"]) / "mcp.run.json"))

    def test_invalid_workdir_fails_before_creating_run_or_launching(self):
        for path in (self.root / "missing", self.root / "WORKER_CONTRACT.md"):
            with self.subTest(path=path):
                process, result = self.run_task("success", "--workdir", str(path))
                self.assertEqual(process.returncode, 2)
                self.assertEqual(result["status"], "configuration_error")
                self.assertFalse((self.root / "received.json").exists())
                self.assertFalse((self.root / ".runs").exists())

    def test_interactive_dry_run_has_exact_model_tools_and_no_print_flags(self):
        command = self.runner_command('interactive', "--profile", "full", "--dry-run",
                   "--executable", str(self.fixture), "--lock-file", str(self.lock))
        process = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        argv = json.loads((Path(result["artifacts"]) / "command.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertNotIn("--bare", argv)
        self.assertEqual(result["cli_mode"], "standard")
        self.assertNotIn("--print", argv)
        self.assertNotIn("--output-format", argv)
        self.assertNotIn("--no-session-persistence", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertFalse(result["transcript_captured"])
        self.assertFalse(self.lock.exists())

    def test_interactive_requires_real_terminal(self):
        process = subprocess.run(self.runner_command('interactive', "--executable", str(self.fixture)),
                                 capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 2)
        self.assertIn("requires a terminal", json.loads(process.stdout)["error"])
        self.assertFalse((self.root / "received.json").exists())

    def test_interactive_foreground_terminal_and_desktop_lock_lifecycle(self):
        self.add_skill(body="INTERACTIVE_SKILL_BODY")
        command = self.runner_command('interactive', "--profile", "desktop",
                   "--executable", str(self.fixture), "--lock-file", str(self.lock), "--timeout", "10",
                   "--skill", "fixture-workflow")
        pid, terminal = pty.fork()
        if pid == 0:
            os.execv(sys.executable, command)
        output = b""
        reaped = False
        try:
            deadline = time.monotonic() + 10
            while b"INTERACTIVE_READY" not in output and time.monotonic() < deadline:
                if select.select([terminal], [], [], 0.2)[0]:
                    output += os.read(terminal, 65536)
            self.assertIn(b"INTERACTIVE_READY", output)
            with self.lock.open("a+") as lock:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.write(terminal, b"done\n")
            while time.monotonic() < deadline:
                if select.select([terminal], [], [], 0.2)[0]:
                    try:
                        block = os.read(terminal, 65536)
                    except OSError:
                        break
                    if not block:
                        break
                    output += block
            _, status = os.waitpid(pid, 0)
            reaped = True
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, output.decode(errors="replace"))
            statuses = [json.loads(path.read_text()) for path in (self.root / ".runs").glob("*/status.json")]
            self.assertEqual(statuses[-1]["status"], "interactive_closed")
            self.assertEqual(statuses[-1]["task_outcome"], "unverified")
            received = json.loads((self.root / "received.json").read_text())
            self.assertEqual(received["task"], "done")
            self.assertEqual(received["argv"][-2], "--")
            self.assertIn("INTERACTIVE_SKILL_BODY", received["argv"][-1])
            self.assertNotIn("INTERACTIVE_SKILL_BODY", received["argv"][received["argv"].index("--append-system-prompt") + 1])
            self.assertEqual(received["artifact_dir_env"], statuses[-1]["artifact_directory"])
            with self.lock.open("a+") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            if not reaped:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            os.close(terminal)

    def test_interactive_timeout_stops_child_and_releases_lock(self):
        command = self.runner_command('interactive', "--profile", "desktop",
                   "--executable", str(self.fixture), "--lock-file", str(self.lock), "--timeout", "0.3")
        pid, terminal = pty.fork()
        if pid == 0:
            os.execv(sys.executable, command)
        output = b""
        reaped = False
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if select.select([terminal], [], [], 0.2)[0]:
                    try:
                        block = os.read(terminal, 65536)
                    except OSError:
                        break
                    if not block:
                        break
                    output += block
            _, status = os.waitpid(pid, 0)
            reaped = True
            self.assertEqual(os.waitstatus_to_exitcode(status), 124, output.decode(errors="replace"))
            result = json.loads(next((self.root / ".runs").glob("*/status.json")).read_text())
            self.assertEqual(result["status"], "timeout")
            with self.assertRaises(ProcessLookupError):
                os.kill(result["pid"], 0)
            with self.lock.open("a+") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            if not reaped:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            os.close(terminal)

    def test_worker_report_separates_task_outcome_from_completed_process(self):
        for outcome in ("succeeded", "partial", "blocked", "needs_input"):
            with self.subTest(outcome=outcome):
                report = {"outcome": outcome, "summary": "Reported result", "evidence": ["observed state"], "changes": [],
                          "blockers": ["Missing fixture input"] if outcome in {"blocked", "needs_input"} else []}
                process, result = self.run_task("report:" + json.dumps(report))
                self.assertEqual(process.returncode, 0)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["task_outcome"], outcome)
        report["outcome"] = "blocked"
        _, result = self.run_task("report:```json\n" + json.dumps(report) + "\n```")
        self.assertEqual(result["task_outcome"], "blocked")

    def test_incomplete_or_unsupported_worker_report_is_unverified(self):
        for report in ({"outcome": "succeeded"}, {"outcome": "succeeded", "summary": "Done", "evidence": [], "changes": [], "blockers": []}, ["succeeded"]):
            with self.subTest(report=report):
                _, result = self.run_task("report:" + json.dumps(report))
                self.assertEqual(result["task_outcome"], "unverified")

    def test_native_readonly_dry_run_records_actual_standard_mode(self):
        process = subprocess.run([sys.executable, str(self.runner), 'run', '--prompt', 'native read fixture',
                                  '--executable', str(self.fixture), '--profile', 'workspace',
                                  '--only-tools', 'Read', '--backend', 'claude-native',
                                  '--model', 'sonnet', '--dry-run'], capture_output=True, text=True, timeout=15)
        result = json.loads(process.stdout)
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result['cli_mode'], 'standard')
        argv = json.loads((Path(result['artifacts']) / 'command.json').read_text())['argv']
        self.assertNotIn('--bare', argv)

    def test_graphify_fcc_dry_run_exercises_complete_launch_policy(self):
        (self.root / 'mcp.graphify.json').write_text(json.dumps({'mcpServers': {
            'graphify': {'type': 'http', 'url': 'https://api.graphify.com/mcp'}}}))
        process, result = self.run_task('graph discovery fixture', '--profile', 'graphify', '--backend', 'fcc', '--dry-run')
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result['status'], 'dry_run')
        self.assertEqual(result['cli_mode'], 'standard')
        argv = json.loads((Path(result['artifacts']) / 'command.json').read_text())['argv']
        self.assertNotIn('--bare', argv)
        self.assertIn('--strict-mcp-config', argv)
        self.assertIn('mcp__graphify__graphify_find', argv[argv.index('--allowedTools') + 1])
        self.assertFalse((self.root / 'received.json').exists())
        self.assertFalse(self.lock.exists())

    def test_dry_run_never_launches_fixture_or_acquires_lock(self):
        process, result = self.run_task("success", "--dry-run")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["status"], "dry_run")
        self.assertFalse((self.root / "received.json").exists())
        self.assertFalse(self.lock.exists())

    def test_provider_error_and_missing_result_are_not_success(self):
        for task, status in (("failure", "failed"), ("invalid", "invalid_output"), ("max_turns", "failed")):
            with self.subTest(task=task):
                process, result = self.run_task(task)
                self.assertEqual(process.returncode, 1)
                self.assertEqual(result["status"], status)

    def test_context_budget_failure_survives_nonzero_exit_in_compact_metadata(self):
        process, result = self.run_task("context_budget")
        self.assertEqual(process.returncode, 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertEqual(result["diagnostic"]["code"], "context_budget_exceeded")
        self.assertIn("context admission", result["reason"])
        self.assertFalse(result["independently_accepted"])
        self.assertFalse((Path(result["artifacts"]) / "unverified-output.json").exists())
        self.assertNotIn("unverified_output_artifact", result)
        saved = json.loads((Path(result["artifacts"]) / "result.json").read_text())
        self.assertEqual(saved["diagnostic"], result["diagnostic"])

    def test_completed_prose_has_actionable_missing_report_diagnostic(self):
        process, result = self.run_task("plain prose")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertEqual(result["diagnostic"]["code"], "missing_worker_report")
        directory = Path(result["artifacts"])
        artifact_path = directory / "unverified-output.json"
        artifact = json.loads(artifact_path.read_text())
        self.assertEqual(artifact["kind"], "unverified_worker_output")
        self.assertEqual(artifact["text"], "Fixture task completed")
        self.assertTrue(artifact["untrusted"])
        self.assertFalse(artifact["independently_accepted"])
        self.assertEqual(result["unverified_output_artifact"]["path"], str(artifact_path))
        self.assertIn("unverified-output.json", result["diagnostic"]["next_action"])

    def test_unverified_final_output_is_bounded_at_utf8_boundaries(self):
        source = "é" * 4094 + "🧪" * 4000
        process, result = self.run_task("prose:" + source)
        self.assertEqual(process.returncode, 0, result)
        artifact = json.loads((Path(result["artifacts"]) / "unverified-output.json").read_text())
        self.assertLessEqual(artifact["retained_bytes"], 8192)
        self.assertEqual(artifact["text"].encode("utf-8"), ("é" * 4094 + "🧪" * 4000).encode("utf-8")[:8192].decode("utf-8", "ignore").encode("utf-8"))
        self.assertTrue(artifact["truncated"])
        self.assertEqual(artifact["source_bytes"], len(source.encode("utf-8")))

    def test_nonzero_worker_exit_cannot_publish_success_or_missing_report_artifact(self):
        process, result = self.run_task("prose_failure")
        self.assertEqual(process.returncode, 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertFalse((Path(result["artifacts"]) / "unverified-output.json").exists())

    def test_error_terminal_text_is_not_retained_as_worker_output(self):
        process, result = self.run_task("api_error_result")
        self.assertFalse((Path(result["artifacts"]) / "unverified-output.json").exists())

    def test_permission_denial_is_blocked(self):
        process, result = self.run_task("denied")
        self.assertEqual(process.returncode, 4)
        self.assertEqual(result["status"], "blocked")

    def test_timeout_stops_child_and_releases_lock(self):
        process, result = self.run_task("timeout", "--timeout", "0.2")
        self.assertEqual(process.returncode, 124)
        self.assertEqual(result["status"], "timeout")
        with self.assertRaises(ProcessLookupError):
            os.kill(result["pid"], 0)
        again, _ = self.run_task()
        self.assertEqual(again.returncode, 0)

    def assert_orphan_stopped(self):
        orphan = json.loads((self.root / "orphan.json").read_text())
        listing = subprocess.run(["/bin/ps", "-p", str(orphan["pid"]), "-o", "stat="], capture_output=True, text=True).stdout.strip()
        if listing and not listing.startswith("Z"):
            # Only clean up the deliberately spawned fixture on assertion failure.
            command = subprocess.run(["/bin/ps", "-p", str(orphan["pid"]), "-o", "command="], capture_output=True, text=True).stdout
            if "claude-harness-orphan-fixture" in command:
                os.kill(orphan["pid"], signal.SIGKILL)
            self.fail("a live worker-group descendant survived normal completion")
        return orphan

    def test_normal_browser_completion_cleans_descendants_before_continuation(self):
        process, result = self.run_task("orphan", "--profile", "browser")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["process_exit_code"], 0, "cleanup must preserve the exited leader's actual status")
        self.assertEqual(self.assert_orphan_stopped()["pgid"], result["pid"])
        with self.lock.open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        continued, next_run = self.run_task("next", "--profile", "browser", "--continue-browser", result["run_id"])
        self.assertEqual(continued.returncode, 0)
        self.assertEqual(next_run["browser_session_id"], result["run_id"])

    def test_cleanup_never_signals_a_reaped_or_unowned_group(self):
        terminate = runpy.run_path(str(self.runner))["terminate_group"]
        with mock.patch("os.killpg") as send:
            terminate(SimpleNamespace(pid=12345, returncode=0))
            send.assert_not_called()
            with mock.patch("os.waitid", side_effect=ChildProcessError):
                receipt = terminate(SimpleNamespace(pid=12345, returncode=None))
                self.assertFalse(receipt["cleanup_complete"])
                self.assertEqual(receipt["reason"], "worker_already_reaped")
            send.assert_not_called()

    def test_large_task_is_fully_delivered_with_nonblocking_stdin(self):
        task = "nonsecret fixture input " * 10000
        task_file = self.root / "large-task.md"
        task_file.write_text(task)
        process = subprocess.run(self.runner_command('run', "--task-file", str(task_file),
                                  "--profile", "workspace", "--executable", str(self.fixture)), capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(json.loads((self.root / "received.json").read_text())["task"], task)

    def test_normal_interactive_completion_cleans_descendants(self):
        command = self.runner_command('interactive', "--profile", "browser",
                   "--executable", str(self.fixture), "--lock-file", str(self.lock), "--timeout", "10")
        pid, terminal = pty.fork()
        if pid == 0:
            os.execv(sys.executable, command)
        output = b""
        reaped = False
        try:
            deadline = time.monotonic() + 10
            while b"INTERACTIVE_READY" not in output and time.monotonic() < deadline:
                if select.select([terminal], [], [], 0.2)[0]:
                    output += os.read(terminal, 65536)
            self.assertIn(b"INTERACTIVE_READY", output)
            os.write(terminal, b"orphan\n")
            while time.monotonic() < deadline:
                if select.select([terminal], [], [], 0.2)[0]:
                    try:
                        block = os.read(terminal, 65536)
                    except OSError:
                        break
                    if not block:
                        break
                    output += block
            _, status = os.waitpid(pid, 0)
            reaped = True
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, output.decode(errors="replace"))
            recorded = json.loads(next((self.root / ".runs").glob("*/status.json")).read_text())
            self.assertEqual(recorded["status"], "interactive_closed")
            self.assertEqual(recorded["process_exit_code"], 0)
            self.assertEqual(self.assert_orphan_stopped()["pgid"], recorded["pid"])
        finally:
            if not reaped:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            os.close(terminal)

    def test_sigterm_records_interruption_and_releases_lock(self):
        process = subprocess.Popen(self.command("timeout"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 5
            while not (self.root / "received.json").exists() and time.monotonic() < deadline:
                time.sleep(0.025)
            self.assertTrue((self.root / "received.json").exists())
            process.send_signal(signal.SIGTERM)
            output, errors = process.communicate(timeout=6)
            self.assertEqual(errors, "")
            result = json.loads(output)
            self.assertEqual(process.returncode, 130)
            self.assertEqual(result["status"], "interrupted")
            with self.assertRaises(ProcessLookupError):
                os.kill(result["pid"], 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    def test_busy_lock_prevents_launch(self):
        with self.lock.open("w") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            process, result = self.run_task()
            self.assertEqual(process.returncode, 3)
            self.assertEqual(result["status"], "busy")
            self.assertFalse((self.root / "received.json").exists())

    def test_status_and_path_traversal(self):
        _, result = self.run_task()
        process = subprocess.run([sys.executable, str(self.runner), "status", result["run_id"]], capture_output=True, text=True)
        self.assertEqual(json.loads(process.stdout)["run_id"], result["run_id"])
        invalid = subprocess.run([sys.executable, str(self.runner), "status", "../other"], capture_output=True, text=True)
        self.assertEqual(invalid.returncode, 2)

    def test_invalid_config_and_empty_tasks_do_not_launch(self):
        (self.root / "mcp.observe.json").write_text('{"mcpServers":{"unexpected":{"command":"x"}}}')
        process, result = self.run_task()
        self.assertEqual(process.returncode, 2)
        self.assertEqual(result["status"], "configuration_error")
        self.assertFalse((self.root / "received.json").exists())
        process, _ = self.run_task("  ")
        self.assertEqual(process.returncode, 2)

    def start_waiting_run(self, *extra):
        process = subprocess.Popen(self.command("timeout", *extra), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for path in (self.root / ".runs").glob("*/status.json"):
                status = json.loads(path.read_text())
                if status.get("controller_pid") == process.pid and status.get("status") == "running":
                    return process, status
            time.sleep(0.025)
        process.terminate()
        process.communicate(timeout=5)
        self.fail("waiting fixture did not become ready")

    def stop_owned(self, run_id, *extra):
        process = subprocess.run([sys.executable, str(self.runner), "stop", run_id, *extra],
                                 capture_output=True, text=True, timeout=15)
        self.assertEqual(process.stderr, "")
        return process, json.loads(process.stdout)

    def test_browser_continuation_reuses_owned_session_with_new_artifacts_and_no_claude_history(self):
        _, original = self.run_task("success", "--profile", "browser")
        # Existing schema-v2 browser runs did not record browser_session_id.
        source_path = Path(original["artifacts"]) / "status.json"
        old = json.loads(source_path.read_text())
        old.pop("browser_session_id")
        old["schema_version"] = 2
        source_path.write_text(json.dumps(old))
        process, continued = self.run_task("next task", "--profile", "full", "--continue-browser", original["run_id"])
        self.assertEqual(process.returncode, 0)
        self.assertNotEqual(continued["run_id"], original["run_id"])
        self.assertEqual(continued["browser_session_id"], original["run_id"])
        received = json.loads((self.root / "received.json").read_text())
        self.assertEqual(received["run_id"], original["run_id"])
        self.assertEqual(received["task"], "next task")
        argv = received["argv"]
        self.assertNotIn("--resume", argv)
        self.assertNotIn("--continue", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        _, third = self.run_task("another task", "--profile", "browser", "--continue-browser", continued["run_id"])
        self.assertEqual(third["browser_session_id"], original["run_id"])

    def test_browser_continuation_rejects_unlaunched_wrong_profile_or_active_source(self):
        _, dry = self.run_task("success", "--profile", "browser", "--dry-run")
        _, workspace = self.run_task("success", "--profile", "workspace")
        for source in (dry, workspace):
            process, result = self.run_task("next", "--profile", "browser", "--continue-browser", source["run_id"])
            self.assertEqual(process.returncode, 2)
            self.assertEqual(result["status"], "configuration_error")
        active, source = self.start_waiting_run("--profile", "browser")
        try:
            process, _ = self.run_task("next", "--profile", "browser", "--continue-browser", source["run_id"])
            self.assertEqual(process.returncode, 2)
        finally:
            active.terminate()
            active.communicate(timeout=5)

    def test_browser_session_lock_prevents_parallel_continuation_even_with_different_desktop_lock(self):
        _, source = self.run_task("success", "--profile", "browser")
        active, resumed = self.start_waiting_run("--profile", "browser", "--continue-browser", source["run_id"])
        try:
            process, result = self.run_task("next", "--profile", "browser", "--continue-browser", source["run_id"],
                                            "--lock-file", str(self.root / "another-desktop.lock"))
            self.assertEqual(process.returncode, 3)
            self.assertEqual(result["status"], "busy")
            self.assertIn("browser session", result["reason"])
        finally:
            active.terminate()
            active.communicate(timeout=5)

    def test_context_from_includes_bounded_history_as_data_but_keeps_new_task_separate(self):
        report = {"outcome": "partial", "summary": "Old result", "evidence": ["old fact"], "changes": [], "blockers": ["next step"]}
        _, source = self.run_task("report:" + json.dumps(report), "--profile", "workspace")
        process, result = self.run_task("new instruction", "--profile", "workspace", "--context-from", source["run_id"])
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result["context_from"], source["run_id"])
        received = json.loads((self.root / "received.json").read_text())
        self.assertIn("Historical context", received["task"])
        self.assertIn('"summary": "Old result"', received["task"])
        self.assertTrue(received["task"].endswith("CURRENT TASK:\nnew instruction"))
        self.assertEqual((Path(result["artifacts"]) / "task.md").read_text(), "new instruction")
        self.assertEqual((Path(result["artifacts"]) / "input.md").read_text(), received["task"])
        self.assertNotIn("--resume", received["argv"])
        (Path(source["artifacts"]) / "task.md").write_text("a" * 131073)
        process, result = self.run_task("new", "--context-from", source["run_id"])
        self.assertEqual(process.returncode, 2)
        self.assertIn("128 KiB", result["error"])

    def test_run_references_reject_symlink_escape_and_path_traversal(self):
        _, source = self.run_task("success", "--profile", "browser")
        target = self.root / ".runs" / "20260101T000000Z-1234abcd"
        target.symlink_to(Path(source["artifacts"]), target_is_directory=True)
        for reference in ("../other", target.name):
            process, result = self.run_task("new", "--profile", "browser", "--continue-browser", reference)
            self.assertEqual(process.returncode, 2)
            self.assertEqual(result["status"], "configuration_error")

    def test_cooperative_stop_cancels_owned_worker_without_exposing_nonce_and_releases_locks(self):
        active, run = self.start_waiting_run("--profile", "browser")
        try:
            marker = json.loads((Path(run["artifacts"]) / "control.json").read_text())
            process, result = self.stop_owned(run["run_id"])
            self.assertEqual(process.returncode, 0)
            self.assertEqual(result["status"], "cancelled")
            output, errors = active.communicate(timeout=5)
            self.assertEqual(errors, "")
            self.assertEqual(active.returncode, 130)
            self.assertNotIn(marker["nonce"], output + process.stdout)
            with self.assertRaises(ProcessLookupError):
                os.kill(run["pid"], 0)
            repeated, result = self.stop_owned(run["run_id"])
            self.assertEqual(repeated.returncode, 0)
            self.assertFalse(result["stop_requested"])
            again, _ = self.run_task("next", "--profile", "browser", "--continue-browser", run["run_id"])
            self.assertEqual(again.returncode, 0)
        finally:
            if active.poll() is None:
                active.terminate()
                active.communicate(timeout=5)

    def test_cooperative_stop_rejects_identity_mismatch_and_worker_ignores_wrong_nonce(self):
        active, run = self.start_waiting_run("--profile", "workspace")
        try:
            directory = Path(run["artifacts"])
            marker_path = directory / "control.json"
            marker = json.loads(marker_path.read_text())
            corrupt = {**marker, "identity": {**marker["identity"], "start_and_command_sha256": "0" * 64}}
            marker_path.write_text(json.dumps(corrupt))
            process, result = self.stop_owned(run["run_id"])
            self.assertEqual(process.returncode, 2)
            self.assertIn("identity", result["error"])
            self.assertFalse((directory / "stop-request.json").exists())
            marker_path.write_text(json.dumps(marker))
            (directory / "stop-request.json").write_text(json.dumps({"run_id": run["run_id"], "nonce": "wrong"}))
            time.sleep(0.35)
            self.assertIsNone(active.poll())
            process, result = self.stop_owned(run["run_id"])
            self.assertEqual(process.returncode, 0)
            self.assertEqual(result["status"], "cancelled")
            active.communicate(timeout=5)
        finally:
            if active.poll() is None:
                active.terminate()
                active.communicate(timeout=5)

    def test_stop_never_signals_a_pid_taken_from_editable_status(self):
        unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        active, run = self.start_waiting_run("--profile", "workspace")
        try:
            status_path = Path(run["artifacts"]) / "status.json"
            tampered = json.loads(status_path.read_text())
            tampered["pid"] = unrelated.pid
            status_path.write_text(json.dumps(tampered))
            process, result = self.stop_owned(run["run_id"])
            self.assertEqual(process.returncode, 0)
            self.assertEqual(result["status"], "cancelled")
            active.communicate(timeout=5)
            self.assertIsNone(unrelated.poll())
        finally:
            if active.poll() is None:
                active.terminate()
                active.communicate(timeout=5)
            unrelated.terminate()
            unrelated.wait(timeout=5)

    def test_browser_continuation_checks_source_model_mode_and_recorded_environment(self):
        _, source = self.run_task("success", "--profile", "browser")
        status_path = Path(source["artifacts"]) / "status.json"
        original = json.loads(status_path.read_text())
        for changed in ({"model": "other/model"}, {"mode": "unknown"}, {"process_exit_code": None}):
            status_path.write_text(json.dumps({**original, **changed}))
            process, _ = self.run_task("next", "--profile", "browser", "--continue-browser", source["run_id"])
            self.assertEqual(process.returncode, 2)
        status_path.write_text(json.dumps(original))
        command_path = Path(source["artifacts"]) / "command.json"
        command = json.loads(command_path.read_text())
        command["environment_overrides"]["CLAUDE_HARNESS_RUN_ID"] = "different-session"
        command_path.write_text(json.dumps(command))
        process, result = self.run_task("next", "--profile", "browser", "--continue-browser", source["run_id"])
        self.assertEqual(process.returncode, 2)
        self.assertIn("ownership", result["error"])

    def test_old_active_runs_cannot_be_stopped_and_list_reports_liveness_without_task_text(self):
        active, run = self.start_waiting_run("--profile", "workspace")
        try:
            listing = subprocess.run([sys.executable, str(self.runner), "list", "--limit", "1"], capture_output=True, text=True)
            item = json.loads(listing.stdout)["runs"][0]
            self.assertEqual(item["run_id"], run["run_id"])
            self.assertTrue(item["controller_live"])
            self.assertNotIn("task", item)
            (Path(run["artifacts"]) / "control.json").unlink()
            process, result = self.stop_owned(run["run_id"])
            self.assertEqual(process.returncode, 2)
            self.assertIn("older runs are unsupported", result["error"])
            self.assertIsNone(active.poll())
        finally:
            active.terminate()
            active.communicate(timeout=5)

    def test_structured_report_has_separate_control_tool_and_no_independent_acceptance(self):
        process, result = self.run_task("structured_success", "--profile", "workspace", "--only-tools", "Read")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["task_outcome"], "succeeded")
        self.assertEqual(result["report_source"], "report_result")
        self.assertFalse(result["independently_accepted"])
        self.assertEqual(result["permitted_tools"], ["Read"])
        self.assertEqual(result["control_tools"], ["mcp__reporting__report_result"])
        directory = Path(result["artifacts"])
        receipt = json.loads((directory / "result.json").read_text())
        self.assertEqual(receipt["worker_report"]["summary"], "Structured fixture completed")
        self.assertEqual(receipt["claude_result"]["result"], "Fixture task completed")
        self.assertFalse(receipt["independently_accepted"])
        self.assertIsNone(receipt["report_error"])
        command = json.loads((directory / "command.json").read_text())
        self.assertEqual(command["control_tools"], result["control_tools"])
        prompt = (directory / "system-prompt.md").read_text()
        self.assertIn("available in every automated run, including read-only runs", prompt)
        self.assertIn("exactly the required fields outcome, summary, evidence, changes and blockers", prompt)
        self.assertIn("include evidence_claims when retained-evidence tools are selected", prompt)
        self.assertIn("mcp__reporting__report_result", prompt)
        self.assertEqual(command["environment_overrides"]["HARNESS_RUN_DIR"], str(directory))
        config = json.loads((directory / "mcp.run.json").read_text())
        self.assertEqual(set(config["mcpServers"]), {"reporting"})
        self.assertEqual(config["mcpServers"]["reporting"]["command"], str(self.root / "reporting/reporting-mcp"))
        argv = json.loads((self.root / "received.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "Read,mcp__reporting__report_result")
        self.assertNotIn("--disallowedTools", argv)
        self.assertIn("Bash", result["omitted_tools"])
        self.assertEqual(result["disallowed_tools"], [])
        nonce = json.loads((directory / "report-context.json").read_text())["nonce"]
        self.assertNotIn(nonce, json.dumps(result))
        self.assertNotIn(nonce, json.dumps(command))

    def test_zero_finding_worker_report_is_valid_without_unverified_output(self):
        process, result = self.run_task("structured_zero_findings", "--profile", "workspace", "--only-tools", "Read")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["task_outcome"], "succeeded")
        self.assertEqual(result["report_source"], "report_result")
        receipt = json.loads((Path(result["artifacts"]) / "result.json").read_text())
        self.assertEqual(receipt["worker_report"]["summary"], "No findings in the inspected fixture scope.")
        self.assertEqual(receipt["worker_report"]["changes"], [])
        self.assertFalse((Path(result["artifacts"]) / "unverified-output.json").exists())

    def test_corrupt_structured_report_never_falls_back_to_successful_final_json(self):
        process, result = self.run_task("structured_invalid", "--profile", "workspace")
        self.assertEqual(process.returncode, 1, result)
        self.assertEqual(result["status"], "invalid_output")
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertIsNone(result["report_source"])
        self.assertTrue(result["report_error"])
        receipt = json.loads((Path(result["artifacts"]) / "result.json").read_text())
        self.assertEqual(json.loads(receipt["claude_result"]["result"])["outcome"], "succeeded")
        self.assertIsNone(receipt["worker_report"])

    def test_structured_success_cannot_override_process_failure_denial_or_timeout(self):
        for task, status, code, extra in (
                ("structured_failure", "failed", 1, ()),
                ("structured_no_event", "invalid_output", 1, ()),
                ("structured_denied", "blocked", 4, ()),
                ("structured_timeout", "timeout", 124, ("--timeout", "0.3"))):
            with self.subTest(task=task):
                process, result = self.run_task(task, "--profile", "workspace", *extra)
                self.assertEqual(process.returncode, code, result)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["task_outcome"], "unverified")
                self.assertEqual(result["report_source"], "report_result")
                self.assertFalse(result["independently_accepted"])
                receipt = json.loads((Path(result["artifacts"]) / "result.json").read_text())
                self.assertEqual(receipt["worker_report"]["outcome"], "succeeded")

    def test_legacy_fallback_is_identified_and_plain_exit_zero_is_unverified(self):
        report = {"outcome": "succeeded", "summary": "Legacy fixture report", "evidence": ["Observed fixture state"],
                  "changes": [], "blockers": []}
        process, result = self.run_task("report:" + json.dumps(report), "--profile", "workspace")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["report_source"], "legacy_final_json")
        self.assertFalse(result["independently_accepted"])
        process, result = self.run_task("ordinary prose", "--profile", "workspace")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["task_outcome"], "unverified")
        self.assertIsNone(result["report_source"])
        self.assertFalse(result["independently_accepted"])

    def test_interactive_does_not_enable_single_assignment_reporting(self):
        process = subprocess.run(self.runner_command("interactive", "--dry-run", "--profile", "workspace",
                                                      "--executable", str(self.fixture)),
                                 capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["control_tools"], [])
        directory = Path(result["artifacts"])
        self.assertFalse((directory / "report-context.json").exists())
        command = json.loads((directory / "command.json").read_text())
        self.assertNotIn("HARNESS_RUN_DIR", command["environment_overrides"])
        self.assertNotIn("mcp__reporting__report_result", command["argv"])
        self.assertEqual(json.loads((directory / "mcp.run.json").read_text()), {"mcpServers": {}})

    def test_explicit_fixed_model_is_routed_with_current_run_identity(self):
        process, result = self.run_task("inspect", "--profile", "workspace", "--model", "nemotron")
        self.assertEqual(process.returncode, 0, result)
        expected = "open_router/nvidia/nemotron-3-super-120b-a12b:free"
        self.assertEqual(result["model"], expected)
        self.assertTrue(result["model_selection"]["verified"])
        self.assertFalse(result["model_selection"]["nondeterministic"])
        self.assertEqual(result["model_selection"]["configured_fallbacks"], [])
        received = json.loads((self.root / "received.json").read_text())
        self.assertEqual(received["argv"][received["argv"].index("--model") + 1], "sonnet")
        self.assertEqual(received["model_env"], expected)
        self.assertIn("X-Harness-Model: " + expected, received["custom_headers"])
        self.assertIn("X-Harness-Run-ID: " + result["run_id"], received["custom_headers"])

    def test_service_profiles_have_exact_modes_no_desktop_lock_and_fixed_default_model(self):
        for profile, mode in (("services", "read"), ("services-write", "write")):
            with self.subTest(profile=profile):
                process, result = self.run_task("inspect fixture services", "--profile", profile)
                self.assertEqual(process.returncode, 0, result)
                self.assertFalse(result["uses_desktop_lock"])
                self.assertEqual(result["model"], "open_router/nvidia/nemotron-3-super-120b-a12b:free")
                self.assertTrue(all(name.startswith("mcp__services__") for name in result["permitted_tools"]))
                config = json.loads((Path(result["artifacts"]) / "mcp.run.json").read_text())
                self.assertEqual(set(config["mcpServers"]), {"services", "reporting"})
                self.assertEqual(config["mcpServers"]["services"]["args"], ["--mode", mode])

    def test_service_configuration_cannot_increase_profile_write_authority(self):
        for profile, mode in (("services", "write"), ("services-write", "read"), ("full", "write")):
            with self.subTest(profile=profile):
                path = self.root / f"mcp.{profile}.json"
                config = json.loads(path.read_text())
                config["mcpServers"]["services"]["args"] = ["--mode", mode]
                path.write_text(json.dumps(config))
                process, result = self.run_task("must not launch", "--profile", profile)
                self.assertEqual(process.returncode, 2, result)
                self.assertEqual(result["status"], "configuration_error")
                self.assertFalse((self.root / "received.json").exists())
                self.assertFalse((self.root / ".runs").exists())

    def test_model_policy_rejects_unreviewed_paid_or_incompatible_routes_before_launch(self):
        for model, profile in (("unreviewed/vendor", "workspace"), ("nemotron", "observe")):
            with self.subTest(model=model):
                process, result = self.run_task("must not launch", "--profile", profile, "--model", model)
                self.assertEqual(process.returncode, 2, result)
                self.assertFalse((self.root / ".runs").exists())
        snapshot = json.loads(self.catalog.read_text())
        next(row for row in snapshot["data"] if row["id"] == "openrouter/free")["pricing"]["prompt"] = "0.01"
        self.catalog.write_text(json.dumps(snapshot))
        process, result = self.run_task("must not launch", "--profile", "workspace")
        self.assertEqual(process.returncode, 2, result)
        self.assertIn("zero", result["error"])
        self.assertFalse((self.root / "received.json").exists())
        self.assertFalse((self.root / ".runs").exists())

    def test_proxy_preflight_rejects_incompatible_or_fallback_enabled_server(self):
        for patch in ({"vision_adapter": False}, {"model_routing_protocol": 0}, {"routing_headers": []}, {"context_admission_policy": 0},
                      {"configured_fallbacks": ["paid-model"]}, {"harness": "unrelated"}):
            with self.subTest(patch=patch):
                self.proxy_status_file.write_text(json.dumps({**self.proxy_status, **patch}))
                process, result = self.run_task("must not launch", "--profile", "workspace")
                self.assertEqual(process.returncode, 2, result)
                self.assertEqual(result["status"], "configuration_error")
                self.assertFalse((self.root / "received.json").exists())
                self.assertFalse((self.root / ".runs").exists())


if __name__ == "__main__":
    unittest.main()
