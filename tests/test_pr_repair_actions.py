"""Actual live-policy core and Actions evidence against provider fixtures."""
import copy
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


if __name__ == '__main__':
    unittest.main()
