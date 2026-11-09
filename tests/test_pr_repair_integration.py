"""Actual trusted syntax command consumes the isolated worker check manifest."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import pr_repair_worker as worker


class PreflightIntegrationTests(unittest.TestCase):
    def test_actual_preflight_accepts_valid_patch_and_blocks_syntax_error(self):
        for code, expected in (("value = 2\n", "completed"), ("value = (\n", "blocked")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary).resolve() / "source"
                source.mkdir()
                (source / "program.py").write_text("value = 1\n")
                job = {"schema_version": 1, "task_id": "a"*32,
                       "repository": "owner/repo", "pull_request": 1,
                       "base_sha": "b"*40, "target_sha": "c"*40,
                       "head_ref": "fix/example", "source_root": str(source),
                       "source_archive_sha256": "d"*64, "failure_context": [],
                       "task": "correct value", "max_rounds": 1,
                       "model": "north", "timeout_seconds": 30,
                       "checks": [{"id": "syntax", "argv": [sys.executable, str(ROOT / "lib/pr_repair_preflight.py")], "timeout_seconds": 20}]}
                receipts = []

                def execute(argv, cwd, env, deadline, directory, name):
                    if "check-" in name:
                        self.assertNotEqual(cwd, source)
                        result = worker.execute(argv, cwd, env, deadline, directory, name)
                        text = base64.b64decode(result["receipts"]["stdout"]["retained_base64"])
                        report = json.loads(text)
                        self.assertFalse(report["functional_acceptance"])
                        self.assertEqual(report["scope"], "changed_files_syntax_only")
                        receipts.append(report)
                        return result
                    output = directory / (name + ".stdout")
                    output.write_text("{}")
                    if name.endswith("implement"):
                        (source / "program.py").write_text(code)
                    if name.endswith("review"):
                        identity = argv[argv.index("--prompt") + 1].split("candidate_sha256 equal to ")[1].split(".")[0]
                        artifact = directory / "review"
                        artifact.mkdir()
                        (artifact / "result.json").write_text(json.dumps({"status": "completed", "claude_result": {"type": "result", "subtype": "success", "is_error": False, "structured_output": {"verdict": "approve", "findings": [], "candidate_sha256": identity}}}))
                        output.write_text(json.dumps({"artifacts": str(artifact)}))
                    return {"argv": argv, "exit_code": 0, "reason": "exited", "receipts": {"stdout": {"path": str(output)}}}

                result = worker.run(job, executor=execute)
                self.assertEqual(result["status"], expected)
                self.assertEqual(len(receipts), 1)
                self.assertEqual(receipts[0]["status"], "syntax_passed" if expected == "completed" else "failed")
                self.assertEqual((source / "program.py").read_text(), code)
                self.assertFalse((source / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
