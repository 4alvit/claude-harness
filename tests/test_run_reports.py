"""Offline integrity and validation tests for worker self-reports."""
import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import run_reports as reports


def sample(outcome="succeeded"):
    return {"outcome": outcome, "summary": "Fixture completed", "evidence": ["Read back fixture value: 42"],
            "changes": ["Updated fixture"], "blockers": [] if outcome in {"succeeded", "partial"} else ["Input missing"]}


class DiagnosticTests(unittest.TestCase):
    def test_schema_corrections_identify_fixed_fields_without_echoing_values(self):
        canary = "secret-or-instruction-do-not-echo"
        cases = [
            (None, "", "object"),
            ({}, "", "required_fields"),
            ({**sample(), canary: canary}, "", "allowed_fields"),
            ({**sample(), "outcome": canary}, "/outcome", "outcome_enum"),
            ({**sample(), "summary": {canary: canary}}, "/summary", "string"),
            ({**sample(), "summary": " "}, "/summary", "bounded_text"),
            ({**sample(), "next_action": None}, "/next_action", "optional_bounded_text"),
            ({**sample(), "evidence_claims": [{canary: canary}]}, "/evidence_claims", "source_citation_schema"),
            ({**sample(), "evidence": []}, "/evidence", "observed_evidence_required"),
            ({**sample(), "blockers": [canary]}, "/outcome", "unresolved_blockers"),
            ({**sample("blocked"), "blockers": []}, "/blockers", "concrete_blocker_required"),
            ({**sample(), "summary": "\ud800"}, "", "utf8_json"),
            ({**sample(), "evidence": ["x" * 2048] * 64}, "", "serialized_byte_limit"),
        ]
        cases += [({**sample(), field: [canary, None]}, "/" + field, "bounded_text_list")
                  for field in ("evidence", "changes", "blockers")]
        for value, field, rule in cases:
            with self.subTest(field=field, rule=rule), self.assertRaises(reports.ReportError) as raised:
                reports.validate_report(value)
            error = raised.exception
            self.assertEqual(error.correction, {
                "field": field, "rule": rule, "scope": "report_arguments_only",
                "repeat_task_actions": False, "preserve_observed_facts": True,
            })
            self.assertNotIn(canary, str(error) + json.dumps(error.correction))
            self.assertLess(len(json.dumps(error.correction).encode()), 512)

    def test_integrity_and_unknown_errors_do_not_offer_argument_repair(self):
        for code in ("REPORT_EXISTS", "CONTEXT_MISMATCH", "INVALID_RECORD", "REPORT_WRITE_FAILED"):
            self.assertIsNone(reports.ReportError(code, "Inspect retained state").correction)

    def test_context_admission_is_distinct_from_provider_and_prose_errors(self):
        event = {"is_error": True, "api_error_status": 400,
                 "result": "API Error: 400 Complete request exceeds the harness context budget; private text must not be copied"}
        diagnostic = reports.result_diagnostic("failed", event, sample())
        self.assertEqual(diagnostic["code"], "context_budget_exceeded")
        self.assertFalse(diagnostic["retryable_unchanged"])
        self.assertNotIn("private text", json.dumps(diagnostic))
        for changed in ({"is_error": False}, {"api_error_status": 429},
                        {"result": "provider context length exceeded"},
                        {"result": "I saw an API Error: 400 Complete request exceeds the harness context budget;"}):
            self.assertIsNone(reports.result_diagnostic("failed", {**event, **changed}, None))
        for status in ("completed", "cancelled", "timeout", "dry_run"):
            self.assertIsNone(reports.result_diagnostic(status, event, sample()))

    def test_completed_prose_is_unverified_without_automatic_replay(self):
        diagnostic = reports.result_diagnostic("completed", {"result": "Everything passed"}, None)
        self.assertEqual(diagnostic["code"], "missing_worker_report")
        self.assertFalse(diagnostic["retryable_unchanged"])
        self.assertIsNone(reports.result_diagnostic("completed", {}, sample()))
        self.assertIsNone(reports.result_diagnostic("failed", None, None))

    def test_turn_limit_and_invalid_report_have_distinct_recovery(self):
        diagnostic = reports.result_diagnostic("failed", {"subtype": "error_max_turns"}, None)
        self.assertEqual(diagnostic["code"], "max_turns_exceeded")
        diagnostic = reports.result_diagnostic("invalid_output", {}, None, "invalid signature")
        self.assertEqual(diagnostic["code"], "invalid_worker_report")


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.run_id = "20261002T010203Z-1234abcd"
        self.directory = self.root / ".runs" / self.run_id
        self.directory.mkdir(parents=True, mode=0o700)
        self.nonce = reports.prepare_run(self.directory, self.run_id)

    def tearDown(self):
        self.temporary.cleanup()

    def write_record(self, path, value):
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def read(self):
        return reports.read_report(self.directory, self.run_id, self.nonce)

    def test_unverified_final_output_is_bounded_and_bound_to_run_result(self):
        source = "é" * 4094 + "🧪" * 4000
        record = reports.store_unverified_output(self.directory, self.run_id, source)
        self.assertEqual(record["kind"], "unverified_worker_output")
        self.assertEqual(record["source"], "claude_result.result")
        self.assertEqual(record["run_id"], self.run_id)
        self.assertLessEqual(record["retained_bytes"], reports.MAX_UNVERIFIED_OUTPUT_BYTES)
        self.assertEqual(record["source_bytes"], len(source.encode("utf-8")))
        self.assertTrue(record["truncated"])
        self.assertTrue(record["untrusted"])
        self.assertFalse(record["independently_accepted"])
        self.assertEqual(reports.read_unverified_output(self.directory, self.run_id, source), record)
        with self.assertRaisesRegex(reports.ReportError, "does not match"):
            reports.read_unverified_output(self.directory, self.run_id, source + " changed")
        with self.assertRaises(reports.ReportError):
            reports.store_unverified_output(self.directory, self.run_id, source)

    def test_empty_or_wrong_run_unverified_output_is_not_published(self):
        self.assertIsNone(reports.store_unverified_output(self.directory, self.run_id, "  \n"))
        with self.assertRaises(reports.ReportError):
            reports.store_unverified_output(self.directory, "20261002T010204Z-1234abce", "prose")
        self.assertFalse((self.directory / reports.UNVERIFIED_OUTPUT_FILE).exists())

    def test_unverified_output_sidecar_never_follows_or_replaces_symlink(self):
        outside = self.root / "outside-output.json"
        outside.write_text('{"fixture":"preserved"}')
        original = outside.read_bytes()
        sidecar = self.directory / reports.UNVERIFIED_OUTPUT_FILE
        sidecar.symlink_to(outside)
        with self.assertRaises(reports.ReportError):
            reports.read_unverified_output(self.directory, self.run_id, "candidate prose")
        with self.assertRaises(reports.ReportError):
            reports.store_unverified_output(self.directory, self.run_id, "candidate prose")
        self.assertEqual(outside.read_bytes(), original)

    def test_single_assignment_private_files_and_independent_acceptance(self):
        self.assertIsNone(self.read())
        value = sample()
        value["next_action"] = "Orchestrator: inspect fixture."
        result = reports.store_report(self.directory, value)
        self.assertTrue(result["recorded"])
        self.assertFalse(result["independently_verified"])
        self.assertEqual(self.read(), value)
        for name in (reports.CONTEXT_FILE, reports.REPORT_FILE):
            self.assertEqual(stat.S_IMODE((self.directory / name).stat().st_mode), 0o600)
        original = (self.directory / reports.REPORT_FILE).read_bytes()
        for replay in (value, sample("partial")):
            with self.assertRaisesRegex(reports.ReportError, "cannot be replaced or replayed"):
                reports.store_report(self.directory, replay)
        self.assertEqual((self.directory / reports.REPORT_FILE).read_bytes(), original)
        self.assertEqual(list(self.directory.glob(".report-tmp-*")), [])

    def test_concurrent_calls_publish_one_complete_record(self):
        def submit(index):
            value = sample()
            value["summary"] = f"Concurrent report {index}"
            try:
                return reports.store_report(self.directory, value)
            except reports.ReportError as error:
                return {"ok": False, "code": error.code}
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(submit, range(8)))
        self.assertEqual(sum(result["ok"] is True for result in results), 1)
        self.assertEqual([result["code"] for result in results if not result["ok"]], ["REPORT_EXISTS"] * 7)
        self.assertTrue(self.read()["summary"].startswith("Concurrent report "))
        self.assertEqual(list(self.directory.glob(".report-tmp-*")), [])

    def test_competing_publish_during_temporary_hardlink_returns_report_exists(self):
        original_link = os.link
        observed = []
        winner = sample()
        winner["summary"] = "Winning report"
        competitor = sample()
        competitor["summary"] = "Competing report"
        path = self.directory / reports.REPORT_FILE

        def linked_before_temporary_unlink(source, destination, **kwargs):
            original_link(source, destination, **kwargs)
            if destination == reports.REPORT_FILE:
                # The destination is published atomically, but its temporary
                # name remains until _write_exclusive's finally block runs.
                self.assertEqual(path.stat().st_nlink, 2)
                published = path.read_bytes()
                with self.assertRaises(reports.ReportError) as error:
                    reports.store_report(self.directory, competitor)
                self.assertEqual(error.exception.code, "REPORT_EXISTS")
                self.assertEqual(path.read_bytes(), published)
                observed.append(published)

        with patch.object(reports.os, "link", side_effect=linked_before_temporary_unlink):
            result = reports.store_report(self.directory, winner)
        self.assertTrue(result["recorded"])
        self.assertEqual(len(observed), 1)
        self.assertEqual(path.stat().st_nlink, 1)
        self.assertEqual(path.read_bytes(), observed[0])
        self.assertEqual(self.read(), winner)
        self.assertEqual(list(self.directory.glob(".report-tmp-*")), [])

    def test_prepare_cannot_reuse_context_or_old_report(self):
        with self.assertRaises(reports.ReportError):
            reports.prepare_run(self.directory, self.run_id)
        reports.store_report(self.directory, sample())
        (self.directory / reports.CONTEXT_FILE).unlink()
        with self.assertRaises(reports.ReportError):
            reports.prepare_run(self.directory, self.run_id)

    def test_exact_schema_rejects_invalid_types_extra_keys_and_empty_claims(self):
        bad = [None, [], "succeeded", {}, {**sample(), "credential": "never accepted"},
               {**sample(), "path": "/tmp/arbitrary"}, {**sample(), "outcome": "success"},
               {**sample(), "outcome": []}, {**sample(), "summary": " "},
               {**sample(), "summary": "a\x00b"}, {**sample(), "evidence": []},
               {**sample(), "evidence": [""]}, {**sample(), "evidence": [" "]},
               {**sample(), "evidence": [42]}, {**sample(), "changes": "none"},
               {**sample(), "blockers": ["Unverified change"]},
               {**sample("blocked"), "blockers": []}, {**sample("needs_input"), "blockers": []},
               {**sample(), "next_action": ""}, {**sample(), "next_action": None}]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(reports.ReportError):
                reports.validate_report(value)
        for outcome in reports.OUTCOMES:
            self.assertEqual(reports.validate_report(sample(outcome)), sample(outcome))

    def test_field_and_total_bounds(self):
        for changed in ({"summary": "x" * 4001}, {"evidence": ["x"] * 65},
                        {"evidence": ["x" * 2049]}, {"next_action": "x" * 2001},
                        {"evidence": ["x" * 2048] * 64}, {"summary": "\ud800"}):
            with self.subTest(changed=next(iter(changed))), self.assertRaises(reports.ReportError):
                reports.validate_report({**sample(), **changed})

    def test_fingerprint_corruption_and_invalid_json_are_rejected(self):
        reports.store_report(self.directory, sample())
        path = self.directory / reports.REPORT_FILE
        record = json.loads(path.read_text())
        record["report"]["summary"] = "Tampered"
        self.write_record(path, record)
        with self.assertRaisesRegex(reports.ReportError, "fingerprint"):
            self.read()
        for invalid in (b"{broken", b"[]", b'{"schema_version":1,"schema_version":1}', b"\xff", b"x" * (reports.MAX_RECORD_BYTES + 1), b"[" * 2000 + b"]" * 2000):
            path.write_bytes(invalid)
            with self.subTest(length=len(invalid)), self.assertRaises(reports.ReportError):
                self.read()

    def test_old_run_or_replaced_context_cannot_contaminate_current_result(self):
        reports.store_report(self.directory, sample())
        second_id = "20261002T010204Z-1234abce"
        second = self.directory.parent / second_id
        second.mkdir(mode=0o700)
        nonce = reports.prepare_run(second, second_id)
        shutil.copy2(self.directory / reports.REPORT_FILE, second / reports.REPORT_FILE)
        with self.assertRaises(reports.ReportError):
            reports.read_report(second, second_id, nonce)
        (second / reports.REPORT_FILE).unlink()
        shutil.copy2(self.directory / reports.CONTEXT_FILE, second / reports.CONTEXT_FILE)
        with self.assertRaises(reports.ReportError):
            reports.read_report(second, second_id, nonce)
        context_path = self.directory / reports.CONTEXT_FILE
        context = json.loads(context_path.read_text())
        context["nonce"] = "0" * 64
        self.write_record(context_path, context)
        with self.assertRaises(reports.ReportError):
            self.read()

    def test_wrong_expected_run_and_nonce_rejected(self):
        for run_id, nonce in (("20261002T010204Z-1234abce", self.nonce), (self.run_id, "0" * 64), (self.run_id, "é" * 64)):
            with self.assertRaises(reports.ReportError):
                reports.read_report(self.directory, run_id, nonce)

    def test_report_and_context_symlinks_do_not_read_or_overwrite_target(self):
        outside = self.root / "outside.json"
        self.write_record(outside, {"private": "fixture"})
        original = outside.read_bytes()
        for name in (reports.REPORT_FILE, reports.CONTEXT_FILE):
            path = self.directory / name
            backup = path.read_bytes() if path.exists() else None
            path.unlink(missing_ok=True)
            path.symlink_to(outside)
            with self.assertRaises(reports.ReportError):
                reports.store_report(self.directory, sample())
            with self.assertRaises(reports.ReportError):
                self.read()
            self.assertEqual(outside.read_bytes(), original)
            path.unlink()
            if backup:
                path.write_bytes(backup)
                path.chmod(0o600)

    def test_fifo_hardlink_and_nonprivate_records_rejected(self):
        path = self.directory / reports.REPORT_FILE
        os.mkfifo(path, 0o600)
        with self.assertRaises(reports.ReportError):
            self.read()
        path.unlink()
        reports.store_report(self.directory, sample())
        alias = self.root / "alias"
        os.link(path, alias)
        with self.assertRaises(reports.ReportError):
            self.read()
        alias.unlink()
        path.chmod(0o644)
        with self.assertRaises(reports.ReportError):
            self.read()

    def test_outside_or_symlink_directory_is_rejected(self):
        outside = self.root / self.run_id
        outside.mkdir(mode=0o700)
        link = self.root / "linked-runs"
        link.symlink_to(self.directory.parent, target_is_directory=True)
        paths = [outside, link / self.run_id, Path(".runs") / self.run_id]
        for path in paths:
            with self.subTest(path=path), self.assertRaises(reports.ReportError):
                reports.prepare_run(path, self.run_id)
        self.directory.chmod(0o755)
        with self.assertRaises(reports.ReportError):
            self.read()

    def test_directory_copy_with_same_name_has_wrong_inode(self):
        copied = self.root / "copy" / ".runs" / self.run_id
        copied.parent.mkdir(parents=True)
        shutil.copytree(self.directory, copied)
        with self.assertRaises(reports.ReportError):
            reports.read_report(copied, self.run_id, self.nonce)

    def test_record_metadata_strictness(self):
        reports.store_report(self.directory, sample())
        path = self.directory / reports.REPORT_FILE
        original = json.loads(path.read_text())
        for patch in ({"nonce": "0" * 64}, {"schema_version": True}, {"reported_at": "yesterday"},
                      {"reported_at": "2026-10-02T01:02:03"}, {"extra": "field"},
                      {"nonce": "é" * 64}, {"report_sha256": "é" * 64}):
            self.write_record(path, {**copy.deepcopy(original), **patch})
            with self.subTest(patch=patch), self.assertRaises(reports.ReportError):
                self.read()


if __name__ == "__main__":
    unittest.main()
