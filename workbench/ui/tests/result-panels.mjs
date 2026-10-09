/** Real browser acceptance against an isolated loopback fixture; no models or production state. */
import assert from 'node:assert/strict';
import { before, after, test } from 'node:test';
import fs from 'node:fs/promises';
import path from 'node:path';
import http from 'node:http';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const runtime = process.env.HEADLESS_PLAYWRIGHT_ROOT || fileURLToPath(new URL('../../../headless/node_modules/playwright/', import.meta.url));
const { chromium } = createRequire(path.join(runtime, 'package.json'))(runtime);
const manifest = JSON.parse(await fs.readFile(path.join(root, 'dist/asset-manifest.json')));
const allowedAssets = new Set(['index.html', ...manifest.assets]);
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==', 'base64');
let browser;
before(async () => { browser = await chromium.launch({ headless: true }); });
after(async () => { await browser?.close(); });

async function fixture(t) {
  const requests = [], errors = [], held = new Map();
  const jobs = ['a', 'b', 'running', 'uncertain'].map((id) => ({ id: `job-${id}`, project_id: 'workspace', provider_id: 'fcc',
    task: `Task ${id.toUpperCase()}`, status: ['running', 'uncertain'].includes(id) ? id : 'completed',
    output: `RAW-${id.toUpperCase()}`, created_at: '2026-10-09T12:00:00Z', exit_code: 0 }));
  const state = { authenticated: true, failResult: false, failArtifact: false, jobs, requests, held, errors };
  const files = [
    { id: 'note', name: 'notes.txt', media_type: 'text/plain', preview_kind: 'text', body: 'TEXT-A <img src=x onerror="window.unsafe=true">' },
    { id: 'image', name: 'proof.png', media_type: 'image/png', preview_kind: 'image', body: png },
    { id: 'html', name: 'unsafe.html', media_type: 'text/html', preview_kind: 'download', body: '<script>window.unsafe=true</script>' },
    { id: 'svg', name: 'drawing.svg', media_type: 'image/svg+xml', preview_kind: 'download', body: '<svg xmlns="http://www.w3.org/2000/svg" onload="window.unsafe=true"/>' },
  ];
  const send = (response, payload, status = 200) => { response.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); response.end(JSON.stringify(payload)); };
  const result = (job) => ({ job_id: job.id, status: job.status, report_source: 'fixture', independently_accepted: job.status === 'accepted',
    notices: ['Fixture evidence only.'], artifacts_truncated: false,
    report: job.id === 'job-running' ? null : { outcome: 'succeeded', summary: `REPORT-${job.id} <script>window.unsafe=true</script>`, evidence: ['Observed fixture output'], changes: ['Prepared example artifact'], blockers: [] },
    artifacts: job.id === 'job-a' ? files.map(({ body, ...file }) => ({ ...file, bytes: Buffer.byteLength(body), sha256: 'a'.repeat(64) })) : [] });
  const respond = async (request, response) => {
    const url = new URL(request.url, 'http://fixture'); requests.push(url.pathname);
    if (url.pathname === '/api/login') { state.authenticated = true; return send(response, { ok: true }); }
    if (url.pathname.startsWith('/api/') && !state.authenticated) return send(response, { error: 'Session expired' }, 401);
    if (url.pathname === '/api/state') return send(response, { csrf_token: 'fixture-csrf', projects: [{ id: 'workspace', name: 'Fixture workspace', path: '/fixture', isolation: 'host' }],
      providers: [{ id: 'fcc', name: 'FCC', available: true, cost_class: 'fixture' }], jobs, terminals: [], commands: [], plans: [], environments: [], environment_capability: { available: false } });
    if (url.pathname === '/api/access') return send(response, { sessions: [] });
    const match = url.pathname.match(/^\/api\/jobs\/([^/]+)(?:\/(result|cancel|accept|resolve|artifacts)(?:\/([^/]+))?)?$/);
    if (match) {
      const job = jobs.find((item) => item.id === match[1]); if (!job) return send(response, { error: 'Missing job' }, 404);
      const key = `${match[2] || 'detail'}:${match[1]}${match[3] ? ':' + match[3] : ''}`;
      const complete = (status) => {
        if (status) return send(response, { error: 'Session expired' }, status);
        if (match[2] === 'result') return send(response, state.failResult ? { error: 'Result fixture temporarily unavailable' } : result(job), state.failResult ? 503 : 200);
        if (match[2] === 'artifacts') {
          const file = files.find((item) => item.id === match[3]);
          if (!file || state.failArtifact) return send(response, { error: 'Artifact fixture unavailable' }, 404);
          response.writeHead(200, { 'Content-Type': file.media_type, 'Content-Disposition': `attachment; filename="${file.name}"` }); return response.end(file.body);
        }
        return send(response, job);
      };
      if (held.has(key)) { held.set(key, complete); return; }
      if (request.method === 'POST') {
        assert.equal(request.headers['x-csrf-token'], 'fixture-csrf');
        job.status = match[2] === 'accept' ? 'accepted' : match[2] === 'cancel' ? 'cancelled' : 'resolved_uncertain';
      }
      return complete();
    }
    const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    if (!allowedAssets.has(asset)) { response.writeHead(404); return response.end(); }
    response.writeHead(200, { 'Content-Type': asset.endsWith('.js') ? 'text/javascript' : asset.endsWith('.css') ? 'text/css' : 'text/html',
      'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'" });
    response.end(await fs.readFile(path.join(root, 'dist', asset)));
  };
  const server = http.createServer((request, response) => respond(request, response).catch((error) => { errors.push(error.message); if (!response.headersSent) response.writeHead(500); response.end(); }));
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`, context = await browser.newContext({ viewport: { width: 1280, height: 950 } });
  await context.route('**/*', (route) => route.request().url().startsWith(origin + '/') ? route.continue() : route.abort());
  const page = await context.newPage(); page.on('pageerror', (error) => errors.push(error.message));
  t.after(async () => { await context.close(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); assert.deepEqual(errors, []); });
  await page.goto(origin); await page.waitForSelector('#app:not([hidden])');
  const open = async (name) => { await page.getByRole('button', { name: `Needs review: Task ${name}`, exact: true }).click(); await page.waitForSelector('#job-detail-dialog[open]'); };
  const close = async () => { await page.locator('#job-detail-dialog [data-close]').first().click(); await page.waitForSelector('#job-detail-dialog[open]', { state: 'detached' }); };
  const release = async (key, status) => {
    for (let retry = 0; typeof held.get(key) !== 'function' && retry < 100; retry++) await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(typeof held.get(key), 'function'); const done = held.get(key); held.delete(key); done(status);
  };
  const screenshot = async (name) => { if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) { await fs.mkdir(process.env.WORKBENCH_UI_TEST_ARTIFACTS, { recursive: true, mode: 0o700 }); await page.locator('#job-detail-dialog').evaluate((node) => { node.scrollTop = 0; }); await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, name) }); } };
  return { ...state, state, page, open, close, release, result, screenshot };
}

test('result code stays lazy; reports, inert text, images, downloads and raw output work', async (t) => {
  const f = await fixture(t), { page } = f;
  assert.equal(f.requests.some((name) => name.includes('job-detail') || name.startsWith('/api/jobs/')), false);
  await f.open('A'); await page.getByText('REPORT-job-a', { exact: false }).waitFor();
  assert.ok(f.requests.some((name) => /job-detail-.*\.js$/.test(name))); assert.ok(f.requests.includes('/job-detail.css'));
  assert.equal(await page.locator('#job-result-panel script').count(), 0);
  await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).click(); await page.getByText('TEXT-A', { exact: false }).waitFor();
  assert.equal(await page.locator('.result-preview img').count(), 0);
  await page.getByRole('button', { name: 'Preview proof.png', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.result-image')?.naturalWidth === 1);
  assert.equal(await page.getByRole('button', { name: 'Preview unsafe.html', exact: true }).count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Preview drawing.svg', exact: true }).count(), 0);
  const download = page.waitForEvent('download'); await page.getByRole('button', { name: 'Download unsafe.html', exact: true }).click();
  assert.equal((await download).suggestedFilename(), 'unsafe.html'); assert.equal(await page.evaluate(() => window.unsafe), undefined);
  await page.locator('#job-raw-details > summary').click(); assert.equal(await page.locator('#job-detail-output').textContent(), 'RAW-A');
  await f.screenshot('results-desktop.png');
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.locator('#job-detail-dialog').evaluate((node) => node.scrollWidth <= node.clientWidth + 1), true);
  await f.screenshot('results-mobile.png');
  await page.keyboard.press('Escape'); await page.waitForSelector('#job-detail-dialog[open]', { state: 'detached' });
});

test('late report and artifact responses cannot overwrite a different job', async (t) => {
  const f = await fixture(t), { page } = f;
  f.held.set('result:job-a', null); await f.open('A');
  await page.waitForFunction(() => document.querySelector('#job-detail-output').textContent === 'RAW-A');
  await f.close(); await f.open('B'); await page.getByText('REPORT-job-b', { exact: false }).waitFor();
  await f.release('result:job-a'); await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('#job-result-panel').textContent().then((text) => text.includes('REPORT-job-a')), false);
  await f.close(); await f.open('A'); await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).waitFor();
  f.held.set('artifacts:job-a:note', null); await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).click();
  await f.close(); await f.open('B'); await f.release('artifacts:job-a:note'); await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('#job-result-panel').textContent().then((text) => text.includes('TEXT-A')), false);
});

test('session expiry clears private results; an old 401 cannot sign out a new session', async (t) => {
  const f = await fixture(t), { page } = f;
  await f.open('A'); await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).waitFor();
  f.held.set('artifacts:job-a:note', null); await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).click();
  await f.close(); f.state.authenticated = false; await page.locator('#open-access').click(); await page.waitForSelector('#login-screen:not([hidden])');
  assert.equal(await page.locator('#job-result-panel').textContent(), ''); assert.equal(await page.locator('#job-detail-output').textContent(), '');
  await page.locator('#login-token').fill('fixture-only'); await page.locator('#login-form [type=submit]').click(); await page.waitForSelector('#app:not([hidden])');
  await f.open('B'); await page.getByText('REPORT-job-b', { exact: false }).waitFor(); await f.release('artifacts:job-a:note', 401);
  await page.waitForLoadState('networkidle'); assert.equal(await page.locator('#app').isVisible(), true); assert.equal(await page.locator('#job-detail-dialog').isVisible(), true);
});

test('result and artifact failures preserve raw output and explicit acceptance/cancel/resolve', async (t) => {
  const f = await fixture(t), { page } = f; f.state.failResult = true;
  await f.open('A'); await page.getByText('Report and artifacts unavailable.', { exact: false }).waitFor();
  await page.locator('#job-raw-details > summary').click(); assert.equal(await page.locator('#job-detail-output').textContent(), 'RAW-A');
  f.state.failResult = false; await f.close(); await f.open('A'); await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).waitFor();
  f.state.failArtifact = true; await page.getByRole('button', { name: 'Preview notes.txt', exact: true }).click(); await page.locator('.result-preview').getByText('Artifact fixture unavailable').waitFor();
  await page.locator('#job-accept').click(); await page.getByText('Accepted by owner', { exact: true }).waitFor();
  assert.equal(f.jobs.find((job) => job.id === 'job-a').status, 'accepted');
  await f.close(); await page.getByRole('button', { name: 'Running: Task RUNNING', exact: true }).click();
  await page.getByText('No structured report is available.', { exact: false }).waitFor(); await page.locator('#job-cancel').click();
  await page.locator('#job-detail-meta').getByText('Cancelled', { exact: true }).waitFor(); await f.close();
  await page.getByRole('button', { name: 'Needs inspection: Task UNCERTAIN', exact: true }).click(); await page.locator('#job-resolve').click();
  await page.locator('#resolve-note').fill('Verified fixture process and changes.'); await page.locator('#resolve-form [type=submit]').click();
  await page.waitForSelector('#resolve-dialog[open]', { state: 'detached' }); assert.equal(f.jobs.find((job) => job.id === 'job-uncertain').status, 'resolved_uncertain');
});
