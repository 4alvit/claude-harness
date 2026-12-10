"""Offline source-binding, scope, coverage and budget tests with synthetic input."""
import copy
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import graph_context as module


class GraphContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.source = self.directory / "source"
        self.source.mkdir()
        self.graph_path = self.directory / "graph.json"
        self.manifest_path = self.directory / "manifest.json"
        self.revision = "a" * 40
        self.code = "def caller():\n    return callee()\n\ndef callee():\n    return 'héllo'\n"
        (self.source / "main.py").write_text(self.code)
        self.graph = {"graph": {"schema_version": 1, "graphify_version": "0.9.95"},
                      "directed": False, "nodes": [
                          {"id": "caller", "_origin": "ast", "source_file": "main.py", "source_location": "L1"},
                          {"id": "callee", "_origin": "ast", "source_file": "main.py", "source_location": "L4"}],
                      "links": [{"source": "caller", "target": "callee", "relation": "calls",
                                 "_origin": "ast", "confidence": "EXTRACTED", "source_file": "main.py",
                                 "source_location": "L2"}]}
        self.seal()

    def seal(self, files=None):
        self.graph_path.write_bytes(module.encoded(self.graph))
        self.manifest = {"schema_version": 1, "repository": "example/public-project", "revision": self.revision,
                         "tool": {"name": "graphifyy", "version": "0.9.95", "dependency_lock_sha256": "b" * 64},
                         "graph_sha256": module.digest(self.graph_path.read_bytes()), "extraction_exit_code": 0,
                         "files": files or [{"path": "main.py", "sha256": module.digest(self.code.encode())}]}
        self.manifest["source_fingerprint"] = module.source_fingerprint(self.manifest["files"])
        self.save_manifest()

    def save_manifest(self):
        self.manifest_path.write_bytes(module.encoded(self.manifest))

    def context(self, **kwargs):
        return module.build_context(root=self.source, graph_path=self.graph_path, manifest_path=self.manifest_path,
                                    expected_revision=kwargs.pop("expected_revision", self.revision),
                                    paths=kwargs.pop("paths", ["main.py"]), **kwargs)

    def assert_error(self, code, **kwargs):
        with self.assertRaises(module.GraphContextError) as caught:
            self.context(**kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_archive_has_exact_source_and_retains_recorded_direction(self):
        result = self.context()
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["revision_check"], "producer_assertion_only")
        self.assertIn("not_authenticated", result["revision_provenance"])
        relation = result["relations"][0]
        self.assertEqual(relation["source"]["text"], "def caller():\n")
        self.assertEqual(relation["target"]["line_start"], 4)
        self.assertEqual(relation["reference"]["text"], "    return callee()\n")
        self.assertEqual(relation["claim_status"], "unverified_graph_hint")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result, self.context())

    def test_sha_and_source_fingerprint_are_independently_required(self):
        self.assert_error("INVALID_OR_STALE_MANIFEST", expected_revision="c" * 40)
        self.manifest["source_fingerprint"] = "c" * 64
        self.save_manifest()
        self.assert_error("SOURCE_FINGERPRINT_MISMATCH")

    def test_locations_count_lf_not_unicode_or_form_feed_separators(self):
        self.code = "def caller():\r\n    marker = 'a\u2028b\fc\u0085d'\r\n    return callee()\r\ndef callee():\r\n    return 1\r\n"
        (self.source / "main.py").write_bytes(self.code.encode())
        self.graph["links"][0]["source_location"] = "L3"
        self.seal()
        relation = self.context()["relations"][0]
        self.assertEqual(relation["target"]["text"], "def callee():\r\n")
        self.assertEqual(relation["reference"]["text"], "    return callee()\r\n")

    def test_changed_source_and_graph_are_rejected(self):
        (self.source / "main.py").write_text(self.code + "# changed\n")
        self.assert_error("SOURCE_CHANGED")
        (self.source / "main.py").write_text(self.code)
        self.graph_path.write_bytes(self.graph_path.read_bytes() + b" ")
        self.assert_error("GRAPH_DIGEST_MISMATCH")

    def test_second_source_check_detects_change_during_render(self):
        real = module.relation_context
        def change(*args):
            value = real(*args)
            (self.source / "main.py").write_text("changed after capture\n")
            return value
        with mock.patch.object(module, "relation_context", side_effect=change):
            self.assert_error("SOURCE_CHANGED")

    def test_global_files_are_not_read_and_archive_runs_no_subprocess(self):
        (self.source / "unrelated.py").write_text("not in scope")
        real = module.read_relative
        with mock.patch.object(module, "read_relative", wraps=real) as reader, mock.patch.object(module.subprocess, "run") as run:
            self.context()
        read_paths = [call.args[1] for call in reader.call_args_list]
        self.assertNotIn("unrelated.py", read_paths)
        self.assertEqual(read_paths.count("main.py"), 2)
        run.assert_not_called()

    def test_source_and_root_symlinks_are_rejected(self):
        original = self.source / "main.py"
        outside = self.directory / "outside.py"
        original.rename(outside)
        original.symlink_to(outside)
        self.assert_error("UNSAFE_OR_OVERSIZED_FILE")
        original.unlink()
        outside.rename(original)
        alias = self.directory / "alias"
        alias.symlink_to(self.source, target_is_directory=True)
        self.source = alias
        self.assert_error("UNSAFE_DIRECTORY")

    def test_nested_directory_symlink_is_not_followed(self):
        inner = self.directory / "inner"
        inner.mkdir()
        (inner / "main.py").write_text(self.code)
        (self.source / "nested").symlink_to(inner, target_is_directory=True)
        self.seal(files=[{"path": "nested/main.py", "sha256": module.digest(self.code.encode())}])
        self.assert_error("UNSAFE_DIRECTORY", paths=["nested/main.py"])

    def test_changed_directory_identity_keeps_error_code_and_closes_descriptor(self):
        other = self.directory / "other"
        other.mkdir()
        descriptor = os.open(other, os.O_RDONLY | os.O_DIRECTORY)
        with mock.patch.object(module.os, "open", return_value=descriptor):
            with self.assertRaises(module.GraphContextError) as caught:
                module.directory(self.source)
        self.assertEqual(caught.exception.code, "SOURCE_CHANGED")
        with self.assertRaises(OSError) as closed:
            os.fstat(descriptor)
        self.assertEqual(closed.exception.errno, errno.EBADF)

    def test_nonfollowing_stat_must_be_supported_before_directory_open(self):
        for exception in (NotImplementedError, TypeError):
            with self.subTest(exception=exception):
                with mock.patch.object(module.os, "stat", side_effect=exception):
                    with mock.patch.object(module.os, "open") as opened:
                        with self.assertRaises(OSError) as caught:
                            module.directory(self.source)
                self.assertEqual(caught.exception.errno, errno.ENOTSUP)
                opened.assert_not_called()

    def test_graph_and_manifest_symlinks_are_not_followed(self):
        for attribute in ["graph_path", "manifest_path"]:
            with self.subTest(attribute=attribute):
                original = getattr(self, attribute)
                alias = self.directory / (attribute + "-alias")
                alias.symlink_to(original)
                setattr(self, attribute, alias)
                self.assert_error("UNSAFE_OR_OVERSIZED_FILE")
                setattr(self, attribute, original)

    def test_traversal_absolute_and_windows_paths_rejected(self):
        for path in ["../secret.py", "/secret.py", "nested/../main.py", "C:\\secret.py", "./main.py", "a//b.py", ".git/config"]:
            with self.subTest(path=path):
                self.assert_error("INVALID_SOURCE_PATH", paths=[path])
        self.graph["nodes"][0]["source_file"] = "../secret.py"
        self.seal()
        self.assert_error("INVALID_SOURCE_PATH")

    def test_manifest_limits_prevent_implicit_scope(self):
        self.assert_error("REQUEST_OUTSIDE_MANIFEST", paths=["unrelated.py"])
        self.assert_error("EXPLICIT_PATHS_REQUIRED", paths=[])
        self.manifest["files"] = self.manifest["files"] * 513
        self.save_manifest()
        self.assert_error("SOURCE_COUNT_LIMIT")

    def test_missing_or_invented_lines_are_unavailable(self):
        for location, code in [(None, "MISSING_OR_INVALID_LINE"), ("L999", "LINE_OUT_OF_RANGE"),
                               ("L0", "MISSING_OR_INVALID_LINE"), ("L3", "EMPTY_OR_OVERSIZED_EXCERPT"),
                               ("L4-L1", "LINE_OUT_OF_RANGE")]:
            with self.subTest(location=location):
                self.graph["nodes"][1]["source_location"] = location
                self.seal()
                result = self.context()
                self.assertEqual(result["status"], "unavailable")
                self.assertEqual(result["omitted"], {code: 1})

    def test_bad_line_types_fail_closed(self):
        self.graph["nodes"][1]["source_location"] = [4]
        self.seal()
        self.assert_error("INVALID_GRAPH_RECORD")

    def test_yaml_jinja_and_no_result_never_claim_coverage(self):
        for path in ["ci.yml", "service.py.j2"]:
            with self.subTest(path=path):
                (self.source / path).write_text(self.code)
                self.seal(files=[{"path": path, "sha256": module.digest(self.code.encode())}])
                result = self.context(paths=[path])
                self.assertEqual(result["status"], "unavailable")
                self.assertEqual(result["coverage"]["unsupported_requested_paths"], [path])
                self.assertFalse(result["coverage"]["complete"])

    def test_cross_file_python_and_inferred_edges_omitted(self):
        (self.source / "other.py").write_text(self.code)
        self.graph["nodes"][1]["source_file"] = "other.py"
        self.seal(files=[{"path": name, "sha256": module.digest(self.code.encode())} for name in ["main.py", "other.py"]])
        self.assertEqual(self.context()["omitted"], {"UNSUPPORTED_RELATION": 1})
        self.graph["nodes"][1]["source_file"] = "main.py"
        self.graph["links"][0]["confidence"] = "INFERRED"
        self.seal()
        self.assertEqual(self.context()["omitted"], {"UNSUPPORTED_RELATION_ORIGIN": 1})

    def test_valid_terraform_references_and_missing_module_line(self):
        source = 'resource "example" "main" {\n  name = var.name\n}\nvariable "name" {}\n'
        (self.source / "main.tf").write_text(source)
        for node in self.graph["nodes"]:
            node["source_file"] = "main.tf"
        self.graph["links"][0].update(source_file="main.tf", relation="references")
        self.seal(files=[{"path": "main.tf", "sha256": module.digest(source.encode())}])
        self.assertEqual(self.context(paths=["main.tf"])["status"], "available")
        self.graph["links"][0]["relation"] = "module_source"
        self.graph["nodes"][1].update(type="module", source_location=None)
        self.seal(files=self.manifest["files"])
        self.assertEqual(self.context(paths=["main.tf"])["omitted"], {"MISSING_OR_INVALID_LINE": 1})

    def test_graph_and_source_byte_limits(self):
        with mock.patch.object(module, "MAX_GRAPH", 10):
            self.assert_error("UNSAFE_OR_OVERSIZED_FILE")
        with mock.patch.object(module, "MAX_FILE", 10):
            self.assert_error("UNSAFE_OR_OVERSIZED_FILE")
        with mock.patch.object(module, "MAX_TOTAL", 10):
            self.assert_error("SOURCE_BYTE_LIMIT")

    def test_graph_count_duplicate_nodes_and_schema_checked(self):
        with mock.patch.object(module, "MAX_NODES", 1):
            self.assert_error("GRAPH_COUNT_LIMIT")
        self.graph["nodes"].append(copy.deepcopy(self.graph["nodes"][0]))
        self.seal()
        self.assert_error("DUPLICATE_GRAPH_NODE")
        self.graph["graph"]["graphify_version"] = "9.9.9"
        self.seal()
        self.assert_error("UNSUPPORTED_GRAPH_SCHEMA")

    def test_duplicate_json_keys_rejected(self):
        self.graph_path.write_text('{"nodes": [], "nodes": []}')
        self.assert_error("DUPLICATE_JSON_KEY")

    def test_complete_utf8_output_has_explicit_truncation(self):
        self.graph["links"] *= 30
        self.seal()
        result = self.context(max_output=4096, max_relations=32)
        self.assertLessEqual(len(module.encoded(result)) + 1, 4096)
        self.assertTrue(result["truncated"])
        self.assertGreater(result["omitted"]["OUTPUT_LIMIT"], 0)
        self.assertEqual(json.loads(module.encoded(result)), result)

    def test_git_head_additional_check_does_not_run_repo_hooks(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.source), *args], env=env, stderr=subprocess.DEVNULL)
        git("init", "-q")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
            "commit", "--allow-empty", "-qm", "fixture")
        self.revision = git("rev-parse", "HEAD").decode().strip()
        self.seal()
        hook = self.directory / "monitor"
        marker = self.directory / "executed"
        hook.write_text("#!/bin/sh\ntouch '" + str(marker) + "'\n")
        hook.chmod(0o700)
        git("config", "core.fsmonitor", str(hook))
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.directory / "wrong-repo")}):
            self.assertEqual(self.context()["revision_check"], "head_matches_producer_assertion")
        self.assertFalse(marker.exists())
        self.revision = "b" * 40
        self.seal()
        self.assert_error("GIT_REVISION_MISMATCH")

    def test_cli_reports_unavailable_without_leaking_inputs(self):
        command = [sys.executable, str(ROOT / "bin/graph-context"), "--root", str(self.source),
                   "--graph", str(self.graph_path), "--manifest", str(self.manifest_path),
                   "--revision", self.revision, "--path", "main.py"]
        result = subprocess.run(command, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "available")
        self.graph_path.write_text("private synthetic marker, invalid JSON")
        result = subprocess.run(command, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"private synthetic", result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["error"], "INVALID_JSON")

    def test_hard_output_cap_includes_serialization_and_newline(self):
        self.assert_error("INVALID_OUTPUT_LIMIT", max_output=30001)
        self.code = self.code.replace("def caller():", "def caller():  # " + "é" * 800)
        (self.source / "main.py").write_text(self.code)
        self.graph["links"] *= 32
        self.seal()
        result = self.context(max_relations=32)
        self.assertLessEqual(len(module.encoded(result)) + 1, 30000)
        self.assertTrue(result["truncated"])


if __name__ == "__main__":
    unittest.main()
