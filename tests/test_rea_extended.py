"""Lazy REA gateway boundaries and optional installed-package evidence checks."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reverse"))
import extended_mcp as rea


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work, self.artifacts = self.root / "work", self.root / "artifacts"
        self.work.mkdir()
        self.artifacts.mkdir()
        (self.root / "reverse").mkdir()
        self.catalog = {"tools": [{"name": name, "description": f"Inspect {name} evidence.",
            "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}},
                            "additionalProperties": False}}
            for name in ("binary_session", "inspect_fixture", "large_schema")]}
        self.catalog["tools"][-1]["inputSchema"]["$defs"] = {
            "explanation": {"description": "large schema explanation " * 1000}}
        self.guide = ("# Upstream reference\n" + "Evidence café 日本語.\n" * 600).encode()
        self.pin = {"version": rea.VERSION, "skill_version": 37,
                    "prompt_sources": {},
                    "catalog_sha256": rea.digest(rea.dumps(self.catalog).encode()),
                    "tool_names": [item["name"] for item in self.catalog["tools"]],
                    "guides": {"SKILL.md": rea.digest(self.guide)}}
        (self.root / "reverse/extended-contract.json").write_text(rea.dumps(self.pin))
        self.guide_path = self.root / "reverse/node_modules/rea-agents/skills/reverse-engineer-anything/SKILL.md"
        self.guide_path.parent.mkdir(parents=True)
        self.guide_path.write_bytes(self.guide)
        self.clients = []
        self.response = {"content": [{"type": "text", "text": rea.dumps({
            "evidence_id": "fixture-evidence", "normalized_result": {"observed": [1, 2, 3]},
            "coverage": "partial", "unknowns": ["runtime untested"]})}], "isError": False}
        self.failure = None
        self.identity = {"serverInfo": {"name": "rea", "version": rea.VERSION}}
        for patch in (mock.patch.object(rea, "ROOT", self.root),
                      mock.patch.object(rea, "runtime", return_value=["/fixture/node", "/fixture/rea.mjs"])):
            patch.start()
            self.addCleanup(patch.stop)

    def transport(self, command, **kwargs):
        owner = self

        class Client:
            def __init__(self):
                self.calls, self.closed = [], False
                self.command, self.options = command, kwargs

            def initialize(self):
                return copy.deepcopy(owner.identity)

            def request(self, method, params=None):
                self.calls.append((method, copy.deepcopy(params)))
                if method == "tools/list":
                    return copy.deepcopy(owner.catalog)
                if method != "tools/call":
                    raise AssertionError(method)
                if owner.failure:
                    raise owner.failure
                return copy.deepcopy(owner.response)

            def close(self):
                self.closed = True

        client = Client()
        self.clients.append(client)
        return client

    def session(self):
        session = rea.Session(str(self.work), str(self.artifacts), transport=self.transport)
        self.addCleanup(session.close)
        return session

    def configure(self, value):
        (self.root / ".state").mkdir(exist_ok=True)
        (self.root / ".state/rea-extended.json").write_text(rea.dumps(value))

    def execute(self, session, **arguments):
        return session.call("rea_execute", {"tool": "inspect_fixture", "arguments": arguments})

    def dispatches(self):
        return [call for client in self.clients for call in client.calls if call[0] == "tools/call"]

    def test_lazy_start_and_guide_pagination_do_not_start_upstream(self):
        session = self.session()
        self.assertEqual(self.clients, [])
        parts, offset = [], 0
        while offset is not None:
            page = session.call("rea_catalog", {"guide": "SKILL.md", "offset": offset})
            parts.append(page["text"])
            self.assertEqual(page["sha256"], self.pin["guides"]["SKILL.md"])
            self.assertEqual(page["offset_unit"], "Unicode characters")
            offset = page["next_offset"]
        self.assertEqual("".join(parts), self.guide.decode())
        self.assertEqual(self.clients, [])

    def test_catalog_pages_and_exact_schema_preserve_one_session(self):
        session = self.session()
        first = session.call("rea_catalog", {"limit": 1})
        second = session.call("rea_catalog", {"offset": first["next_offset"], "limit": 1})
        self.assertEqual(first["tools"][0]["name"], "binary_session")
        self.assertEqual(second["tools"][0]["name"], "inspect_fixture")
        matched = session.call("rea_catalog", {"query": "INSPECT_FIXTURE"})
        self.assertEqual(matched["total_matches"], 1)
        schema = session.call("rea_catalog", {"name": "inspect_fixture"})
        self.assertEqual(schema["inputSchema"], self.catalog["tools"][1]["inputSchema"])
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(self.clients[0].calls, [("tools/list", None)])
        self.assertFalse(self.dispatches())

    def test_large_schema_is_retained_complete_and_paged_without_model_injection(self):
        session = self.session()
        result = session.call("rea_catalog", {"name": "large_schema"})
        self.assertEqual(result["kind"], "schema")
        self.assertLess(len(rea.dumps(result).encode()), rea.MAX_RESPONSE)
        saved = json.loads(Path(result["path"]).read_text())
        self.assertEqual(saved["inputSchema"], self.catalog["tools"][-1]["inputSchema"])
        page = session.call("rea_result", {"result_id": result["result_id"],
            "pointer": "/inputSchema/$defs/explanation/description"})
        self.assertEqual(page["view"]["text"], saved["inputSchema"]["$defs"]["explanation"]["description"][:2048])
        self.assertIsNotNone(page["view"]["next_offset"])
        self.assertFalse(self.dispatches())

    def test_catalog_digest_covers_schema_description_and_server_identity(self):
        for field, changed in (("description", "changed description"), ("inputSchema", {"type": "string"})):
            with self.subTest(field=field):
                original = copy.deepcopy(self.catalog)
                self.catalog["tools"][0][field] = changed
                session = self.session()
                with self.assertRaisesRegex(ValueError, "catalog"):
                    session.call("rea_catalog", {})
                self.assertTrue(self.clients[-1].closed)
                self.assertTrue(session.failed)
                self.catalog = original
        self.identity["serverInfo"]["version"] = "unexpected"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.session().call("rea_catalog", {})
        self.assertFalse(self.dispatches())

    def test_selector_validation_unknown_tools_and_guides_cannot_dispatch(self):
        session = self.session()
        invalid = [("rea_catalog", {"query": "x", "name": "inspect_fixture"}),
                   ("rea_catalog", {"guide": "../SKILL.md"}),
                   ("rea_catalog", {"name": "not_a_tool"}),
                   ("rea_catalog", {"offset": True}),
                   ("rea_execute", {"tool": "inspect_*", "arguments": {}}),
                   ("rea_execute", {"tool": "inspect_fixture", "arguments": []}),
                   ("rea_execute", {"tool": "inspect_fixture", "arguments": {}, "shell": True}),
                   ("rea_arbitrary", {})]
        for name, args in invalid:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                session.call(name, args)
        self.assertFalse(self.dispatches())

    def test_settings_reject_startup_targets_shell_and_wildcard_execution(self):
        invalid = [{"unexpected": True}, {"command": ["sh"]},
                   {"env": {"REA_TARGET": "/private/target"}},
                   {"env": {"NODE_OPTIONS": "--require /injected"}},
                   {"env": {"ANTHROPIC_API_KEY": "secret"}},
                   {"env": {"JAVA_HOME": "bad\x00value"}},
                   {"allowed_tools": ["inspect_*"]}, {"allowed_tools": ["inspect_fixture"] * 2},
                   {"allowed_tools": "inspect_fixture"}, {"timeout_seconds": True},
                   {"timeout_seconds": 0}, {"timeout_seconds": 1801}]
        for value in invalid:
            with self.subTest(value=value):
                self.configure(value)
                with self.assertRaises(ValueError):
                    self.session()
        self.assertEqual(self.clients, [])

    def test_empty_execution_allowlist_keeps_catalog_available(self):
        self.configure({"allowed_tools": []})
        session = self.session()
        result = session.call("rea_catalog", {})
        self.assertTrue(result["tools"])
        self.assertTrue(all(not item["execution_allowed"] for item in result["tools"]))
        with self.assertRaisesRegex(ValueError, "allowlist"):
            self.execute(session)
        self.assertFalse(self.dispatches())

    def test_explicit_engine_environment_excludes_inherited_secrets_and_startup_flags(self):
        self.configure({"env": {"JAVA_HOME": "/approved/java", "REA_ANALYSIS_PROVIDER": "ghidra"},
                        "allowed_tools": ["inspect_fixture"], "timeout_seconds": 12})
        session = self.session()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "private-key", "REA_TARGET": "/bad/target",
                                          "NODE_OPTIONS": "--require /injected", "JAVA_HOME": "/wrong/java"}):
            session.call("rea_catalog", {})
        env = self.clients[0].options["env"]
        self.assertEqual(env["JAVA_HOME"], "/approved/java")
        self.assertEqual(env["REA_ANALYSIS_PROVIDER"], "ghidra")
        for key in ("ANTHROPIC_API_KEY", "REA_TARGET", "NODE_OPTIONS"):
            self.assertNotIn(key, env)
        self.assertEqual(self.clients[0].options["cwd"], self.work)
        self.assertEqual(self.clients[0].options["timeout"], 12)
        self.assertEqual(self.clients[0].command, ["/fixture/node", "/fixture/rea.mjs", "mcp"])
        policy = (session.directory / "policy.json").read_text()
        self.assertNotIn("/approved/java", policy)
        self.assertNotIn("private-key", policy)

    def test_execution_retains_exact_response_and_source_arguments_with_coverage(self):
        session = self.session()
        # Extended execution explicitly has host authority, unlike static capture.
        result = self.execute(session, path="/operator-authorized/outside-workdir")
        self.assertTrue(result["ok"])
        self.assertFalse(result["independent_acceptance"])
        self.assertEqual(result["view"]["pointer"], "/decoded_content/0")
        saved = json.loads(Path(result["path"]).read_text())
        self.assertEqual(saved["upstream_result"], self.response)
        self.assertEqual(saved["decoded_content"][0]["unknowns"], ["runtime untested"])
        self.assertEqual(saved["decoded_content"][0]["coverage"], "partial")
        self.assertEqual(rea.digest(Path(result["path"]).read_bytes()), result["sha256"])
        attempt = json.loads(Path(result["attempt_path"]).read_text())
        self.assertEqual(attempt["arguments"]["path"], "/operator-authorized/outside-workdir")
        self.assertEqual(attempt["status"], "dispatch_intended")
        self.assertEqual(Path(result["path"]).stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(self.dispatches()), 1)

    def test_upstream_errors_remain_errors_with_retained_original_evidence(self):
        self.response = {"isError": True, "content": [{"type": "text", "text": "engine missing"}]}
        result = self.execute(self.session())
        self.assertFalse(result["ok"])
        self.assertTrue(result["upstream_is_error"])
        self.assertFalse(result["independent_acceptance"])
        retained = json.loads(Path(result["path"]).read_text())
        self.assertEqual(retained["upstream_result"], self.response)
        self.assertEqual(retained["decoded_content"], ["engine missing"])

    def test_malformed_upstream_responses_are_retained_and_close_session(self):
        for response in (None, [], {}, {"content": "not blocks"},
                         {"content": [], "isError": "false"},
                         {"content": [None]}, {"content": [{"type": "text", "text": {}}]}):
            with self.subTest(response=response):
                self.response = response
                session = self.session()
                result = self.execute(session)
                self.assertFalse(result["ok"])
                self.assertFalse(result["independent_acceptance"])
                self.assertEqual(result["kind"], "invalid-response")
                self.assertTrue(session.failed)
                self.assertTrue(self.clients[-1].closed)
                saved = json.loads(Path(result["path"]).read_text())
                self.assertEqual(saved["upstream_result"], response)
                page = session.call("rea_result", {"result_id": result["result_id"]})
                self.assertEqual(page["sha256"], result["sha256"])
                count = len(self.dispatches())
                with self.assertRaisesRegex(RuntimeError, "cannot reconnect"):
                    self.execute(session)
                self.assertEqual(len(self.dispatches()), count)

    def test_tampered_result_and_unknown_result_ids_fail(self):
        session = self.session()
        result = self.execute(session)
        with self.assertRaises(KeyError):
            session.call("rea_result", {"result_id": "0" * 32})
        Path(result["path"]).write_text("{}")
        with self.assertRaisesRegex(ValueError, "changed"):
            session.call("rea_result", {"result_id": result["result_id"]})
        self.assertEqual(len(self.dispatches()), 1)

    def test_transport_loss_preserves_old_results_and_never_reconnects_or_replays(self):
        session = self.session()
        result = self.execute(session)
        self.failure = RuntimeError("connection lost after uncertain dispatch")
        with self.assertRaisesRegex(RuntimeError, "connection lost"):
            self.execute(session)
        self.assertTrue(session.failed)
        self.assertTrue(self.clients[0].closed)
        page = session.call("rea_result", {"result_id": result["result_id"], "pointer": "/decoded_content"})
        self.assertEqual(page["view"]["items"][0]["value"]["coverage"], "partial")
        with self.assertRaisesRegex(RuntimeError, "cannot reconnect"):
            self.execute(session)
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(len(self.dispatches()), 2)
        self.assertEqual(len(list(session.directory.glob("attempt-*.json"))), 2)

    def test_budgets_fail_before_execution_dispatch(self):
        for field, value in (("operations", 32), ("calls", 256),
                             ("output_bytes", rea.MAX_OUTPUT), ("storage_bytes", rea.MAX_STORAGE)):
            with self.subTest(field=field):
                session = self.session()
                setattr(session, field, value)
                with self.assertRaisesRegex(ValueError, "budget|exhausted"):
                    self.execute(session)
        self.assertEqual(self.clients, [])
        self.assertFalse(self.dispatches())

    def test_catalog_storage_is_reserved_before_first_execution_dispatch(self):
        session = self.session()
        available = rea.MAX_FRAME * 2 + rea.MAX_REQUEST
        # Enough for the response reservation alone, but not for the still-lazy catalog.
        with mock.patch.object(rea, "MAX_STORAGE", session.storage_bytes + available):
            with self.assertRaisesRegex(ValueError, "budget|limit"):
                self.execute(session)
        self.assertFalse(self.dispatches(), "Catalog storage must not consume reserved response space after dispatch")

    def test_oversized_input_fails_without_starting_upstream(self):
        session = self.session()
        with self.assertRaisesRegex(ValueError, "128 KiB"):
            self.execute(session, path="x" * rea.MAX_REQUEST)
        self.assertEqual(self.clients, [])

    def test_guide_hash_tamper_fails_without_starting_upstream(self):
        session = self.session()
        self.guide_path.write_bytes(self.guide + b"changed")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            session.call("rea_catalog", {"guide": "SKILL.md"})
        self.assertEqual(self.clients, [])


class ExtendedPublishedContractTests(unittest.TestCase):
    def test_published_contract_and_gateway_remain_bounded(self):
        pin = json.loads((ROOT / "reverse/extended-contract.json").read_text())
        self.assertEqual(pin["version"], "6.7.0")
        self.assertEqual(len(pin["tool_names"]), 207)
        self.assertEqual(len(set(pin["tool_names"])), 207)
        self.assertEqual(len(pin["catalog_sha256"]), 64)
        self.assertIn("SKILL.md", pin["guides"])
        self.assertIn("binary_session", pin["tool_names"])
        self.assertIn("inspect_managed_artifact", pin["tool_names"])
        self.assertLess(len(rea.dumps(rea.TOOLS).encode()), 6000)
        self.assertEqual(len(rea.TOOLS), 4)
        for tool in rea.TOOLS:
            self.assertEqual(tool["annotations"]["readOnlyHint"], tool["name"] != "rea_execute")

    def test_stdio_discovery_does_not_require_node_or_runtime(self):
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        result = subprocess.run([sys.executable, str(ROOT / "reverse/extended_mcp.py")],
            input="".join(json.dumps(message) + "\n" for message in messages),
            env={"PATH": "/nonexistent"}, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([tool["name"] for tool in replies[1]["result"]["tools"]],
                         ["rea_catalog", "rea_execute", "rea_result", "rea_prompt"])


@unittest.skipUnless(os.environ.get("HARNESS_TEST_REA") == "1", "optional installed REA gateway fixture")
class RealExtendedTests(unittest.TestCase):
    def test_real_catalog_target_free_session_and_static_javascript(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            app, artifacts = root / "app", root / "artifacts"
            shutil.copytree(ROOT / "tests/fixtures/rea-app", app)
            artifacts.mkdir()
            before = {path.name: path.read_bytes() for path in app.iterdir()}
            session = rea.Session(str(root), str(artifacts))
            self.addCleanup(session.close)
            catalog = session.call("rea_catalog", {})
            self.assertEqual(catalog["total_matches"], 207)
            self.assertEqual(len(session.upstream), 207)
            status = session.call("rea_execute", {"tool": "binary_session", "arguments": {}})
            self.assertTrue(status["ok"], status)
            decoded = json.loads(Path(status["path"]).read_text())["decoded_content"]
            self.assertFalse(decoded[0]["result"]["open"])
            result = session.call("rea_execute", {"tool": "analyze_javascript_application",
                "arguments": {"input_path": str(app), "format": "auto", "integrity_policy": "fail"}})
            self.assertTrue(result["ok"], result)
            decoded = json.loads(Path(result["path"]).read_text())["decoded_content"]
            self.assertEqual(decoded[0]["operation"], "analyze_javascript_application")
            self.assertFalse(result["independent_acceptance"])
            self.assertEqual({path.name: path.read_bytes() for path in app.iterdir()}, before)


if __name__ == "__main__":
    unittest.main()
