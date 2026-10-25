"""Compact triage must preserve unknowns, failure classes and bounded coverage."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from recurring_analysis import compact_triage, sync_reviews, _encoded_source
import recurring_tasks
import recurring_service
import test_recurring_analysis as fixtures


class CompactTriageTests(unittest.TestCase):
    def document(self):
        return {'repository': 'fixture/one', 'inventory_attempt_at': '2026-10-24T00:00:00Z',
                'evidence': {'latest_runs': {}, 'pulls': {}, 'issues': {}},
                'observation_quality': {'metadata_current': True, 'code_scanning_current': False},
                'code_scanning': None, 'maintenance_actions': [], 'observation_errors': [],
                'scope': 'metadata only'}

    def test_unknown_scanning_never_means_no_open_findings(self):
        source = self.document()
        for value in (None, {}, {'3': {'number': 3, 'rule': 'example'}}):
            source['code_scanning'] = value
            result = compact_triage(source)['code_scanning']
            self.assertEqual(result['status'], 'not_established')
            self.assertIsNone(result['observed_open_count'])
        source['observation_quality']['code_scanning_current'] = True
        source['code_scanning'] = None
        self.assertIsNone(compact_triage(source)['code_scanning']['observed_open_count'])
        source['code_scanning'] = {}
        self.assertEqual(compact_triage(source)['code_scanning']['observed_open_count'], 0)

    def test_failed_cancelled_skipped_and_action_required_are_distinct(self):
        source = self.document()
        conclusions = ['failure', 'timed_out', 'startup_failure', 'cancelled', 'skipped', 'action_required', 'success', None]
        source['evidence']['latest_runs'] = {str(i): {'id': i, 'status': 'queued' if value is None else 'completed', 'conclusion': value}
                                              for i, value in enumerate(conclusions)}
        result = compact_triage(source)['workflow_observations']
        self.assertEqual(result['sample_count'], 8)
        self.assertEqual(result['failed']['sample_count'], 3)
        for name in ('cancelled', 'skipped', 'action_required', 'pending'):
            self.assertEqual(result[name]['sample_count'], 1)
        self.assertEqual(result['conclusion_counts']['not_completed'], 1)

    def test_rows_and_text_are_explicitly_bounded_not_silently_complete(self):
        source = self.document()
        source['evidence']['pulls'] = {str(i): {'number': i, 'title': 'x' * 500} for i in range(19)}
        result = compact_triage(source)['open_pull_requests']
        self.assertEqual(result['sample_count'], 19)
        self.assertEqual(len(result['rows']), 5)
        self.assertEqual(result['omitted_rows'], 14)
        self.assertEqual(result['rows'][0]['truncated_fields'], ['title'])
        self.assertEqual(len(result['rows'][0]['title']), 240)

    def test_projection_binds_original_and_does_not_mutate_or_infer_changes(self):
        source = self.document(); before = copy.deepcopy(source)
        result = compact_triage(source, baseline=True)
        envelope = {'document': source, 'events': [], 'baseline': True}
        expected = hashlib.sha256((json.dumps(envelope, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()).hexdigest()
        self.assertEqual(result['source_document_sha256'], expected)
        self.assertIn('no change inference', result['issue_change_scope'])
        self.assertEqual(source, before)
        self.assertNotIn('independently_accepted', result)

    def test_invalid_observation_group_is_rejected(self):
        source = self.document()
        for invalid in ([], {'bad': 'not an object'}):
            source['evidence']['pulls'] = invalid
            with self.assertRaises(ValueError): compact_triage(source)

    def test_bounded_mapping_rows_survive_canonical_source_roundtrip(self):
        source = self.document()
        keys = ['z', 'b', 'r', 'a', 'x', 'c', 'q']
        rows = {key: {'id': number, 'number': number, 'status': 'completed',
                      'conclusion': 'failure'} for number, key in enumerate(keys)}
        for name in ('latest_runs', 'pulls', 'issues'):
            source['evidence'][name] = copy.deepcopy(rows)
        source['code_scanning'] = copy.deepcopy(rows)
        source['observation_quality']['code_scanning_current'] = True
        source['maintenance_actions'] = [{'number': number} for number in [6, 2, 5, 1, 4, 0, 3]]
        source['observation_errors'] = [{'error': str(number)} for number in [6, 2, 5, 1, 4, 0, 3]]
        events = [{'number': number} for number in [6, 2, 5, 1, 4, 0, 3]]
        before = copy.deepcopy(source)
        projection = compact_triage(source, events=events, baseline=True)
        envelope = json.loads(_encoded_source({'document': source, 'events': events, 'baseline': True}))
        rebuilt = compact_triage(envelope['document'], events=envelope['events'], baseline=envelope['baseline'])
        self.assertEqual(projection, rebuilt)
        self.assertEqual(_encoded_source(projection), _encoded_source(rebuilt))
        expected = [rows[key]['number'] for key in sorted(keys)[:5]]
        for group, field in [(projection['workflow_observations']['failed'], 'id'),
                             (projection['open_pull_requests'], 'number'),
                             (projection['issues'], 'number'),
                             (projection['code_scanning']['retained_observations'], 'number')]:
            self.assertEqual([row[field] for row in group['rows']], expected)
            self.assertEqual(group['sample_count'], 7)
            self.assertEqual(group['omitted_rows'], 2)
        self.assertEqual([row['number'] for row in projection['observed_events']['rows']], [6, 2, 5, 1, 4])
        self.assertEqual([row['number'] for row in projection['maintenance_actions']['rows']], [6, 2, 5, 1, 4])
        self.assertEqual([row['error'] for row in projection['observation_errors']['rows']], ['6', '2', '5', '1', '4'])
        self.assertEqual(source, before)


class CompactTriageSyncTests(unittest.TestCase):
    setUp = fixtures.ReviewSyncTests.setUp
    snapshot = fixtures.ReviewSyncTests.snapshot

    def prepare_compact(self):
        self.snapshot({'fixture/one': {'latest_runs': {'1': {'id': 1, 'status': 'completed', 'conclusion': 'cancelled'}}}})
        policy = json.loads(self.config.read_text()); policy.update(review_format='triage-v2', generation='v5')
        self.config.write_text(json.dumps(policy));sync_reviews(self.store, self.config)
        return next(job for job in self.store.list() if job['kind'] == 'model-analysis')

    def test_full_source_is_retained_immutably_and_old_source_survives_refresh(self):
        job = self.prepare_compact()
        workdir = Path(self.store.specification(job['job_id'])['task']['workdir'])
        compact = json.loads((workdir/'github-evidence.json').read_text())
        archive = workdir.parents[1]/'.sources'/(compact['source_document_sha256']+'.json')
        original = archive.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), compact['source_document_sha256'])
        self.snapshot({'fixture/one': {'stars': 5}})
        sync_reviews(self.store, self.config)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(len(list(archive.parent.glob('*.json'))), 2)

    def test_host_facts_are_recomputed_without_republishing_unverified_model_summary(self):
        job = self.prepare_compact()
        def execute(spec, model, context):
            recurring_tasks._capture_inputs(spec['task'], context['directory'])
            return {'status': 'succeeded', 'replay_safe': True, 'host_observations': {'forged': True},
                    'report': {'summary': 'No open scanning findings; one failed workflow.'}}
        result = self.store.tick(job['job_id'], executor=execute)['run']['result']
        facts = result['host_observations']
        self.assertEqual(facts['failed_workflow_count'], 0)
        self.assertEqual(facts['cancelled_workflow_count'], 1)
        self.assertEqual(facts['code_scanning_status'], 'not_established')
        self.assertIsNone(facts['open_scanning_count'])
        self.assertFalse(facts['narrative_verified'])
        summary = recurring_service.summarize_run({'state':'succeeded','result':result})
        self.assertIn('Code scanning: outside the configured observation scope', summary)
        self.assertIn('Failed 0; cancelled 1', summary)
        self.assertNotIn('No open scanning findings', summary)
        self.assertNotIn('one failed workflow', summary)
        self.assertIn('Model draft retained locally', summary)
        self.assertIn('require separate review', summary)
        self.assertEqual(result['report']['summary'], 'No open scanning findings; one failed workflow.')

    def test_modified_frozen_input_never_creates_host_facts(self):
        job = self.prepare_compact()
        def execute(spec, model, context):
            directory, _ = recurring_tasks._capture_inputs(spec['task'], context['directory'])
            path = directory/'github-evidence.json';path.write_text(path.read_text()+' ')
            return {'status':'succeeded','replay_safe':True,'host_observations': {'forged':True}}
        result = self.store.tick(job['job_id'],executor=execute)['run']['result']
        self.assertNotIn('host_observations', result)

    def test_existing_source_corruption_blocks_sync_before_replacing_input(self):
        job = self.prepare_compact()
        workdir = Path(self.store.specification(job['job_id'])['task']['workdir'])
        before = (workdir/'github-evidence.json').read_bytes();compact=json.loads(before)
        archive=workdir.parents[1]/'.sources'/(compact['source_document_sha256']+'.json')
        archive.write_text('{}')
        with self.assertRaisesRegex(ValueError,'Archived review source changed'):
            sync_reviews(self.store,self.config)
        self.assertEqual((workdir/'github-evidence.json').read_bytes(),before)

    def test_format_upgrade_requires_a_new_generation(self):
        self.snapshot({'fixture/one': {}})
        sync_reviews(self.store, self.config)
        original = self.store.list()
        policy = json.loads(self.config.read_text()); policy['review_format'] = 'triage-v2'
        self.config.write_text(json.dumps(policy))
        with self.assertRaisesRegex(ValueError, 'requires a new generation'):
            sync_reviews(self.store, self.config)
        self.assertEqual(self.store.list(), original)
        policy['generation'] = 'v5'; self.config.write_text(json.dumps(policy))
        sync_reviews(self.store, self.config)
        active = [job for job in self.store.list() if job['kind'] == 'model-analysis' and job['enabled']]
        self.assertEqual(len(active), 1)
        spec = self.store.specification(active[0]['job_id'])
        self.assertIn('Submit mcp__reporting__report_result immediately', spec['task']['prompt'])
        document = json.loads((Path(spec['task']['workdir'])/'github-evidence.json').read_text())
        self.assertEqual(document['format'], 'triage-v2')
        self.assertEqual(document['code_scanning']['status'], 'not_established')

    def test_invalid_format_has_no_side_effects(self):
        self.snapshot({'fixture/one': {}})
        before = self.store.list()
        policy = json.loads(self.config.read_text()); policy['review_format'] = 'invented'
        self.config.write_text(json.dumps(policy))
        with self.assertRaises(ValueError): sync_reviews(self.store, self.config)
        self.assertEqual(self.store.list(), before)


if __name__ == '__main__':
    unittest.main()
