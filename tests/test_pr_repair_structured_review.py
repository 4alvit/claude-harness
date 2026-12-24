"""Offline checks for the dedicated reviewer CLI and typed verdict boundary."""
import base64
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import pr_repair_worker as worker


class StructuredReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = runpy.run_path(str(ROOT / 'bin/harness'))

    def verdict(self, **changes):
        return dict({'verdict': 'approve', 'findings': [], 'candidate_sha256': 'a' * 64}, **changes)

    def envelope(self, **changes):
        event = {'type': 'result', 'subtype': 'success', 'is_error': False,
                 'structured_output': self.verdict(), 'result': 'Non-authoritative final prose.'}
        return dict({'status': 'completed', 'worker_report': None, 'report_error': None,
                     'claude_result': event}, **changes)

    def report(self, verdict=None, **changes):
        return dict({'outcome': 'succeeded', 'summary': json.dumps(verdict or self.verdict()),
                     'evidence': ['Read the immutable candidate and its baseline.'],
                     'changes': [], 'blockers': []}, **changes)

    def parse(self, record, *, require=True, raw=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / 'artifact'
            artifact.mkdir()
            data = json.dumps(record).encode() if raw is None else raw
            (artifact / 'result.json').write_bytes(data)
            output = root / 'stdout.json'
            output.write_text(json.dumps({'artifacts': str(artifact)}))
            receipt = {'receipts': {'stdout': {'path': str(output)}}}
            try:
                value = worker.reviewer_text(receipt, require_structured=require)
            finally:
                if len(data) <= worker.MAX_LOG:
                    self.assertEqual(receipt['model_result']['sha256'], hashlib.sha256(data).hexdigest())
                    self.assertEqual(base64.b64decode(receipt['model_result']['retained_base64']), data)
            return value, receipt

    def args(self, *extra):
        return self.harness['parser']().parse_args([
            'run', '--profile', 'workspace', '--only-tools', 'Read,Glob,Grep',
            '--prompt', 'Independent candidate review', '--executable', sys.executable,
            '--review-candidate-sha256', 'a' * 64, *extra])

    def test_fixed_cli_schema_is_exact_candidate_and_three_fields(self):
        schema = self.harness['review_output_schema'](self.args())
        self.assertEqual(schema, worker.review_schema('a' * 64))
        self.assertIs(schema['additionalProperties'], False)
        self.assertEqual(set(schema['required']), {'verdict', 'findings', 'candidate_sha256'})
        self.assertEqual(set(schema['properties']), set(schema['required']))
        self.assertEqual(schema['properties']['candidate_sha256'], {'type': 'string', 'const': 'a' * 64})
        self.assertEqual(schema['properties']['verdict']['enum'], ['approve', 'request_changes'])
        findings = schema['properties']['findings']
        self.assertEqual(findings['maxItems'], 32)
        self.assertEqual(findings['items'], {'type': 'string', 'minLength': 1, 'maxLength': 2048})
        condition, = schema['allOf']
        self.assertEqual(condition['if']['properties']['verdict'], {'const': 'approve'})
        self.assertEqual(condition['then']['properties']['findings'], {'maxItems': 0})
        self.assertEqual(condition['else']['properties']['findings'], {'minItems': 1})

    def test_invalid_digest_never_becomes_schema(self):
        for value in (None, False, 7, '', 'a' * 63, 'A' * 64, 'a' * 64 + '\n', 'x' * 64):
            with self.subTest(value=value), self.assertRaises(ValueError):
                worker.review_schema(value)

    def test_cli_review_scope_rejects_tools_context_and_report_only(self):
        invalid = [('--profile', 'observe'), ('--only-tools', 'Read,Glob,Grep,Bash'),
                   ('--only-tools', 'Read,Glob'), ('--report-only',), ('--skill', 'example'),
                   ('--skills-file', '/unused'), ('--context-from', 'old'),
                   ('--continue-browser', 'old'), ('--evidence-contract', '/unused')]
        for extra in invalid:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.harness['review_output_schema'](self.args(*extra))
        args = self.args()
        args.command = 'interactive'
        with self.assertRaises(ValueError):
            self.harness['review_output_schema'](args)

    def test_actual_command_adds_only_schema_and_keeps_readonly_catalog(self):
        args = self.args('--max-turns', '20')
        args.control_tools = ('mcp__reporting__report_result',)
        args.backend = 'fcc'
        args.model_ref = 'north'
        command = self.harness['build_command'](args, 'review instructions')
        self.assertEqual(command.count('--json-schema'), 1)
        self.assertEqual(json.loads(command[command.index('--json-schema') + 1]), worker.review_schema('a' * 64))
        self.assertEqual(set(command[command.index('--tools') + 1].split(',')), {'Read', 'Glob', 'Grep'})
        self.assertEqual(set(command[command.index('--allowedTools') + 1].split(',')),
                         {'Read', 'Glob', 'Grep', 'mcp__reporting__report_result'})
        self.assertEqual(command[command.index('--max-turns') + 1], '20')
        args.review_candidate_sha256 = None
        original = self.harness['build_command'](args, 'review instructions')
        index = command.index('--json-schema')
        self.assertEqual(command[:index] + command[index + 2:], original)
        self.assertNotIn('--json-schema', original)

    def test_valid_typed_verdict_ignores_prose_without_report(self):
        for verdict in (self.verdict(), self.verdict(verdict='request_changes', findings=['Unresolved defect'])):
            record = self.envelope()
            record['claude_result']['structured_output'] = verdict
            value, receipt = self.parse(record)
            self.assertEqual(value, verdict)
            self.assertEqual(receipt['review_parse'], {'source': 'claude_result.structured_output',
                                                     'format': 'structured_output', 'stage': 'parsed'})

    def test_verdict_and_findings_must_agree_in_direct_and_legacy_fenced_json(self):
        invalid = [self.verdict(findings=['The requested change is correct.']),
                   self.verdict(verdict='request_changes', findings=[])]
        for verdict in invalid:
            text = json.dumps(verdict)
            for payload in (text, '```json\n' + text + '\n```'):
                with self.subTest(verdict=verdict['verdict'], fenced=payload.startswith('```')):
                    with self.assertRaisesRegex(ValueError, 'verdict and findings disagree'):
                        worker.review_verdict(payload, allow_fence=True)

    def test_inconsistent_typed_verdict_cannot_fall_back_to_valid_report_or_prose(self):
        for verdict in (self.verdict(findings=['All checks passed.']),
                        self.verdict(verdict='request_changes', findings=[])):
            record = self.envelope(worker_report=self.report())
            record['claude_result'].update(structured_output=verdict,
                                           result=json.dumps(self.verdict()))
            with self.subTest(verdict=verdict['verdict']), self.assertRaises(ValueError):
                self.parse(record)

    def test_missing_null_or_nonobject_typed_output_has_no_legacy_fallback(self):
        for payload in ('missing', None, False, [], json.dumps(self.verdict())):
            record = self.envelope(worker_report=self.report())
            record['claude_result']['result'] = json.dumps(self.verdict())
            if payload == 'missing':
                del record['claude_result']['structured_output']
            else:
                record['claude_result']['structured_output'] = payload
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.parse(record)

    def test_present_invalid_typed_output_vetoes_legacy_default(self):
        record = self.envelope(worker_report=self.report())
        record['claude_result'].update(structured_output=None, result=json.dumps(self.verdict()))
        with self.assertRaises(ValueError):
            self.parse(record, require=False)

    def test_raw_duplicate_keys_and_nonfinite_values_rejected_before_normalizing(self):
        valid = json.dumps(self.envelope()).encode()
        variants = [valid.replace(b'"verdict": "approve"', b'"verdict":"request_changes","verdict":"approve"'),
                    valid.replace(b'"findings": []', b'"findings":[NaN]'),
                    valid.replace(b'"findings": []', b'"findings":[Infinity]'),
                    valid.replace(b'"structured_output":', b'"structured_output":null,"structured_output":')]
        for raw in variants:
            with self.subTest(raw_bytes=len(raw)), self.assertRaises(ValueError):
                self.parse({}, raw=raw)

    def test_typed_schema_and_byte_limits_cannot_approve(self):
        invalid = [dict(self.verdict(), extra=True), self.verdict(verdict='approved'),
                   self.verdict(candidate_sha256='wrong'), self.verdict(findings='none'),
                   self.verdict(findings=[False]), self.verdict(findings=[{}]),
                   self.verdict(findings=[' ']), self.verdict(findings=['\x00']),
                   self.verdict(findings=['x'] * 33), self.verdict(findings=['x' * 2049]),
                   self.verdict(findings=['é' * 1025]), self.verdict(findings=['x' * 2048] * 9)]
        for payload in invalid:
            record = self.envelope()
            record['claude_result']['structured_output'] = payload
            with self.subTest(payload_type=type(payload['findings']).__name__), self.assertRaises(ValueError):
                self.parse(record)
        record = self.envelope()
        record['claude_result']['structured_output'] = self.verdict(verdict='request_changes', findings=['é' * 1024])
        self.assertEqual(self.parse(record)[0]['findings'], ['é' * 1024])

    def test_full_report_schema_is_a_veto_even_with_valid_structured_output(self):
        invalid = [False, [], {}, self.report(evidence='Read candidate'), self.report(evidence=[]),
                   self.report(evidence=[False]), self.report(changes=['Edited source']),
                   self.report(blockers=['Unresolved']), self.report(outcome='partial'),
                   self.report(summary=self.verdict()), self.report(extra=True),
                   self.report(summary='```json\n' + json.dumps(self.verdict()) + '\n```')]
        for report in invalid:
            with self.subTest(report_type=type(report).__name__), self.assertRaises(ValueError):
                self.parse(self.envelope(worker_report=report))

    def test_both_typed_channels_must_agree_including_digest_and_findings(self):
        for verdict in (self.verdict(candidate_sha256='b' * 64),
                        self.verdict(verdict='request_changes', findings=['Defect']),
                        self.verdict(findings=['Unresolved detail'])):
            with self.subTest(verdict=verdict['verdict']), self.assertRaises(ValueError):
                self.parse(self.envelope(worker_report=self.report(verdict)))
        for verdict in (self.verdict(), self.verdict(verdict='request_changes', findings=['Defect'])):
            record = self.envelope(worker_report=self.report(verdict))
            record['claude_result']['structured_output'] = verdict
            self.assertEqual(self.parse(record)[0], verdict)

    def test_terminal_and_report_errors_veto_valid_typed_output(self):
        records = [self.envelope(status='failed'), self.envelope(report_error='INVALID_REPORT')]
        for field, value in [('type', 'assistant'), ('subtype', 'error_max_turns'),
                             ('subtype', 'error_max_structured_output_retries'), ('is_error', True), ('is_error', 0)]:
            record = self.envelope()
            record['claude_result'][field] = value
            records.append(record)
        for record in records:
            with self.subTest(status=record['status']), self.assertRaises(ValueError):
                self.parse(record)


    def run_candidate(self, root, transform=None):
        (root / 'code').write_text('old')
        job = {'schema_version': 1, 'task_id': 'a' * 32, 'repository': 'owner/repo',
               'pull_request': 1, 'base_sha': 'b' * 40, 'target_sha': 'c' * 40,
               'head_ref': 'fix/test', 'source_root': str(root.resolve()),
               'source_archive_sha256': 'd' * 64, 'failure_context': [], 'task': 'fix defect',
               'checks': [{'id': 'unit', 'argv': ['trusted-check'], 'timeout_seconds': 2}],
               'max_rounds': 2, 'model': 'north', 'timeout_seconds': 10}
        calls = []
        def execute(argv, cwd, env, deadline, receipts, name):
            calls.append((name, list(argv), deadline))
            if name.endswith('implement'):
                (root / 'code').write_text('fixed')
            out = receipts / (name + '.stdout')
            out.write_text('{}')
            receipt = {'exit_code': 0, 'reason': 'exited', 'receipts': {'stdout': {'path': str(out)}}}
            if name.endswith('review'):
                identity = argv[argv.index('--review-candidate-sha256') + 1]
                artifact = receipts / (name + '-artifact')
                artifact.mkdir()
                record = self.envelope()
                record['claude_result']['structured_output'] = self.verdict(candidate_sha256=identity)
                if transform:
                    transform(record, receipt)
                (artifact / 'result.json').write_text(json.dumps(record))
                out.write_text(json.dumps({'artifacts': str(artifact)}))
            return receipt
        return worker.run(job, executor=execute), calls

    def test_production_run_binds_schema_digest_tools_and_original_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_candidate(Path(tmp))
        self.assertEqual(result['status'], 'completed')
        implement, check, review = calls
        self.assertNotIn('--review-candidate-sha256', implement[1])
        self.assertEqual(review[1][review[1].index('--review-candidate-sha256') + 1], result['candidate_sha256'])
        self.assertEqual(review[1][review[1].index('--only-tools') + 1], 'Read,Glob,Grep')
        self.assertEqual(review[1][review[1].index('--max-turns') + 1], '20')
        self.assertEqual(implement[2], review[2])
        self.assertLessEqual(check[2], implement[2])
        self.assertEqual(implement[1][implement[1].index('--deadline') + 1],
                         review[1][review[1].index('--deadline') + 1])
        prompt = review[1][review[1].index('--prompt') + 1]
        self.assertIn('For approve, findings must be exactly []', prompt)
        self.assertIn('For request_changes, findings must contain at least one nonempty string', prompt)
        self.assertIn('do not include praise, verification summaries or other positive observations', prompt)
        self.assertIn('Verify each claim in the task and failure evidence against the exact changed files', prompt)
        self.assertIn('A passing unrelated check does not establish the repair', prompt)
        self.assertIn('Request changes for unsubstantiated, speculative or unrelated edits', prompt)
        self.assertIn('Account for every changed_paths entry', prompt)
        self.assertFalse(result['independently_accepted'])

    def test_production_approval_with_positive_findings_never_becomes_accepted(self):
        def positive_findings(record, receipt):
            record['claude_result']['structured_output']['findings'] = [
                'Candidate identity verified.', 'Requested arithmetic change verified.',
                'Unrelated source preserved.']
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_candidate(Path(tmp), positive_findings)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['diagnostic'], 'model_review_unverified')
        self.assertEqual(result['rounds'], 2)
        self.assertTrue(all(check['exit_code'] == 0 for check in result['checks']))
        self.assertEqual(result['review_receipt']['exit_code'], 0)
        self.assertEqual(result['review_receipt']['review_parse']['stage'], 'structured_output')
        self.assertEqual(result['review_receipt']['review_parse']['error'], 'review_output_unverified')
        self.assertEqual(len({c[2] for c in calls if 'check-' not in c[0]}), 1)
        self.assertFalse(result['independently_accepted'])

    def test_production_request_changes_requires_a_reason_and_never_approves(self):
        for findings, diagnostic in (([], 'model_review_unverified'),
                                     (['The boundary case remains incorrect.'], 'bounded_rounds_exhausted')):
            def rejected(record, receipt):
                record['claude_result']['structured_output'].update(verdict='request_changes', findings=findings)
            with self.subTest(findings=findings), tempfile.TemporaryDirectory() as tmp:
                result, calls = self.run_candidate(Path(tmp), rejected)
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['diagnostic'], diagnostic)
            self.assertEqual(result['rounds'], 2)
            self.assertEqual(len({c[2] for c in calls if 'check-' not in c[0]}), 1)
            if findings:
                self.assertEqual(result['review']['findings'], findings)
                self.assertEqual(result['review_receipt']['review_parse']['stage'], 'parsed')
            self.assertFalse(result['independently_accepted'])

    def test_production_no_typed_output_cannot_promote_valid_legacy_channels(self):
        def missing(record, receipt):
            verdict = record['claude_result'].pop('structured_output')
            record['claude_result']['result'] = json.dumps(verdict)
            record['worker_report'] = self.report(verdict)
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_candidate(Path(tmp), missing)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['diagnostic'], 'model_review_unverified')
        self.assertEqual(result['rounds'], 2)
        self.assertEqual(len([c for c in calls if c[0].endswith('review')]), 2)
        self.assertEqual(len({c[2] for c in calls if 'check-' not in c[0]}), 1)
        self.assertEqual(result['review']['verdict'], 'request_changes')

    def test_production_noninteger_zero_and_nonexited_receipts_cannot_approve(self):
        for values in ({'exit_code': False}, {'exit_code': 0.0}, {'exit_code': 1},
                       {'reason': 'timeout'}, {'reason': None}):
            def change(record, receipt):
                receipt.update(values)
            with self.subTest(values=values), tempfile.TemporaryDirectory() as tmp:
                result, calls = self.run_candidate(Path(tmp), change)
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['diagnostic'], 'model_review_unverified')
            self.assertNotIn('model_result', result['review_receipt'])

    def test_missing_explicit_success_flag_cannot_approve(self):
        record = self.envelope()
        del record['claude_result']['is_error']
        with self.assertRaises(ValueError):
            self.parse(record)


if __name__ == '__main__':
    unittest.main()
