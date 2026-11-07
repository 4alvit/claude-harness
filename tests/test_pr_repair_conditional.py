"""Real conditional reader/core integration using bounded provider fixtures."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pr_repair_conditional as conditional
import github_pr_repair as repair
from github_maintenance import GitHubClient, GitHubError, MaintenanceError
from test_github_pr_repair import Client, Dispatch, REPO, HEAD, TARGET, MERGE, NEW, check, config

PREFIX = 'repos/' + REPO
FLOW = '.github/workflows/ci.yml'
BLOB = 'e' * 40


def contract():
    return {'reviewed_target': TARGET, 'branch': 'main', 'private_only': True,
            'workflows': [{'path': FLOW, 'blob': BLOB, 'disposition': 'conditional',
                           'branches': ['main'], 'paths': ['src/**', 'tests/test_*.py', 'README.md', 'app.py'],
                           'leaves': [{'job_id': 'unit', 'context': 'unit', 'app_id': 15368}]}],
            'controls': {}}


def fixture(conclusion='success'):
    c = Client()
    p = c.responses[PREFIX + '/pulls/1']
    p['changed_files'] = 1
    for side in ('base', 'head'):
        p[side]['repo']['private'] = True
    catalogue = [{'path': FLOW, 'type': 'file', 'sha': BLOB}]
    for rev in (HEAD, TARGET):
        c.responses[PREFIX + '/contents/.github/workflows?ref=' + rev] = catalogue
    c.page_responses[PREFIX + '/pulls/1/files'] = [{'filename': 'src/main.py', 'status': 'modified'}]
    c.page_responses[PREFIX + '/pulls?state=open'] = [{'number': 1}]
    c.page_responses[PREFIX + f'/commits/{HEAD}/check-runs?filter=latest'] = [check(conclusion)]
    c.responses[PREFIX + '/actions/workflows/ci.yml'] = {'id': 77, 'path': FLOW, 'state': 'active'}
    c.responses[PREFIX + '/actions/jobs/200'].update(
        conclusion=conclusion, check_run_url=f'https://api.github.com/{PREFIX}/check-runs/9')
    c.responses[PREFIX + '/actions/runs/100'].update(
        conclusion=conclusion, workflow_id=77, repository={'full_name': REPO},
        head_repository={'full_name': REPO}, pull_requests=[{'number': 1, 'head': {'sha': HEAD}, 'base': {'sha': TARGET, 'ref': 'main'}}])
    c.page_responses[PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
    return c


def api(client=None, **extra):
    return repair.GitHubRepair(client or fixture(), config(
        conditional_required_policy={REPO: contract()}, required_policy_known={}, **extra))


class ContractTests(unittest.TestCase):
    def test_empty_default_preserves_legacy_policy_and_no_overlap(self):
        self.assertEqual(config(), config(conditional_required_policy={}))
        for values in ({'*': contract()}, {'foreign/repo': contract()}):
            with self.assertRaises(MaintenanceError):
                config(conditional_required_policy=values)
        with self.assertRaises(MaintenanceError):
            api(live_required_policy=[REPO])
        with self.assertRaises(MaintenanceError):
            api(repositories=['owner/other'])

    def test_complete_dispositions_and_exact_app_are_required(self):
        for change in ('missing_leaves', 'empty', 'missing_disposition', 'bad_app', 'unreviewed_exclusion', 'duplicate'):
            value = contract()
            row = value['workflows'][0]
            if change == 'missing_leaves': row.pop('leaves')
            if change == 'empty': row['leaves'] = []
            if change == 'missing_disposition': row.pop('disposition')
            if change == 'bad_app': row['leaves'][0]['app_id'] = 1
            if change == 'unreviewed_exclusion': value['workflows'].append({'path': '.github/workflows/manual.yml', 'blob': BLOB, 'disposition': 'excluded'})
            if change == 'duplicate': value['workflows'].append(copy.deepcopy(row))
            with self.subTest(change=change), self.assertRaises(MaintenanceError):
                conditional.validate_contract(value)

    def test_matcher_does_not_cross_slash_or_use_negation(self):
        for path, pattern, expected in [('docs/a/b.md', 'docs/**', True), ('docs', 'docs/**', False),
                                        ('tests/test_a.py', 'tests/test_*.py', True),
                                        ('tests/test_a/b.py', 'tests/test_*.py', False),
                                        ('README.md', 'README.md', True), ('readme.md', 'README.md', False)]:
            self.assertEqual(conditional.path_matches(path, pattern), expected)
        for pattern in ['!src/**', '**/a.py', 'src/**/a', 'a?.py', 'a[bc]', '../a', '/a', '.', 'src//a', 'src/./a', 'a\\b']:
            value = contract(); value['workflows'][0]['paths'] = [pattern]
            with self.subTest(pattern=pattern), self.assertRaises(MaintenanceError):
                conditional.validate_contract(value)


class SnapshotTests(unittest.TestCase):
    def snapshot(self, client=None, value=None):
        client = client or fixture()
        return conditional.conditional_required_checks(client, REPO, client.responses[PREFIX + '/pulls/1'], TARGET, value or contract())

    def test_full_files_count_and_four_page_cap(self):
        c = fixture(); c.responses[PREFIX + '/pulls/1']['changed_files'] = 300
        c.page_responses[PREFIX + '/pulls/1/files'] = [{'filename': f'src/{i}.py', 'status': 'modified'} for i in range(300)]
        self.assertTrue(self.snapshot(c)['known'])
        self.assertEqual(next(call[2] for call in c.calls if call[0].endswith('/files')), {'max_pages': 4})
        c.responses[PREFIX + '/pulls/1']['changed_files'] = 301
        self.assertFalse(self.snapshot(c)['known'])
        c.responses[PREFIX + '/pulls/1']['changed_files'] = 299
        with self.assertRaises(GitHubError): self.snapshot(c)

    def test_actual_paginator_accepts_exactly_300_and_rejects_unterminated_four_pages(self):
        c = fixture(); c.responses[PREFIX + '/pulls/1']['changed_files'] = 300
        original_request = c.request
        pages = []
        def request(endpoint, **kwargs):
            if '/files?' in endpoint:
                page = int(endpoint.rsplit('page=', 1)[1]); pages.append(page)
                return [{'filename': f'src/{(page-1)*100+i}.py', 'status': 'modified'}
                        for i in range(100)] if page <= 3 else []
            return original_request(endpoint, **kwargs)
        c.request = request; c.pages = lambda *args, **kwargs: GitHubClient.pages(c, *args, **kwargs)
        self.assertTrue(self.snapshot(c)['known']); self.assertEqual(pages, [1, 2, 3, 4])
        c.request = lambda endpoint, **kwargs: ([{'filename': 'src/a', 'status': 'modified'}] * 100
                                               if '/files?' in endpoint else original_request(endpoint, **kwargs))
        with self.assertRaisesRegex(GitHubError, 'pagination limit'): self.snapshot(c)

    def test_all_workflow_entries_pin_target_and_head(self):
        for revision in (HEAD, TARGET):
            for kind in ('new', 'changed', 'missing', 'symlink'):
                c = fixture(); rows = copy.deepcopy(c.responses[PREFIX + '/contents/.github/workflows?ref=' + revision])
                if kind == 'new': rows.append({'path': '.github/workflows/new.yml', 'type': 'file', 'sha': BLOB})
                if kind == 'changed': rows[0]['sha'] = NEW
                if kind == 'missing': rows = []
                if kind == 'symlink': rows[0]['type'] = 'symlink'
                c.responses[PREFIX + '/contents/.github/workflows?ref=' + revision] = rows
                with self.subTest(revision=revision, kind=kind):
                    if kind in ('missing', 'symlink'):
                        with self.assertRaises(GitHubError): self.snapshot(c)
                    else: self.assertFalse(self.snapshot(c)['known'])

    def test_excluded_catalogue_and_classifier_cannot_change_silently(self):
        c = fixture(); value = contract()
        value['workflows'].append({'path': '.github/workflows/manual.yml', 'blob': NEW, 'disposition': 'excluded', 'reason': 'Reviewed manual-only tool'})
        value['controls'] = {'scripts/classifier.py': MERGE}
        for rev in (HEAD, TARGET):
            c.responses[PREFIX + '/contents/.github/workflows?ref=' + rev] = [
                {'path': w['path'], 'type': 'file', 'sha': w['blob']} for w in value['workflows']]
            c.responses[PREFIX + '/contents/scripts/classifier.py?ref=' + rev] = {'path': 'scripts/classifier.py', 'type': 'file', 'sha': MERGE}
        self.assertTrue(self.snapshot(c, value)['known'])
        c.responses[PREFIX + '/contents/scripts/classifier.py?ref=' + HEAD]['sha'] = NEW
        self.assertEqual(self.snapshot(c, value)['reason'], 'control_blob_changed')

    def test_invalid_duplicate_partial_file_lists_fail_closed(self):
        for rows in ([], [{'filename': '../escape', 'status': 'modified'}],
                     [{'filename': 'src/a', 'status': 'modified'}] * 2):
            c = fixture(); c.page_responses[PREFIX + '/pulls/1/files'] = rows
            c.responses[PREFIX + '/pulls/1']['changed_files'] = max(1, len(rows))
            with self.subTest(rows=rows), self.assertRaises(GitHubError): self.snapshot(c)

    def test_renamed_typechange_nomatch_mixed_and_branch_are_unknown(self):
        for rows in ([{'filename': 'src/new', 'previous_filename': 'src/old', 'status': 'renamed'}],
                     [{'filename': 'src/a', 'status': 'changed'}],
                     [{'filename': 'other/a', 'status': 'modified'}],
                     [{'filename': 'src/a', 'status': 'modified'}, {'filename': 'other/a', 'status': 'removed'}]):
            c = fixture(); c.page_responses[PREFIX + '/pulls/1/files'] = rows
            c.responses[PREFIX + '/pulls/1']['changed_files'] = len(rows)
            with self.subTest(rows=rows): self.assertFalse(self.snapshot(c)['known'])
        c = fixture(); c.responses[PREFIX + '/pulls/1']['base']['ref'] = 'other'
        self.assertEqual(self.snapshot(c)['reason'], 'target_branch_outside_contract')

    def test_removed_is_covered_and_fingerprint_binds_status_head_and_contract(self):
        c = fixture(); initial = self.snapshot(c)['fingerprint']
        c.page_responses[PREFIX + '/pulls/1/files'][0]['status'] = 'removed'
        removed = self.snapshot(c)['fingerprint']; self.assertNotEqual(initial, removed)
        value = contract(); value['workflows'][0]['branches'] = None
        self.assertNotEqual(removed, self.snapshot(c, value)['fingerprint'])


class ObservationTests(unittest.TestCase):
    def test_union_requires_every_leaf_from_each_applicable_workflow(self):
        c = fixture(); service = api(c)
        value = service.config['conditional_required_policy'][REPO]
        row = copy.deepcopy(value['workflows'][0]); row.update(path='.github/workflows/second.yml', blob=NEW)
        row['leaves'] = [{'job_id': 'matrix', 'context': f'matrix ({v})', 'app_id': 15368} for v in ('3.8', '3.12')]
        value['workflows'].append(row)
        for rev in (HEAD, TARGET):
            c.responses[PREFIX + '/contents/.github/workflows?ref=' + rev] = [
                {'path': w['path'], 'sha': w['blob'], 'type': 'file'} for w in value['workflows']]
        c.responses[PREFIX + '/actions/workflows/second.yml'] = {'path': row['path'], 'id': 78, 'state': 'active'}
        run = copy.deepcopy(c.responses[PREFIX + '/actions/runs/100']); run.update(id=101, path=row['path'], workflow_id=78)
        c.responses[PREFIX + '/actions/runs/101'] = run
        c.page_responses[PREFIX + f'/actions/workflows/78/runs?event=pull_request&head_sha={HEAD}'] = [copy.deepcopy(run)]
        checks = c.page_responses[PREFIX + f'/commits/{HEAD}/check-runs?filter=latest']
        for i, leaf in enumerate(row['leaves']):
            job_id, check_id = 201+i, 10+i
            job = copy.deepcopy(c.responses[PREFIX + '/actions/jobs/200'])
            job.update(id=job_id, run_id=101, name=leaf['context'],
                       check_run_url=f'https://api.github.com/{PREFIX}/check-runs/{check_id}')
            c.responses[PREFIX + f'/actions/jobs/{job_id}'] = job
            checks.append(check('success', id=check_id, name=leaf['context'],
                                details_url=f'https://github.com/{REPO}/actions/runs/101/job/{job_id}'))
        self.assertEqual(service.observe(REPO, 1)['ci_state'], 'green')
        checks.pop(); self.assertEqual(service.observe(REPO, 1)['ci_state'], 'unknown')

    def test_bound_success_green_and_snapshot_rechecked(self):
        c = fixture(); state = api(c).observe(REPO, 1)
        self.assertEqual(state['ci_state'], 'green')
        self.assertEqual(state['conditional_required_policy_scope'], 'operator_reviewed_path_contract')
        self.assertEqual(sum(call[0].endswith('/files') for call in c.calls), 2)

    def test_each_matrix_leaf_and_exact_app_required(self):
        for kind in ('missing_matrix', 'other_app', 'neutral', 'skipped'):
            c = fixture(); service = api(c)
            if kind == 'missing_matrix':
                service.config['conditional_required_policy'][REPO]['workflows'][0]['leaves'].append(
                    {'job_id': 'unit', 'context': 'unit (other)', 'app_id': 15368})
            elif kind == 'other_app': c.page_responses[PREFIX + f'/commits/{HEAD}/check-runs?filter=latest'][0]['app']['id'] = 17
            else:
                c.page_responses[PREFIX + f'/commits/{HEAD}/check-runs?filter=latest'][0]['conclusion'] = kind
                c.responses[PREFIX + '/actions/jobs/200']['conclusion'] = kind
            with self.subTest(kind=kind): self.assertEqual(service.observe(REPO, 1)['ci_state'], 'unknown')

    def test_wrong_workflow_attempt_event_repo_link_job_or_check_cannot_satisfy_leaf(self):
        for section, key, value in [
            ('runs/100', 'path', '.github/workflows/other.yml'), ('runs/100', 'workflow_id', 88),
            ('runs/100', 'run_attempt', 2), ('runs/100', 'event', 'push'),
            ('runs/100', 'repository', {'full_name': 'other/repo'}),
            ('runs/100', 'head_repository', {'full_name': 'other/repo'}),
            ('runs/100', 'pull_requests', []), ('runs/100', 'head_sha', NEW),
            ('jobs/200', 'name', 'other'), ('jobs/200', 'head_sha', NEW),
            ('jobs/200', 'check_run_url', 'https://api.github.com/repos/owner/repo/check-runs/19')]:
            c = fixture(); c.responses[PREFIX + '/actions/' + section][key] = value
            with self.subTest(section=section, key=key):
                if key in {'repository', 'head_repository', 'pull_requests'}:
                    with self.assertRaises(GitHubError): api(c).observe(REPO, 1)
                else: self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'unknown')

    def test_incomplete_run_association_raises_read_error(self):
        for key, value in [('pull_requests', None), ('pull_requests', [{'number': 1}]),
                           ('repository', None), ('head_repository', [])]:
            c = fixture(); c.responses[PREFIX + '/actions/runs/100'][key] = value
            with self.subTest(key=key), self.assertRaises(GitHubError): api(c).observe(REPO, 1)

    def test_same_head_old_target_or_retargeted_run_is_not_current(self):
        for base in ({'sha': NEW, 'ref': 'main'}, {'sha': TARGET, 'ref': 'release'}):
            c = fixture(); c.responses[PREFIX + '/actions/runs/100']['pull_requests'][0]['base'] = base
            with self.subTest(base=base): self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'unknown')
        c = fixture(); c.responses[PREFIX + '/actions/runs/100']['pull_requests'][0].pop('base')
        with self.assertRaises(GitHubError): api(c).observe(REPO, 1)
        for base in ({'ref': 'main'}, {'sha': TARGET}):
            c = fixture(); c.responses[PREFIX + '/actions/runs/100']['pull_requests'][0]['base'] = base
            with self.subTest(base=base), self.assertRaises(GitHubError): api(c).observe(REPO, 1)
        self.assertEqual(api(fixture()).observe(REPO, 1)['ci_state'], 'green')

    def test_verified_ordered_merge_parents_only(self):
        c = fixture(); c.responses[PREFIX + '/pulls/1']['merge_commit_sha'] = MERGE
        c.responses[PREFIX + '/commits/' + MERGE] = {'parents': [{'sha': TARGET}, {'sha': HEAD}]}
        c.page_responses[PREFIX + f'/commits/{HEAD}/check-runs?filter=latest'] = []
        c.page_responses[PREFIX + f'/commits/{MERGE}/check-runs?filter=latest'] = [check('success', head_sha=MERGE)]
        c.page_responses[PREFIX + f'/commits/{MERGE}/statuses'] = []
        c.responses[PREFIX + '/actions/jobs/200']['head_sha'] = MERGE
        c.responses[PREFIX + '/actions/runs/100']['head_sha'] = MERGE
        c.page_responses[PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'] = []
        c.page_responses[PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={MERGE}'] = [copy.deepcopy(c.responses[PREFIX + '/actions/runs/100'])]
        self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'green')
        c.responses[PREFIX + '/commits/' + MERGE]['parents'].reverse()
        self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'unknown')

    def test_newer_queued_run_without_checks_fences_old_success(self):
        c = fixture(); endpoint = PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'
        newer = copy.deepcopy(c.page_responses[endpoint][0]); newer.update(id=101, status='queued', conclusion=None)
        c.page_responses[endpoint].append(newer)
        self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'unknown')
        self.assertFalse(any(call[0].endswith('/jobs/200') for call in c.calls))

    def test_latest_attempt_never_uses_previous_attempt_success(self):
        c = fixture(); endpoint = PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'
        c.page_responses[endpoint][0]['run_attempt'] = 2
        self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'unknown')

    def test_pending_retry_of_older_run_id_also_blocks(self):
        c = fixture(); endpoint = PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'
        older_retry = copy.deepcopy(c.page_responses[endpoint][0])
        older_retry.update(id=99, run_attempt=2, status='queued', conclusion=None)
        c.page_responses[endpoint].append(older_retry)
        self.assertEqual(api(c).observe(REPO, 1)['ci_state'], 'unknown')

    def test_latest_workflow_run_cannot_mix_older_matrix_leaf(self):
        c = fixture(); service = api(c)
        service.config['conditional_required_policy'][REPO]['workflows'][0]['leaves'].append(
            {'job_id': 'unit', 'context': 'second', 'app_id': 15368})
        endpoint = PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={HEAD}'
        newer = copy.deepcopy(c.page_responses[endpoint][0]); newer['id'] = 101
        c.page_responses[endpoint].append(newer); c.responses[PREFIX + '/actions/runs/101'] = newer
        job = copy.deepcopy(c.responses[PREFIX + '/actions/jobs/200'])
        job.update(id=201, run_id=101, name='second', check_run_url=f'https://api.github.com/{PREFIX}/check-runs/10')
        c.responses[PREFIX + '/actions/jobs/201'] = job
        c.page_responses[PREFIX + f'/commits/{HEAD}/check-runs?filter=latest'].append(
            check('success', id=10, name='second', details_url=f'https://github.com/{REPO}/actions/runs/101/job/201'))
        self.assertEqual(service.observe(REPO, 1)['ci_state'], 'unknown')

    def test_new_queued_run_between_green_reads_is_read_failure(self):
        c = fixture(); original = c.pages; reads = [0]
        def pages(endpoint, **kwargs):
            if '/actions/workflows/77/runs?' in endpoint:
                reads[0] += 1
                if reads[0] == 2:
                    newer = copy.deepcopy(c.page_responses[endpoint][0]); newer.update(id=101, status='queued')
                    c.page_responses[endpoint].append(newer)
            return original(endpoint, **kwargs)
        c.pages = pages
        with self.assertRaisesRegex(GitHubError, 'runs changed'): api(c).observe(REPO, 1)

    def test_uncovered_scope_blocks_even_unrelated_failed_check(self):
        c = fixture('failure'); c.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'outside'
        state = api(c).observe(REPO, 1)
        self.assertEqual(state['ci_state'], 'unknown'); self.assertFalse(state['required_policy_known'])

    def test_static_extra_requirement_is_not_replaced(self):
        self.assertEqual(api(required_checks={REPO: [{'context': 'operator-extra', 'app_id': 17}]}).observe(REPO, 1)['ci_state'], 'unknown')

    def test_count_or_target_change_during_observation_ineligible(self):
        for kind in ('count', 'target'):
            c = fixture(); original = copy.deepcopy(c.responses[PREFIX + '/pulls/1']); n = [0]
            def read(*args):
                n[0] += 1; row = copy.deepcopy(original)
                if n[0] > 1:
                    if kind == 'count': row['changed_files'] = 2
                    else: c.responses[PREFIX + '/git/ref/heads/main']['object']['sha'] = NEW
                return row
            c.responses[PREFIX + '/pulls/1'] = read
            with self.subTest(kind=kind): self.assertFalse(api(c).observe(REPO, 1)['eligible'])

    def test_green_recheck_scope_drift_raises_read_error(self):
        c = fixture(); original = conditional.conditional_required_checks; n = [0]
        def read(*args):
            n[0] += 1
            if n[0] == 2: c.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'src/other.py'
            return original(*args)
        with patch.object(repair, 'conditional_required_checks', read), self.assertRaises(GitHubError):
            api(c).observe(REPO, 1)

    def test_budget_exhausted_on_final_scope_read_cannot_be_green(self):
        c = fixture(); original = c.request; calls = [0]
        def read(endpoint, **kwargs):
            if '/contents/.github/workflows?' in endpoint:
                calls[0] += 1
                if calls[0] == 3: raise GitHubError('GitHub request budget exhausted')
            return original(endpoint, **kwargs)
        c.request = read
        with self.assertRaisesRegex(GitHubError, 'budget exhausted'): api(c).observe(REPO, 1)


class EpisodeTests(unittest.TestCase):
    def setUp(self):
        self.client = fixture('failure'); self.api = api(self.client)
        self.directory = tempfile.TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        self.store = repair.RepairStore(Path(self.directory.name) / 'state'); self.addCleanup(self.store.close)
        self.dispatch = Dispatch()

    def tick(self, now=1000):
        with patch.object(self.api, 'inventory', return_value=[REPO]):
            return repair.reconcile(self.api, self.store, self.dispatch, self.api.config, now)

    def test_actual_failed_leaf_dispatches_with_episode_fingerprint_only(self):
        self.assertEqual(self.tick()['actions'][0]['kind'], 'dispatched')
        saved = self.store.get(REPO, 1)
        self.assertRegex(saved['conditional_required_policy_fingerprint'], r'^[a-f0-9]{64}$')
        self.assertFalse(any('conditional' in key for key in self.dispatch.tasks[0]))

    def test_private_api_error_has_bounded_backoff_and_no_round(self):
        self.client.responses[PREFIX + '/contents/.github/workflows?ref=' + TARGET] = GitHubError('private unavailable', status=403)
        self.assertEqual(self.tick()['status'], 'read_backoff')
        self.assertIsNone(self.store.get(REPO, 1)); self.assertEqual(self.dispatch.tasks, [])
        calls = len(self.client.calls); self.tick(1001)
        self.assertEqual(len(self.client.calls), calls + 1)  # open PR list, no policy retry

    def test_unknown_does_not_dispatch_when_red(self):
        self.client.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'uncovered'
        self.tick(); self.assertEqual(self.dispatch.tasks, [])
        self.assertEqual(self.store.get(REPO, 1)['round'], 0)

    def test_candidate_outside_scope_or_control_pin_cannot_publish(self):
        for path in ('outside.py', FLOW):
            with self.subTest(path=path), self.assertRaises(repair.RepairError):
                self.api._path_policy(REPO, {'additions': [{'path': path}], 'deletions': []})
        self.api._path_policy(REPO, {'additions': [{'path': 'src/new.py'}], 'deletions': [{'path': 'src/old.py'}]})
        self.tick(); task = self.dispatch.tasks[0]; self.dispatch.complete(task)
        result = self.dispatch.replies[task['task_id']]['result']
        result['file_changes']['additions'][0]['path'] = 'outside.py'
        digest = repair.candidate_digest(result['file_changes'])
        result['candidate_sha256'] = result['review']['candidate_sha256'] = digest
        for receipt in result['checks']: receipt['candidate_sha256'] = digest
        self.tick(1120)
        self.assertEqual(self.store.get(REPO, 1)['status'], 'held')
        self.assertEqual(self.store.get(REPO, 1)['reason'], 'Candidate is outside the reviewed conditional contract')
        self.assertEqual(self.dispatch.retired, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_changed_scope_completed_worker_retires_without_publication(self):
        self.tick(); task = self.dispatch.tasks[0]; self.dispatch.complete(task)
        self.client.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'src/other.py'
        self.tick(1120)
        row = self.store.get(REPO, 1)
        self.assertEqual((row['status'], row['reason']), ('held', 'conditional_required_policy_changed'))
        self.assertEqual(self.dispatch.retired, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_unknown_scope_running_worker_cancels(self):
        self.tick(); task = self.dispatch.tasks[0]
        self.client.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'uncovered'
        self.tick(1120); self.assertEqual(self.dispatch.cancelled, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_last_fresh_observe_policy_drift_blocks_post(self):
        self.tick(); task = self.dispatch.tasks[0]; self.dispatch.complete(task)
        original = self.api.observe; n = [0]
        def observe(*args):
            n[0] += 1
            if n[0] == 2: self.client.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'src/new.py'
            return original(*args)
        with patch.object(self.api, 'observe', observe): self.tick(1120)
        self.assertEqual(self.dispatch.retired, [task['task_id']])
        self.assertFalse(any(c[1] == 'POST' for c in self.client.calls))

    def test_repaired_head_requires_fresh_applicability(self):
        self.tick(); old = self.store.get(REPO, 1)
        old.update(status='waiting_ci', worker_open=False, current_head=NEW)
        self.store.save(old, 1100, 'fixture_verified_publication')
        self.client.responses[PREFIX + '/pulls/1']['head']['sha'] = NEW
        self.client.responses[PREFIX + '/contents/.github/workflows?ref=' + NEW] = [
            {'path': FLOW, 'sha': BLOB, 'type': 'file'}]
        self.client.page_responses[PREFIX + f'/commits/{NEW}/check-runs?filter=latest'] = [check('success', head_sha=NEW)]
        self.client.page_responses[PREFIX + f'/commits/{NEW}/statuses'] = []
        self.client.responses[PREFIX + '/actions/jobs/200'].update(head_sha=NEW, conclusion='success')
        self.client.responses[PREFIX + '/actions/runs/100'].update(head_sha=NEW, conclusion='success', pull_requests=[{'number': 1, 'head': {'sha': NEW}, 'base': {'sha': TARGET, 'ref': 'main'}}])
        self.client.page_responses[PREFIX + f'/actions/workflows/77/runs?event=pull_request&head_sha={NEW}'] = [copy.deepcopy(self.client.responses[PREFIX + '/actions/runs/100'])]
        self.client.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'uncovered'
        self.tick(1120); self.assertNotEqual(self.store.get(REPO, 1)['status'], 'green')
        self.client.page_responses[PREFIX + '/pulls/1/files'][0]['filename'] = 'src/new.py'
        self.tick(1240)
        accepted = self.store.get(REPO, 1)
        self.assertEqual(accepted['status'], 'green')
        self.assertNotEqual(accepted['conditional_required_policy_fingerprint'], old['conditional_required_policy_fingerprint'])


if __name__ == '__main__':
    unittest.main()
