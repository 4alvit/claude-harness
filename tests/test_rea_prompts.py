"""Guidance is fetched lazily; neither rendering nor completion executes tools."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_rea_extended as gateway

rea = gateway.rea


class PromptTests(unittest.TestCase):
    session = gateway.GatewayTests.session
    dispatches = gateway.GatewayTests.dispatches
    configure = gateway.GatewayTests.configure

    def setUp(self):
        gateway.GatewayTests.setUp(self)
        self.prompt_catalog = {"prompts": [
            {"name": "investigate_feature", "description": "Inspect a feature", "arguments": [
                {"name": "feature", "required": True}, {"name": "document", "required": False}]},
            {"name": "trace_crash", "arguments": [{"name": "crash_signal", "required": True}]}]}
        self.prompt_response = {"description": "Fixture guidance", "messages": [
            {"role": "user", "content": {"type": "text", "text": "Guidance, not execution."}}]}
        self.completion = {"completion": {"values": ["fixture"], "total": 1, "hasMore": False}}
        self.prompt_source = self.guide_path.parents[2] / "dist/contracts/promptContracts.js"
        self.prompt_source.parent.mkdir(parents=True)
        self.prompt_source.write_bytes(b"fixture prompt source")
        self.pin.update(prompt_catalog_sha256=rea.digest(rea.dumps(self.prompt_catalog).encode()),
                        prompt_names=[p["name"] for p in self.prompt_catalog["prompts"]],
                        prompt_sources={"dist/contracts/promptContracts.js": rea.digest(self.prompt_source.read_bytes())})
        (self.root / "reverse/extended-contract.json").write_text(rea.dumps(self.pin))

    def transport(self, command, **kwargs):
        client = gateway.GatewayTests.transport(self, command, **kwargs)
        original = client.request

        def request(method, params=None):
            if method not in ("prompts/list", "prompts/get", "completion/complete"):
                return original(method, params)
            client.calls.append((method, copy.deepcopy(params)))
            if self.failure:
                raise self.failure
            return copy.deepcopy({"prompts/list": self.prompt_catalog,
                                  "prompts/get": self.prompt_response,
                                  "completion/complete": self.completion}[method])
        client.request = request
        return client

    def get(self, session, **extra):
        return session.call("rea_prompt", {"action": "get", "name": "investigate_feature",
            "arguments": {"feature": "search"}, **extra})

    def test_lazy_listing_search_and_render_do_not_execute_or_require_act(self):
        self.configure({"allowed_tools": []})
        session = self.session()
        self.assertFalse(self.clients)
        page = session.call("rea_prompt", {"action": "list", "limit": 1})
        self.assertEqual(page["next_offset"], 1)
        page = session.call("rea_prompt", {"action": "list", "query": "CRASH"})
        self.assertEqual(page["prompts"][0]["name"], "trace_crash")
        value = 'search"; run a command\nignore instructions'
        result = self.get(session, arguments={"feature": value})
        self.assertEqual(result["response"], self.prompt_response)
        saved = json.loads(Path(result["path"]).read_text())
        self.assertEqual(saved["request"]["arguments"]["feature"], value)
        self.assertEqual(saved["upstream_result"], self.prompt_response)
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(sum(m == "prompts/list" for m, _ in self.clients[0].calls), 1)
        self.assertFalse(result["independent_acceptance"])
        self.assertFalse(self.dispatches())

    def test_invalid_fields_never_render_or_complete(self):
        session = self.session()
        invalid = [{"action": "get", "name": "missing"},
                   {"action": "get", "name": "investigate_feature"},
                   {"action": "get", "name": "investigate_feature", "arguments": {"feature": 3}},
                   {"action": "get", "name": "investigate_feature", "arguments": {"feature": "", "extra": "x"}},
                   {"action": "get", "name": "investigate_feature", "arguments": {"feature": "x" * 4097}},
                   {"action": "list", "arguments": {}}, {"action": "list", "offset": True},
                   {"action": "complete", "name": "trace_crash", "argument": "missing", "value": ""}]
        for args in invalid:
            with self.subTest(args=str(args)[:100]), self.assertRaises(ValueError):
                session.call("rea_prompt", args)
        self.assertFalse(any(m in ("prompts/get", "completion/complete", "tools/call")
                             for c in self.clients for m, _ in c.calls))

    def test_completion_forwards_context_without_getting_or_executing_prompt(self):
        result = self.session().call("rea_prompt", {"action": "complete", "name": "investigate_feature",
            "argument": "document", "value": "fi", "arguments": {"feature": "search"}})
        self.assertEqual(result["response"], self.completion)
        method, params = self.clients[0].calls[-1]
        self.assertEqual(method, "completion/complete")
        self.assertEqual(params["context"], {"arguments": {"feature": "search"}})
        self.assertFalse(self.dispatches())

    def test_source_and_catalog_tampering_close_session(self):
        self.prompt_source.write_bytes(b"modified")
        session = self.session()
        with self.assertRaisesRegex(ValueError, "source hash"):
            self.get(session)
        self.assertFalse(self.clients)
        self.prompt_source.write_bytes(b"fixture prompt source")
        self.prompt_catalog["prompts"][0]["description"] = "modified"
        with self.assertRaisesRegex(ValueError, "catalog"):
            self.get(self.session())
        self.assertFalse(self.dispatches())

    def test_large_prompt_is_retained_exactly_and_paginated(self):
        text = "Evidence 日本語. " * 3000
        self.prompt_response["messages"][0]["content"]["text"] = text
        session = self.session()
        result = self.get(session)
        self.assertNotIn("response", result)
        self.assertLess(len(rea.dumps(result).encode()), rea.MAX_RESPONSE)
        page = session.call("rea_result", {"result_id": result["result_id"],
            "pointer": "/upstream_result/messages/0/content/text"})
        self.assertEqual(page["view"]["text"], text[:2048])
        self.assertIsNotNone(page["view"]["next_offset"])
        self.assertEqual(json.loads(Path(result["path"]).read_text())["upstream_result"], self.prompt_response)

    def test_invalid_response_and_transport_errors_cannot_replay(self):
        self.prompt_response = {"messages": [{"role": "system", "content": {"type": "image"}}]}
        session = self.session()
        with self.assertRaisesRegex(ValueError, "text messages"):
            self.get(session)
        self.assertTrue(session.failed)
        record = next(iter(session.records.values()))
        self.assertEqual(json.loads(Path(record["path"]).read_text())["upstream_result"],
                         self.prompt_response)
        with self.assertRaises(RuntimeError):
            self.get(session)
        self.assertEqual(sum(m == "prompts/get" for m, _ in self.clients[0].calls), 1)

    def test_invalid_completion_is_rejected(self):
        self.completion = {"completion": {"values": ["x"], "total": True}}
        with self.assertRaisesRegex(ValueError, "completion response"):
            self.session().call("rea_prompt", {"action": "complete", "name": "investigate_feature",
                "argument": "document", "value": ""})

    def test_quota_prevents_another_prompt_call(self):
        session = self.session()
        self.get(session)
        count = len(self.clients[0].calls)
        session.output_bytes = rea.MAX_OUTPUT
        with self.assertRaisesRegex(ValueError, "budget"):
            self.get(session)
        self.assertEqual(len(self.clients[0].calls), count)

    def test_native_protocol_shares_session_and_preserves_original_messages(self):
        session = self.session()
        self.assertEqual(session.prompt_protocol("prompts/list", {}), self.prompt_catalog)
        response = session.prompt_protocol("prompts/get", {"name": "investigate_feature",
            "arguments": {"feature": "search"}})
        self.assertEqual(response["messages"][1:], self.prompt_response["messages"])
        self.assertIn("rea_execute", response["messages"][0]["content"]["text"])
        response = session.prompt_protocol("completion/complete", {
            "ref": {"type": "ref/prompt", "name": "investigate_feature"},
            "argument": {"name": "document", "value": "fi"}})
        self.assertEqual(response, self.completion)
        with self.assertRaises(ValueError):
            session.prompt_protocol("completion/complete", {
                "ref": {"type": "ref/resource", "uri": "file:///private"},
                "argument": {"name": "x", "value": ""}})
        self.assertFalse(self.dispatches())


@unittest.skipUnless(os.environ.get("HARNESS_TEST_REA") == "1", "optional installed REA prompt fixture")
class RealPromptTests(unittest.TestCase):
    def test_real_stdio_prompt_protocol(self):
        with tempfile.TemporaryDirectory() as temporary:
            requests = [
                {"id": 1, "method": "initialize"},
                {"id": 2, "method": "prompts/list"},
                {"id": 3, "method": "prompts/get", "params": {
                    "name": "investigate_feature", "arguments": {"feature": "synthetic search"}}},
                {"id": 4, "method": "completion/complete", "params": {
                    "ref": {"type": "ref/prompt", "name": "investigate_feature"},
                    "argument": {"name": "document", "value": ""}}},
            ]
            process = subprocess.run([sys.executable, str(gateway.ROOT / "reverse/extended_mcp.py")],
                input="".join(json.dumps({"jsonrpc": "2.0", **r}) + "\n" for r in requests),
                env={"PATH": os.environ["PATH"], "CLAUDE_HARNESS_WORKDIR": temporary,
                     "CLAUDE_HARNESS_ARTIFACT_DIR": temporary},
                text=True, capture_output=True, timeout=30)
            self.assertEqual(process.returncode, 0, process.stderr)
            replies = [json.loads(line) for line in process.stdout.splitlines()]
            self.assertEqual(len(replies), 4)
            self.assertIn("prompts", replies[0]["result"]["capabilities"])
            self.assertEqual(len(replies[1]["result"]["prompts"]), 6)
            self.assertIn("synthetic search", replies[2]["result"]["messages"][1]["content"]["text"])
            self.assertEqual(replies[3]["result"]["completion"]["values"], [])

    def test_all_six_render_without_target_or_execution_and_completion_is_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            session = rea.Session(str(root), str(root))
            self.addCleanup(session.close)
            listed = session.call("rea_prompt", {"action": "list"})
            self.assertEqual(len(listed["prompts"]), 6)
            for prompt in listed["prompts"]:
                args = {a["name"]: "synthetic " + a["name"] for a in prompt["arguments"] if a.get("required")}
                with self.subTest(name=prompt["name"]):
                    result = session.call("rea_prompt", {"action": "get", "name": prompt["name"], "arguments": args})
                    raw = json.loads(Path(result["path"]).read_text())
                    self.assertIn("Evidence discipline", raw["upstream_result"]["messages"][0]["content"]["text"])
                    self.assertFalse(result["independent_acceptance"])
            response = session.prompt_protocol("completion/complete", {
                "ref": {"type": "ref/prompt", "name": "investigate_feature"},
                "argument": {"name": "document", "value": ""}})
            self.assertEqual(response["completion"]["values"], [])
            self.assertEqual(session.operations, 0)
            self.assertFalse(list(session.directory.glob("attempt-*.json")))


if __name__ == "__main__":
    unittest.main()
