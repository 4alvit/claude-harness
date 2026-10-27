"""Exercise actual workflow policy with GitHub's running/single-pending model.

Only the scalar/interpolation/equality syntax used here is supported. Reject
other syntax instead of guessing its meaning; actionlint checks the full YAML.
This models admission decisions, not GitHub timing or runner availability.
"""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def concurrency_fields(workflow):
    lines = workflow.splitlines()
    starts = [index for index, line in enumerate(lines) if line == 'concurrency:']
    if len(starts) != 1:
        raise ValueError('Expected one top-level concurrency mapping')
    fields = {}
    for line in lines[starts[0] + 1:]:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if not line.startswith((' ', '\t')):
            break
        match = re.fullmatch(r'  ([a-z-]+): (.+)', line)
        if match is None or match[1] in fields:
            raise ValueError('Unsupported or duplicate concurrency scalar')
        fields[match[1]] = match[2]
    if set(fields) != {'group', 'cancel-in-progress'}:
        raise ValueError('Unexpected concurrency fields; review the queue model')
    return fields


def expression(value, context):
    field = re.fullmatch(r'github\.([a-z_]+)', value.strip())
    equality = re.fullmatch(r"github\.([a-z_]+)\s*==\s*'([^']*)'", value.strip())
    name = (field or equality)[1] if field or equality else None
    if name not in context:
        raise ValueError('Unsupported expression or unavailable context')
    if equality:
        # GitHub compares strings case-insensitively.
        return str(context[name]).casefold() == equality[2].casefold()
    return context[name]


def policy(fields, context):
    group = re.sub(r'\$\{\{(.*?)\}\}', lambda match: str(expression(match[1], context)), fields['group'])
    if not group or any(marker in group for marker in ('${{', '}}')):
        raise ValueError('Invalid group interpolation')
    cancel = fields['cancel-in-progress']
    if cancel in {'true', 'false'}:
        cancel = cancel == 'true'
    else:
        match = re.fullmatch(r'\$\{\{(.*?)\}\}', cancel)
        if match is None:
            raise ValueError('Unsupported cancellation scalar')
        cancel = expression(match[1], context)
    if type(cancel) is not bool:
        raise ValueError('Cancellation must evaluate to a boolean')
    return group.casefold(), cancel


class QueueModel:
    """One running and one pending run per group; no asynchronous timing claim."""
    def __init__(self, fields):
        self.fields = fields
        self.groups = {}
        self.cancelled = []

    def admit(self, identifier, context):
        group, cancel_running = policy(self.fields, context)
        slot = self.groups.setdefault(group, {'running': None, 'pending': None})
        if slot['running'] is None:
            slot['running'] = identifier
        else:
            # Even cancel-in-progress:false replaces a previous pending run.
            if slot['pending'] is not None:
                self.cancelled.append(slot['pending'])
            slot['pending'] = None
            if cancel_running:
                self.cancelled.append(slot['running'])
                slot['running'] = identifier
            else:
                slot['pending'] = identifier
        return slot.copy()


def context(event, identifier, *, ref='refs/heads/main', workflow='Offline tests', attempt=1):
    return {'workflow': workflow, 'event_name': event, 'ref': ref, 'run_id': identifier,
            'run_attempt': attempt, 'sha': str(identifier).rjust(40, '0')}


class CIConcurrencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fields = concurrency_fields((ROOT / '.github/workflows/tests.yml').read_text())

    def test_schedule_preserves_active_and_pending_push_or_manual_qualification(self):
        for event in ('push', 'workflow_dispatch'):
            with self.subTest(event=event):
                queue = QueueModel(self.fields)
                first, second = context(event, 1), context(event, 2)
                queue.admit('active', first)
                queue.admit('pending', second)
                before = queue.groups[policy(self.fields, first)[0]].copy()
                queue.admit('scheduled', context('schedule', 3))
                self.assertEqual(queue.groups[policy(self.fields, first)[0]], before)
                self.assertEqual(before, {'running': 'active', 'pending': 'pending'})
                self.assertEqual(queue.cancelled, [])

    def test_only_pull_requests_preempt_running_work(self):
        for event in ('pull_request', 'push', 'workflow_dispatch', 'schedule'):
            with self.subTest(event=event):
                self.assertIs(policy(self.fields, context(event, 1))[1], event == 'pull_request')

    def test_new_pr_revision_supersedes_the_same_pr(self):
        queue = QueueModel(self.fields)
        queue.admit('old-head', context('pull_request', 1, ref='refs/pull/17/merge'))
        latest = queue.admit('new-head', context('pull_request', 2, ref='refs/pull/17/merge'))
        self.assertEqual(queue.cancelled, ['old-head'])
        self.assertEqual(latest, {'running': 'new-head', 'pending': None})

    def test_different_pr_refs_do_not_cancel_each_other(self):
        queue = QueueModel(self.fields)
        queue.admit('first-pr', context('pull_request', 1, ref='refs/pull/17/merge'))
        queue.admit('second-pr', context('pull_request', 2, ref='refs/pull/18/merge'))
        self.assertEqual(queue.cancelled, [])
        self.assertEqual(len(queue.groups), 2)

    def test_event_workflow_and_ref_namespaces_remain_separate(self):
        rows = [context(event, index) for index, event in enumerate(('push', 'workflow_dispatch', 'schedule'), 1)]
        rows += [context('push', 4, ref='refs/heads/release'), context('push', 5, workflow='Other CI')]
        self.assertEqual(len({policy(self.fields, row)[0] for row in rows}), len(rows))

    def test_same_event_preserves_running_work_but_replaces_older_pending_work(self):
        for event in ('push', 'workflow_dispatch', 'schedule'):
            with self.subTest(event=event):
                queue = QueueModel(self.fields)
                queue.admit('active', context(event, 1))
                queue.admit('older-pending', context(event, 2))
                latest = queue.admit('latest-pending', context(event, 3))
                self.assertEqual(queue.cancelled, ['older-pending'])
                self.assertEqual(latest, {'running': 'active', 'pending': 'latest-pending'})

    def test_rerun_attempt_does_not_change_event_group_or_preemption(self):
        for event in ('pull_request', 'push', 'workflow_dispatch', 'schedule'):
            with self.subTest(event=event):
                self.assertEqual(policy(self.fields, context(event, 9, attempt=1)),
                                 policy(self.fields, context(event, 9, attempt=2)))

    def test_shared_group_false_still_loses_pending_qualification(self):
        # Negative control: disabling preemption without isolating events is
        # insufficient, because GitHub's default pending slot is still shared.
        fields = concurrency_fields('concurrency:\n'
            '  group: tests-${{ github.workflow }}-${{ github.ref }}\n'
            '  cancel-in-progress: false\n')
        queue = QueueModel(fields)
        queue.admit('push-active', context('push', 1))
        queue.admit('manual-pending', context('workflow_dispatch', 2))
        latest = queue.admit('scheduled', context('schedule', 3))
        self.assertEqual(queue.cancelled, ['manual-pending'])
        self.assertEqual(latest, {'running': 'push-active', 'pending': 'scheduled'})

    def test_unsupported_expressions_and_queue_settings_require_review(self):
        with self.assertRaises(ValueError):
            policy({**self.fields, 'cancel-in-progress': '${{ contains(github.ref, "main") }}'}, context('push', 1))
        with self.assertRaises(ValueError):
            policy({**self.fields, 'group': '${{ github.unknown }}'}, context('push', 1))
        with self.assertRaises(ValueError):
            concurrency_fields('concurrency:\n  group: fixed\n  cancel-in-progress: false\n  queue: max\n')


if __name__ == '__main__':
    unittest.main()
