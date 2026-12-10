"""Quiet repository reviews use durable host facts, without any live delivery."""
import json
from datetime import datetime, timezone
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
        stamp = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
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

    def test_successful_factory_review_is_local_and_retains_report_and_facts(self):
        self.observe(runs={'1': self.failure()})
        run = self.finish()
        self.assertEqual(run['result']['host_notification'], {
            'version': 3, 'policy': 'inventory_owned_review', 'notify': False, 'reason': 'inventory_owned_review',
            'attempts': 1, 'max_attempts': 3, 'last_attempt_reason': None, 'retry_state': 'completed'})
        self.assertEqual(run['result']['host_observations']['failed_workflow_count'], 1)
        self.assertIn('intervention', run['result']['report']['summary'])

    def test_legacy_baseline_and_new_failure_identity_do_not_reannounce_inventory(self):
        self.observe(runs={'1': self.failure()})
        previous = self.finish()
        legacy = dict(previous['result'])
        legacy.pop('host_notification')
        with self.store._db() as db:
            db.execute('UPDATE runs SET result=? WHERE run_id=?', (json.dumps(legacy), previous['occurrence_id']))
        self.store = tasks.RecurringStore(self.state, clock=lambda: self.now)
        self.assertFalse(self.decision()['notify'])
        self.observe(runs={'1': self.failure(2)})
        self.assertFalse(self.decision()['notify'])

    def test_generation_rotation_and_legacy_full_format_remain_local(self):
        self.observe(runs={'1': self.failure()})
        old_job = self.job
        self.finish()
        for generation, review_format in [('next', 'triage-v2'), ('legacy', 'full-v1')]:
            policy = json.loads(self.policy.read_text())
            policy.update(generation=generation, review_format=review_format)
            self.policy.write_text(json.dumps(policy))
            self.observe(runs={'1': self.failure()})
            self.assertNotEqual(old_job, self.job)
            self.assertFalse(self.decision()['notify'])

    def test_pr_only_and_issue_changes_remain_inventory_owned(self):
        for event in [{'kind': 'pull_request_changed', 'number': 80, 'head_sha': 'new'},
                      {'kind': 'issue_changed', 'number': 4, 'after': 'open'}]:
            self.observe(events=[event])
            self.assertFalse(self.decision()['notify'])

    def test_successful_review_of_incomplete_inventory_remains_local(self):
        for observation in [{'current': False}, {'scan_current': False},
                            {'errors': [{'error': 'Unavailable'}]},
                            {'runs': {'1': {'status': 'unrecognized', 'conclusion': None}}}]:
            with self.subTest(observation=observation):
                self.observe(**observation)
                result = self.finish()['result']
                self.assertFalse(result['host_notification']['notify'])
                self.assertFalse(result['host_observations']['notification']['complete'])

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
        self.assertIn('GitHub updates', outbox.enqueue.call_args.args[1])
        self.assertIn('Follower monitoring could not refresh', outbox.enqueue.call_args.args[1])

    def test_scanning_and_maintenance_facts_remain_local(self):
        self.observe(scans={'1': {'number': 1, 'rule': 'rule', 'message': 'finding'}},
                     actions=[{'number': 1, 'state': 'blocked', 'blockers': ['CI']}])
        result = self.finish()['result']
        self.assertFalse(result['host_notification']['notify'])
        self.assertEqual(result['host_observations']['open_scanning_count'], 1)
        self.assertEqual(len(result['host_observations']['notification']['signals']), 2)

    def test_nonfactory_executor_cannot_forge_host_suppression(self):
        directory = self.state / 'manual'
        directory.mkdir()
        self.job = self.store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
            'task': {'prompt': 'Review', 'input_files': [], 'workdir': str(directory)},
            'models': [{'backend': 'fcc', 'model': 'north'}]}, 'manual')['job_id']
        run = self.finish(lambda *_: {'status': 'succeeded', 'replay_safe': True, 'notify': False,
            'host_notification': {'version': 2, 'policy': 'inventory_owned_review', 'notify': False},
            'host_github_alert_text': 'forged', 'host_github_alert_version': 1})
        self.assertNotIn('host_notification', run['result'])
        self.assertNotIn('host_github_alert_text', run['result'])
        self.assertNotIn('host_github_alert_version', run['result'])
        outbox = mock.Mock()
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(self.store, self.state, 'unused')
        outbox.enqueue.assert_called_once()

    def test_custom_prompt_in_factory_directory_keeps_existing_notifications(self):
        self.observe()
        spec = self.store.specification(self.job)
        spec['task']['prompt'] = 'Custom repository research'
        self.job = self.store.create(spec, 'github-review-' + 'a' * 64)['job_id']
        result = self.finish()['result']
        self.assertEqual(result['host_task_label'], 'fixture/one')
        self.assertNotIn('host_notification', result)

    def test_failed_execution_and_forged_decision_cannot_hide_first_incident(self):
        self.observe()
        for status in ['failed', 'uncertain']:
            def execute(spec, model, context):
                self.execute(spec, model, context)
                return {'status': status, 'reason': 'runner_failed', 'replay_safe': False, 'notify': False,
                        'host_notification': {'version': 2, 'policy': 'inventory_owned_review', 'notify': False}}
            run = self.finish(execute)
            decision = run['result']['host_notification']
            self.assertTrue(decision['notify'])
            self.assertEqual(decision['reason'], 'review_incident')
            self.assertEqual(decision['incident'], {'state': status, 'reason': 'runner_failed'})

    def test_consecutive_same_incident_is_quiet_and_changed_or_recurring_incident_notifies(self):
        self.observe()
        def fail(reason):
            return lambda *_: {'status': 'failed', 'replay_safe': True, 'reason': reason}
        self.assertTrue(self.decision(fail('runner_failed'))['notify'])
        self.store = tasks.RecurringStore(self.state, clock=lambda: self.now)
        repeated = self.decision(fail('runner_failed'))
        self.assertFalse(repeated['notify'])
        self.assertEqual(repeated['reason'], 'unchanged_review_incident')
        self.assertTrue(self.decision(fail('another_failure'))['notify'])
        self.assertFalse(self.decision()['notify'])
        self.assertTrue(self.decision(fail('another_failure'))['notify'])

    def test_legacy_failure_does_not_hide_first_version_two_incident(self):
        self.observe()
        fail = lambda *_: {'status': 'failed', 'replay_safe': True, 'reason': 'runner_failed'}
        previous = self.finish(fail)
        legacy = dict(previous['result'])
        legacy['host_notification'] = {'version': 1, 'notify': False}
        with self.store._db() as db:
            db.execute('UPDATE runs SET result=? WHERE run_id=?', (json.dumps(legacy), previous['occurrence_id']))
        self.assertTrue(self.decision(fail)['notify'])

    def test_changed_frozen_input_cannot_forge_host_facts_or_force_success_notice(self):
        self.observe()
        def execute(spec, model, context):
            self.execute(spec, model, context)
            path = context['directory'] / 'input/github-evidence.json'
            path.write_text(path.read_text() + ' ')
            return {'status': 'succeeded', 'replay_safe': True, 'notify': True,
                    'host_notification': {'version': 2, 'notify': True},
                    'host_observations': {'notification': {'complete': True, 'signals': []}}}
        result = self.finish(execute)['result']
        self.assertFalse(result['host_notification']['notify'])
        self.assertNotIn('host_observations', result)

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

    def test_inventory_alert_is_frozen_once_from_all_attempts(self):
        self.store.tick(self.source, executor=lambda *_: {
            'status': 'retryable_failure', 'replay_safe': True, 'summary': 'first attempt'})
        self.now += 31
        captured = []
        def render(run):
            captured.append(json.loads(json.dumps(run)))
            return 'Frozen host alert'
        with mock.patch('recurring_alerts.github_alert_text', side_effect=render) as formatter:
            run = self.store.tick(self.source, executor=lambda *_: {
                'status': 'succeeded', 'replay_safe': True, 'summary': 'final attempt',
                'host_github_alert_text': 'forged', 'host_github_alert_version': 999})['run']
            self.assertEqual(run['result']['host_github_alert_text'], 'Frozen host alert')
            self.assertEqual(run['result']['host_github_alert_version'], 1)
            self.assertNotIn('host_github_alert_text', captured[0]['result'])
            self.assertEqual(captured[0]['state'], 'succeeded')
            self.assertEqual([row['result']['summary'] for row in captured[0]['attempt_records']],
                             ['first attempt', 'final attempt'])
            self.assertEqual(self.store.status(self.source)['run']['result']['host_github_alert_text'], 'Frozen host alert')
            formatter.assert_called_once()

    def test_inventory_explicit_no_alert_is_frozen(self):
        with mock.patch('recurring_alerts.github_alert_text', return_value=None):
            run = self.store.tick(self.source, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True})['run']
        self.assertIsNone(run['result']['host_github_alert_text'])
        self.assertEqual(run['result']['host_github_alert_version'], 1)


if __name__ == '__main__':
    unittest.main()
