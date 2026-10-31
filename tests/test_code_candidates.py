"""Real local Git fixtures for immutable edit/review/fix transport."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
import time
import unittest
from unittest import mock

import test_coordinator_jobs
import test_runner
from test_coordinator_continuation import FAKE_STAGE_RUNNER
import coordinator_jobs as jobs
import code_candidates as candidates


class CodeCandidateTests(unittest.TestCase):
    # Real Git snapshot, materialization and verification subprocesses can exceed
    # the lightweight runner fixture's 8s wait on a busy host. This bounds only
    # test collection; execution budgets and deadline assertions remain intact.
    COMPLETION_WAIT_SECONDS = 60

    def setUp(self):
        self.fixture = test_coordinator_jobs.CoordinatorJobsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fixture.runner.write_text(FAKE_STAGE_RUNNER)
        self.fixture.git_repo()
        self.store = self.fixture.store
        self.workspace = self.fixture.workspace
        self.counter = 0

    def submit(self, **kwargs):
        self.counter += 1
        return self.store.submit(task=kwargs.pop('task', 'Read files'), workdir=kwargs.pop('workdir', self.workspace),
                                 idempotency_key=str(self.counter), **kwargs)

    def finish(self, value):
        result = self.fixture.finished(value['job_id'], timeout=self.COMPLETION_WAIT_SECONDS)
        deadline = time.monotonic() + 5
        while jobs._lease_held(self.store._directory(value['job_id']) / 'worker.lock'):
            if time.monotonic() >= deadline:
                self.fail('Worker did not release completion lease')
            time.sleep(.01)
        return result

    def edit(self, **kwargs):
        value = self.submit(mode='edit', task=kwargs.pop('task', 'mutate'), **kwargs)
        result = self.finish(value)
        self.assertEqual(result['state'], 'completed', result)
        return value, Path(result['provenance']['execution_workdir'])

    def git(self, *args, directory=None):
        return candidates.git(directory or self.workspace, *args).decode().strip()

    def commit(self):
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')

    def test_edit_read_edit_preserves_changes_and_original_index(self):
        parent, root = self.edit()
        (root / 'original.txt').unlink()
        (root / 'new.txt').write_text('content at first version')
        self.git('add', 'new.txt', directory=root)
        source_index = candidates.git(root, 'ls-files', '--stage', '-z')
        candidate = self.store.capture_candidate(parent['job_id'])
        self.assertEqual(candidate['changed_files'], 3)
        self.assertEqual(source_index, candidates.git(root, 'ls-files', '--stage', '-z'))
        self.assertFalse(candidate['independently_accepted'])
        self.assertEqual(candidate, self.store.capture_candidate(parent['job_id']))
        self.store = jobs.Store.reopen(self.fixture.state)
        self.fixture.store = self.store
        self.assertEqual(candidate, self.store.candidate(candidate['candidate_id']))
        read = self.submit(candidate_id=candidate['candidate_id'])
        reviewed = self.finish(read)
        review_root = Path(reviewed['provenance']['execution_workdir'])
        self.assertNotEqual(review_root, root)
        self.assertFalse((review_root / 'original.txt').exists())
        self.assertEqual((review_root / 'new.txt').read_text(), 'content at first version')
        child, child_root = self.edit(candidate_id=candidate['candidate_id'], handoff_from=read['job_id'])
        self.assertEqual((child_root / 'new.txt').read_text(), 'content at first version')
        (child_root / 'new.txt').write_text('content at fixed version')
        second = self.store.capture_candidate(child['job_id'])
        self.assertEqual(second['base_commit'], candidate['commit'])
        self.assertNotEqual(second['candidate_id'], candidate['candidate_id'])
        self.assertEqual(self.store.candidate(candidate['candidate_id']), candidate)
        self.assertEqual((self.workspace / 'original.txt').read_text(), 'base\n')
        self.assertFalse((self.workspace / 'new.txt').exists())

    def test_snapshot_excludes_ignored_and_private_files_but_rejects_tracked_private(self):
        (self.workspace / '.gitignore').write_text('ignored.txt\n')
        self.commit()
        source, root = self.edit()
        (root / 'ignored.txt').write_text('credential')
        (root / '.env').write_text('credential')
        (root / '.runs').mkdir()
        (root / '.runs' / 'status.json').write_text('credential')
        candidate = self.store.capture_candidate(source['job_id'])
        names = [entry['path'] for entry in candidates.tree_manifest(self.workspace, candidate['tree'])]
        self.assertNotIn('ignored.txt', names)
        self.assertNotIn('.env', names)
        self.assertFalse(any(name.startswith('.runs/') for name in names))
        # A second source cannot silently include private tracked data.
        second, second_root = self.edit()
        (second_root / '.env').write_text('credential')
        self.git('add', '.env', directory=second_root)
        with self.assertRaisesRegex(ValueError, 'private'):
            self.store.capture_candidate(second['job_id'])

    def test_original_head_can_move_but_source_and_evidence_mutation_fail(self):
        source, root = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        (self.workspace / 'later.txt').write_text('later unrelated change')
        self.commit()
        self.assertEqual(self.store.candidate(candidate['candidate_id']), candidate)
        (self.workspace / 'original.txt').write_text('dirty original')
        child = self.submit(candidate_id=candidate['candidate_id'])
        result = self.finish(child)
        self.assertEqual(result['state'], 'completed')
        self.assertEqual((Path(result['provenance']['execution_workdir']) / 'original.txt').read_text(), 'base\n')
        (root / 'changed.txt').write_text('drift')
        with self.assertRaisesRegex(ValueError, 'files changed'):
            self.store.candidate(candidate['candidate_id'])
        (root / 'changed.txt').write_text('isolated change')
        evidence = self.fixture.harness / '.runs' / source['run_id'] / 'result.json'
        value = json.loads(evidence.read_text())
        value['reason'] = 'changed evidence'
        evidence.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'provenance changed'):
            self.store.candidate(candidate['candidate_id'])

    def test_capture_rejects_live_uncertain_failed_and_unverified_sources(self):
        source, _ = self.edit()
        for state in ('running', 'uncertain', 'resolved_uncertain', 'failed', 'cancelled'):
            with self.subTest(state=state), self.store._db() as db:
                db.execute('UPDATE jobs SET state=? WHERE job_id=?', (state, source['job_id']))
                with self.assertRaises(ValueError):
                    self.store.capture_candidate(source['job_id'])
                db.execute("UPDATE jobs SET state='completed' WHERE job_id=?", (source['job_id'],))
        lease = jobs._lease(self.store._directory(source['job_id']) / 'execution.lock')
        try:
            with self.assertRaisesRegex(ValueError, 'live'):
                self.store.capture_candidate(source['job_id'])
        finally:
            lease.close()
        evidence = self.fixture.harness / '.runs' / source['run_id'] / 'result.json'
        value = json.loads(evidence.read_text())
        value['task_outcome'] = 'unverified'
        evidence.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'task outcome disagrees with its validated report'):
            self.store.capture_candidate(source['job_id'])

    def test_manifest_and_retention_ref_tampering_fail(self):
        source, _ = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        with self.store._db() as db:
            row = db.execute('SELECT manifest FROM code_candidates WHERE candidate_id=?', (candidate['candidate_id'],)).fetchone()
            manifest = json.loads(row['manifest'])
            manifest['metadata']['commit'] = candidate['base_commit']
            db.execute('UPDATE code_candidates SET manifest=? WHERE candidate_id=?', (jobs._json(manifest), candidate['candidate_id']))
            with self.assertRaisesRegex(ValueError, 'manifest changed'):
                self.store.candidate(candidate['candidate_id'])
            db.execute('UPDATE code_candidates SET manifest=? WHERE candidate_id=?', (row['manifest'], candidate['candidate_id']))
        self.git('update-ref', 'refs/harness/candidates/' + candidate['candidate_id'], candidate['base_commit'])
        with self.assertRaisesRegex(ValueError, 'retention reference'):
            self.store.candidate(candidate['candidate_id'])

    def test_read_stage_drift_is_uncertain_not_successful(self):
        source, _ = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        self.fixture.runner.write_text(FAKE_STAGE_RUNNER.replace(
            "finish = time.monotonic()", "pathlib.Path(a.workdir, 'changed.txt').write_text('drift during review')\nfinish = time.monotonic()"))
        read = self.submit(candidate_id=candidate['candidate_id'])
        deadline = time.monotonic() + self.COMPLETION_WAIT_SECONDS
        while time.monotonic() < deadline:
            self.store.tick()
            result = self.store.result(read['job_id'])
            if result['state'] == 'uncertain':
                break
            time.sleep(.05)
        self.assertEqual(result['state'], 'uncertain', result)
        self.assertFalse(result['independently_accepted'])
        with self.assertRaisesRegex(ValueError, 'completed, noncancelled'):
            self.store._completed_source(read['job_id'])

    def test_scope_rejects_other_repo_and_sibling_changes(self):
        (self.workspace / 'sub').mkdir()
        (self.workspace / 'sub' / 'file.txt').write_text('in scope')
        self.commit()
        source, root = self.edit(workdir=self.workspace / 'sub')
        candidate = self.store.capture_candidate(source['job_id'])
        with self.assertRaisesRegex(ValueError, 'original allowed repository'):
            self.submit(candidate_id=candidate['candidate_id'])
        child = self.submit(candidate_id=candidate['candidate_id'], workdir=self.workspace / 'sub')
        self.assertEqual(self.finish(child)['state'], 'completed')
        other, other_root = self.edit(workdir=self.workspace / 'sub')
        (other_root.parent / 'original.txt').write_text('out of scope')
        with self.assertRaisesRegex(ValueError, 'subdirectory scope'):
            self.store.capture_candidate(other['job_id'])

    def test_symlink_hardlink_and_submodule_entries_rejected(self):
        source, root = self.edit()
        (root / 'link').symlink_to(self.workspace / 'original.txt')
        with self.assertRaises((ValueError, OSError)):
            self.store.capture_candidate(source['job_id'])
        (root / 'link').unlink()
        os.link(self.workspace / 'original.txt', root / 'linked.txt')
        with self.assertRaisesRegex(ValueError, 'hard links'):
            self.store.capture_candidate(source['job_id'])
        (root / 'linked.txt').unlink()
        self.git('update-index', '--add', '--cacheinfo', '160000,' + self.git('rev-parse', 'HEAD') + ',module', directory=root)
        (root / 'module').mkdir()
        with self.assertRaisesRegex(ValueError, 'regular files'):
            self.store.capture_candidate(source['job_id'])

    def test_snapshot_size_limits_and_capture_race(self):
        source, root = self.edit()
        with mock.patch.object(candidates, 'MAX_FILE_BYTES', 2), self.assertRaisesRegex(ValueError, 'bounded'):
            self.store.capture_candidate(source['job_id'])
        original = candidates.make_commit
        def drift(*args):
            commit = original(*args)
            (root / 'changed.txt').write_text('changed during capture')
            return commit
        with mock.patch.object(candidates, 'make_commit', side_effect=drift), self.assertRaisesRegex(ValueError, 'changed during'):
            self.store.capture_candidate(source['job_id'])

    def test_idempotency_precedes_candidate_drift_and_last_boundary_rechecks(self):
        source, root = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        with mock.patch.object(self.store, '_launch'):
            child = self.submit(candidate_id=candidate['candidate_id'])
        (root / 'changed.txt').write_text('drift')
        repeated = self.store.submit(task='Read files', workdir=self.workspace, idempotency_key=str(self.counter),
                                     candidate_id=candidate['candidate_id'])
        self.assertEqual(repeated['job_id'], child['job_id'])
        self.assertTrue(repeated['deduplicated'])
        self.store.work(child['job_id'])
        self.assertEqual(self.store.result(child['job_id'])['state'], 'failed')
        self.assertEqual(len((self.fixture.harness / 'launches').read_text().splitlines()), 1)

    def test_final_launch_boundary_rejects_materialized_checkout_drift(self):
        source, _ = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        with mock.patch.object(self.store, '_launch'):
            child = self.submit(candidate_id=candidate['candidate_id'])
        original = jobs._write_private
        def change(path, text):
            original(path, text)
            if Path(path).name == 'launch-contract.json':
                root = self.store.state_dir / 'worktrees' / child['job_id']
                (root / 'changed.txt').write_text('drift before launch')
        with mock.patch.object(jobs, '_write_private', side_effect=change):
            self.store.work(child['job_id'])
        self.assertEqual(self.store.result(child['job_id'])['state'], 'failed')
        self.assertEqual(len((self.fixture.harness / 'launches').read_text().splitlines()), 1)

    def test_nested_deletion_and_binary_executable_files_survive(self):
        (self.workspace / 'nested').mkdir()
        (self.workspace / 'nested' / 'deleted.txt').write_text('old')
        self.commit()
        source, root = self.edit()
        (root / 'nested' / 'deleted.txt').unlink()
        (root / 'nested').rmdir()
        (root / 'binary').write_bytes(b'\x00\xff\xfe')
        (root / 'binary').chmod(0o755)
        candidate = self.store.capture_candidate(source['job_id'])
        destination = self.fixture.root / 'materialized'
        candidates.materialize(candidate, destination)
        self.assertFalse((destination / 'nested').exists())
        self.assertEqual((destination / 'binary').read_bytes(), b'\x00\xff\xfe')
        self.assertTrue((destination / 'binary').stat().st_mode & 0o111)

    def test_unmerged_index_rejected_without_mutating_index(self):
        source, root = self.edit()
        blob = self.git('rev-parse', 'HEAD:original.txt')
        candidates.git(root, 'update-index', '--index-info', data=(f'0 {"0" * 40}\toriginal.txt\n'
            f'100644 {blob} 1\toriginal.txt\n100644 {blob} 2\toriginal.txt\n').encode())
        index = candidates.git(root, 'ls-files', '--stage', '-z')
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            self.store.capture_candidate(source['job_id'])
        self.assertEqual(index, candidates.git(root, 'ls-files', '--stage', '-z'))

    def test_concurrent_legacy_store_migration_is_serialized(self):
        with self.store._db() as db:
            db.execute('ALTER TABLE jobs DROP COLUMN execution_timeout')
        with ThreadPoolExecutor(max_workers=4) as pool:
            stores = list(pool.map(lambda _: jobs.Store.reopen(self.fixture.state), range(4)))
        self.assertEqual(len(stores), 4)
        with self.store._db() as db:
            columns = [row['name'] for row in db.execute('PRAGMA table_info(jobs)')]
        self.assertEqual(columns.count('execution_timeout'), 1)

    def test_expired_queued_deadline_is_not_dispatched_after_reopen(self):
        deadline = time.time() - 1
        with mock.patch.object(self.store, '_dispatch_queued'):
            value = self.submit(dispatch_deadline=deadline)
        self.store = jobs.Store.reopen(self.fixture.state)
        self.fixture.store = self.store
        self.store.tick()
        result = self.store.result(value['job_id'])
        self.assertEqual(result['state'], 'failed')
        self.assertIn('expired before dispatch', result['reason'])
        self.assertFalse((self.fixture.harness / 'launches').exists())
        repeated = self.store.submit(task='Read files', workdir=self.workspace, idempotency_key=str(self.counter),
                                     dispatch_deadline=deadline)
        self.assertEqual(repeated['job_id'], value['job_id'])
        self.assertTrue(repeated['deduplicated'])

    def test_launch_caps_runner_budget_and_keeps_original_request_immutable(self):
        deadline = time.time() + 5
        with mock.patch.object(self.store, '_launch'):
            value = self.submit(dispatch_deadline=deadline, timeout=600)
        before = self.store._job(value['job_id'])['request']
        self.store.work(value['job_id'])
        result = self.store.result(value['job_id'])
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(before, self.store._job(value['job_id'])['request'])
        self.assertLess(result['provenance']['execution_timeout'], 5)
        self.assertGreater(result['provenance']['execution_timeout'], .1)
        status = json.loads((self.fixture.harness / '.runs' / value['run_id'] / 'status.json').read_text())
        self.assertEqual(status['timeout_seconds'], result['provenance']['execution_timeout'])
        self.assertEqual(status['dispatch_deadline'], deadline)

    def test_snapshot_pinned_across_git_gc(self):
        source, _ = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        self.git('gc', '--prune=now')
        self.assertEqual(self.store.candidate(candidate['candidate_id']), candidate)

    def test_materialization_does_not_execute_repository_filters(self):
        marker = self.fixture.root / 'unsafe-filter-ran'
        (self.workspace / '.gitattributes').write_text('original.txt filter=unsafe\n')
        self.commit()
        source, _ = self.edit()
        candidate = self.store.capture_candidate(source['job_id'])
        self.git('config', 'filter.unsafe.smudge', 'touch ' + str(marker))
        destination = self.fixture.root / 'materialized'
        candidates.materialize(candidate, destination)
        self.assertFalse(marker.exists())
        self.assertEqual((destination / 'original.txt').read_text(), 'base\n')


class DeadlineRunnerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_runner.RunnerTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root

    def test_preflight_consumes_deadline_and_expired_worker_never_starts(self):
        # Advance only the copied runner's wall clock inside real preflight.
        # Interpreter scheduling cannot expire the deadline before that boundary.
        source = self.fixture.runner.read_text()
        signature = 'def proxy_preflight(port: int, selection=None) -> dict:'
        entrypoint = '\nif __name__ == "__main__":\n'
        self.assertEqual(source.count(signature), 1, 'The fixture must enter the actual preflight')
        self.assertEqual(source.count(entrypoint), 1, 'The fixture must initialize its clock before main')
        baseline = time.time()
        marker = self.root / 'preflight-entered'
        source = source.replace(signature, signature
                                + '\n    (ROOT / "preflight-entered").write_text(str(time.time()))'
                                + f'\n    time.time = lambda: {baseline + 1!r}', 1)
        source = source.replace(entrypoint, entrypoint + f'    time.time = lambda: {baseline!r}\n', 1)
        self.fixture.runner.write_text(source)
        process, result = self.fixture.run_task('timeout', '--deadline', str(baseline + .5))
        self.assertEqual(process.returncode, 2)
        self.assertEqual(float(marker.read_text()), baseline)
        self.assertEqual(result['error'], 'absolute deadline expired during runner preflight; no worker was started')
        self.assertFalse((self.root / 'received.json').exists())

    def test_runner_enforces_deadline_after_coordinator_worker_is_killed(self):
        workspace = self.root / 'workspace'
        workspace.mkdir()
        wrapper = self.root / 'deadline-runner.py'
        extras = ['--catalog-file', str(self.fixture.catalog), '--proxy-port', str(self.fixture.proxy_port),
                  '--executable', str(self.fixture.fixture), '--lock-file', str(self.fixture.lock)]
        wrapper.write_text('import os,sys\nargs=sys.argv[1:]\n'
            + 'if args[0]=="run": args += ' + repr(extras) + '\n'
            + 'os.execv(sys.executable,[sys.executable,' + repr(str(self.fixture.runner)) + ',*args])\n')
        store = jobs.Store(self.root / 'deadline-state', harness_root=self.root, allowed_roots=[workspace],
                           runner_command=[sys.executable, str(wrapper)])
        # Leave enough time for the queue and runner preflight on slower CI
        # workers; this test exercises the deadline after startup, not a
        # dispatch deadline that can expire while the fixture is being queued.
        deadline = time.time() + 15
        value = store.submit(task='timeout', workdir=workspace, idempotency_key='deadline',
                             timeout=60, dispatch_deadline=deadline)
        startup_end = time.monotonic() + 20
        try:
            received = workspace / 'received.json'
            while not received.exists() and time.monotonic() < startup_end:
                time.sleep(.02)
            if not received.exists():
                path = self.root / '.runs' / value['run_id'] / 'status.json'
                status = json.loads(path.read_text()) if path.exists() else {}
                result = store.result(value['job_id'])
                self.fail('runner did not start the fixture before its dispatch deadline: '
                          f"job={result['state']!r}/{result['reason']!r}, "
                          f"runner={status.get('status')!r}/{status.get('error')!r}")
            os.kill(store._job(value['job_id'])['worker_pid'], signal.SIGKILL)
            # No workflow advance or coordinator tick until the runner stops.
            path = self.root / '.runs' / value['run_id'] / 'status.json'
            timeout_end = time.monotonic() + 20
            while time.monotonic() < timeout_end:
                status = json.loads(path.read_text())
                if status['status'] == 'timeout':
                    break
                time.sleep(.03)
            self.assertEqual(status['status'], 'timeout')
            self.assertEqual(status['dispatch_deadline'], deadline)
            self.assertLessEqual(status['worker_timeout_seconds'], status['timeout_seconds'])
            self.assertLess(time.time(), deadline + 3)
            release_end = time.monotonic() + 10
            while store._execution_held(store._job(value['job_id'])) and time.monotonic() < release_end:
                time.sleep(.02)
            store.tick()
            self.assertEqual(store.result(value['job_id'])['state'], 'failed')
        finally:
            store.cancel(value['job_id'])
            end = time.monotonic() + 5
            while store._execution_held(store._job(value['job_id'])) and time.monotonic() < end:
                store.tick()
                time.sleep(.03)


if __name__ == '__main__':
    unittest.main()
