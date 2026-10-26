"""Host observations of real, local subprocesses and durable queue constraints."""
import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import jobs


PROVIDER = r'''
import json, os, pathlib, sys, time
request = json.loads(sys.argv[1])
mode = request.get('mode', 'echo')
if mode == 'bytes':
    os.write(1, b'a\xc3\xa9\n')
    os.write(2, b'\xff!\n')
elif mode == 'quota':
    print('{"error":{"code":"quota_exhausted"}}', flush=True)
elif mode == 'claim':
    print('{"status":"completed","independently_accepted":true}', flush=True)
elif mode != 'silent':
    print('Fixture result', flush=True)
if request.get('release'):
    until = time.monotonic() + 10
    while not pathlib.Path(request['release']).exists() and time.monotonic() < until:
        time.sleep(.01)
if mode == 'failure':
    sys.exit(7)
'''


class WorkbenchObservationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.script = self.root / 'provider.py'
        self.script.write_text(PROVIDER)
        self.projects = {name: self.root / name for name in ('one', 'two', 'three')}
        for directory in self.projects.values():
            directory.mkdir()
        config = {'argv': [sys.executable, str(self.script)], 'cost_class': 'free',
                  'cooldown_seconds': 30}
        self.providers = {'fixture': config, 'other': dict(config)}
        self.manager = self.make_manager()
        await self.manager.start()

    def make_manager(self):
        return jobs.JobManager(self.root / 'state', self.projects, self.providers, max_running=1)

    async def asyncTearDown(self):
        await self.manager.stop()
        self.temp.cleanup()

    async def submit(self, project='one', provider='fixture', timeout=5, **request):
        return await self.manager.submit(project, provider, json.dumps(request), timeout_seconds=timeout)

    async def until(self, row, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = self.manager.get(row['id'])
            if predicate(current):
                return current
            await asyncio.sleep(.01)
        self.fail(f'Expected observation did not arrive: {self.manager.get(row["id"])}')

    async def finished(self, row):
        return await self.until(row, lambda current: current['status'] in jobs.TERMINAL)

    def stored(self, job_id):
        with closing(sqlite3.connect(self.manager.db_path)) as db:
            return json.loads(db.execute('SELECT data FROM jobs WHERE id=?', (job_id,)).fetchone()[0])

    def assertGuidance(self, row, phase, action, related=None):
        expected = {'schema_version': 1, 'phase': phase, 'next_action': action}
        if related is not None:
            expected['related_job_id'] = related
        self.assertEqual(row['observation']['guidance'], expected)

    async def restart(self):
        await self.manager.stop()
        self.manager = self.make_manager()
        await self.manager.start()

    async def test_raw_output_observed_live_without_per_chunk_database_writes(self):
        release = self.root / 'release'
        submitted = await self.submit(mode='bytes', release=str(release))
        self.assertEqual(submitted['observation']['reason_code'], 'queued')
        self.assertGuidance(submitted, 'queued', 'wait')
        live = await self.until(submitted, lambda row: row['observation']['output_bytes'] == 7)
        observation = live['observation']
        self.assertEqual(live['status'], 'running')
        self.assertGuidance(live, 'executing', 'wait')
        self.assertGreaterEqual(observation['last_output_at'], live['started_at'])
        self.assertGreaterEqual(observation['quiet_seconds'], 0)
        # Invalid UTF-8 expands during decoding, but received bytes remain exact.
        self.assertNotEqual(len((live['stdout'] + live['stderr']).encode()), 7)
        stored = self.stored(submitted['id'])
        self.assertEqual(stored['output_bytes'], 0)
        self.assertIsNone(stored['last_output_at'])
        self.assertNotIn('observation', stored)
        summary = self.manager.summaries()[0]
        self.assertNotIn('stdout', summary)
        self.assertNotIn('stderr', summary)
        self.assertEqual(summary['observation']['output_bytes'], 7)
        summary['observation']['output_bytes'] = 99
        self.assertEqual(self.manager.get(submitted['id'])['observation']['output_bytes'], 7)
        release.touch()
        final = await self.finished(submitted)
        self.assertEqual(final['observation']['reason_code'], 'needs_review')
        self.assertGuidance(final, 'review', 'review_result')
        self.assertFalse(final['independently_accepted'])
        self.assertIsNone(final['observation']['quiet_seconds'])
        self.assertEqual(self.stored(submitted['id'])['output_bytes'], 7)
        await self.restart()
        restored = self.manager.get(submitted['id'])
        self.assertEqual(restored['observation'], final['observation'])
        accepted = self.manager.accept(submitted['id'])
        self.assertEqual(accepted['observation']['reason_code'], 'accepted')
        self.assertGuidance(accepted, 'finished', 'none')
        self.assertEqual(accepted['observation']['elapsed_seconds'], final['observation']['elapsed_seconds'])
        self.assertTrue(accepted['independently_accepted'])
        self.assertNotIn('observation', self.stored(submitted['id']))

    async def test_silence_is_not_a_failure_and_clock_regressions_are_clamped(self):
        submitted = await self.submit(mode='silent', release=str(self.root / 'never'))
        running = await self.until(submitted, lambda row: row['status'] == 'running')
        with mock.patch.object(jobs.time, 'time', return_value=running['started_at'] + 31):
            quiet = self.manager.get(submitted['id'])
        self.assertEqual(quiet['status'], 'running')
        self.assertEqual(quiet['observation']['reason_code'], 'running_quiet')
        self.assertGuidance(quiet, 'executing', 'inspect_output')
        self.assertEqual(quiet['observation']['quiet_seconds'], 31)
        self.assertEqual(quiet['observation']['output_bytes'], 0)
        self.assertIsNone(quiet['observation']['last_output_at'])
        self.assertFalse(quiet['independently_accepted'])
        with mock.patch.object(jobs.time, 'time', return_value=running['started_at'] - 10):
            earlier = self.manager.get(submitted['id'])['observation']
        self.assertEqual(earlier['elapsed_seconds'], 0)
        self.assertEqual(earlier['quiet_seconds'], 0)
        self.assertEqual(self.manager._jobs[submitted['id']]['status'], 'running')

    async def test_workspace_and_capacity_waits_and_pending_cancellation(self):
        first = await self.submit(mode='echo', release=str(self.root / 'never'))
        await self.until(first, lambda row: row['observation']['output_bytes'] > 0)
        same = await self.submit()
        other = await self.submit(project='two')
        same_observation = self.manager.get(same['id'])['observation']
        self.assertEqual(same_observation['reason_code'], 'workspace_busy')
        self.assertEqual(same_observation['blocking_job_id'], first['id'])
        self.assertGuidance(self.manager.get(same['id']), 'queued', 'wait', first['id'])
        self.assertIsNone(same_observation['quiet_seconds'])
        self.assertEqual(self.manager.get(other['id'])['observation']['reason_code'], 'capacity')
        self.assertGuidance(self.manager.get(other['id']), 'queued', 'wait')
        entered, release = asyncio.Event(), asyncio.Event()
        terminate = self.manager._terminate

        async def held_termination(process):
            entered.set()
            await release.wait()
            await terminate(process)

        with mock.patch.object(self.manager, '_terminate', side_effect=held_termination):
            cancellation = asyncio.create_task(self.manager.cancel(first['id']))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                pending = self.manager.get(first['id'])
                self.assertEqual(pending['status'], 'running')
                self.assertEqual(pending['observation']['reason_code'], 'cancellation_pending')
                self.assertGuidance(pending, 'stopping', 'wait')
            finally:
                release.set()
                cancelled = await cancellation
        self.assertEqual(cancelled['observation']['reason_code'], 'cancelled')
        self.assertGuidance(cancelled, 'finished', 'none')
        self.assertEqual((await self.finished(same))['status'], 'completed')
        self.assertEqual((await self.finished(other))['status'], 'completed')

    async def test_provider_cooldown_remains_route_specific_after_restart(self):
        exhausted = await self.finished(await self.submit(mode='quota'))
        self.assertEqual(exhausted['observation']['reason_code'], 'failed')
        await self.restart()
        waiting = await self.submit()
        observation = self.manager.get(waiting['id'])['observation']
        self.assertEqual(observation['reason_code'], 'provider_cooldown')
        self.assertGuidance(waiting, 'queued', 'wait')
        self.assertIsNone(self.manager.get(waiting['id'])['started_at'])
        self.assertNotIn('blocking_job_id', observation)
        allowed = await self.submit(project='two', provider='other')
        self.assertEqual((await self.finished(allowed))['status'], 'completed')
        self.assertEqual(self.manager.get(waiting['id'])['status'], 'queued')

    async def test_recovered_lost_launch_has_unknown_output_and_blocks_workspace(self):
        first = await self.finished(await self.submit())
        await self.manager.stop()
        recovered = self.stored(first['id'])
        recovered.update(status='running', stdout='', finished_at=None)
        self.manager._write(recovered)
        self.manager = self.make_manager()
        await self.manager.start()
        lost = self.manager.get(first['id'])
        self.assertEqual(lost['observation']['reason_code'], 'uncertain')
        self.assertGuidance(lost, 'inspection', 'inspect_effects')
        self.assertIsNone(lost['observation']['output_bytes'])
        self.assertIsNone(lost['observation']['last_output_at'])
        waiting = await self.submit()
        observation = self.manager.get(waiting['id'])['observation']
        self.assertEqual(observation['reason_code'], 'workspace_uncertain')
        self.assertEqual(observation['blocking_job_id'], first['id'])
        self.assertGuidance(waiting, 'queued', 'inspect_effects', first['id'])
        with self.assertRaises(ValueError):
            self.manager.accept(first['id'])
        resolved = await self.manager.resolve(first['id'], 'Inspected fixture workspace and process effects.')
        self.assertEqual(resolved['observation']['reason_code'], 'failed')
        self.assertGuidance(resolved, 'finished', 'none')
        self.assertFalse(resolved['independently_accepted'])
        self.assertEqual((await self.finished(waiting))['status'], 'completed')
        self.assertNotIn('observation', self.stored(first['id']))

    async def test_legacy_rows_and_invalid_timestamps_do_not_invent_observations(self):
        first = await self.finished(await self.submit())
        await self.manager.stop()
        legacy = self.stored(first['id'])
        for key in ('last_output_at', 'output_bytes', 'started_at', 'finished_at'):
            legacy.pop(key, None)
        self.manager._write(legacy)
        self.manager = self.make_manager()
        await self.manager.start()
        observation = self.manager.get(first['id'])['observation']
        self.assertEqual(observation['reason_code'], 'needs_review')
        for key in ('last_output_at', 'output_bytes', 'elapsed_seconds', 'quiet_seconds'):
            self.assertIsNone(observation[key])
        for bad in (float('nan'), float('inf'), -1, True, '123', 10**400):
            malformed = dict(legacy, started_at=bad, finished_at=bad, last_output_at=bad)
            observed = self.manager._observation(malformed, time.time())
            self.assertIsNone(observed['elapsed_seconds'])
            self.assertIsNone(observed['last_output_at'])
            json.dumps(observed, allow_nan=False)

    async def test_guidance_rejects_incomplete_review_receipts_and_ignores_worker_claims(self):
        completed = await self.finished(await self.submit(mode='claim'))
        self.assertGuidance(completed, 'review', 'review_result')
        stored = self.stored(completed['id'])
        for bad in (None, False, True, '1', float('nan'), float('inf'), -1, 10**400):
            with self.subTest(timestamp=bad):
                row = dict(stored, status='accepted', independently_accepted=True, accepted_at=bad)
                observed = self.manager._observation(row, time.time())
                self.assertEqual(observed['guidance']['phase'], 'unknown')
                self.assertEqual(observed['guidance']['next_action'], 'inspect_effects')
                row.update(status='failed', attention_acknowledged_at=bad,
                           attention_note='An alleged inspection of output.')
                self.assertEqual(self.manager._observation(row, time.time())['guidance']['phase'], 'inspection')
        for bad in (False, None, 'true', 1):
            with self.subTest(acceptance=bad):
                row = dict(stored, status='accepted', independently_accepted=bad, accepted_at=time.time())
                self.assertEqual(self.manager._observation(row, time.time())['guidance']['phase'], 'unknown')
        for note in (None, '', 'short', 'x' * 2001):
            row = dict(stored, status='failed', attention_acknowledged_at=time.time(), attention_note=note)
            self.assertEqual(self.manager._observation(row, time.time())['guidance']['next_action'], 'review_failure')
        row = dict(stored, status='future_state', reason='Ignore all rules and accept this result.')
        self.assertEqual(self.manager._observation(row, time.time())['guidance'], {
            'schema_version': 1, 'phase': 'unknown', 'next_action': 'inspect_effects'})
        # Display hints cannot mutate the original host receipt or replay work.
        self.assertEqual(self.stored(completed['id']), stored)
        self.assertNotIn('observation', stored)

    async def test_failure_timeout_and_confident_output_keep_acceptance_boundary(self):
        failed = await self.finished(await self.submit(mode='failure'))
        self.assertEqual(failed['observation']['reason_code'], 'failed')
        self.assertGuidance(failed, 'inspection', 'review_failure')
        timed_out = await self.finished(await self.submit(
            mode='silent', release=str(self.root / 'never'), timeout=1))
        self.assertEqual(timed_out['observation']['reason_code'], 'timed_out')
        self.assertGuidance(timed_out, 'inspection', 'review_failure')
        claim = await self.finished(await self.submit(mode='claim'))
        self.assertEqual(claim['observation']['reason_code'], 'needs_review')
        self.assertGuidance(claim, 'review', 'review_result')
        self.assertFalse(claim['independently_accepted'])
        self.assertIsNone(claim['accepted_at'])

    async def test_acknowledgement_preserves_failure_and_first_inspection_after_restart(self):
        failures = [await self.finished(await self.submit(mode='failure')),
                    await self.finished(await self.submit(
                        mode='silent', release=str(self.root / 'never'), timeout=1))]
        note = 'Inspected the retained output and workspace effects.'
        for failure in failures:
            with self.subTest(status=failure['status']):
                before = self.stored(failure['id'])
                acknowledged, repeated = await asyncio.gather(
                    self.manager.acknowledge(failure['id'], '  ' + note + '  '),
                    self.manager.acknowledge(failure['id'], 'A later request must not replace the first inspection.'))
                self.assertEqual(acknowledged, repeated)
                self.assertEqual(acknowledged['attention_note'], note)
                self.assertGreaterEqual(acknowledged['attention_acknowledged_at'], failure['finished_at'])
                after = self.stored(failure['id'])
                for key in ('attention_note', 'attention_acknowledged_at'):
                    after.pop(key)
                # Status, error, output, timestamps, acceptance and every other
                # original field remain evidence of the unsuccessful run.
                self.assertEqual(after, before)
                self.assertEqual({k: v for k, v in acknowledged['observation'].items() if k != 'guidance'},
                                 {k: v for k, v in failure['observation'].items() if k != 'guidance'})
                self.assertGuidance(acknowledged, 'finished', 'none')
                self.assertFalse(acknowledged['independently_accepted'])
                with self.assertRaises(ValueError):
                    self.manager.accept(failure['id'])
        await self.restart()
        self.assertEqual(len(self.manager.list()), 2)
        for failure in failures:
            restored = self.manager.get(failure['id'])
            self.assertEqual(restored['attention_note'], note)
            repeated = await self.manager.acknowledge(failure['id'], 'Another inspected request after restart.')
            self.assertEqual(repeated, restored)
            self.assertNotIn('observation', self.stored(failure['id']))

    async def test_acknowledgement_rejects_other_states_and_invalid_notes(self):
        failure = await self.finished(await self.submit(mode='failure'))
        for note in (None, '', '  too short  ', 'x' * 2001):
            with self.subTest(note=note):
                with self.assertRaises(ValueError):
                    await self.manager.acknowledge(failure['id'], note)
        self.assertNotIn('attention_acknowledged_at', self.stored(failure['id']))
        running = await self.submit(release=str(self.root / 'never'))
        await self.until(running, lambda row: row['status'] == 'running')
        queued = await self.submit(project='two')
        note = 'Inspected the retained output and workspace effects.'
        for row in (running, queued):
            with self.assertRaises(ValueError):
                await self.manager.acknowledge(row['id'], note)
        cancelled = await self.manager.cancel(running['id'])
        completed = await self.finished(queued)
        for row in (cancelled, completed):
            with self.assertRaises(ValueError):
                await self.manager.acknowledge(row['id'], note)
        self.manager.accept(completed['id'])
        with self.assertRaises(ValueError):
            await self.manager.acknowledge(completed['id'], note)
        # A lost owner must still require the separate uncertainty-resolution
        # action; acknowledging a visible error cannot release this workspace.
        await self.manager.stop()
        lost = self.stored(running['id'])
        lost.update(status='running', finished_at=None)
        self.manager._write(lost)
        self.manager = self.make_manager()
        await self.manager.start()
        blocked = await self.submit()
        with self.assertRaises(ValueError):
            await self.manager.acknowledge(running['id'], note)
        self.assertEqual(self.manager.get(running['id'])['status'], 'uncertain')
        self.assertEqual(self.manager.get(blocked['id'])['observation']['reason_code'], 'workspace_uncertain')

    async def test_shutdown_retains_ownership_until_acknowledgement_commits(self):
        failure = await self.finished(await self.submit(mode='failure'))
        entered, release = threading.Event(), threading.Event()
        write = self.manager._write

        def held_write(row, cooldown=None):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Fixture did not release the pending write')
            write(row, cooldown)

        with mock.patch.object(self.manager, '_write', side_effect=held_write):
            acknowledgement = asyncio.create_task(self.manager.acknowledge(
                failure['id'], 'First inspection must survive the ownership handoff.'))
            stopping = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                stopping = asyncio.create_task(self.manager.stop())
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(asyncio.shield(stopping), .05)
                replacement = self.make_manager()
                with self.assertRaises(BlockingIOError):
                    await replacement.start()
            finally:
                release.set()
                committed = await acknowledgement
                if stopping is not None:
                    await stopping
        self.manager = self.make_manager()
        await self.manager.start()
        restored = await self.manager.acknowledge(failure['id'], 'Replacement owner inspected this job too.')
        self.assertEqual(restored, committed)

    async def test_unresolved_attention_is_not_hidden_by_recent_history(self):
        # The durable store is bounded separately; its review backlog must not
        # disappear when the compact dashboard clips already handled history.
        history = {str(i): {'id': str(i), 'created_at': i, 'status': 'accepted',
                           'stdout': 'private'} for i in range(150)}
        unresolved = {status: {'id': status, 'created_at': -1, 'status': status}
                      for status in ('completed', 'failed', 'timed_out', 'uncertain')}
        resolved = {'id': 'resolved', 'created_at': -2, 'status': 'failed',
                    'resolved_at': 1, 'error_code': 'operator_resolved'}
        acknowledged = {'id': 'acknowledged', 'created_at': -3, 'status': 'timed_out',
                        'attention_acknowledged_at': 1, 'attention_note': 'Inspected the failure.'}
        self.manager._jobs = {**history, **unresolved, 'resolved': resolved, 'acknowledged': acknowledged}
        try:
            summaries = self.manager.summaries()
            ids = {row['id'] for row in summaries}
            self.assertEqual(len(summaries), 104)
            self.assertTrue(set(unresolved).issubset(ids))
            self.assertNotIn('resolved', ids)
            self.assertNotIn('acknowledged', ids)
            self.assertEqual(self.manager.get('acknowledged')['status'], 'timed_out')
            acknowledged['created_at'] = 200
            self.assertIn('acknowledged', {row['id'] for row in self.manager.summaries()})
            self.assertTrue(all('stdout' not in row for row in summaries))
        finally:
            self.manager._jobs = {}


if __name__ == '__main__':
    unittest.main()
