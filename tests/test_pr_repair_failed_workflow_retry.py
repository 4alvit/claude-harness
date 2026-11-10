"""One opt-in failed-workflow retry: real SQLite, fake GitHub, no subprocesses."""
import copy
import json
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import github_pr_repair as repair
import test_github_pr_repair as fixtures

REPO, HEAD, TARGET = fixtures.REPO, fixtures.HEAD, fixtures.TARGET
WORKFLOW = '.github/workflows/ci.yml'
RUN = f'repos/{REPO}/actions/runs/100'
POST = RUN + '/rerun-failed-jobs'


def policy(**extra):
    extra.setdefault('failed_workflow_reruns', {REPO: [WORKFLOW]})
    return fixtures.config(**extra)


class FailedWorkflowRetry(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'state'
        self.store = repair.RepairStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.client = fixtures.Client()
        self.client.responses['user'] = {'login': '4alvit'}
        self.client.responses[POST] = {}
        self.client.page_responses[f'repos/{REPO}/pulls?state=open'] = [{'number': 1}]
        self.api = repair.GitHubRepair(self.client, policy())
        self.api.inventory = lambda: [REPO]
        self.dispatch = fixtures.Dispatch()

    def tick(self, now=1000):
        # Isolate the per-PR transition from the separately tested fleet cursor.
        self.store.set_cursor(None)
        with patch.object(repair.time, 'time', return_value=now):
            return repair.reconcile(self.api, self.store, self.dispatch, self.api.config, now)

    def posts(self):
        return [c for c in self.client.calls if c[1] == 'POST']

    def intent(self):
        return self.store.retry_intent(REPO, 1, HEAD)

    def advance_run(self, attempt=2, status='completed', conclusion='failure'):
        row = self.client.responses[RUN]
        row.update(run_attempt=attempt, status=status, conclusion=conclusion)
        self.client.page_responses[f'repos/{REPO}/actions/runs?event=pull_request&head_sha={HEAD}'] = [copy.deepcopy(row)]
        self.client.responses[f'repos/{REPO}/actions/jobs/200'].update(run_attempt=attempt, status=status, conclusion=conclusion)
        self.client.page_responses[f'repos/{REPO}/commits/{HEAD}/check-runs?filter=latest'][0].update(status=status, conclusion=conclusion)

    def test_default_off_and_empty_preserve_policy_digest_and_worker_path(self):
        a, b = fixtures.config(), fixtures.config(failed_workflow_reruns={})
        self.assertEqual(a, b)
        self.assertEqual(repair._policy_digest(a), repair._policy_digest(b))
        self.api.config = a
        self.assertEqual(self.tick()['actions'][0]['kind'], 'dispatched')
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertFalse(self.posts())

    def test_policy_rejects_wildcard_untrusted_foreign_and_empty_paths(self):
        for value in ({'*': [WORKFLOW]}, {REPO: ['.github/workflows/*.yml']},
                      {REPO: ['.github/workflows/untrusted.yml']}, {'foreign/repo': [WORKFLOW]},
                      {REPO: []}, {REPO: True}, []):
            with self.subTest(value=value), self.assertRaises(repair.MaintenanceError):
                policy(failed_workflow_reruns=value)

    def test_cap_episode_and_journal_exist_before_single_failed_jobs_post(self):
        def post(*args):
            self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_intent')
            self.assertEqual(self.store.get(REPO, 1)['rerun'], self.intent())
            events = [x[0] for x in self.store.db.execute('SELECT event FROM journal')]
            self.assertIn('rerun_intent', events)
            self.assertEqual(args[2], {'enable_debug_logging': False})
            return {}
        self.client.responses[POST] = post
        out = self.tick()
        self.assertEqual(out['actions'][0]['kind'], 'failed_workflow_retry_requested')
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.store.get(REPO, 1)['round'], 0)
        self.assertEqual(self.intent()['deadline_at'], 4600)
        self.assertFalse(self.dispatch.tasks)
        self.tick(1120)
        self.assertEqual(len(self.posts()), 1)

    def test_final_actor_failure_consumes_cap_without_post(self):
        self.client.responses['user'] = {'login': 'other'}
        self.tick()
        self.assertFalse(self.posts())
        self.assertIsNotNone(self.intent())
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')

    def test_other_pr_hold_does_not_block_exact_unheld_pr(self):
        self.api.config = policy(holds={REPO + '#2': 'other owner'})
        self.tick()
        self.assertEqual(len(self.posts()), 1)

    def test_current_repo_pr_and_branch_holds_block_before_post(self):
        for extra in ({'holds': {REPO: 'owner'}}, {'holds': {REPO + '#1': 'owner'}},
                      {'held_head_refs': {REPO: ['fix/*']}}):
            with self.subTest(extra=extra):
                self.api.config = policy(**extra)
                self.tick()
                self.assertFalse(self.posts())
                self.assertIsNone(self.intent())

    def test_final_authority_changes_are_held_and_never_posted(self):
        changes = [
            lambda: self.client.responses[f'repos/{REPO}/pulls/1']['head'].update(sha='f' * 40),
            lambda: self.client.responses[f'repos/{REPO}/git/ref/heads/main']['object'].update(sha='f' * 40),
            lambda: self.client.responses[RUN].update(run_attempt=2),
            lambda: self.client.responses[f'repos/{REPO}/actions/workflows/77'].update(path='.github/workflows/other.yml'),
            lambda: self.api.config['holds'].update({REPO + '#1': 'owner acquired before POST'}),
        ]
        for change in changes:
            with self.subTest(change=change):
                # A fresh store/client for each final-preflight change.
                self.store.close()
                self.setUp()
                original = self.store.reserve_retry
                def reserve(*args):
                    result = original(*args)
                    change()
                    return result
                with patch.object(self.store, 'reserve_retry', side_effect=reserve):
                    self.tick()
                self.assertFalse(self.posts())
                self.assertIsNotNone(self.intent())
                self.assertEqual(self.store.get(REPO, 1)['status'], 'held')

    def test_nonfailed_or_inflight_runs_are_never_retry_candidates(self):
        for conclusion, status in [('success', 'completed'), ('cancelled', 'completed'),
                                   ('startup_failure', 'completed'), (None, 'in_progress')]:
            self.advance_run(1, status, conclusion)
            observation = self.api.observe(REPO, 1)
            self.assertIsNone(self.api.retry_candidate(observation))
        self.assertFalse(self.posts())

    def test_old_target_and_workflow_run_are_not_retry_authority(self):
        self.client.responses[RUN]['pull_requests'][0]['base']['sha'] = 'e' * 40
        self.client.page_responses[f'repos/{REPO}/actions/runs?event=pull_request&head_sha={HEAD}'] = [copy.deepcopy(self.client.responses[RUN])]
        self.assertIsNone(self.api.retry_candidate(self.api.observe(REPO, 1)))
        self.client.responses[RUN]['event'] = 'workflow_run'
        self.client.page_responses[f'repos/{REPO}/actions/runs?event=pull_request&head_sha={HEAD}'] = []
        self.assertIsNone(self.api.retry_candidate(self.api.observe(REPO, 1)))

    def test_uncertain_ack_reopen_is_read_only_and_keeps_deadline(self):
        self.client.responses[POST] = repair.GitHubError('lost response')
        self.tick()
        self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_uncertain')
        original = copy.deepcopy(self.intent())
        self.store.close()
        self.store = repair.RepairStore(self.path)
        self.client.responses[POST] = {}
        self.tick(1120)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.intent(), original)
        self.advance_run(2, 'in_progress', None)
        self.tick(1240)
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse(self.dispatch.tasks)

    def test_crash_after_intent_before_post_never_dispatches_post_on_restart(self):
        with patch.object(self.api, 'request_failed_workflow_retry', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.tick()
        self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_intent')
        self.store.close()
        self.store = repair.RepairStore(self.path)
        self.tick(1120)
        self.assertFalse(self.posts())
        self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_intent')

    def test_unexpected_exception_after_post_is_uncertain_not_preflight(self):
        self.client.responses[POST] = OSError('lost transport')
        self.tick()
        self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_uncertain')
        self.assertEqual(len(self.posts()), 1)
        self.tick(1120)
        self.assertEqual(len(self.posts()), 1)

    def test_held_retry_is_not_an_unused_episode_after_policy_toggle(self):
        self.client.responses['user'] = {'login': 'other'}
        self.tick()
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.api.config = dict(fixtures.config(), apply=False)
        self.tick(1120)
        self.api.config = policy(backoff_seconds=121)
        self.tick(1240)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.posts())
        self.assertFalse(self.dispatch.tasks)

    def test_existing_held_round_zero_is_not_reopened_by_opt_in(self):
        old = fixtures.config()
        self.store.save({'repository': REPO, 'pull_request': 1, 'origin_head': HEAD, 'current_head': HEAD,
            'round': 0, 'status': 'held', 'policy_sha256': repair._policy_digest(old), 'next_at': 1000,
            'worker_open': False, 'reason': 'prior_validation_failure'}, 1000, 'fixture_prior_hold')
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertIsNone(self.intent())
        self.assertFalse(self.posts())
        self.assertFalse(self.dispatch.tasks)

    def test_default_off_retains_legacy_unused_policy_adoption_behavior(self):
        old = fixtures.config(backoff_seconds=121)
        self.api.config = fixtures.config()
        self.store.save({'repository': REPO, 'pull_request': 1, 'origin_head': HEAD, 'current_head': HEAD,
            'round': 0, 'status': 'held', 'policy_sha256': repair._policy_digest(old), 'next_at': 1000,
            'worker_open': False, 'reason': 'prior_validation_failure'}, 1000, 'fixture_prior_hold')
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'running')
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertFalse(self.posts())

    def test_local_expiry_precedes_read_backoff_without_api_calls(self):
        self.tick()
        key = f'read:pr:{REPO}#1'
        self.store.set_cursor({'next_at': 9000, 'failures': 5}, key)
        episode = self.store.get(REPO, 1)
        episode['next_at'] = 9000
        self.store.save(episode, 4000, 'fixture_backoff')
        calls = len(self.client.calls)
        self.tick(4600)
        self.assertEqual(len(self.client.calls), calls)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')

    def test_deadline_expiring_after_intent_prevents_post(self):
        reserve = self.store.reserve_retry
        def delayed(*args):
            result = reserve(*args)
            repair.time.time.return_value = 4600
            return result
        with patch.object(self.store, 'reserve_retry', side_effect=delayed):
            self.tick()
        self.assertIsNotNone(self.intent())
        self.assertFalse(self.posts())
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')

    def test_late_readback_cannot_accept_terminal_attempt(self):
        self.tick()
        self.advance_run(2, 'completed', 'success')
        with patch.object(repair.time, 'time', return_value=4600):
            repair.reconcile(self.api, self.store, self.dispatch, self.api.config, now=4500)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertEqual(len(self.posts()), 1)

    def test_cap_survives_head_roundtrip_restart_and_policy_toggle(self):
        self.tick()
        original = copy.deepcopy(self.intent())
        episode = self.store.get(REPO, 1)
        episode.update(current_head='d' * 40, status='observed', round=0)
        self.store.save(episode, 1100, 'external_head_change')
        self.store.close()
        self.store = repair.RepairStore(self.path)
        self.api.config = fixtures.config()
        self.assertEqual(self.intent(), original)
        self.api.config = policy()
        episode.update(current_head=HEAD, policy_sha256=repair._policy_digest(self.api.config))
        self.store.save(episode, 1120, 'external_head_return')
        self.tick(1240)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.intent(), original)
        self.assertEqual(len(self.dispatch.tasks), 1)

    def test_unique_cap_insert_does_not_overwrite_original_intent(self):
        self.tick()
        original = copy.deepcopy(self.intent())
        episode = self.store.get(REPO, 1)
        changed = copy.deepcopy(original)
        changed['created_at'] += 100
        changed['deadline_at'] += 100
        self.assertFalse(self.store.reserve_retry(episode, changed, 1100))
        self.assertEqual(self.intent(), original)

    def test_state_budget_blocks_intent_and_write(self):
        with patch.object(self.store, 'admission_available', return_value=False):
            self.tick()
        self.assertIsNone(self.intent())
        self.assertFalse(self.posts())
        self.assertFalse(self.dispatch.tasks)

    def test_failed_episode_write_rolls_back_cap_before_any_post(self):
        self.store.db.execute("CREATE TRIGGER reject_retry BEFORE UPDATE ON episodes "
            "WHEN NEW.payload LIKE '%rerun_intent%' BEGIN SELECT RAISE(ABORT, 'fixture storage failure'); END")
        self.store.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.tick()
        self.assertIsNone(self.intent())
        self.assertEqual(self.store.get(REPO, 1)['status'], 'observed')
        self.assertFalse(self.posts())

    def test_completed_next_attempt_requires_fresh_whole_pr_green(self):
        self.tick()
        self.advance_run(2, 'completed', 'success')
        self.assertEqual(self.tick(1120)['actions'][0]['kind'], 'rerun_attempt_terminal')
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')
        self.tick(1240)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'green')
        self.assertEqual(len(self.posts()), 1)

    def test_successful_run_cannot_replace_missing_required_check(self):
        self.api.config = policy(required_contexts={'*': ['unit', 'second-required']})
        self.tick()
        self.advance_run(2, 'completed', 'success')
        self.tick(1120)
        self.tick(1240)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')
        self.assertEqual(self.api.observe(REPO, 1)['ci_state'], 'unknown')
        self.assertFalse(self.dispatch.tasks)

    def test_failed_next_attempt_preserves_existing_worker_round_cap(self):
        self.tick()
        self.advance_run()
        self.tick(1120)
        episode = self.store.get(REPO, 1)
        episode['round'] = self.api.config['max_rounds']
        self.store.save(episode, 1120, 'fixture_prior_rounds')
        self.tick(1240)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'exhausted')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_expiry_and_unexpected_attempt_hold_without_cancel_or_replay(self):
        self.tick()
        self.advance_run(3)
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse(self.dispatch.cancelled)
        episode = self.store.get(REPO, 1)
        episode['status'] = 'rerun_uncertain'
        self.store.save(episode, 1200, 'fixture_uncertain')
        self.tick(4600)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertEqual(self.intent()['deadline_at'], 4600)
        self.assertEqual(len(self.posts()), 1)

    def test_malformed_recovery_metadata_and_intent_hold_without_replay(self):
        self.tick()
        self.client.responses[RUN] = {'repository': None}
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        episode = self.store.get(REPO, 1)
        episode.update(status='rerun_uncertain', rerun=None)
        self.store.save(episode, 1240, 'fixture_malformed_intent')
        self.tick(1240)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertEqual(len(self.posts()), 1)

    def optional_metadata(self):
        import test_pr_repair_optional_metadata as metadata
        client,config=metadata.setup_metadata()
        client.responses['user']={'login':'4alvit'}
        client.responses[POST]={}
        self.client=client
        config['failed_workflow_reruns']={REPO:[WORKFLOW]}
        self.api=repair.GitHubRepair(client,config)
        self.api.inventory=lambda:[REPO]
        mock=patch.object(repair,'live_required_checks',return_value={'checks':[{'context':'unit','app_id':15368}],'fingerprint':'1'*64,'not_evaluated_types':[]})
        mock.start();self.addCleanup(mock.stop)
        return metadata

    def drift_optional_metadata(self, metadata):
        self.client.responses[metadata.PREFIX+'/actions/runs/120']['created_at']='2026-11-09T00:02:00Z'
        for row in self.client.page_responses[metadata.CAT]:
            if row['id']==120:row['created_at']='2026-11-09T00:02:00Z'

    def test_actual_optional_cancellation_selects_product_retry_and_binds_metadata(self):
        self.optional_metadata()
        observed=self.api.observe(REPO,1)
        self.assertEqual(observed['ci_state'],'failed')
        self.assertEqual(len(observed['optional_cancelled_metadata']),1)
        candidate=self.api.retry_candidate(observed)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate['workflow_path'],WORKFLOW)
        self.assertEqual(candidate['optional_cancelled_metadata_fingerprint'],observed['optional_cancelled_metadata_fingerprint'])
        self.tick();self.assertEqual(len(self.posts()),1)
        self.assertEqual(self.intent()['authority']['optional_cancelled_metadata_fingerprint'],candidate['optional_cancelled_metadata_fingerprint'])
        self.assertFalse(self.dispatch.tasks)

    def test_optional_metadata_drift_after_intent_before_post_consumes_cap_without_write(self):
        metadata=self.optional_metadata();original=self.api.request_failed_workflow_retry
        def changed(intent):
            self.drift_optional_metadata(metadata)
            return original(intent)
        self.api.request_failed_workflow_retry=changed
        self.tick()
        self.assertFalse(self.posts());self.assertIsNotNone(self.intent())
        self.assertEqual(self.store.get(REPO,1)['status'],'held')

    def test_optional_metadata_drift_during_read_only_recovery_holds_without_repost(self):
        metadata=self.optional_metadata();self.tick();self.assertEqual(len(self.posts()),1)
        self.drift_optional_metadata(metadata);self.tick(1120)
        self.assertEqual(self.store.get(REPO,1)['status'],'held')
        self.assertEqual(len(self.posts()),1);self.assertFalse(self.dispatch.tasks)

    def test_optional_recovery_allows_queued_product_attempt_with_old_check_snapshot(self):
        self.optional_metadata();self.tick()
        self.client.responses[RUN].update(run_attempt=2,status='queued',conclusion=None)
        self.tick(1120)
        self.assertEqual(self.store.get(REPO,1)['status'],'rerun_waiting')
        self.assertEqual(len(self.posts()),1);self.assertFalse(self.dispatch.tasks)
        self.advance_run(2,'completed','success');self.tick(1240)
        self.assertEqual(self.store.get(REPO,1)['status'],'waiting_ci')
        self.tick(1360);self.assertEqual(self.store.get(REPO,1)['status'],'green')

    def drift_during_optional_proof(self, target=False):
        self.optional_metadata()
        original = self.api.observe
        def observed(*args, **kwargs):
            result = original(*args, **kwargs)
            if kwargs.get('_optional_authority_only'):
                if target:
                    self.client.responses[f'repos/{REPO}/git/ref/heads/main']['object']['sha'] = 'f' * 40
                else:
                    self.client.responses[f'repos/{REPO}/pulls/1']['head']['sha'] = 'f' * 40
            return result
        self.api.observe = observed
        self.tick()
        self.assertFalse(self.posts())
        self.assertIsNotNone(self.intent())
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)

    def test_head_drift_during_optional_proof_blocks_post(self):
        self.drift_during_optional_proof()

    def test_target_drift_during_optional_proof_blocks_post(self):
        self.drift_during_optional_proof(target=True)

    def test_same_head_attempt_advances_during_optional_proof_blocks_post(self):
        self.optional_metadata()
        original = self.api.observe
        def observed(*args, **kwargs):
            result = original(*args, **kwargs)
            if kwargs.get('_optional_authority_only'):
                self.client.responses[RUN].update(run_attempt=2, status='queued', conclusion=None)
            return result
        self.api.observe = observed
        self.tick()
        self.assertFalse(self.posts())
        self.assertIsNotNone(self.intent())
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)

    def test_optional_metadata_non_admitted_cancelled_check_cannot_grant_retry(self):
        metadata=self.optional_metadata()
        self.client.page_responses[metadata.CHECKS][1]['app']['id']=999
        observed=self.api.observe(REPO,1)
        self.assertEqual(observed['ci_state'],'unknown')
        self.assertIsNone(self.api.retry_candidate(observed))
        self.tick();self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)

    def test_unused_retry_at_max_worker_round_is_separate_but_does_not_add_round(self):
        config=self.api.config
        episode={'repository':REPO,'pull_request':1,'origin_head':HEAD,'current_head':HEAD,
            'round':config['max_rounds'],'status':'waiting_ci','policy_sha256':repair._policy_digest(config),
            'next_at':1000,'worker_open':False}
        self.store.save(episode,1000,'prior_worker_budget_used')
        self.tick();self.assertEqual(len(self.posts()),1)
        self.assertEqual(self.store.get(REPO,1)['round'],config['max_rounds'])
        self.advance_run();self.tick(1120);self.tick(1240)
        self.assertEqual(self.store.get(REPO,1)['status'],'exhausted')
        self.assertFalse(self.dispatch.tasks);self.assertEqual(len(self.posts()),1)

    def test_existing_exhausted_episode_never_uses_even_an_unused_retry(self):
        config=self.api.config
        self.store.save({'repository':REPO,'pull_request':1,'origin_head':HEAD,'current_head':HEAD,
            'round':config['max_rounds'],'status':'exhausted','policy_sha256':repair._policy_digest(config),
            'next_at':1000,'worker_open':False},1000,'already_exhausted')
        self.tick();self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)
        self.assertEqual(self.store.get(REPO,1)['status'],'exhausted')


if __name__ == '__main__':
    unittest.main(verbosity=2)
