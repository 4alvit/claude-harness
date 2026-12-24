"""Actual live-policy core and Actions evidence against provider fixtures."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import github_pr_repair as repair
from github_maintenance import GitHubClient, GitHubError, GitHubBudgetError
from test_github_pr_repair import Client, Dispatch, StubRepair, REPO, HEAD, TARGET, MERGE, NEW, check, config, changes

PREFIX = 'repos/' + REPO
PR_RUNS = PREFIX + f'/actions/runs?event=pull_request&head_sha={HEAD}'
PUSH_RUNS = PREFIX + f'/actions/runs?event=push&head_sha={HEAD}&branch=fix%2Ftest'
CHECKS = PREFIX + f'/commits/{HEAD}/check-runs?filter=latest'


def fixture(state='success', event='pull_request'):
    c = Client()
    c.page_responses[CHECKS] = [check(state)]
    c.responses[PREFIX + '/actions/jobs/200']['conclusion'] = state
    run = c.responses[PREFIX + '/actions/runs/100']
    run.update(conclusion=state, event=event, head_branch='fix/test')
    c.page_responses[PR_RUNS] = [copy.deepcopy(run)] if event == 'pull_request' else []
    c.page_responses[PUSH_RUNS] = [copy.deepcopy(run)] if event == 'push' else []
    c.page_responses[PREFIX + '/pulls?state=open'] = [{'number': 1}]
    return c


class ActionsTests(unittest.TestCase):
    def setUp(self):
        self.client = fixture()
        self.policy = config(live_required_policy=[REPO], required_policy_known={})
        self.api = repair.GitHubRepair(self.client, self.policy)
        self.rules = {'checks': [{'context': 'unit', 'app_id': 15368}],
                      'fingerprint': '1' * 64, 'not_evaluated_types': []}
        mocked = patch.object(repair, 'live_required_checks', return_value=self.rules)
        self.live = mocked.start(); self.addCleanup(mocked.stop)

    def see(self):
        return self.api.observe(REPO, 1)

    def use(self, client):
        self.client = client; self.api = repair.GitHubRepair(client, self.policy)

    def test_exact_current_pr_run_green_rechecks_catalogue_and_attempt(self):
        state = self.see()
        self.assertEqual(state['ci_state'], 'green')
        self.assertEqual(state['live_actions_scopes'], ['pull_request_head_and_target'])
        self.assertEqual(sum(c[0] == PR_RUNS for c in self.client.calls), 2)
        self.assertEqual(sum(c[0] == PREFIX + '/actions/runs/100' for c in self.client.calls), 2)
        self.assertEqual(sum(c[0] == PUSH_RUNS for c in self.client.calls), 2)

    def test_old_target_or_retargeted_same_head_cannot_be_green(self):
        for field, value in [('sha', NEW), ('ref', 'other')]:
            c = fixture(); c.page_responses[PR_RUNS][0]['pull_requests'][0]['base'][field] = value
            c.responses[PREFIX + '/actions/runs/100']['pull_requests'][0]['base'][field] = value
            self.use(c)
            with self.subTest(field=field):
                state = self.see(); self.assertEqual(state['ci_state'], 'unknown')
                self.assertIn('stale_pr_run_target', state['reasons'])

    def test_live_actual_target_advance_does_not_reuse_cached_pull_base_success(self):
        self.client.responses[PREFIX + '/git/ref/heads/main']['object']['sha'] = NEW
        state = self.see()
        self.assertEqual(state['target_sha'], NEW); self.assertEqual(state['ci_state'], 'unknown')

    def test_new_queued_run_without_any_check_blocks_old_success(self):
        newer = copy.deepcopy(self.client.page_responses[PR_RUNS][0])
        newer.update(id=101, status='queued', conclusion=None)
        self.client.page_responses[PR_RUNS].append(newer)
        self.assertEqual(self.see()['ci_state'], 'pending')

    def test_older_run_id_retried_without_checks_is_also_pending(self):
        older = copy.deepcopy(self.client.page_responses[PR_RUNS][0])
        older.update(id=99, run_attempt=2, status='queued', conclusion=None)
        self.client.page_responses[PR_RUNS].append(older)
        self.assertEqual(self.see()['ci_state'], 'pending')

    def test_new_attempt_fences_previous_successful_job(self):
        self.client.page_responses[PR_RUNS][0]['run_attempt'] = 2
        self.client.responses[PREFIX + '/actions/runs/100']['run_attempt'] = 2
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_catalogue_attempt_changed_before_run_read_is_unknown(self):
        self.client.responses[PREFIX + '/actions/runs/100']['run_attempt'] = 2
        self.client.responses[PREFIX + '/actions/jobs/200']['run_attempt'] = 2
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_matrix_cannot_take_missing_leaf_from_older_run(self):
        self.rules['checks'].append({'context': 'matrix-second', 'app_id': 15368})
        newer = copy.deepcopy(self.client.page_responses[PR_RUNS][0]); newer['id'] = 101
        self.client.page_responses[PR_RUNS].append(newer)
        self.client.responses[PREFIX + '/actions/runs/101'] = newer
        job = copy.deepcopy(self.client.responses[PREFIX + '/actions/jobs/200'])
        job.update(id=201, run_id=101, name='matrix-second', check_run_url=f'https://api.github.com/{PREFIX}/check-runs/10')
        self.client.responses[PREFIX + '/actions/jobs/201'] = job
        self.client.page_responses[CHECKS].append(check('success', id=10, name='matrix-second',
            details_url=f'https://github.com/{REPO}/actions/runs/101/job/201'))
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_actual_merge_requires_ordered_current_parents(self):
        c = fixture(); c.responses[PREFIX + '/pulls/1']['merge_commit_sha'] = MERGE
        c.responses[PREFIX + '/commits/' + MERGE] = {'parents': [{'sha': TARGET}, {'sha': HEAD}]}
        c.page_responses[CHECKS] = []
        c.page_responses[PREFIX + f'/commits/{MERGE}/check-runs?filter=latest'] = [check('success', head_sha=MERGE)]
        c.page_responses[PREFIX + f'/commits/{MERGE}/statuses'] = []
        c.responses[PREFIX + '/actions/jobs/200']['head_sha'] = MERGE
        c.responses[PREFIX + '/actions/runs/100']['head_sha'] = MERGE
        c.page_responses[PR_RUNS] = []
        c.page_responses[PREFIX + f'/actions/runs?event=pull_request&head_sha={MERGE}'] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
        self.use(c); self.assertEqual(self.see()['ci_state'], 'green')
        c.responses[PREFIX + '/commits/' + MERGE]['parents'].reverse()
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_trusted_push_remains_explicit_head_only(self):
        self.use(fixture(event='push'))
        state = self.see()
        self.assertEqual(state['ci_state'], 'green'); self.assertEqual(state['live_actions_scopes'], ['push_head_only'])
        self.client.responses[PREFIX + '/actions/runs/100']['head_branch'] = 'main'
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_ordinary_run_and_job_cannot_mix_head_and_verified_merge(self):
        for event in ('pull_request', 'push'):
            c = fixture(event=event)
            c.responses[PREFIX + '/pulls/1']['merge_commit_sha'] = MERGE
            c.responses[PREFIX + '/commits/' + MERGE] = {'parents': [{'sha': TARGET}, {'sha': HEAD}]}
            c.page_responses[CHECKS] = []
            c.page_responses[PREFIX + f'/commits/{MERGE}/check-runs?filter=latest'] = [check('success', head_sha=MERGE)]
            c.page_responses[PREFIX + f'/commits/{MERGE}/statuses'] = []
            c.page_responses[PREFIX + f'/actions/runs?event=pull_request&head_sha={MERGE}'] = []
            c.responses[PREFIX + '/actions/jobs/200']['head_sha'] = MERGE
            self.use(c)
            with self.subTest(event=event): self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_new_queued_push_without_checks_blocks_old_push(self):
        self.use(fixture(event='push'))
        newer = copy.deepcopy(self.client.page_responses[PUSH_RUNS][0]); newer.update(id=101, status='queued', conclusion=None)
        self.client.page_responses[PUSH_RUNS].append(newer)
        self.assertEqual(self.see()['ci_state'], 'pending')

    def test_existing_pr_obligation_dominates_push_for_same_workflow(self):
        self.use(fixture(event='push'))
        pr = copy.deepcopy(self.client.page_responses[PUSH_RUNS][0]); pr.update(id=101, event='pull_request', status='queued', conclusion=None)
        self.client.page_responses[PR_RUNS] = [pr]
        self.assertEqual(self.see()['ci_state'], 'pending')
        pr.update(status='completed', conclusion='success')
        self.assertEqual(self.see()['ci_state'], 'unknown')  # push is not the missing PR job
        pr['pull_requests'][0]['base']['sha'] = NEW
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_manual_and_untrusted_actions_do_not_replace_required_checks(self):
        for mode in ('workflow_dispatch', 'schedule', 'untrusted'):
            c = fixture(event='workflow_dispatch' if mode == 'untrusted' else mode)
            if mode == 'untrusted': c.responses[PREFIX + '/actions/runs/100']['path'] = '.github/workflows/other.yml'
            self.use(c)
            with self.subTest(mode=mode): self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_third_party_and_status_keep_exact_head_app_scoped_semantics(self):
        for kind in ('app', 'status'):
            c = fixture(); c.page_responses[PR_RUNS] = []; c.page_responses[CHECKS] = []
            if kind == 'app':
                c.page_responses[CHECKS] = [check('success', app={'id': 57789}, name='CodeQL', details_url='https://github.com/owner/repo/security/code-scanning')]
                self.rules['checks'] = [{'context': 'CodeQL', 'app_id': 57789}]
            else:
                c.page_responses[PREFIX + f'/commits/{HEAD}/statuses'] = [{'context': 'external', 'state': 'success', 'id': 11, 'target_url': 'https://example.test/result'}]
                self.rules['checks'] = [{'context': 'external', 'app_id': None}]
            self.use(c)
            with self.subTest(kind=kind):
                state = self.see(); self.assertEqual(state['ci_state'], 'green')
                self.assertEqual(state['live_actions_scopes'], ['provider_head_only'])
                self.assertFalse(any('/actions/jobs/' in call[0] for call in c.calls))
                self.rules['checks'][0]['app_id'] = 18
                self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_static_operator_extra_requirement_remains_mandatory(self):
        self.api.config['required_checks'] = {REPO: [{'context': 'extra', 'app_id': 17}]}
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_optional_neutral_third_party_still_allowed_but_required_neutral_not_green(self):
        self.client.page_responses[CHECKS].append(check('neutral', id=10, name='review', app={'id': 17}))
        self.assertEqual(self.see()['ci_state'], 'green')
        self.rules['checks'].append({'context': 'review', 'app_id': 17})
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_trusted_downstream_default_branch_run_job_route_is_preserved(self):
        c = fixture(event='workflow_run')
        run = c.responses[PREFIX + '/actions/runs/100']; run['head_sha'] = TARGET
        c.responses[PREFIX + '/actions/runs?event=workflow_run&per_page=100'] = {'workflow_runs': [copy.deepcopy(run)]}
        c.page_responses[PREFIX + '/actions/runs/100/attempts/1/jobs'] = [copy.deepcopy(c.responses[PREFIX + '/actions/jobs/200'])]
        self.use(c)
        state = self.see(); self.assertEqual(state['ci_state'], 'green')
        self.assertEqual(state['live_actions_scopes'], ['trusted_workflow_run_jobs'])
        c.responses[PREFIX + '/actions/runs/100']['run_attempt'] = 2
        self.assertEqual(self.see()['ci_state'], 'unknown')

    def test_changed_final_run_catalogue_or_attempt_is_read_error(self):
        for mode in ('queue', 'attempt'):
            c = fixture(); original = c.pages; calls = [0]
            def pages(endpoint, **kwargs):
                if endpoint == PR_RUNS:
                    calls[0] += 1
                    if calls[0] == 2:
                        if mode == 'queue':
                            newer = copy.deepcopy(c.page_responses[PR_RUNS][0]); newer.update(id=101, status='queued', conclusion=None)
                            c.page_responses[PR_RUNS].append(newer)
                        else:
                            c.page_responses[PR_RUNS][0]['run_attempt'] = 2
                return original(endpoint, **kwargs)
            c.pages = pages; self.use(c)
            with self.subTest(mode=mode), self.assertRaisesRegex(GitHubError, 'evidence changed'): self.see()

    def test_provider_job_run_workflow_or_check_identity_cannot_be_substituted(self):
        for section, key, value in [('runs/100', 'id', 101), ('runs/100', 'repository', {'full_name': 'other/repo'}),
                                   ('jobs/200', 'check_run_url', 'https://api.github.com/repos/owner/repo/check-runs/10'),
                                   ('jobs/200', 'name', 'other'), ('workflows/77', 'path', '.github/workflows/other.yml')]:
            c = fixture(); c.responses[PREFIX + '/actions/' + section][key] = value; self.use(c)
            with self.subTest(section=section, key=key):
                if section.startswith('jobs'): self.assertEqual(self.see()['ci_state'], 'unknown')
                else:
                    with self.assertRaises(GitHubError): self.see()

    def test_missing_or_partial_pr_association_is_backoff_not_empty_policy(self):
        for value in (None, [], [{'number': 1, 'head': {'sha': HEAD}}]):
            c = fixture(); c.page_responses[PR_RUNS][0]['pull_requests'] = value; self.use(c)
            with self.subTest(value=value), self.assertRaises(GitHubError): self.see()

    def test_incomplete_pagination_and_budget_exhaustion_cannot_be_green(self):
        for mode in ('page_cap', 'final_budget'):
            c = fixture(); original = c.pages; reads = [0]
            def pages(endpoint, **kwargs):
                if endpoint == PR_RUNS:
                    reads[0] += 1
                    self.assertEqual(kwargs, {'field': 'workflow_runs', 'max_pages': 5})
                    if mode == 'page_cap' or reads[0] == 2:
                        raise GitHubError('GitHub pagination/request budget exhausted')
                return original(endpoint, **kwargs)
            c.pages = pages; self.use(c)
            with self.subTest(mode=mode), self.assertRaises(GitHubError): self.see()

    def test_fingerprint_is_independent_of_check_catalogue_order(self):
        self.client.page_responses[CHECKS].append(check('success', id=10, name='third-party', app={'id': 57789}))
        first = self.see()['live_actions_fingerprint']
        self.client.page_responses[CHECKS].reverse()
        self.assertEqual(self.see()['live_actions_fingerprint'], first)

    def test_both_actual_live_rules_helper_and_actions_guard(self):
        from pr_repair_requirements import live_required_checks
        self.client.page_responses[PREFIX + '/rules/branches/main'] = []
        self.client.responses['graphql'] = {'data': {'viewer': {'login': '4alvit'}, 'repository': {
            'nameWithOwner': REPO, 'isPrivate': False, 'viewerPermission': 'ADMIN',
            'ref': {'name': 'main', 'prefix': 'refs/heads/', 'target': {'__typename': 'Commit', 'oid': TARGET},
                    'branchProtectionRule': {'id': 'rule', 'requiresStatusChecks': True,
                        'requiresStrictStatusChecks': True,
                        'requiredStatusChecks': [{'context': 'unit', 'app': {'databaseId': 15368}}]}}}}}
        with patch.object(repair, 'live_required_checks', live_required_checks):
            self.assertEqual(self.see()['ci_state'], 'green')
            self.client.page_responses[PR_RUNS][0]['pull_requests'][0]['base']['sha'] = NEW
            self.assertEqual(self.see()['ci_state'], 'unknown')


class EpisodeTests(unittest.TestCase):
    def setUp(self):
        self.client = fixture('failure'); self.policy = config(live_required_policy=[REPO])
        self.api = repair.GitHubRepair(self.client, self.policy)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store = repair.RepairStore(Path(self.temp.name) / 'state'); self.addCleanup(self.store.close)
        self.dispatch = Dispatch()
        mocked = patch.object(repair, 'live_required_checks', return_value={
            'checks': [{'context': 'unit', 'app_id': 15368}], 'fingerprint': '1' * 64, 'not_evaluated_types': []})
        mocked.start(); self.addCleanup(mocked.stop)

    def tick(self, now=1000):
        with patch.object(self.api, 'inventory', return_value=[REPO]):
            return repair.reconcile(self.api, self.store, self.dispatch, self.policy, now)

    def test_current_failed_job_still_dispatches_with_evidence_bound_to_episode(self):
        self.assertEqual(self.tick()['actions'][0]['kind'], 'dispatched')
        self.assertRegex(self.store.get(REPO, 1)['live_actions_fingerprint'], r'^[a-f0-9]{64}$')
        self.assertFalse(any('live_actions' in key for key in self.dispatch.tasks[0]))

    def test_historical_failed_job_admits_proposal_against_current_target_only(self):
        self.client.page_responses[PR_RUNS][0]['pull_requests'][0]['base']['sha'] = NEW
        self.client.responses[PREFIX + '/actions/runs/100']['pull_requests'][0]['base']['sha'] = NEW
        state = self.api.observe(REPO, 1)
        self.assertEqual(state['ci_state'], 'failed'); self.assertTrue(state['live_actions_diagnostic_only'])
        self.assertEqual(state['live_actions_scopes'], ['historical_pr_failure_only'])
        self.tick(); task = self.dispatch.tasks[0]
        self.assertEqual(task['target_sha'], TARGET); self.assertEqual(task['base_sha'], HEAD)
        self.assertIn('Historical integration failure only', task['task'])
        self.assertIn(NEW, task['task'])
        self.assertIn('does not prove which checkout', task['task'])
        self.assertEqual(self.store.get(REPO, 1)['live_actions_diagnostics'][0]['historical_base_sha'], NEW)
        self.dispatch.complete(task)
        with patch.object(self.api, 'publish', return_value=NEW) as publish:
            self.tick(1120)
        self.assertEqual(publish.call_args.kwargs['expected_target'], TARGET)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'waiting_ci')

    def test_historical_failure_target_branch_change_or_unbound_error_does_not_dispatch(self):
        for mode in ('retargeted', 'unbound'):
            c = fixture('failure')
            for run in [c.page_responses[PR_RUNS][0], c.responses[PREFIX + '/actions/runs/100']]:
                run['pull_requests'][0]['base']['sha'] = NEW
                if mode == 'retargeted': run['pull_requests'][0]['base']['ref'] = 'release'
            if mode == 'unbound': c.page_responses[CHECKS].append(check('failure', id=10, name='other', details_url=''))
            state = repair.GitHubRepair(c, self.policy).observe(REPO, 1)
            with self.subTest(mode=mode):
                self.assertEqual(state['ci_state'], 'unknown')
                self.assertFalse(state['live_actions_diagnostic_only'])

    def test_historical_failure_has_no_admission_with_newer_pending_run(self):
        for run in [self.client.page_responses[PR_RUNS][0], self.client.responses[PREFIX + '/actions/runs/100']]:
            run['pull_requests'][0]['base']['sha'] = NEW
        queued = copy.deepcopy(self.client.page_responses[PR_RUNS][0]); queued.update(id=101, status='queued', conclusion=None)
        self.client.page_responses[PR_RUNS].append(queued)
        self.tick(); self.assertEqual(self.dispatch.tasks, [])
        self.assertEqual(self.store.get(REPO, 1)['round'], 0)

    def test_historical_failure_from_merge_revision_is_not_diagnostic_head_evidence(self):
        c = self.client; c.responses[PREFIX + '/pulls/1']['merge_commit_sha'] = MERGE
        c.responses[PREFIX + '/commits/' + MERGE] = {'parents': [{'sha': TARGET}, {'sha': HEAD}]}
        c.page_responses[CHECKS] = []
        c.page_responses[PREFIX + f'/commits/{MERGE}/check-runs?filter=latest'] = [check('failure', head_sha=MERGE)]
        c.page_responses[PREFIX + f'/commits/{MERGE}/statuses'] = []
        c.responses[PREFIX + '/actions/jobs/200']['head_sha'] = MERGE
        c.responses[PREFIX + '/actions/runs/100']['head_sha'] = MERGE
        c.responses[PREFIX + '/actions/runs/100']['pull_requests'][0]['base']['sha'] = NEW
        c.page_responses[PR_RUNS] = []
        c.page_responses[PREFIX + f'/actions/runs?event=pull_request&head_sha={MERGE}'] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
        self.tick(); self.assertEqual(self.dispatch.tasks, [])
        self.assertEqual(self.store.get(REPO, 1)['round'], 0)

    def test_historical_base_change_while_worker_runs_invalidates_candidate(self):
        for run in [self.client.page_responses[PR_RUNS][0], self.client.responses[PREFIX + '/actions/runs/100']]:
            run['pull_requests'][0]['base']['sha'] = NEW
        self.tick(); task = self.dispatch.tasks[0]; self.dispatch.complete(task)
        for run in [self.client.page_responses[PR_RUNS][0], self.client.responses[PREFIX + '/actions/runs/100']]:
            run['pull_requests'][0]['base']['sha'] = MERGE
        self.tick(1120)
        self.assertEqual(self.dispatch.retired, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_api_error_preserves_backoff_no_round_and_no_publication(self):
        original = self.client.pages
        def pages(endpoint, **kwargs):
            if endpoint == PR_RUNS: raise GitHubError('API unavailable', status=503)
            return original(endpoint, **kwargs)
        self.client.pages = pages
        self.assertEqual(self.tick()['status'], 'read_backoff')
        self.assertEqual(self.dispatch.tasks, []); self.assertIsNone(self.store.get(REPO, 1))
        self.assertEqual(self.store.cursor('read:pr:' + REPO + '#1')['next_at'], 1120)

    def test_new_queued_run_retires_completed_worker_without_post(self):
        self.tick(); task = self.dispatch.tasks[0]; self.dispatch.complete(task)
        newer = copy.deepcopy(self.client.page_responses[PR_RUNS][0]); newer.update(id=101, status='queued', conclusion=None)
        self.client.page_responses[PR_RUNS].append(newer)
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['reason'], 'live_actions_changed')
        self.assertEqual(self.dispatch.retired, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_final_prepublication_run_change_retires_worker(self):
        self.tick(); task = self.dispatch.tasks[0]; self.dispatch.complete(task)
        original = self.api.observe; calls = [0]
        def observe(*args):
            calls[0] += 1
            if calls[0] == 2:
                newer = copy.deepcopy(self.client.page_responses[PR_RUNS][0]); newer.update(id=101, status='queued', conclusion=None)
                self.client.page_responses[PR_RUNS].append(newer)
            return original(*args)
        with patch.object(self.api, 'observe', observe): self.tick(1120)
        self.assertEqual(self.dispatch.retired, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_selected_owner_hold_prevents_every_new_run_read(self):
        self.policy['holds'][REPO] = 'active owner'
        self.tick(); self.assertEqual(self.dispatch.tasks, [])
        self.assertFalse(any('/actions/' in c[0] for c in self.client.calls))


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store = repair.RepairStore(Path(self.temp.name) / 'state'); self.addCleanup(self.store.close)
        self.dispatch = Dispatch()

    def tick(self, api, now):
        return repair.reconcile(api, self.store, self.dispatch, api.config, now)

    def test_twenty_repositories_do_not_starve_under_same_fixed_tick_budget(self):
        repos = [f'owner/r{i:03}' for i in range(20)]
        api = StubRepair(dict(config(max_prs_per_tick=10), apply=False), repos)
        for state in api.states.values(): state['ci_state'] = 'green'
        original_pages, original_observe = api.client.pages, api.observe
        admitted, total, seen = [0], 0, set()
        def debit():
            if admitted[0] == 11: raise GitHubBudgetError('shared request budget exhausted')
            admitted[0] += 1
        def pages(*args, **kwargs):
            debit(); return original_pages(*args, **kwargs)
        def observe(*args):
            debit(); value = original_observe(*args); seen.add(args[0]); return value
        api.client.pages, api.observe = pages, observe
        for i in range(25):
            admitted[0] = 0  # new client/tick allowance, never increased
            report = self.tick(api, 1000 + 4000*i)
            self.assertLessEqual(admitted[0], 11)
            total += admitted[0]
            self.assertIn(report['status'], {'idle', 'budget_exhausted'})
        self.assertEqual(seen, set(repos))
        self.assertLessEqual(total, 25*11)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM metadata WHERE key LIKE 'read:pr:%'").fetchone()[0], 0)
        self.assertEqual(self.dispatch.tasks, [])

    def test_inventory_and_listing_budget_do_not_create_repository_backoff(self):
        api = StubRepair(dict(config(), apply=False), [REPO, 'owner/second'])
        with patch.object(api, 'inventory', side_effect=GitHubBudgetError('deadline exhausted')):
            self.assertEqual(self.tick(api, 1000)['status'], 'budget_exhausted')
        self.assertIsNone(self.store.cursor()); self.assertIsNone(self.store.cursor('read:inventory'))
        original = api.client.pages
        def pages(endpoint, **kwargs):
            if endpoint.startswith('repos/' + REPO + '/'): return []
            raise GitHubBudgetError('request budget exhausted')
        api.client.pages = pages
        self.assertEqual(self.tick(api, 1120)['status'], 'budget_exhausted')
        self.assertEqual(self.store.cursor(), ['owner/second', 0])
        self.assertIsNone(self.store.cursor('read:pulls:owner/second'))
        api.client.pages = original; api.states[('owner/second', 1)]['ci_state'] = 'green'
        report = self.tick(api, 1240)
        self.assertEqual(report['observations'][0]['repository'], 'owner/second')

    def test_budget_before_first_observation_does_not_skip_queued_pr(self):
        api = StubRepair(dict(config(), apply=False))
        with patch.object(api, 'observe', side_effect=GitHubBudgetError('shared exhaustion')):
            self.assertEqual(self.tick(api, 1000)['status'], 'budget_exhausted')
        self.assertIsNone(self.store.cursor()); self.assertIsNone(self.store.cursor('read:pr:' + REPO + '#1'))
        api.states[(REPO, 1)]['ci_state'] = 'green'
        self.assertEqual(self.tick(api, 1120)['observations'][0]['pull_request'], 1)

    def test_http_failure_still_has_item_backoff_and_does_not_use_message_matching(self):
        api = StubRepair(dict(config(), apply=False))
        with patch.object(api, 'observe', side_effect=GitHubError('shared exhaustion', status=503)):
            self.assertEqual(self.tick(api, 1000)['status'], 'read_backoff')
        self.assertEqual(self.store.cursor('read:pr:' + REPO + '#1')['http_status'], 503)
        self.assertEqual(self.store.cursor('read:pr:' + REPO + '#1')['next_at'], 1120)

    def test_active_uncertain_publication_intent_survives_budget_exhaustion(self):
        api = StubRepair(); self.tick(api, 1000)
        task = self.dispatch.tasks[0]; self.dispatch.complete(task); api.publish_error = True
        self.tick(api, 1120); before = copy.deepcopy(self.store.get(REPO, 1)); cursor = self.store.cursor()
        with patch.object(api, 'reconcile_publish', side_effect=GitHubBudgetError('budget exhausted')):
            self.assertEqual(self.tick(api, 1240)['status'], 'budget_exhausted')
        after = self.store.get(REPO, 1)
        self.assertEqual(after['status'], 'publish_uncertain'); self.assertEqual(after['intent'], before['intent'])
        self.assertTrue(after['worker_open']); self.assertEqual(self.store.cursor(), cursor)
        self.assertEqual(self.dispatch.retired, [])

    def test_actual_post_readback_budget_error_is_still_uncertain_write(self):
        import test_github_pr_repair as original_tests
        case = original_tests.PublicationTests(); case.setUp()
        with patch.object(case.api, '_verify_commit', side_effect=GitHubBudgetError('readback exhausted')):
            with self.assertRaises(repair.UncertainWrite):
                case.api.publish(REPO, 1, HEAD, changes(), case.message, expected_target=TARGET)
        self.assertEqual(sum(c[1] == 'POST' for c in case.client.calls), 1)

    def test_typed_admission_keeps_cli_and_client_counters_and_never_spawns(self):
        from test_pr_repair_cli import cli
        with patch('subprocess.Popen') as spawn:
            for client, call in [
                (GitHubClient(max_requests=0), lambda c: c.request('user')),
                (GitHubClient(deadline=0), lambda c: c.request('user')),
                (cli.RepairGitHubClient(max_requests=0), lambda c: c.job_log(REPO, 200)),
                (cli.RepairGitHubClient(deadline=0), lambda c: c.job_log(REPO, 200))]:
                with self.subTest(client=type(client).__name__), self.assertRaises(GitHubBudgetError): call(client)
                self.assertEqual(client.requests, 0)
            spawn.assert_not_called()



def cancelled_failure_fixture(client=None):
    """Two provider-verified siblings of ONE current failed PR run, no live API."""
    c = client or fixture('failure')
    cancelled = check('cancelled', id=10, name='matrix sibling',
        details_url=f'https://github.com/{REPO}/actions/runs/100/job/201')
    c.page_responses[CHECKS].append(cancelled)
    sibling = copy.deepcopy(c.responses[PREFIX + '/actions/jobs/200'])
    sibling.update(id=201, name='matrix sibling', conclusion='cancelled',
        check_run_url=f'https://api.github.com/{PREFIX}/check-runs/10',
        html_url=f'https://github.com/{REPO}/actions/runs/100/job/201')
    c.responses[PREFIX + '/actions/jobs/201'] = sibling
    c.page_responses[PR_RUNS] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
    c.page_responses[PUSH_RUNS] = []
    return c


class CancelledFailedRunTests(unittest.TestCase):
    def setUp(self):
        self.client = cancelled_failure_fixture()
        self.policy = config(live_required_policy=[REPO], required_policy_known={})
        self.api = repair.GitHubRepair(self.client, self.policy)
        self.rules = {'checks': [{'context': 'unit', 'app_id': 15368}],
                      'fingerprint': '1' * 64, 'not_evaluated_types': []}
        live = patch.object(repair, 'live_required_checks', return_value=self.rules)
        live.start(); self.addCleanup(live.stop)

    def see(self, client=None, policy=None):
        return repair.GitHubRepair(client or self.client, policy or self.policy).observe(REPO, 1)

    def assert_not_admitted(self, client, policy=None):
        try:
            state = self.see(client, policy)
        except (repair.RepairError, GitHubError):
            return  # Provider refusal is not worker/green authority.
        self.assertNotEqual(state['ci_state'], 'green')
        self.assertNotEqual(state['ci_state'], 'failed')
        self.assertNotIn('cancelled_failed_run_fingerprint', state)

    def test_same_failed_run_cancelled_sibling_is_diagnostic_failed_never_optional(self):
        state = self.see()
        self.assertEqual(state['ci_state'], 'failed')
        self.assertTrue(state['cancelled_failed_run_diagnostic_only'])
        self.assertRegex(state['cancelled_failed_run_fingerprint'], r'^[a-f0-9]{64}$')
        self.assertFalse(state['live_actions_diagnostic_only'])  # Old-base mode stays separate.
        self.assertEqual([x['conclusion'] for x in state['checks']], ['failure', 'cancelled'])
        self.assertNotIn('optional_cancelled_metadata', state)
        proof = state['cancelled_failed_run_diagnostic']
        self.assertEqual(proof['bindings'][0]['job_id'], 201)
        self.assertEqual(proof['failed_siblings'], [{'run_id': 100, 'jobs': [{'job_id': 200, 'check_id': 9}]}])
        self.assertEqual(state['failures'][0]['job_id'], 200)

    def test_conditional_only_uses_real_bindings_without_faking_live_policy(self):
        import test_pr_repair_conditional as conditional_fixture
        c = cancelled_failure_fixture(conditional_fixture.fixture('failure'))
        policy = config(conditional_required_policy={REPO: conditional_fixture.contract()}, required_policy_known={})
        state = self.see(c, policy)
        self.assertEqual(state['ci_state'], 'failed')
        self.assertTrue(state['required_policy_known'])
        self.assertNotIn('live_actions_fingerprint', state)
        self.assertNotIn('live_required_policy_fingerprint', state)
        self.assertIn('cancelled_failed_run_fingerprint', state)
        c.responses[PREFIX + '/contents/.github/workflows?ref=' + HEAD][0]['sha'] = 'f' * 40
        self.assert_not_admitted(c, policy)

    def test_every_cancelled_identity_requires_exact_app_job_and_check_url(self):
        for mode in ('app', 'job_url', 'check_run_url', 'name', 'head', 'attempt', 'one_unbound', 'duplicate'):
            c = cancelled_failure_fixture()
            if mode == 'app': c.page_responses[CHECKS][1]['app'] = {'id': 57789}
            if mode == 'job_url': c.page_responses[CHECKS][1]['details_url'] = f'https://github.com/{REPO}/actions/runs/100/job/202'; c.responses[PREFIX + '/actions/jobs/202'] = copy.deepcopy(c.responses[PREFIX + '/actions/jobs/201'])
            if mode == 'check_run_url': c.responses[PREFIX + '/actions/jobs/201']['check_run_url'] += '0'
            if mode == 'name': c.responses[PREFIX + '/actions/jobs/201']['name'] = 'different'
            if mode == 'head': c.page_responses[CHECKS][1]['head_sha'] = NEW
            if mode == 'attempt': c.responses[PREFIX + '/actions/jobs/201']['run_attempt'] = 2
            if mode == 'duplicate': c.page_responses[CHECKS].append(copy.deepcopy(c.page_responses[CHECKS][1]))
            if mode == 'one_unbound': c.page_responses[CHECKS].append(check('cancelled', id=11, name='unbound', app={'id': 57789}))
            with self.subTest(mode=mode): self.assert_not_admitted(c)

    def test_run_scope_latest_target_and_trust_cannot_be_inferred(self):
        for mode in ('old_target', 'queued', 'superseded', 'whole_cancelled', 'untrusted', 'push', 'no_bound_failure', 'whole_timeout'):
            c = cancelled_failure_fixture(); policy = self.policy
            if mode == 'old_target':
                c.responses[PREFIX + '/actions/runs/100']['pull_requests'][0]['base']['sha'] = NEW
                c.page_responses[PR_RUNS][0]['pull_requests'][0]['base']['sha'] = NEW
            if mode in ('queued', 'superseded'):
                run = copy.deepcopy(c.page_responses[PR_RUNS][0]); run.update(id=101, status='queued' if mode == 'queued' else 'completed', conclusion=None if mode == 'queued' else 'success'); c.page_responses[PR_RUNS].append(run)
            if mode == 'whole_timeout':
                c.responses[PREFIX + '/actions/runs/100']['conclusion'] = 'timed_out'; c.page_responses[PR_RUNS][0]['conclusion'] = 'timed_out'
            if mode == 'whole_cancelled':
                c.responses[PREFIX + '/actions/runs/100']['conclusion'] = 'cancelled'; c.page_responses[PR_RUNS][0]['conclusion'] = 'cancelled'
            if mode == 'untrusted': policy = dict(self.policy, trusted_workflows={REPO: ['.github/workflows/else.yml']})
            if mode == 'push':
                c.responses[PREFIX + '/actions/runs/100']['event'] = 'push'; c.page_responses[PR_RUNS] = []; c.page_responses[PUSH_RUNS] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
            if mode == 'no_bound_failure': c.responses[PREFIX + '/actions/jobs/200']['check_run_url'] += '0'
            with self.subTest(mode=mode): self.assert_not_admitted(c, policy)

    def test_all_cancelled_unknown_policy_missing_required_or_pending_cannot_admit(self):
        for mode in ('all_cancelled', 'policy_unknown', 'missing_required', 'pending'):
            c = cancelled_failure_fixture(); policy = self.policy
            if mode == 'all_cancelled': c.page_responses[CHECKS][0]['conclusion'] = 'cancelled'; c.responses[PREFIX + '/actions/jobs/200']['conclusion'] = 'cancelled'
            if mode == 'policy_unknown': policy = config(required_policy_known={})
            if mode == 'missing_required': policy = dict(self.policy, required_checks={REPO: [{'context': 'missing', 'app_id': 15368}]})
            if mode == 'pending': c.page_responses[CHECKS].append(check(None, id=11, name='pending', status='in_progress', app={'id': 57789}))
            with self.subTest(mode=mode): self.assert_not_admitted(c, policy)

    def test_proof_is_order_stable_but_tracks_provider_identity_changes(self):
        first = self.see()['cancelled_failed_run_fingerprint']
        self.client.page_responses[CHECKS].reverse()
        self.assertEqual(self.see()['cancelled_failed_run_fingerprint'], first)
        # A different exact cancellation job is a different diagnostic authority.
        check_row = next(x for x in self.client.page_responses[CHECKS] if x['conclusion'] == 'cancelled')
        check_row['details_url'] = f'https://github.com/{REPO}/actions/runs/100/job/202'
        job = self.client.responses.pop(PREFIX + '/actions/jobs/201'); job.update(id=202); self.client.responses[PREFIX + '/actions/jobs/202'] = job
        self.assertNotEqual(self.see()['cancelled_failed_run_fingerprint'], first)

    def test_ordinary_live_actions_fingerprint_bytes_stay_identical(self):
        # Independently derived from pinned source897 Actions/provider fixtures.
        # Fixed goldens remain meaningful after this patch is applied on Linux.
        expected = {
            'success': 'ed72553ac1fc7eeb39a4ae7bb4e48daf8728b66c9d5f8d4382be1213fce029d1',
            'failure': 'f55dcfbfed6d09698aab02fe168901d05f9313d5ebf0103e09b81800ebba56d6',
        }
        for conclusion, fingerprint in expected.items():
            with self.subTest(conclusion=conclusion):
                self.assertEqual(self.see(fixture(conclusion))['live_actions_fingerprint'], fingerprint)

    def test_fresh_all_success_qualifies_green_without_diagnostic_exception(self):
        self.client.page_responses[CHECKS] = [check('success')]
        self.client.responses[PREFIX + '/actions/jobs/200']['conclusion'] = 'success'
        self.client.responses[PREFIX + '/actions/runs/100']['conclusion'] = 'success'
        self.client.page_responses[PR_RUNS][0]['conclusion'] = 'success'
        state = self.see(); self.assertEqual(state['ci_state'], 'green')
        self.assertNotIn('cancelled_failed_run_fingerprint', state)

    def controller(self):
        temp = tempfile.TemporaryDirectory(prefix='cancelled-admission-test-'); self.addCleanup(temp.cleanup)
        store = repair.RepairStore(Path(temp.name) / 'state'); self.addCleanup(store.close)
        dispatch = Dispatch(); self.api.inventory = lambda: [REPO]
        return store, dispatch

    def test_normal_dispatch_persists_typed_witness_and_fingerprint(self):
        store, dispatch = self.controller()
        repair.reconcile(self.api, store, dispatch, self.policy, 1000)
        self.assertEqual(len(dispatch.tasks), 1)
        episode = store.get(REPO, 1)
        self.assertEqual(episode['round'], 1)
        self.assertRegex(episode['cancelled_failed_run_fingerprint'], r'^[a-f0-9]{64}$')
        self.assertTrue(episode['cancelled_failed_run_diagnostic']['admissible'])

    def test_changed_witness_cancels_pending_worker_without_second_task(self):
        store, dispatch = self.controller(); repair.reconcile(self.api, store, dispatch, self.policy, 1000)
        self.client.responses[PREFIX + '/actions/jobs/201']['check_run_url'] += '0'
        repair.reconcile(self.api, store, dispatch, self.policy, 1120)
        self.assertEqual(dispatch.cancelled, [dispatch.tasks[0]['task_id']])
        self.assertEqual(len(dispatch.tasks), 1); self.assertEqual(store.get(REPO, 1)['status'], 'cancel_pending')

    def test_changed_witness_holds_completed_worker_before_result_publication(self):
        store, dispatch = self.controller(); repair.reconcile(self.api, store, dispatch, self.policy, 1000)
        dispatch.complete(dispatch.tasks[0]); self.client.responses[PREFIX + '/actions/jobs/201']['check_run_url'] += '0'
        repair.reconcile(self.api, store, dispatch, self.policy, 1120)
        self.assertEqual(store.get(REPO, 1)['status'], 'held')
        self.assertEqual(store.get(REPO, 1)['reason'], 'cancelled_failed_run_evidence_changed')
        self.assertEqual(dispatch.retired, [dispatch.tasks[0]['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_drift_after_worker_status_is_held_before_publication(self):
        store, dispatch = self.controller(); repair.reconcile(self.api, store, dispatch, self.policy, 1000)
        dispatch.complete(dispatch.tasks[0]); original_status = dispatch.status
        def drift(task_id):
            reply = original_status(task_id)
            self.client.responses[PREFIX + '/actions/jobs/201']['check_run_url'] += '0'
            return reply
        with patch.object(dispatch, 'status', side_effect=drift):
            repair.reconcile(self.api, store, dispatch, self.policy, 1120)
        self.assertEqual(store.get(REPO, 1)['reason'], 'cancelled_failed_run_evidence_changed')
        self.assertEqual(dispatch.retired, [dispatch.tasks[0]['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_publication_receives_original_diagnostic_fingerprint(self):
        store, dispatch = self.controller(); repair.reconcile(self.api, store, dispatch, self.policy, 1000)
        expected = store.get(REPO, 1)['cancelled_failed_run_fingerprint']
        dispatch.complete(dispatch.tasks[0])
        with patch.object(self.api, 'publish', return_value=NEW) as publish:
            repair.reconcile(self.api, store, dispatch, self.policy, 1120)
        self.assertEqual(publish.call_args.kwargs['expected_cancelled_failed_run_fingerprint'], expected)
        self.assertEqual(store.get(REPO, 1)['status'], 'waiting_ci')

    def test_retry_keeps_existing_cap_schema_and_rechecks_before_post(self):
        policy = dict(self.policy, failed_workflow_reruns={REPO: ['.github/workflows/ci.yml']})
        api = repair.GitHubRepair(self.client, policy)
        authority = api.retry_candidate(api.observe(REPO, 1))
        self.assertIsNotNone(authority)
        self.assertNotIn('cancelled_failed_run_fingerprint', authority)
        self.assertIn('actions_fingerprint', authority)  # Already binds exact provider evidence.
        self.client.responses['user'] = {'login': '4alvit'}
        self.client.responses[PREFIX + '/actions/jobs/201']['check_run_url'] += '0'
        with self.assertRaisesRegex(repair.RepairError, 'Retry authority changed'):
            api.request_failed_workflow_retry({'authority': authority, 'deadline_at': 9999999999})
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_new_failed_head_without_cancellation_drops_prior_round_authority_only_at_dispatch(self):
        store, dispatch = self.controller()
        repair.reconcile(self.api, store, dispatch, self.policy, 1000)
        original_fingerprint = store.get(REPO, 1)['cancelled_failed_run_fingerprint']
        dispatch.complete(dispatch.tasks[0])
        with patch.object(self.api, 'publish', return_value=NEW):
            repair.reconcile(self.api, store, dispatch, self.policy, 1120)
        self.assertEqual(store.get(REPO, 1)['current_head'], NEW)
        self.assertEqual(store.get(REPO, 1)['cancelled_failed_run_fingerprint'], original_fingerprint)
        prior_rows = list(store.db.execute('SELECT * FROM journal ORDER BY id'))
        self.assertEqual(json.loads(prior_rows[-1][-1])['episode_sha256'], repair._digest(store.get(REPO, 1)))
        # The new published head has its OWN current trusted FAILED run, with
        # no cancellation. Only provider fixtures change; the controller is real.
        pull = self.client.responses[PREFIX + '/pulls/1']; pull['head']['sha'] = NEW
        row = check('failure', id=11, head_sha=NEW,
                    details_url=f'https://github.com/{REPO}/actions/runs/101/job/202')
        self.client.page_responses[PREFIX + f'/commits/{NEW}/check-runs?filter=latest'] = [row]
        self.client.page_responses[PREFIX + f'/commits/{NEW}/statuses'] = []
        job = copy.deepcopy(self.client.responses[PREFIX + '/actions/jobs/200'])
        job.update(id=202, run_id=101, head_sha=NEW,
                   check_run_url=f'https://api.github.com/{PREFIX}/check-runs/11',
                   html_url=f'https://github.com/{REPO}/actions/runs/101/job/202')
        self.client.responses[PREFIX + '/actions/jobs/202'] = job
        prior_log = self.client.job_log
        self.client.job_log = lambda repository, job_id: (
            'FAILED tests/new_head.py::test_new\n' if job_id == 202 else prior_log(repository, job_id))
        run = copy.deepcopy(self.client.responses[PREFIX + '/actions/runs/100'])
        run.update(id=101, head_sha=NEW)
        run['pull_requests'][0]['head']['sha'] = NEW
        self.client.responses[PREFIX + '/actions/runs/101'] = run
        self.client.page_responses[PREFIX + f'/actions/runs?event=pull_request&head_sha={NEW}'] = [copy.deepcopy(run)]
        self.client.page_responses[PREFIX + f'/actions/runs?event=push&head_sha={NEW}&branch=fix%2Ftest'] = []
        repair.reconcile(self.api, store, dispatch, self.policy, 1240)  # ordinary discovery cursor rollover
        repair.reconcile(self.api, store, dispatch, self.policy, 1360)
        current = store.get(REPO, 1)
        self.assertEqual(current['round'], 2); self.assertEqual(len(dispatch.tasks), 2)
        self.assertNotIn('cancelled_failed_run_fingerprint', current)
        self.assertNotIn('cancelled_failed_run_diagnostic', current)
        self.assertNotEqual(dispatch.tasks[0]['task_id'], dispatch.tasks[1]['task_id'])
        repair.reconcile(self.api, store, dispatch, self.policy, 1480)
        self.assertEqual(dispatch.cancelled, [])
        self.assertEqual(store.get(REPO, 1)['status'], 'running')
        dispatch.complete(dispatch.tasks[1])
        with patch.object(self.api, 'publish', return_value=MERGE) as publish:
            repair.reconcile(self.api, store, dispatch, self.policy, 1600)
        self.assertNotIn('expected_cancelled_failed_run_fingerprint', publish.call_args.kwargs)
        self.assertEqual(store.get(REPO, 1)['status'], 'waiting_ci')
        after_rows = list(store.db.execute('SELECT * FROM journal ORDER BY id'))
        self.assertEqual(after_rows[:len(prior_rows)], prior_rows)  # prior authority hashes/history untouched

    def test_verified_merge_revision_is_diagnostic_only_and_requires_ordered_parents(self):
        def merge_fixture():
            c = cancelled_failure_fixture()
            c.responses[PREFIX + '/pulls/1']['merge_commit_sha'] = MERGE
            c.responses[PREFIX + '/commits/' + MERGE] = {'sha': MERGE, 'parents': [{'sha': TARGET}, {'sha': HEAD}]}
            rows = c.page_responses[CHECKS]
            for row in rows: row['head_sha'] = MERGE
            c.page_responses[CHECKS] = []
            c.page_responses[PREFIX + f'/commits/{MERGE}/check-runs?filter=latest'] = rows
            c.page_responses[PREFIX + f'/commits/{MERGE}/statuses'] = []
            c.responses[PREFIX + '/actions/runs/100']['head_sha'] = MERGE
            for job in (200, 201): c.responses[PREFIX + f'/actions/jobs/{job}']['head_sha'] = MERGE
            c.page_responses[PR_RUNS] = []
            c.page_responses[PREFIX + f'/actions/runs?event=pull_request&head_sha={MERGE}'] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
            return c
        state = self.see(merge_fixture())
        self.assertEqual(state['ci_state'], 'failed')
        self.assertEqual(state['head_sha'], HEAD)
        self.assertEqual(state['cancelled_failed_run_diagnostic']['bindings'][0]['check_head_sha'], MERGE)
        for mode in ('parents', 'parent_order', 'run_revision', 'mixed_sibling_revision'):
            c = merge_fixture()
            if mode == 'parents': c.responses[PREFIX + '/commits/' + MERGE]['parents'][0]['sha'] = NEW
            if mode == 'parent_order': c.responses[PREFIX + '/commits/' + MERGE]['parents'].reverse()
            if mode == 'run_revision': c.responses[PREFIX + '/actions/runs/100']['head_sha'] = HEAD
            if mode == 'mixed_sibling_revision':
                row = c.page_responses[PREFIX + f'/commits/{MERGE}/check-runs?filter=latest'].pop(0)
                row['head_sha'] = HEAD; c.page_responses[CHECKS] = [row]
                c.responses[PREFIX + '/actions/jobs/200']['head_sha'] = HEAD
            with self.subTest(mode=mode): self.assert_not_admitted(c)

    def test_publication_boundary_refuses_changed_witness_before_any_post(self):
        import test_github_pr_repair as original_tests
        case = original_tests.PublicationTests(); case.setUp()
        observation = dict(eligible=True, head_sha=HEAD, target_sha=TARGET, ci_state='failed', cancelled_failed_run_fingerprint='2' * 64)
        with patch.object(case.api, 'observe', return_value=observation):
            with self.assertRaisesRegex(repair.RepairError, 'evidence changed before publication'):
                case.api.publish(REPO, 1, HEAD, changes(), case.message, expected_target=TARGET,
                    expected_cancelled_failed_run_fingerprint='1' * 64)
        self.assertFalse(any(c[1] == 'POST' for c in case.client.calls))

if __name__ == '__main__':
    unittest.main()
