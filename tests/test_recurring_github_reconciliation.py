"""Read-only GitHub recovery records a stop receipt, never replays an occurrence."""
from contextlib import closing, redirect_stdout
import copy
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import github_maintenance
import recurring_tasks as scheduler


class GitHubReadOnlyReconciliationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.clock = mock.Mock(return_value=10000.0)
        self.store = scheduler.RecurringStore(self.base / 'state', clock=self.clock)
        self.note = self.base / 'stop.txt'
        self.note.write_text('Operator verified the collector and its gh children stopped; all recorded actions are empty.\n')
        self.note.chmod(0o600)
        self.enterContext(mock.patch.object(github_maintenance.GitHubClient, 'request', side_effect=AssertionError('No GitHub requests')))
        self.enterContext(mock.patch.object(subprocess, 'run', side_effect=AssertionError('No commands')))
        self.enterContext(mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('No processes')))
        self.enterContext(mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')))

    def fixture(self, *, key='fixture', task=None, result=None, **changes):
        spec = {'kind': 'github-maintenance', 'interval_seconds': 60,
                'task': {'owners': ['fixture'], 'apply_renovate': False,
                         'auto_review_pins': False, 'cleanup_merged_branches': False}}
        if task is not None: spec['task'] = task
        spec.update(changes)
        job = self.store.create(spec, key)['job_id']
        outcome = result if result is not None else {'status': 'uncertain', 'replay_safe': False, 'reason': 'interrupted_attempt'}
        run = self.store.tick(job, executor=lambda *_: copy.deepcopy(outcome))['run']['run_id']
        return job, run

    def history(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            return {table: db.execute('SELECT * FROM ' + table + ' ORDER BY rowid').fetchall()
                    for table in ('runs', 'attempts', 'completions', 'sqlite_sequence')}

    def reconcile(self, job, run, **kwargs):
        return self.store.reconcile_github_readonly(job, run, self.note, workers_stopped=True, **kwargs)

    def test_records_receipt_preserves_history_and_never_dispatches_or_resumes(self):
        job, run = self.fixture(); before = self.history(); spec = self.store.specification(job)
        with mock.patch.object(self.store, 'tick', side_effect=AssertionError('No replay')), \
             mock.patch.object(self.store, 'resume', side_effect=AssertionError('No automatic resume')):
            value = self.reconcile(job, run)
        self.assertEqual(value['state'], 'scheduled'); self.assertFalse(value['enabled'])
        self.assertFalse(value['independently_accepted']); self.assertEqual(value['run']['state'], 'uncertain')
        self.assertEqual(value['run']['reconciliation']['evidence_sha256'], hashlib.sha256(self.note.read_bytes()).hexdigest())
        self.assertEqual(value['run']['reconciliation']['evidence'], self.note.read_text())
        self.assertEqual(self.history(), before); self.assertEqual(self.store.specification(job), spec)
        self.assertFalse(self.store.tick(job, executor=lambda *_: self.fail('Paused job executed'))['dispatched'])

    def test_same_evidence_is_idempotent_and_conflicting_evidence_is_rejected(self):
        job, run = self.fixture(); self.reconcile(job, run); before = self.store.status(job)
        self.clock.return_value += 100
        self.assertEqual(self.reconcile(job, run), before)
        self.note.write_text('A different explanation cannot replace the receipt.\n')
        with self.assertRaisesRegex(ValueError, 'cannot be replaced'): self.reconcile(job, run)
        self.assertEqual(self.store.status(job), before)

    def test_each_mutation_permission_rejected_even_if_other_flags_are_false(self):
        for flag in ('apply_renovate', 'auto_review_pins', 'cleanup_merged_branches'):
            with self.subTest(flag=flag):
                task = {'owners': ['fixture'], 'apply_renovate': False, 'auto_review_pins': False,
                        'cleanup_merged_branches': False, flag: True}
                job, run = self.fixture(key=flag, task=task); before = self.history()
                with self.assertRaisesRegex(ValueError, 'mutation permissions'): self.reconcile(job, run)
                self.assertEqual(self.history(), before); self.assertEqual(self.store.status(job)['state'], 'uncertain')

    def test_actual_github_validation_rejects_invalid_boolean_and_unknown_policy(self):
        for index, task in enumerate(({'owners': ['fixture'], 'apply_renovate': 0},
                                       {'owners': ['fixture'], 'unrecognized_option': False})):
            with self.subTest(task=task):
                job, run = self.fixture(key='invalid' + str(index), task=task)
                with self.assertRaises(ValueError): self.reconcile(job, run)
                self.assertIsNone(self.store.status(job)['run']['reconciliation'])

    def test_omitted_flags_use_actual_readonly_defaults(self):
        job, run = self.fixture(task={'owners': ['fixture']})
        self.assertFalse(self.reconcile(job, run)['enabled'])
        self.assertEqual(self.store.specification(job)['task'], {'owners': ['fixture']})

    def test_wrong_job_occurrence_and_nonuncertain_state_rejected(self):
        job, run = self.fixture(); other, other_run = self.fixture(key='other')
        for identifier, occurrence in ((job, other_run), (other, run), ('schedule-' + '0' * 32, run),
                                       (job, 'not-an-occurrence')):
            with self.subTest(identifier=identifier, occurrence=occurrence):
                with self.assertRaises(ValueError): self.reconcile(identifier, occurrence)
        success, completed = self.fixture(key='success', result={'status': 'succeeded', 'replay_safe': True})
        with self.assertRaisesRegex(ValueError, 'Only uncertain'): self.reconcile(success, completed)

    def test_model_kind_is_not_accepted_by_github_recovery(self):
        job, run = self.fixture(kind='model-analysis', task={'prompt': 'Synthetic task', 'workdir': str(self.base), 'input_files': []},
                                models=[{'backend': 'fcc', 'model': 'omni'}])
        with self.assertRaisesRegex(ValueError, 'GitHub'): self.reconcile(job, run)

    def test_explicit_stop_confirmation_and_private_evidence_required(self):
        job, run = self.fixture()
        with self.assertRaisesRegex(ValueError, 'Explicit verification'):
            self.store.reconcile_github_readonly(job, run, self.note)
        self.note.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'private owned'): self.reconcile(job, run)
        self.note.chmod(0o600); link = self.base / 'linked-note'; link.symlink_to(self.note)
        with self.assertRaises(OSError): self.store.reconcile_github_readonly(job, run, link, workers_stopped=True)
        self.assertIsNone(self.store.status(job)['run']['reconciliation'])

    def test_live_execution_lease_blocks_reconciliation(self):
        job, run = self.fixture()
        with (self.store.state_dir / 'execution.lock').open('r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, 'active schedule work'): self.reconcile(job, run)
        self.assertEqual(self.store.status(job)['state'], 'uncertain')

    def test_active_occurrence_marker_blocks_even_with_free_lease(self):
        job, run = self.fixture()
        with self.store._db() as db: db.execute('UPDATE jobs SET active_run=? WHERE job_id=?', (run, job))
        with self.assertRaises(ValueError): self.reconcile(job, run)

    def test_other_running_occurrence_blocks_even_with_free_lease(self):
        job, run = self.fixture(); _, other = self.fixture(key='other')
        with self.store._db() as db: db.execute("UPDATE runs SET state='running' WHERE run_id=?", (other,))
        with self.assertRaisesRegex(ValueError, 'active schedule work'): self.reconcile(job, run)

    def test_other_active_job_marker_blocks_even_with_free_lease(self):
        job, run = self.fixture(); other_job, other_run = self.fixture(key='other')
        with self.store._db() as db:
            db.execute('UPDATE jobs SET active_run=? WHERE job_id=?', (other_run, other_job))
        with self.assertRaisesRegex(ValueError, 'active schedule work'): self.reconcile(job, run)

    def test_disabled_retry_wait_pair_is_dormant_and_history_is_unchanged(self):
        job, run = self.fixture()
        dormant, _ = self.fixture(key='dormant', result={'status': 'retryable_failure', 'replay_safe': True})
        self.store.pause(dormant)
        before = self.history(); dormant_before = self.store.status(dormant)
        self.assertEqual(dormant_before['state'], 'retry_wait')
        self.assertEqual(dormant_before['run']['state'], 'retry_wait')
        self.assertIsNotNone(dormant_before['active_run'])
        value = self.reconcile(job, run)
        self.assertEqual(value['state'], 'scheduled'); self.assertFalse(value['enabled'])
        self.assertEqual(self.history(), before)
        self.assertEqual(self.store.status(dormant), dormant_before)

    def test_enabled_retry_wait_pair_is_not_treated_as_dormant(self):
        job, run = self.fixture()
        self.fixture(key='waiting', result={'status': 'retryable_failure', 'replay_safe': True})
        with self.assertRaisesRegex(ValueError, 'active schedule work'): self.reconcile(job, run)

    def test_retry_wait_reference_must_exist_match_owner_and_both_states(self):
        job, run = self.fixture()
        dormant, retry = self.fixture(key='dormant', result={'status': 'retryable_failure', 'replay_safe': True})
        self.store.pause(dormant)
        cases = (('job-state', 'UPDATE jobs SET state=? WHERE job_id=?', ('scheduled', dormant)),
                 ('run-state', 'UPDATE runs SET state=? WHERE run_id=?', ('uncertain', retry)),
                 ('wrong-owner', 'UPDATE runs SET job_id=? WHERE run_id=?', (job, retry)),
                 ('missing-run', 'UPDATE jobs SET active_run=? WHERE job_id=?', ('occurrence-' + '0' * 32, dormant)))
        for name, statement, values in cases:
            with self.subTest(case=name):
                with self.store._db() as db: db.execute(statement, values)
                with self.assertRaisesRegex(ValueError, 'active schedule work'): self.reconcile(job, run)
                with self.store._db() as db:
                    db.execute("UPDATE jobs SET state='retry_wait',active_run=? WHERE job_id=?", (retry, dormant))
                    db.execute("UPDATE runs SET state='retry_wait',job_id=? WHERE run_id=?", (dormant, retry))

    def test_finite_run_limit_stays_exhausted(self):
        job, run = self.fixture(max_runs=1)
        result = self.reconcile(job, run)
        self.assertEqual(result['state'], 'exhausted'); self.assertFalse(result['enabled'])
        with self.assertRaises(ValueError): self.store.resume(job)

    def test_cli_records_only_explicit_local_receipt(self):
        job, run = self.fixture(); before = self.history()
        with mock.patch.object(scheduler, 'RecurringStore', return_value=self.store), \
             mock.patch.object(self.store, 'tick', side_effect=AssertionError('No replay')), \
             mock.patch.object(self.store, 'resume', side_effect=AssertionError('No auto resume')), \
             redirect_stdout(io.StringIO()) as output:
            code = scheduler.main(['--state-dir', str(self.store.state_dir), 'reconcile-github-readonly', job,
                                   '--occurrence', run, '--evidence-file', str(self.note), '--acknowledge-workers-stopped'])
        self.assertEqual(code, 0); value = json.loads(output.getvalue())
        self.assertFalse(value['enabled']); self.assertFalse(value['independently_accepted'])
        self.assertEqual(self.history(), before)


if __name__ == '__main__':
    unittest.main()
