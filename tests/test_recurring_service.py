"""Timer generation and durable notification handoff, with no live manager/API."""
import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import recurring_service as service
import telegram_delivery
import recurring_tasks
import recurring_analysis


class TimerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.state = self.root / 'state'
        self.state.mkdir(mode=0o700)

    def test_launchd_uses_explicit_paths_no_shell_or_secret_environment(self):
        config = plistlib.loads(service.launchd_config(self.root, self.state, '/python path/python', '/private/config.json'))
        self.assertEqual(config['StartInterval'], 60)
        self.assertTrue(config['RunAtLoad'])
        self.assertNotIn('KeepAlive', config)
        self.assertEqual(config['ProgramArguments'][0], '/python path/python')
        self.assertEqual(set(config['EnvironmentVariables']), {'PATH'})
        self.assertEqual(config['Umask'], 0o077)
        self.assertIn('--telegram-config', config['ProgramArguments'])

    def test_linux_units_quote_literal_percent_and_dollar_and_share_identity(self):
        unit, timer = service.systemd_configs(Path('/opt/my "harness%$'), self.state, '/usr/bin/python3')
        self.assertIn(b'%%$$', unit)
        self.assertIn(b'\\"', unit)
        self.assertIn(b'Type=oneshot', unit)
        self.assertIn(b'KillMode=control-group', unit)
        self.assertIn(b'OnUnitInactiveSec=60s', timer)
        self.assertIn(service.LABEL.encode(), timer)
        with self.assertRaises(ValueError):
            service.systemd_quote('/tmp/bad\ncommand')

    def test_optional_proxy_start_is_explicit_and_macos_only(self):
        self.assertNotIn('--ensure-fcc-proxy', service.command_args(self.root, self.state, '/python'))
        launchd = plistlib.loads(service.launchd_config(self.root, self.state, '/python', ensure_fcc_proxy=True))
        self.assertIn('--ensure-fcc-proxy', launchd['ProgramArguments'])
        with self.assertRaisesRegex(ValueError, 'separately managed'):
            service.systemd_configs(self.root, self.state, '/python', ensure_fcc_proxy=True)

    def test_proxy_start_precedes_dispatch_and_failure_still_delivers(self):
        events = []
        store = mock.Mock()
        store.tick.side_effect = lambda **kw: events.append('work') or {'state':'idle'}
        with mock.patch.object(recurring_tasks, 'RecurringStore', return_value=store), mock.patch.object(service, 'call', side_effect=lambda args: events.append('proxy')), mock.patch.object(service, 'deliver_completed', side_effect=lambda *a: events.append('delivery')):
            service.tick(self.state, 'config', ensure_fcc_proxy=True)
        self.assertEqual(events, ['proxy','work','delivery'])
        events.clear()
        with mock.patch.object(recurring_tasks, 'RecurringStore', return_value=store), mock.patch.object(service, 'call', side_effect=ValueError('not owned')), mock.patch.object(service, 'deliver_completed', side_effect=lambda *a: events.append('delivery')):
            with self.assertRaises(ValueError):
                service.tick(self.state, 'config', ensure_fcc_proxy=True)
        self.assertEqual(events, ['delivery'])

    def test_install_config_is_idempotent_not_replacement(self):
        path = self.root / 'service.plist'
        service.atomic_config(path, b'one')
        service.atomic_config(path, b'one')
        with self.assertRaises(ValueError):
            service.atomic_config(path, b'two')
        self.assertEqual(path.read_bytes(), b'one')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_reject_state_symlink_and_public_directory(self):
        link = self.root / 'link'
        link.symlink_to(self.state)
        with self.assertRaises(ValueError):
            service.private_directory(link)
        self.state.chmod(0o755)
        with self.assertRaises(ValueError):
            service.private_directory(self.state)

    def test_completion_cursor_pages_without_drops_and_no_repeat_enqueue(self):
        rows = [{'sequence': i, 'occurrence_id': 'run-' + str(i), 'job_id': 'job', 'state': 'succeeded',
                 'result': {'summary': 'read only', 'notify': i != 3}} for i in range(1, 205)]
        store = mock.Mock()
        store.list_runs.side_effect = lambda limit, after_sequence, **kw: [r for r in rows if r['sequence'] > after_sequence][:limit]
        outbox = mock.Mock()
        outbox.flush.return_value = []
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            for _ in range(4):
                service.deliver_completed(store, self.state, '/config')
        self.assertEqual(outbox.enqueue.call_count, 203)
        self.assertEqual(int((self.state / 'delivery.cursor').read_text()), 204)
        self.assertEqual(outbox.enqueue.call_args_list[-1].args[0], 'schedule:run-204')

    def test_failed_enqueue_does_not_advance_cursor(self):
        store = mock.Mock()
        store.list_runs.return_value = [{'sequence': 1, 'occurrence_id': 'run', 'state': 'failed', 'result': {}}]
        outbox = mock.Mock()
        outbox.enqueue.side_effect = ValueError('queue unavailable')
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox), self.assertRaises(ValueError):
            service.deliver_completed(store, self.state, '/config')
        self.assertFalse((self.state / 'delivery.cursor').exists())

    def test_review_policy_precedes_work_and_delivery_survives_policy_failure(self):
        events=[]
        store=mock.Mock()
        store.tick.side_effect=lambda **kw: events.append('work') or {'state':'idle'}
        with mock.patch.object(recurring_tasks,'RecurringStore',return_value=store), mock.patch.object(recurring_analysis,'sync_reviews',side_effect=lambda *a: events.append('policy') or {}), mock.patch.object(service,'deliver_completed',side_effect=lambda *a: events.append('delivery') or {}):
            service.tick(self.state,'config','reviews')
        self.assertEqual(events,['policy','work','delivery'])
        events.clear()
        with mock.patch.object(recurring_tasks,'RecurringStore',return_value=store), mock.patch.object(recurring_analysis,'sync_reviews',side_effect=ValueError('bad policy')), mock.patch.object(service,'deliver_completed',side_effect=lambda *a: events.append('delivery') or {}), self.assertRaises(ValueError):
            service.tick(self.state,'config','reviews')
        self.assertEqual(events,['delivery'])

    def test_social_events_survive_long_summaries_and_have_stable_unique_keys(self):
        events = [{"kind": "workflow_changed", "id": i} for i in range(40)]
        events += [{"kind":"stars_changed","repository":"owner/repo","before":1,"after":2},
                   {"kind":"new_follower","login":"reader"},
                   {"kind":"new_follower","login":"reader"},
                   {"kind":"new_fork","repository":"owner/repo","fork":"reader/repo"}]
        row = {"sequence":1,"occurrence_id":"run-1","state":"succeeded","result":{"events":events,"summary":"x"*9000}}
        notices=list(service.social_notices(row))
        self.assertEqual(len(notices),3)
        self.assertEqual(notices,list(service.social_notices(row)))
        self.assertEqual(len({key for key,text in notices}),3)
        store=mock.Mock();store.list_runs.return_value=[row]
        outbox=mock.Mock();outbox.flush.return_value=[]
        with mock.patch.object(telegram_delivery,'TelegramOutbox',return_value=outbox):
            service.deliver_completed(store,self.state,'config')
        self.assertEqual(outbox.enqueue.call_count,4)
        self.assertIn('reader',outbox.enqueue.call_args_list[1].args[1])
        self.assertEqual((self.state/'delivery.cursor').read_text(),'1')

    def test_partial_social_enqueue_retries_same_keys_before_advancing_cursor(self):
        row={"sequence":1,"occurrence_id":"run-1","state":"succeeded","result":{"events":[{"kind":"new_follower","login":"reader"}]}}
        store=mock.Mock();store.list_runs.return_value=[row]
        outbox=mock.Mock();outbox.enqueue.side_effect=[None,ValueError('queue')]
        with mock.patch.object(telegram_delivery,'TelegramOutbox',return_value=outbox),self.assertRaises(ValueError):
            service.deliver_completed(store,self.state,'config')
        first=outbox.enqueue.call_args_list[0].args
        self.assertFalse((self.state/'delivery.cursor').exists())
        outbox.enqueue.reset_mock(side_effect=True)
        with mock.patch.object(telegram_delivery,'TelegramOutbox',return_value=outbox):
            service.deliver_completed(store,self.state,'config')
        self.assertEqual(first,outbox.enqueue.call_args_list[0].args)
        self.assertEqual((self.state/'delivery.cursor').read_text(),'1')

    def test_retry_keeps_earlier_social_changes_when_final_attempt_suppresses_notification(self):
        clock = [10000.0]
        store = recurring_tasks.RecurringStore(self.state, clock=lambda: clock[0])
        job = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                            'task': {'owners': ['fixture']}, 'max_attempts': 2,
                            'backoff_seconds': 2}, 'inventory')['job_id']
        event = {'kind': 'stars_changed', 'repository': 'fixture/repo', 'before': 1, 'after': 2}
        store.tick(job, executor=lambda *_: {'status': 'retryable_failure', 'replay_safe': True,
                   'notify': True, 'events': [event], 'summary': 'Earlier partial observation'})
        clock[0] += 2
        store.tick(job, executor=lambda *_: {'status': 'retryable_failure', 'replay_safe': True,
                   'notify': False, 'events': [], 'summary': 'Final observation still unavailable'})
        outbox = mock.Mock()
        outbox.flush.return_value = []
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(store, self.state, '/config')
            service.deliver_completed(store, self.state, '/config')
        self.assertEqual(outbox.enqueue.call_count, 2)
        social, summary = [call.args for call in outbox.enqueue.call_args_list]
        self.assertIn('stars 1 → 2', social[1])
        self.assertIn('failed', summary[1])
        self.assertIn('Final observation still unavailable', summary[1])
        self.assertNotIn('Earlier partial observation', summary[1])
        self.assertEqual((self.state / 'delivery.cursor').read_text(), '1')

    def test_same_social_event_in_both_attempts_and_final_result_is_enqueued_once(self):
        clock = [10000.0]
        store = recurring_tasks.RecurringStore(self.state, clock=lambda: clock[0])
        job = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                            'task': {'owners': ['fixture']}, 'max_attempts': 2,
                            'backoff_seconds': 2}, 'inventory')['job_id']
        event = {'kind': 'new_follower', 'login': 'reader'}
        store.tick(job, executor=lambda *_: {'status': 'retryable_failure', 'replay_safe': True,
                   'notify': True, 'events': [event], 'summary': 'Earlier partial observation'})
        clock[0] += 2
        store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True,
                   'notify': True, 'events': [event], 'summary': 'Final observation complete'})
        outbox = mock.Mock()
        outbox.flush.return_value = []
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(store, self.state, '/config')
        self.assertEqual(outbox.enqueue.call_count, 2)
        social, summary = [call.args for call in outbox.enqueue.call_args_list]
        self.assertIn('new follower: reader', social[1])
        self.assertIn('succeeded', summary[1])
        self.assertIn('Final observation complete', summary[1])

    def test_summary_uses_state_limits_message_and_omits_report(self):
        run = {'job_id': 'j', 'state': 'succeeded', 'result': {'report': 'PRIVATE_FULL_REPORT', 'summary': 'x' * 5000}}
        text = service.summarize_run(run)
        self.assertIn('succeeded', text)
        self.assertNotIn('PRIVATE_FULL_REPORT', text)
        self.assertLessEqual(len(text), 1700)


if __name__ == '__main__':
    unittest.main()
