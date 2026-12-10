"""Opt-in PR-target metadata supersession, using provider fixtures only."""
import copy
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'lib'), str(Path(__file__).resolve().parent)]
import github_pr_repair as repair
from pr_repair_actions import ActionsEvidenceError, bind_optional_cancelled_checks, validate_optional_metadata_contract
from test_github_pr_repair import HEAD, TARGET, MERGE, NEW, REPO
from test_pr_repair_optional_metadata import BLOB, PATH, RULE, CAT, CHECKS, PREFIX, setup_metadata

CALLEE = '.github/workflows/metadata-reusable.yml'
SCRIPT = '.github/scripts/metadata.py'
TARGET_CAT = PREFIX + f'/actions/workflows/88/runs?event=pull_request_target&head_sha={HEAD}'


def target_fixture(successor=True):
    client, policy = setup_metadata(successor)
    repo = dict(id=42, full_name=REPO, name='repo', url='https://api.github.com/' + PREFIX)
    client.responses[PREFIX] = dict(repo, default_branch='main')
    pull = client.responses[PREFIX + '/pulls/1']
    for side in ('head', 'base'):
        pull[side]['repo'] = copy.deepcopy(repo)
    rule = dict(RULE, version=2, event='pull_request_target',
                workflow_blobs={PATH: BLOB, CALLEE: 'e' * 40, SCRIPT: 'd' * 40})
    policy['optional_cancelled_metadata'][REPO] = [rule]
    rows = client.page_responses.pop(CAT)
    for run in rows:
        run.update(event='pull_request_target', repository=copy.deepcopy(repo), head_repository=copy.deepcopy(repo))
        run['pull_requests'][0]['head'].update(ref='fix/test', repo=copy.deepcopy(repo))
        run['pull_requests'][0]['base']['repo'] = copy.deepcopy(repo)
        client.responses[PREFIX + f'/actions/runs/{run["id"]}'] = copy.deepcopy(run)
    client.page_responses[TARGET_CAT] = rows
    for path, blob in rule['workflow_blobs'].items():
        for revision in (HEAD, TARGET):
            client.responses[PREFIX + f'/contents/{path}?ref={revision}'] = dict(type='file', path=path, sha=blob)
    return client, policy, rule


class TargetMetadataTests(unittest.TestCase):
    def setUp(self):
        self.network = patch.object(socket, 'socket', side_effect=AssertionError('network forbidden'))
        self.process = patch.object(subprocess, 'Popen', side_effect=AssertionError('process forbidden'))
        self.network.start(); self.process.start()
        self.addCleanup(self.network.stop); self.addCleanup(self.process.stop)

    def bind(self, client, rule, *, required=(), known=True, revisions=None, target=TARGET, branch='main'):
        raw = client.page_responses[CHECKS]
        checks = [dict(name=x['name'], status=x['status'], conclusion=x['conclusion'],
                       id=x['id'], head_sha=x['head_sha'], kind='check', app_id=x['app']['id'],
                       url=x['details_url']) for x in raw]
        try:
            return bind_optional_cancelled_checks(client, REPO, 1, HEAD, target, branch,
                'fix/test', revisions or [HEAD], [rule], ['.github/workflows/ci.yml'],
                list(required), known, checks)
        finally:
            self.assertTrue(all(c[1] in {'GET', 'PAGES'} for c in client.calls))
            self.assertEqual(client.logs, [])

    def assert_closed(self, client, rule, **kwargs):
        try:
            result = self.bind(client, rule, **kwargs)
        except ActionsEvidenceError:
            return
        self.assertFalse(result['known'])
        self.assertEqual(result['admitted'], [])

    def test_superseded_exact_metadata_does_not_become_product_success(self):
        client, policy, rule = target_fixture()
        result = self.bind(client, rule)
        self.assertTrue(result['known'])
        self.assertFalse(result['pending'])
        self.assertEqual(len(result['admitted']), 1)
        proof = result['admitted'][0]
        self.assertEqual(proof['disposition'], 'superseded')
        self.assertEqual(proof['superseded_by']['run_id'], 120)
        self.assertEqual(proof['superseded_by']['job_id'], 220)
        self.assertEqual(len(result['workflow_blobs']), 6)
        self.assertEqual(result['default_source'], result['default_source_readback'])
        self.assertEqual(result['default_source']['sha'], TARGET)
        with patch.object(repair, 'live_required_checks', return_value=dict(
                checks=[dict(context='unit', app_id=15368)], fingerprint='1' * 64, not_evaluated_types=[])):
            state = repair.GitHubRepair(client, policy).observe(REPO, 1)
        self.assertEqual(state['ci_state'], 'failed')
        self.assertEqual([x['name'] for x in state['failures']], ['unit'])
        self.assertEqual(len(state['checks']), 3)

    def test_lagging_pull_base_sha_still_binds(self):
        # REST pull.base.sha lags the live default-branch tip for behind PRs;
        # binding must not require equality with the live target.
        client, _, rule = target_fixture()
        client.responses[PREFIX + '/pulls/1']['base']['sha'] = NEW
        self.assertTrue(self.bind(client, rule)['known'])

    def test_no_successor_or_latest_cancelled_never_admitted(self):
        client, _, rule = target_fixture(False)
        self.assert_closed(client, rule)
        for outcome in ('cancelled', 'neutral', 'failure'):
            with self.subTest(outcome=outcome):
                client, _, rule = target_fixture()
                client.page_responses[TARGET_CAT][-1]['conclusion'] = outcome
                client.responses[PREFIX + '/actions/runs/120']['conclusion'] = outcome
                client.responses[PREFIX + '/actions/jobs/220']['conclusion'] = outcome
                client.page_responses[CHECKS][-1]['conclusion'] = outcome
                self.assert_closed(client, rule)

    def test_actual_minimal_nested_repository_schema_is_sufficient(self):
        client, _, rule = target_fixture()
        for run in client.page_responses[TARGET_CAT]:
            for side in ('head', 'base'):
                run['pull_requests'][0][side]['repo'].pop('full_name')
            client.responses[PREFIX + f'/actions/runs/{run["id"]}'] = copy.deepcopy(run)
        self.assertTrue(self.bind(client, rule)['known'])
        for field in ('name', 'url'):
            client, _, rule = target_fixture()
            run = client.page_responses[TARGET_CAT][0]
            nested = run['pull_requests'][0]['head']['repo']
            nested.pop('full_name'); nested.pop(field)
            client.responses[PREFIX + '/actions/runs/110'] = copy.deepcopy(run)
            self.assert_closed(client, rule)

    def test_callee_and_script_drift_at_head_or_default_fail_closed(self):
        for path in (PATH, CALLEE, SCRIPT):
            for revision in (HEAD, TARGET):
                with self.subTest(path=path, revision=revision):
                    client, _, rule = target_fixture()
                    client.responses[PREFIX + f'/contents/{path}?ref={revision}']['sha'] = '0' * 40
                    self.assert_closed(client, rule)

    def test_closure_response_path_and_provider_identity_are_exact(self):
        for mutation in ('path', 'inactive', 'workflow_id'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture()
                if mutation == 'path':
                    client.responses[PREFIX + f'/contents/{CALLEE}?ref={HEAD}']['path'] = 'other.yml'
                elif mutation == 'inactive':
                    client.responses[PREFIX + '/actions/workflows/88']['state'] = 'disabled_manually'
                else:
                    client.responses[PREFIX + '/actions/workflows/88']['id'] = 89
                self.assert_closed(client, rule)

    def test_default_branch_and_ref_must_bind_current_target(self):
        for mutation in ('nondefault', 'ref', 'repo', 'repo_id_missing', 'ref_identity'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture()
                if mutation == 'nondefault':
                    client.responses[PREFIX]['default_branch'] = 'release'
                    client.responses[PREFIX + '/git/ref/heads/release'] = dict(ref='refs/heads/release', object=dict(type='commit', sha=TARGET))
                elif mutation == 'ref':
                    client.responses[PREFIX + '/git/ref/heads/main']['object']['sha'] = NEW
                elif mutation == 'repo':
                    client.responses[PREFIX]['full_name'] = 'other/repo'
                elif mutation == 'repo_id_missing':
                    client.responses[PREFIX].pop('id')
                else:
                    client.responses[PREFIX + '/git/ref/heads/main']['ref'] = 'refs/heads/other'
                self.assert_closed(client, rule)

    def test_default_or_pr_source_change_during_read_cannot_be_admitted(self):
        for mutation in ('default_sha', 'default_name', 'pr_head', 'pr_draft'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture()
                endpoint = PREFIX + ('/pulls/1' if mutation.startswith('pr_') else
                    '/git/ref/heads/main' if mutation == 'default_sha' else '')
                original = copy.deepcopy(client.responses[endpoint]); calls = []
                def changed(*_):
                    value = copy.deepcopy(original)
                    if calls:
                        if mutation == 'default_sha': value['object']['sha'] = NEW
                        elif mutation == 'default_name': value['default_branch'] = 'release'
                        elif mutation == 'pr_head': value['head']['sha'] = NEW
                        else: value['draft'] = True
                    calls.append(True)
                    return value
                client.responses[endpoint] = changed
                client.responses[PREFIX + '/git/ref/heads/release'] = dict(ref='refs/heads/release', object=dict(type='commit', sha=TARGET))
                self.assert_closed(client, rule)

    def test_direct_pr_must_be_current_open_same_repo_and_branch(self):
        for mutation in ('head', 'head_ref', 'base_ref', 'fork', 'missing_repo', 'number', 'closed'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture(); p = client.responses[PREFIX + '/pulls/1']
                if mutation == 'head': p['head']['sha'] = NEW
                elif mutation == 'head_ref': p['head']['ref'] = 'other'
                elif mutation == 'base_ref': p['base']['ref'] = 'other'
                elif mutation == 'fork': p['head']['repo']['id'] = 43
                elif mutation == 'missing_repo': p['head'].pop('repo')
                elif mutation == 'number': p['number'] = 2
                else: p['state'] = 'closed'
                self.assert_closed(client, rule)

    def test_run_association_repository_context_and_attempt_must_be_exact(self):
        for mutation in ('head', 'base', 'base_ref', 'head_ref', 'pr_number', 'nested_fork',
                         'missing_nested_repo', 'duplicate_association', 'run_fork',
                         'top_repository', 'event', 'attempt'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture(); run = client.page_responses[TARGET_CAT][0]
                if mutation == 'head': run['head_sha'] = NEW
                elif mutation == 'base': run['pull_requests'][0]['base']['sha'] = NEW
                elif mutation == 'base_ref': run['pull_requests'][0]['base']['ref'] = 'other'
                elif mutation == 'head_ref': run['head_branch'] = 'other'
                elif mutation == 'pr_number': run['pull_requests'][0]['number'] = 2
                elif mutation == 'nested_fork': run['pull_requests'][0]['head']['repo']['id'] = 43
                elif mutation == 'missing_nested_repo': run['pull_requests'][0]['head'].pop('repo')
                elif mutation == 'duplicate_association': run['pull_requests'].append(copy.deepcopy(run['pull_requests'][0]))
                elif mutation == 'run_fork': run['head_repository']['id'] = 43
                elif mutation == 'top_repository': run['repository']['full_name'] = 'other/repo'
                elif mutation == 'event': run['event'] = 'push'
                else: run['run_attempt'] = True
                client.responses[PREFIX + '/actions/runs/110'] = copy.deepcopy(run)
                self.assert_closed(client, rule)

    def test_job_check_app_and_positive_attempt_identity(self):
        for mutation in ('job_id', 'run_id', 'head', 'name', 'check_url', 'attempt_zero',
                         'attempt_bool', 'check_app', 'check_id_bool', 'duplicate'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture(); j = client.responses[PREFIX + '/actions/jobs/210']; c = client.page_responses[CHECKS][1]
                if mutation == 'job_id': j['id'] = 211
                elif mutation == 'run_id': j['run_id'] = 111
                elif mutation == 'head': j['head_sha'] = NEW
                elif mutation == 'name': j['name'] = 'unit'
                elif mutation == 'check_url': j['check_run_url'] = 'https://api.github.com/repos/other/repo/check-runs/10'
                elif mutation == 'attempt_zero': j['run_attempt'] = 0
                elif mutation == 'attempt_bool': j['run_attempt'] = True
                elif mutation == 'check_app': c['app']['id'] = 99
                elif mutation == 'check_id_bool': c['id'] = True
                else: client.page_responses[CHECKS].append(copy.deepcopy(c))
                self.assert_closed(client, rule)

    def test_required_context_and_unknown_policy_veto(self):
        for app in (None, 15368):
            client, _, rule = target_fixture()
            self.assert_closed(client, rule, required=[dict(context='Auto Approve', app_id=app)])
        client, _, rule = target_fixture()
        self.assert_closed(client, rule, known=False)

    def test_catalogue_retry_pending_and_direct_readback_drift(self):
        for mutation in ('older_retry', 'newer_retry', 'omitted_old', 'direct_branch'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture()
                if mutation in ('older_retry', 'newer_retry'):
                    key = '110' if mutation == 'older_retry' else '120'
                    client.responses[PREFIX + '/actions/runs/' + key].update(run_attempt=2, status='queued', conclusion=None)
                elif mutation == 'omitted_old': client.page_responses[TARGET_CAT].pop(0)
                else: client.responses[PREFIX + '/actions/runs/120']['head_branch'] = 'other'
                self.assert_closed(client, rule)

    def test_successor_requires_actual_same_app_check_job_and_attempt(self):
        for mutation in ('missing_check', 'wrong_app', 'wrong_job', 'bool_attempt', 'wrong_check_url'):
            with self.subTest(mutation=mutation):
                client, _, rule = target_fixture()
                if mutation == 'missing_check': client.page_responses[CHECKS].pop()
                elif mutation == 'wrong_app': client.page_responses[CHECKS][-1]['app']['id'] = 99
                elif mutation == 'wrong_job': client.responses[PREFIX + '/actions/jobs/220']['name'] = 'other'
                elif mutation == 'bool_attempt': client.responses[PREFIX + '/actions/jobs/220']['run_attempt'] = True
                else: client.responses[PREFIX + '/actions/jobs/220']['check_run_url'] = 'https://api.github.com/repos/other/repo/check-runs/11'
                self.assert_closed(client, rule)

    def test_failed_completed_retry_of_older_run_cannot_hide_behind_new_success(self):
        for outcome in ('failure', 'timed_out', 'startup_failure', 'action_required', 'stale', None):
            with self.subTest(outcome=outcome):
                client, _, rule = target_fixture()
                historical = copy.deepcopy(client.responses[PREFIX + '/actions/runs/110'])
                client.responses[PREFIX + '/actions/runs/110/attempts/1'] = historical
                client.page_responses[TARGET_CAT][0].update(run_attempt=2, conclusion=outcome)
                client.responses[PREFIX + '/actions/runs/110'] = copy.deepcopy(client.page_responses[TARGET_CAT][0])
                # Raw check API still exposes cancelled attempt1 and the other
                # run's success; no failed retry check has appeared there yet.
                result = self.bind(client, rule)
                self.assertFalse(result['known'])
                self.assertEqual(result['admitted'], [])
                reason = 'optional_metadata_unqualified_run_conclusion' if outcome is None else 'optional_metadata_failed_run'
                self.assertIn(reason, result['reasons'])

    def test_metadata_failure_catalogue_blocks_even_without_cancelled_raw_check(self):
        client, _, rule = target_fixture()
        client.page_responses[TARGET_CAT][0]['conclusion'] = 'failure'
        client.responses[PREFIX + '/actions/runs/110']['conclusion'] = 'failure'
        client.page_responses[CHECKS] = [r for r in client.page_responses[CHECKS] if r['conclusion'] != 'cancelled']
        result = self.bind(client, rule)
        self.assertFalse(result['known'])
        self.assertIn('optional_metadata_failed_run', result['reasons'])

    def test_completed_successor_retry_requires_current_positive_job_attempt(self):
        for attempt in (1, None):
            with self.subTest(attempt=attempt):
                client, _, rule = target_fixture()
                client.page_responses[TARGET_CAT][-1]['run_attempt'] = 2
                client.responses[PREFIX + '/actions/runs/120']['run_attempt'] = 2
                if attempt is None: client.responses[PREFIX + '/actions/jobs/220'].pop('run_attempt')
                else: client.responses[PREFIX + '/actions/jobs/220']['run_attempt'] = attempt
                self.assert_closed(client, rule)
        client, _, rule = target_fixture()
        client.page_responses[TARGET_CAT][-1]['run_attempt'] = 2
        client.responses[PREFIX + '/actions/runs/120']['run_attempt'] = 2
        client.responses[PREFIX + '/actions/jobs/220']['run_attempt'] = 2
        self.assertTrue(self.bind(client, rule)['known'])

    def test_merge_check_revision_requires_exact_current_merge_parents(self):
        client, _, rule = target_fixture()
        self.assert_closed(client, rule, revisions=[HEAD, NEW])
        client, _, rule = target_fixture()
        client.responses[PREFIX + '/pulls/1']['merge_commit_sha'] = MERGE
        client.responses[PREFIX + '/commits/' + MERGE] = dict(parents=[dict(sha=NEW), dict(sha=HEAD)])
        self.assert_closed(client, rule, revisions=[HEAD, MERGE])
        client, _, rule = target_fixture()
        self.assert_closed(client, rule, revisions=[HEAD, []])

    def test_default_branch_path_is_validated_before_ref_request(self):
        for branch in ('.', '../other', '/main', 'main//other', 'main\\other'):
            with self.subTest(branch=branch):
                client, _, rule = target_fixture()
                client.responses[PREFIX]['default_branch'] = branch
                self.assert_closed(client, rule)

    def test_v2_cannot_reuse_unqualified_v1_blob_response_path(self):
        client, _, rule = target_fixture()
        rule['context'] = 'Other metadata context'
        client.page_responses[CAT] = []
        for revision in (HEAD, TARGET):
            client.responses[PREFIX + f'/contents/{PATH}?ref={revision}'].pop('path')
        with self.assertRaisesRegex(ActionsEvidenceError, 'closure response path differs'):
            bind_optional_cancelled_checks(client, REPO, 1, HEAD, TARGET, 'main',
                'fix/test', [HEAD], [RULE, rule], ['.github/workflows/ci.yml'], [], True, [])


class TargetContractTests(unittest.TestCase):
    def test_versions_and_closure_schema_remain_explicit(self):
        _, _, rule = target_fixture()
        validate_optional_metadata_contract([rule], ['.github/workflows/ci.yml'])
        bad = []
        for values in (dict(version=1), dict(event='pull_request'), dict(workflow_blobs={}),
                       dict(workflow_blobs={CALLEE: BLOB}),
                       dict(workflow_blobs={PATH: NEW}),
                       dict(workflow_blobs={PATH: BLOB, '../escape.yml': BLOB}),
                       dict(workflow_blobs={PATH: BLOB, '.git/config': BLOB}),
                       dict(workflow_blobs={PATH: BLOB, CALLEE: None}),
                       dict(workflow_blobs={PATH: BLOB, **{f'scripts/{i}.py': BLOB for i in range(32)}})):
            bad.append(dict(rule, **values))
        bad.append(dict(RULE, event='pull_request_target'))
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ActionsEvidenceError):
                validate_optional_metadata_contract([value], [])
        for trusted in ([PATH], [CALLEE], ['.github/workflows/*']):
            with self.subTest(trusted=trusted), self.assertRaises(ActionsEvidenceError):
                validate_optional_metadata_contract([rule], trusted)


if __name__ == '__main__':
    unittest.main()
