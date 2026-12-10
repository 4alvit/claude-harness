import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';
import vm from 'node:vm';
import reporter, { acceptanceTimeoutMs, completedScenarios } from './compatibility-reporter.mjs';

const file = '/fixture/result-panels.mjs';
const caseEvent = (type, index) => ({ type, name: `scenario ${index}`, nesting: 0, file,
  line: 10, column: 1, testType: 'test', testNumber: index, skip: false, todo: false, error: '' });
function passing(count = 3) {
  const cases = Array.from({ length: count }, (_, index) => index + 1);
  return [
    { type: 'test:enqueue', name: file, file, nesting: 0, line: 1, column: 1, testType: 'test' },
    ...cases.map(index => caseEvent('test:enqueue', index)),
    ...cases.flatMap(index => [caseEvent('test:start', index), caseEvent('test:pass', index)]),
    { type: 'test:plan', nesting: 0, count },
    { type: 'test:summary', success: true, counts: {
      tests: count, passed: count, topLevel: count, failed: 0, cancelled: 0, skipped: 0, todo: 0, suites: 0,
    } },
  ];
}
const matching = (events, type) => events.filter(event => event.type === type);

test('the browser entrypoint keeps Windows reporter URLs separate from native test paths', () => {
  const source = fs.readFileSync(new URL('./browser-compatibility.mjs', import.meta.url), 'utf8');
  const argv = source.match(/spawnSync\(process\.execPath, (\[[\s\S]*?\]), \{/)[1];
  const args = vm.runInNewContext(argv.replaceAll('import.meta.url', 'entryURL'), {
    URL, entryURL: 'file:///D:/Harness%20checkout/workbench/ui/tests/browser-compatibility.mjs',
    fileURLToPath: value => fileURLToPath(value, { windows: true }),
  });
  assert.deepEqual(Array.from(args), [
    '--test', '--test-reporter=file:///D:/Harness%20checkout/workbench/ui/tests/compatibility-reporter.mjs',
    String.raw`D:\Harness checkout\workbench\ui\tests\result-panels.mjs`,
  ]);
});

test('the real Node runner loads a reporter file URL containing spaces', () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'harness reporter space-'));
  try {
    const reporterPath = path.join(directory, 'compatibility reporter.mjs');
    const fixture = path.join(directory, 'fixture with spaces.mjs');
    fs.copyFileSync(new URL('./compatibility-reporter.mjs', import.meta.url), reporterPath);
    fs.writeFileSync(fixture, "import { test } from 'node:test'; test('portable reporter', () => {});");
    const env = { ...process.env };
    delete env.NODE_TEST_CONTEXT;
    const result = spawnSync(process.execPath, ['--test', `--test-reporter=${pathToFileURL(reporterPath).href}`, fixture],
      { encoding: 'utf8', timeout: 10_000, env });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 0, result.stderr);
    const events = result.stdout.trim().split('\n').map(line => JSON.parse(line));
    assert.deepEqual(completedScenarios(events), ['portable reporter']);
  } finally { fs.rmSync(directory, { recursive: true, force: true }); }
});

test('only Linux WebKit gets the measured four-minute whole-suite budget', () => {
  assert.equal(acceptanceTimeoutMs('linux', 'webkit'), 240_000);
  const ordinaryTargets = [
    ['linux', 'chromium'], ['linux', 'firefox'], ['linux', undefined],
    ['darwin', 'webkit'], ['win32', 'webkit'], [undefined, 'webkit'],
    ['darwin', 'chromium'], ['win32', 'firefox'], [undefined, undefined],
  ];
  for (const [platform, engine] of ordinaryTargets) {
    assert.equal(acceptanceTimeoutMs(platform, engine), 180_000);
  }
});

test('the completed runner plan accepts all registered cases as the suite grows', () => {
  for (const count of [1, 20, 34, 41, 43]) {
    assert.deepEqual(completedScenarios(passing(count)), Array.from({ length: count }, (_, i) => `scenario ${i + 1}`));
  }
});

test('truncated streams, missing outcomes and missing starts cannot pass', () => {
  const events = passing();
  for (let length = 0; length < events.length; length++) assert.throws(() => completedScenarios(events.slice(0, length)));
  for (const type of ['test:enqueue', 'test:start', 'test:pass']) {
    const incomplete = passing();
    incomplete.splice(incomplete.findIndex(event => event.type === type && event.name === 'scenario 2'), 1);
    assert.throws(() => completedScenarios(incomplete));
  }
});

test('a smaller successful plan cannot hide a registered case that never ran', () => {
  const events = passing(2);
  events.splice(1, 0, caseEvent('test:enqueue', 3));
  assert.throws(() => completedScenarios(events), /Every registered UI scenario/);
});

test('same-sized substituted or duplicated outcomes cannot hide a missing identity', () => {
  for (const changes of [{ name: 'other' }, { file: '/other.mjs' }, { line: 11 }, { column: 2 }, { nesting: 1 }]) {
    const events = passing();
    Object.assign(matching(events, 'test:pass')[1], changes);
    assert.throws(() => completedScenarios(events));
  }
  const events = passing();
  Object.assign(matching(events, 'test:pass')[1], matching(events, 'test:pass')[0]);
  assert.throws(() => completedScenarios(events), /Duplicate completed/);
});

test('duplicate registration, names, starts or outcome numbers are rejected', () => {
  for (const type of ['test:enqueue', 'test:start']) {
    const events = passing();
    const duplicate = matching(events, type).find(event => event.name === 'scenario 1');
    events.splice(1, 0, { ...duplicate });
    assert.throws(() => completedScenarios(events), /Duplicate/);
  }
  const duplicateName = passing();
  Object.assign(matching(duplicateName, 'test:enqueue')[2], { name: 'scenario 1', line: 11 });
  assert.throws(() => completedScenarios(duplicateName), /Duplicate UI scenario name/);
  const duplicateNumber = passing();
  matching(duplicateNumber, 'test:pass')[1].testNumber = 1;
  assert.throws(() => completedScenarios(duplicateNumber), /outcome numbers/);
});

test('failures, skipped tests, todo tests and late cleanup failures cannot pass', () => {
  for (const changes of [{ type: 'test:fail' }, { skip: true }, { todo: true }]) {
    const events = passing();
    Object.assign(matching(events, 'test:pass')[0], changes);
    assert.throws(() => completedScenarios(events), /No failed, skipped or todo/);
  }
  const cleanup = passing();
  cleanup.splice(-2, 0, { ...caseEvent('test:fail', 4), name: file, error: 'after hook failed' });
  assert.throws(() => completedScenarios(cleanup), /No failed, skipped or todo/);
});

test('missing, duplicate, mismatched, premature and nested plans cannot pass', () => {
  for (const change of ['missing', 'duplicate', 'premature', 0, 2, 4, '3', 'nested']) {
    const events = passing(), plan = matching(events, 'test:plan')[0];
    if (change === 'missing') events.splice(events.indexOf(plan), 1);
    else if (change === 'duplicate') events.splice(-1, 0, { ...plan });
    else if (change === 'premature') { events.splice(events.indexOf(plan), 1); events.unshift(plan); }
    else if (change === 'nested') plan.nesting = 1;
    else plan.count = change;
    assert.throws(() => completedScenarios(events));
  }
});

test('runner summaries must agree and finish successfully without skipped or cancelled work', () => {
  for (const key of ['tests', 'passed', 'topLevel', 'failed', 'cancelled', 'skipped', 'todo', 'suites']) {
    const events = passing();
    events.at(-1).counts[key]++;
    assert.throws(() => completedScenarios(events), /Runner/);
  }
  for (const change of ['unsuccessful', 'duplicate', 'per-file-only', 'late-event']) {
    const events = passing(), summary = events.at(-1);
    if (change === 'unsuccessful') summary.success = false;
    else if (change === 'duplicate') events.push({ ...summary });
    else if (change === 'per-file-only') summary.file = file;
    else events.push(caseEvent('test:pass', 4));
    assert.throws(() => completedScenarios(events));
  }
});

test('empty files and nested suites cannot stand in for flat browser scenarios', () => {
  assert.throws(() => completedScenarios(passing(0)), /must register browser scenarios/);
  const suite = passing();
  matching(suite, 'test:enqueue')[1].testType = 'suite';
  assert.throws(() => completedScenarios(suite), /must be tests/);
});

test('reporter preserves the plan, identities, result flags, summaries and cleanup stack', async () => {
  const raw = [
    { type: 'test:enqueue', data: { name: 'same line', nesting: 0, file, line: 7, column: 8, type: 'test' } },
    { type: 'test:fail', data: { name: file, nesting: 0, file, line: 30, column: 1, testNumber: 2,
      skip: 'reason', todo: 'later', details: { error: new Error('cleanup'), duration_ms: 12.5 } } },
    { type: 'test:plan', data: { count: 2, nesting: 0 } },
    { type: 'test:summary', data: { success: false, counts: { failed: 1 } } },
    { type: 'test:stderr', data: { message: 'fixture error' } },
  ];
  const events = [];
  for await (const line of reporter(raw)) events.push(JSON.parse(line));
  assert.equal(events.length, raw.length);
  assert.deepEqual(events[0], { type: 'test:enqueue', name: 'same line', nesting: 0, file, line: 7, column: 8,
    testType: 'test', skip: false, todo: false, error: '' });
  assert.match(events[1].error, /Error: cleanup/);
  assert.equal(events[1].skip, true);
  assert.equal(events[1].todo, true);
  assert.equal(events[1].duration_ms, 12.5);
  assert.deepEqual(events[2], { type: 'test:plan', count: 2, nesting: 0 });
  assert.deepEqual(events[3], { type: 'test:summary', success: false, counts: { failed: 1 } });
  assert.equal(events[4].message, 'fixture error');
});

test('invalid duration diagnostics cannot add unbounded or misleading timing fields', async () => {
  for (const duration_ms of [undefined, null, -1, NaN, Infinity, '12', Number.MAX_SAFE_INTEGER + 1]) {
    const raw = [{ type: 'test:pass', data: { name: 'fixture', details: { duration_ms } } }];
    for await (const line of reporter(raw)) assert.equal(Object.hasOwn(JSON.parse(line), 'duration_ms'), false);
  }
});

test('reporter retains bounded nested causes without looping on cyclic errors', async () => {
  const leaf = new Error('Original fixture cleanup detail');
  const outer = new Error('failed running after hook', { cause: leaf });
  const render = async (error) => {
    const events = [];
    for await (const line of reporter([{ type: 'test:fail', data: { details: { error } } }])) events.push(JSON.parse(line));
    return events[0].error;
  };
  assert.match(await render(outer), /Original fixture cleanup detail/);
  leaf.cause = outer;
  const cyclic = await render(outer);
  assert.match(cyclic, /cyclic cause/i);
  assert(cyclic.length <= 8192);
  let deep = new Error('Beyond retained cause depth');
  for (let index = 0; index < 20; index++) deep = new Error('x'.repeat(10000), { cause: deep });
  const bounded = await render(deep);
  assert(bounded.length <= 8192);
  assert(!bounded.includes('Beyond retained cause depth'));
});

test('a real per-test after hook retains its original failure cause and remains rejected', () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'harness-hook-cause-'));
  try {
    const fixture = path.join(directory, 'fixture.mjs');
    const reporterURL = new URL('./compatibility-reporter.mjs', import.meta.url).href;
    fs.writeFileSync(fixture, `import { test } from 'node:test';
      test('fixture assertion passes', (t) => {
        t.after(() => { throw new Error('Original per-test teardown failure'); });
      });`);
    const env = { ...process.env };
    delete env.NODE_TEST_CONTEXT;
    const result = spawnSync(process.execPath, ['--test', `--test-reporter=${reporterURL}`, fixture],
      { encoding: 'utf8', timeout: 10_000, env });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 1, result.stderr);
    const events = result.stdout.trim().split('\n').map(line => JSON.parse(line));
    const failure = events.find(event => event.type === 'test:fail');
    assert.match(failure.error, /failed running after hook/);
    assert.match(failure.error, /Original per-test teardown failure/);
    assert.throws(() => completedScenarios(events), /No failed, skipped or todo/);
  } finally { fs.rmSync(directory, { recursive: true, force: true }); }
});

test('the real Node runner emits accepted dynamic plans and rejected after-hook failures', () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'harness-browser-reporter-'));
  try {
    const fixture = path.join(directory, 'fixture.mjs');
    const reporterURL = new URL('./compatibility-reporter.mjs', import.meta.url).href;
    const env = { ...process.env };
    delete env.NODE_TEST_CONTEXT; // The fixture needs its own isolated runner, not this test's child context.
    for (const cleanupFailure of [false, true]) {
      fs.writeFileSync(fixture, `import {test, after} from 'node:test';
        for (const n of [1, 2, 3]) test('dynamic ' + n, () => {});
        ${cleanupFailure ? "after(() => { throw new Error('fixture cleanup failed'); });" : ''}`);
      const result = spawnSync(process.execPath, ['--test', `--test-reporter=${reporterURL}`, fixture],
        { encoding: 'utf8', timeout: 10_000, env });
      assert.equal(result.error, undefined);
      assert.equal(result.status, cleanupFailure ? 1 : 0, result.stderr);
      const events = result.stdout.trim().split('\n').map(line => JSON.parse(line));
      assert(events.filter(event => event.type === 'test:pass').every(event =>
        Number.isFinite(event.duration_ms) && event.duration_ms >= 0));
      if (cleanupFailure) assert.throws(() => completedScenarios(events), /No failed, skipped or todo/);
      else assert.deepEqual(completedScenarios(events), ['dynamic 1', 'dynamic 2', 'dynamic 3']);
    }
  } finally { fs.rmSync(directory, { recursive: true, force: true }); }
});
