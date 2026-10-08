"""Offline subprocess fixtures for durable Workbench job supervision."""
import asyncio
from contextlib import closing
import errno
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import jobs


FAKE_PROVIDER = r'''
import argparse, json, os, pathlib, subprocess, sys, time
log = pathlib.Path(sys.argv[1])
args = sys.argv[2:]
if args and args[0] == '--workdir':
    p = argparse.ArgumentParser()
    p.add_argument('--workdir'); p.add_argument('--timeout'); p.add_argument('--prompt')
    parsed = p.parse_args(args)
    task = parsed.prompt
else:
    task = args[0] if args else sys.stdin.read()
try:
    request = json.loads(task)
except ValueError:
    request = {'mode': 'echo'}
mode = request.get('mode', 'echo')
with log.open('a') as f:
    f.write(json.dumps({'event': 'start', 'time': time.time(), 'cwd': os.getcwd(),
                        'pid': os.getpid(), 'task': task, 'args': args}) + '\n')
if mode == 'quota':
    print(json.dumps({'type': 'error', 'error': {'name': 'APIError', 'data': {'statusCode': 429}}}))
elif mode == 'agy_error':
    print(json.dumps({'type': 'result', 'is_error': True, 'errors': ['provider refused']}))
elif mode == 'fcc_error':
    print(json.dumps({'status': 'failed', 'task_outcome': 'blocked'}))
elif mode == 'empty':
    pass
elif mode in ('flood', 'stderr_flood', 'invalid_flood'):
    target = 2 if mode == 'stderr_flood' else 1
    chunk = b'\xff' * 8192 if mode == 'invalid_flood' else b'x' * 8192
    for _ in range(1024):
        os.write(target, chunk)
elif mode in ('child', 'orphan'):
    child = subprocess.Popen([sys.executable, '-c',
        'import pathlib,time;time.sleep(1);pathlib.Path(' + repr(request['marker']) + ').write_text("alive")'])
    print(json.dumps({'child_pid': child.pid}), flush=True)
    if mode == 'child':
        time.sleep(20)
elif mode == 'env':
    print(json.dumps({'secret': os.environ.get('WORKBENCH_TEST_SECRET'),
                       'configured': os.environ.get('WORKBENCH_EXPLICIT'),
                       'home': os.environ.get('HOME')}))
else:
    time.sleep(request.get('delay', 0))
    print(json.dumps({'task': task, 'args': args, 'cwd': os.getcwd()}))
with log.open('a') as f:
    f.write(json.dumps({'event': 'end', 'time': time.time(), 'cwd': os.getcwd(), 'pid': os.getpid()}) + '\n')
if mode == 'nonzero':
    sys.exit(7)
'''


class WorkbenchJobsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.script = self.root / 'provider.py'
        self.script.write_text(FAKE_PROVIDER)
        self.log = self.root / 'launches.jsonl'
        self.projects = {name: self.root / name for name in ('one', 'two', 'three')}
        for directory in self.projects.values():
            directory.mkdir()
        self.providers = {'free': {'argv': [sys.executable, str(self.script), str(self.log)],
                                   'name': 'Fixture', 'cost_class': 'free', 'cooldown_seconds': 0.5}}
        self.manager = self.make_manager()
        await self.manager.start()

    def make_manager(self, **kwargs):
        return jobs.JobManager(self.root / 'state', self.projects, self.providers, **kwargs)

    async def asyncTearDown(self):
        await self.manager.stop()
        self.temp.cleanup()

    async def submit(self, mode='echo', project='one', **fields):
        return await self.manager.submit(project, 'free', json.dumps(dict(mode=mode, **fields)))

    async def until(self, job, states=jobs.TERMINAL, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = self.manager.get(job['id'])
            if row['status'] in states:
                return row
            await asyncio.sleep(.01)
        self.fail(f'Job did not reach {states}: {self.manager.get(job["id"])}')

    def launches(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    async def test_completion_requires_explicit_acceptance_and_persists(self):
        submitted = await self.submit()
        result = await self.until(submitted)
        self.assertEqual(result['status'], 'completed')
        self.assertFalse(result['independently_accepted'])
        result['status'] = 'corrupted client copy'
        self.assertEqual(self.manager.get(submitted['id'])['status'], 'completed')
        accepted = self.manager.accept(submitted['id'])
        self.assertEqual(accepted['status'], 'accepted')
        self.assertTrue(accepted['independently_accepted'])
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        self.assertEqual(self.manager.get(submitted['id'])['status'], 'accepted')
        self.assertEqual(len([item for item in self.launches() if item['event'] == 'start']), 1)
        self.assertEqual(self.manager.db_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.manager.state_dir.stat().st_mode & 0o777, 0o700)

    async def test_idempotency_is_durable_and_never_repeats_actions(self):
        first, same = await asyncio.gather(*[
            self.manager.submit('one', 'free', 'same task', idempotency_key='request-1') for _ in range(2)])
        self.assertEqual(first['id'], same['id'])
        await self.until(first)
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        again = await self.manager.submit('one', 'free', 'same task', idempotency_key='request-1')
        self.assertEqual(again['id'], first['id'])
        with self.assertRaisesRegex(ValueError, 'different request'):
            await self.manager.submit('one', 'free', 'changed task', idempotency_key='request-1')
        self.assertEqual(len([item for item in self.launches() if item['event'] == 'start']), 1)

    async def test_concurrency_limit_and_one_active_job_per_project(self):
        submitted = [await self.submit(delay=.25, project=project) for project in ('one', 'one', 'two', 'three')]
        await asyncio.gather(*(self.until(job) for job in submitted))
        active = set()
        peak = 0
        for event in self.launches():
            if event['event'] == 'start':
                self.assertNotIn(event['cwd'], active)
                active.add(event['cwd'])
                peak = max(peak, len(active))
                self.assertLessEqual(len(active), 2)
            else:
                active.remove(event['cwd'])
        self.assertEqual(peak, 2)

    async def test_cancelled_submitter_keeps_committed_idempotency(self):
        write = self.manager._write
        committed = asyncio.Event()
        loop = asyncio.get_running_loop()

        def slow_write(row, cooldown=None):
            write(row, cooldown)
            loop.call_soon_threadsafe(committed.set)
            time.sleep(.1)

        with mock.patch.object(self.manager, '_write', side_effect=slow_write):
            request = asyncio.create_task(self.manager.submit('one', 'free', 'request body', idempotency_key='lost-ack'))
            await committed.wait()
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await request
        retry = await self.manager.submit('one', 'free', 'request body', idempotency_key='lost-ack')
        self.assertEqual(len(self.manager.list()), 1)
        self.assertEqual((await self.until(retry))['status'], 'completed')
        self.assertEqual(len([entry for entry in self.launches() if entry['event'] == 'start']), 1)

    async def test_cancel_queued_running_and_stop_preserves_queue(self):
        running = await self.submit(delay=20)
        queued = await self.submit()
        cancelled = await self.manager.cancel(queued['id'])
        self.assertEqual(cancelled['status'], 'cancelled')
        await self.until(running, {'running'})
        other = await self.submit()
        cancelled = await self.manager.cancel(running['id'])
        self.assertEqual(cancelled['status'], 'cancelled')
        await self.until(other)
        slow = await self.submit(delay=20)
        preserved = await self.submit()
        await self.until(slow, {'running'})
        await self.manager.stop()
        self.assertEqual(self.manager.get(slow['id'])['status'], 'cancelled')
        self.assertEqual(self.manager.get(preserved['id'])['status'], 'queued')
        await self.manager.start()
        self.assertEqual((await self.until(preserved))['status'], 'completed')

    async def test_cancel_before_coroutine_has_started(self):
        submitted = await self.submit(delay=20)
        await self.manager.cancel(submitted['id'])
        self.assertEqual(self.manager.get(submitted['id'])['status'], 'cancelled')

    async def test_cancel_group_permission_error_persists_uncertainty_and_releases_slot(self):
        await self.manager.stop()
        self.manager = self.make_manager(max_running=1)
        await self.manager.start()
        submitted = await self.submit(delay=20)
        deadline = time.monotonic() + 3
        while not self.launches() and time.monotonic() < deadline:
            await asyncio.sleep(.01)
        self.assertTrue(self.launches(), 'Fixture process did not start')
        worker = self.manager._tasks[submitted['id']]
        with (mock.patch.object(self.manager, '_terminate', side_effect=PermissionError(errno.EPERM, 'fixture denial')),
              mock.patch.object(jobs.os, 'killpg', side_effect=PermissionError(errno.EPERM, 'group still present'))):
            result = await asyncio.wait_for(self.manager.cancel(submitted['id']), timeout=4)
        self.assertEqual(result['status'], 'uncertain')
        self.assertEqual(result['error_code'], 'termination_unconfirmed')
        self.assertEqual(result['termination_error']['errno'], errno.EPERM)
        self.assertIn('EPERM', result['reason'])
        self.assertIn('descendants may remain', result['reason'])
        self.assertIsNotNone(result['exit_code'], 'Owned leader was not reaped')
        self.assertTrue(worker.done())
        self.assertIsNone(worker.exception(), 'Cleanup exception escaped silently')
        self.assertNotIn(submitted['id'], self.manager._tasks)
        self.assertNotIn(submitted['id'], self.manager._cancel_events)
        with closing(sqlite3.connect(self.manager.db_path)) as db:
            stored = json.loads(db.execute('SELECT data FROM jobs WHERE id=?', (submitted['id'],)).fetchone()[0])
        self.assertEqual(stored['status'], 'uncertain')
        self.assertEqual(stored['termination_error']['code'], 'EPERM')
        self.assertEqual((await self.until(await self.submit(project='two')))['status'], 'completed')
        await self.manager.stop()
        await self.manager.start()
        self.assertEqual(self.manager.get(submitted['id'])['status'], 'uncertain')

    async def test_successful_leader_is_not_completed_after_group_signal_failure(self):
        with (mock.patch.object(self.manager, '_terminate', side_effect=PermissionError(errno.EPERM, 'fixture denial')) as terminate,
              mock.patch.object(jobs.os, 'killpg', side_effect=PermissionError(errno.EPERM, 'group still present'))):
            submitted = await self.submit()
            result = await self.until(submitted)
        self.assertEqual(result['exit_code'], 0)
        self.assertTrue(result['stdout'])
        self.assertEqual(result['status'], 'uncertain')
        self.assertEqual(result['error_code'], 'termination_unconfirmed')
        self.assertEqual(terminate.await_count, 1, 'Failed group signal was repeated during finally')
        self.assertNotIn(submitted['id'], self.manager._tasks)
        with self.assertRaisesRegex(ValueError, 'Only completed'):
            self.manager.accept(submitted['id'])

    async def test_reaped_success_recovers_transient_group_permission_error(self):
        with (mock.patch.object(self.manager, '_terminate', side_effect=PermissionError(errno.EPERM, 'zombie group')),
              mock.patch.object(jobs.os, 'killpg', side_effect=[
                  PermissionError(errno.EPERM, 'zombie group'),
                  PermissionError(errno.EPERM, 'zombie group'),
                  ProcessLookupError(errno.ESRCH, 'group reaped')]) as probe):
            result = await self.until(await self.submit())
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['exit_code'], 0)
        self.assertIsNone(result['error_code'])
        self.assertNotIn('termination_error', result)
        self.assertEqual(probe.call_count, 3)
        self.assertTrue(all(call.args[1] == 0 for call in probe.call_args_list))

    async def test_existing_group_is_not_mistaken_for_reaped_descendants(self):
        started = time.monotonic()
        with (mock.patch.object(self.manager, '_terminate', side_effect=PermissionError(errno.EPERM, 'fixture denial')),
              mock.patch.object(jobs.os, 'killpg', return_value=None) as probe):
            result = await self.until(await self.submit())
        self.assertEqual(result['status'], 'uncertain')
        self.assertEqual(result['exit_code'], 0)
        self.assertEqual(result['error_code'], 'termination_unconfirmed')
        self.assertGreaterEqual(probe.call_count, 2)
        self.assertLess(time.monotonic() - started, 2)

    async def test_group_absence_does_not_replace_unknown_leader_exit(self):
        process = mock.Mock(returncode=None, pid=123)
        with mock.patch.object(jobs.os, 'killpg', side_effect=ProcessLookupError(errno.ESRCH, 'gone')) as probe:
            self.assertFalse(await self.manager._group_absent_after_reap(process))
        probe.assert_not_called()

    async def test_delayed_native_exit_callback_preserves_cancel_and_timeout(self):
        # A native process can have exited before macOS delivers asyncio's
        # child-watcher callback. Delay that real callback beyond the old two
        # second bound while retaining the actual process and group checks.
        native_spawn = asyncio.create_subprocess_exec
        native_killpg = os.killpg
        loop = asyncio.get_running_loop()
        for expected_status in ('cancelled', 'timed_out'):
            with self.subTest(status=expected_status):
                spawned = asyncio.Event()
                callbacks = []
                signals = []
                processes = []

                async def delayed_spawn(*args, **kwargs):
                    process = await native_spawn(*args, **kwargs)
                    original_exited = process._transport._process_exited

                    def delayed_exited(returncode):
                        handle = loop.call_later(2.25, original_exited, returncode)
                        callbacks.append((handle, original_exited, returncode))

                    process._transport._process_exited = delayed_exited
                    processes.append(process)
                    spawned.set()
                    return process

                def signal_group(pid, sig):
                    signals.append((sig, loop.time()))
                    if sig == signal.SIGKILL:
                        raise PermissionError(errno.EPERM, 'native process is exiting')
                    return native_killpg(pid, sig)

                try:
                    with (mock.patch.object(jobs.asyncio, 'create_subprocess_exec', side_effect=delayed_spawn),
                          mock.patch.object(jobs.os, 'killpg', side_effect=signal_group)):
                        submitted = await self.manager.submit(
                            'one', 'free', json.dumps({'delay': 20}), timeout_seconds=1)
                        await asyncio.wait_for(spawned.wait(), timeout=2)
                        started = loop.time()
                        if expected_status == 'cancelled':
                            result = await asyncio.wait_for(self.manager.cancel(submitted['id']), timeout=6)
                        else:
                            result = await self.until(submitted, timeout=6)
                    self.assertEqual(result['status'], expected_status)
                    self.assertEqual(result['error_code'], 'cancelled' if expected_status == 'cancelled' else 'timeout')
                    self.assertEqual(result['exit_code'], -signal.SIGTERM)
                    self.assertNotIn('termination_error', result)
                    self.assertFalse(result['independently_accepted'])
                    self.assertEqual([sig for sig, _ in signals], [signal.SIGTERM, signal.SIGKILL, 0])
                    self.assertGreater(loop.time() - signals[0][1], 2)
                    # The extra grace confirms cleanup; it does not defer the
                    # first termination signal beyond the execution budget.
                    self.assertLess(signals[0][1] - started, 1.5)
                    self.assertNotIn(submitted['id'], self.manager._tasks)
                finally:
                    for handle, callback, returncode in callbacks:
                        handle.cancel()
                        if processes[0].returncode is None:
                            callback(returncode)

    async def test_restart_marks_lost_launch_uncertain_and_recovers_other_queue(self):
        first = await self.submit()
        await self.until(first)
        second = await self.submit(project='two')
        await self.until(second)
        await self.manager.stop()
        with closing(sqlite3.connect(self.manager.db_path)) as db, db:
            for job, status in ((first, 'running'), (second, 'queued')):
                data = json.loads(db.execute('SELECT data FROM jobs WHERE id=?', (job['id'],)).fetchone()[0])
                data.update(status=status, stdout='', finished_at=None)
                db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps(data), job['id']))
        count = len([entry for entry in self.launches() if entry['event'] == 'start'])
        self.manager = self.make_manager()
        await self.manager.start()
        self.assertEqual(self.manager.get(first['id'])['status'], 'uncertain')
        self.assertEqual((await self.until(second))['status'], 'completed')
        blocked = await self.submit()
        await asyncio.sleep(.1)
        self.assertEqual(self.manager.get(blocked['id'])['status'], 'queued')
        self.assertEqual(len([entry for entry in self.launches() if entry['event'] == 'start']), count + 1)
        with self.assertRaises(ValueError):
            await self.manager.resolve(first['id'], 'ok')
        resolved = await self.manager.resolve(first['id'], 'Inspected original process and workspace; no operation remains active.')
        self.assertEqual(resolved['status'], 'failed')
        self.assertEqual(resolved['error_code'], 'operator_resolved')
        self.assertFalse(resolved['independently_accepted'])
        self.assertEqual((await self.until(blocked))['status'], 'completed')
        self.assertEqual(len([entry for entry in self.launches() if entry['event'] == 'start']), count + 2)

    async def test_quota_cooldown_persists_and_only_pauses_selected_provider(self):
        self.providers['other'] = dict(self.providers['free'], cost_class='subscription')
        self.providers['free']['cooldown_seconds'] = 1
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        exhausted = await self.submit('quota')
        self.assertEqual((await self.until(exhausted))['error_code'], 'quota_exhausted')
        cooldown = self.manager.provider_states()['free']['cooldown_until']
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        self.assertEqual(self.manager.provider_states()['free']['cooldown_until'], cooldown)
        waiting = await self.submit()
        available = await self.manager.submit('two', 'other', 'normal')
        self.assertEqual((await self.until(available))['status'], 'completed')
        self.assertEqual(self.manager.get(waiting['id'])['status'], 'queued')
        state = self.manager.provider_states()['free']
        self.assertEqual(state['status'], 'cooldown')
        self.assertIsNone(state['quota_remaining'])
        self.assertEqual((await self.until(waiting))['status'], 'completed')
        self.assertEqual(len([entry for entry in self.launches() if entry['event'] == 'start']), 3)

    async def test_failure_empty_and_structured_provider_errors(self):
        for mode, code in (('nonzero', 'process_failed'), ('empty', 'empty_output'),
                           ('agy_error', 'provider_error'), ('fcc_error', 'provider_error')):
            with self.subTest(mode=mode):
                result = await self.until(await self.submit(mode))
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['error_code'], code)
                with self.assertRaisesRegex(ValueError, 'Only completed'):
                    self.manager.accept(result['id'])

    async def test_output_flood_is_bounded_and_terminated(self):
        for mode, stream in (('flood', 'stdout'), ('stderr_flood', 'stderr'), ('invalid_flood', 'stdout')):
            with self.subTest(mode=mode):
                started = time.monotonic()
                result = await self.until(await self.submit(mode))
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['error_code'], 'output_limit')
                self.assertLessEqual(len(result[stream].encode('utf-8')), jobs.MAX_OUTPUT_BYTES)
                self.assertGreater(len(result[stream]), 0)
                self.assertLess(time.monotonic() - started, 3)

    async def test_timeout_remains_responsive_and_kills_process(self):
        job = await self.manager.submit('one', 'free', json.dumps({'delay': 20}), timeout_seconds=1)
        ticks = 0
        while self.manager.get(job['id'])['status'] not in jobs.TERMINAL:
            await asyncio.sleep(.01)
            ticks += 1
        self.assertGreater(ticks, 50)
        self.assertEqual(self.manager.get(job['id'])['status'], 'timed_out')

    async def test_cancel_and_normal_exit_clean_up_descendant_processes(self):
        for mode in ('child', 'orphan'):
            marker = self.root / (mode + '.alive')
            job = await self.submit(mode, marker=str(marker))
            if mode == 'child':
                deadline = time.monotonic() + 3
                while not self.manager.get(job['id'])['stdout'] and time.monotonic() < deadline:
                    await asyncio.sleep(.01)
                self.assertIn('child_pid', self.manager.get(job['id'])['stdout'])
                self.assertEqual((await self.manager.cancel(job['id']))['status'], 'cancelled')
            else:
                self.assertEqual((await self.until(job))['status'], 'completed')
            await asyncio.sleep(1.1)
            self.assertFalse(marker.exists())

    async def test_task_is_one_argument_or_stdin_and_environment_is_minimal(self):
        text = 'literal spaces ; $(touch unexpected) `echo no`\nsecond line'
        output = await self.until(await self.manager.submit('one', 'free', text))
        self.assertEqual(json.loads(output['stdout'])['args'], [text])
        self.providers['free']['prompt_style'] = 'stdin'
        self.providers['free']['env'] = {'WORKBENCH_EXPLICIT': 'configured-secret'}
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        output = await self.until(await self.manager.submit('one', 'free', text))
        self.assertEqual(json.loads(output['stdout'])['task'], text)
        self.assertEqual(json.loads(output['stdout'])['args'], [])
        with mock.patch.dict(os.environ, {'WORKBENCH_TEST_SECRET': 'do-not-inherit'}):
            output = await self.until(await self.submit('env'))
        data = json.loads(output['stdout'])
        self.assertIsNone(data['secret'])
        self.assertEqual(data['configured'], 'configured-secret')
        self.assertEqual(data['home'], os.environ.get('HOME'))
        public = json.dumps(self.manager.provider_states())
        self.assertNotIn('configured-secret', public)
        self.assertNotIn('argv', public)
        with closing(sqlite3.connect(self.manager.db_path)) as db, db:
            self.assertNotIn('WORKBENCH_EXPLICIT', '\n'.join(db.iterdump()))

    async def test_fcc_arguments_and_dynamic_projects(self):
        self.providers['free']['prompt_style'] = 'fcc'
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        self.projects['new'] = self.root / 'new'
        self.projects['new'].mkdir()
        job = await self.manager.submit('new', 'free', 'task with spaces', timeout_seconds=3)
        result = await self.until(job)
        data = json.loads(result['stdout'])
        self.assertEqual(data['args'], ['--workdir', str(self.projects['new']), '--timeout', '3', '--prompt=task with spaces'])
        self.assertEqual(data['cwd'], str(self.projects['new']))
        result = await self.until(await self.manager.submit('new', 'free', '--help'))
        self.assertEqual(json.loads(result['stdout'])['task'], '--help')

    async def test_option_like_tasks_require_explicit_adapter(self):
        with self.assertRaisesRegex(ValueError, 'option-like'):
            await self.manager.submit('one', 'free', '--help')
        row = {'provider_id': 'free', 'project_id': 'one', 'workdir': str(self.projects['one']),
               'task': '--model=paid', 'timeout_seconds': 10}
        self.manager.providers['free']['prompt_style'] = 'opencode'
        row['provider_policy_sha256'] = jobs.policy_hash(self.manager.providers['free'])
        argv, *_ = self.manager._launch(row)
        self.assertEqual(argv[-2:], ['--', '--model=paid'])
        self.manager.providers['free']['prompt_style'] = 'agy'
        row['provider_policy_sha256'] = jobs.policy_hash(self.manager.providers['free'])
        argv, *_ = self.manager._launch(row)
        self.assertTrue(argv[-1].startswith('--print=Complete this bounded Workbench task'))
        self.assertTrue(argv[-1].endswith('--model=paid'))

    async def test_active_jobs_are_not_hidden_by_completed_history(self):
        self.manager._jobs = {str(i): {'id': str(i), 'created_at': i, 'status': 'completed', 'stdout': 'private'} for i in range(150)}
        self.manager._jobs['old'] = {'id': 'old', 'created_at': -1, 'status': 'uncertain', 'stdout': 'private'}
        items = self.manager.summaries()
        self.assertEqual(len(items), 101)
        self.assertEqual(items[0]['id'], 'old')
        self.assertTrue(all('stdout' not in item for item in items))
        self.manager._jobs = {}

    async def test_changed_provider_policy_does_not_launch_queued_work(self):
        slow = await self.submit(delay=20)
        await self.until(slow, {'running'})
        waiting = await self.submit()
        await self.manager.stop()
        before = len(self.launches())
        self.providers['free']['model'] = 'changed-route'
        self.manager = self.make_manager()
        await self.manager.start()
        result = await self.until(waiting)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error_code'], 'configuration_changed')
        self.assertEqual(len(self.launches()), before)

    async def test_recovery_reclassifies_unaccepted_native_denials(self):
        finished = await self.until(await self.submit())
        row = self.manager._jobs[finished['id']]
        row['stdout'] = '{"status":"SUCCESS","response":"","denied_actions":[{"action":"write_file"}]}'
        self.manager._write(row)
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()
        result = self.manager.get(finished['id'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error_code'], 'permission_denied')

    async def test_owner_lease_and_input_bounds(self):
        duplicate = self.make_manager()
        with self.assertRaises(BlockingIOError):
            await duplicate.start()
        for kwargs in ({'task': ''}, {'task': 'é' * 6001}, {'task': 'x\0y'}, {'task': '\ud800'},
                       {'task': 'x', 'timeout_seconds': 0}, {'task': 'x', 'timeout_seconds': 3601},
                       {'task': 'x', 'timeout_seconds': float('nan')}, {'task': 'x', 'timeout_seconds': True},
                       {'task': 'x', 'idempotency_key': 'not valid'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                await self.manager.submit('one', 'free', **kwargs)
        with self.assertRaises(ValueError):
            await self.manager.submit('one', 'unselected', 'x')
        self.manager._cooldowns['free'] = time.time() + 20
        with mock.patch.object(jobs, 'MAX_OUTSTANDING', 2):
            await self.submit()
            await self.submit()
            with self.assertRaisesRegex(ValueError, 'Outstanding job limit'):
                await self.submit()


class OutputClassificationTests(unittest.TestCase):
    def test_error_envelopes_and_conservative_plain_text(self):
        for text in ('{"error":{"code":"insufficient_quota"}}',
                     '{"type":"error","error":{"name":"APIError","data":{"statusCode":429}}}',
                     '{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}',
                     '{"code":"quota_exhausted"}',
                     'Quota exhausted.', 'Rate limit exceeded'):
            with self.subTest(text=text):
                self.assertEqual(jobs.classify_output(text, '', 0)[1], 'quota_exhausted')
        for text in ('An explanation of quota exhausted errors.', '{"text":"quota exhausted"}',
                     '{"status":{"example":"failed"},"text":"ok"}'):
            self.assertEqual(jobs.classify_output(text, '', 0)[0], 'completed')
        self.assertEqual(jobs.classify_output('{"type":"step_start"}\n{"type":"error","error":"unavailable"}', '', 0)[1], 'provider_error')
        self.assertEqual(jobs.classify_output('{"status":"completed","task_outcome":"blocked"}', '', 0)[1], 'provider_error')
        self.assertEqual(jobs.classify_output('{"status":"ERROR","response":"failed"}', '', 0)[1], 'provider_error')
        self.assertEqual(jobs.classify_output('{"status":"SUCCESS","response":""}', '', 0)[1], 'empty_output')
        self.assertEqual(jobs.classify_output('{"status":"SUCCESS","response":"Done"}', '', 0)[0], 'completed')
        self.assertEqual(jobs.classify_output('{"status":"SUCCESS","response":"","denied_actions":[{"action":"write_file"}]}', '', 0)[1], 'permission_denied')


if __name__ == '__main__':
    unittest.main()
