"""Recovery freezes evidence, never changes original runs or repeats dispatch."""
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import report_recovery as recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.run_id = "20261009T120000Z-12345678"
        self.source = self.root / ".runs" / self.run_id
        self.source.mkdir(parents=True, mode=0o700)
        self.status = {"run_id": self.run_id, "mode": "run", "status": "completed", "process_exit_code": 0, "finished_at": "now"}
        (self.source / "status.json").write_text(json.dumps(self.status))
        (self.source / "result.json").write_text(json.dumps({"status": "completed", "worker_report": None}))
        (self.source / "stdout.jsonl").write_text("Billing starts on day 17.")
        self.contract = {"version": 1, "claims": [{"id": "billing-day", "source": "plan", "kind": "number",
                           "quote": "Billing starts on day 17.", "value": "17"}]}
        self.manifest = {"sources": [{"id": "plan", "path": "stdout.jsonl", "start_byte": 0, "max_bytes": 100}],
                         "contract": self.contract,
                         "questions": {"billing-day": "What day does billing start? Quote the shortest complete supporting sentence."}}
        self.report = {"outcome": "succeeded", "summary": json.dumps({"facts": [{"id": "billing-day", "source": "plan",
                       "quote": "Billing starts on day 17.", "value": "17"}]}), "evidence": ["Frozen source"], "changes": [], "blockers": []}

    def prepare(self):
        return recovery.prepare(self.root, self.run_id, self.manifest)["recovery_id"]

    def test_recovered_receipt_keeps_original_bytes_and_unaccepted_state(self):
        original = {p.name: p.read_bytes() for p in self.source.iterdir()}
        identifier = self.prepare()
        result = recovery.record(self.root, identifier, self.report)
        self.assertTrue(result["delivery_contract_passed"])
        self.assertFalse(result["independently_accepted"])
        self.assertEqual(original, {p.name: p.read_bytes() for p in self.source.iterdir()})
        with self.assertRaises(FileExistsError): recovery.record(self.root, identifier, self.report)

    def test_prepared_prompt_is_pinned_when_runtime_prompt_builder_changes(self):
        identifier = self.prepare()
        directory, snapshot = recovery.load(self.root, identifier)
        self.assertEqual(snapshot["schema_version"], 3)
        self.assertEqual(snapshot["prompt_version"], 2)
        expected = (directory / "task.md").read_text()
        self.assertIn(self.manifest["questions"]["billing-day"], expected)
        self.assertNotIn('"quote":', expected.split("Frozen source excerpts:")[0])
        self.assertNotIn('"value":', expected.split("Frozen source excerpts:")[0])
        with mock.patch.object(recovery.facts, "report_instructions", return_value="SUBSTITUTED PROMPT"):
            self.assertEqual(recovery._recovery_task(recovery.load(self.root, identifier)[1]), expected)
        self.assertEqual(snapshot["prompt_sha256"], recovery._hash(expected.encode()))

    def test_questions_required_complete_and_bounded(self):
        for questions in (None, {}, {"other": "What day?"}, {"billing-day": " "},
                          {"billing-day": 17}, {"billing-day": "\u00e9" * 1025},
                          {"billing-day": "What day?", "extra": "What time?"}):
            with self.subTest(questions=questions):
                self.manifest["questions"] = questions
                with self.assertRaisesRegex(ValueError, "questions"):
                    self.prepare()
        del self.manifest["questions"]
        with self.assertRaisesRegex(ValueError, "questions"):
            self.prepare()
        self.manifest["contract"]["claims"] = [dict(self.contract["claims"][0], id=f"c{i}") for i in range(5)]
        self.manifest["questions"] = {f"c{i}": "Q" * 1700 for i in range(5)}
        with self.assertRaisesRegex(ValueError, "8 KiB"):
            self.prepare()

    def test_opaque_claims_with_distinct_questions_have_distinct_prompts(self):
        (self.source / "stdout.jsonl").write_text("Billing starts on day 17. Retry interval is 30 seconds.")
        self.contract["claims"][0]["id"] = "c1"
        self.manifest["questions"] = {"c1": "What day does billing start? Quote the shortest complete supporting sentence."}
        first_id = self.prepare()
        _, first = recovery.load(self.root, first_id)
        self.contract["claims"][0].update(quote="Retry interval is 30 seconds.", value="30")
        self.manifest["questions"] = {"c1": "What is the retry interval in seconds? Quote the shortest complete supporting sentence."}
        second_id = self.prepare()
        _, second = recovery.load(self.root, second_id)
        self.assertEqual(first["prompt_instructions"], second["prompt_instructions"])
        self.assertNotEqual(first["prompt_sha256"], second["prompt_sha256"])
        self.assertNotEqual(first["questions_sha256"], second["questions_sha256"])
        self.assertNotEqual(first_id, second_id)
        self.assertIn("What day does billing start?", recovery._recovery_task(first))
        self.assertIn("What is the retry interval in seconds?", recovery._recovery_task(second))

    def test_question_mutation_fails_even_if_new_question_digest_is_supplied(self):
        _, snapshot = recovery.load(self.root, self.prepare())
        snapshot["questions"]["billing-day"] = "What time does billing start?"
        with self.assertRaisesRegex(ValueError, "question evidence"):
            recovery._recovery_task(snapshot)
        snapshot["questions_sha256"] = recovery._hash(recovery.facts.canonical(snapshot["questions"]).encode())
        with self.assertRaisesRegex(ValueError, "prompt evidence"):
            recovery._recovery_task(snapshot)

    def test_schema_two_snapshot_load_and_render_remain_byte_identical(self):
        _, snapshot = recovery.load(self.root, self.prepare())
        snapshot["schema_version"] = 2
        del snapshot["questions"]
        del snapshot["questions_sha256"]
        expected = (snapshot["prompt_prefix"] + snapshot["prompt_instructions"]
                    + "\nFrozen source excerpts:\n" + recovery.facts.canonical(snapshot["sources"]))
        snapshot["prompt_sha256"] = recovery._hash(expected.encode())
        raw = recovery.facts.canonical(snapshot).encode()
        identifier = "recovery-" + recovery._hash(raw)
        directory = self.root / ".state" / "report-recovery" / identifier
        directory.mkdir()
        (directory / "snapshot.json").write_bytes(raw)
        (directory / "task.md").write_text(expected)
        with mock.patch.object(recovery.facts, "report_instructions", return_value="NEW INSTRUCTIONS"):
            _, loaded = recovery.load(self.root, identifier)
            self.assertEqual(recovery._recovery_task(loaded).encode(), expected.encode())
        self.assertEqual((directory / "snapshot.json").read_bytes(), raw)

    def test_failed_original_cannot_become_successful_through_recovery(self):
        self.status.update(status="failed", process_exit_code=1)
        (self.source / "status.json").write_text(json.dumps(self.status))
        (self.source / "result.json").write_text('{"status":"failed"}')
        result = recovery.record(self.root, self.prepare(), self.report)
        self.assertTrue(result["fact_validation"]["contract_passed"])
        self.assertFalse(result["delivery_contract_passed"])

    def test_mutated_source_or_snapshot_fails(self):
        identifier = self.prepare()
        (self.source / "stdout.jsonl").write_text("Billing starts on day 18.")
        with self.assertRaises(ValueError): recovery.record(self.root, identifier, self.report)
        (self.source / "stdout.jsonl").write_text("Billing starts on day 17.")
        snapshot = self.root / ".state" / "report-recovery" / identifier / "snapshot.json"
        snapshot.write_text(snapshot.read_text().replace('"17"', '"18"'))
        with self.assertRaises(ValueError): recovery.load(self.root, identifier)

    def test_live_lock_unsafe_path_and_symlink_sources_fail(self):
        with (self.source / "control.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(ValueError): self.prepare()
        self.manifest["sources"][0]["path"] = "../outside"
        with self.assertRaises(ValueError): self.prepare()
        self.manifest["sources"][0]["path"] = "link"
        (self.source / "link").symlink_to(self.source / "stdout.jsonl")
        with self.assertRaises(OSError): self.prepare()

    def test_existing_dispatch_is_never_launched_again(self):
        identifier = self.prepare()
        directory, _ = recovery.load(self.root, identifier)
        (directory / "dispatch.json").write_text(json.dumps({"run_id": "20261009T120001Z-12345678", "model": "north", "timeout": 1}))
        with mock.patch.object(recovery, "_dispatch") as launch:
            with self.assertRaises(ValueError): recovery.run(self.root, identifier, "north")
            launch.assert_not_called()

    def test_dispatch_has_no_task_tools_and_collects_missing_report_as_failure(self):
        identifier = self.prepare()
        def launch(command, output, error, timeout):
            self.assertIn("--report-only", command)
            self.assertNotIn("--only-tools", command)
            run_id = command[command.index("--run-id") + 1]
            directory = self.root / ".runs" / run_id
            directory.mkdir(mode=0o700)
            (directory / "result.json").write_text('{"status":"completed","worker_report":null}')
            (directory / "status.json").write_text(json.dumps({"run_id":run_id,"report_only":True,"profile":"workspace",
                "permitted_tools":[],"process_exit_code":0,"mode":"run","status":"completed","finished_at":"now","workdir":command[command.index("--workdir")+1]}))
            (directory / "task.md").write_bytes(Path(command[command.index("--task-file")+1]).read_bytes())
        with mock.patch.object(recovery, "_dispatch", side_effect=launch) as launch:
            result = recovery.run(self.root, identifier, "north")
            self.assertEqual(launch.call_count, 1)
        self.assertFalse(result["delivery_contract_passed"])


    def test_duplicate_source_path_cannot_mix_different_versions(self):
        self.manifest["sources"].append(dict(self.manifest["sources"][0], id="second"))
        original_read = recovery._read
        reads = 0
        def changing_read(path, *args):
            nonlocal reads
            raw = original_read(path, *args)
            if Path(path).name == "stdout.jsonl":
                reads += 1
                if reads > 1:
                    return raw + b" Changed evidence."
            return raw
        with mock.patch.object(recovery, "_read", side_effect=changing_read):
            with self.assertRaisesRegex(ValueError, "Repeated evidence source changed"):
                self.prepare()

    def test_collected_recovery_requires_consistent_terminal_status(self):
        identifier = self.prepare()
        def launch(command, output, error, timeout):
            run_id = command[command.index("--run-id") + 1]
            directory = self.root / ".runs" / run_id
            directory.mkdir(mode=0o700)
            (directory / "result.json").write_text(json.dumps({"status":"completed","task_outcome":"succeeded","worker_report":self.report}))
            (directory / "status.json").write_text(json.dumps({"run_id":run_id,"report_only":True,"profile":"workspace",
                "permitted_tools":[],"process_exit_code":0,"mode":"run","status":"failed","finished_at":"now",
                "workdir":command[command.index("--workdir")+1]}))
            (directory / "task.md").write_bytes(Path(command[command.index("--task-file")+1]).read_bytes())
        with mock.patch.object(recovery,"_dispatch",side_effect=launch):
            with self.assertRaisesRegex(ValueError,"bound report-only stage"):
                recovery.run(self.root,identifier,"north")
        self.assertFalse((self.root/".state"/"report-recovery"/identifier/"receipt.json").exists())

    def test_consistent_failed_recovery_records_false_without_replay(self):
        identifier = self.prepare()
        def launch(command, output, error, timeout):
            run_id = command[command.index("--run-id") + 1]
            directory = self.root / ".runs" / run_id
            directory.mkdir(mode=0o700)
            (directory / "result.json").write_text(json.dumps({"status":"failed","task_outcome":"unverified","worker_report":self.report}))
            (directory / "status.json").write_text(json.dumps({"run_id":run_id,"report_only":True,"profile":"workspace",
                "permitted_tools":[],"process_exit_code":1,"mode":"run","status":"failed","finished_at":"now",
                "workdir":command[command.index("--workdir")+1]}))
            (directory / "task.md").write_bytes(Path(command[command.index("--task-file")+1]).read_bytes())
        with mock.patch.object(recovery,"_dispatch",side_effect=launch) as dispatch:
            result = recovery.run(self.root,identifier,"north")
            self.assertEqual(dispatch.call_count,1)
        self.assertTrue(result["fact_validation"]["contract_passed"])
        self.assertFalse(result["delivery_contract_passed"])
