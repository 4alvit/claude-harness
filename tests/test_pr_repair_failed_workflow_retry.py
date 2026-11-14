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
POST = RUN + '/rerun'


def policy(**extra):
    extra.setdefault('failed_workflow_reruns', {REPO: [WORKFLOW]})
    return fixtures.config(**extra)


class AttemptBoundWorkflow:
    """Provider fixture with one successful leaf, one failed leaf and a verdict.

    Like the vendored browser release verifier, the verdict requires the exact
    selected artifact set, source SHA, run ID and current attempt. A failed-only
    retry does not execute a previously successful sibling or replace its artifact.
    """
    targets = ('sibling-a', 'sibling-b')

    def __init__(self, client):
        self.client = client
        self.attempt = 1
        self.jobs = {'sibling-a': 'success', 'sibling-b': 'failure'}
        self.artifacts = {'sibling-a': (HEAD, 100, 1)}
        self.executed = []
        client.responses[RUN + '/rerun'] = self.rerun
        client.responses[RUN + '/rerun-failed-jobs'] = self.rerun
        self.publish_snapshot()

    def verify_evidence(self):
        expected = {target: (HEAD, 100, self.attempt) for target in self.targets}
        if self.artifacts != expected or any(self.jobs[target] != 'success' for target in self.targets):
            raise ValueError('Missing exact current-attempt sibling evidence')

    def publish_snapshot(self):
        try:
            self.verify_evidence()
            verdict = 'success'
        except ValueError:
            verdict = 'failure'
        run = self.client.responses[RUN]
        run.update(run_attempt=self.attempt, status='completed', conclusion=verdict)
        self.client.page_responses[f'repos/{REPO}/actions/runs?event=pull_request&head_sha={HEAD}'] = [copy.deepcopy(run)]
        checks = []
        for index, (name, conclusion) in enumerate([('unit', verdict), *self.jobs.items()]):
            job_id, check_id = 200 + index, 9 + index
            url = f'https://github.com/{REPO}/actions/runs/100/job/{job_id}'
            self.client.responses[f'repos/{REPO}/actions/jobs/{job_id}'] = {
                'id': job_id, 'run_id': 100, 'run_attempt': self.attempt, 'head_sha': HEAD,
                'status': 'completed', 'conclusion': conclusion, 'name': name, 'html_url': url,
                'check_run_url': f'https://api.github.com/repos/{REPO}/check-runs/{check_id}'}
            checks.append(fixtures.check(conclusion, id=check_id, name=name, details_url=url))
        self.client.page_responses[f'repos/{REPO}/commits/{HEAD}/check-runs?filter=latest'] = checks

    def rerun(self, endpoint, method, body):
        assert method == 'POST' and body == {'enable_debug_logging': False}
        if endpoint == RUN + '/rerun':
            selected = list(self.targets)
        else:
            assert endpoint == RUN + '/rerun-failed-jobs'
            selected = [target for target in self.targets if self.jobs[target] != 'success']
        self.attempt += 1
        self.executed.append(selected)
        for target in selected:
            self.jobs[target] = 'success'
            self.artifacts[target] = (HEAD, 100, self.attempt)
        self.publish_snapshot()
        return {}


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

    def test_cap_episode_and_journal_exist_before_single_workflow_post(self):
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

    def test_full_workflow_retry_regenerates_successful_sibling_evidence_once(self):
        workflow = AttemptBoundWorkflow(self.client)
        self.assertEqual(self.api.observe(REPO, 1)['ci_state'], 'failed')
        self.assertEqual(self.tick()['actions'][0]['kind'], 'failed_workflow_retry_requested')
        original = copy.deepcopy(self.intent())
        workflow.verify_evidence()
        self.assertEqual(workflow.executed, [['sibling-a', 'sibling-b']])
        self.assertEqual(workflow.artifacts, {target: (HEAD, 100, 2) for target in workflow.targets})
        self.tick(1120)
        self.tick(1240)
        self.tick(1360)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'green')
        self.assertEqual(self.store.get(REPO, 1)['round'], 0)
        self.assertEqual(self.intent(), original)
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse(self.dispatch.tasks)

    def test_failed_only_counterexample_cannot_reuse_old_sibling_artifact(self):
        workflow = AttemptBoundWorkflow(self.client)
        request = self.client.request
        def failed_only(endpoint, method='GET', body=None):
            if method == 'POST' and endpoint == POST:
                endpoint = RUN + '/rerun-failed-jobs'
            return request(endpoint, method, body)
        with patch.object(self.client, 'request', side_effect=failed_only):
            self.tick()
        self.assertEqual(workflow.executed, [['sibling-b']])
        self.assertEqual(workflow.artifacts['sibling-a'], (HEAD, 100, 1))
        with self.assertRaisesRegex(ValueError, 'current-attempt'):
            workflow.verify_evidence()
        self.assertEqual(self.api.observe(REPO, 1)['ci_state'], 'failed')
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse(self.dispatch.tasks)

    def test_legacy_failed_only_lost_ack_cap_reopens_readonly_after_upgrade(self):
        workflow = AttemptBoundWorkflow(self.client)
        request = self.client.request
        def legacy_lost_ack(endpoint, method='GET', body=None):
            if method == 'POST' and endpoint == POST:
                request(RUN + '/rerun-failed-jobs', method, body)
                raise repair.GitHubError('legacy response lost')
            return request(endpoint, method, body)
        with patch.object(self.client, 'request', side_effect=legacy_lost_ack):
            self.tick()
        self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_uncertain')
        original = copy.deepcopy(self.intent())
        self.store.close()
        self.store = repair.RepairStore(self.path)
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')
        self.assertEqual(self.intent(), original)
        self.assertEqual(original['deadline_at'], 4600)
        self.assertEqual(workflow.attempt, 2)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.posts()[0][0], RUN + '/rerun-failed-jobs')
        with self.assertRaisesRegex(ValueError, 'current-attempt'):
            workflow.verify_evidence()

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


    def expired_wait(self):
        self.tick(1000)
        self.advance_run(2, 'queued', None)
        self.tick(1600)
        original = copy.deepcopy(self.intent())
        self.tick(4601)
        episode = self.store.get(REPO, 1)
        self.assertEqual(episode['status'], 'held')
        self.assertEqual(episode['rerun_expired_intent_sha256'], repair._digest(original))
        self.assertEqual(episode['reason'], 'failed_workflow_retry_observation_expired')
        self.assertEqual(episode['round'], 0)
        self.assertEqual(self.intent(), original)
        return original

    def test_late_failed_after_three_hours_rebinds_new_job_then_dispatches_once(self):
        original = self.expired_wait()
        self.store.close()
        self.store = repair.RepairStore(self.path)
        self.advance_run()
        job = self.client.responses.pop(f'repos/{REPO}/actions/jobs/200')
        job.update(id=201, check_run_url=f'https://api.github.com/repos/{REPO}/check-runs/10',
                   html_url=f'https://github.com/{REPO}/actions/runs/100/job/201')
        self.client.responses[f'repos/{REPO}/actions/jobs/201'] = job
        check = self.client.page_responses[f'repos/{REPO}/commits/{HEAD}/check-runs?filter=latest'][0]
        check.update(id=10, details_url=job['html_url'])
        current = self.api.retry_candidate(self.api.observe(REPO, 1))
        self.assertNotEqual(current['actions_fingerprint'], original['authority']['actions_fingerprint'])
        out = self.tick(11800)
        self.assertEqual(out['actions'][0]['kind'], 'rerun_attempt_terminal')
        e = self.store.get(REPO, 1)
        self.assertEqual((e['status'], e['round'], e['worker_open']), ('waiting_ci', 0, False))
        self.assertNotIn('rerun_expired_intent_sha256', e)
        self.assertFalse(self.dispatch.tasks)
        self.tick(12400)
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertEqual(self.dispatch.tasks[0]['failure_context'][0]['job_id'], 201)
        self.assertEqual(self.dispatch.tasks[0]['failure_context'][0]['run_attempt'], 2)
        self.assertEqual(self.store.get(REPO, 1)['round'], 1)
        self.tick(13000)
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.intent(), original)

    def test_late_pending_remains_passive_with_original_cap_and_deadline(self):
        original = self.expired_wait()
        for now in (11800, 12400):
            self.tick(now)
            e = self.store.get(REPO, 1)
            self.assertEqual(e['status'], 'held')
            self.assertNotIn(e['status'], repair.ACTIVE)
            self.assertEqual(e['rerun_expired_intent_sha256'], repair._digest(original))
        self.assertEqual(self.intent(), original)
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_whole_pr_green_keeps_existing_green_path(self):
        original = self.expired_wait()
        self.advance_run(2, 'completed', 'success')
        self.tick(11800)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'green')
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.intent(), original)

    def test_uncertain_ack_expiry_never_acquires_late_marker(self):
        self.client.responses[POST] = repair.GitHubError('lost acknowledgement')
        self.tick()
        self.advance_run(2, 'queued', None)
        self.tick(1600)  # This journals rerun_waiting but phase stays uncertain.
        self.assertEqual(self.store.get(REPO, 1)['status'], 'rerun_uncertain')
        self.tick(4601)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.advance_run()
        self.tick(11800)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_generic_held_exhausted_worker_hold_and_missing_marker_never_resume(self):
        self.expired_wait()
        baseline = self.store.get(REPO, 1)
        self.advance_run()
        for changes in ({'reason': 'operator_review'}, {'status': 'exhausted'},
                        {'reason': 'worker_result_not_accepted', 'round': 1},
                        {'rerun_expired_intent_sha256': None}):
            with self.subTest(changes=changes):
                e = dict(baseline, **changes, next_at=11800)
                self.store.save(e, 11800, 'fixture_nonresumable')
                self.tick(11800)
                self.assertFalse(self.dispatch.tasks)
                self.assertEqual(len(self.posts()), 1)
                self.assertIn(self.store.get(REPO, 1)['status'], {'held', 'exhausted'})

    def test_late_authority_drift_then_restore_does_not_self_revive(self):
        self.expired_wait()
        self.advance_run()
        original_observe = self.api.observe
        for key, value in (('head_sha', 'f'*40), ('target_sha', 'f'*40),
                           ('required_policy_known', False), ('eligible', False),
                           ('live_required_policy_fingerprint', 'f'*64),
                           ('conditional_required_policy_fingerprint', 'f'*64),
                           ('optional_cancelled_metadata_fingerprint', 'f'*64)):
            with self.subTest(key=key):
                # Recreate only the exact marked state to test each independent drift.
                e = self.store.get(REPO, 1)
                e.update(status='held', reason='failed_workflow_retry_observation_expired',
                         rerun_expired_intent_sha256=repair._digest(self.intent()), next_at=11800)
                self.store.save(e, 11800, 'fixture_independent_marked_state')
                def changed(*a, **kw):
                    row = original_observe(*a, **kw); row[key] = value; return row
                with patch.object(self.api, 'observe', side_effect=changed):
                    self.tick(11800)
                self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
                self.tick(12400)
                self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
                self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_pending_attempt_drift_then_restore_cannot_resume(self):
        self.expired_wait()
        self.advance_run(3, 'queued', None)
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.advance_run(2, 'completed', 'failure')
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_workflow_identity_change_invalidates_marker(self):
        self.expired_wait()
        self.advance_run()
        workflow = self.client.responses[f'repos/{REPO}/actions/workflows/77']
        workflow['path'] = '.github/workflows/foreign.yml'
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        workflow['path'] = WORKFLOW
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)

    def test_late_static_policy_and_user_hold_drift_cannot_restore_marker(self):
        self.expired_wait()
        self.advance_run()
        old = copy.deepcopy(self.api.config)
        self.api.config = policy(holds={REPO+'#1': 'explicit owner hold'})
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.api.config = old
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_cap_mismatch_invalidates_marker_without_new_write(self):
        self.expired_wait()
        self.advance_run()
        self.store.db.execute('DELETE FROM metadata WHERE key=?', (self.store.retry_key(REPO, 1, HEAD),))
        self.store.db.commit()
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_new_attempt_or_workflow_identity_cannot_resume(self):
        self.expired_wait()
        self.advance_run(3)
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_success_with_unrelated_red_is_not_failure_recovery(self):
        self.expired_wait()
        self.advance_run()
        observed = self.api.observe(REPO, 1)
        current = self.api.retry_candidate(observed)
        self.advance_run(2, 'completed', 'success')
        # Even a stale failed observation/candidate cannot bypass the final run read.
        with patch.object(self.api, 'observe', return_value=observed), patch.object(self.api, 'retry_candidate', return_value=current):
            self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_late_recovery_retains_worker_round_limit_on_next_tick(self):
        original = self.expired_wait()
        self.advance_run()
        self.tick(11800)
        episode = self.store.get(REPO, 1)
        episode['round'] = self.api.config['max_rounds']
        self.store.save(episode, 11800, 'fixture_already_spent_worker_rounds')
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'exhausted')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.intent(), original)

    def test_late_transport_failures_stay_passive_then_exact_failure_resumes(self):
        original = self.expired_wait()
        self.advance_run()
        endpoint = f'repos/{REPO}/actions/workflows/77'
        workflow = self.client.responses[endpoint]
        for now, status in ((11800, 500), (12400, 429), (13600, None)):
            self.client.responses[endpoint] = repair.GitHubError('synthetic read unavailable', status=status)
            self.tick(now)
            e = self.store.get(REPO, 1)
            self.assertEqual(e['status'], 'held')
            self.assertEqual(e['rerun_expired_intent_sha256'], repair._digest(original))
            self.assertFalse(self.dispatch.tasks)
            self.assertEqual(len(self.posts()), 1)
        self.client.responses[endpoint] = workflow
        self.tick(14800)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')
        self.tick(15400)
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.intent(), original)

    def test_late_permission_read_failure_never_dispatches_or_reposts(self):
        self.expired_wait()
        self.advance_run()
        self.client.responses[f'repos/{REPO}/actions/workflows/77'] = repair.GitHubError('forbidden', status=403)
        self.tick(11800)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_typed_evidence_errors_keep_existing_github_error_compatibility(self):
        import pr_repair_actions as actions
        with self.assertRaises(actions.ActionsEvidenceError) as caught:
            actions._need(False, 'fixture identity differs')
        self.assertIsInstance(caught.exception, repair.GitHubError)
        self.assertIsInstance(repair.ObservationChanged('fixture drift'), repair.GitHubError)



    def conditional_retry(self):
        import test_pr_repair_conditional as conditional_fixture
        self.client = conditional_fixture.fixture('failure')
        self.client.responses['user'] = {'login': '4alvit'}
        self.client.responses[POST] = {}
        self.api = conditional_fixture.api(self.client, failed_workflow_reruns={REPO: [WORKFLOW]})
        self.api.inventory = lambda: [REPO]
        ordinary = self.advance_run
        def advance(attempt=2, status='completed', conclusion='failure'):
            ordinary(attempt, status, conclusion)
            self.client.page_responses[f'repos/{REPO}/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'] = [copy.deepcopy(self.client.responses[RUN])]
        self.advance_run = advance
        return conditional_fixture

    def test_actual_conditional_queued_missing_new_leaf_then_late_failure_resumes(self):
        self.conditional_retry()
        original = self.expired_wait()
        observed = self.api.observe(REPO, 1)
        self.assertEqual(observed['ci_state'], 'unknown')
        self.assertFalse(observed['required_policy_known'])
        self.assertEqual(observed['reasons'], ['conditional_policy_unbound_leaf'])
        self.tick(11800)
        self.assertEqual(self.store.get(REPO, 1)['rerun_expired_intent_sha256'], repair._digest(original))
        self.advance_run(2, 'in_progress', None)
        endpoint = f'repos/{REPO}/commits/{HEAD}/check-runs?filter=latest'
        checks = self.client.page_responses[endpoint]
        self.client.page_responses[endpoint] = []
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['rerun_expired_intent_sha256'], repair._digest(original))
        self.assertFalse(self.dispatch.tasks)
        self.client.page_responses[endpoint] = checks
        self.advance_run(2, 'completed', 'failure')
        self.client.page_responses[endpoint] = []
        self.tick(13000)  # Run completed before the new leaf/check became visible.
        self.assertEqual(self.store.get(REPO, 1)['rerun_expired_intent_sha256'], repair._digest(original))
        self.assertFalse(self.dispatch.tasks)
        self.client.page_responses[endpoint] = checks
        job = self.client.responses.pop(f'repos/{REPO}/actions/jobs/200')
        job.update(id=201, check_run_url=f'https://api.github.com/repos/{REPO}/check-runs/10',
                   html_url=f'https://github.com/{REPO}/actions/runs/100/job/201')
        self.client.responses[f'repos/{REPO}/actions/jobs/201'] = job
        checks[0].update(id=10, details_url=job['html_url'])
        self.tick(13600)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')
        self.tick(14200)
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertEqual(self.dispatch.tasks[0]['failure_context'][0]['job_id'], 201)
        self.assertEqual(self.intent(), original)
        self.assertEqual(len(self.posts()), 1)

    def test_actual_conditional_unknown_scope_then_restore_remains_held(self):
        self.conditional_retry()
        self.expired_wait()
        endpoint = f'repos/{REPO}/contents/.github/workflows?ref={HEAD}'
        original = copy.deepcopy(self.client.responses[endpoint])
        self.client.responses[endpoint][0]['sha'] = 'f'*40
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.client.responses[endpoint] = original
        self.advance_run()
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()), 1)

    def test_actual_conditional_new_queued_run_cannot_preserve_expiry_marker(self):
        self.conditional_retry()
        self.expired_wait()
        endpoint = f'repos/{REPO}/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'
        newer = copy.deepcopy(self.client.responses[RUN]); newer.update(id=101, run_attempt=1)
        self.client.page_responses[endpoint].append(newer)
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.advance_run()
        self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)

    def test_typed_conditional_malformed_inventory_invalidates_then_restore_holds(self):
        self.conditional_retry()
        self.expired_wait()
        endpoint = f'repos/{REPO}/contents/.github/workflows?ref={HEAD}'
        original = copy.deepcopy(self.client.responses[endpoint])
        self.client.responses[endpoint] = []
        self.tick(11800)
        self.assertNotIn('rerun_expired_intent_sha256', self.store.get(REPO, 1))
        self.client.responses[endpoint] = original
        self.advance_run();self.tick(12400)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertFalse(self.dispatch.tasks)

    def test_conditional_transport_failure_preserves_passive_marker(self):
        self.conditional_retry()
        original = self.expired_wait()
        endpoint = f'repos/{REPO}/contents/.github/workflows?ref={HEAD}'
        catalogue = self.client.responses[endpoint]
        self.client.responses[endpoint] = repair.GitHubError('synthetic TLS read failure')
        self.tick(11800)
        self.assertEqual(self.store.get(REPO, 1)['rerun_expired_intent_sha256'], repair._digest(original))
        self.client.responses[endpoint] = catalogue
        self.advance_run();self.tick(12400);self.tick(13000)
        self.assertEqual(len(self.dispatch.tasks), 1)
        self.assertEqual(len(self.posts()), 1)

    def test_requirements_and_conditional_evidence_subtypes_preserve_base_catch(self):
        import pr_repair_requirements as required
        import pr_repair_conditional as conditional
        for module, kind in ((required, required.RequiredPolicyEvidenceError),
                             (conditional, conditional.ConditionalEvidenceError)):
            with self.subTest(kind=kind.__name__), self.assertRaises(kind) as caught:
                module._need(False, 'fixture validation differs')
            self.assertIsInstance(caught.exception, repair.GitHubError)


LABELS = f'repos/{REPO}/issues/1/labels'
RERUN = f'repos/{REPO}/actions/runs/100/rerun'
CLAIM = {'author_login': 'renovate[bot]', 'head_ref_prefix': 'fix/', 'label': 'stop-updating'}

def claim_policy(**extra):
    extra.setdefault('renovate_claims', {REPO: CLAIM})
    apply=extra.pop('apply',True)
    return repair.validate_config(dict(fixtures.config(**extra),apply=apply))

class RenovateClaimTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'state';self.store=repair.RepairStore(self.path)
        self.addCleanup(lambda:self.store.close())
        self.client=fixtures.Client();self.client.responses['user']={'login':'4alvit'}
        self.client.responses[f'repos/{REPO}/pulls/1']['user']={'login':'renovate[bot]'}
        self.client.page_responses[f'repos/{REPO}/pulls?state=open']=[{'number':1}]
        self.client.page_responses[LABELS]=[{'name':'unrelated'}]
        self.client.responses[f'repos/{REPO}/labels/stop-updating']={'id':55,'name':'stop-updating'}
        self.client.responses[LABELS]=self.label_post
        self.api=repair.GitHubRepair(self.client,claim_policy());self.api.inventory=lambda:[REPO]
        self.dispatch=fixtures.Dispatch()
    def label_post(self, endpoint, method, body):
        self.assertEqual((endpoint,method,body),(LABELS,'POST',{'labels':['stop-updating']}))
        self.assertEqual(self.record()['status'],'intent')
        self.assertFalse(self.dispatch.tasks);self.assertIsNone(self.store.retry_intent(REPO,1,HEAD))
        self.client.page_responses[LABELS].append({'name':'stop-updating'})
        return self.client.page_responses[LABELS]
    def record(self):
        return self.store.cursor('renovate-claim:'+repair._digest([REPO,1]))
    def tick(self,now=1000):
        self.store.set_cursor(None)
        with patch.object(repair.time,'time',return_value=now):
            return repair.reconcile(self.api,self.store,self.dispatch,self.api.config,now)
    def posts(self):return [c for c in self.client.calls if c[1]=='POST']
    def test_label_intent_readback_then_next_tick_worker(self):
        self.assertEqual(self.tick()['actions'][0]['kind'],'renovate_claim_readback')
        self.assertEqual(self.store.get(REPO,1)['round'],0);self.assertFalse(self.dispatch.tasks)
        self.assertEqual(self.record()['status'],'confirmed')
        self.assertEqual(self.tick(1120)['actions'][0]['kind'],'dispatched')
        self.assertEqual(len(self.dispatch.tasks),1);self.assertEqual(len(self.posts()),1)
        self.assertEqual(self.client.page_responses[LABELS],[{'name':'unrelated'},{'name':'stop-updating'}])
    def test_claim_precedes_real_retry_cap_and_post(self):
        self.api.config=claim_policy(failed_workflow_reruns={REPO:['.github/workflows/ci.yml']})
        self.client.responses[RERUN]={}
        self.tick();self.assertIsNone(self.store.retry_intent(REPO,1,HEAD))
        self.assertEqual(self.tick(1120)['actions'][0]['kind'],'failed_workflow_retry_requested')
        self.assertEqual([c[0] for c in self.posts()],[LABELS,RERUN]);self.assertFalse(self.dispatch.tasks)
        self.assertEqual(self.store.get(REPO,1)['round'],0)
    def test_ambiguous_post_readback_after_restart_never_reposts(self):
        def lost(*args):self.label_post(*args);raise repair.GitHubError('transport unavailable',status=503)
        self.client.responses[LABELS]=lost;self.tick();self.assertEqual(self.record()['status'],'uncertain')
        self.store.close();self.store=repair.RepairStore(self.path)
        self.tick(1120);self.assertEqual(self.record()['status'],'confirmed');self.assertFalse(self.dispatch.tasks)
        self.tick(1240);self.assertEqual(len(self.dispatch.tasks),1);self.assertEqual(len(self.posts()),1)
    def test_unknown_absent_label_passive_no_infinite_post(self):
        self.client.responses[LABELS]=repair.GitHubError('unavailable',status=503)
        self.tick()
        for t in range(1120,2321,120):self.tick(t)
        self.assertEqual(len(self.posts()),1);self.assertFalse(self.dispatch.tasks)
        self.assertEqual(self.record()['status'],'uncertain');self.assertEqual(self.store.get(REPO,1)['round'],0)
    def test_head_race_after_label_holds_without_retry_or_worker(self):
        def race(*args):
            value=self.label_post(*args);self.client.responses[f'repos/{REPO}/pulls/1']['head']['sha']=fixtures.NEW;return value
        self.client.responses[LABELS]=race;self.tick()
        self.assertEqual(self.store.get(REPO,1)['status'],'held');self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()),1);self.assertIsNone(self.store.retry_intent(REPO,1,HEAD))
    def test_removed_label_holds_and_never_readded(self):
        self.tick();self.client.page_responses[LABELS]=[]
        self.tick(1120);self.tick(1240)
        self.assertEqual(self.store.get(REPO,1)['status'],'held');self.assertFalse(self.dispatch.tasks)
        self.assertEqual(len(self.posts()),1)
    def test_preexisting_label_is_read_only_not_attributed_to_us(self):
        self.client.page_responses[LABELS].append({'name':'stop-updating'})
        self.tick();self.tick(1120)
        self.assertFalse(self.posts());self.assertEqual(len(self.dispatch.tasks),1)
    def test_disabled_held_draft_human_do_not_get_claim_post(self):
        for mode in ('disabled','held','draft','human'):
            with self.subTest(mode=mode):
                client=fixtures.Client();client.responses['user']={'login':'4alvit'}
                client.page_responses[f'repos/{REPO}/pulls?state=open']=[{'number':1}]
                client.responses[f'repos/{REPO}/pulls/1']['user']={'login':'human' if mode=='human' else 'renovate[bot]'}
                if mode=='draft':client.responses[f'repos/{REPO}/pulls/1']['draft']=True
                cfg=claim_policy(**({'apply':False} if mode=='disabled' else {'holds':{REPO:'owner'}} if mode=='held' else {}))
                api=repair.GitHubRepair(client,cfg);api.inventory=lambda:[REPO]
                with tempfile.TemporaryDirectory()as directory:
                    store=repair.RepairStore(Path(directory)/'s')
                    try:repair.reconcile(api,store,fixtures.Dispatch(),cfg,1000)
                    finally:store.close()
                self.assertFalse(any(c[1]=='POST' for c in client.calls))
    def test_matching_prefix_wrong_author_holds_before_label_retry_or_worker(self):
        self.api.config=claim_policy(failed_workflow_reruns={REPO:['.github/workflows/ci.yml']})
        self.client.responses[f'repos/{REPO}/pulls/1']['user']={'login':'unexpected-author'}
        self.client.responses[RERUN]={}
        self.tick();self.tick(1120)
        self.assertEqual(self.store.get(REPO,1)['status'],'held')
        self.assertIn('author differs',self.store.get(REPO,1)['reason'])
        self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)
        self.assertIsNone(self.record());self.assertIsNone(self.store.retry_intent(REPO,1,HEAD))
        self.assertFalse(any(c[0]==LABELS for c in self.client.calls))
        with self.assertRaisesRegex(repair.RepairError,'author differs'):
            self.api.require_renovate_claim(self.api.observe(REPO,1))
        publication=fixtures.PublicationTests();publication.setUp();publication.api.config=claim_policy()
        publication.client.responses[f'repos/{REPO}/pulls/1']['user']={'login':'unexpected-author'}
        with self.assertRaisesRegex(repair.RepairError,'author differs'):
            publication.api.publish(REPO,1,HEAD,fixtures.changes(),publication.message,expected_target=TARGET)
        self.assertFalse(any(c[1]=='POST' for c in publication.client.calls))
    def test_nonmatching_prefix_ordinary_author_still_repairs_without_claim(self):
        pull=self.client.responses[f'repos/{REPO}/pulls/1']
        pull['user']={'login':'ordinary-author'};pull['head']['ref']='feature/test'
        self.assertEqual(self.tick()['actions'][0]['kind'],'dispatched')
        self.assertEqual(len(self.dispatch.tasks),1);self.assertFalse(self.posts());self.assertIsNone(self.record())
        self.assertFalse(any(c[0]==LABELS for c in self.client.calls))

    def test_default_empty_digest_and_invalid_config(self):
        self.assertEqual(fixtures.config(),fixtures.config(renovate_claims={}))
        self.assertEqual(repair._policy_digest(fixtures.config()),repair._policy_digest(fixtures.config(renovate_claims={})))
        for value in ({'*':CLAIM},{'foreign/repo':CLAIM},{REPO:{**CLAIM,'label':'bad\nlabel'}},{REPO:{**CLAIM,'head_ref_prefix':'/'}},{REPO:{'label':'stop-updating'}}):
            with self.subTest(value=value),self.assertRaises(repair.MaintenanceError):claim_policy(renovate_claims=value)
    def test_final_publication_checks_label_and_keeps_original_cas(self):
        fixture=fixtures.PublicationTests();fixture.setUp();fixture.api.config=claim_policy()
        fixture.client.responses[f'repos/{REPO}/pulls/1']['user']={'login':'renovate[bot]'}
        fixture.client.page_responses[LABELS]=[]
        fixture.client.responses[f'repos/{REPO}/labels/stop-updating']={'id':55,'name':'stop-updating'}
        with self.assertRaisesRegex(repair.RepairError,'stop label missing'):
            fixture.api.publish(REPO,1,HEAD,fixtures.changes(),fixture.message,expected_target=TARGET)
        self.assertFalse(any(c[1]=='POST' for c in fixture.client.calls))
        fixture.client.page_responses[LABELS]=[{'name':'stop-updating'}]
        self.assertEqual(fixture.api.publish(REPO,1,HEAD,fixtures.changes(),fixture.message,expected_target=TARGET),fixtures.NEW)
        post=next(c for c in fixture.client.calls if c[0]=='graphql')
        self.assertEqual(post[2]['variables']['input']['expectedHeadOid'],HEAD)
    def test_label_removed_during_failure_logs_blocks_dispatch(self):
        self.tick()
        original=self.client.job_log
        def log(*args):self.client.page_responses[LABELS]=[];return original(*args)
        self.client.job_log=log;self.tick(1120)
        self.assertFalse(self.dispatch.tasks);self.assertEqual(self.store.get(REPO,1)['round'],0)
    def test_labeled_event_pending_checks_require_fresh_settled_observation(self):
        self.tick()
        self.client.page_responses[f'repos/{REPO}/commits/{HEAD}/check-runs?filter=latest'][0].update(status='in_progress',conclusion=None)
        self.tick(1120)
        self.assertFalse(self.dispatch.tasks);self.assertIsNone(self.store.retry_intent(REPO,1,HEAD))
        self.assertEqual(len(self.posts()),1)
    def test_head_changes_after_durable_intent_before_post(self):
        original=copy.deepcopy(self.client.responses[f'repos/{REPO}/pulls/1'])
        def pull(*args):
            row=copy.deepcopy(original)
            if self.record() is not None:row['head']['sha']=fixtures.NEW
            return row
        self.client.responses[f'repos/{REPO}/pulls/1']=pull
        self.tick()
        self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)
        self.assertEqual(self.store.get(REPO,1)['status'],'held');self.assertEqual(self.record()['status'],'intent')
    def writer_fixture(self, status='in_progress'):
        writer={'repository':'owner/toolkit','workflow_path':'.github/workflows/renovate.yml','workflow_id':88,'app_id':15368}
        self.api.config=claim_policy(renovate_claims={REPO:{**CLAIM,'writer':writer}})
        prefix='repos/owner/toolkit'
        self.client.responses[prefix+'/actions/workflows/88']={'id':88,'path':writer['workflow_path'],'state':'active'}
        run={'id':700,'workflow_id':88,'path':writer['workflow_path'],'head_sha':TARGET,'run_attempt':1,
             'repository':{'full_name':'owner/toolkit'},'head_repository':{'full_name':'owner/toolkit'},
             'status':status,'conclusion':'success' if status=='completed' else None,'event':'schedule','check_suite_id':900}
        self.client.responses[prefix+'/actions/runs/700']=run
        self.client.responses[prefix+'/check-suites/900']={'id':900,'head_sha':TARGET,'app':{'id':15368}}
        for phase in ('in_progress','queued','requested','waiting','pending'):
            self.client.page_responses[prefix+'/actions/workflows/88/runs?status='+phase]=[copy.deepcopy(run)] if phase==status else []
        return writer,run
    def finish_writer(self,run):
        run.update(status='completed',conclusion='success')
        for phase in ('in_progress','queued','requested','waiting','pending'):
            self.client.page_responses['repos/owner/toolkit/actions/workflows/88/runs?status='+phase]=[]
    def test_writer_in_progress_then_terminal_gates_real_worker(self):
        _,run=self.writer_fixture();self.tick()
        self.assertEqual(self.record()['writer_runs'][0]['id'],700)
        self.assertEqual(self.tick(1120)['status'],'renovate_writer_wait')
        self.assertFalse(self.dispatch.tasks);self.assertIsNone(self.store.retry_intent(REPO,1,HEAD))
        self.finish_writer(run)
        self.assertEqual(self.tick(1240)['actions'][0]['kind'],'dispatched')
        self.assertEqual(len(self.posts()),1);self.assertEqual(len(self.dispatch.tasks),1)
    def test_writer_queued_then_terminal_gates_real_retry(self):
        _,run=self.writer_fixture('queued')
        self.api.config=repair.validate_config(dict(self.api.config,failed_workflow_reruns={REPO:['.github/workflows/ci.yml']}))
        self.client.responses[RERUN]={};self.tick();self.tick(1120)
        self.assertIsNone(self.store.retry_intent(REPO,1,HEAD));self.assertEqual(len(self.posts()),1)
        self.finish_writer(run)
        self.assertEqual(self.tick(1240)['actions'][0]['kind'],'failed_workflow_retry_requested')
        self.assertEqual([c[0]for c in self.posts()],[LABELS,RERUN])

    def install_writer_run(self, template, run_id, status='in_progress'):
        run=copy.deepcopy(template);run.update(id=run_id,check_suite_id=run_id+200,status=status,
                                             conclusion='success' if status=='completed' else None)
        self.client.responses[f'repos/owner/toolkit/actions/runs/{run_id}']=run
        self.client.responses[f'repos/owner/toolkit/check-suites/{run_id+200}']={
            'id':run_id+200,'head_sha':run['head_sha'],'app':{'id':15368}}
        return run

    def test_more_than_twenty_sequential_writer_batches_do_not_exhaust_frontier(self):
        _,run=self.writer_fixture();self.tick()
        original_claim=copy.deepcopy(self.record())
        old_cap={'status':'uncertain','original_deadline':4600}
        old_key=self.store.retry_key(REPO,1,'f'*40);self.store.set_cursor(old_cap,old_key)
        for batch in range(25):
            now=1120+batch*120
            if batch:
                self.finish_writer(run)
                run=self.install_writer_run(run,700+batch)
                self.client.page_responses['repos/owner/toolkit/actions/workflows/88/runs?status=in_progress']=[copy.deepcopy(run)]
            self.assertEqual(self.tick(now)['status'],'renovate_writer_wait')
            self.assertEqual([r['id']for r in self.record()['writer_runs']],[run['id']])
            self.assertLessEqual(len(self.record()['writer_runs']),20)
            self.assertFalse(self.dispatch.tasks);self.assertEqual(len(self.posts()),1)
            self.assertEqual(self.store.cursor(old_key),old_cap)
        self.finish_writer(run)
        self.assertEqual(self.tick(1120+25*120)['actions'][0]['kind'],'dispatched')
        self.assertEqual(self.record()['writer_runs'],[])
        for key in ('initial_head','created_at','selector','policy_sha256'):
            self.assertEqual(self.record()[key],original_claim[key])
        self.assertEqual(self.store.cursor(old_key),old_cap)
        self.assertEqual([c[0]for c in self.posts()],[LABELS])
        self.assertEqual(len(self.dispatch.tasks),1)

    def test_legacy_twenty_completed_records_are_verified_before_new_batch(self):
        _,template=self.writer_fixture();self.tick();self.finish_writer(template)
        record=self.record();history=[]
        for run_id in range(700,720):
            run=self.install_writer_run(template,run_id,'completed')
            history.append({k:run[k]for k in ('id','head_sha','run_attempt','status','conclusion')})
        record['writer_runs']=history
        self.store.set_cursor(record,'renovate-claim:'+repair._digest([REPO,1]))
        active=self.install_writer_run(template,720)
        self.client.page_responses['repos/owner/toolkit/actions/workflows/88/runs?status=in_progress']=[copy.deepcopy(active)]
        self.assertEqual(self.tick(1120)['status'],'renovate_writer_wait')
        self.assertEqual([r['id']for r in self.record()['writer_runs']],[720])
        self.assertFalse(self.dispatch.tasks);self.assertEqual(len(self.posts()),1)
        self.finish_writer(active)
        self.assertEqual(self.tick(1240)['actions'][0]['kind'],'dispatched')

    def test_twenty_one_actual_outstanding_writers_still_hold(self):
        _,template=self.writer_fixture()
        runs=[self.install_writer_run(template,run_id)for run_id in range(700,721)]
        self.client.page_responses['repos/owner/toolkit/actions/workflows/88/runs?status=in_progress']=copy.deepcopy(runs)
        self.tick()
        self.assertEqual(self.store.get(REPO,1)['status'],'held')
        self.assertIn('Too many outstanding writer runs',self.store.get(REPO,1)['reason'])
        self.assertIsNone(self.record());self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)

    def test_completed_prior_wrong_app_cannot_be_pruned_or_admit_worker(self):
        _,run=self.writer_fixture();self.tick();before=copy.deepcopy(self.record())
        self.finish_writer(run)
        self.client.responses['repos/owner/toolkit/check-suites/900']['app']['id']=999
        self.tick(1120)
        self.assertEqual(self.store.get(REPO,1)['status'],'held')
        self.assertEqual(self.record(),before)
        self.assertFalse(self.dispatch.tasks);self.assertEqual(len(self.posts()),1)
    def test_active_writer_changes_head_before_quiescence_then_fresh_head_repairs(self):
        _,run=self.writer_fixture();self.tick()
        self.assertEqual(self.record()['initial_head'],HEAD);self.assertFalse(self.dispatch.tasks)
        # A different real-shape run/job/check belongs to the new PR head;
        # preserve the old provider rows and every old durable cap.
        future=fixtures.Client()
        def changed(value):
            if isinstance(value,dict):return {changed(k):changed(v)for k,v in value.items()}
            if isinstance(value,list):return [changed(v)for v in value]
            if type(value)is int:return {100:101,200:201,9:19}.get(value,value)
            if isinstance(value,str):return value.replace(HEAD,fixtures.NEW).replace('/runs/100','/runs/101').replace('/jobs/200','/jobs/201').replace('/job/200','/job/201').replace('/check-runs/9','/check-runs/19')
            return value
        self.client.responses.update(changed(future.responses))
        self.client.page_responses.update(changed(future.page_responses))
        self.client.responses[f'repos/{REPO}/pulls/1']['user']={'login':'renovate[bot]'}
        oldcap={'historical':'unchanged'};key=self.store.retry_key(REPO,1,HEAD)
        self.store.set_cursor(oldcap,key)
        self.assertEqual(self.tick(1120)['status'],'renovate_writer_wait')
        self.assertEqual(self.store.get(REPO,1)['current_head'],fixtures.NEW)
        self.assertFalse(self.dispatch.tasks);self.assertEqual(self.store.cursor(key),oldcap)
        self.finish_writer(run)
        self.assertEqual(self.tick(1240)['actions'][0]['kind'],'dispatched')
        self.assertEqual(self.dispatch.tasks[0]['base_sha'],fixtures.NEW)
        self.assertEqual(self.record()['initial_head'],HEAD)
        self.assertEqual(self.store.cursor(key),oldcap);self.assertEqual(len(self.posts()),1)

    def test_writer_unknown_or_wrong_app_holds_before_post(self):
        for mode in ('workflow','app','run','unknown'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as d:
                self.store.close();self.store=repair.RepairStore(Path(d)/'s')
                _,run=self.writer_fixture();self.client.calls=[]
                if mode=='workflow':self.client.responses['repos/owner/toolkit/actions/workflows/88']['path']='.github/workflows/other.yml'
                if mode=='app':self.client.responses['repos/owner/toolkit/check-suites/900']['app']['id']=999
                if mode=='run':run['repository']['full_name']='foreign/repo'
                if mode=='unknown':run['status']='unknown'
                self.tick();self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)
                self.assertEqual(self.store.get(REPO,1)['status'],'held')
    def test_writer_budget_exhaustion_preserves_no_write_and_round(self):
        self.writer_fixture();self.client.responses['repos/owner/toolkit/actions/workflows/88']=repair.GitHubBudgetError('bounded')
        self.assertEqual(self.tick()['status'],'budget_exhausted')
        self.assertIsNone(self.record());self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks)
        self.assertEqual(self.store.get(REPO,1)['round'],0)
    def test_writer_incomplete_listing_cannot_be_idle_proof(self):
        self.writer_fixture();original=self.client.pages
        def pages(endpoint,**kwargs):
            if '/actions/workflows/88/runs?' in endpoint:raise repair.GitHubError('pagination incomplete')
            return original(endpoint,**kwargs)
        self.client.pages=pages
        self.assertEqual(self.tick()['status'],'read_backoff')
        self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks);self.assertIsNone(self.record())
    def test_writer_policy_rejects_unowned_path_app_and_id(self):
        writer,_=self.writer_fixture()
        for field,value in [('repository','foreign/repo'),('workflow_path','.github/workflows/*.yml'),('workflow_id',True),('app_id',999)]:
            with self.subTest(field=field),self.assertRaises(repair.MaintenanceError):
                claim_policy(renovate_claims={REPO:{**CLAIM,'writer':{**writer,field:value}}})

    def test_unprovisioned_label_holds_before_intent_or_post(self):
        self.client.responses[f'repos/{REPO}/labels/stop-updating']=repair.GitHubError('not found',status=404)
        self.tick();self.tick(1120)
        self.assertFalse(self.posts());self.assertFalse(self.dispatch.tasks);self.assertIsNone(self.record())
        self.assertEqual(self.store.get(REPO,1)['status'],'held')
        self.assertIn('not provisioned',self.store.get(REPO,1)['reason'])
    def test_claim_map_supports_full_bounded_fleet(self):
        values={'owner/repo'+str(i):CLAIM for i in range(1000)}
        self.assertEqual(len(claim_policy(renovate_claims=values)['renovate_claims']),1000)
        values['owner/overflow']=CLAIM
        with self.assertRaises(repair.MaintenanceError):claim_policy(renovate_claims=values)

    def test_policy_change_cannot_replay_claim(self):
        self.tick();self.api.config=claim_policy(renovate_claims={REPO:{**CLAIM,'label':'different'}})
        self.tick(1120);self.tick(1240)
        self.assertEqual(len(self.posts()),1);self.assertFalse(self.dispatch.tasks)


if __name__ == '__main__':
    unittest.main(verbosity=2)
