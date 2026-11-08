"""Independent malformed-artifact checks for structured advisory review."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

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


if __name__ == '__main__':
    unittest.main()
