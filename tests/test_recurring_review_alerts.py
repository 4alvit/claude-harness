"""Durable review alert grouping with synthetic local state and no API calls."""
import copy
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import recurring_review_alerts as alerts
import recurring_service as service
import telegram_delivery


class ReviewAlertTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name).resolve() / "scheduler's state"
        self.state.mkdir(mode=0o700)
        self.now = 1000.0
        self.journal = alerts.ReviewAlertJournal(self.state / 'review-alerts', clock=lambda: self.now)
        self.outbox = mock.Mock()
        self.outbox.flush.return_value = []
        self.rows = []
        self.store = mock.Mock()
        self.store.list_runs.side_effect = lambda limit, after_sequence, **kw: [
            row for row in self.rows if row['sequence'] > after_sequence][:limit]

    def run_row(self, number, reason='worker_closure_unverified', cleanup='process_inspection_unavailable'):
        row = {'sequence': number, 'job_id': 'schedule-' + f'{number:032x}',
               'occurrence_id': 'occurrence-' + f'{number:032x}', 'state': 'uncertain',
               'result': {'host_task_label_version': 1, 'host_task_label': f'fixture/project-{number}',
                          'host_notification': {'version': 3, 'policy': 'inventory_owned_review',
                                                'notify': True, 'attempts': 1, 'max_attempts': 3,
                                                'retry_state': 'paused',
                                                'incident': {'state': 'uncertain', 'reason': reason}}}}
        if cleanup is not None:
            row['result']['host_notification']['cleanup_reason'] = cleanup
        return row

    def deliver(self):
        with mock.patch.object(alerts, 'ReviewAlertJournal', return_value=self.journal), \
                mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=self.outbox):
            return service.deliver_completed(self.store, self.state, '/unused/config')

    def test_matching_failures_across_repositories_have_one_alert_and_complete_journal(self):
        self.rows = [self.run_row(number) for number in range(1, 107)]
        self.deliver()
        self.deliver()
        self.outbox.enqueue.assert_called_once()
        key, text = self.outbox.enqueue.call_args.args
        self.assertEqual(key, 'schedule:' + self.rows[0]['occurrence_id'])
        self.assertIn('one alert per hour', text)
        self.assertIn('Every occurrence stays in local history', text)
        inspect = text.split('Local evidence (run on the scheduler host):\n')[1].splitlines()[0]
        listing = text.split('Recent runs on the scheduler host:\n')[1]
        self.assertEqual(shlex.split(inspect)[-2:], ['inspect', self.rows[0]['occurrence_id']])
        self.assertEqual(shlex.split(listing), [str(service.ROOT / 'bin/harness-schedule'),
                         '--state-dir', str(self.state), 'runs', '--limit', '1000'])
        for row in self.rows:
            record = self.journal.get(row['occurrence_id'])
            self.assertEqual(record['decision'], 'alert' if row['sequence'] == 1 else 'cooldown')
            self.assertEqual((record['notice_key'], record['notice_text']), (key, text))
        self.assertEqual((self.state / 'delivery.cursor').read_text(), '106')

    def test_different_reason_or_cleanup_code_notifies_separately(self):
        self.rows = [self.run_row(1), self.run_row(2, 'proxy_stream_closure_unverified', 'liveness_seal_failed'),
                     self.run_row(3, cleanup='worker_cleanup_deadline')]
        self.deliver()
        self.assertEqual(self.outbox.enqueue.call_count, 3)

    def test_new_occurrence_after_cooldown_notifies_without_reannouncing_old_suppression(self):
        self.rows = [self.run_row(1)]
        self.deliver()
        self.now += alerts.COOLDOWN_SECONDS - 1
        self.rows.append(self.run_row(2))
        self.deliver()
        self.assertEqual(self.outbox.enqueue.call_count, 1)
        self.now += 1
        self.rows.append(self.run_row(3))
        self.deliver()
        self.assertEqual(self.outbox.enqueue.call_count, 2)
        self.assertEqual(self.outbox.enqueue.call_args.args[0], 'schedule:' + self.rows[2]['occurrence_id'])
        self.assertEqual(self.journal.get(self.rows[1]['occurrence_id'])['decision'], 'cooldown')

    def test_cursor_replay_reuses_frozen_bytes_without_calling_formatter_or_extending_cooldown(self):
        self.rows = [self.run_row(1), self.run_row(2)]
        self.deliver()
        original = self.outbox.enqueue.call_args.args
        first_handoff = self.journal.get(self.rows[0]['occurrence_id'])['handed_off_at']
        self.now += 30
        (self.state / 'delivery.cursor').unlink()
        with mock.patch.object(service, 'summarize_run', side_effect=AssertionError('must use frozen text')):
            self.deliver()
        self.assertEqual([call.args for call in self.outbox.enqueue.call_args_list], [original, original])
        self.assertEqual(self.journal.get(self.rows[0]['occurrence_id'])['handed_off_at'], first_handoff)

    def test_interrupted_reservation_reenqueues_original_alert_after_long_outage(self):
        self.rows = [self.run_row(1)]
        self.outbox.enqueue.side_effect = ValueError('synthetic outbox failure')
        with self.assertRaises(ValueError):
            self.deliver()
        frozen = self.outbox.enqueue.call_args.args
        self.assertFalse((self.state / 'delivery.cursor').exists())
        self.assertIsNone(self.journal.get(self.rows[0]['occurrence_id'])['handed_off_at'])
        self.journal = alerts.ReviewAlertJournal(self.state / 'review-alerts', clock=lambda: self.now)
        self.now += alerts.COOLDOWN_SECONDS * 2
        self.rows.append(self.run_row(2))
        self.outbox.enqueue.side_effect = None
        self.deliver()
        self.assertEqual([call.args for call in self.outbox.enqueue.call_args_list], [frozen, frozen])
        self.assertEqual(self.journal.get(self.rows[0]['occurrence_id'])['handed_off_at'], self.now)
        self.assertEqual(self.journal.get(self.rows[1]['occurrence_id'])['decision'], 'cooldown')

    def test_crash_after_enqueue_before_handoff_replays_same_outbox_key(self):
        self.rows = [self.run_row(1)]
        with mock.patch.object(self.journal, 'mark_enqueued', side_effect=ValueError('synthetic interruption')):
            with self.assertRaises(ValueError):
                self.deliver()
        frozen = self.outbox.enqueue.call_args.args
        self.assertFalse((self.state / 'delivery.cursor').exists())
        self.deliver()
        self.assertEqual([call.args for call in self.outbox.enqueue.call_args_list], [frozen, frozen])
        self.assertEqual((self.state / 'delivery.cursor').read_text(), '1')

    def test_host_suppression_does_not_start_or_extend_group_cooldown(self):
        quiet = self.run_row(1)
        quiet['result']['host_notification']['notify'] = False
        self.rows = [quiet, self.run_row(2)]
        self.deliver()
        self.outbox.enqueue.assert_called_once()
        self.assertEqual(self.journal.get(quiet['occurrence_id'])['decision'], 'host_suppressed')
        self.assertIsNone(self.journal.get(quiet['occurrence_id'])['notice_key'])
        self.assertEqual(self.journal.get(self.rows[1]['occurrence_id'])['decision'], 'alert')

    def test_success_legacy_and_real_inventory_keep_existing_delivery_policy(self):
        success = self.run_row(1)
        success['state'] = 'succeeded'
        success['result']['host_notification']['notify'] = False
        legacy = self.run_row(2)
        legacy['result']['host_notification']['version'] = 2
        inventory = {'sequence': 3, 'occurrence_id': 'occurrence-' + 'f' * 32, 'state': 'succeeded',
                     'result': {'notify': True, 'host_task_label_version': 1,
                                'host_task_label': 'GitHub maintenance', 'host_github_alert_version': 1,
                                'host_github_alert_text': 'GitHub updates\nfixture/project CI failed\n'
                                                          'https://github.com/fixture/project/actions/runs/42'}}
        self.rows = [success, legacy, inventory]
        self.deliver()
        self.assertEqual([call.args[1] for call in self.outbox.enqueue.call_args_list],
                         [service.summarize_run(legacy), inventory['result']['host_github_alert_text']])
        for row in self.rows:
            self.assertIsNone(self.journal.get(row['occurrence_id']))

    def test_unknown_or_untrusted_fields_never_suppress_alerts(self):
        original = self.run_row(1)
        variants = []
        for field, value in [('cleanup_reason', 'SECRET diagnostic'), ('version', 2), ('notify', 'false')]:
            row = copy.deepcopy(original)
            row['result']['host_notification'][field] = value
            variants.append(row)
        row = copy.deepcopy(original)
        row['result']['host_notification']['incident']['reason'] = 'executor_exception'
        variants.append(row)
        row = copy.deepcopy(original)
        row['result']['host_notification']['incident']['state'] = 'failed'
        variants.append(row)
        for row in variants:
            self.assertIsNone(alerts.lifecycle_identity(row))

    def test_journal_rejects_symlink_and_public_database(self):
        root = self.state / 'linked'
        root.symlink_to(self.journal.root)
        with self.assertRaises(ValueError):
            alerts.ReviewAlertJournal(root)
        self.journal.path.chmod(0o644)
        with self.assertRaises(ValueError):
            alerts.ReviewAlertJournal(self.journal.root)


if __name__ == '__main__':
    unittest.main()
