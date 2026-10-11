"""Transport-neutral contract validation, discovery bounds and adapter parity."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from operation_contracts import Operation, Registry, dumps, parse_json, validate
from coordinator_operations import build_registry, schema, string
import coordinator_mcp


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.input = schema({"text": string(20)}, ("text",))
        self.output = schema({"length": {"type": "integer", "minimum": 0, "maximum": 20}}, ("length",))
        def handler(text):
            self.calls.append(text)
            return {"length": len(text)}
        self.operation = Operation("example.inspect", "Inspect bounded text.", self.input, self.output, handler, read_only=True)
        self.registry = Registry((self.operation,))

    def test_input_output_discovery_and_schema_copies(self):
        self.assertEqual(self.registry.execute("example.inspect", {"text": "hello"}), {"length": 5})
        description = self.registry.describe("example.inspect")
        description["input_schema"]["properties"]["text"]["maxLength"] = 9999
        self.input["properties"]["text"]["maxLength"] = 9999
        for args in ({"text": "x" * 21}, {"text": "ok", "extra": 1}, {}, {"text": 1}, []):
            with self.assertRaises(ValueError): self.registry.execute("example.inspect", args)
        self.assertEqual(self.calls, ["hello"])
        self.assertNotIn("input_schema", self.registry.list()["operations"][0])
        self.assertEqual(self.registry.list(query="absent")["operations"], [])

    def test_rejected_output_never_reexecutes_handler(self):
        handler = mock.Mock(return_value={"length": 2, "unexpected": True})
        registry = Registry([Operation("example.bad", "Bad output.", self.input, self.output, handler)])
        with self.assertRaisesRegex(ValueError, "output schema"):
            registry.execute("example.bad", {"text": "ok"})
        handler.assert_called_once_with(text="ok")

    def test_pagination_and_unknown_names_are_bounded(self):
        registry = Registry([Operation(f"example.op{i:02d}", "Small operation.", schema({}), schema({}), None)
                             for i in range(12)])
        first = registry.list(limit=10)
        self.assertEqual(first["next_offset"], 10)
        second = registry.list(offset=10)
        self.assertEqual(len(second["operations"]), 2)
        self.assertIsNone(second["next_offset"])
        for kwargs in ({"limit": 11}, {"limit": True}, {"offset": -1}, {"query": "x" * 257}):
            with self.assertRaises(ValueError): registry.list(**kwargs)
        with self.assertRaises(ValueError): registry.describe("example.missing")
        with self.assertRaises(ValueError): registry.execute("example.op00", {})

    def test_strict_json_types_nonfinite_duplicates_and_depth(self):
        for raw in ('{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}'):
            with self.assertRaises(ValueError): parse_json(raw)
        for value in (True, math.nan, math.inf):
            with self.assertRaises(ValueError): validate(value, {"type": "number", "minimum": 0})
        with self.assertRaises(ValueError): validate({"x": math.nan}, {"type": "object"})
        with self.assertRaises(ValueError): validate({1: "bad"}, {"type": "object"})
        deep = 1
        for _ in range(66): deep = [deep]
        with self.assertRaises(ValueError): validate(deep, {})

    def test_schema_alternatives_tuples_objects_and_unique_arrays(self):
        definition = {"anyOf": ({"type": "null"}, {"type": "string", "enum": ("yes", "no")})}
        Registry([Operation("example.enum", "Tuple declaration.", schema({}), definition, lambda: None)])
        validate(None, definition)
        validate("yes", definition)
        with self.assertRaises(ValueError): validate("other", definition)
        with self.assertRaises(ValueError): validate(1, {"oneOf": [{"type": "integer"}, {"type": "number"}]})
        with self.assertRaises(ValueError): validate([{"n": 1}, {"n": 1}], {"type": "array", "uniqueItems": True})
        validate({"extra": "ok"}, {"type": "object", "additionalProperties": {"type": "string"}})
        with self.assertRaises(ValueError): validate({"extra": 1}, {"type": "object", "additionalProperties": {"type": "string"}})

    def test_unsupported_schema_keywords_and_oversized_results_fail(self):
        with self.assertRaises(ValueError):
            Registry([Operation("example.ref", "Unsupported schema.", {"$ref": "remote"}, schema({}), None)])
        registry = Registry([Operation("example.large", "Oversized output.", schema({}), {"type": "string"}, lambda: "x" * 65536)])
        with self.assertRaises(ValueError): registry.execute("example.large", {})
        with self.assertRaises(ValueError): Registry([self.operation, self.operation])
        self.assertEqual(dumps({"z": 1, "a": 2}), '{"a":2,"z":1}')

    def test_explicit_larger_transport_budget_keeps_default_small(self):
        operation = Operation("example.artifact", "Explicit artifact transport.", schema({}),
                              {"type": "string", "maxLength": 3 * 1024 * 1024}, lambda: "x" * 200000)
        self.assertEqual(len(Registry([operation], max_response_bytes=3 * 1024 * 1024).execute("example.artifact", {})), 200000)
        with self.assertRaises(ValueError): Registry([operation]).execute("example.artifact", {})
        with self.assertRaises(ValueError): Registry([operation], max_response_bytes=4 * 1024 * 1024 + 1)

    def test_python_tuple_output_normalizes_to_wire_json_array(self):
        registry = Registry([Operation("example.tuple", "Existing Python result.", schema({}),
                            {"type": "array", "items": {"type": "integer"}}, lambda: (1, 2))])
        self.assertEqual(registry.execute("example.tuple", {}), [1, 2])

    def test_nul_output_evidence_is_preserved_but_input_is_rejected(self):
        nested = schema({"rows": {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}, ("rows",))
        evidence = {"rows": ["before\x00after", None]}
        handler = mock.Mock(return_value=evidence)
        registry = Registry([Operation("example.raw", "Preserve raw evidence.", nested, nested, handler)])
        self.assertEqual(registry.execute("example.raw", {"rows": ["valid"]}), evidence)
        with self.assertRaises(ValueError): registry.execute("example.raw", evidence)
        handler.assert_called_once_with(rows=["valid"])


class CoordinatorOperationTests(unittest.TestCase):
    def test_mcp_discovery_is_same_static_registry_without_store_calls(self):
        store = mock.Mock()
        server = coordinator_mcp.Server(store)
        page = server.dispatch("harness_capabilities", {"topic": "operations", "query": "submit"})
        self.assertEqual(page, build_registry().list(query="submit"))
        detail = server.dispatch("harness_capabilities", {"topic": "operations", "name": "coordinator.submit"})
        self.assertEqual(detail, build_registry().describe("coordinator.submit"))
        self.assertEqual(store.mock_calls, [])
        self.assertEqual(len(coordinator_mcp.TOOLS), 5)
        self.assertLess(len(json.dumps(coordinator_mcp.TOOLS).encode()), 6000)
        with self.assertRaises(ValueError): server.dispatch("coordinator.submit", {})

    def test_evidence_contract_has_same_strict_schema_on_mcp_and_host_cli(self):
        from evidence_task_contracts import CONTRACT_SCHEMA
        definition = build_registry().describe("coordinator.submit")["input_schema"]
        mcp_definition = next(tool["inputSchema"] for tool in coordinator_mcp.TOOLS
                              if tool["name"] == "harness_submit")
        self.assertEqual(definition["properties"]["evidence_contract"], CONTRACT_SCHEMA)
        self.assertEqual(definition, mcp_definition)
        base = {"idempotency_key": "task-contract", "task": "Inspect the error", "workdir": "/fixture",
                "acceptance_criteria": "Return the requested facts"}
        contract = {"version": 1, "requirements": [{"id": "line", "kind": "complete_line", "contains": "ERROR",
                    "source_path": "/fixture/gateway.log", "source_sha256": "a" * 64}]}
        validate(dict(base, evidence_contract=contract), definition)
        validate(base, definition)
        for invalid in ({}, {"version": 1, "requirements": []},
                        {"version": 1, "requirements": [dict(contract["requirements"][0], approved=True)]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate(dict(base, evidence_contract=invalid), definition)

    def test_stale_runtime_refuses_mutation_before_store_dispatch(self):
        store = mock.Mock()
        store.assert_runtime_current = mock.Mock(side_effect=ValueError("Runtime stale"))
        registry = build_registry(store)
        with self.assertRaisesRegex(ValueError, "Runtime stale"):
            registry.execute("coordinator.cancel", {"job_id": "job-" + "a" * 32})
        store.cancel.assert_not_called()
        store.assert_runtime_current.assert_called_once_with()

    def test_cli_discovery_does_not_create_pool_and_worker_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            pool = Path(temporary) / "absent"
            command = [sys.executable, str(ROOT / "bin/coordinator-operations"), "--state-dir", str(pool)]
            result = subprocess.run([*command, "describe", "coordinator.submit"], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), build_registry().describe("coordinator.submit"))
            self.assertFalse(pool.exists())
            blocked = subprocess.run([*command, "list"], env=dict(os.environ, HARNESS_RUN_DIR="/run"),
                                     capture_output=True, text=True, timeout=10)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("Delegated workers", blocked.stderr)

    def test_real_store_adapter_and_cli_share_result_and_preserve_policy(self):
        from coordinator_jobs import Store
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            store = Store(directory / "pool", harness_root=ROOT, allowed_roots=[directory])
            args = {"idempotency_key": "operation-test", "task": "Read the fixture.", "workdir": str(directory),
                    "acceptance_criteria": "Cite the fixture.", "only_tools": ["Read"]}
            registry = build_registry(store)
            with mock.patch.object(store, "_dispatch_queued") as dispatch:
                job = registry.execute("coordinator.submit", args)
                dispatch.assert_called_once_with()
            expected = registry.execute("coordinator.result", {"job_id": job["job_id"]})
            self.assertEqual(coordinator_mcp.Server(store).dispatch("harness_result", {"job_id": job["job_id"]}), expected)
            input_file = directory / "input.json"
            input_file.write_text(json.dumps({"job_id": job["job_id"]}))
            with store._db() as db:
                original_policy = db.execute("SELECT value FROM configuration WHERE id=1").fetchone()[0]
            actual = subprocess.run([sys.executable, str(ROOT / "bin/coordinator-operations"), "--state-dir", str(store.state_dir),
                                     "execute", "coordinator.result", "--input-file", str(input_file)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(actual.returncode, 0, actual.stdout + actual.stderr)
            self.assertEqual(json.loads(actual.stdout), expected)
            with store._db() as db:
                self.assertEqual(db.execute("SELECT value FROM configuration WHERE id=1").fetchone()[0], original_policy)
            self.assertFalse((store._directory(job["job_id"]) / "worker.log").exists())

    def test_cli_invalid_json_never_creates_pool(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "input.json"
            for raw in ('{"job_id":"a","job_id":"b"}', '{"job_id":"a","force":true}', '[]'):
                source.write_text(raw)
                result = subprocess.run([sys.executable, str(ROOT / "bin/coordinator-operations"), "--state-dir", str(directory / "absent"),
                    "execute", "coordinator.result", "--input-file", str(source)], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertFalse((directory / "absent").exists())

    def test_cli_runtime_diagnosis_never_enrolls_missing_pool(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "input.json"
            source.write_text('{"topic":"runtime"}')
            result = subprocess.run([sys.executable, str(ROOT / "bin/coordinator-operations"), "--state-dir", str(directory / "absent"),
                "execute", "coordinator.capabilities", "--input-file", str(source)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            value = json.loads(result.stdout)["runtime"]
            self.assertTrue(value["source_matches_loaded"])
            self.assertIsNone(value["pool_compatibility_version"])
            self.assertFalse((directory / "absent").exists())
