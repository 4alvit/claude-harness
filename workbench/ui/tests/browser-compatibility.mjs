/** Run the existing built-UI suite and bind successful results to the shared runtime. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { acceptanceTimeoutMs, completedScenarios } from './compatibility-reporter.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(process.env.CI_BROWSER_DIAGNOSTICS || '.compatibility/workbench');
const evidence = path.resolve(process.env.CI_BROWSER_EVIDENCE || path.join(output, 'result.json'));
fs.mkdirSync(output, { recursive: true });
fs.rmSync(evidence, { force: true });
const probe = path.join(output, 'workbench-browser.json');
fs.rmSync(probe, { force: true });
const timeout = acceptanceTimeoutMs(process.platform, process.env.CI_BROWSER_ENGINE || 'chromium');
const started = performance.now();
const test = spawnSync(process.execPath, ['--test', '--test-reporter=' + fileURLToPath(new URL('./compatibility-reporter.mjs', import.meta.url)),
  fileURLToPath(new URL('./result-panels.mjs', import.meta.url))], {
  cwd: root, env: { ...process.env, CI_BROWSER_DIAGNOSTICS: output, WORKBENCH_BROWSER_PROBE: probe },
  encoding: 'utf8', timeout, maxBuffer: 10 * 1024 * 1024,
});
fs.writeFileSync(path.join(output, 'test-timing.json'), JSON.stringify({
  timeout_ms: timeout, duration_ms: Math.round(performance.now() - started),
}) + '\n');
fs.writeFileSync(path.join(output, 'test-events.jsonl'), test.stdout || '');
fs.writeFileSync(path.join(output, 'test-stderr.txt'), test.stderr || '');
const events = (test.stdout || '').split('\n').filter(Boolean).map(line => JSON.parse(line));
const outcomes = events.filter(event => event.type === 'test:pass' || event.type === 'test:fail');
for (const event of outcomes) console.log(`${event.type === 'test:pass' ? 'PASS' : 'FAIL'} ${event.name}${event.error ? ': ' + event.error : ''}`);
if (test.status !== 0) for (const event of events.filter(event => event.message)) console.error(event.message);
assert.equal(test.error, undefined, 'The UI test process must complete within its deadline');
assert.equal(test.status, 0, test.stderr || 'The UI suite or fixture cleanup failed');
const scenarios = completedScenarios(events);
const actual = JSON.parse(fs.readFileSync(probe, 'utf8'));
const runtimeFile = path.join(output, 'runtime.json');
const runtime = fs.existsSync(runtimeFile) ? JSON.parse(fs.readFileSync(runtimeFile, 'utf8')) : {
  schema: 1, target: 'local', sourceSha: process.env.GITHUB_SHA || 'local', runId: 'local', runAttempt: '1', ...actual,
};
for (const key of ['engine', 'browserVersion', 'channel', 'playwrightVersion', 'platform']) assert.equal(actual[key], runtime[key], `Runtime ${key} differs from actual browser`);
fs.writeFileSync(evidence, JSON.stringify({ ...runtime, applicationFiles: actual.applicationFiles,
  testsPassed: scenarios.length, testsFailed: 0, scenarios }, null, 2) + '\n');
