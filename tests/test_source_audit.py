"""Explicit source review preparation never mutates or executes the repository."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import source_audit as audit
from recurring_tasks import validate_spec


class SourceAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.track('lib/example.py', b'def answer():\n    return 42\n')
        self.track('README.md', b'Example project\n')
        self.commit()
        self.output = self.base / 'prepared'

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], stderr=subprocess.DEVNULL)

    def track(self, name, raw):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        self.git('add', '--', name)
        return path

    def commit(self):
        self.git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')

    def prepare(self, **kwargs):
        options = dict(repo=self.repo, files=['lib/example.py'], output=self.output, models=['north', 'omni'])
        options.update(kwargs)
        return audit.prepare(**options)

    def assert_no_output(self):
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.base.glob('.source-audit-*')), [])

    def test_prepares_private_bound_snapshot_without_mutating_git(self):
        before = self.git('status', '--porcelain')
        result = self.prepare()
        manifest = json.loads((self.output / 'audit-scope.json').read_text())
        spec = json.loads((self.output / 'schedule.json').read_text())
        self.assertEqual(validate_spec(spec), spec)
        self.assertEqual(before, self.git('status', '--porcelain'))
        self.assertEqual(manifest['head_commit'], self.git('rev-parse', 'HEAD').decode().strip())
        source = self.output / 'source/lib/example.py'
        self.assertEqual(manifest['files'][0]['sha256'], hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertFalse(manifest['files'][0]['modified_from_head'])
        self.assertEqual(manifest['unselected_tracked_entry_count'], 1)
        self.assertFalse(manifest['tests_executed'])
        self.assertFalse(result['independently_accepted'])
        self.assertFalse(result['enqueued'])
        self.assertEqual(spec['max_runs'], 1)
        self.assertEqual(spec['max_attempts'], 3)
        self.assertEqual(spec['attempt_timeout_seconds'], 300)
        self.assertEqual(result['input_bytes'], sum((self.output / name).stat().st_size for name in spec['task']['input_files']))
        self.assertEqual(result['max_input_bytes'], audit.MAX_TOTAL)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o700)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in self.output.rglob('*') if p.is_file()))

    def test_uncommitted_content_is_explicit_and_snapshot_stays_frozen(self):
        path = self.repo / 'lib/example.py'
        path.write_text('changed source\n')
        self.prepare()
        manifest = json.loads((self.output / 'audit-scope.json').read_text())
        self.assertTrue(manifest['files'][0]['modified_from_head'])
        path.write_text('later source\n')
        self.assertEqual((self.output / 'source/lib/example.py').read_text(), 'changed source\n')

    def test_rejects_untracked_traversal_secret_runtime_and_duplicate_paths(self):
        names = ['new.py', '../outside', './README.md', '.env.local', 'secrets/token.txt',
                 '.state/report.txt', 'private.pem', 'credentials.json', '.npmrc']
        for name in names:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.prepare(files=[name])
            self.assert_no_output()
        with self.assertRaises(ValueError):
            self.prepare(files=['README.md', 'README.md'])
        self.assert_no_output()

    def test_rejects_nonregular_and_symlink_inputs(self):
        source = self.repo / 'lib/example.py'
        source.unlink()
        source.symlink_to(self.repo / 'README.md')
        with self.assertRaises(ValueError):
            self.prepare()
        self.assert_no_output()
        source.unlink()
        os.mkfifo(source)
        with self.assertRaises(ValueError):
            self.prepare()
        self.assert_no_output()

    def test_size_and_text_limits_fail_before_output(self):
        source = self.repo / 'lib/example.py'
        for raw in (b'x' * (audit.MAX_FILE + 1), b'\xff', b'\x00'):
            with self.subTest(size=len(raw)):
                source.write_bytes(raw)
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assert_no_output()
        source.write_text('small')
        with mock.patch.object(audit, 'MAX_TOTAL', 16):
            with self.assertRaises(audit.InputBudgetExceeded):
                self.prepare(max_input_bytes=16)
        self.assert_no_output()

    def test_input_budget_accepts_exact_total_and_rejects_one_byte_less(self):
        baseline = self.base / 'baseline'
        measured = self.prepare(output=baseline)
        budget = measured['input_bytes']
        with self.assertRaises(audit.InputBudgetExceeded) as caught:
            self.prepare(max_input_bytes=budget - 1)
        self.assertEqual(caught.exception.input_bytes, budget)
        self.assertEqual(caught.exception.max_input_bytes, budget - 1)
        self.assert_no_output()

        result = self.prepare(max_input_bytes=budget)
        self.assertEqual(result['input_bytes'], budget)
        self.assertEqual(result['max_input_bytes'], budget)
        spec = json.loads((self.output / 'schedule.json').read_text())
        for name in spec['task']['input_files']:
            self.assertEqual((self.output / name).read_bytes(), (baseline / name).read_bytes())

    def test_input_budget_includes_actual_manifest_bytes(self):
        source_bytes = (self.repo / 'lib/example.py').stat().st_size
        with self.assertRaises(audit.InputBudgetExceeded) as caught:
            self.prepare(max_input_bytes=source_bytes)
        self.assertGreater(caught.exception.input_bytes, source_bytes)
        self.assert_no_output()

    def test_input_budget_includes_copied_report_and_its_manifest_metadata(self):
        without_report = self.prepare(output=self.base / 'without-report')['input_bytes']
        prior = self.base / 'result.json'
        report = {'outcome': 'succeeded', 'summary': 'PRIVATE_REPORT_CANARY',
                  'evidence': ['a source reference'], 'changes': [], 'blockers': []}
        prior.write_text(json.dumps({'worker_report': report, 'nonce': 'WRAPPER_CANARY'}))
        with self.assertRaises(audit.InputBudgetExceeded) as caught:
            self.prepare(review_report=prior, max_input_bytes=without_report)
        self.assert_no_output()
        self.assertNotIn('PRIVATE_REPORT_CANARY', str(caught.exception))
        self.assertNotIn('WRAPPER_CANARY', str(caught.exception))
        measured = self.prepare(output=self.base / 'with-report', review_report=prior)
        self.assertEqual(caught.exception.input_bytes, measured['input_bytes'])
        self.assertGreater(measured['input_bytes'], without_report)
        result = self.prepare(review_report=prior, max_input_bytes=measured['input_bytes'])
        self.assertEqual(result['input_bytes'], measured['input_bytes'])

    def test_input_budget_counts_utf8_bytes_not_characters(self):
        source = self.repo / 'lib/example.py'
        source.write_text('label = "電力 и мощность"\n', encoding='utf-8')
        baseline = self.base / 'unicode-baseline'
        measured = self.prepare(output=baseline)
        spec = json.loads((baseline / 'schedule.json').read_text())
        characters = sum(len((baseline / name).read_text(encoding='utf-8'))
                         for name in spec['task']['input_files'])
        self.assertLess(characters, measured['input_bytes'])
        with self.assertRaises(audit.InputBudgetExceeded) as caught:
            self.prepare(max_input_bytes=characters)
        self.assertEqual(caught.exception.input_bytes, measured['input_bytes'])
        self.assert_no_output()

    def test_invalid_input_budget_rejected_before_git_or_output(self):
        for invalid in (True, False, 0, -1, 1.0, float('nan'), '8192', None, audit.MAX_TOTAL + 1):
            with self.subTest(budget=invalid), mock.patch.object(audit, '_git') as git:
                with self.assertRaisesRegex(ValueError, 'max_input_bytes must be an integer'):
                    self.prepare(max_input_bytes=invalid)
                git.assert_not_called()
                self.assert_no_output()

    def test_cli_input_budget_reports_safe_numeric_error_without_partial_output(self):
        script = Path(__file__).resolve().parents[1] / 'bin/harness-source-audit'
        process = subprocess.run([sys.executable, str(script), 'prepare', '--repo', str(self.repo),
                                  '--file', 'lib/example.py', '--output', str(self.output),
                                  '--model', 'north', '--max-input-bytes', '1'],
                                 text=True, capture_output=True, timeout=10)
        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stdout, '')
        self.assertRegex(process.stderr, r'Audit inputs need \d+ UTF-8 bytes; limit is 1\.')
        self.assertNotIn('def answer', process.stderr)
        self.assertNotIn(str(self.repo), process.stderr)
        self.assert_no_output()

    def test_report_only_copy_removes_wrapper_secrets_and_remains_untrusted(self):
        report = {'outcome': 'succeeded', 'summary': 'Possible bug', 'evidence': ['source reference'],
                  'changes': [], 'blockers': []}
        prior = self.base / 'result.json'
        prior.write_text(json.dumps({'worker_report': report, 'nonce': 'DO_NOT_COPY', 'environment': {'key': 'PRIVATE'}}))
        original = prior.read_bytes()
        self.prepare(review_report=prior)
        snapshot = (self.output / 'prior-report.json').read_text()
        self.assertNotIn('DO_NOT_COPY', snapshot)
        self.assertNotIn('PRIVATE', snapshot)
        self.assertEqual(json.loads(snapshot)['untrusted_prior_report'], report)
        self.assertFalse(json.loads(snapshot)['independently_accepted'])
        self.assertEqual(original, prior.read_bytes())
        spec = json.loads((self.output / 'schedule.json').read_text())
        self.assertIn('supported, contradicted or unresolved', spec['task']['prompt'])

    def test_rejects_invalid_oversized_symlink_or_nonjson_report(self):
        prior = self.base / 'result.json'
        for raw in (b'{}', b'[]', b'x' * (audit.MAX_REPORT + 1)):
            prior.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.prepare(review_report=prior)
            self.assert_no_output()
        linked = self.base / 'linked.json'
        linked.symlink_to(prior)
        for path in (linked, self.repo / 'README.md'):
            with self.assertRaises(ValueError):
                self.prepare(review_report=path)
            self.assert_no_output()

    def test_head_change_aborts_before_write(self):
        original = audit._git
        count = 0
        def changed(root, *args, **kwargs):
            nonlocal count
            if args == ('rev-parse', '--verify', 'HEAD^{commit}'):
                count += 1
                if count == 2:
                    return b'changed\n'
            return original(root, *args, **kwargs)
        with mock.patch.object(audit, '_git', side_effect=changed), self.assertRaises(ValueError):
            self.prepare()
        self.assert_no_output()

    def test_git_environment_cannot_redirect_repository(self):
        with mock.patch.dict(os.environ, {'GIT_DIR': str(self.base / 'missing'), 'GIT_WORK_TREE': str(self.base)}):
            self.prepare()

    def test_replacement_refs_cannot_change_head_source_identity(self):
        original = self.git('rev-parse', 'HEAD').decode().strip()
        self.track('replacement-only.py', b'not present in original HEAD\n')
        self.commit()
        replacement = self.git('rev-parse', 'HEAD').decode().strip()
        self.git('replace', original, replacement)
        self.git('update-ref', 'HEAD', original)
        with self.assertRaises(ValueError):
            self.prepare(files=['replacement-only.py'])
        self.assert_no_output()

    def test_git_output_limit_aborts_before_publication(self):
        with mock.patch.object(audit, 'MAX_GIT_OUTPUT', 4), self.assertRaises(ValueError):
            self.prepare()
        self.assert_no_output()

    def test_invalid_model_or_too_many_inputs_fail_before_write(self):
        for kwargs in ({'models': []}, {'backend': 'other'}, {'files': ['README.md'] * 32}):
            with self.assertRaises(ValueError):
                self.prepare(**kwargs)
            self.assert_no_output()

    def test_worker_guard_and_existing_output_preserved(self):
        with mock.patch.dict(os.environ, {'HARNESS_RUN_DIR': '/worker'}), self.assertRaises(ValueError):
            self.prepare()
        self.assert_no_output()
        self.output.mkdir()
        sentinel = self.output / 'sentinel'
        sentinel.write_text('preserve')
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(sentinel.read_text(), 'preserve')

    def test_native_route_needs_no_fcc_tools(self):
        self.prepare(backend='claude-native', models=['sonnet', 'haiku'])
        spec = json.loads((self.output / 'schedule.json').read_text())
        self.assertEqual(spec['models'], [{'backend': 'claude-native', 'model': name, 'auth': 'subscription'} for name in ('sonnet', 'haiku')])


if __name__ == '__main__':
    unittest.main()
