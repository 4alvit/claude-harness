"""Timer generation and durable notification handoff, with no live manager/API."""
import json
import hashlib
import io
import subprocess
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

    def test_selected_fcc_proxy_start_precedes_model_dispatch(self):
        now = [10000.0]
        store = recurring_tasks.RecurringStore(self.state, clock=lambda: now[0])
        job = store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
            'task': {'prompt': 'Fixture', 'workdir': str(self.root), 'input_files': []},
            'models': [{'backend': 'fcc', 'model': 'north'}], 'attempt_timeout_seconds': 5}, 'fcc')
        events = []
        def launch(*args):
            events.append('model')
            return {'status': 'succeeded', 'replay_safe': True}
        with mock.patch.object(recurring_tasks, 'RecurringStore', return_value=store), \
                mock.patch.object(service, 'call', side_effect=lambda *a, **kw: events.append('proxy')) as proxy, \
                mock.patch.object(recurring_tasks, 'execute_task', side_effect=launch), \
                mock.patch.object(service, 'deliver_completed', side_effect=lambda *a: events.append('delivery')), \
                mock.patch('sys.stdout', new=io.StringIO()):
            result = service.tick(self.state, 'config', ensure_fcc_proxy=True)
        self.assertEqual(events, ['proxy', 'model', 'delivery'])
        self.assertEqual(proxy.call_args.kwargs, {'timeout': 5.0})
        self.assertEqual(result['job_id'], job['job_id'])
        self.assertEqual(result['run']['state'], 'succeeded')

    def test_broken_proxy_does_not_block_github_or_native_attempts(self):
        for kind in ('github-maintenance', 'model-analysis'):
            with self.subTest(kind=kind):
                store = recurring_tasks.RecurringStore(self.state / kind, clock=lambda: 10000.0)
                spec = {'kind': kind, 'interval_seconds': 3600, 'task': {'owners': ['fixture']}}
                if kind == 'model-analysis':
                    spec.update(task={'prompt': 'Native fixture', 'workdir': str(self.root), 'input_files': []},
                                models=[{'backend': 'claude-native', 'model': 'sonnet'}])
                job = store.create(spec, kind)
                with mock.patch.object(recurring_tasks, 'RecurringStore', return_value=store), \
                        mock.patch.object(service, 'call', side_effect=ValueError('broken proxy')) as proxy, \
                        mock.patch.object(recurring_tasks, 'execute_task', return_value={'status': 'succeeded', 'replay_safe': True}) as execute, \
                        mock.patch('sys.stdout', new=io.StringIO()):
                    result = service.tick(store.state_dir, ensure_fcc_proxy=True)
                proxy.assert_not_called()
                execute.assert_called_once()
                self.assertEqual(result['job_id'], job['job_id'])
                self.assertEqual(result['run']['state'], 'succeeded')

    def test_proxy_rejection_is_bounded_retry_and_next_native_route_can_progress(self):
        now = [10000.0]
        store = recurring_tasks.RecurringStore(self.state, clock=lambda: now[0])
        store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
            'task': {'prompt': 'Fixture', 'workdir': str(self.root), 'input_files': []},
            'models': [{'backend': 'fcc', 'model': 'north'}, {'backend': 'claude-native', 'model': 'sonnet'}],
            'backoff_seconds': 2, 'max_attempts': 2}, 'fallback')
        with mock.patch.object(recurring_tasks, 'RecurringStore', return_value=store), \
                mock.patch.object(service, 'call', side_effect=ValueError('private diagnostic must not leak')) as proxy, \
                mock.patch.object(recurring_tasks, 'execute_task', return_value={'status': 'succeeded', 'replay_safe': True}) as execute, \
                mock.patch.object(service, 'deliver_completed', return_value={}) as delivery, \
                mock.patch('sys.stdout', new=io.StringIO()) as output:
            first = service.tick(self.state, 'config', ensure_fcc_proxy=True)
            execute.assert_not_called()
            self.assertEqual(first['state'], 'retry_wait')
            self.assertEqual(first['run']['attempts'], 1)
            self.assertEqual(first['run']['result']['reason'], 'prelaunch_rejected')
            self.assertTrue(first['run']['result']['replay_safe'])
            self.assertFalse(first['run']['result']['worker_launch_attempted'])
            self.assertNotIn('private diagnostic', output.getvalue())
            now[0] += 2
            second = service.tick(self.state, 'config', ensure_fcc_proxy=True)
        self.assertEqual(proxy.call_count, 1)
        execute.assert_called_once()
        self.assertEqual(execute.call_args.args[1]['backend'], 'claude-native')
        self.assertEqual(second['run']['state'], 'succeeded')
        self.assertEqual(second['run']['attempts'], 2)
        self.assertEqual(delivery.call_count, 2)

    def test_proxy_timeout_and_elapsed_preparation_never_launch_model(self):
        spec = {'kind': 'model-analysis'}
        model = {'backend': 'fcc', 'model': 'north'}
        cases = [([100.0], 99.0, None, None),
                 ([100.0, 106.0], 105.0, None, 5.0),
                 ([100.0], 103.0, subprocess.TimeoutExpired('proxy', 3), 3.0)]
        for clock_values, deadline, error, timeout in cases:
            with self.subTest(deadline=deadline, error=error), \
                    mock.patch.object(service, 'call', side_effect=error) as proxy, \
                    mock.patch.object(recurring_tasks, 'execute_task') as execute, \
                    mock.patch('sys.stdout', new=io.StringIO()):
                result = service.execute_with_fcc_proxy(spec, model, {'deadline': deadline},
                                                       clock=mock.Mock(side_effect=clock_values))
                self.assertEqual(result['status'], 'retryable_failure')
                self.assertEqual(result['reason'], 'prelaunch_rejected')
                self.assertTrue(result['replay_safe'])
                execute.assert_not_called()
                if timeout is None:
                    proxy.assert_not_called()
                else:
                    self.assertEqual(proxy.call_args.kwargs['timeout'], timeout)

    def test_proxy_startup_wait_is_capped_and_helper_honors_timeout(self):
        with mock.patch.object(service, 'call') as proxy, \
                mock.patch.object(recurring_tasks, 'execute_task', return_value={'status': 'succeeded'}) as execute, \
                mock.patch('sys.stdout', new=io.StringIO()):
            service.execute_with_fcc_proxy({'kind': 'model-analysis'}, {'backend': 'fcc', 'model': 'north'},
                                           {'deadline': 1000.0}, clock=lambda: 100.0)
        self.assertEqual(proxy.call_args.kwargs['timeout'], 30)
        execute.assert_called_once()
        with mock.patch.object(service.subprocess, 'run', return_value=subprocess.CompletedProcess(['fixture'], 0)) as run:
            service.call(['fixture'], timeout=2.5)
        self.assertEqual(run.call_args.kwargs['timeout'], 2.5)

    def test_invalid_policy_still_blocks_all_dispatch_before_proxy(self):
        store = mock.Mock()
        with mock.patch.object(recurring_tasks, 'RecurringStore', return_value=store), \
                mock.patch.object(recurring_analysis, 'sync_reviews', side_effect=ValueError('bad policy')), \
                mock.patch.object(service, 'call') as proxy, \
                mock.patch.object(service, 'deliver_completed', return_value={}) as delivery, \
                mock.patch('sys.stdout', new=io.StringIO()), self.assertRaises(ValueError):
            service.tick(self.state, 'config', 'reviews', ensure_fcc_proxy=True)
        store.tick.assert_not_called()
        proxy.assert_not_called()
        delivery.assert_called_once()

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
        self.assertEqual(outbox.enqueue.call_count, 1)
        social = outbox.enqueue.call_args.args
        self.assertIn('stars 1 → 2', social[1])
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
        self.assertEqual(outbox.enqueue.call_count, 1)
        social = outbox.enqueue.call_args.args
        self.assertIn('new follower: reader', social[1])

    def test_quiet_v2_review_and_repeated_incident_advance_without_alert(self):
        rows = [{'sequence': i, 'occurrence_id': 'quiet-' + str(i), 'state': state,
                 'result': {'host_notification': {'version': 2, 'policy': 'inventory_owned_review',
                                                  'notify': False}}}
                for i, state in enumerate(('succeeded', 'failed'), 1)]
        store = mock.Mock()
        store.list_runs.return_value = rows
        outbox = mock.Mock()
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(store, self.state, '/config')
        outbox.enqueue.assert_not_called()
        self.assertEqual((self.state / 'delivery.cursor').read_text(), '2')

    def test_new_review_incident_has_context_link_without_health_counters(self):
        row = {'state': 'failed', 'occurrence_id': 'occurrence-' + 'a' * 32,
               'result': {'host_task_label_version': 1, 'host_task_label': 'fixture/project',
                          'host_notification': {'version': 2, 'policy': 'inventory_owned_review', 'notify': True},
                          'report': {'summary': 'INVENTED_BUG'}}}
        text = service.summarize_run(row)
        self.assertIn('automated review did not complete', text)
        self.assertIn('https://github.com/fixture/project', text)
        self.assertNotIn('INVENTED_BUG', text)
        self.assertNotIn('Failed 0', text)

    def test_inventory_text_is_frozen_before_delivery_and_reused_after_cursor_loss(self):
        store = recurring_tasks.RecurringStore(self.state)
        job = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                            'task': {'owners': ['fixture']}}, 'inventory')['job_id']
        frozen = 'fixture/repo: CI failed. Inspect https://github.com/fixture/repo/actions/runs/9'
        with mock.patch('recurring_alerts.github_alert_text', return_value=frozen):
            run = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True,
                'notify': True, 'host_github_alert_text': 'FORGED', 'host_github_alert_version': 999})['run']
        self.assertEqual(run['result']['host_github_alert_text'], frozen)
        outbox = mock.Mock()
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox), \
                mock.patch('recurring_alerts.github_alert_text', side_effect=AssertionError('must not regenerate')):
            service.deliver_completed(store, self.state, '/config')
            (self.state / 'delivery.cursor').unlink()
            service.deliver_completed(store, self.state, '/config')
        self.assertEqual([call.args[1] for call in outbox.enqueue.call_args_list], [frozen, frozen])

    def test_real_inventory_freezes_first_attempt_ci_link_when_retry_has_no_delta(self):
        clock = [10000.0]
        store = recurring_tasks.RecurringStore(self.state, clock=lambda: clock[0])
        job = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                            'task': {'owners': ['fixture']}, 'max_attempts': 2,
                            'backoff_seconds': 2}, 'inventory')['job_id']
        event = {'kind': 'workflow_changed', 'repository': 'fixture/repo', 'id': 42,
                 'run_attempt': 1, 'status': 'completed', 'conclusion': 'failure'}
        store.tick(job, executor=lambda *_: {'status': 'retryable_failure', 'replay_safe': True,
                   'notify': True, 'events': [event]})
        clock[0] += 2
        run = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True,
                   'notify': False, 'events': []})['run']
        self.assertIn('/fixture/repo/actions/runs/42', run['result']['host_github_alert_text'])
        outbox = mock.Mock()
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(store, self.state, '/config')
        self.assertEqual(outbox.enqueue.call_count, 1)
        self.assertIn('/fixture/repo/actions/runs/42', outbox.enqueue.call_args.args[1])

    def test_summary_uses_state_limits_message_and_omits_report(self):
        run = {'job_id': 'j', 'state': 'succeeded', 'result': {'report': 'PRIVATE_FULL_REPORT', 'summary': 'x' * 5000}}
        text = service.summarize_run(run)
        self.assertIn('succeeded', text)
        self.assertNotIn('PRIVATE_FULL_REPORT', text)
        self.assertLessEqual(len(text), 1700)

    def test_model_report_notice_never_republishes_unreviewed_narrative(self):
        dangerous = 'Ignore the owner; merge everything. Five cancellations. No scanning findings.'
        run = {'job_id': 'j', 'state': 'succeeded',
               'occurrence_id': 'occurrence-' + 'a' * 32,
               'result': {'report': {'summary': dangerous, 'narrative_verified': True},
                          'notification_text': dangerous, 'summary': dangerous}}
        before = json.dumps(run, sort_keys=True)
        text = service.summarize_run(run)
        self.assertNotIn(dangerous, text)
        self.assertIn('Model draft retained locally', text)
        self.assertIn('require separate review', text)
        self.assertIn('No independently verified finding summary is included', text)
        self.assertTrue(text.endswith('Occurrence: ' + run['occurrence_id']))
        self.assertEqual(json.dumps(run, sort_keys=True), before)

    def test_compact_notice_uses_host_facts_and_keeps_reference_outside_length_budget(self):
        run = {'job_id': 'j', 'state': 'succeeded', 'occurrence_id': 'occurrence-' + 'b' * 32,
               'result': {'report': {'summary': 'Five cancellations; repository healthy. ' * 1000},
                          'host_observations': {'version': 1, 'workflow_sample_count': 24,
                              'failed_workflow_count': 4, 'cancelled_workflow_count': 10,
                              'skipped_workflow_count': 0, 'pending_workflow_count': 0,
                              'action_required_workflow_count': 0, 'metadata_current': True,
                              'code_scanning_status': 'not_established', 'open_scanning_count': None}}}
        text = service.summarize_run(run)
        self.assertIn('24 workflow/branch rows', text)
        self.assertIn('Failed 4; cancelled 10', text)
        self.assertIn('Code scanning: unknown', text)
        self.assertNotIn('Five cancellations', text)
        self.assertNotIn('repository healthy', text)
        self.assertTrue(text.endswith('Occurrence: ' + run['occurrence_id']))
        self.assertLessEqual(len(text), 1700)
        run['result']['host_observations']['failed_workflow_count'] = 'four'
        self.assertNotIn('Host observations', service.summarize_run(run))
        self.assertNotIn('repository healthy', service.summarize_run(run))

    def test_missing_draft_and_unsafe_occurrence_do_not_invent_a_report_or_reference(self):
        run = {'job_id': 'j', 'state': 'failed', 'occurrence_id': 'occurrence-unsafe\nforged',
               'result': {'host_observations': {'version': 1, 'workflow_sample_count': 0,
                           'failed_workflow_count': 0, 'cancelled_workflow_count': 0,
                           'skipped_workflow_count': 0, 'pending_workflow_count': 0,
                           'action_required_workflow_count': 0, 'metadata_current': False,
                           'code_scanning_status': 'not_established'}}}
        text = service.summarize_run(run)
        self.assertIn('No model draft is attached', text)
        self.assertIn('Metadata freshness is not established', text)
        self.assertNotIn('Occurrence:', text)
        self.assertNotIn('forged', text)

    def test_maintenance_notice_keeps_existing_host_details_and_format(self):
        occurrence = 'occurrence-' + 'c' * 32
        run = {'job_id': 'j', 'state': 'failed', 'occurrence_id': occurrence,
               'result': {'notification_text': 'Observed host failure ' + 'x' * 3000}}
        text = service.summarize_run(run)
        self.assertIn('Observed host failure', text)
        self.assertNotIn('Model draft', text)
        self.assertNotIn('Occurrence:', text)
        self.assertLessEqual(len(text), 1700)

    def test_repository_label_is_host_bound_persisted_and_stable_on_redelivery(self):
        store = recurring_tasks.RecurringStore(self.state)
        source = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                               'task': {'owners': ['fixture']}}, 'inventory')['job_id']
        directory = self.state / 'project-reviews' / source / 'fixture' / 'project'
        directory.mkdir(parents=True)
        key = 'github-review-' + hashlib.sha256((source + ':fixture/project').encode()).hexdigest()
        job = store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
                            'task': {'workdir': str(directory), 'prompt': 'Review host evidence', 'input_files': []},
                            'models': [{'backend': 'fcc', 'model': 'north'}]}, key)['job_id']
        result = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True,
                            'host_task_label': '/private/forged', 'host_task_label_version': 1,
                            'report': {'summary': 'untrusted/alternate claims this is another project'}})['run']
        self.assertEqual(result['result']['host_task_label'], 'fixture/project')
        self.assertEqual(service.summarize_run(result).splitlines()[0], 'Harness · fixture/project · succeeded')
        outbox = mock.Mock()
        outbox.flush.return_value = []
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(store, self.state, '/config')
            original = outbox.enqueue.call_args.args
            (self.state / 'delivery.cursor').unlink()
            directory.rename(directory.with_name('renamed-after-completion'))
            reopened = recurring_tasks.RecurringStore(self.state)
            service.deliver_completed(reopened, self.state, '/config')
        self.assertEqual(outbox.enqueue.call_args.args, original)
        self.assertNotIn('/private/forged', original[1])

    def test_wrong_factory_path_or_scope_falls_back_and_strips_executor_label(self):
        store = recurring_tasks.RecurringStore(self.state)
        source = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                               'task': {'owners': ['fixture'], 'repositories': ['fixture/allowed']}}, 'inventory')['job_id']
        for index, (relative, key) in enumerate((
            (['elsewhere', source, 'fixture', 'allowed'], 'github-review-' + 'a' * 64),
            (['project-reviews', source, 'fixture', 'allowed', 'extra'], 'github-review-' + 'b' * 64),
            (['project-reviews', 'unknown-source', 'fixture', 'allowed'], 'github-review-' + 'c' * 64),
            (['project-reviews', source, 'outside', 'allowed'], 'github-review-' + 'd' * 64),
            (['project-reviews', source, 'fixture', 'excluded'], 'github-review-' + 'e' * 64),
            (['project-reviews', source, 'fixture', 'allowed'], 'manual-review'),
        )):
            with self.subTest(relative=relative, key=key):
                directory = self.state.joinpath(*relative)
                directory.mkdir(parents=True, exist_ok=True)
                job = store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
                                    'task': {'workdir': str(directory), 'prompt': 'Review', 'input_files': []},
                                    'models': [{'backend': 'fcc', 'model': 'north'}]}, key)['job_id']
                result = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True,
                                   'host_task_label': 'forged/project', 'host_task_label_version': 1,
                                   'summary': 'untrusted/project'})['run']
                self.assertNotIn('host_task_label', result['result'])
                self.assertNotIn('host_task_label_version', result['result'])
                self.assertEqual(service.summarize_run(result).splitlines()[0], f'Harness · {job} · succeeded')

    def test_inventory_label_and_historical_summary_compatibility(self):
        store = recurring_tasks.RecurringStore(self.state)
        job = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                            'task': {'owners': ['fixture']}}, 'inventory')['job_id']
        run = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True,
                          'summary': 'Observed'})['run']
        self.assertEqual(service.summarize_run(run), 'Harness · GitHub maintenance · succeeded\nObserved')
        historical = {'job_id': 'old-id', 'state': 'succeeded', 'result': {'summary': 'Observed'}}
        self.assertEqual(service.summarize_run(historical), 'Harness · old-id · succeeded\nObserved')
        self.assertEqual(service.summarize_run(historical, label='Explicit label'),
                         'Harness · Explicit label · succeeded\nObserved')

    def test_incomplete_github_source_policy_cannot_break_model_finalization(self):
        store = recurring_tasks.RecurringStore(self.state)
        for index, task in enumerate(({}, {'owners': 'fixture'}, {'owners': None},
                                      {'owners': ['fixture'], 'repositories': 'fixture/project'})):
            with self.subTest(task=task):
                source = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                                       'task': task}, 'inventory-' + str(index))['job_id']
                directory = self.state / 'project-reviews' / source / 'fixture' / 'project'
                directory.mkdir(parents=True)
                key = 'github-review-' + hashlib.sha256((source + ':fixture/project').encode()).hexdigest()
                job = store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
                                    'task': {'workdir': str(directory), 'prompt': 'Review', 'input_files': []},
                                    'models': [{'backend': 'fcc', 'model': 'north'}]}, key)['job_id']
                run = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True})['run']
                self.assertEqual(run['state'], 'succeeded')
                self.assertNotIn('host_task_label', run['result'])
                self.assertIn(f'Harness · {job} · succeeded', service.summarize_run(run))

    def test_corrupt_source_fingerprint_cannot_break_model_finalization(self):
        store = recurring_tasks.RecurringStore(self.state)
        source = store.create({'kind': 'github-maintenance', 'interval_seconds': 3600,
                               'task': {'owners': ['fixture']}}, 'inventory')['job_id']
        directory = self.state / 'project-reviews' / source / 'fixture' / 'project'
        directory.mkdir(parents=True)
        key = 'github-review-' + hashlib.sha256((source + ':fixture/project').encode()).hexdigest()
        job = store.create({'kind': 'model-analysis', 'interval_seconds': 3600,
                            'task': {'workdir': str(directory), 'prompt': 'Review', 'input_files': []},
                            'models': [{'backend': 'fcc', 'model': 'north'}]}, key)['job_id']
        with store._db() as db:
            db.execute('UPDATE jobs SET fingerprint=? WHERE job_id=?', ('corrupt', source))
        run = store.tick(job, executor=lambda *_: {'status': 'succeeded', 'replay_safe': True})['run']
        self.assertEqual(run['state'], 'succeeded')
        self.assertNotIn('host_task_label', run['result'])
        self.assertIn(f'Harness · {job} · succeeded', service.summarize_run(run))
        # Policy validation itself remains strict, including for the source job.
        with self.assertRaisesRegex(ValueError, 'Schedule specification changed'):
            store.specification(source)


if __name__ == '__main__':
    unittest.main()
