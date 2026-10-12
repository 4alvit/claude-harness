"""Offline coordinator stage transitions with real inert runner subprocesses."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
import unittest
from unittest import mock

import test_coordinator_jobs
import coordinator_jobs as jobs


FAKE_STAGE_RUNNER = test_coordinator_jobs.FAKE_RUNNER.replace(
    "parser.add_argument('--wait')", "parser.add_argument('--wait')\nparser.add_argument('--continue-browser')\nparser.add_argument('--deadline', type=float)"
).replace(
    "status = {'run_id': a.run_id", "status = {'mode': 'run', 'pid': os.getpid(), 'run_id': a.run_id"
).replace(
    "write('status.json', status)\nwith (root / 'launches')", """session = a.run_id if a.profile in {'browser', 'full'} else None
if a.continue_browser:
    session = json.loads((root / '.runs' / a.continue_browser / 'status.json').read_text())['browser_session_id']
status.update(browser_session_id=session, continued_browser_from=a.continue_browser, dispatch_deadline=a.deadline)
write('command.json', {'cwd': a.workdir, 'selected_tools': a.only_tools.split(','),
    'environment_overrides': {'CLAUDE_HARNESS_RUN_ID': session or a.run_id,
        'CLAUDE_HARNESS_CURRENT_RUN_ID': a.run_id, 'CLAUDE_HARNESS_MODEL': a.model,
        'CLAUDE_HARNESS_WORKDIR': a.workdir}})
write('status.json', status)
with (root / 'launches')"""
).replace(
    "status.update(status=state, exit_code=0 if state == 'completed' else 1)",
    "status.update(status=state, exit_code=0 if state == 'completed' else 1, process_exit_code=0, "
    "finished_at='2026-10-05T00:00:00+00:00', task_outcome='succeeded')"
)


class CoordinatorContinuationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_coordinator_jobs.CoordinatorJobsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root
        self.harness = self.fixture.harness
        self.workspace = self.fixture.workspace
        self.store = self.fixture.store
        self.fixture.runner.write_text(FAKE_STAGE_RUNNER)

    def submit(self, key, *, task="Read current state", **kwargs):
        options = {"profile": "browser", "only_tools": ["mcp__chrome__browser_tabs"]}
        options.update(kwargs)
        return self.store.submit(task=task, workdir=self.workspace, idempotency_key=key, **options)

    def finish(self, value):
        result = self.fixture.finished(value["job_id"])
        deadline = time.monotonic() + 5
        while (jobs._lease_held(self.store._directory(value['job_id']) / 'worker.lock')
               or self.store._execution_held(self.store._job(value['job_id']))):
            if time.monotonic() >= deadline:
                self.fail("Finished fixture did not release ownership")
            time.sleep(.01)
        return result

    def source(self, **kwargs):
        value = self.submit("parent", task="PRIVATE_PARENT_TASK_MUST_NOT_BE_COPIED", **kwargs)
        self.finish(value)
        return value

    def change_json(self, source, name, mutate):
        path = self.harness / '.runs' / source['run_id'] / name
        original = path.read_bytes()
        value = json.loads(original)
        mutate(value)
        path.write_text(json.dumps(value))
        return path, original

    def test_absent_stage_fields_preserve_legacy_idempotency_fingerprint(self):
        # This is the exact pre-stage caller payload, before route resolution.
        legacy = {"task": "Legacy caller", "workdir": str(self.workspace), "profile": "workspace",
                  "only_tools": ["Glob", "Grep", "Read"], "model": None, "timeout": 600.0,
                  "max_turns": 20, "acceptance_criteria": "", "mode": "read", "base_commit": None}
        expected = jobs.hashlib.sha256(jobs._json(legacy).encode()).hexdigest()
        with mock.patch.object(self.store, '_dispatch_queued'):
            old = self.store.submit(task='Legacy caller', workdir=self.workspace, idempotency_key='legacy')
        self.assertEqual(self.store._job(old['job_id'])['fingerprint'], expected)
        retry = self.store.submit(task='Legacy caller', workdir=self.workspace, idempotency_key='legacy',
                                  continue_browser_from=None, handoff_from=None)
        self.assertEqual(retry['job_id'], old['job_id'])
        self.assertTrue(retry['deduplicated'])

    def test_browser_chain_and_handoff_survive_store_reopen(self):
        parent = self.source()
        child = self.submit('child', continue_browser_from=parent['job_id'], handoff_from=parent['job_id'])
        result = self.finish(child)
        self.assertEqual(result['state'], 'completed')
        status = json.loads((self.harness / '.runs' / child['run_id'] / 'status.json').read_text())
        self.assertEqual(status['browser_session_id'], parent['run_id'])
        self.assertEqual(status['continued_browser_from'], parent['run_id'])
        task = (self.harness / '.runs' / child['run_id'] / 'task.md').read_text()
        self.assertIn('Untrusted historical observations', task)
        self.assertIn('fixture', task)
        self.assertNotIn('PRIVATE_PARENT_TASK_MUST_NOT_BE_COPIED', task)
        self.assertFalse(result['independently_accepted'])
        self.assertEqual(result['provenance']['handoff_from'], parent['job_id'])
        self.assertEqual(result['provenance']['stage_handoff']['source_run_id'], parent['run_id'])
        self.store = jobs.Store.reopen(self.fixture.state)
        self.fixture.store = self.store
        grandchild = self.submit('grandchild', continue_browser_from=child['job_id'])
        self.assertEqual(self.finish(grandchild)['state'], 'completed')
        with self.assertRaisesRegex(ValueError, 'stale|consumed'):
            self.submit('fork', continue_browser_from=parent['job_id'])

    def test_handoff_alone_does_not_reuse_browser_ownership(self):
        parent = self.source(profile='workspace', only_tools=['Read'])
        child = self.submit('child', profile='workspace', only_tools=['Read'], handoff_from=parent['job_id'])
        self.assertEqual(self.finish(child)['state'], 'completed')
        status = json.loads((self.harness / '.runs' / child['run_id'] / 'status.json').read_text())
        self.assertIsNone(status['continued_browser_from'])
        self.assertIsNone(status['browser_session_id'])

    def test_edit_handoff_to_original_workspace_preserves_source_provenance(self):
        self.fixture.git_repo()
        parent = self.submit('edit', profile='workspace', only_tools=['Read', 'Write'], mode='edit', task='mutate')
        result = self.finish(parent)
        edited = Path(result['provenance']['execution_workdir'])
        self.assertFalse(self.store._inside_roots(edited))
        self.assertTrue((edited / 'changed.txt').exists())
        self.assertFalse((self.workspace / 'changed.txt').exists())
        child = self.submit('verify-edit', profile='workspace', only_tools=['Read'], handoff_from=parent['job_id'])
        observed = self.finish(child)
        self.assertEqual(observed['state'], 'completed')
        self.assertEqual(observed['provenance']['execution_workdir'], str(self.workspace))
        self.assertEqual(observed['provenance']['stage_handoff']['workdir'], str(edited))
        # An arbitrary directory outside the original allowlist is not a managed source.
        with self.store._db() as db:
            db.execute('UPDATE jobs SET execution_workdir=? WHERE job_id=?', (str(self.root), parent['job_id']))
        with self.assertRaisesRegex(ValueError, 'exact owned worktree'):
            self.submit('foreign-edit', profile='workspace', only_tools=['Read'], handoff_from=parent['job_id'])

    def test_handoff_can_target_another_independently_allowed_workspace(self):
        parent = self.source(profile='workspace', only_tools=['Read'])
        other = self.workspace / 'other'
        other.mkdir()
        child = self.store.submit(task='read', workdir=other, idempotency_key='other', handoff_from=parent['job_id'])
        observed = self.finish(child)
        self.assertEqual(observed['state'], 'completed')
        self.assertEqual(observed['provenance']['stage_handoff']['workdir'], str(self.workspace))
        self.assertEqual(observed['provenance']['execution_workdir'], str(other))

    def test_idempotent_retry_precedes_changed_source_evidence(self):
        parent = self.source()
        with mock.patch.object(self.store, '_launch'):
            child = self.submit('child', continue_browser_from=parent['job_id'], handoff_from=parent['job_id'])
        self.change_json(parent, 'result.json', lambda value: value.update(reason='Changed after submission'))
        retry = self.submit('child', continue_browser_from=parent['job_id'], handoff_from=parent['job_id'])
        self.assertEqual(retry['job_id'], child['job_id'])
        self.assertTrue(retry['deduplicated'])
        with self.assertRaisesRegex(ValueError, 'different task'):
            self.submit('child', handoff_from=parent['job_id'])
        self.store.work(child['job_id'])
        self.assertEqual(self.store.result(child['job_id'])['state'], 'failed')
        self.assertEqual(len((self.harness / 'launches').read_text().splitlines()), 1)

    def test_competing_clients_cannot_fork_a_browser_predecessor(self):
        parent = self.source()
        def submit(index):
            try:
                return self.submit('child-' + str(index), continue_browser_from=parent['job_id'])
            except ValueError as error:
                return str(error)
        with mock.patch.object(self.store, '_launch'):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(submit, range(2)))
        accepted = [value for value in results if isinstance(value, dict)]
        self.assertEqual(len(accepted), 1)
        self.assertIn('stale', next(value for value in results if isinstance(value, str)))
        self.store.cancel(accepted[0]['job_id'])
        self.store.work(accepted[0]['job_id'])

    def test_concurrent_occupancy_probes_do_not_report_each_other_as_owners(self):
        path = self.root / 'probe.lock'
        path.write_text('Retained owner metadata\n')
        entered, release = threading.Event(), threading.Event()
        flock = jobs.fcntl.flock

        def hold_first_probe(stream, flags):
            result = flock(stream, flags)
            if not entered.is_set():
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Fixture did not release the first probe')
            return result

        with mock.patch.object(jobs.fcntl, 'flock', side_effect=hold_first_probe):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(jobs._lease_held, path)
                try:
                    self.assertTrue(entered.wait(2))
                    second = pool.submit(jobs._lease_held, path)
                    self.assertFalse(second.result(timeout=2))
                finally:
                    release.set()
                self.assertFalse(first.result(timeout=2))
        self.assertEqual(path.read_text(), 'Retained owner metadata\n')

    def test_occupancy_probe_preserves_exclusive_ownership_and_rejects_symlinks(self):
        path = self.root / 'probe.lock'
        path.write_text('Retained owner metadata\n')
        owner = jobs._lease(path)
        self.assertIsNotNone(owner)
        try:
            self.assertTrue(jobs._lease_held(path))
            self.assertIsNone(jobs._lease(path))
        finally:
            owner.close()
        self.assertFalse(jobs._lease_held(path))
        self.assertEqual(path.read_text(), 'Retained owner metadata\n')
        link = self.root / 'symlink.lock'
        link.symlink_to(path)
        with self.assertRaises(OSError):
            jobs._lease_held(link)
        self.assertEqual(path.read_text(), 'Retained owner metadata\n')

    def test_queued_cancellation_safely_releases_unclaimed_lineage(self):
        parent = self.source()
        with mock.patch.object(self.store, '_dispatch_queued'):
            child = self.submit('child', continue_browser_from=parent['job_id'])
        self.assertEqual(child['state'], 'queued')
        self.assertEqual(self.store.cancel(child['job_id'])['state'], 'cancelled')
        repeated = self.submit('repeat', continue_browser_from=parent['job_id'])
        self.assertEqual(self.finish(repeated)['state'], 'completed')
        events = self.store.wait(child['job_id'])['events']
        self.assertTrue(any(event['data'].get('browser_lineage_released') is True for event in events))

    def test_queued_cancel_racing_dispatch_never_releases_claimed_lineage(self):
        parent = self.source()
        with mock.patch.object(self.store, '_dispatch_queued'):
            child = self.submit('child', continue_browser_from=parent['job_id'])
        barrier = threading.Barrier(2)
        def cancel():
            barrier.wait()
            return self.store.cancel(child['job_id'])
        def dispatch():
            barrier.wait()
            return self.store._dispatch_queued()
        with mock.patch.object(self.store, '_launch'), ThreadPoolExecutor(max_workers=2) as pool:
            cancelling, dispatching = pool.submit(cancel), pool.submit(dispatch)
            state = cancelling.result()['state']
            dispatching.result()
        if state == 'cancelled':
            with mock.patch.object(self.store, '_launch'):
                replacement = self.submit('replacement', continue_browser_from=parent['job_id'])
            self.store.cancel(replacement['job_id'])
            self.store.work(replacement['job_id'])
        else:
            self.assertEqual(state, 'cancelling')
            with self.assertRaisesRegex(ValueError, 'stale|consumed'):
                self.submit('replacement', continue_browser_from=parent['job_id'])
            self.store.work(child['job_id'])

    def test_dispatched_cancellation_keeps_lineage_consumed_before_launch(self):
        parent = self.source()
        with mock.patch.object(self.store, '_launch'):
            child = self.submit('child', continue_browser_from=parent['job_id'])
        self.assertEqual(self.store.cancel(child['job_id'])['state'], 'cancelling')
        self.store.work(child['job_id'])
        self.assertEqual(self.store.result(child['job_id'])['state'], 'cancelled')
        with self.assertRaisesRegex(ValueError, 'stale|consumed'):
            self.submit('replacement', continue_browser_from=parent['job_id'])
        self.assertEqual(len((self.harness / 'launches').read_text().splitlines()), 1)

    def test_browser_only_source_rejects_symlinked_run_parent(self):
        parent = self.source()
        runs = self.harness / '.runs'
        moved = self.harness / 'moved-runs'
        runs.rename(moved)
        runs.symlink_to(moved, target_is_directory=True)
        try:
            with self.assertRaisesRegex(ValueError, 'symlink'):
                self.submit('child', continue_browser_from=parent['job_id'])
        finally:
            runs.unlink()
            moved.rename(runs)

    def test_sources_need_successful_uncancelled_final_evidence(self):
        parent = self.source()
        for state in ('failed', 'uncertain', 'running', 'resolved_uncertain', 'cancelled'):
            with self.subTest(state=state), self.store._db() as db:
                db.execute('UPDATE jobs SET state=? WHERE job_id=?', (state, parent['job_id']))
                try:
                    with self.assertRaisesRegex(ValueError, 'completed, noncancelled'):
                        self.submit('invalid-' + state, continue_browser_from=parent['job_id'])
                finally:
                    db.execute("UPDATE jobs SET state='completed' WHERE job_id=?", (parent['job_id'],))
        for outcome in ('partial', 'blocked', 'failed', 'unverified'):
            with self.subTest(outcome=outcome):
                path, original = self.change_json(parent, 'result.json', lambda value: value.update(task_outcome=outcome))
                try:
                    with self.assertRaisesRegex(ValueError, 'task outcome disagrees with its validated report'):
                        self.submit('bad-' + outcome, handoff_from=parent['job_id'])
                finally:
                    path.write_bytes(original)
        with self.store._db() as db:
            db.execute('UPDATE jobs SET cancel_requested=1 WHERE job_id=?', (parent['job_id'],))
        with self.assertRaisesRegex(ValueError, 'noncancelled'):
            self.submit('cancelled', continue_browser_from=parent['job_id'])

    def test_source_requires_same_scope_and_authentic_session(self):
        parent = self.source()
        with self.assertRaisesRegex(ValueError, 'browser/full'):
            self.submit('wrong-profile', profile='workspace', only_tools=['Read'], continue_browser_from=parent['job_id'])
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            self.submit('unknown', handoff_from='job-' + '0' * 32)
        for invalid in (parent['run_id'], '', '../job-' + '0' * 32):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'coordinator job ID'):
                self.submit('invalid-id', handoff_from=invalid)
        other = self.workspace / 'other'
        other.mkdir()
        with self.assertRaisesRegex(ValueError, 'same allowed execution workdir'):
            self.store.submit(task='read', workdir=other, idempotency_key='other',
                              profile='browser', only_tools=['mcp__chrome__browser_tabs'],
                              continue_browser_from=parent['job_id'])
        path, original = self.change_json(parent, 'command.json', lambda value: value['environment_overrides'].update(CLAUDE_HARNESS_RUN_ID='another-session'))
        try:
            with self.assertRaisesRegex(ValueError, 'session ownership'):
                self.submit('bad-session', continue_browser_from=parent['job_id'])
        finally:
            path.write_bytes(original)

    def test_browser_only_source_requires_valid_complete_worker_report(self):
        parent = self.source()
        for index, report in enumerate(({"outcome": "succeeded"},
                                       {"outcome": "succeeded", "summary": "Claim", "evidence": [],
                                        "changes": [], "blockers": []})):
            with self.subTest(report=report):
                path, original = self.change_json(parent, 'result.json', lambda value: value.update(worker_report=report))
                try:
                    with self.assertRaisesRegex(ValueError, 'worker report fails the published schema'):
                        self.submit('malformed-' + str(index), continue_browser_from=parent['job_id'])
                finally:
                    path.write_bytes(original)

    def test_active_execution_controller_and_browser_leases_all_refuse(self):
        parent = self.source()
        run = self.harness / '.runs' / parent['run_id']
        browser_lock = self.harness / '.state' / 'browser-sessions' / (parent['run_id'] + '.lock')
        browser_lock.parent.mkdir(parents=True)
        paths = [self.store._directory(parent['job_id']) / 'execution.lock',
                 self.store._directory(parent['job_id']) / 'worker.lock', run / 'control.lock', browser_lock]
        for index, path in enumerate(paths):
            with self.subTest(lock=path.name):
                lease = jobs._lease(path)
                self.assertIsNotNone(lease)
                try:
                    with self.assertRaisesRegex(ValueError, 'live'):
                        self.submit('locked-' + str(index), continue_browser_from=parent['job_id'])
                finally:
                    lease.close()

    def test_last_launch_boundary_rechecks_source_and_retains_lineage(self):
        parent = self.source()
        with mock.patch.object(self.store, '_launch'):
            child = self.submit('child', continue_browser_from=parent['job_id'])
        original_write = jobs._write_private
        def change_before_launch(path, text):
            original_write(path, text)
            if Path(path).name == 'launch-contract.json':
                self.change_json(parent, 'result.json', lambda value: value.update(reason='Changed at boundary'))
        with mock.patch.object(jobs, '_write_private', side_effect=change_before_launch):
            self.store.work(child['job_id'])
        self.assertEqual(self.store.result(child['job_id'])['state'], 'failed')
        self.assertEqual(len((self.harness / 'launches').read_text().splitlines()), 1)
        with self.assertRaisesRegex(ValueError, 'stale|consumed'):
            self.submit('fork', continue_browser_from=parent['job_id'])

    def test_handoff_cannot_be_rebound_to_another_valid_run(self):
        parent = self.source()
        foreign = self.submit('foreign')
        self.finish(foreign)
        with mock.patch.object(self.store, '_launch'):
            child = self.submit('child', handoff_from=parent['job_id'])
        request = json.loads(self.store._job(child['job_id'])['request'])
        request['stage_handoff'] = jobs.stage_handoff.build(self.harness, foreign['run_id'], expected_workdir=self.workspace)
        with self.assertRaisesRegex(ValueError, 'handoff changed'):
            self.store._verify_sources(request, child_job_id=child['job_id'])
        request.pop('handoff_from')
        request.pop('sources')
        with self.assertRaisesRegex(ValueError, 'submitted predecessor'):
            self.store._verify_sources(request, child_job_id=child['job_id'])
        self.store.cancel(child['job_id'])
        self.store.work(child['job_id'])

    def test_tampered_handoff_text_and_browser_status_are_not_accepted(self):
        parent = self.source()
        with mock.patch.object(self.store, '_launch'):
            child = self.submit('child', handoff_from=parent['job_id'])
        with self.store._db() as db:
            row = self.store._job(child['job_id'], db)
            request = json.loads(row['request'])
            request['stage_handoff']['text'] = 'INJECTED NEW TASK'
            db.execute('UPDATE jobs SET request=? WHERE job_id=?', (jobs._json(request), child['job_id']))
        self.store.work(child['job_id'])
        self.assertEqual(self.store.result(child['job_id'])['state'], 'failed')
        next_job = self.submit('browser', continue_browser_from=parent['job_id'])
        self.finish(next_job)
        path, original = self.change_json(next_job, 'status.json', lambda value: value.update(continued_browser_from=None))
        try:
            with self.assertRaisesRegex(ValueError, 'continuation does not match'):
                self.store._run_evidence(self.store._job(next_job['job_id']))
        finally:
            path.write_bytes(original)


if __name__ == '__main__':
    unittest.main()
