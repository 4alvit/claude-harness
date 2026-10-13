"""Static REA boundary checks; optional real-package fixtures never call a model."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reverse"))
sys.path.insert(0, str(ROOT / "lib"))
import reverse_mcp as rea
import tool_capabilities
import worker_instructions
import task_recipes


class Fixture:
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        shutil.copytree(ROOT / "tests/fixtures/rea-app", self.work / "app")



class ReverseTests(Fixture, unittest.TestCase):
    def test_capture_is_complete_hashed_and_does_not_modify_source(self):
        original = (self.work / "app/main.cjs").read_bytes()
        capture = rea.capture(self.work, "app", self.root / "snapshot")
        self.assertEqual(len(capture["entries"]), 3)
        self.assertEqual(capture["sha256"], rea.digest(rea.dumps(capture["entries"]).encode()))
        self.assertEqual((self.root / "snapshot/main.cjs").read_bytes(), original)
        self.assertEqual((self.work / "app/main.cjs").read_bytes(), original)

    def test_capture_rejects_escape_symlinks_and_special_files(self):
        (self.work / "link").symlink_to(self.work / "app", target_is_directory=True)
        (self.work / "app/linked.cjs").symlink_to(self.work / "app/main.cjs")
        for source in ("../outside", "/etc", "link", "app"):
            with self.subTest(source=source), self.assertRaises((ValueError, OSError)):
                rea.capture(self.work, source, self.root / ("snapshot-" + str(abs(hash(source)))))
        (self.work / "app/linked.cjs").unlink()
        os.mkfifo(self.work / "app/pipe")
        with self.assertRaises((ValueError, OSError)):
            rea.capture(self.work, "app", self.root / "fifo")

    def test_capture_limits_fail_instead_of_silently_omitting_files(self):
        with mock.patch.object(rea, "MAX_TREE", 8), self.assertRaisesRegex(ValueError, "16 MiB"):
            rea.capture(self.work, "app", self.root / "bytes")
        with mock.patch.object(rea, "MAX_FILES", 1), self.assertRaises(ValueError):
            rea.capture(self.work, "app", self.root / "count")

    def test_pointer_views_are_bounded_and_preserve_unknowns(self):
        data = {"a/b": {"~key": "x" * 4000}, "unknowns": ["unresolved import"], "many": list(range(31))}
        page = rea.project(data, "/many", 10, 5)
        self.assertEqual([item["value"] for item in page["items"]], [10, 11, 12, 13, 14])
        self.assertEqual(page["next_offset"], 15)
        first = rea.project(data, "/a~1b/~0key")
        second = rea.project(data, "/a~1b/~0key", first["next_offset"])
        self.assertEqual(first["text"] + second["text"], "x" * 4000)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(rea.project(data, "/unknowns")["items"][0]["value"], "unresolved import")
        with self.assertRaises(ValueError):
            rea.project(data, "/a~2b")

    def test_changed_results_unknown_ids_and_nonanalysis_inputs_fail(self):
        session = rea.Session(str(self.work), str(self.artifacts), command=[sys.executable])
        path = self.root / "result.json"
        raw = b'{"evidence_id":"example"}'
        path.write_bytes(raw)
        identifier = "1" * 32
        session.records[identifier] = {"path": str(path), "sha256": rea.digest(raw), "kind": "trace"}
        with self.assertRaisesRegex(ValueError, "analysis"):
            session.call("rea_trace", {"result_id": identifier, "kind": "channel", "value": "test"})
        path.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "changed"):
            session.call("rea_read_result", {"result_id": identifier})
        with self.assertRaises(KeyError):
            session.call("rea_read_result", {"result_id": "2" * 32})

    def test_schema_rejects_command_injection_and_unsupported_operations(self):
        session = rea.Session(str(self.work), str(self.artifacts), command=[sys.executable])
        for name, args in (("rea_execute", {}), ("rea_analyze", {"path": "app", "command": "bad"}),
                           ("rea_read_result", {"result_id": "1" * 32, "limit": True}),
                           ("rea_trace", {"result_id": "1" * 32, "kind": "shell", "value": "bad"})):
            with self.subTest(name=name), self.assertRaises(ValueError):
                session.call(name, args)
        self.assertFalse(list(session.directory.iterdir()))

    def test_capture_cannot_include_its_own_artifacts(self):
        session = rea.Session(str(self.work), str(self.work), command=[sys.executable])
        with self.assertRaisesRegex(ValueError, "contains"):
            session.call("rea_analyze", {"path": "."})

    def test_subprocess_environment_excludes_credentials_and_uses_no_shell(self):
        directory = self.root / "process"
        directory.mkdir()
        command = [sys.executable, "-c", "import os,json; print(json.dumps(dict(os.environ)))"]
        with mock.patch.dict(os.environ, {"SECRET_CANARY": "must-not-leak", "REA_ANALYSIS_PROVIDER": "hopper",
                                         "NODE_OPTIONS": "--require /untrusted.js"}):
            rea.execute(command, directory, directory / "result.json", timeout=5)
        env = json.loads((directory / "result.json").read_text())
        self.assertNotIn("SECRET_CANARY", env)
        self.assertNotIn("REA_ANALYSIS_PROVIDER", env)
        self.assertEqual(env["NODE_OPTIONS"], "--max-old-space-size=512")

    def test_subprocess_timeout_cleans_owned_group(self):
        directory = self.root / "timeout"
        directory.mkdir()
        code = "import os,time; open('pid','w').write(str(os.getpid())); time.sleep(30)"
        with self.assertRaises(subprocess.TimeoutExpired):
            rea.execute([sys.executable, "-c", code], directory, directory / "result.json", timeout=.2)
        pid = int((directory / "pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_finished_leader_cannot_leave_a_running_helper(self):
        directory = self.root / "helper"
        directory.mkdir()
        code = ("import subprocess,sys; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']);"
                "open('pid','w').write(str(p.pid))")
        rea.execute([sys.executable, "-c", code], directory, directory / "result.json", timeout=5)
        pid = int((directory / "pid").read_text())
        state = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
        self.assertTrue(not state or state.startswith("Z"), state)

    def test_result_size_is_bounded_by_child_file_limit(self):
        directory = self.root / "oversized"
        directory.mkdir()
        with mock.patch.object(rea, "MAX_RESULT", 4096), self.assertRaises(ValueError):
            rea.execute([sys.executable, "-c", "print('x'*100000)"], directory, directory / "result.json", timeout=5)
        self.assertLessEqual((directory / "result.json").stat().st_size, 4096)

    def test_profile_is_opt_in_and_existing_full_context_stays_unchanged(self):
        runner = runpy.run_path(str(ROOT / "bin/harness"))
        tools = runner["permitted_tools"]("reverse")
        self.assertEqual(len(tools), 4)
        self.assertFalse(set(tools) & set(runner["permitted_tools"]("full")))
        requirements = tool_capabilities.requirements("reverse", tools)
        self.assertEqual(requirements["mcp_servers"], ["rea"])
        self.assertFalse(requirements["desktop_lock"])
        self.assertFalse(requirements["requires_image"])
        self.assertIn("read", tool_capabilities.allowed_modes("reverse", tools))
        _, metadata = worker_instructions.load(ROOT, "reverse", tools)
        self.assertEqual(metadata["sections"], ["reverse"])
        self.assertNotIn("reverse", worker_instructions.required_sections("full", ("Bash",)))
        self.assertLess(len(rea.dumps(rea.TOOLS).encode()), 5000)
        self.assertEqual(task_recipes.get("reverse-javascript")["profile"], "reverse")

    def test_stdio_discovers_without_node_or_target_and_rejects_invalid_input(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "rea_analyze", "arguments": {"path": "app", "shell": "bad"}}},
        ]
        proc = subprocess.run([sys.executable, str(ROOT / "reverse/reverse_mcp.py")],
                              input="".join(json.dumps(m) + "\n" for m in messages),
                              capture_output=True, text=True, timeout=10,
                              env={"PATH": "/nonexistent"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies[1]["result"]["tools"]), 4)
        self.assertTrue(replies[2]["result"]["isError"])


@unittest.skipUnless(os.environ.get("HARNESS_TEST_REA") == "1", "optional installed REA static fixture")
class RealReverseTests(Fixture, unittest.TestCase):
    def test_real_analysis_trace_compare_and_source_integrity(self):
        before = {p.name: p.read_bytes() for p in (self.work / "app").iterdir()}
        session = rea.Session(str(self.work), str(self.artifacts))
        first = session.call("rea_analyze", {"path": "app"})
        self.assertFalse(first["independent_acceptance"])
        self.assertLess(len(rea.dumps(first).encode()), 5000)
        first_json = json.loads(Path(first["path"]).read_text())
        self.assertEqual(first_json["operation"], "analyze_javascript_application")
        trace = session.call("rea_trace", {"result_id": first["result_id"], "kind": "channel", "value": "tariff:estimate"})
        traced = json.loads(Path(trace["path"]).read_text())["normalized_result"]
        self.assertGreater(traced["summary"]["matched_seeds"], 0)
        self.assertTrue(any(n["kind"] == "ipc-channel" for n in traced["graph"]["nodes"]))
        source_page = session.call("rea_read_result", {"result_id": trace["result_id"], "pointer": "/normalized_result/coverage"})
        self.assertTrue(source_page["view"]["items"])
        shutil.copytree(self.work / "app", self.work / "v2")
        updated = self.work / "v2/tariff.cjs"
        updated.write_text(updated.read_text().replace("0.2256", "0.2371"))
        second = session.call("rea_analyze", {"path": "v2"})
        comparison = session.call("rea_compare", {"left_id": first["result_id"], "right_id": second["result_id"]})
        compared = json.loads(Path(comparison["path"]).read_text())["normalized_result"]
        self.assertNotEqual(first["capture_sha256"], second["capture_sha256"])
        self.assertTrue(any(item["status"] == "changed" for item in compared["items"]))
        self.assertEqual({p.name: p.read_bytes() for p in (self.work / "app").iterdir()}, before)
