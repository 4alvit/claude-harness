"""Freshness gating is host-owned, nonmutating and independent of model claims."""
import copy
from datetime import datetime, timezone
import json
import unittest

import test_recurring_analysis as fixtures
from recurring_analysis import compact_triage_v3, sync_reviews, TRIAGE_PROMPT, TRIAGE_V3_PROMPT


class SourceFreshnessTests(unittest.TestCase):
    setUp = fixtures.ReviewSyncTests.setUp
    snapshot = fixtures.ReviewSyncTests.snapshot

    def prepare(self, **policy):
        self.snapshot({'fixture/one': {}, 'fixture/two': {}})
        config = json.loads(self.config.read_text())
        config.update(policy)
        self.config.write_text(json.dumps(config))
        sync_reviews(self.store, self.config)
        return [j for j in self.store.list() if j['kind'] == 'model-analysis']

    def retained(self):
        return (self.store.list(), {str(p): p.read_bytes() for p in
                (self.store.state_dir / 'project-reviews').rglob('*.json')})

    def test_disabled_source_excludes_owned_reviews_without_mutating_jobs_or_inputs(self):
        jobs = self.prepare()
        self.store.pause(jobs[0]['job_id'])
        self.store.pause(self.job['job_id'])
        before = self.retained()
        result = sync_reviews(self.store, self.config)
        self.assertEqual(result['reason'], 'source_disabled')
        self.assertEqual(set(result['excluded_job_ids']), {j['job_id'] for j in jobs})
        self.assertEqual(self.retained(), before)

    def test_uncertain_source_is_not_reconciled_or_resumed(self):
        self.prepare()
        self.store.tick(self.job['job_id'], executor=lambda *_: {'status': 'uncertain', 'replay_safe': False})
        before = self.retained()
        source = self.store.status(self.job['job_id'])
        self.assertEqual(sync_reviews(self.store, self.config)['reason'], 'source_uncertain')
        self.assertEqual(self.retained(), before)
        self.assertEqual(self.store.status(self.job['job_id']), source)

    def test_expiry_boundary_defers_without_changing_enablement(self):
        self.prepare()
        before = self.retained()
        self.now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc).timestamp()
        result = sync_reviews(self.store, self.config)
        self.assertEqual(result['reason'], 'inventory_expired')
        self.assertEqual(result['expires_at'], '2026-10-24T12:00:00+00:00')
        self.assertEqual(self.retained(), before)

    def test_missing_snapshot_defers_existing_reviews_instead_of_reusing_old_input(self):
        jobs = self.prepare()
        before = self.retained()
        (self.directory / 'snapshot.json').unlink()
        result = sync_reviews(self.store, self.config)
        self.assertEqual(result['state'], 'waiting_for_inventory')
        self.assertEqual(result['reason'], 'inventory_missing')
        self.assertEqual(set(result['excluded_job_ids']), {j['job_id'] for j in jobs})
        self.assertEqual(self.retained(), before)

    def test_missing_mismatched_or_invalid_report_preserves_inputs(self):
        self.prepare()
        before = self.retained()
        for report in ({}, {'observed_at': '2026-10-23T00:00:00Z'}, [], 'invalid'):
            with self.subTest(report=report):
                (self.directory / 'report.json').write_text(json.dumps(report))
                self.assertEqual(sync_reviews(self.store, self.config)['reason'], 'source_report_mismatch')
                self.assertEqual(self.retained(), before)

    def test_invalid_naive_and_future_timestamps_are_not_fresh(self):
        self.prepare()
        before = self.retained()
        original = json.loads((self.directory / 'snapshot.json').read_text())
        for stamp in ('not-a-date', '2026-10-24T00:00:00', '2026-10-24T01:00:01Z', '9999-12-31T23:59:59Z', None, True):
            with self.subTest(stamp=stamp):
                (self.directory / 'snapshot.json').write_text(json.dumps({**original, 'observed_at': stamp}))
                self.assertEqual(sync_reviews(self.store, self.config)['reason'], 'inventory_invalid')
                self.assertEqual(self.retained(), before)

    def test_invalid_age_policy_fails_before_source_or_review_changes(self):
        self.prepare()
        before = self.retained()
        original = json.loads(self.config.read_text())
        for value in (0, 59, 604801, True, None, '43200', 3600.5):
            with self.subTest(value=value):
                self.config.write_text(json.dumps({**original, 'max_inventory_age_seconds': value}))
                with self.assertRaises(ValueError):
                    sync_reviews(self.store, self.config)
                self.assertEqual(self.retained(), before)

    def test_clock_only_changes_do_not_rewrite_v3_source_hashes(self):
        self.prepare(review_format='triage-v3', generation='v6')
        before = self.retained()
        self.now += 120
        self.assertEqual(sync_reviews(self.store, self.config)['state'], 'synchronized')
        self.assertEqual(self.retained(), before)

    def test_v3_requires_explicit_new_generation_and_preserves_old_prompt(self):
        jobs = self.prepare(review_format='triage-v2', generation='v5')
        before = self.retained()
        policy = json.loads(self.config.read_text())
        policy['review_format'] = 'triage-v3'
        self.config.write_text(json.dumps(policy))
        with self.assertRaisesRegex(ValueError, 'new generation'):
            sync_reviews(self.store, self.config)
        self.assertEqual(self.retained(), before)
        policy['generation'] = 'v6'
        self.config.write_text(json.dumps(policy))
        sync_reviews(self.store, self.config)
        for job in jobs:
            self.assertFalse(self.store.status(job['job_id'])['enabled'])
            self.assertEqual(self.store.specification(job['job_id'])['task']['prompt'], TRIAGE_PROMPT)
        new = [j for j in self.store.list() if j['kind'] == 'model-analysis' and j['enabled']]
        self.assertEqual(len(new), 2)
        self.assertTrue(all(self.store.specification(j['job_id'])['task']['prompt'] == TRIAGE_V3_PROMPT for j in new))


    def test_running_source_silently_defers_without_consuming_attempts(self):
        jobs = self.prepare()
        def interrupted(*_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.store.tick(self.job['job_id'], executor=interrupted)
        before = self.retained()
        health = sync_reviews(self.store, self.config)
        self.assertEqual(health['state'], 'inventory_in_progress')
        self.assertEqual(health['reason'], 'source_running')
        self.assertEqual(set(health['excluded_job_ids']), {job['job_id'] for job in jobs})
        self.assertEqual(self.retained(), before)

    def test_malformed_snapshot_containers_are_source_failures_and_preserve_evidence(self):
        self.prepare(review_format='triage-v3', generation='shapes')
        before = self.retained()
        path = self.directory / 'snapshot.json'
        original = json.loads(path.read_text())
        cases = [
            {key: value for key, value in original.items() if key != 'repositories'},
            {**original, 'repositories': None}, {**original, 'repositories': []},
            {**original, 'repositories': {'fixture/one': None}},
            {**original, 'repositories': {'fixture/one': {'latest_runs': []}}},
            {**original, 'repositories': {'fixture/one': {'pulls': {'1': None}}}},
            {**original, 'repositories': {'fixture/one': {'latest_runs': {'1': {'status': []}}}}},
            {**original, 'observed_repositories': None},
            {**original, 'observed_code_scanning': 'fixture/one'},
            {**original, 'code_scanning': []},
            {**original, 'code_scanning': {'fixture/one': None}},
            {**original, 'code_scanning': {'fixture/one': {'1': {'severity': []}}}},
        ]
        for malformed in cases:
            with self.subTest(snapshot=malformed):
                path.write_text(json.dumps(malformed))
                health = sync_reviews(self.store, self.config)
                self.assertEqual(health['reason'], 'inventory_invalid')
                self.assertEqual(len(health['excluded_job_ids']), 2)
                self.assertEqual(self.retained(), before)

    def test_malformed_report_containers_are_paired_source_failures(self):
        self.prepare(review_format='triage-v3', generation='shapes')
        before = self.retained()
        path = self.directory / 'report.json'
        original = json.loads(path.read_text())
        for key, value in [('actions', None), ('actions', {}), ('errors', ['bad']),
                           ('events', None), ('events', [{'kind': []}]),
                           ('actions', [{'state': []}]),
                           ('actions', [{'state': 'blocked', 'cleanup': {'state': []}}])]:
            with self.subTest(key=key, value=value):
                path.write_text(json.dumps({**original, key: value}))
                health = sync_reviews(self.store, self.config)
                self.assertEqual(health['reason'], 'source_report_mismatch')
                self.assertEqual(len(health['excluded_job_ids']), 2)
                self.assertEqual(self.retained(), before)


class ActionableProjectionTests(unittest.TestCase):
    def document(self):
        return {'repository': 'fixture/one', 'inventory_attempt_at': '2026-10-24T00:00:00Z',
                'inventory_freshness': {'observed_at': '2026-10-24T00:00:00Z',
                    'expires_at': '2026-10-24T12:00:00+00:00', 'max_age_seconds': 43200},
                'evidence': {'default_branch': 'main', 'observed_at': '2026-10-24T00:01:00Z',
                             'latest_runs': {}, 'pulls': {}, 'issues': {}},
                'observation_quality': {'metadata_current': True, 'code_scanning_current': False,
                                        'code_scanning_requested': False},
                'code_scanning': None, 'maintenance_actions': [], 'observation_errors': []}

    def test_not_requested_scanning_is_distinct_from_unavailable_and_zero(self):
        source = self.document()
        self.assertEqual(compact_triage_v3(source)['code_scanning']['status'], 'not_requested')
        source['observation_quality']['code_scanning_requested'] = True
        self.assertEqual(compact_triage_v3(source)['code_scanning']['status'], 'not_established')
        source['observation_quality']['code_scanning_current'] = True
        source['code_scanning'] = {}
        result = compact_triage_v3(source)['code_scanning']
        self.assertEqual(result['status'], 'current')
        self.assertEqual(result['observed_open_count'], 0)

    def test_repository_observation_time_and_expiry_are_fixed_with_legacy_fallback(self):
        source = self.document()
        value = compact_triage_v3(source)['freshness']
        self.assertEqual(value['metadata_observed_at'], '2026-10-24T00:01:00Z')
        self.assertEqual(value['metadata_expires_at'], '2026-10-24T12:01:00+00:00')
        self.assertEqual(value['metadata_timestamp_source'], 'repository_observation')
        source['evidence'].pop('observed_at')
        value = compact_triage_v3(source)['freshness']
        self.assertEqual(value['metadata_timestamp_source'], 'legacy_inventory_attempt')
        self.assertEqual(value['metadata_observed_at'], source['inventory_attempt_at'])

    def test_open_issue_survives_row_limit_before_closed_issues(self):
        source = self.document()
        source['evidence']['issues'] = {str(i): {'number': i, 'state': 'closed', 'title': 'closed'} for i in range(1, 9)}
        source['evidence']['issues']['99'] = {'number': 99, 'state': 'open', 'updated_at': '2026-10-23T00:00:00Z'}
        before = copy.deepcopy(source)
        result = compact_triage_v3(source)['issues']
        self.assertEqual(result['rows'][0]['number'], 99)
        self.assertEqual(result['rows'][0]['updated_at'], '2026-10-23T00:00:00Z')
        self.assertEqual(result['sample_count'], 9)
        self.assertEqual(result['omitted_rows'], 4)
        self.assertEqual(source, before)

    def test_snapshot_relevant_failures_survive_before_old_branch_failures(self):
        source = self.document()
        source['evidence']['pulls'] = {'9': {'number': 9, 'head_sha': 'open-pr-head'}}
        rows = {str(i): {'id': i, 'status': 'completed', 'conclusion': 'failure', 'head_branch': 'old', 'head_sha': 'old'} for i in range(1, 8)}
        rows['99'] = {'id': 99, 'status': 'completed', 'conclusion': 'failure', 'head_branch': 'feature', 'head_sha': 'open-pr-head', 'event': 'pull_request', 'updated_at': '2026-10-23T00:00:00Z'}
        rows['100'] = {'id': 100, 'status': 'completed', 'conclusion': 'failure', 'head_branch': 'main', 'head_sha': 'main-head'}
        source['evidence']['latest_runs'] = rows
        result = compact_triage_v3(source)['workflow_observations']['failed']
        self.assertEqual([r['id'] for r in result['rows'][:2]], [99, 100])
        self.assertEqual(result['rows'][0]['relevance'], 'matches_open_pr_head_in_snapshot')
        self.assertEqual(result['rows'][1]['relevance'], 'default_branch_in_snapshot')
        self.assertEqual(result['rows'][0]['event'], 'pull_request')
        self.assertEqual(result['sample_count'], 9)
        self.assertEqual(result['omitted_rows'], 4)

    def test_explicit_blocked_pr_survives_row_limit(self):
        source = self.document()
        source['evidence']['pulls'] = {str(i): {'number': i} for i in range(1, 12)}
        source['maintenance_actions'] = [{'number': 2, 'state': 'blocked', 'blockers': ['checks pending']}]
        result = compact_triage_v3(source)['open_pull_requests']
        self.assertEqual(result['rows'][0]['number'], 2)
        self.assertEqual(result['sample_count'], 11)
        self.assertEqual(result['omitted_rows'], 6)

    def test_invalid_repository_observation_time_stays_unknown(self):
        source = self.document()
        source['evidence']['observed_at'] = 'invalid'
        freshness = compact_triage_v3(source)['freshness']
        self.assertIsNone(freshness['metadata_observed_at'])
        self.assertIsNone(freshness['metadata_expires_at'])
        self.assertEqual(freshness['metadata_status'], 'not_established')

    def test_v3_projection_is_deterministic_and_preserves_error_section(self):
        source = self.document()
        source['observation_errors'] = [{'section': 'code_scanning', 'error': 'Unavailable'}]
        self.assertEqual(compact_triage_v3(source), compact_triage_v3(copy.deepcopy(source)))
        self.assertEqual(compact_triage_v3(source)['observation_errors']['rows'][0]['section'], 'code_scanning')
        self.assertLess(len(TRIAGE_V3_PROMPT.encode()), 2000)


if __name__ == '__main__':
    unittest.main()
