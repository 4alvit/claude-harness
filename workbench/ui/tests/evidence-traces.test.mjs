/** Offline guard: only failed scenarios may publish a Playwright trace. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { MAX_UNATTRIBUTED_TRACES, publishTraces, selectTraceNames } from './evidence-traces.mjs';
import { traceName } from './traces.mjs';

const SCENARIO = name => ({ type: 'test:pass', name });

function workspace(t, traceCount) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'evidence-traces-test-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const directory = path.join(root, 'scratch');
  const output = path.join(root, 'evidence');
  fs.mkdirSync(directory, { recursive: true });
  fs.mkdirSync(output, { recursive: true });
  const names = [];
  for (let index = 0; index < traceCount; index++) {
    const name = traceName(`scenario number ${index}`);
    fs.writeFileSync(path.join(directory, name), `trace ${index}`);
    const modified = new Date(Date.UTC(2026, 0, 1, 0, 0, index));
    fs.utimesSync(path.join(directory, name), modified, modified);
    names.push(name);
  }
  return { directory, output, names };
}

const published = (output) => {
  const found = [];
  const walk = directory => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const full = path.join(directory, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (entry.name.endsWith('.zip')) found.push(path.relative(output, full));
    }
  };
  walk(output);
  return found.sort();
};

test('a green run publishes no trace at all', t => {
  const { directory, output } = workspace(t, 51);
  const outcomes = Array.from({ length: 51 }, (_, index) => SCENARIO(`scenario number ${index}`));
  const copied = publishTraces({ traceDirectory: directory, output, outcomes, status: 0 });
  assert.deepEqual(copied, []);
  assert.deepEqual(published(output), [], 'a green artifact must not carry any Playwright trace');
  assert.equal(fs.existsSync(path.join(output, 'traces')), false);
});

test('a single failed scenario publishes exactly its own trace', t => {
  const { directory, output } = workspace(t, 51);
  const failed = 'scenario number 7';
  const outcomes = Array.from({ length: 51 }, (_, index) => SCENARIO(`scenario number ${index}`));
  outcomes[7] = { type: 'test:fail', name: failed };
  const copied = publishTraces({ traceDirectory: directory, output, outcomes, status: 1 });
  assert.deepEqual(copied, [traceName(failed)]);
  assert.deepEqual(published(output), [path.join('traces', traceName(failed))]);
});

test('each failed scenario contributes one trace and passing ones contribute none', t => {
  const { directory, output } = workspace(t, 51);
  const failures = ['scenario number 3', 'scenario number 42'];
  const outcomes = Array.from({ length: 51 }, (_, index) => SCENARIO(`scenario number ${index}`));
  for (const name of failures) outcomes[Number(name.split(' ').at(-1))] = { type: 'test:fail', name };
  const copied = publishTraces({ traceDirectory: directory, output, outcomes, status: 1 });
  assert.deepEqual(copied, failures.map(traceName));
  assert.deepEqual(published(output), failures.map(name => path.join('traces', traceName(name))));
  for (const name of failures.map(traceName)) assert.equal(copied.filter(entry => entry === name).length, 1, 'no duplicate traces');
});

test('a crash without per-test outcomes keeps only a bounded triage sample', t => {
  const { directory, output, names } = workspace(t, 51);
  const copied = publishTraces({ traceDirectory: directory, output, outcomes: [], status: 1 });
  assert.equal(copied.length, MAX_UNATTRIBUTED_TRACES);
  assert.deepEqual(copied, names.slice(-MAX_UNATTRIBUTED_TRACES).reverse(), 'newest traces are kept first');
  assert.deepEqual(published(output).length, MAX_UNATTRIBUTED_TRACES);
});

test('a timeout without outcomes keeps at most the bounded sample', t => {
  const { directory, output } = workspace(t, 5);
  const copied = publishTraces({ traceDirectory: directory, output, outcomes: [], error: new Error('ETIMEDOUT') });
  assert.equal(copied.length, MAX_UNATTRIBUTED_TRACES);
  assert.ok(copied.length < 5, 'a crash must not publish every trace');
});

test('selection is empty for a finished green run even when traces exist', () => {
  const available = [{ name: 'workbench-0000000000000000.zip', modified: 1 }];
  assert.deepEqual(selectTraceNames({ outcomes: [SCENARIO('only scenario')], status: 0, available }), []);
});

test('the scratch trace directory is removed after publishing', t => {
  const { directory, output } = workspace(t, 2);
  publishTraces({ traceDirectory: directory, output, outcomes: [], status: 0 });
  assert.equal(fs.existsSync(directory), false);
});
