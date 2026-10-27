"""Inventory outages defer model work and produce one durable actionable notice."""
import copy
import fcntl
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import recurring_analysis as analysis
import recurring_review_alerts as alerts
import recurring_service as service
import recurring_tasks as tasks
import telegram_delivery
import test_recurring_notifications as review_fixtures
import test_recurring_analysis as source_fixtures


SOURCE = 'schedule-' + '1' * 32
MODEL = 'schedule-' + '2' * 32


def blocked(reason='inventory_expired'):
    return {'state': 'source_blocked', 'source_job_id': SOURCE,
            'reason': reason, 'excluded_job_ids': [MODEL]}


class PrivateStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.state = self.root / "scheduler's state"
        self.state.mkdir(mode=0o700)
        self.now = 10000.0
        guard = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden'))
        guard.start()
        self.addCleanup(guard.stop)

    def journal(self):
        return alerts.SourceAlertJournal(self.state / 'review-alerts', clock=lambda: self.now)


class SourceEpisodeTests(PrivateStateTests):
    def test_pending_reservation_freezes_key_and_bytes_across_restart(self):
        first = self.journal().observe(blocked(), lambda: 'Original actionable notice')
        self.now += 1000000
        changed = {**blocked(), 'source_observed_at': 'different unrendered timestamp'}
        with mock.patch.object(alerts, 'source_notice', side_effect=AssertionError('must not regenerate')):
            repeated = self.journal().observe(changed, lambda: alerts.source_notice(changed, self.root, self.state))
        self.assertEqual(repeated, first)
        self.assertEqual(repeated['notice_key'], 'source:' + SOURCE + ':1')
        self.assertEqual(repeated['notice_text'], 'Original actionable notice')
        self.assertIsNone(repeated['handed_off_at'])

    def test_same_reason_is_quiet_indefinitely_until_a_healthy_observation(self):
        journal = self.journal()
        first = journal.observe(blocked(), lambda: 'First notice')
        journal.mark_source_enqueued(first['notice_key'])
        self.now += 60 * 60 * 24 * 365
        forbidden = mock.Mock(side_effect=AssertionError('must remain quiet'))
        self.assertIsNone(self.journal().observe(blocked(), forbidden))
        self.assertIsNone(self.journal().observe({'state': 'synchronized', 'source_job_id': SOURCE}, forbidden))
        fresh = self.journal().observe(blocked(), lambda: 'New outage')
        self.assertNotEqual(fresh['notice_key'], first['notice_key'])
        self.assertEqual(fresh['notice_text'], 'New outage')
        forbidden.assert_not_called()

    def test_changed_reason_and_other_source_have_distinct_keys(self):
        first = self.journal().observe(blocked(), lambda: 'Expired')
        self.journal().mark_source_enqueued(first['notice_key'])
        second = self.journal().observe(blocked('source_uncertain'), lambda: 'Uncertain')
        other = self.journal().observe({**blocked(), 'source_job_id': MODEL}, lambda: 'Another source')
        self.assertEqual(len({r['notice_key'] for r in (first, second, other)}), 3)
        self.assertEqual(second['reason'], 'source_uncertain')

    def test_unknown_and_malformed_health_is_ignored_without_clearing_episode(self):
        first = self.journal().observe(blocked(), lambda: 'Original')
        self.journal().mark_source_enqueued(first['notice_key'])
        forbidden = mock.Mock(side_effect=AssertionError('untrusted notice'))
        invalid = [None, [], 'bad', {}, {**blocked(), 'source_job_id': '../../bad'},
                   {**blocked(), 'source_job_id': [SOURCE]}, {**blocked(), 'reason': []},
                   {**blocked(), 'reason': 'model says secrets'}, {**blocked(), 'state': []},
                   {**blocked(), 'state': {}}, {**blocked(), 'state': 'disabled'},
                   {'state': 'synchronized', 'source_job_id': SOURCE + '\n'}]
        for health in invalid:
            with self.subTest(health=health):
                self.assertIsNone(self.journal().observe(health, forbidden))
        self.assertIsNone(self.journal().observe(blocked(), forbidden))
        forbidden.assert_not_called()

    def test_invalid_notice_rolls_back_instead_of_poisoning_an_episode(self):
        for text in ('', ' ', '\x00bad', 'x' * 4001, '😀' * 2001, None):
            with self.subTest(text_type=type(text).__name__):
                with self.assertRaises(ValueError):
                    self.journal().observe(blocked(), lambda: text)
        valid = self.journal().observe(blocked(), lambda: 'Valid')
        self.assertEqual(valid['notice_key'], 'source:' + SOURCE + ':1')

    def test_notice_uses_host_explanation_and_quoted_inspection_command(self):
        health = {**blocked('source_uncertain'), 'summary': 'DO NOT PRINT', 'detail': 'secret'}
        notice = self.journal().observe(health, lambda: alerts.source_notice(health, self.root, self.state))
        self.assertIn('unverified outcome', notice['notice_text'])
        self.assertIn('Dependent repository reviews are deferred', notice['notice_text'])
        self.assertIn('harness-schedule', notice['notice_text'])
        self.assertIn(SOURCE, notice['notice_text'])
        self.assertNotIn('DO NOT PRINT', notice['notice_text'])
        self.assertNotIn('secret', notice['notice_text'])


class SourceDeliveryTests(PrivateStateTests):
    def setUp(self):
        super().setUp()
        self.store = mock.Mock()
        self.store.list_runs.return_value = []
        self.outbox = mock.Mock()
        self.outbox.flush.return_value = []

    def deliver(self, health):
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=self.outbox):
            return service.deliver_completed(self.store, self.state, '/unused-config', source_health=health)

    def test_enqueue_failure_retries_identical_bytes_before_processing_completions(self):
        self.outbox.enqueue.side_effect = ValueError('queue unavailable')
        with self.assertRaisesRegex(ValueError, 'queue unavailable'):
            self.deliver(blocked())
        first = self.outbox.enqueue.call_args.args
        self.store.list_runs.assert_not_called()
        self.assertFalse((self.state / 'delivery.cursor').exists())
        self.outbox.enqueue.reset_mock(side_effect=True)
        with mock.patch.object(alerts, 'source_notice', side_effect=AssertionError('must not regenerate')):
            self.deliver(blocked())
        self.outbox.enqueue.assert_called_once_with(*first)
        self.outbox.enqueue.reset_mock()
        self.deliver(blocked())
        self.outbox.enqueue.assert_not_called()

    def test_crash_after_enqueue_replays_same_key_before_marking_handoff(self):
        with mock.patch.object(alerts.SourceAlertJournal, 'mark_source_enqueued', side_effect=OSError('crash')):
            with self.assertRaises(OSError):
                self.deliver(blocked())
        first = self.outbox.enqueue.call_args.args
        self.outbox.enqueue.reset_mock()
        self.deliver(blocked())
        self.outbox.enqueue.assert_called_once_with(*first)
        self.outbox.enqueue.reset_mock()
        self.deliver(blocked())
        self.outbox.enqueue.assert_not_called()

    def test_outbox_flush_retry_does_not_create_another_source_notification(self):
        self.outbox.flush.side_effect = [OSError('offline'), []]
        with self.assertRaises(OSError):
            self.deliver(blocked())
        self.deliver(blocked())
        self.outbox.enqueue.assert_called_once()
        self.assertEqual(self.outbox.flush.call_count, 2)

    def test_recovery_clears_episode_and_new_outage_is_enqueued_once(self):
        self.deliver(blocked())
        self.deliver({'state': 'synchronized', 'source_job_id': SOURCE})
        self.deliver(blocked())
        self.deliver(blocked())
        self.assertEqual(self.outbox.enqueue.call_count, 2)
        keys = [call.args[0] for call in self.outbox.enqueue.call_args_list]
        self.assertEqual(len(set(keys)), 2)


class ExclusionTests(PrivateStateTests):
    def setUp(self):
        super().setUp()
        self.store = tasks.RecurringStore(self.state, clock=lambda: self.now)
        self.spec = {'kind': 'model-analysis', 'interval_seconds': 3600,
                     'task': {'prompt': 'Fixture', 'workdir': str(self.root), 'input_files': []},
                     'models': [{'backend': 'fcc', 'model': 'north'}],
                     'backoff_seconds': 2, 'max_attempts': 3}
        self.model = self.store.create(self.spec, 'model')['job_id']
        self.paused = self.store.create(self.spec, 'manual-pause')['job_id']
        self.store.pause(self.paused)
        self.source = self.store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                                        'task': {'owners': ['fixture']}}, 'inventory')['job_id']

    def test_exclusions_allow_inventory_without_changing_models_or_manual_pause(self):
        before = [self.store.status(job) for job in (self.model, self.paused)]
        execute = mock.Mock(return_value={'status': 'succeeded', 'replay_safe': True})
        result = self.store.tick(executor=execute, excluded_job_ids=[self.model, self.paused])
        self.assertEqual(result['job_id'], self.source)
        self.assertEqual([self.store.status(job) for job in (self.model, self.paused)], before)
        result = self.store.tick(executor=execute, excluded_job_ids=[self.model, self.paused])
        self.assertEqual(result['state'], 'idle')
        self.assertEqual(result['excluded_schedules'], 2)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual([self.store.status(job) for job in (self.model, self.paused)], before)
        # Removing the transient exclusion restores eligibility, not manual pauses.
        self.assertEqual(self.store.tick(executor=execute)['job_id'], self.model)
        self.assertEqual(self.store.status(self.paused), before[1])

    def test_force_and_retries_cannot_bypass_exclusion_or_consume_attempts(self):
        first = self.store.tick(self.model, executor=lambda *_: {'status': 'retryable_failure', 'replay_safe': True})
        self.assertEqual(first['run']['attempts'], 1)
        self.now += 2
        before = self.store.status(self.model)
        runs = self.store.list_runs()
        execute = mock.Mock(side_effect=AssertionError('must not dispatch'))
        result = self.store.tick(self.model, executor=execute, force=True, excluded_job_ids=[self.model])
        self.assertEqual(result, {'job_id': self.model, 'state': 'deferred', 'reason': 'source_unavailable', 'dispatched': False})
        self.assertEqual(self.store.status(self.model), before)
        self.assertEqual(self.store.list_runs(), runs)
        execute.assert_not_called()

    def test_malformed_exclusions_fail_before_dispatch_or_state_change(self):
        before = self.store.list()
        for ids in (self.model, None, [None], ['schedule-bad'], [self.model] * 1001, {'id': self.model}):
            with self.subTest(ids_type=type(ids).__name__), self.assertRaises(ValueError):
                self.store.tick(force=True, excluded_job_ids=ids)
        self.assertEqual(self.store.list(), before)


class SourceServiceTests(PrivateStateTests):
    def test_inventory_refresh_rechecks_health_before_delivery(self):
        events = []
        health = [blocked(), {'state': 'synchronized', 'source_job_id': SOURCE}]
        def sync(*_):
            result = health.pop(0)
            events.append(('sync', copy.deepcopy(result)))
            return result
        store = mock.Mock()
        store.tick.side_effect = lambda **kw: events.append(('work', kw)) or {'job_id': SOURCE, 'state': 'succeeded'}
        def delivery(*_, **kw):
            events.append(('delivery', kw))
            return {}
        with mock.patch.object(tasks, 'RecurringStore', return_value=store), \
                mock.patch.object(analysis, 'sync_reviews', side_effect=sync), \
                mock.patch.object(service, 'deliver_completed', side_effect=delivery), \
                mock.patch('sys.stdout', new=io.StringIO()):
            service.tick(self.state, '/config', '/policy')
        self.assertEqual([event[0] for event in events], ['sync', 'work', 'sync', 'delivery'])
        self.assertEqual(events[1][1]['excluded_job_ids'], [MODEL])
        self.assertEqual(events[-1][1]['source_health']['state'], 'synchronized')

    def test_unrelated_work_or_idle_does_not_fake_source_recovery(self):
        for result in ({'job_id': MODEL, 'state': 'succeeded'}, {'state': 'idle'}):
            with self.subTest(result=result):
                store = mock.Mock()
                store.tick.return_value = result
                with mock.patch.object(tasks, 'RecurringStore', return_value=store), \
                        mock.patch.object(analysis, 'sync_reviews', return_value=blocked()) as sync, \
                        mock.patch.object(service, 'deliver_completed', return_value={}) as delivery, \
                        mock.patch('sys.stdout', new=io.StringIO()):
                    service.tick(self.state, '/config', '/policy')
                self.assertEqual(sync.call_count, 2)
                self.assertEqual(delivery.call_args.kwargs['source_health'], blocked())

    def test_legacy_empty_health_keeps_delivery_call_compatible(self):
        store = mock.Mock()
        store.tick.return_value = {'state': 'idle'}
        with mock.patch.object(tasks, 'RecurringStore', return_value=store), \
                mock.patch.object(analysis, 'sync_reviews', return_value={}), \
                mock.patch.object(service, 'deliver_completed', side_effect=lambda *args: {}) as delivery, \
                mock.patch('sys.stdout', new=io.StringIO()):
            service.tick(self.state, '/config', '/policy')
        self.assertEqual(delivery.call_args.kwargs, {})


class SourceRecoveryIntegrationTests(unittest.TestCase):
    setUp = source_fixtures.ReviewSyncTests.setUp
    snapshot = source_fixtures.ReviewSyncTests.snapshot

    def prepare(self):
        self.snapshot({'fixture/one': {}, 'fixture/two': {}})
        analysis.sync_reviews(self.store, self.config)
        models = [job for job in self.store.list() if job['kind'] == 'model-analysis']
        self.store.pause(models[1]['job_id'])
        self.models = models
        self.state = self.store.state_dir

    def service_tick(self):
        with mock.patch.object(tasks, 'RecurringStore', return_value=self.store), \
                mock.patch.object(tasks, 'execute_task', return_value={'status': 'succeeded', 'replay_safe': True}) as execute, \
                mock.patch.object(service, 'deliver_completed', return_value={}) as delivery, \
                mock.patch('sys.stdout', new=io.StringIO()):
            result = service.tick(self.state, '/unused-telegram', self.config)
        return result, execute, delivery.call_args.kwargs['source_health']

    def interrupt_source(self):
        def interrupted(*_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.store.tick(self.job['job_id'], executor=interrupted)

    def test_interrupted_source_recovers_and_notifies_before_any_dependent_dispatch(self):
        self.prepare()
        self.interrupt_source()
        before = [self.store.status(job['job_id']) for job in self.models]
        result, execute, health = self.service_tick()
        self.assertEqual(result['state'], 'idle')
        self.assertEqual(self.store.status(self.job['job_id'])['state'], 'uncertain')
        self.assertEqual(health['reason'], 'source_uncertain')
        self.assertEqual([self.store.status(job['job_id']) for job in self.models], before)
        execute.assert_not_called()
        journal = alerts.SourceAlertJournal(self.state / 'review-alerts')
        notice = journal.observe(health, lambda: 'Inspect interrupted inventory')
        self.assertIsNotNone(notice)
        journal.mark_source_enqueued(notice['notice_key'])
        self.assertIsNone(journal.observe(health, lambda: self.fail('repeated incident')))

    def test_active_source_keeps_lease_busy_and_emits_no_incident(self):
        self.prepare()
        self.interrupt_source()
        with (self.state / 'execution.lock').open('r+') as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            result, execute, health = self.service_tick()
        self.assertEqual(result['state'], 'busy')
        self.assertEqual(health['state'], 'inventory_in_progress')
        self.assertEqual(self.store.status(self.job['job_id'])['state'], 'running')
        execute.assert_not_called()
        journal = alerts.SourceAlertJournal(self.state / 'review-alerts')
        self.assertIsNone(journal.observe(health, lambda: self.fail('active collection is not an outage')))

    def test_corrupt_source_preserves_independent_dispatch_and_paused_reviews(self):
        self.prepare()
        # The valid source need not run again until its normal next interval.
        self.store.tick(self.job['job_id'], executor=lambda *_: {'status': 'succeeded', 'replay_safe': True})
        independent = self.store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
            'task': {'prompt': 'Independent fixture', 'workdir': str(self.root), 'input_files': []},
            'models': [{'backend': 'fcc', 'model': 'north'}]}, 'independent')
        path = self.directory / 'snapshot.json'
        document = json.loads(path.read_text()); document['repositories'] = None
        path.write_text(json.dumps(document))
        before = [self.store.status(job['job_id']) for job in self.models]
        result, execute, health = self.service_tick()
        self.assertEqual(result['job_id'], independent['job_id'])
        self.assertEqual(health['reason'], 'inventory_invalid')
        self.assertEqual([self.store.status(job['job_id']) for job in self.models], before)
        execute.assert_called_once()


class V3HostPolicyTests(unittest.TestCase):
    setUp = review_fixtures.QuietReviewTests.setUp
    observe = review_fixtures.QuietReviewTests.observe
    execute = review_fixtures.QuietReviewTests.execute
    finish = review_fixtures.QuietReviewTests.finish

    def test_v3_retains_authenticated_host_evidence_without_model_alerts(self):
        policy = json.loads(self.policy.read_text())
        policy.update(review_format='triage-v3', generation='v3')
        self.policy.write_text(json.dumps(policy))
        self.observe(runs={'9': {'id': 9, 'status': 'completed', 'conclusion': 'failure',
                                'head_sha': 'fixture', 'head_branch': 'main'}})
        result = self.finish()['result']
        self.assertEqual(result['host_task_label'], 'fixture/one')
        self.assertEqual(result['host_notification']['policy'], 'inventory_owned_review')
        self.assertFalse(result['host_notification']['notify'])
        self.assertEqual(result['host_observations']['failed_workflow_count'], 1)
        self.assertIn('intervention', result['report']['summary'])


if __name__ == '__main__':
    unittest.main()
