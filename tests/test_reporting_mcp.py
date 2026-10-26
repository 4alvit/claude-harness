"""Offline end-to-end stdio protocol tests for the reporting MCP server."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import run_reports

SAMPLE = {"outcome": "succeeded", "summary": "Fixture inspected", "evidence": ["Fixture state: ready"],
          "changes": [], "blockers": []}


class ReportingMCPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.run_id = "20261002T010203Z-1234abcd"
        self.directory = self.root / ".runs" / self.run_id
        self.directory.mkdir(parents=True, mode=0o700)
        self.nonce = run_reports.prepare_run(self.directory, self.run_id)
        self.environment = os.environ.copy()
        self.environment["HARNESS_RUN_DIR"] = str(self.directory)
        self.environment["HARNESS_REPORTING_PYTHON"] = sys.executable

    def tearDown(self):
        self.temporary.cleanup()

    def invoke(self, requests, *, environment=None):
        raw = requests if isinstance(requests, str) else "".join(json.dumps(item) + "\n" for item in requests)
        process = subprocess.run([str(ROOT / "reporting/reporting-mcp")], input=raw, capture_output=True,
                                 text=True, timeout=5, env=environment or self.environment)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stderr, "")
        return [json.loads(line) for line in process.stdout.splitlines()]

    @staticmethod
    def call(arguments=SAMPLE, name="report_result", request_id=3):
        return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                "params": {"name": name, "arguments": arguments}}

    def test_handshake_exact_catalog_report_and_duplicate_rejection(self):
        output = self.invoke([{"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                              {"jsonrpc": "2.0", "method": "notifications/initialized"},
                              {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, self.call(), self.call(request_id=4)])
        self.assertEqual(len(output), 4)
        self.assertEqual(output[0]["result"]["protocolVersion"], "2024-11-05")
        tools = output[1]["result"]["tools"]
        self.assertEqual([item["name"] for item in tools], ["report_result"])
        self.assertFalse(tools[0]["inputSchema"]["additionalProperties"])
        self.assertFalse(output[2]["result"]["isError"])
        value = json.loads(output[2]["result"]["content"][0]["text"])
        self.assertFalse(value["independently_verified"])
        self.assertNotIn(self.nonce, json.dumps(output))
        self.assertTrue(output[3]["result"]["isError"])
        self.assertEqual(json.loads(output[3]["result"]["content"][0]["text"])["code"], "REPORT_EXISTS")
        self.assertEqual(run_reports.read_report(self.directory, self.run_id, self.nonce), SAMPLE)

    def test_missing_environment_rejects_without_writing(self):
        environment = self.environment.copy()
        del environment["HARNESS_RUN_DIR"]
        output = self.invoke([self.call()], environment=environment)[0]
        value = json.loads(output["result"]["content"][0]["text"])
        self.assertEqual(value["code"], "MISSING_CONTEXT")
        self.assertNotIn("correction", value)
        self.assertIsNone(run_reports.read_report(self.directory, self.run_id, self.nonce))

    def test_semantic_corrections_preserve_facts_and_single_assignment(self):
        blocked_success = {**SAMPLE, "blockers": ["Observed fixture remained unavailable"]}
        honest_partial = {**blocked_success, "outcome": "partial"}
        output = self.invoke([
            self.call({**SAMPLE, "evidence": []}, request_id=1),
            self.call(blocked_success, request_id=2),
            self.call(honest_partial, request_id=3),
            self.call(honest_partial, request_id=4),
        ])
        values = [json.loads(item["result"]["content"][0]["text"]) for item in output]
        self.assertEqual(values[0]["correction"]["field"], "/evidence")
        self.assertEqual(values[0]["correction"]["rule"], "observed_evidence_required")
        self.assertIn("do not invent evidence", values[0]["error"])
        self.assertEqual(values[1]["correction"]["field"], "/outcome")
        self.assertEqual(values[1]["correction"]["rule"], "unresolved_blockers")
        for value in values[:2]:
            self.assertFalse(value["recorded"])
            self.assertFalse(value["correction"]["repeat_task_actions"])
            self.assertTrue(value["correction"]["preserve_observed_facts"])
        self.assertTrue(values[2]["recorded"])
        self.assertFalse(values[2]["independently_verified"])
        self.assertNotIn("correction", values[2])
        self.assertEqual(values[3]["code"], "REPORT_EXISTS")
        self.assertNotIn("correction", values[3])
        self.assertEqual(run_reports.read_report(self.directory, self.run_id, self.nonce), honest_partial)

    def test_evidence_profile_missing_claims_has_scoped_correction(self):
        (self.directory / run_reports.CONTEXT_FILE).unlink()
        self.nonce = run_reports.prepare_run(self.directory, self.run_id, evidence_required=True)
        response = self.invoke([self.call()])[0]["result"]
        value = json.loads(response["content"][0]["text"])
        self.assertTrue(response["isError"])
        self.assertEqual(value["correction"]["field"], "/evidence_claims")
        self.assertEqual(value["correction"]["rule"], "required_field")
        self.assertFalse((self.directory / run_reports.REPORT_FILE).exists())

    def test_invalid_optional_follow_up_can_be_omitted_without_replaying_actions(self):
        for invalid in (None, "", " "):
            with self.subTest(next_action=invalid):
                response = self.invoke([self.call({**SAMPLE, "next_action": invalid})])[0]["result"]
                self.assertTrue(response["isError"])
                value = json.loads(response["content"][0]["text"])
                self.assertEqual(value["code"], "INVALID_REPORT")
                self.assertFalse(value["recorded"])
                self.assertIn("Omit optional next_action", value["error"])
                self.assertIsNone(run_reports.read_report(self.directory, self.run_id, self.nonce))

        output = self.invoke([self.call(), self.call(request_id=4)])
        recorded = json.loads(output[0]["result"]["content"][0]["text"])
        self.assertTrue(recorded["recorded"])
        self.assertFalse(recorded["independently_verified"])
        self.assertEqual(run_reports.read_report(self.directory, self.run_id, self.nonce), SAMPLE)
        repeated = json.loads(output[1]["result"]["content"][0]["text"])
        self.assertEqual(repeated["code"], "REPORT_EXISTS")

    def test_invalid_schema_and_tools_never_echo_sensitive_inputs(self):
        canary = "credential-test-value-do-not-echo"
        calls = [self.call({**SAMPLE, "password": canary}), self.call({**SAMPLE, "path": str(self.root / "outside")}),
                 self.call(None), self.call(SAMPLE, "write_anywhere"),
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": None}]
        output = self.invoke(calls)
        self.assertTrue(all(item["result"]["isError"] for item in output))
        self.assertNotIn(canary, json.dumps(output))
        self.assertIsNone(run_reports.read_report(self.directory, self.run_id, self.nonce))
        self.assertFalse((self.root / "outside").exists())

    def test_missing_lists_name_only_known_fields_and_can_be_added_without_actions(self):
        canary_key = "credential-in-unexpected-key"
        canary_value = "credential-in-submitted-value"
        incomplete = {key: value for key, value in SAMPLE.items() if key not in {"changes", "blockers"}}
        for arguments in (incomplete, {**incomplete, canary_key: canary_value}):
            response = self.invoke([self.call(arguments)])[0]["result"]
            self.assertTrue(response["isError"])
            value = json.loads(response["content"][0]["text"])
            self.assertEqual(value["code"], "INVALID_REPORT")
            self.assertFalse(value["recorded"])
            self.assertIn("missing required fields: blockers, changes", value["error"])
            self.assertIn("use [] for empty lists", value["error"])
            self.assertNotIn(canary_key, json.dumps(response))
            self.assertNotIn(canary_value, json.dumps(response))
            self.assertIsNone(run_reports.read_report(self.directory, self.run_id, self.nonce))

        response = self.invoke([self.call(SAMPLE)])[0]["result"]
        self.assertFalse(response["isError"])
        self.assertFalse(json.loads(response["content"][0]["text"])["independently_verified"])
        self.assertEqual(run_reports.read_report(self.directory, self.run_id, self.nonce), SAMPLE)

    def test_malformed_duplicate_nonfinite_and_oversized_requests(self):
        for invalid in ('{"id":1,"id":2}\n', '{"id":1,"value":NaN}\n', '{broken\n', 'x' * (128 * 1024 + 1)):
            with self.subTest(length=len(invalid)):
                output = self.invoke(invalid)
                self.assertIn("error", output[0])
        self.assertIsNone(run_reports.read_report(self.directory, self.run_id, self.nonce))

    def test_check_is_read_only_and_needs_no_run_environment(self):
        process = subprocess.run([str(ROOT / "reporting/reporting-mcp"), "--check"], capture_output=True, text=True,
                                 timeout=5, env={**self.environment, "HARNESS_RUN_DIR": ""})
        self.assertEqual(process.returncode, 0, process.stderr)
        value = json.loads(process.stdout)
        self.assertEqual(value["tool_names"], ["report_result"])
        self.assertFalse(value["network_used"])
        self.assertFalse(value["independent_acceptance"])
        self.assertIsNone(run_reports.read_report(self.directory, self.run_id, self.nonce))


if __name__ == "__main__":
    unittest.main()
