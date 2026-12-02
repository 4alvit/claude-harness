/**
 * Publish Playwright traces for failed scenarios only.
 *
 * The suite writes one trace per scenario into a scratch directory outside the
 * published evidence directory. Nothing is copied for a green run, and a failed
 * run publishes one trace per failed scenario, so an artifact stays small enough
 * for the account's shared artifact quota.
 */
import fs from 'node:fs';
import path from 'node:path';
import { traceName } from './traces.mjs';

/** Traces kept when the suite died without reporting per-test outcomes. */
export const MAX_UNATTRIBUTED_TRACES = 3;

/**
 * Trace file names to publish.
 *
 * A finished suite publishes exactly the traces of its failed scenarios. A suite
 * that crashed without per-test outcomes publishes a bounded triage sample.
 */
export function selectTraceNames({ outcomes = [], status = 0, error, available = [] } = {}) {
  const failed = [...new Set(outcomes.filter(event => event.type === 'test:fail').map(event => traceName(event.name)))];
  if (failed.length) return failed;
  if (error || status !== 0) {
    return [...available].sort((left, right) => right.modified - left.modified)
      .slice(0, MAX_UNATTRIBUTED_TRACES).map(entry => entry.name);
  }
  return [];
}

/** Copy the selected traces into `<output>/traces` and drop the scratch directory. */
export function publishTraces({ traceDirectory, output, outcomes, status, error }) {
  const available = fs.existsSync(traceDirectory)
    ? fs.readdirSync(traceDirectory).filter(name => name.endsWith('.zip'))
      .map(name => ({ name, modified: fs.statSync(path.join(traceDirectory, name)).mtimeMs }))
    : [];
  const published = [];
  for (const name of selectTraceNames({ outcomes, status, error, available })) {
    const source = path.join(traceDirectory, name);
    if (!fs.existsSync(source)) continue;
    fs.mkdirSync(path.join(output, 'traces'), { recursive: true, mode: 0o700 });
    fs.copyFileSync(source, path.join(output, 'traces', name));
    published.push(name);
  }
  fs.rmSync(traceDirectory, { recursive: true, force: true });
  return published;
}
