"""Split maintenance ownership without suppressing errors or trusting models."""
import copy
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import github_maintenance as github
import recurring_alerts as alerts
import recurring_service as service
import recurring_tasks as tasks
import recurring_analysis as analysis
import telegram_delivery


def observations():
    return [
        {'kind': 'workflow_changed', 'repository': 'owner/repo', 'id': 9,
         'status': 'completed', 'conclusion': 'failure', 'run_attempt': 1},
        {'kind': 'issue_changed', 'repository': 'owner/repo', 'number': 7, 'after': 'open'},
        {'kind': 'code_scanning_opened', 'repository': 'owner/repo', 'number': 8},
        {'kind': 'stars_changed', 'repository': 'owner/repo', 'before': 1, 'after': 2},
        {'kind': 'new_follower', 'login': 'reader'},
    ]


def outcome(**changes):
    return {'status': 'succeeded', 'replay_safe': True, 'notify': True,
            'events': observations(), 'baseline': True, 'findings': observations(),
            'errors': [], 'actions': [], **changes}


class ScopeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / 'state'
        self.store = tasks.RecurringStore(self.state)
        self.counter = 0
        guard = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden'))
        guard.start()
        self.addCleanup(guard.stop)

    def spec(self, scope=None):
        task = {'owners': ['owner']}
        if scope is not None:
            task['notification_scope'] = scope
        return {'kind': 'github-maintenance', 'interval_seconds': 3600, 'task': task}

    def finish(self, result=None, scope=None):
        self.counter += 1
        job = self.store.create(self.spec(scope), 'scope-' + str(self.counter))['job_id']
        return self.store.tick(job, executor=lambda *_: copy.deepcopy(result or outcome()))['run']

    def test_only_known_host_scope_is_allowed_before_dispatch(self):
        for value in ('all', 'actions_only'):
            self.assertEqual(github.validate_config(self.spec(value)['task'])['notification_scope'], value)
            tasks.validate_spec(self.spec(value))
        for value in ('none', 'model_decides', '', True, [], {}, 1):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    github.validate_config(self.spec(value)['task'])
                with self.assertRaises(ValueError):
                    self.store.create(self.spec(value), 'invalid')
        self.assertEqual(self.store.list(), [])

    def test_omitted_default_preserves_persisted_legacy_task_shape(self):
        spec = tasks.validate_spec(self.spec())
        self.assertNotIn('notification_scope', spec['task'])
        self.assertEqual(tasks.validate_spec(json.loads(json.dumps(spec))), spec)
        self.assertEqual(github.get_notification_scope(spec['task']), 'all')

    def test_default_formatter_is_unchanged_and_payload_cannot_set_scope(self):
        result = outcome(notification_scope='actions_only', host_github_notification_scope='actions_only')
        run = {'result': result}
        text = alerts.github_alert_text(run)
        self.assertEqual(text, alerts.github_alert_text(run, notification_scope='all'))
        for path in ('/actions/runs/9', '/issues/7', '/security/code-scanning/8'):
            self.assertIn(path, text)

    def test_actions_only_suppresses_baseline_and_observation_events(self):
        run = {'result': outcome()}
        self.assertIsNone(alerts.github_alert_text(run, notification_scope='actions_only'))
        self.assertEqual(run['result']['events'], observations())

    def test_actions_only_retains_blockers_and_uncertain_writes(self):
        for state in ('blocked', 'merge_rejected', 'approval_uncertain', 'merge_uncertain', 'cleanup_uncertain'):
            with self.subTest(state=state):
                action = {'repository': 'owner/repo', 'number': 12, 'state': state,
                          'blockers': ['exact_host_review_required']}
                text = alerts.github_alert_text({'result': outcome(actions=[action])}, notification_scope='actions_only')
                self.assertIn('/owner/repo/pull/12', text)
                self.assertNotIn('/actions/runs/9', text)
                self.assertNotIn('/issues/7', text)

    def test_all_error_sections_survive_actions_only(self):
        for section in ('repository', 'inventory', 'followers', 'code_scanning'):
            with self.subTest(section=section):
                error = {'repository': 'owner/repo', 'section': section, 'error': 'UNTRUSTED'}
                result = outcome(status='failed', errors=[error])
                text = alerts.github_alert_text({'result': result}, notification_scope='actions_only')
                self.assertIn('could not refresh', text)
                self.assertNotIn('UNTRUSTED', text)
                self.assertNotIn('/actions/runs/9', text)

    def test_unexplained_failure_or_unknown_write_keeps_notice(self):
        for state in ('failed', 'uncertain'):
            with self.subTest(state=state):
                text = alerts.github_alert_text({'state': state, 'result': outcome(status=state)},
                                               notification_scope='actions_only')
                self.assertIn('GitHub maintenance', text)
                self.assertIn('before retrying', text)

    def test_later_success_resolves_prior_errors_and_merged_blocker(self):
        earlier = outcome(status='retryable_failure', errors=[{'repository': 'owner/repo'}],
                          actions=[{'repository': 'owner/repo', 'number': 12, 'state': 'blocked'}])
        later = outcome(actions=[{'repository': 'owner/repo', 'number': 12, 'state': 'merged'}])
        run = {'state': 'succeeded', 'attempt_records': [{'result': earlier}], 'result': later}
        self.assertIsNone(alerts.github_alert_text(run, notification_scope='actions_only'))

    def test_host_default_overrides_executor_attempt_to_hide_notices(self):
        run = self.finish(outcome(host_github_notification_scope='actions_only', notification_scope='actions_only'))
        self.assertEqual(run['result']['host_github_notification_scope'], 'all')
        self.assertIn('/actions/runs/9', run['result']['host_github_alert_text'])
        self.assertEqual(len(list(service.social_notices(run))), 2)

    def test_host_actions_only_overrides_executor_attempt_to_expand_notices(self):
        run = self.finish(outcome(host_github_notification_scope='all'), scope='actions_only')
        self.assertEqual(run['result']['host_github_notification_scope'], 'actions_only')
        self.assertIsNone(run['result']['host_github_alert_text'])
        self.assertEqual(list(service.social_notices(run)), [])
        self.assertEqual(run['result']['events'], observations())

    def test_model_cannot_define_scope_or_forge_inventory_policy(self):
        spec = {'kind': 'model-analysis', 'interval_seconds': 3600,
                'task': {'prompt': 'Fixture', 'workdir': str(self.root), 'input_files': []},
                'models': [{'backend': 'fcc', 'model': 'north'}]}
        bad = copy.deepcopy(spec)
        bad['task']['notification_scope'] = 'actions_only'
        with self.assertRaises(ValueError):
            self.store.create(bad, 'model-policy')
        job = self.store.create(spec, 'model')['job_id']
        run = self.store.tick(job, executor=lambda *_: outcome(
            host_github_notification_scope='actions_only', host_task_label='GitHub maintenance',
            host_task_label_version=1, host_github_alert_version=1))['run']
        self.assertNotIn('host_github_notification_scope', run['result'])
        self.assertNotIn('host_github_alert_version', run['result'])
        self.assertEqual(len(list(service.social_notices(run))), 2)

    def test_legacy_or_noninventory_scope_fields_do_not_suppress_social_events(self):
        base = {'occurrence_id': 'legacy', 'result': outcome()}
        self.assertEqual(len(list(service.social_notices(base))), 2)
        for marker in ({'host_github_notification_scope': 'actions_only'},
                       {'host_task_label': 'GitHub maintenance', 'host_github_notification_scope': 'actions_only'},
                       {'host_task_label_version': 1, 'host_task_label': 'owner/repo',
                        'host_github_alert_version': 1, 'host_github_notification_scope': 'actions_only'}):
            with self.subTest(marker=marker):
                self.assertEqual(len(list(service.social_notices({**base, 'result': outcome(**marker)}))), 2)

    def test_frozen_action_delivery_survives_failed_enqueue_and_restart(self):
        action = {'repository': 'owner/repo', 'number': 12, 'state': 'merge_uncertain'}
        run = self.finish(outcome(status='uncertain', replay_safe=False, actions=[action]), scope='actions_only')
        outbox = mock.Mock()
        outbox.flush.return_value = []
        outbox.enqueue.side_effect = OSError('queue unavailable')
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox), \
                mock.patch.object(alerts, 'github_alert_text', side_effect=AssertionError('must not regenerate')):
            with self.assertRaises(OSError):
                service.deliver_completed(self.store, self.state, '/unused')
            first = outbox.enqueue.call_args.args
            self.assertFalse((self.state / 'delivery.cursor').exists())
            outbox.enqueue.reset_mock(side_effect=True)
            reopened = tasks.RecurringStore(self.state)
            service.deliver_completed(reopened, self.state, '/unused')
        self.assertEqual(outbox.enqueue.call_count, 1)
        self.assertEqual(outbox.enqueue.call_args.args, first)
        self.assertIn('/pull/12', first[1])
        self.assertNotIn('/actions/runs/9', first[1])
        self.assertEqual(first[0], 'schedule:' + run['occurrence_id'])


class ScanningContextTests(unittest.TestCase):
    def document(self, rows):
        return {'repository': 'owner/repo', 'inventory_attempt_at': '2026-10-27T00:00:00Z',
                'inventory_freshness': {'observed_at': '2026-10-27T00:00:00Z',
                    'expires_at': '2026-10-27T12:00:00Z', 'max_age_seconds': 43200},
                'evidence': {}, 'code_scanning': rows, 'maintenance_actions': [],
                'observation_errors': [], 'observation_quality': {'metadata_current': True,
                    'code_scanning_current': True, 'code_scanning_requested': True}}

    def test_severity_findings_precede_policy_rows_without_changing_counts(self):
        rows = {str(i): {'number': i, 'rule': 'Policy', 'severity': None, 'tool': 'Scorecard'}
                for i in range(1, 140)}
        for i in range(200, 206):
            rows[str(i)] = {'number': i, 'rule': 'Code finding', 'severity': 'high',
                           'tool': 'CodeQL', 'ref': 'refs/heads/main', 'commit_sha': 'a' * 40,
                           'url': 'https://github.com/owner/repo/security/code-scanning/' + str(i)}
        source = self.document(rows)
        before = copy.deepcopy(source)
        view = analysis.compact_triage_v3(source)['code_scanning']
        self.assertEqual(view['observed_open_count'], 145)
        retained = view['retained_observations']
        self.assertEqual(retained['sample_count'], 145)
        self.assertEqual(retained['omitted_rows'], 140)
        self.assertEqual(len(retained['rows']), 5)
        self.assertTrue(all(row['tool'] == 'CodeQL' for row in retained['rows']))
        self.assertEqual(retained['rows'][0]['commit_sha'], 'a' * 40)
        self.assertEqual(retained['rows'][0]['url'], rows['205']['url'])
        self.assertEqual(source, before)

    def test_context_upgrade_is_quiet_but_changed_rule_still_notifies(self):
        old = {'8': {'number': 8, 'rule': 'Policy', 'severity': None, 'message': 'Review',
                     'url': 'https://github.com/owner/repo/security/code-scanning/8', 'location': {}}}
        current = copy.deepcopy(old)
        current['8'].update(tool='Scorecard', ref='refs/heads/main', commit_sha='a' * 40)
        before = {'code_scanning': {'owner/repo': old}}
        after = {'code_scanning': {'owner/repo': current}}
        self.assertEqual(github.diff_snapshots(before, after), [])
        self.assertEqual(analysis.notification_facts(self.document(old), []),
                         analysis.notification_facts(self.document(current), []))
        current['8']['rule'] = 'Changed policy'
        self.assertEqual(len(github.diff_snapshots(before, after)), 1)
        self.assertNotEqual(analysis.notification_facts(self.document(old), []),
                            analysis.notification_facts(self.document(current), []))

    def test_collector_keeps_tool_revision_context_and_prompt_stays_bounded(self):
        from test_github_maintenance import FakeClient
        client = FakeClient()
        original = client.pages
        row = {'number': 8, 'rule': {'id': 'Policy'}, 'tool': {'name': 'Scorecard'},
               'html_url': 'https://github.com/owner/repo/security/code-scanning/8',
               'most_recent_instance': {'ref': 'refs/heads/main', 'commit_sha': 'a' * 40,
                                       'message': {'text': 'Review'}, 'location': {}}}
        client.pages = lambda endpoint, **kwargs: [row] if '/code-scanning/alerts' in endpoint else original(endpoint, **kwargs)
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')):
                github.run_maintenance({'owners': ['owner'], 'code_scanning_repos': ['owner/repo']},
                                       Path(tmp), client=client)
            saved = json.loads((Path(tmp) / 'snapshot.json').read_text())['code_scanning']['owner/repo']['8']
        self.assertEqual(saved['tool'], 'Scorecard')
        self.assertEqual(saved['ref'], 'refs/heads/main')
        self.assertEqual(saved['commit_sha'], 'a' * 40)
        self.assertIn('policy warning is not an established code defect', analysis.TRIAGE_V3_PROMPT)
        self.assertLess(len(analysis.TRIAGE_V3_PROMPT.encode()), 2000)


if __name__ == '__main__':
    unittest.main()
