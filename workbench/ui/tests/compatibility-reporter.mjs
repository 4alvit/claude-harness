/** Machine-readable test results, including failures in fixture cleanup hooks. */
import assert from 'node:assert/strict';

/**
 * Linux WebKit's measured full-suite cost needs a bounded five-minute budget.
 * 240 s (measured 2026-10-25) left no headroom once the pool was shared: on
 * 2026-12-12 the 46-scenario suite finished in 211 s, and on 2026-12-13 the
 * same all-passing run was killed by spawnSync at 240.2 s while a Workbench
 * plan job queued 8 minutes for a contended runner. 300 s keeps the outer
 * bound without asserting anything about individual scenarios.
 */
export function acceptanceTimeoutMs(platform, engine) {
  return platform === 'linux' && engine === 'webkit' ? 300_000 : 180_000;
}

function errorText(error) {
  const parts = [], seen = new Set();
  for (let depth = 0; error != null && depth < 4; depth++) {
    if (seen.has(error)) { parts.push('[cyclic cause]'); error = undefined; break; }
    seen.add(error);
    try {
      const text = String(error.stack || error);
      parts.push(text.length > 1900 ? text.slice(0, 1900) + '… [truncated]' : text);
      error = error.cause;
    } catch { parts.push('[unreadable error]'); error = undefined; }
  }
  if (error != null) parts.push('[cause chain truncated]');
  return parts.join('\nCaused by: ').slice(0, 8192);
}

export default async function* reporter(events) {
  for await (const event of events) {
    if (['test:enqueue', 'test:start', 'test:pass', 'test:fail'].includes(event.type)) {
      const duration = event.data.details?.duration_ms;
      yield JSON.stringify({ type: event.type, name: event.data.name,
        nesting: event.data.nesting, file: event.data.file, line: event.data.line, column: event.data.column,
        testNumber: event.data.testNumber, testType: event.data.type || event.data.details?.type,
        skip: Boolean(event.data.skip), todo: Boolean(event.data.todo),
        ...(Number.isFinite(duration) && duration >= 0 && duration <= Number.MAX_SAFE_INTEGER ? { duration_ms: duration } : {}),
        error: errorText(event.data.details?.error) }) + '\n';
    } else if (event.type === 'test:plan') {
      yield JSON.stringify({ type: event.type, nesting: event.data.nesting, count: event.data.count }) + '\n';
    } else if (event.type === 'test:summary') {
      yield JSON.stringify({ type: event.type, file: event.data.file,
        success: event.data.success, counts: event.data.counts }) + '\n';
    } else if (event.type === 'test:stderr' || event.type === 'test:diagnostic') {
      yield JSON.stringify({ type: event.type, message: event.data.message }) + '\n';
    }
  }
}

/** Accept every registered case in this single-file, flat suite, regardless of its size. */
export function completedScenarios(events) {
  const outcomes = events.filter(event => event.type === 'test:pass' || event.type === 'test:fail');
  assert(outcomes.every(event => event.type === 'test:pass' && !event.skip && !event.todo),
    'No failed, skipped or todo UI tests are accepted');
  // With process isolation Node also enqueues the test file itself. It is not a
  // scenario; an empty or crashed file must not stand in for registered tests.
  const isFile = event => event.nesting === 0 && event.name === event.file;
  const queued = events.filter(event => event.type === 'test:enqueue');
  assert.equal(queued.filter(isFile).length, 1, 'Exactly one UI test file must be registered');
  const registered = queued.filter(event => !isFile(event));
  assert(registered.length > 0, 'The UI suite must register browser scenarios');
  assert(registered.every(event => event.testType === 'test'), 'UI scenarios must be tests, not suites');
  const identity = event => {
    assert.equal(event.nesting, 0, 'UI scenarios must remain top-level tests');
    assert(typeof event.name === 'string' && event.name.length > 0, 'A UI scenario needs a name');
    assert(typeof event.file === 'string' && event.file.length > 0 &&
      Number.isInteger(event.line) && event.line > 0 && Number.isInteger(event.column) && event.column > 0,
    'A UI scenario needs its registered source location');
    return JSON.stringify([event.file, event.line, event.column, event.name]);
  };
  const expected = registered.map(identity);
  assert.equal(new Set(expected).size, expected.length, 'Duplicate UI scenario registration');
  assert.equal(new Set(registered.map(event => event.name)).size, expected.length, 'Duplicate UI scenario name');
  for (const [label, actual] of [
    ['started', events.filter(event => event.type === 'test:start')], ['completed', outcomes],
  ]) {
    const identities = actual.map(identity);
    assert.equal(new Set(identities).size, identities.length, `Duplicate ${label} UI scenario`);
    assert.deepEqual([...identities].sort((a, b) => a.localeCompare(b)), [...expected].sort((a, b) => a.localeCompare(b)), `Every registered UI scenario must be ${label}`);
  }
  const plans = events.filter(event => event.type === 'test:plan');
  assert.equal(plans.length, 1, 'One completed top-level UI test plan is required');
  assert.equal(plans[0].nesting, 0, 'The UI test plan must be top-level');
  assert.equal(plans[0].count, registered.length, 'The completed plan must cover every registered UI scenario');
  const planIndex = events.indexOf(plans[0]);
  assert([...registered, ...outcomes].every(event => events.indexOf(event) < planIndex),
    'The UI test plan must follow all scenario outcomes');
  assert.deepEqual(outcomes.map(event => event.testNumber).sort((a, b) => a - b),
    registered.map((_, index) => index + 1), 'UI outcome numbers must cover the entire plan');
  const summaries = events.filter(event => event.type === 'test:summary');
  assert(summaries.every(event => event.success === true), 'UI runner or fixture cleanup failed');
  const cumulative = summaries.filter(event => event.file === undefined);
  assert.equal(cumulative.length, 1, 'The UI runner must emit one cumulative completion summary');
  assert.equal(events.at(-1), cumulative[0], 'The UI runner completion summary must close the event stream');
  const counts = cumulative[0].counts;
  for (const key of ['tests', 'passed', 'topLevel']) {
    assert.equal(counts?.[key], registered.length, `Runner ${key} must match registered UI scenarios`);
  }
  for (const key of ['failed', 'cancelled', 'skipped', 'todo', 'suites']) {
    assert.equal(counts?.[key], 0, `Runner ${key} must be zero`);
  }
  return outcomes.map(event => event.name);
}
