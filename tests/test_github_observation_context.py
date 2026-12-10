"""Observation dates aid triage without re-announcing unchanged CI failures."""
from copy import deepcopy
from datetime import datetime
import unittest

from test_github_maintenance import FakeClient, REPO
from github_maintenance import observe_repository, diff_snapshots
from recurring_analysis import notification_facts


class ObservationContextTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.client.issues = [{'number': 7, 'state': 'open', 'title': 'Investigate',
                               'html_url': 'https://github.com/owner/repo/issues/7',
                               'updated_at': '2026-10-26T12:00:00Z'}]
        self.client.runs = [{'id': 9, 'workflow_id': 8, 'event': 'push', 'name': 'CI',
                             'head_branch': 'main', 'head_sha': 'a' * 40,
                             'status': 'completed', 'conclusion': 'failure', 'run_attempt': 1,
                             'html_url': 'https://github.com/owner/repo/actions/runs/9',
                             'created_at': '2026-10-26T11:00:00Z',
                             'updated_at': '2026-10-26T11:05:00Z',
                             'run_started_at': '2026-10-26T11:00:01Z'}]

    def observe(self, old=None):
        return observe_repository(self.client, REPO, self.client.repo, old)

    def test_dates_and_identifiers_survive_collection(self):
        data = self.observe()
        self.assertIsNotNone(datetime.fromisoformat(data['observed_at']).tzinfo)
        self.assertEqual(data['issues']['7']['number'], 7)
        self.assertEqual(data['issues']['7']['updated_at'], self.client.issues[0]['updated_at'])
        self.assertEqual(data['latest_runs']['8:main'], self.client.runs[0])

    def test_confirmed_closed_issue_keeps_number(self):
        old = self.observe()
        self.client.issues = []
        data = self.observe(old)
        self.assertEqual(data['issues']['7']['state'], 'closed')
        self.assertEqual(data['issues']['7']['number'], 7)
        self.assertIsNone(data['issues']['7']['updated_at'])

    def test_context_upgrade_does_not_repeat_historical_failure(self):
        current = self.observe()
        previous = deepcopy(current)
        previous.pop('observed_at')
        for field in ('workflow_id', 'event', 'created_at', 'updated_at', 'run_started_at'):
            previous['latest_runs']['8:main'].pop(field)
        previous['issues']['7'].pop('number')
        previous['issues']['7'].pop('updated_at')
        self.assertEqual(diff_snapshots({'repositories': {REPO: previous}},
                                        {'repositories': {REPO: current}}), [])
        def facts(data):
            return notification_facts({'evidence': data, 'observation_quality': {
                'metadata_current': True, 'code_scanning_requested': False},
                'observation_errors': [], 'maintenance_actions': []}, [])
        self.assertEqual(facts(previous), facts(current))
        changed = deepcopy(current)
        changed['latest_runs']['8:main']['run_attempt'] = 2
        self.assertEqual(len(diff_snapshots({'repositories': {REPO: current}},
                                            {'repositories': {REPO: changed}})), 1)
        self.assertNotEqual(facts(changed), facts(current))


if __name__ == '__main__':
    unittest.main()
