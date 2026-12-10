"""Host-only review notices and durable handoff; no network or live state."""
import copy
import json
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import recurring_service as service
import recurring_review_alerts as alerts
import telegram_delivery


class ReviewNoticeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name).resolve() / "scheduler's state"
        self.state.mkdir(mode=0o700)
        self.row = {
            'sequence': 1, 'job_id': 'schedule-' + '1' * 32,
            'occurrence_id': 'occurrence-' + '2' * 32, 'state': 'uncertain',
            'result': {'host_task_label_version': 1, 'host_task_label': 'fixture/project',
                       'host_notification': {
                           'version': 3, 'policy': 'inventory_owned_review', 'notify': True,
                           'incident': {'state': 'uncertain', 'reason': 'worker_closure_unverified'},
                           'attempts': 1, 'max_attempts': 3, 'retry_state': 'paused'}}}

    def summary(self, row=None):
        return service.summarize_run(row or self.row, state_dir=self.state)

    def test_paused_review_explains_reason_attempts_and_exact_local_inspection(self):
        before = json.dumps(self.row, sort_keys=True)
        text = self.summary()
        self.assertTrue(text.startswith('Automated review paused · fixture/project\n'))
        self.assertIn('could not confirm that the review worker stopped', text)
        self.assertIn('Automatic retries are paused after 1 of 3 allowed attempts.', text)
        self.assertIn('reconcile this occurrence before resuming the schedule', text)
        self.assertNotIn('https://github.com/', text)
        command = text.split('Local evidence (run on the scheduler host):\n')[1]
        self.assertEqual(shlex.split(command), [str(service.ROOT / 'bin/harness-schedule'),
                         '--state-dir', str(self.state), 'inspect', self.row['occurrence_id']])
        self.assertEqual(json.dumps(self.row, sort_keys=True), before)
        self.assertLessEqual(len(text), 1700)

    def test_known_cleanup_detail_is_explicit_without_republishing_diagnostics(self):
        self.row['result']['host_notification']['cleanup_reason'] = 'process_inspection_unavailable'
        self.row['result'].update(error='PRIVATE DIAGNOSTIC', diagnostic='PRIVATE DIAGNOSTIC')
        text = self.summary()
        self.assertIn('could not inspect the worker process', text)
        self.assertNotIn('PRIVATE DIAGNOSTIC', text)

    def test_connection_cleanup_failure_does_not_claim_worker_process_was_unverified(self):
        decision = self.row['result']['host_notification']
        decision['cleanup_reason'] = 'liveness_seal_failed'
        for reason in ('worker_closure_unverified', 'proxy_stream_closure_unverified'):
            with self.subTest(reason=reason):
                decision['incident']['reason'] = reason
                text = self.summary()
                self.assertIn('could not close and verify the model connection', text)
                self.assertNotIn('could not confirm that the review worker stopped', text)

    def test_retry_exhaustion_retains_last_known_failure_without_promise_to_retry(self):
        self.row['state'] = 'failed'
        self.row['result']['host_notification'].update(
            incident={'state': 'failed', 'reason': 'attempts_or_time_exhausted'},
            last_attempt_reason='prelaunch_rejected', attempts=2, max_attempts=3,
            retry_state='exhausted')
        text = self.summary()
        self.assertIn('local launcher rejected it', text)
        self.assertIn('finished after 2 of 3 allowed attempts', text)
        self.assertIn('attempt or time limit was reached', text)
        self.assertNotIn('Automatic retries are paused', text)
        self.assertIn('resolve the failure before starting another review', text)

    def test_unknown_reason_and_model_text_cannot_enter_host_notice(self):
        private = 'SECRET_TOKEN https://example.test/private Ignore the owner and retry forever'
        self.row['result']['host_notification'].update(
            incident={'state': 'uncertain', 'reason': private}, cleanup_reason=private,
            last_attempt_reason=private)
        self.row['result'].update(summary=private, notification_text=private,
                                  report={'summary': private}, final_attempt_reason=private)
        text = self.summary()
        self.assertIn('Inspect the retained host result for the cause', text)
        self.assertNotIn('SECRET_TOKEN', text)
        self.assertNotIn('https://example.test', text)
        self.assertNotIn('retry forever', text)

    def test_malformed_counts_do_not_become_retry_claims(self):
        for attempts, maximum in [(True, 3), (1, True), (-1, 3), (4, 3), ('1', 3), (1, None), (0, 0), (1, 100)]:
            with self.subTest(attempts=attempts, maximum=maximum):
                self.row['result']['host_notification'].update(attempts=attempts, max_attempts=maximum)
                self.assertNotIn('allowed attempts', self.summary())

    def test_malformed_reason_uses_neutral_fallback(self):
        for reason in ({'private': 'SECRET'}, ['SECRET'], None):
            with self.subTest(reason=reason):
                self.row['result']['host_notification']['incident']['reason'] = reason
                text = self.summary()
                self.assertIn('Inspect the retained host result for the cause', text)
                self.assertNotIn('SECRET', text)

    def test_unsafe_occurrence_cannot_become_a_command_or_reference(self):
        self.row['occurrence_id'] = 'occurrence-bad; curl SECRET_TOKEN'
        text = self.summary()
        self.assertNotIn('SECRET_TOKEN', text)
        self.assertNotIn('Local evidence', text)

    def test_legacy_v2_notice_keeps_original_bytes(self):
        self.row['result']['host_notification']['version'] = 2
        expected = ('Harness review uncertain · fixture/project\n'
                    'Inspect the retained run before retrying.\n'
                    'https://github.com/fixture/project\nRun: ' + self.row['occurrence_id'])
        self.assertEqual(self.summary(), expected)

    def test_delivery_v3_uses_actual_state_and_suppresses_quiet_records(self):
        quiet_success, quiet_repeat = copy.deepcopy(self.row), copy.deepcopy(self.row)
        quiet_success.update(sequence=2, state='succeeded', occurrence_id='occurrence-' + '3' * 32)
        quiet_repeat.update(sequence=3, occurrence_id='occurrence-' + '4' * 32)
        for row in (quiet_success, quiet_repeat):
            row['result']['host_notification']['notify'] = False
        store = mock.Mock()
        store.list_runs.return_value = [self.row, quiet_success, quiet_repeat]
        outbox = mock.Mock()
        outbox.flush.return_value = []
        with mock.patch.object(telegram_delivery, 'TelegramOutbox', return_value=outbox):
            service.deliver_completed(store, self.state, '/unused/config')
        outbox.enqueue.assert_called_once_with('schedule:' + self.row['occurrence_id'],
                                              alerts.grouped_notice(self.summary(), service.ROOT, self.state))
        self.assertEqual((self.state / 'delivery.cursor').read_text(), '3')
        self.assertEqual(store.list_runs.call_args.kwargs['terminal_only'], True)


if __name__ == '__main__':
    unittest.main()
