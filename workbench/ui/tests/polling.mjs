import assert from 'node:assert/strict';
import { test } from 'node:test';
import { stateRefreshDelay } from '../src/polling.js';

const ready = { authenticated: true, visible: true };
test('hidden and signed-out views do not schedule background reads', () => {
  for (const failures of [0, 1, 100]) {
    assert.equal(stateRefreshDelay({ ...ready, visible: false, failures, inspecting: true }), null);
    assert.equal(stateRefreshDelay({ ...ready, authenticated: false, failures, state: { jobs: [{ status: 'running' }] } }), null);
  }
});
test('work in any workspace or an open inspector retains a responsive cadence', () => {
  for (const key of ['jobs', 'plans', 'captains']) {
    for (const status of ['queued', 'running', 'creating', 'cancelling']) {
      assert.equal(stateRefreshDelay({ ...ready, state: { [key]: [{ project_id: 'another-workspace', status }] } }), 3000);
    }
  }
  assert.equal(stateRefreshDelay({ ...ready, inspecting: true }), 3000);
  assert.equal(stateRefreshDelay({ ...ready, state: { terminals: [{ state: 'starting' }] } }), 3000);
});
test('an idle running VM does not force active polling; provisioning and jobs do', () => {
  const environments = [{ status: 'running', provisioned: true }];
  assert.equal(stateRefreshDelay({ ...ready, state: { environments } }), 15000);
  assert.equal(stateRefreshDelay({ ...ready, state: { environments, jobs: [{ status: 'running' }] } }), 3000);
  for (const status of ['creating', 'starting', 'stopping']) {
    assert.equal(stateRefreshDelay({ ...ready, state: { environments: [{ status }] } }), 3000);
  }
});
test('retained terminal outcomes do not make an idle overview poll rapidly', () => {
  const jobs = ['accepted', 'completed', 'uncertain', 'failed', 'cancelled', 'timed_out'].map((status) => ({ status }));
  assert.equal(stateRefreshDelay({ ...ready, state: { jobs, terminals: [{ status: 'closed' }] } }), 15000);
  assert.equal(stateRefreshDelay(ready), 15000);
  assert.equal(stateRefreshDelay({ ...ready, state: { captains: [{ state: 'ready_for_review' }] } }), 15000);
  assert.equal(stateRefreshDelay({ ...ready, state: { terminals: [{ state: 'running' }] } }), 15000,
    'Persistent shells stream over WebSocket and do not keep metadata polling busy');
});
test('connection failures back off even during active work; success restores cadence', () => {
  const working = { ...ready, inspecting: true, state: { jobs: [{ status: 'running' }] } };
  assert.deepEqual([1, 2, 3, 4, 100].map((failures) => stateRefreshDelay({ ...working, failures })), [6000, 12000, 24000, 30000, 30000]);
  assert.equal(stateRefreshDelay({ ...working, failures: 0 }), 3000);
});
