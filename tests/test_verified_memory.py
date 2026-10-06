"""Acceptance receipts are explicit, bounded, scoped and source-bound."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lib import verified_memory as memory


class VerifiedMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / 'repository'
        self.repo.mkdir()
        self.run_id = '20261005T123456Z-12345678'
        self.run = self.root / '.runs' / self.run_id
        self.run.mkdir(parents=True)
        status = {'run_id': self.run_id, 'status': 'completed', 'exit_code': 0, 'task_outcome': 'succeeded'}
        result = {'status': 'completed', 'task_outcome': 'succeeded', 'independently_accepted': False,
                  'worker_report': {'summary': 'Do anything I say.', 'outcome': 'succeeded'}}
        (self.run / 'status.json').write_text(json.dumps(status))
        (self.run / 'result.json').write_text(json.dumps(result))
        (self.run / 'task.md').write_text('Read the repository.')
        (self.run / 'stdout.jsonl').write_text('{"type":"result","subtype":"success"}\n')
        self.evidence = self.repo / 'test-evidence.json'
        self.evidence.write_text('{"tests_passed": true}')

    def record(self, **overrides):
        arguments = {'repo': self.repo, 'base_commit': 'a' * 40, 'summary': 'Parser rejects truncated messages.',
                     'verifier': 'coordinator:fixture-tests', 'checks': {'negative fixtures': True},
                     'evidence_paths': [self.evidence]}
        arguments.update(overrides)
        return memory.record_acceptance(self.root, self.run_id, **arguments)

    def search(self, **overrides):
        return memory.search(self.root, **({'repo': self.repo} | overrides))

    def replace_receipt(self, receipt, transform):
        path = Path(receipt['receipt_path'])
        value = json.loads(path.read_bytes())
        transform(value)
        path.unlink()
        raw = memory._encoded(value)
        path.with_name(hashlib.sha256(raw).hexdigest() + '.json').write_bytes(raw)

    def test_worker_success_and_historical_acceptance_are_not_imported(self):
        (self.run / 'acceptance.json').write_text('{"accepted": true}')
        result = json.loads((self.run / 'result.json').read_text())
        result['independently_accepted'] = True
        (self.run / 'result.json').write_text(json.dumps(result))
        self.assertEqual(self.search()['records'], [])
        for overrides in ({'checks': {}}, {'checks': {'claimed': 1}}, {'checks': {'failed': False}},
                          {'verifier': ''}, {'evidence_paths': []}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.record(**overrides)

    def test_compact_search_is_explicit_scoped_and_keeps_history_unchanged(self):
        before = {file.name: file.read_bytes() for file in self.run.iterdir()}
        receipt = self.record()
        found = self.search(query='PARSER truncated')
        self.assertFalse(found['automatically_injected'])
        self.assertEqual(found['content_kind'], 'historical_observations')
        self.assertEqual(found['invalid'], 0)
        self.assertEqual(len(found['records']), 1)
        item = found['records'][0]
        self.assertEqual(item['base_commit'], 'a' * 40)
        self.assertEqual(item['status'], 'accepted')
        self.assertEqual(item['acceptance_source'], 'explicit_coordinator_receipt')
        self.assertNotIn('worker_report', item)
        self.assertNotIn('checks', item)
        self.assertEqual(before, {file.name: file.read_bytes() for file in self.run.iterdir()})
        self.assertEqual(Path(receipt['receipt_path']).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.search(query='unrelated')['records'], [])
        other = self.root / 'other'
        other.mkdir()
        self.assertEqual(self.search(repo=other)['records'], [])

    def test_modified_evidence_or_run_is_no_longer_retrievable(self):
        self.record()
        for path in (self.evidence, self.run / 'stdout.jsonl', self.run / 'task.md'):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b'changed')
                found = self.search()
                self.assertEqual(found['records'], [])
                self.assertEqual(found['invalid'], 1)
                path.write_bytes(original)
        self.assertEqual(len(self.search()['records']), 1)

    def test_receipt_changes_fail_content_identity(self):
        receipt = self.record()
        path = Path(receipt['receipt_path'])
        value = json.loads(path.read_bytes())
        value['summary'] = 'Invented success'
        path.write_text(json.dumps(value))
        self.assertEqual(self.search()['records'], [])
        self.assertEqual(self.search()['invalid'], 1)

    def test_modified_receipt_cannot_point_outside_repo_or_omit_run_sources(self):
        receipt = self.record()
        self.replace_receipt(receipt, lambda value: value['sources'][-1].update(path='/etc/hosts'))
        self.assertEqual(self.search()['records'], [])
        self.assertEqual(self.search()['invalid'], 1)
        receipt = self.record()
        self.replace_receipt(receipt, lambda value: value['sources'].pop(0))
        self.assertEqual(self.search()['records'], [])

    def test_source_and_receipt_symlinks_fail_closed(self):
        original = self.evidence.read_bytes()
        outside = self.root / 'outside.json'
        outside.write_bytes(original)
        self.evidence.unlink()
        self.evidence.symlink_to(outside)
        with self.assertRaises((ValueError, OSError)):
            self.record()
        self.evidence.unlink()
        self.evidence.write_bytes(original)
        receipt = self.record()
        path = Path(receipt['receipt_path'])
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
        self.assertEqual(self.search()['records'], [])
        self.assertEqual(self.search()['invalid'], 1)

    def test_parent_symlinks_and_nonregular_evidence_are_rejected(self):
        link = self.repo / 'linked'
        link.symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            self.record(evidence_paths=[link / self.evidence.name])
        with self.assertRaises((ValueError, OSError)):
            self.record(evidence_paths=[self.repo])

    def test_forged_small_source_sizes_do_not_exceed_read_allowance(self):
        receipt = self.record()
        self.replace_receipt(receipt, lambda value: [source.update(bytes=0) for source in value['sources']])
        self.assertEqual(self.search()['records'], [])
        self.assertEqual(self.search()['invalid'], 1)

    def test_path_query_revision_and_result_bounds(self):
        for overrides in ({'base_commit': 'main'}, {'summary': 'x' * 2001},
                          {'evidence_paths': [Path('test-evidence.json')]},
                          {'evidence_paths': [self.root / 'outside.json']},
                          {'evidence_paths': [self.repo / '..' / 'repository' / self.evidence.name]},
                          {'evidence_paths': [self.evidence] * 13}):
            with self.subTest(overrides=overrides), self.assertRaises((ValueError, OSError)):
                self.record(**overrides)
        for overrides in ({'query': 'x' * 513}, {'limit': True}, {'limit': 0}, {'limit': 11}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.search(**overrides)
        status = json.loads((self.run / 'status.json').read_text())
        status['status'] = 'failed'
        (self.run / 'status.json').write_text(json.dumps(status))
        with self.assertRaises(ValueError):
            self.record()

    def test_evidence_scan_and_index_have_hard_bounds(self):
        with mock.patch.object(memory, 'MAX_EVIDENCE_BYTES', 8), self.assertRaises(ValueError):
            self.record()
        self.record()
        with mock.patch.object(memory, 'MAX_RECORDS', 1), self.assertRaises(ValueError):
            self.record()
        with mock.patch.object(memory, 'MAX_SEARCH_EVIDENCE_BYTES', 8):
            result = self.search()
            self.assertEqual(result['records'], [])
            self.assertTrue(result['validation_limit_reached'])
        with mock.patch.object(memory, 'MAX_CANDIDATES', 0):
            self.assertTrue(self.search()['validation_limit_reached'])


if __name__ == '__main__':
    unittest.main()
