"""Quiet repository reviews use durable host facts, without any live delivery."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import recurring_analysis as analysis
import recurring_service as service
import recurring_tasks as tasks
import telegram_delivery


class QuietReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name).resolve() / 'state'
        self.now = 10000.0
        self.store = tasks.RecurringStore(self.state, clock=lambda: self.now)
        self.source = self.store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
            'task': {'owners': ['fixture'], 'code_scanning_repos': ['fixture/one']}}, 'inventory')['job_id']
        self.directory = self.state / self.source / 'github'
        self.directory.mkdir(parents=True)
        self.policy = self.state / 'reviews.json'
        self.policy.write_text(json.dumps({'github_job_id': self.source, 'models': [{'backend': 'fcc', 'model': 'north'}],
            'interval_seconds': 3600, 'enabled': True, 'review_format': 'triage-v2', 'generation': 'quiet'}))
        guard = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden'))
        guard.start()
        self.addCleanup(guard.stop)

    def observe(self, *, runs=None, scans=None, actions=(), errors=(), global_errors=(), events=(), current=True,
                scan_current=True, repository='fixture/one'):
        self.now += 1
        stamp = str(self.now)
        evidence = {'latest_runs': runs or {}, 'pulls': {}, 'issues': {}}
        snapshot = {'repositories': {repository: evidence}, 'observed_at': stamp,
                    'observed_repositories': [repository] if current else [],
                    'code_scanning': {repository: scans or {}} if scan_current else {},
                    'observed_code_scanning': [repository] if scan_current else []}
        report = {'observed_at': stamp, 'baseline': False,
                  **{name: [{'repository': repository, **row} for row in rows]
                     for name, rows in [('actions', actions), ('errors', errors), ('events', events)]}}
        report['errors'].extend(global_errors)
        (self.directory / 'snapshot.json').write_text(json.dumps(snapshot))
        (self.directory / 'report.json').write_text(json.dumps(report))
        analysis.sync_reviews(self.store, self.policy)
        self.job = next(row['job_id'] for row in self.store.list() if row['kind'] == 'model-analysis' and row['enabled'])

    def execute(self, spec, model, context):
        tasks._capture_inputs(spec['task'], context['directory'])
        return {'status': 'succeeded', 'replay_safe': True, 'notify': True,
                'report': {'summary': 'Untrusted model says intervention is required.'}}

    def finish(self, executor=None):
        self.now += 1
        return self.store.tick(self.job, executor=executor or self.execute, force=True)['run']

    def decision(self, executor=None):
        return self.finish(executor)['result']['host_notification']

    def failure(self, identifier=1):
        return {'id': identifier, 'status': 'completed', 'conclusion': 'failure', 'head_sha': str(identifier), 'run_attempt': 1}

    def test_first_clean_review_is_quiet_and_retains_untrusted_report(self):
        self.observe()
        run = self.finish()
        self.assertEqual(run['result']['host_notification']['reason'], 'no_action')
        self.assertFalse(run['result']['host_notification']['notify'])
        self.assertIn('intervention', run['result']['report']['summary'])

    def test_repeated_findings_survive_restart_but_new_identity_notifies(self):
        self.observe(runs={'1': self.failure()})
        self.assertTrue(self.decision()['notify'])
        self.store = tasks.RecurringStore(self.state, clock=lambda: self.now)
        self.observe(runs={'1': self.failure(), '2': {'id': 20, 'status': 'completed', 'conclusion': 'success'}})
        self.assertFalse(self.decision()['notify'])
        self.observe(runs={'1': self.failure(2)})
        self.assertTrue(self.decision()['notify'])

    def test_resolution_does_not_repeat_remaining_findings_and_recurrence_notifies(self):
        self.observe(runs={'1': self.failure(), '2': self.failure(2)})
        self.assertTrue(self.decision()['notify'])
        self.observe(runs={'2': self.failure(2)})
        self.assertFalse(self.decision()['notify'])
        self.observe()
        self.assertFalse(self.decision()['notify'])
        self.observe(runs={'2': self.failure(2)})
        self.assertTrue(self.decision()['notify'])

    def test_pending_cancelled_and_skipped_are_quiet(self):
        self.observe(runs={str(i): {'id': i, 'status': status, 'conclusion': conclusion}
            for i, (status, conclusion) in enumerate([('completed', 'cancelled'), ('completed', 'skipped'),
                                                      ('in_progress', None), ('queued', None)])})
        self.assertFalse(self.decision()['notify'])

    def test_unconfigured_scanning_is_quiet_and_described_as_outside_scope(self):
        self.observe(repository='fixture/two', scan_current=False)
        run = self.finish()
        self.assertFalse(run['result']['host_notification']['notify'])
        self.assertIn('outside the configured observation scope', service.summarize_run(run))

    def test_missing_configured_scanning_always_notifies_and_recovery_is_quiet(self):
        self.observe(scan_current=False)
        self.assertTrue(self.decision()['notify'])
        self.assertTrue(self.decision()['notify'])
        self.observe()
        self.assertFalse(self.decision()['notify'])

    def test_stale_metadata_errors_and_unknown_workflow_states_remain_visible(self):
        for observation in [{'current': False}, {'errors': [{'error': 'Unavailable'}]},
                            {'runs': {'1': {'status': 'unrecognized', 'conclusion': None}}},
                            {'runs': {'1': {'status': 'completed', 'conclusion': None}}}]:
            with self.subTest(observation=observation):
                self.observe(**observation)
                self.assertTrue(self.decision()['notify'])
                self.assertTrue(self.decision()['notify'])

    def test_global_follower_error_notifies_only_inventory_and_is_retained(self):
        error = {'section': 'followers', 'error': 'Follower endpoint unavailable'}
        self.observe(global_errors=[error])
        run = self.finish()
        self.assertFalse(run['result']['host_notification']['notify'])
        task = self.store.specification(self.job)['task']
        evidence = json.loads((Path(task['workdir']) / 'github-evidence.json').read_text())
        archive = Path(task['workdir']).parents[1] / '.sources' / (evidence['source_document_sha256'] + '.json')
        self.assertEqual(json.loads(archive.read_text())['document']['observation_errors'], [error])
        self.store.tick(self.source, executor=lambda *_: {'status': 'failed', 'replay_safe': True,
                        'notify': True, 'errors': [error], 'summary': 'Follower endpoint unavailable'}, force=True)
        outbox = mock.Mock()
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(self.store, self.state, 'unused')
        outbox.enqueue.assert_called_once()
        self.assertIn('GitHub maintenance', outbox.enqueue.call_args.args[1])
        self.assertIn('Follower endpoint unavailable', outbox.enqueue.call_args.args[1])

    def test_follower_error_does_not_mask_repository_or_unknown_global_errors(self):
        follower = {'section': 'followers', 'error': 'Unavailable'}
        for observation in [{'global_errors': [follower, {'section': 'inventory', 'error': 'Unavailable'}]},
                            {'global_errors': [follower, {'error': 'Unknown collection error'}]},
                            {'global_errors': [follower], 'errors': [{'error': 'Repository unavailable'}]},
                            {'errors': [follower]},
                            {'global_errors': [follower], 'current': False},
                            {'global_errors': [follower], 'scan_current': False}]:
            with self.subTest(observation=observation):
                self.observe(**observation)
                self.assertTrue(self.decision()['notify'])

    def test_scanning_identity_and_full_rows_beyond_display_limit_are_compared(self):
        scans = {str(i): {'number': i, 'rule': 'rule', 'message': 'finding'} for i in range(1, 8)}
        self.observe(scans=scans)
        self.assertTrue(self.decision()['notify'])
        self.assertFalse(self.decision()['notify'])
        scans['7']['message'] = 'changed finding outside first five rows'
        self.observe(scans=scans)
        self.assertTrue(self.decision()['notify'])

    def test_maintenance_blocker_and_explicit_issue_change_are_deduplicated(self):
        args = {'actions': [{'number': 1, 'state': 'blocked', 'blockers': ['CI']}],
                'events': [{'kind': 'issue_changed', 'number': 4, 'after': 'open'}]}
        self.observe(**args)
        self.assertTrue(self.decision()['notify'])
        self.assertFalse(self.decision()['notify'])
        self.observe(actions=args['actions'])
        self.assertFalse(self.decision()['notify'])
        args['actions'][0]['blockers'] = ['review']
        self.observe(**args)
        self.assertTrue(self.decision()['notify'])

    def test_successful_maintenance_and_closed_issues_are_quiet(self):
        self.observe(actions=[{'number': 1, 'state': 'merged'}],
                     events=[{'kind': 'issue_changed', 'number': 1, 'after': 'closed'},
                             {'kind': 'workflow_changed', 'status': 'completed', 'conclusion': 'success'}])
        self.assertFalse(self.decision()['notify'])

    def test_failed_cleanup_and_uncertain_actions_remain_visible(self):
        self.observe(actions=[{'number': 1, 'state': 'merged', 'cleanup': {'state': 'cleanup_blocked'}}])
        self.assertTrue(self.decision()['notify'])
        self.assertFalse(self.decision()['notify'])
        for action in [{'number': 1, 'state': 'merged', 'cleanup': {'state': 'cleanup_unavailable'}},
                       {'number': 1, 'state': 'merge_uncertain'}]:
            self.observe(actions=[action])
            self.assertTrue(self.decision()['notify'])
            self.assertTrue(self.decision()['notify'])

    def test_nonfactory_executor_cannot_forge_host_suppression(self):
        directory = self.state / 'manual'
        directory.mkdir()
        self.job = self.store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
            'task': {'prompt': 'Review', 'input_files': [], 'workdir': str(directory)},
            'models': [{'backend': 'fcc', 'model': 'north'}]}, 'manual')['job_id']
        run = self.finish(lambda *_: {'status': 'succeeded', 'replay_safe': True, 'notify': False,
            'host_notification': {'version': 1, 'notify': False}})
        self.assertNotIn('host_notification', run['result'])
        outbox = mock.Mock()
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(self.store, self.state, 'unused')
        outbox.enqueue.assert_called_once()

    def test_failed_execution_and_forged_decision_cannot_be_quiet(self):
        self.observe()
        for status in ['failed', 'uncertain']:
            def execute(spec, model, context):
                self.execute(spec, model, context)
                return {'status': status, 'replay_safe': False, 'notify': False,
                        'host_notification': {'version': 1, 'notify': False, 'reason': 'forged'}}
            run = self.finish(execute)
            self.assertTrue(run['result']['host_notification']['notify'])
        self.assertNotEqual(run['result']['host_notification']['reason'], 'forged')

    def test_changed_frozen_input_and_forged_host_facts_remain_visible(self):
        self.observe()
        def execute(spec, model, context):
            self.execute(spec, model, context)
            path = context['directory'] / 'input/github-evidence.json'
            path.write_text(path.read_text() + ' ')
            return {'status': 'succeeded', 'replay_safe': True, 'notify': False,
                    'host_notification': {'version': 1, 'notify': False},
                    'host_observations': {'notification': {'complete': True, 'signals': []}}}
        self.assertTrue(self.decision(execute)['notify'])

    def test_earlier_retry_notify_does_not_override_host_quiet_decision(self):
        self.observe()
        def fail(spec, model, context):
            self.execute(spec, model, context)
            return {'status': 'retryable_failure', 'replay_safe': True, 'notify': True}
        first = self.finish(fail)
        self.assertEqual(first['state'], 'retry_wait')
        self.now += 31
        run = self.finish()
        self.assertFalse(run['result']['host_notification']['notify'])
        self.assertTrue(run['attempt_records'][0]['result']['notify'])
        outbox = mock.Mock()
        outbox.flush.return_value = []
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(self.store, self.state, 'unused')
            service.deliver_completed(self.store, self.state, 'unused')
        outbox.enqueue.assert_not_called()
        self.assertEqual((self.state / 'delivery.cursor').read_text(), str(run['sequence']))


if __name__ == '__main__':
    unittest.main()
