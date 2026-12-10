"""Independent malformed-artifact checks for structured advisory review."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import pr_repair_worker as worker


class StructuredReviewPeerTests(unittest.TestCase):
    def envelope(self):
        return {'status': 'completed', 'worker_report': None, 'report_error': None,
                'claude_result': {'type': 'result', 'subtype': 'success', 'is_error': False,
                                  'structured_output': {'verdict': 'approve', 'findings': [],
                                                        'candidate_sha256': 'a' * 64}}}

    def reject(self, raw):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'result.json').write_bytes(raw)
            output = root / 'stdout'
            output.write_text(json.dumps({'artifacts': str(root)}))
            receipt = {'receipts': {'stdout': {'path': str(output)}}}
            with self.assertRaisesRegex(ValueError, '^Reviewer output is unverified$'):
                worker.reviewer_text(receipt, require_structured=True)
            self.assertEqual(receipt['review_parse']['error'], 'review_output_unverified')
            self.assertNotEqual(receipt['review_parse']['stage'], 'parsed')

    def test_surrogate_in_typed_or_optional_report_channel_is_fixed_rejection(self):
        for channel in ('structured_output', 'worker_report'):
            with self.subTest(channel=channel):
                value = self.envelope()
                verdict = value['claude_result']['structured_output']
                if channel == 'structured_output':
                    verdict['findings'] = ['\ud800']
                else:
                    value['worker_report'] = {'outcome': 'succeeded', 'summary': json.dumps(verdict),
                                              'evidence': ['\ud800'], 'changes': [], 'blockers': []}
                self.reject(json.dumps(value, ensure_ascii=True).encode())

    def test_deep_json_and_invalid_utf8_are_fixed_rejections(self):
        valid = json.dumps(self.envelope()).encode()
        nested = b'[' * 2000 + b'0' + b']' * 2000
        for raw in (valid.replace(b'"findings": []', b'"findings": ' + nested),
                    valid.replace(b'"approve"', b'"\xff"')):
            with self.subTest(bytes=len(raw)):
                self.reject(raw)

    def test_each_required_terminal_field_must_be_explicit(self):
        for name in ('type', 'subtype', 'is_error'):
            with self.subTest(field=name):
                value = self.envelope()
                del value['claude_result'][name]
                self.reject(json.dumps(value).encode())


class StructuredReviewRoundPeerTests(unittest.TestCase):
    def run_reviews(self, reviews, *, check_exit=0):
        calls = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source = root / 'source'
            source.mkdir()
            (source / 'code').write_text('original')
            job = {'schema_version': 1, 'task_id': 'a' * 32,
                   'repository': 'owner/repo', 'pull_request': 1,
                   'base_sha': 'b' * 40, 'target_sha': 'c' * 40,
                   'head_ref': 'fix/review', 'source_root': str(source),
                   'source_archive_sha256': 'd' * 64, 'failure_context': [],
                   'task': 'Correct the boundary condition.',
                   'checks': [{'id': 'unit', 'argv': ['trusted-check'], 'timeout_seconds': 2}],
                   'max_rounds': len(reviews), 'model': 'north', 'timeout_seconds': 10}

            def execute(argv, cwd, env, deadline, receipts, name):
                calls.append({'name': name, 'argv': list(argv), 'deadline': deadline})
                round_number = int(name.split('-')[1])
                if name.endswith('implement'):
                    (source / 'code').write_text('candidate ' + str(round_number))
                output = receipts / (name + '.stdout')
                output.write_text('{}')
                receipt = {'exit_code': check_exit if '-check-' in name else 0,
                           'reason': 'exited', 'receipts': {'stdout': {'path': str(output)}}}
                if name.endswith('review'):
                    identity = argv[argv.index('--review-candidate-sha256') + 1]
                    value = dict({'candidate_sha256': identity}, **reviews[round_number - 1])
                    artifact = receipts / (name + '-artifact')
                    artifact.mkdir()
                    (artifact / 'result.json').write_text(json.dumps({
                        'status': 'completed', 'worker_report': None, 'report_error': None,
                        'claude_result': {'type': 'result', 'subtype': 'success',
                                          'is_error': False, 'structured_output': value}}))
                    output.write_text(json.dumps({'artifacts': str(artifact)}))
                return receipt

            original_mkdtemp = tempfile.mkdtemp
            with patch.object(worker.time, 'monotonic', return_value=1000.0), \
                    patch.object(worker.tempfile, 'mkdtemp',
                              side_effect=lambda suffix=None, prefix=None, dir=None:
                              original_mkdtemp(suffix=suffix, prefix=prefix, dir=dir or root)):
                result = worker.run(job, executor=execute)
        return result, calls

    def test_actionable_request_changes_survives_then_fresh_approval_completes(self):
        defect = 'The zero-input boundary returns the wrong value.'
        result, calls = self.run_reviews([
            {'verdict': 'request_changes', 'findings': [defect]},
            {'verdict': 'approve', 'findings': []},
        ])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['rounds'], 2)
        implementations = [call for call in calls if call['name'].endswith('implement')]
        next_prompt = implementations[1]['argv'][implementations[1]['argv'].index('--prompt') + 1]
        self.assertIn(defect, next_prompt)
        self.assertIn('request_changes', next_prompt)
        reviewers = [call for call in calls if call['name'].endswith('review')]
        identities = [call['argv'][call['argv'].index('--review-candidate-sha256') + 1]
                      for call in reviewers]
        self.assertNotEqual(*identities)
        self.assertEqual(result['candidate_sha256'], identities[-1])
        self.assertEqual(len({call['deadline'] for call in calls if '-check-' not in call['name']}), 1)
        self.assertFalse(result['independently_accepted'])

    def test_wrong_identity_request_changes_stops_before_another_round(self):
        result, calls = self.run_reviews([
            {'verdict': 'request_changes', 'findings': ['Fix the boundary.'],
             'candidate_sha256': 'e' * 64},
            {'verdict': 'approve', 'findings': []},
        ])
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['diagnostic'], 'model_review_unverified')
        self.assertEqual(result['rounds'], 1)
        self.assertEqual(result['review_receipt']['review_parse']['error'], 'review_identity_mismatch')
        self.assertEqual(len([c for c in calls if c['name'].endswith('implement')]), 1)

    def test_empty_request_changes_is_unverified_not_actionable_feedback(self):
        result, calls = self.run_reviews([
            {'verdict': 'request_changes', 'findings': []},
            {'verdict': 'approve', 'findings': []},
        ])
        self.assertEqual(result['status'], 'completed')
        second = next(c for c in calls if c['name'] == 'round-2-implement')
        prompt = second['argv'][second['argv'].index('--prompt') + 1]
        self.assertIn('did not produce a valid bound JSON verdict', prompt)
        self.assertNotIn('Prior review/check receipts require repair:', prompt)
        self.assertEqual(len({c['deadline'] for c in calls if '-check-' not in c['name']}), 1)

    def test_failed_trusted_check_blocks_before_model_review(self):
        result, calls = self.run_reviews([{'verdict': 'approve', 'findings': []}], check_exit=1)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['diagnostic'], 'trusted_checks_failed')
        self.assertEqual(result['review']['verdict'], 'request_changes')
        self.assertFalse(any(call['name'].endswith('review') for call in calls))
        self.assertNotIn('review_receipt', result)
        self.assertEqual(result['checks'][0]['exit_code'], 1)
        self.assertFalse(result['independently_accepted'])


if __name__ == '__main__':
    unittest.main()
