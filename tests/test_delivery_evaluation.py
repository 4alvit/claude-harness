"""Evaluation receipts include failed/incomplete runs without grading by a model."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parents[1] / "evals/delivery/evaluate.py"
spec = importlib.util.spec_from_file_location("harness_delivery_evaluation", MODULE_PATH)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


class DeliveryEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "bin").mkdir()
        self.patch = mock.patch.object(evaluation, "ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_frozen_corpus_rejects_bad_answers_without_model_calls(self):
        value = evaluation.offline_check()
        self.assertEqual(value["cases"], 12)
        self.assertEqual(value["model_attempts"], 0)

    def test_missing_report_attempt_keeps_intent_logs_and_fails(self):
        script = '''import argparse,json,pathlib
p=argparse.ArgumentParser();p.add_argument('run')
for flag in ['profile','only-tools','model','workdir','task-file','timeout','max-turns','run-id']:p.add_argument('--'+flag)
a=p.parse_args();root=pathlib.Path(__file__).resolve().parents[1]
r=root/'.runs'/a.run_id;r.mkdir(parents=True)
(r/'result.json').write_text(json.dumps({'status':'completed','worker_report':None}))
'''
        (self.root / "bin/harness").write_text(script)
        result = evaluation.run_case("billing-day", "north", timeout=1)
        self.assertFalse(result["passed"])
        self.assertFalse(result["report_present"])
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["evaluator_version"], 2)
        self.assertEqual(result["prompt_version"], 2)
        self.assertEqual(result["evaluator_sha256"], evaluation.EVALUATOR_SHA256)
        self.assertEqual(result["prompt_template_sha256"], evaluation.facts.REPORT_PROMPT_SHA256)
        directory = Path(result["evidence_directory"])
        self.assertTrue((directory / "intent.json").exists())
        self.assertEqual(json.loads((directory / "result.json").read_text())["attempt_id"], result["attempt_id"])
        self.assertNotIn('"value":"17"', (directory / "task.md").read_text())
        self.assertIn("STRING containing serialized JSON", (directory / "task.md").read_text())
        self.assertIn("value MUST equal quote character for character", (directory / "task.md").read_text())
        self.assertIn("shortest complete sentence", (directory / "task.md").read_text())
        self.assertEqual(result["prompt_sha256"], evaluation.hashlib.sha256((directory / "task.md").read_bytes()).hexdigest())
        self.assertEqual(sorted(p.name for p in (directory / "workspace").iterdir()), ["billing.txt"])

    def test_launch_failure_is_retained_and_unknown_case_launches_nothing(self):
        result = evaluation.run_case("billing-day", "north", timeout=1)
        self.assertFalse(result["passed"])
        self.assertTrue((Path(result["evidence_directory"]) / "result.json").exists())
        with mock.patch.object(evaluation.subprocess, "Popen") as process:
            with self.assertRaises(ValueError): evaluation.run_case("foreign-task", "north")
            process.assert_not_called()
