/** Real browser acceptance against an isolated loopback fixture; no models or production state. */
import assert from 'node:assert/strict';
import { before, after, test } from 'node:test';
import fs from 'node:fs/promises';
import path from 'node:path';
import http from 'node:http';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { traceName } from './traces.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const runtime = process.env.CI_PLAYWRIGHT_MODULE || process.env.HEADLESS_PLAYWRIGHT_ROOT || fileURLToPath(new URL('../../../headless/node_modules/playwright/', import.meta.url));
const playwright = createRequire(path.join(runtime, 'package.json'))(runtime);
const engine = process.env.CI_BROWSER_ENGINE || 'chromium';
const channel = process.env.CI_BROWSER_CHANNEL || '';
const manifest = JSON.parse(await fs.readFile(path.join(root, 'dist/asset-manifest.json')));
const assets = new Map();
for (const name of new Set(['index.html', ...manifest.assets])) {
  assert.equal(path.basename(name), name, 'Built asset names must be flat');
  assert(!name.includes('\\') && !name.includes(':') && !['.', '..'].includes(name));
  const source = path.join(root, 'dist', name), info = await fs.lstat(source);
  assert(info.isFile() && !info.isSymbolicLink());
  assets.set(name, await fs.readFile(source));
}
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==', 'base64');
let browser;
before(async () => {
  assert(['chromium', 'firefox', 'webkit'].includes(engine));
  browser = await playwright[engine].launch({ headless: true, ...(channel ? { channel } : {}) });
  if (process.env.WORKBENCH_BROWSER_PROBE) await fs.writeFile(process.env.WORKBENCH_BROWSER_PROBE, JSON.stringify({
    engine: browser.browserType().name(), browserVersion: browser.version(), channel,
    playwrightVersion: createRequire(import.meta.url)(path.join(runtime, 'package.json')).version,
    platform: process.platform,
    applicationFiles: Object.fromEntries([...assets].map(([name, bytes]) => [name, createHash('sha256').update(bytes).digest('hex')])),
  }));
});
after(async () => { await browser?.close(); });

async function fixture(t, setup = {}) {
  const requests = [], errors = [], held = new Map(), mutations = [];
  const jobs = setup.jobs || ['a', 'b', 'running', 'uncertain'].map((id) => ({ id: `job-${id}`, project_id: 'workspace', provider_id: 'fcc',
    task: `Task ${id.toUpperCase()}`, status: ['running', 'uncertain'].includes(id) ? id : 'completed',
    output: `RAW-${id.toUpperCase()}`, created_at: '2026-10-09T12:00:00Z', exit_code: 0 }));
  const state = { authenticated: true, cancelledStateReads: 0, failResult: false, failArtifact: false, failDetail: false, failState: false, statePayload: null, jobs, requests, held, errors, mutations,
    projects: setup.projects || [{ id: 'workspace', name: setup.projectName || 'Fixture workspace', path: '/fixture', isolation: 'host' }],
    providers: setup.providers || [{ id: 'fcc', name: 'FCC', available: true, cost_class: 'fixture' }], plans: setup.plans || [],
    prRepair: setup.prRepair || null, failPrRepair: false, failPrRepairSession: false,
    comparisons: [], deliveries: [], comparisonRequests: [], failNextComparisonResponse: false };
  const files = [
    { id: 'note', name: 'notes.txt', media_type: 'text/plain', preview_kind: 'text', body: 'TEXT-A <img src=x onerror="window.unsafe=true">' },
    { id: 'image', name: 'proof.png', media_type: 'image/png', preview_kind: 'image', body: png },
    { id: 'html', name: 'unsafe.html', media_type: 'text/html', preview_kind: 'download', body: '<script>window.unsafe=true</script>' },
    { id: 'svg', name: 'drawing.svg', media_type: 'image/svg+xml', preview_kind: 'download', body: '<svg xmlns="http://www.w3.org/2000/svg" onload="window.unsafe=true"/>' },
  ];
  const send = (response, payload, status = 200) => { response.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); response.end(JSON.stringify(payload)); };
  const result = (job) => ({ job_id: job.id, status: job.status, report_source: 'fixture', independently_accepted: job.status === 'accepted',
    notices: ['Fixture evidence only.'], artifacts_truncated: false,
    report: job.id === 'job-running' ? null : { outcome: 'succeeded', summary: setup.reportSummary || `REPORT-${job.id} <script>window.unsafe=true</script>`, evidence: ['Observed fixture output'], changes: ['Prepared example artifact'], blockers: [] },
    artifacts: job.id === 'job-a' ? files.map(({ body, ...file }) => ({ ...file, bytes: Buffer.byteLength(body), sha256: 'a'.repeat(64) })) : [] });
  const respond = async (request, response) => {
    const url = new URL(request.url, 'http://fixture'); requests.push(url.pathname);
    if (request.method === 'POST') mutations.push(url.pathname);
    if (url.pathname === '/api/login') { state.authenticated = true; return send(response, { ok: true }); }
    if (url.pathname.startsWith('/api/') && !state.authenticated) return send(response, { error: 'Session expired' }, 401);
    const body = async () => { let text = ''; for await (const chunk of request) text += chunk; return JSON.parse(text); };
    if (url.pathname === '/api/jobs' && request.method === 'POST') {
      assert.equal(request.headers['x-csrf-token'], 'fixture-csrf');
      const data = await body(), job = { ...data, id: 'job-followup', status: 'completed', output: 'Background evidence' };
      jobs.push(job);
      if (data.origin_job_id) state.deliveries.push({ id: 'delivery-one', origin_job_id: data.origin_job_id, child_job_id: job.id,
        summary: 'Background job completed. Review its evidence.', current_status: 'completed', acknowledged_at: null });
      return send(response, job, 201);
    }
    if (/^\/api\/jobs\/[^/]+\/deliveries$/.test(url.pathname)) return send(response, state.deliveries.filter((row) => row.origin_job_id === url.pathname.split('/')[3]));
    if (url.pathname === '/api/deliveries/delivery-one/acknowledge') {
      assert.equal(request.headers['x-csrf-token'], 'fixture-csrf'); state.deliveries[0].acknowledged_at = 1;
      return send(response, state.deliveries[0]);
    }
    if (url.pathname === '/api/comparisons') {
      if (request.method === 'GET') return send(response, state.comparisons.map(({ id, project_id, criterion, status }) => ({ id, project_id, criterion, status })));
      assert.equal(request.headers['x-csrf-token'], 'fixture-csrf'); const data = await body();
      state.comparisonRequests.push(data);
      const existing = state.comparisons.find((row) => row.key === data.idempotency_key);
      if (existing) return send(response, existing, 201);
      const comparison = { id: 'comparison-one', project_id: 'workspace', task: 'Fixture evaluation', criterion: data.criterion,
        key: data.idempotency_key,
        status: 'awaiting_vote', candidates: ['A', 'B'].map((label) => ({ label, text: `Answer ${label} <img src=x onerror="window.unsafe=true">`,
          checks: [{ name: 'Process completion', status: 'passed' }] })) };
      state.comparisons.push(comparison);
      if (state.failNextComparisonResponse) { state.failNextComparisonResponse = false; return send(response, { error: 'Fixture lost creation response' }, 503); }
      return send(response, comparison, 201);
    }
    if (url.pathname.startsWith('/api/comparisons/')) {
      const comparison = state.comparisons[0];
      if (request.method === 'POST') {
        assert.equal(request.headers['x-csrf-token'], 'fixture-csrf'); comparison.vote = await body(); comparison.status = 'voted';
        comparison.reveal = Object.fromEntries(['A', 'B'].map((label, index) => [label, { job_id: jobs[index].id, provider_id: 'fcc', result_sha256: 'a'.repeat(64) }]));
      }
      return send(response, comparison);
    }
    if (url.pathname === '/api/state') {
      const complete = (status) => status || state.failState
        ? send(response, { error: 'State fixture temporarily unavailable' }, status || 503)
        : send(response, state.statePayload ?? { csrf_token: 'fixture-csrf', projects: state.projects,
          providers: state.providers, jobs, terminals: setup.terminals || [], commands: setup.commands || [], plans: state.plans, captains: [], environments: [], environment_capability: { available: false }, captain_pool: { available: false },
          pr_repair: state.prRepair ? { configured: true } : { configured: false } });
      if (held.has('state')) {
        response.once('close', () => { if (!response.writableEnded) state.cancelledStateReads++; });
        held.set('state', complete); return;
      }
      return complete();
    }
    if (url.pathname.startsWith('/api/plans/')) {
      const plan = state.plans.find((item) => item.id === url.pathname.split('/')[3]);
      const key = `plan:${url.pathname.split('/').slice(3).join(':')}`;
      const complete = (status) => send(response, status ? { error: 'Plan fixture unavailable' } : plan || { error: 'Missing plan' }, status || (plan ? 200 : 404));
      if (held.has(key) && typeof held.get(key) !== 'function') { held.set(key, complete); return; }
      return complete();
    }
    if (url.pathname === '/api/pr-repair/attempts') {
      if (!state.prRepair) return send(response, { error: 'PR repair is not configured' }, 404);
      if (state.failPrRepair) return send(response, { schema_version: 1, untrusted: true, private: true, acceptance_evidence: false,
        attempts: [], notice: 'PR repair session feed is unavailable.' });
      return send(response, { schema_version: 1, untrusted: true, private: true, acceptance_evidence: false,
        attempts: state.prRepair.attempts, notice: null });
    }
    const prRepairSession = url.pathname.match(/^\/api\/pr-repair\/attempts\/([0-9a-f]{32})\/session$/);
    if (prRepairSession) {
      const entry = state.prRepair?.attempts.find((item) => item.task_id === prRepairSession[1]);
      const session = state.prRepair?.sessions?.[prRepairSession[1]];
      if (!entry || !session || state.failPrRepairSession) return send(response, { error: 'PR repair session is unavailable' }, 502);
      return send(response, { schema_version: 1, untrusted: true, private: true, acceptance_evidence: false, attempt: entry, session });
    }
    if (url.pathname === '/api/access') return send(response, { sessions: [] });
    const match = url.pathname.match(/^\/api\/jobs\/([^/]+)(?:\/(result|cancel|accept|resolve|acknowledge|artifacts)(?:\/([^/]+))?)?$/);
    if (match) {
      const job = [...jobs, ...(setup.detailJobs || [])].find((item) => item.id === match[1]); if (!job) return send(response, { error: 'Missing job' }, 404);
      const key = `${match[2] || 'detail'}:${match[1]}${match[3] ? ':' + match[3] : ''}`;
      const complete = (status) => {
        if (status) return send(response, { error: 'Session expired' }, status);
        if (!match[2] && state.failDetail) return send(response, { error: 'Current detail fixture unavailable' }, 503);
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
        if (match[2] === 'acknowledge') {
          let body = ''; for await (const chunk of request) body += chunk;
          job.attention_note = JSON.parse(body).note; job.attention_acknowledged_at = Date.now() / 1000;
        } else job.status = match[2] === 'accept' ? 'accepted' : match[2] === 'cancel' ? 'cancelled' : 'resolved_uncertain';
      }
      return complete();
    }
    const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    if (!assets.has(asset)) { response.writeHead(404); return response.end(); }
    response.writeHead(200, { 'Content-Type': asset.endsWith('.js') ? 'text/javascript' : asset.endsWith('.css') ? 'text/css' : 'text/html',
      'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'" });
    response.end(assets.get(asset));
  };
  const server = http.createServer((request, response) => respond(request, response).catch((error) => { errors.push(error.message); if (!response.headersSent) response.writeHead(500); response.end(); }));
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`, context = await browser.newContext({ viewport: { width: 1280, height: 950 }, locale: setup.locale || 'en-US', serviceWorkers: 'block' });
  await context.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    errors.push('Unexpected outbound browser request'); return route.abort();
  });
  await context.routeWebSocket('**/*', (route) => { errors.push('Unexpected WebSocket'); route.close(); });
  const page = await context.newPage(); page.on('pageerror', (error) => errors.push(error.message));
  if (setup.clock) {
    await page.clock.install({ time: new Date('2026-10-21T12:00:00Z') });
    // Freeze before application boot, without fast-forwarding an existing poll.
    await page.clock.pauseAt(new Date('2026-10-21T12:01:00Z'));
  }
  if (setup.websocket) await page.routeWebSocket('**/api/terminals/**/ws?*', (route) => {
    assert.equal(new URL(route.url()).origin, origin.replace('http:', 'ws:'));
    return setup.websocket(route);
  });
  page.setDefaultTimeout(10000);
  // Traces are triage evidence for failed scenarios only. They are written outside
  // the published evidence directory; the acceptance wrapper copies just the
  // failing ones, so a green run does not upload tens of megabytes of traces.
  const traces = process.env.WORKBENCH_TRACE_DIR;
  if (traces) { await fs.mkdir(traces, { recursive: true, mode: 0o700 }); await context.tracing.start({ screenshots: true, snapshots: true }); }
  t.after(async () => {
    try {
      if (traces) await context.tracing.stop({ path: path.join(traces, traceName(t.name)) });
    } finally {
      await context.close(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve));
    }
    assert.deepEqual(errors, []);
  });
  assert.deepEqual(await Promise.all(['/package.json', '/.git/config', '/%2e%2e%2fpackage.json'].map(async (route) => (await fetch(origin + route)).status)), [404, 404, 404]);
  await page.goto(origin); await page.waitForSelector('#app:not([hidden])');
  const open = async (name) => { await page.getByRole('button', { name: `Needs review: Task ${name}`, exact: true }).click(); await page.waitForSelector('#job-detail-dialog[open]'); };
  const close = async () => { await page.locator('#job-detail-dialog [data-close]').first().click(); await page.waitForSelector('#job-detail-dialog[open]', { state: 'detached' }); };
  const waitForHeld = async (key) => {
    for (let retry = 0; typeof held.get(key) !== 'function' && retry < 100; retry++) await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(typeof held.get(key), 'function');
  };
  const release = async (key, status) => {
    await waitForHeld(key); const done = held.get(key); held.delete(key); done(status);
  };
  const screenshot = async (name) => { const directory = process.env.WORKBENCH_TASK_SCREENSHOT_DIR || process.env.WORKBENCH_UI_TEST_ARTIFACTS; if (directory) { await fs.mkdir(directory, { recursive: true, mode: 0o700 }); await page.locator('#job-detail-dialog').evaluate((node) => { node.scrollTop = 0; }); await page.screenshot({ path: path.join(directory, name) }); } };
  return { ...state, state, page, open, close, release, waitForHeld, result, screenshot };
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
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), null);
  assert.equal(await page.locator('#snapshot-status').getAttribute('data-state'), 'unavailable');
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

const workspaces = [
  { id: 'workspace', name: 'Harness', path: '/fixture/harness', isolation: 'host' },
  { id: 'energy', name: 'Energy', path: '/fixture/energy', isolation: 'host' },
];
function observedJob(id, status, project_id = 'workspace', extra = {}) {
  return { id, status, project_id, provider_id: 'fcc', task: `Task ${id}`, created_at: Date.now() / 1000,
    output: 'Fixture process output', ...extra };
}

test('workspace identity and primary action precede attention at desktop, tablet and phone widths', async (t) => {
  const jobs = Array.from({ length: 15 }, (_, i) => observedJob(`attention-${i}`, 'failed', 'workspace', {
    reason: 'Review the retained result before deciding what to retry.',
  }));
  const f = await fixture(t, { jobs }), { page } = f;
  for (const [width, height] of [[1440, 900], [768, 1024], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => scrollTo(0, 0));
    const layout = await page.evaluate(() => {
      const heading = document.querySelector('.workspace-heading').getBoundingClientRect();
      const title = document.querySelector('#project-name').getBoundingClientRect();
      const attention = document.querySelector('#attention-center').getBoundingClientRect();
      const action = document.querySelector('#new-job'), rect = action.getBoundingClientRect();
      const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return { headingBottom: heading.bottom, attentionTop: attention.top, titleTop: title.top,
        titleBottom: title.bottom, actionBottom: rect.bottom, actionVisible: hit === action || action.contains(hit),
        pageWidth: document.documentElement.scrollWidth, viewportWidth: innerWidth };
    });
    assert.ok(layout.headingBottom <= layout.attentionTop, `${width}px: workspace context precedes the queue`);
    assert.ok(layout.titleTop >= 0 && layout.titleBottom <= height, `${width}px: title is on the first screen`);
    assert.ok(layout.actionBottom <= height && layout.actionVisible, `${width}px: primary action is visible and uncovered`);
    assert.ok(layout.pageWidth <= layout.viewportWidth + 1, `${width}px: no document overflow`);
    await page.locator('#new-job').focus();
    await page.keyboard.press('Enter');
    await page.waitForSelector('#job-dialog[open]');
    await page.keyboard.press('Escape');
    await page.waitForSelector('#job-dialog[open]', { state: 'detached' });
    await f.screenshot(`workspace-frame-${width}.png`);
  }
  assert.deepEqual(f.mutations, []);
});

test('an empty retained view reports zero without claiming this is the first job', async (t) => {
  const f = await fixture(t, { jobs: [] }), { page } = f;
  assert.equal(await page.locator('#job-count').textContent(), '0');
  assert.equal(await page.locator('#attention-count').textContent(), '0');
  assert.equal(await page.locator('#job-list h3').textContent(), 'No jobs in this view');
  assert.doesNotMatch(await page.locator('#job-list').textContent(), /first job/i);
  assert.match(await page.locator('#job-list').textContent(), /snapshot|recent|retained/i);
  assert.match(await page.locator('#workspace-totals').textContent(), /Active jobs: 0/);
  assert.equal(await page.locator('#attention-center > summary').isVisible(), true);
  assert.equal(await page.locator('#attention-list').isVisible(), false);
  await f.screenshot('workspace-empty-view.png');
  await page.locator('#job-list').getByRole('button', { name: 'New job', exact: true }).click();
  await page.waitForSelector('#job-dialog[open]');
  assert.deepEqual(f.mutations, []);
});

test('pending and failed refreshes preserve the last successful snapshot until recovery', async (t) => {
  const f = await fixture(t, { jobs: [observedJob('retained', 'running')] }), { page } = f;
  await page.waitForSelector('#snapshot-status[data-state="current"]');
  const original = await page.locator('#snapshot-time').getAttribute('datetime');
  assert.ok(Number.isFinite(Date.parse(original)), 'successful refresh exposes a machine-readable time');
  f.held.set('state', null);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  assert.equal(await page.locator('#job-list .job-card').count(), 1);
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), original);
  f.state.failState = true;
  f.jobs.push(observedJob('after-recovery', 'completed'));
  await f.release('state', 503);
  await page.waitForSelector('#snapshot-status[data-state="stale"]');
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), original);
  assert.equal(await page.locator('#connection-banner').isVisible(), true);
  assert.equal(await page.locator('#job-list .job-card').count(), 1);
  assert.match(await page.locator('#job-list').textContent(), /Task retained/);
  assert.doesNotMatch(await page.locator('#job-list').textContent(), /after-recovery/);
  await f.screenshot('workspace-stale-snapshot.png');
  f.state.failState = false;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('#snapshot-status[data-state="current"]');
  await page.waitForFunction((old) => document.querySelector('#snapshot-time').dateTime !== old, original);
  assert.equal(await page.locator('#connection-banner').isVisible(), false);
  assert.equal(await page.locator('#job-list .job-card').count(), 2);
  assert.equal(await page.locator('#attention-count').textContent(), '1');
  assert.deepEqual(f.mutations, []);
});

test('a malformed successful response cannot erase a retained snapshot or refresh its timestamp', async (t) => {
  const f = await fixture(t, { jobs: [observedJob('retained', 'running')] }), { page } = f;
  await page.waitForSelector('#snapshot-status[data-state="current"]');
  const original = await page.locator('#snapshot-time').getAttribute('datetime');
  f.state.statePayload = { csrf_token: 'fixture-csrf', projects: [], providers: [], jobs: {} };
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('#snapshot-status[data-state="stale"]');
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), original);
  assert.match(await page.locator('#job-list').textContent(), /Task retained/);
  assert.equal(await page.locator('#job-count').textContent(), '1');
  await page.locator('.topbar-meta [data-locale-select]').selectOption('ru');
  await page.waitForFunction(() => document.documentElement.lang === 'ru');
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), original);
  assert.equal(await page.locator('#snapshot-status').getAttribute('data-state'), 'stale');
  f.state.statePayload = null;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('#snapshot-status[data-state="current"]');
  assert.match(await page.locator('#job-list').textContent(), /Task retained/);
  assert.deepEqual(f.mutations, []);
});

test('malformed snapshot rows preserve retained data and workspace interaction', async (t) => {
  const f = await fixture(t, { projects: workspaces, jobs: [observedJob('retained', 'running')] }), { page } = f;
  const base = { csrf_token: 'fixture-csrf', projects: workspaces, providers: f.providers, jobs: f.jobs, terminals: [], commands: [], plans: [], captains: [], environments: [], captain_pool: { available: false } };
  const invalid = Object.keys(base).filter((key) => Array.isArray(base[key])).map((key) => ({ ...base, [key]: [null] }));
  invalid.push({ ...base, providers: [{ id: 'fcc', project_types: {} }] },
    { ...base, plans: [{ id: 'plan-one', status: 'ready', steps: [null] }] });
  for (const payload of invalid) {
    const previousTime = await page.locator('#snapshot-time').getAttribute('datetime');
    f.state.statePayload = payload;
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await page.waitForSelector('#snapshot-status[data-state="stale"]');
    assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), previousTime);
    assert.match(await page.locator('#job-list').textContent(), /Task retained/);
    f.state.statePayload = null;
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await page.waitForSelector('#snapshot-status[data-state="current"]');
  }
  await page.locator('.project-item[data-card-key="energy"]').click();
  assert.equal(await page.locator('#project-name').textContent(), 'Energy');
  await page.locator('.project-item[data-card-key="workspace"]').click();
  assert.match(await page.locator('#job-list').textContent(), /Task retained/);
  assert.deepEqual(f.mutations, []);
});

test('a render failure rolls back partial DOM, selection and snapshot time before recovery', async (t) => {
  const f = await fixture(t, { projects: workspaces, jobs: [observedJob('retained', 'running')] }), { page } = f;
  const previousTime = await page.locator('#snapshot-time').getAttribute('datetime');
  await page.evaluate(() => {
    const node = document.querySelector('#plan-list'), replace = node.replaceChildren;
    node.replaceChildren = function (...children) { this.replaceChildren = replace; throw new Error('One-shot fixture render failure'); };
  });
  f.state.statePayload = { csrf_token: 'fixture-csrf', projects: [{ id: 'new-workspace', name: 'Uncommitted workspace', path: '/fixture/new' }],
    providers: f.providers, jobs: [], terminals: [], commands: [], plans: [], captains: [], environments: [], captain_pool: { available: false } };
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('#snapshot-status[data-state="stale"]');
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), previousTime);
  assert.equal(await page.locator('#project-name').textContent(), 'Harness');
  assert.equal(await page.locator('.project-item.selected').getAttribute('data-card-key'), 'workspace');
  assert.match(await page.locator('#job-list').textContent(), /Task retained/);
  await page.locator('.project-item[data-card-key="energy"]').click();
  assert.equal(await page.locator('#project-name').textContent(), 'Energy');
  f.state.statePayload = null;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('#snapshot-status[data-state="current"]');
  assert.equal(await page.locator('#project-name').textContent(), 'Energy');
  assert.deepEqual(f.mutations, []);
});

test('a discarded snapshot preserves the active terminal connection', async (t) => {
  const connections = [], commands = [{ id: 'shell', name: 'Shell' }];
  const f = await fixture(t, {
    terminals: [{ id: 'terminal-one', project_id: 'workspace', command_id: 'shell', state: 'running' }],
    commands, websocket: (route) => connections.push(route),
  }), { page } = f;
  await page.locator('#terminal-status').getByText('Connected · host session', { exact: true }).waitFor();
  const previousTime = await page.locator('#snapshot-time').getAttribute('datetime');
  assert.equal(connections.length, 1);
  f.state.statePayload = { csrf_token: 'fixture-csrf', projects: f.projects, providers: f.providers,
    jobs: f.jobs, terminals: [], commands, plans: [], captains: [], environments: [{ id: 'broken', status: 7 }], captain_pool: { available: false } };
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('#snapshot-status[data-state="stale"]');
  assert.equal(await page.locator('#snapshot-time').getAttribute('datetime'), previousTime);
  assert.equal(connections.length, 1, 'Discarding a snapshot must not reconnect the active terminal');
  connections[0].send(JSON.stringify({ type: 'status', state: 'running', message: 'Original connection retained' }));
  await page.locator('#terminal-status').getByText('Original connection retained', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('late plan details cannot replace a reopened plan after a new session', async (t) => {
  const plan = { id: 'plan-one', project_id: 'workspace', provider_id: 'fcc', status: 'ready', title: 'Same plan', objective: 'Old session objective', steps: [] };
  const f = await fixture(t, { plans: [plan] }), { page } = f;
  f.held.set('plan:plan-one', null);
  await page.locator('.plan-card').click();
  await f.waitForHeld('plan:plan-one');
  await page.locator('#plan-detail-dialog [data-close]').first().click();
  f.state.authenticated = false;
  await page.locator('#open-access').click();
  await page.waitForSelector('#login-screen:not([hidden])');
  f.state.plans = [{ ...plan, status: 'cancelled', objective: 'Current session objective' }];
  await page.locator('#login-token').fill('fixture-only');
  await page.locator('#login-form [type=submit]').click();
  await page.waitForSelector('#app:not([hidden])');
  const freshDetail = page.waitForResponse((response) => response.url().endsWith('/api/plans/plan-one'));
  await page.locator('.plan-card').click();
  await (await freshDetail).finished();
  await page.waitForFunction(() => document.querySelector('#plan-detail-objective').textContent === 'Current session objective');
  assert.equal(f.requests.filter((url) => url === '/api/plans/plan-one').length, 2, 'reopening does not wait for the old request');
  const oldDetail = page.waitForResponse((response) => response.url().endsWith('/api/plans/plan-one'));
  await f.release('plan:plan-one');
  await (await oldDetail).finished();
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.equal(await page.locator('#plan-detail-objective').textContent(), 'Current session objective');
  assert.equal(await page.locator('#plan-run').isVisible(), false);
  assert.deepEqual(f.mutations, ['/api/login']);
});

test('late plan actions cannot unlock or announce a new session action', async (t) => {
  const plan = { id: 'plan-one', project_id: 'workspace', provider_id: 'fcc', status: 'ready', title: 'Same plan', objective: 'Plan objective', steps: [] };
  const f = await fixture(t, { plans: [plan] }), { page } = f;
  const initialDetail = page.waitForResponse((response) => response.url().endsWith('/api/plans/plan-one'));
  await page.locator('.plan-card').click();
  await (await initialDetail).finished();
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  f.held.set('plan:plan-one:run', null);
  await page.locator('#plan-run').click();
  await f.waitForHeld('plan:plan-one:run');
  await page.locator('#plan-detail-dialog [data-close]').first().click();
  f.state.authenticated = false;
  await page.locator('#open-access').click();
  await page.waitForSelector('#login-screen:not([hidden])');
  await page.locator('#login-token').fill('fixture-only');
  await page.locator('#login-form [type=submit]').click();
  await page.waitForSelector('#app:not([hidden])');
  await page.locator('.plan-card').click();
  f.held.set('plan:plan-one:cancel', null);
  await page.locator('#plan-cancel').click();
  await f.waitForHeld('plan:plan-one:cancel');
  const oldResponse = page.waitForResponse((response) => response.url().endsWith('/api/plans/plan-one/run'));
  await f.release('plan:plan-one:run');
  await (await oldResponse).finished();
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.equal(await page.locator('#plan-cancel').isDisabled(), true);
  assert.equal(await page.locator('#toast-region').textContent(), '');
  await f.release('plan:plan-one:cancel');
  await page.waitForFunction(() => !document.querySelector('#plan-cancel').disabled);
  await page.getByText('Plan cancellation requested.', { exact: true }).waitFor();
});

test('attention spans projects, preserves explicit acceptance and avoids duplicate plan reviews', async (t) => {
  const jobs = [observedJob('review', 'completed'), observedJob('inspect', 'uncertain', 'energy'),
    observedJob('accepted', 'accepted', 'energy', { independently_accepted: true }),
    observedJob('resolved', 'failed', 'energy', { error_code: 'operator_resolved', resolved_at: 123 }),
    observedJob('child', 'completed', 'energy'), observedJob('planner', 'completed', 'energy'),
    observedJob('running-harness', 'running'), observedJob('running-energy', 'running', 'energy'),
    observedJob('queued-energy', 'queued', 'energy')];
  const plans = [{ id: 'accepted-plan', title: 'Reviewed plan', project_id: 'energy', provider_id: 'fcc', status: 'accepted',
    steps: [{ id: 'step', title: 'Reviewed step', status: 'completed', job_id: 'child' }] },
  { id: 'proposal', title: 'Review energy proposal', objective: 'Review energy proposal', project_id: 'energy', provider_id: 'fcc', status: 'ready',
    planner_job_id: 'planner', steps: [], budgets: {} }];
  const f = await fixture(t, { projects: workspaces, jobs, plans }), { page } = f;
  assert.equal(await page.locator('#attention-count').textContent(), '3');
  assert.equal(await page.locator('#attention-overview').textContent(), 'All workspaces · Active jobs: 3 · Workspaces: 2');
  assert.equal(await page.locator('.attention-item').count(), 3);
  assert.equal(await page.locator('.attention-item').first().getAttribute('data-attention-key'), 'job:inspect');
  assert.deepEqual(await page.locator('.project-attention-count').allTextContents(), ['1', '2']);
  await page.locator('[data-attention-key="job:inspect"]').click();
  await page.waitForSelector('#job-detail-dialog[open]');
  assert.equal(await page.locator('#project-name').textContent(), 'Energy');
  assert.equal(await page.locator('#job-accept').isVisible(), false);
  await f.close();
  await page.locator('#attention-project-filter').selectOption('current');
  assert.equal(await page.locator('.attention-item').count(), 2);
  assert.equal(await page.locator('#attention-count').textContent(), '2');
  assert.equal(await page.locator('#attention-overview').textContent(), 'Current workspace · Active jobs: 2');
  await page.locator('[data-attention-key="plan:proposal"]').click();
  await page.waitForSelector('#plan-detail-dialog[open]');
  await page.locator('#plan-detail-dialog').getByText('Review energy proposal', { exact: true }).waitFor();
  assert.equal((await page.locator('#plan-detail-dialog').textContent()).includes('Review energy proposal'), true);
  assert.deepEqual(f.mutations, []);
});

test('attention pagination keeps long untrusted titles inert and fits mobile', async (t) => {
  const jobs = Array.from({ length: 15 }, (_, index) => observedJob(`failure-${index}`, 'failed', 'energy', {
    task: `Failure ${index} <img src=x onerror="window.unsafe=true"> ${'x'.repeat(350)}`,
    reason: 'Inspect the failed provider result.',
  }));
  const f = await fixture(t, { projects: workspaces, jobs }), { page } = f;
  assert.equal(await page.locator('.attention-item').count(), 12);
  assert.equal(await page.locator('#attention-range').textContent(), '1–12 of 15');
  await page.locator('#attention-next').click();
  assert.equal(await page.locator('.attention-item').count(), 3);
  assert.equal(await page.locator('#attention-range').textContent(), '13–15 of 15');
  await page.locator('#attention-project-filter').selectOption('current');
  assert.equal(await page.locator('.attention-item').count(), 0);
  assert.equal(await page.locator('#attention-count').textContent(), '0');
  await page.locator('#attention-project-filter').selectOption('all');
  assert.equal(await page.locator('.attention-item').count(), 12);
  assert.equal(await page.locator('#attention-list img').count(), 0);
  assert.equal(await page.evaluate(() => window.unsafe), undefined);
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'attention-desktop.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.locator('#attention-center').evaluate((node) => node.scrollWidth <= node.clientWidth + 1), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'attention-mobile.png') });
  assert.deepEqual(f.mutations, []);
});

test('observed quiet time updates without inventing progress or losing keyboard focus', async (t) => {
  const job = observedJob('quiet', 'running', 'workspace', { observation: {
    reason_code: 'running_quiet', reason: 'No recent provider output; the process may still be working.',
    elapsed_seconds: 31, quiet_seconds: 31, output_bytes: 0, last_output_at: null,
  } });
  const f = await fixture(t, { jobs: [job] }), { page } = f;
  const card = page.locator('#job-list .job-card');
  assert.match(await card.textContent(), /No output observed/);
  assert.equal(await page.locator('#attention-count').textContent(), '0');
  await card.focus();
  job.observation.elapsed_seconds = 95; job.observation.quiet_seconds = 95;
  await page.waitForFunction(() => document.querySelector('#job-list .job-card .job-observation-timing')?.textContent?.startsWith('1m elapsed · '));
  assert.equal(await card.evaluate((node) => node === document.activeElement), true);
  await card.press('Enter'); await page.waitForSelector('#job-detail-dialog[open]');
  assert.match(await page.locator('#job-detail-observation').textContent(), /No output observed for 1m/);
  job.observation = { reason_code: 'running', reason: 'Provider process is running.', elapsed_seconds: 97,
    quiet_seconds: 0, output_bytes: 24, last_output_at: Date.now() / 1000 };
  await page.waitForFunction(() => document.querySelector('#job-detail-observation').textContent.includes('Provider process is running.'));
  await f.close(); await page.waitForFunction(() => document.querySelector('#job-detail-observation').textContent === '');
  assert.deepEqual(f.mutations, []);
});

test('an older plan job gets observations from detail even when absent from summaries', async (t) => {
  const job = observedJob('older', 'accepted', 'workspace', { observation: {
    reason_code: 'accepted', reason: 'Explicitly accepted after inspection.', elapsed_seconds: 75,
    quiet_seconds: null, output_bytes: 24, last_output_at: Date.now() / 1000,
  } });
  const plan = { id: 'history', title: 'Historical plan', objective: 'Historical plan', project_id: 'workspace', provider_id: 'fcc',
    status: 'accepted', steps: [{ id: 'one', title: 'Older step', status: 'completed', job_id: 'older' }], budgets: {} };
  const f = await fixture(t, { jobs: [], detailJobs: [job], plans: [plan] }), { page } = f;
  await page.getByRole('button', { name: 'Accepted: Historical plan', exact: true }).click();
  await page.getByRole('button', { name: 'Inspect step job', exact: true }).click();
  await page.locator('#job-detail-observation').getByText('Explicitly accepted after inspection.', { exact: false }).waitFor();
  assert.match(await page.locator('#job-detail-observation').textContent(), /1m elapsed/);
  assert.equal(await page.locator('#job-accept').isVisible(), false);
  assert.deepEqual(f.mutations, []);
});

test('failure review clears attention only after an explicit note and retains the original outcome', async (t) => {
  const jobs = [observedJob('failed', 'failed', 'workspace', { reason: 'Original failure', exit_code: 2 }),
    observedJob('timeout', 'timed_out'), observedJob('uncertain', 'uncertain'), observedJob('review', 'completed')];
  const f = await fixture(t, { jobs }), { page } = f;
  assert.equal(await page.locator('#attention-count').textContent(), '4');
  await page.locator('[data-attention-key="job:failed"]').click();
  await page.locator('#job-acknowledge').waitFor();
  assert.equal(await page.locator('#job-accept').isVisible(), false);
  assert.equal(await page.locator('#job-resolve').isVisible(), false);
  assert.deepEqual(f.mutations, []);
  await page.locator('#job-acknowledge').click();
  assert.match(await page.locator('#resolve-description').textContent(), /does not accept or retry/);
  await page.locator('#resolve-note').fill('short');
  await page.locator('#resolve-submit').click();
  assert.deepEqual(f.mutations, []);
  const note = 'Inspected error and workspace. <img src=x onerror="window.unsafe=true">';
  await page.locator('#resolve-note').fill(note); await page.locator('#resolve-submit').click();
  await page.waitForSelector('#resolve-dialog[open]', { state: 'detached' });
  await page.waitForFunction(() => document.querySelector('#attention-count').textContent === '3');
  await page.locator('#job-detail-note').getByText('Failure review recorded:', { exact: false }).waitFor();
  assert.equal(jobs[0].status, 'failed'); assert.equal(jobs[0].exit_code, 2);
  assert.equal(jobs[0].reason, 'Original failure'); assert.equal(jobs[0].attention_note, note);
  assert.equal(await page.locator('#job-acknowledge').isVisible(), false);
  assert.equal(await page.locator('#job-detail-note img').count(), 0);
  assert.deepEqual(f.mutations, ['/api/jobs/failed/acknowledge']);
  assert.equal(await page.evaluate(() => window.unsafe), undefined);
  await f.screenshot('failure-review-desktop.png');
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.locator('#job-detail-dialog').evaluate((node) => node.scrollWidth <= node.clientWidth + 1), true);
  await f.screenshot('failure-review-mobile.png');
  await f.close(); await page.reload(); await page.waitForSelector('#app:not([hidden])');
  assert.equal(await page.locator('#attention-count').textContent(), '3');
  assert.equal(await page.locator('[data-attention-key="job:failed"]').count(), 0);
  await page.locator('[data-attention-key="job:timeout"]').click(); await page.locator('#job-acknowledge').waitFor();
  await f.close(); await page.locator('[data-attention-key="job:uncertain"]').click();
  assert.equal(await page.locator('#job-acknowledge').isVisible(), false);
  await page.locator('#job-resolve').click(); assert.match(await page.locator('#resolve-description').textContent(), /releases blocked jobs/);
  assert.equal(await page.locator('#resolve-submit').textContent(), 'Record and release queue');
  await page.keyboard.press('Escape'); await f.close();
  await page.locator('[data-attention-key="job:review"]').click();
  assert.equal(await page.locator('#job-acknowledge').isVisible(), false);
  assert.equal(await page.locator('#job-accept').isVisible(), true);
});

test('native plan defaults use provider roles without an FCC route', async (t) => {
  const { page } = await fixture(t, { jobs: [], providers: [
    { id: 'native-worker', name: 'Claude worker', role: 'worker', available: true, cost_class: 'subscription' },
    { id: 'native-planner', name: 'Claude planner', role: 'planner', available: true, cost_class: 'subscription' },
  ] });
  await page.locator('#new-plan').click();
  assert.equal(await page.locator('#plan-worker').inputValue(), 'native-worker');
  assert.equal(await page.locator('#plan-planner').inputValue(), 'native-planner');
  assert.equal(await page.locator('#plan-planner option').count(), 2);
  assert.equal(await page.locator('#plan-planner option[value="fcc-planner"]').count(), 0);
});

test('comparisons load on demand, hide identities until vote, persist and render inert text', async (t) => {
  const f = await fixture(t), { page } = f;
  assert.equal(f.requests.some((name) => name.includes('comparisons')), false);
  await page.locator('#compare-results').click();
  await page.locator('#comparison-criterion').fill('Verify correctness against retained evidence.');
  await page.getByRole('button', { name: 'Hide sources and compare', exact: true }).click();
  await page.getByRole('region', { name: 'Candidate A', exact: true }).waitFor();
  assert.equal(await page.locator('.comparison-reveal').count(), 0);
  assert.equal(await page.locator('#comparison-dialog img').count(), 0);
  assert.equal(await page.evaluate(() => window.unsafe), undefined);
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'comparison-desktop.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.locator('#comparison-dialog').evaluate((node) => node.scrollWidth <= node.clientWidth + 1), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await page.locator('#comparison-choice').selectOption('B');
  await page.locator('#comparison-note').fill('Candidate B describes a reproducible check and supports each claim.');
  await page.getByRole('button', { name: 'Save vote and reveal sources', exact: true }).click();
  await page.getByText('Vote: Candidate B', { exact: true }).waitFor();
  assert.equal(await page.locator('.comparison-reveal').count(), 2);
  assert.equal(f.jobs.some((job) => job.status === 'accepted'), false);
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'comparison-mobile.png') });
  await page.locator('#comparison-dialog').getByRole('button', { name: 'Close', exact: true }).click();
  await page.locator('#compare-results').click();
  await page.getByRole('button', { name: 'Reviewed · Verify correctness against retained evidence.', exact: true }).click();
  await page.getByText('Vote: Candidate B', { exact: true }).waitFor();
  f.state.authenticated = false;
  await page.waitForSelector('#login-screen:not([hidden])');
  assert.equal(await page.locator('#comparison-dialog').evaluate((node) => node.open), false);
  assert.equal(await page.locator('#comparison-dialog').textContent(), '');
});

test('background follow-up returns evidence to its origin and mark read never accepts it', async (t) => {
  const f = await fixture(t), { page } = f;
  await f.open('A'); await page.locator('#job-related:not([disabled])').waitFor();
  await page.locator('#job-related').click();
  await page.getByText('The result will return to the original task: Task A', { exact: true }).waitFor();
  await page.locator('#job-task').fill('Review this result and return file references without modifying files.');
  await page.locator('#job-submit').click();
  await page.locator('#job-deliveries').getByText('Background results (1 unread)', { exact: true }).waitFor();
  assert.equal(f.jobs.at(-1).origin_job_id, 'job-a');
  await page.locator('#job-deliveries').getByRole('button', { name: 'Mark read', exact: true }).click();
  await page.locator('#job-deliveries').getByText('Background results (0 unread)', { exact: true }).waitFor();
  assert.equal(f.jobs.at(-1).status, 'completed');
  await page.locator('#job-deliveries').getByRole('button', { name: 'Open evidence', exact: true }).click();
  await page.locator('#job-deliveries').getByRole('button', { name: 'Return to original task', exact: true }).click();
  await page.locator('#job-deliveries').getByText('Background results (0 unread)', { exact: true }).waitFor();
  assert.equal(f.mutations.some((name) => name.endsWith('/accept')), false);
});

test('comparison create retries keep identity after closing and enforce UTF-8 limits', async (t) => {
  const f = await fixture(t), { page } = f;
  const create = async () => {
    await page.locator('#compare-results').click();
    await page.locator('#comparison-criterion').fill('é'.repeat(300));
    assert.equal(await page.locator('#comparison-criterion').evaluate((input) => input.checkValidity()), false);
    await page.locator('#comparison-criterion').fill('Check the exact source evidence.');
    await page.getByRole('button', { name: 'Hide sources and compare', exact: true }).click();
  };
  f.state.failNextComparisonResponse = true; await create();
  await page.getByText('Fixture lost creation response', { exact: true }).waitFor();
  await page.locator('#comparison-dialog').getByRole('button', { name: 'Close', exact: true }).click();
  await create(); await page.getByRole('region', { name: 'Candidate A', exact: true }).waitFor();
  assert.equal(f.state.comparisons.length, 1);
  assert.equal(f.state.comparisonRequests.length, 2);
  assert.equal(f.state.comparisonRequests[0].idempotency_key, f.state.comparisonRequests[1].idempotency_key);
  assert.equal(await page.locator('#comparison-choice').inputValue(), '');
});

test('English stays lean; Russian changes labels without changing evidence or API identities', async (t) => {
  // Locale acceptance is independent of the periodic refresh clock. Keep the
  // real reload without racing a scheduled fetch against WebKit replacement.
  const f = await fixture(t, { projectName: 'New job', reportSummary: 'Needs review', clock: true }), { page } = f;
  assert.equal(f.requests.some((name) => /\/ru-[\w-]+\.js$/.test(name)), false);
  await page.locator('.topbar-meta [data-locale-select]').selectOption('ru');
  await page.waitForFunction(() => document.documentElement.lang === 'ru');
  assert.ok(f.requests.some((name) => /\/ru-[\w-]+\.js$/.test(name)));
  assert.equal(await page.locator('#new-job').textContent(), 'Новая задача');
  assert.equal(await page.locator('#project-name').textContent(), 'New job');
  assert.equal(await page.locator('#new-terminal').textContent(), 'Новый терминал');
  assert.equal(await page.locator('#app [data-locale-select]').getAttribute('aria-label'), 'Язык интерфейса');
  assert.equal(await page.evaluate(() => localStorage.getItem('harness-workbench.locale')), 'ru');
  assert.equal(await page.locator('#job-list .job-status').first().textContent(), 'Ожидает проверки');
  await page.locator('#job-list [data-card-key="job-a"]').click();
  await page.locator('.result-summary').getByText('Needs review', { exact: true }).waitFor();
  assert.equal(await page.locator('#job-detail-task').textContent(), 'Task A');
  await page.locator('#job-raw-details > summary').click();
  assert.equal(await page.locator('#job-detail-output').textContent(), 'RAW-A');
  await page.getByRole('button', { name: 'Просмотр notes.txt', exact: true }).click();
  await page.getByText('TEXT-A', { exact: false }).waitFor();
  assert.equal(await page.locator('.result-preview img').count(), 0);
  await f.close();
  await page.locator('#compare-results').click();
  await page.locator('#comparison-criterion').fill('Keep {name} and <text> unchanged');
  await page.getByRole('button', { name: 'Скрыть авторов и сравнить', exact: true }).click();
  await page.getByRole('region', { name: 'Вариант A', exact: true }).waitFor();
  assert.equal(await page.locator('.comparison-text').first().textContent(), 'Answer A <img src=x onerror="window.unsafe=true">');
  assert.equal(f.state.comparisonRequests[0].criterion, 'Keep {name} and <text> unchanged');
  assert.deepEqual(f.state.comparisonRequests[0].job_ids, ['job-a', 'job-b']);
  await page.locator('#comparison-dialog').getByRole('button', { name: 'Закрыть', exact: true }).click();
  await page.locator('#open-access').click();
  await page.locator('#access-content:not([hidden])').waitFor();
  assert.equal(await page.locator('#access-title').textContent(), 'Доступ');
  await page.locator('#access-dialog [data-close]').click();
  await page.reload(); await page.waitForSelector('#app:not([hidden])');
  assert.equal(await page.locator('html').getAttribute('lang'), 'ru');
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'i18n-ru-desktop.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
  for (const button of await page.locator('.workspace-actions button').all()) {
    const bounds = await button.boundingBox();
    assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 390, 'Every workspace action is visible without clipping');
  }
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'i18n-ru-mobile.png') });
  await page.locator('.topbar-meta [data-locale-select]').selectOption('en');
  await page.waitForFunction(() => document.documentElement.lang === 'en');
  assert.equal(await page.locator('#new-job').textContent(), 'New job');
  assert.equal(await page.locator('#project-name').textContent(), 'New job');
});

test('Russian browser preference reaches login; static controls stay translated after switching', async (t) => {
  const f = await fixture(t, { locale: 'ru-RU' }), { page } = f;
  assert.equal(await page.locator('html').getAttribute('lang'), 'ru');
  assert.equal(await page.evaluate(() => localStorage.getItem('harness-workbench.locale')), null);
  f.state.authenticated = false;
  await page.locator('#open-access').click(); await page.waitForSelector('#login-screen:not([hidden])');
  assert.equal(await page.locator('label[for="login-token"]').textContent(), 'Токен доступа');
  assert.equal(await page.locator('#login-token').getAttribute('placeholder'), 'Вставьте токен Workbench');
  assert.deepEqual(await page.locator('#login-token-help code').allTextContents(), ['bin/workbench open', 'bin/workbench token', '127.0.0.1']);
  if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, 'i18n-ru-login.png') });
  await page.locator('#login-token').fill('private-unsent-token');
  await page.locator('#login-screen [data-locale-select]').selectOption('en');
  assert.equal(await page.locator('#login-token').inputValue(), 'private-unsent-token');
  await page.waitForFunction(() => document.documentElement.lang === 'en');
  assert.equal(await page.locator('label[for="login-token"]').textContent(), 'Access token');
  await page.locator('#login-token').fill('fixture-only'); await page.locator('#login-form [type=submit]').click();
  await page.waitForSelector('#app:not([hidden])');
  assert.equal(await page.locator('#new-job').textContent(), 'New job');
});

test('locale download failure keeps the interface usable and retains the selected preference', async (t) => {
  const { page } = await fixture(t);
  await page.route('**/ru-*.js', (route) => route.abort());
  await page.locator('.topbar-meta [data-locale-select]').selectOption('ru');
  await page.getByText('Language could not be loaded. Refresh the page and try again.', { exact: true }).waitFor();
  assert.equal(await page.locator('html').getAttribute('lang'), 'en');
  assert.equal(await page.locator('.topbar-meta [data-locale-select]').inputValue(), 'en');
  assert.equal(await page.locator('#new-job').textContent(), 'New job');
  assert.equal(await page.locator('.topbar-meta [data-locale-select]').isEnabled(), true);
});


test('language changes keep an active terminal connected and preserve server status text', async (t) => {
  const connections = [];
  const { page } = await fixture(t, {
    terminals: [{ id: 'terminal-one', project_id: 'workspace', command_id: 'shell', state: 'running' }],
    commands: [{ id: 'shell', name: 'Shell' }],
    websocket: (route) => connections.push(route),
  });
  await page.locator('#terminal-status').getByText('Connected · host session', { exact: true }).waitFor();
  assert.equal(connections.length, 1);
  await page.locator('.topbar-meta [data-locale-select]').selectOption('ru');
  await page.locator('#terminal-status').getByText('Подключено · сессия хоста', { exact: true }).waitFor();
  assert.equal(connections.length, 1, 'Switching locale must not restart the terminal connection');
  connections[0].send(JSON.stringify({ type: 'status', state: 'running', message: 'Needs review' }));
  await page.locator('#terminal-status').getByText('Needs review', { exact: true }).waitFor();
  await page.locator('.topbar-meta [data-locale-select]').selectOption('en');
  assert.equal(await page.locator('#terminal-status').textContent(), 'Needs review');
  assert.equal(connections.length, 1);
});

for (const [locale, browserLocale] of [['de', 'de-CH'], ['es', 'es-MX'], ['fr', 'fr-CA']]) {
  test(`${locale}: regional browser preference, lazy labels, forms and narrow layouts`, async (t) => {
    const messages = (await import(`../src/locales/${locale}.js`)).default;
    const f = await fixture(t, { locale: browserLocale, projectName: 'New job' }), { page } = f;
    assert.equal(await page.locator('html').getAttribute('lang'), locale);
    assert.equal(await page.locator('#project-name').textContent(), 'New job');
    assert.equal(await page.locator('#new-job').textContent(), messages['New job']);
    assert.equal(await page.locator('#new-plan').textContent(), messages['New plan']);
    assert.ok(f.requests.some((name) => new RegExp(`/${locale}-[\\w-]+\\.js$`).test(name)));
    assert.equal(f.requests.some((name) => new RegExp(`/(?:${['ru', 'de', 'es', 'fr'].filter((code) => code !== locale).join('|')})-[\\w-]+\\.js$`).test(name)), false);
    if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, `i18n-${locale}-desktop.png`) });
    await page.locator('#new-job').click();
    assert.equal(await page.locator('label[for="job-task"]').textContent(), messages.Task);
    await page.locator('#job-task').fill('Keep {name}, commands, and evidence unchanged.');
    await page.keyboard.press('Escape');
    await page.locator('.topbar-meta [data-locale-select]').selectOption('en');
    await page.waitForFunction(() => document.documentElement.lang === 'en');
    await page.locator('.topbar-meta [data-locale-select]').selectOption(locale);
    await page.waitForFunction((expected) => document.documentElement.lang === expected, locale);
    assert.equal(await page.evaluate(() => localStorage.getItem('harness-workbench.locale')), locale);
    await page.locator('#new-job').click();
    assert.equal(await page.locator('#job-task').inputValue(), 'Keep {name}, commands, and evidence unchanged.');
    await page.keyboard.press('Escape');
    await page.reload(); await page.waitForSelector('#app:not([hidden])');
    assert.equal(await page.locator('html').getAttribute('lang'), locale);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    for (const button of await page.locator('.workspace-actions button').all()) {
      const bounds = await button.boundingBox();
      assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 390, `${locale}: every action stays in viewport`);
    }
    const selector = await page.locator('.topbar-meta [data-locale-select]').boundingBox();
    assert.ok(selector.x >= 0 && selector.x + selector.width <= 390, `${locale}: language selector stays visible`);
    if (process.env.WORKBENCH_UI_TEST_ARTIFACTS) await page.screenshot({ path: path.join(process.env.WORKBENCH_UI_TEST_ARTIFACTS, `i18n-${locale}-mobile.png`) });
    f.state.authenticated = false; await page.locator('#open-access').click();
    await page.waitForSelector('#login-screen:not([hidden])');
    assert.equal(await page.locator('label[for="login-token"]').textContent(), messages['Access token']);
    assert.deepEqual(await page.locator('#login-token-help code').allTextContents(), ['bin/workbench open', 'bin/workbench token', '127.0.0.1']);
  });
}


test('task progress follows host guidance, preserves blocker focus, and never calls output task progress', async (t) => {
  const f = await fixture(t), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.status = 'queued'; job.timeout_seconds = 600;
  job.observation = { reason_code: 'workspace_busy', reason: 'Another workspace job is running.', output_bytes: 0,
    guidance: { schema_version: 1, phase: 'queued', next_action: 'wait', related_job_id: 'job-a' } };
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Queued', { exact: true }).waitFor();
  await page.locator('.result-review').getByText('Awaiting a report', { exact: true }).waitFor();
  assert.match(await page.locator('#job-progress-panel').textContent(), /600 seconds/);
  assert.equal(await page.locator('#job-progress-panel [role="progressbar"]').count(), 0);
  const blocker = page.getByRole('button', { name: 'Open blocking job', exact: true });
  await blocker.focus();
  const detailRequests = f.requests.filter((path) => path === '/api/jobs/job-running').length;
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/jobs/job-running'),
    page.evaluate(() => window.dispatchEvent(new Event('online')))]);
  assert.ok(f.requests.filter((path) => path === '/api/jobs/job-running').length > detailRequests);
  assert.equal(await blocker.evaluate((node) => node === document.activeElement), true);
  await f.screenshot('task-workspace-queued-desktop.png');
  await blocker.click();
  await page.locator('#job-detail-task').getByText('Task A', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('task progress withdraws current guidance on detail failure and rejects unknown guidance versions', async (t) => {
  const f = await fixture(t), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.observation = { output_bytes: 12, guidance: { schema_version: 1, phase: 'executing', next_action: 'wait' } };
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  f.state.failDetail = true;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Observation unavailable', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Open blocking job', exact: true }).count(), 0);
  f.state.failDetail = false;
  job.observation.guidance = { schema_version: 99, phase: 'finished', next_action: 'none' };
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('State not confirmed', { exact: true }).waitFor();
  assert.equal(await page.locator('#job-progress-panel').textContent().then((text) => text.includes('No further action')), false);
  delete job.observation.guidance;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('State not confirmed', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

for (const locale of ['en', 'ru', 'de', 'es', 'fr']) test(`${locale}: task workspace localizes guidance while preserving evidence on mobile`, async (t) => {
  const messages = locale === 'en' ? {} : (await import(`../src/locales/${locale}.js`)).default;
  const label = (value) => messages[value] || value;
  const f = await fixture(t, { locale }), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.task = 'Inspect literal source: <img src=x onerror="window.unsafe=true">';
  job.observation = { output_bytes: 0, guidance: { schema_version: 1, phase: 'stopping', next_action: 'wait' } };
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('#mobile-jobs-tab').click();
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText(label('Stopping'), { exact: true }).waitFor();
  assert.equal(await page.locator('#job-detail-dialog .eyebrow').textContent(), label('TASK WORKSPACE'));
  assert.equal(await page.locator('#job-progress-panel h4').textContent(), label('Next step'));
  assert.equal(await page.locator('#job-detail-task').textContent(), job.task);
  assert.equal(await page.evaluate(() => window.unsafe), undefined);
  assert.equal(await page.locator('#job-detail-dialog').evaluate((node) => node.scrollWidth <= node.clientWidth + 1), true);
  await f.screenshot(`task-workspace-${locale}-mobile.png`);
  assert.deepEqual(f.mutations, []);
});


test('a host state failure withdraws visible guidance until a current detail succeeds', async (t) => {
  const f = await fixture(t), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.observation = { guidance: { schema_version: 1, phase: 'executing', next_action: 'wait' } };
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  f.state.failState = true;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Observation unavailable', { exact: true }).waitFor();
  assert.equal(await page.locator('#job-progress-panel').textContent().then((text) => text.includes('while the job continues')), false);
  f.state.failState = false;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('a report response determines availability even before the delayed current detail arrives', async (t) => {
  const f = await fixture(t, { jobs: [{ id: 'job-running', task: 'Task RUNNING', status: 'completed', project_id: 'workspace', provider_id: 'fcc' }] });
  f.held.set('detail:job-running', null); f.jobs[0].status = 'running';
  await f.open('RUNNING');
  await f.page.locator('.result-review').getByText('Awaiting a report', { exact: true }).waitFor();
  await f.release('detail:job-running');
  assert.deepEqual(f.mutations, []);
});


test('detail started before a host disconnect cannot restore assured progress after it arrives late', async (t) => {
  const f = await fixture(t), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.observation = { guidance: { schema_version: 1, phase: 'executing', next_action: 'wait' } };
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  await page.waitForLoadState('networkidle');
  f.held.set('detail:job-running', null);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  for (let tries = 0; typeof f.held.get('detail:job-running') !== 'function' && tries < 100; tries++) await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(typeof f.held.get('detail:job-running'), 'function');
  f.state.failState = true;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Observation unavailable', { exact: true }).waitFor();
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/jobs/job-running'),
    f.release('detail:job-running')]);
  await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('#job-progress-panel .task-phase').textContent(), 'Observation unavailable');
  f.state.failState = false;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('browser offline immediately withdraws guidance and rejects an earlier detail response', async (t) => {
  const f = await fixture(t), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.status = 'queued';
  job.observation = { guidance: { schema_version: 1, phase: 'queued', next_action: 'wait', related_job_id: 'job-a' } };
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Queued', { exact: true }).waitFor();
  await page.waitForLoadState('networkidle');
  f.held.set('detail:job-running', null);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  for (let tries = 0; typeof f.held.get('detail:job-running') !== 'function' && tries < 100; tries++) await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(typeof f.held.get('detail:job-running'), 'function');
  await page.evaluate(() => window.dispatchEvent(new Event('offline')));
  assert.equal(await page.locator('#host-status').textContent(), 'Refresh unavailable');
  assert.equal(await page.locator('#job-progress-panel .task-phase').textContent(), 'Observation unavailable');
  assert.equal(await page.getByRole('button', { name: 'Open blocking job', exact: true }).count(), 0);
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/jobs/job-running'),
    f.release('detail:job-running')]);
  await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('#job-progress-panel .task-phase').textContent(), 'Observation unavailable');
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Queued', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('a state read started before browser offline cannot reconnect the view', async (t) => {
  const f = await fixture(t), { page } = f;
  const job = f.jobs.find((item) => item.id === 'job-running');
  job.observation = { guidance: { schema_version: 1, phase: 'executing', next_action: 'wait' } };
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  await page.waitForLoadState('networkidle');
  let release, captured;
  const gate = new Promise((resolve) => { release = resolve; }), arrived = new Promise((resolve) => { captured = resolve; });
  await page.route('**/api/state', async (route) => { const response = await route.fetch(); captured(); await gate; await route.fulfill({ response }); });
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await arrived;
  const reads = f.requests.filter((path) => path === '/api/jobs/job-running').length;
  await page.evaluate(() => window.dispatchEvent(new Event('offline')));
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'), Promise.resolve().then(release)]);
  await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('#host-status').textContent(), 'Refresh unavailable');
  assert.equal(await page.locator('#job-progress-panel .task-phase').textContent(), 'Observation unavailable');
  assert.equal(f.requests.filter((path) => path === '/api/jobs/job-running').length, reads);
  await page.unroute('**/api/state');
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#job-progress-panel .task-phase').getByText('Executing', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('opening a retained task during host failure waits for fresh detail before asserting progress', async (t) => {
  const job = observedJob('job-running', 'queued', 'workspace', {
    observation: { guidance: { schema_version: 1, phase: 'queued', next_action: 'wait', related_job_id: 'job-a' } },
  });
  const f = await fixture(t, { jobs: [job] }), { page } = f;
  f.state.failState = true;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#host-status').getByText('Refresh unavailable', { exact: true }).waitFor();
  f.held.set('detail:job-running', null);
  await page.locator('#job-list [data-card-key="job-running"]').click();
  await page.locator('#job-progress-panel .task-phase').getByText('Observation unavailable', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Open blocking job', exact: true }).count(), 0);
  await f.release('detail:job-running');
  await page.locator('#job-progress-panel .task-phase').getByText('Queued', { exact: true }).waitFor();
  assert.deepEqual(f.mutations, []);
});

test('scheduler integration follows idle, active, retry and visibility cadence', async (t) => {
  const f = await fixture(t, { jobs: [], clock: true }), { page } = f;
  // A finished response does not mean refreshState has consumed it and reached
  // its scheduling finally block. Observe timer installation without changing
  // callbacks or delays; networkidle alone cannot establish this boundary.
  await page.evaluate(() => {
    const schedule = window.setTimeout;
    window.pollScheduleCount = 0;
    window.setTimeout = (callback, delay, ...args) => {
      const id = schedule(callback, delay, ...args);
      if ([3000, 6000, 12000, 15000, 24000, 30000].includes(delay)) window.pollScheduleCount++;
      return id;
    };
  });
  const scheduled = () => page.evaluate(() => window.pollScheduleCount);
  const settled = (before) => page.waitForFunction((count) => window.pollScheduleCount > count, before);
  const tick = async (ms, expectRead = false) => {
    const previous = await scheduled();
    const response = expectRead ? page.waitForResponse((item) => new URL(item.url()).pathname === '/api/state') : null;
    await page.clock.runFor(ms);
    if (response) { await (await response).finished(); await settled(previous); }
  };
  const count = () => f.requests.filter((path) => path === '/api/state').length;
  const refresh = async () => {
    const previous = await scheduled();
    await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
      page.evaluate(() => window.dispatchEvent(new Event('online')))]);
    await settled(previous);
  };
  await refresh(); let before = count();
  await tick(14999); assert.equal(count(), before, 'idle stays quiet before 15s');
  await tick(1, true); assert.equal(count(), before + 1, 'idle refreshes at 15s');
  f.jobs.push({ id: 'job-running', task: 'Active fixture', status: 'running', project_id: 'workspace', provider_id: 'fcc' });
  await refresh(); before = count();
  await tick(2999); assert.equal(count(), before, 'active waits 3s');
  await tick(1, true); assert.equal(count(), before + 1, 'active refreshes at 3s');
  f.state.failState = true; await refresh(); before = count();
  await tick(5999); assert.equal(count(), before, 'first error backs off 6s');
  await tick(1, true); assert.equal(count(), before + 1);
  before = count(); await tick(11999); assert.equal(count(), before, 'second error backs off 12s');
  await tick(1, true); assert.equal(count(), before + 1);
  f.state.failState = false; await refresh(); before = count();
  await tick(3000, true); assert.equal(count(), before + 1, 'success restores active cadence');
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  before = count(); await tick(60000); assert.equal(count(), before, 'hidden view cancels scheduled polling');
  const previous = await scheduled();
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
    page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
      document.dispatchEvent(new Event('visibilitychange'));
    })]);
  await settled(previous);
  assert.equal(count(), before + 1, 'visible refreshes immediately');
  assert.deepEqual(f.mutations, []);
});

test('page departure aborts pending reads and restored pages resume one fresh poll', async (t) => {
  const connections = [];
  const f = await fixture(t, { jobs: [], clock: true,
    terminals: [{ id: 'terminal-one', project_id: 'workspace', command_id: 'shell', state: 'running' }],
    commands: [{ id: 'shell', name: 'Shell' }], websocket: (route) => connections.push(route),
  }), { page } = f;
  await page.locator('#terminal-status').getByText('Connected · host session', { exact: true }).waitFor();
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => {
    const request = window.fetch;
    window.departureRead = { aborted: false, settled: false };
    window.fetch = (path, options) => {
      if (path !== '/api/state') return request(path, options);
      options.signal.addEventListener('abort', () => { window.departureRead.aborted = true; }, { once: true });
      return request(path, options).finally(() => { window.departureRead.settled = true; });
    };
  });
  f.held.set('state', null);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await f.waitForHeld('state');
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  connections[0].close();
  await page.locator('#terminal-status').getByText('Disconnected · retrying', { exact: true }).waitFor();
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
  assert.equal(await page.evaluate(() => window.departureRead.aborted), true, 'Departure cancels the old document read');
  await page.waitForFunction(() => window.departureRead.settled);
  await f.release('state');
  const reads = f.requests.filter((path) => path === '/api/state').length;
  await page.evaluate(() => {
    window.dispatchEvent(new Event('online'));
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.clock.runFor(60000);
  assert.equal(f.requests.filter((path) => path === '/api/state').length, reads, 'Departed document cannot repoll');
  assert.equal(connections.length, 1, 'Departed document cannot reconnect the terminal');
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
    page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })))]);
  await page.locator('#host-status').getByText('Connected to host', { exact: true }).waitFor();
  assert.equal(f.requests.filter((path) => path === '/api/state').length, reads + 1, 'Restoration performs exactly one fresh read');
  await page.locator('#terminal-status').getByText('Connected · host session', { exact: true }).waitFor();
  assert.equal(connections.length, 2, 'Restoration reconnects the existing host terminal once');
  assert.deepEqual(f.mutations, []);
});

function prRepairFeed() {
  const taskId = 'a'.repeat(32), missingTaskId = 'b'.repeat(32);
  const head = 'Implementation log <img src=x onerror="window.unsafe=true">\n';
  const tail = 'tail bytes\n';
  const omitted = 89, scanOmitted = 16 * 1024 * 1024 + 784;
  const retained = Buffer.byteLength(head) + Buffer.byteLength(tail);
  const original = retained + omitted, rawLimit = 2 * 1024 * 1024;
  const runs = [
    { role: 'implementation', round: 1, run_id: '20261217T120000Z-12345678', status: 'retained',
      original_bytes: original, retained_bytes: retained, truncated: true, omitted_bytes: omitted },
    { role: 'review', round: 1, run_id: '20261217T120100Z-87654321', status: 'scan_limit',
      original_bytes: scanOmitted, retained_bytes: 0, truncated: true, omitted_bytes: scanOmitted },
  ];
  const capture = { status: 'collected', matched_receipts: 2, unmatched_receipts: 0, collection_error_type: null };
  const outcome = { status: 'completed', diagnostic: 'candidate_ready_for_controller_adjudication', rounds: 1,
    review_verdict: 'approve', candidate_sha256: '3'.repeat(64), failed_check_count: 0,
    failure_diagnostic: null, independently_accepted: false };
  const session = {
    schema_version: 1, private: true, untrusted: true, acceptance_evidence: false,
    task_id: taskId, repository: 'owner/repo', pull_request: 7, base_sha: 'f'.repeat(40),
    raw_byte_limit: rawLimit, scan_limit_bytes: 16 * 1024 * 1024, retained_bytes: retained, truncated: true,
    capture, runs: [
      { ...runs[0], file: 'stdout.jsonl', sha256: '1'.repeat(64), retained_sha256: '2'.repeat(64),
        head_base64: Buffer.from(head).toString('base64'), head_bytes: Buffer.byteLength(head),
        tail_base64: Buffer.from(tail).toString('base64'), tail_bytes: Buffer.byteLength(tail),
        tail_offset: original - Buffer.byteLength(tail) },
      { ...runs[1], file: 'stdout.jsonl', sha256: null, retained_sha256: null,
        head_base64: '', head_bytes: 0, tail_base64: '', tail_bytes: 0, tail_offset: 0 },
    ], outcome,
  };
  const attempt = {
    schema_version: 1, untrusted: true, private: true, acceptance_evidence: false,
    task_id: taskId, repository: 'owner/repo', pull_request: 7, pr_url: 'https://github.com/owner/repo/pull/7',
    attempt: 1, status: 'completed', event: 'dispatched', reason: null, head_sha: 'e'.repeat(40),
    base_sha: 'f'.repeat(40), target_sha: null, updated_at: Date.parse('2026-12-17T12:00:00Z') / 1000,
    session: { available: true, schema_version: 1, private: true, untrusted: true, acceptance_evidence: false,
      task_id: taskId, repository: 'owner/repo', pull_request: 7, base_sha: 'f'.repeat(40),
      raw_byte_limit: rawLimit, retained_bytes: retained, truncated: true, capture, runs, outcome },
  };
  const missing = {
    ...attempt, task_id: missingTaskId, repository: 'owner/other', pull_request: 9,
    pr_url: 'https://github.com/owner/other/pull/9', attempt: 2, status: 'blocked',
    updated_at: Date.parse('2026-12-17T12:05:00Z') / 1000, session: { available: false },
  };
  return { attempts: [attempt, missing], sessions: { [taskId]: session }, taskId, missingTaskId,
    omitted, scanOmitted, retained, original, rawLimit, head, tail };
}

test('PR repair panel renders a test feed with PR links, untrusted transcripts and size limits', async (t) => {
  const feed = prRepairFeed(), f = await fixture(t, { prRepair: feed }), { page } = f;
  const panel = page.locator('#pr-repair-panel');
  const card = panel.locator(`[data-card-key="${feed.taskId}"]`), missing = panel.locator(`[data-card-key="${feed.missingTaskId}"]`);
  const format = (value) => value.toLocaleString('en-US');
  await panel.waitFor({ state: 'visible' });
  await card.waitFor();
  assert.equal(await page.locator('#pr-repair-count').textContent(), '2');
  const description = 'PR repair attempts from the private controller. Session transcripts are untrusted and are not acceptance evidence.';
  assert.equal((await panel.textContent()).split(description).length - 1, 1, 'The untrusted boundary is stated once');
  assert.match(await card.textContent(), /owner\/repo #7/);
  assert.match(await card.textContent(), /Attempt 1/);
  assert.match(await card.textContent(), new RegExp(`${format(feed.retained)} of ${format(feed.rawLimit)} bytes retained`));
  assert.match(await card.textContent(), new RegExp(`Truncated: ${format(feed.omitted + feed.scanOmitted)} bytes omitted\\.`));
  assert.match(await missing.textContent(), /owner\/other #9/);
  assert.match(await missing.textContent(), /No session transcript is retained for this attempt\./);
  const shot = async (name) => {
    const directory = process.env.WORKBENCH_UI_TEST_ARTIFACTS; if (!directory) return;
    await fs.mkdir(directory, { recursive: true, mode: 0o700 }); await page.screenshot({ path: path.join(directory, name) });
  };
  await panel.getByRole('button', { name: 'Refresh', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#pr-repair-refresh') === document.activeElement);
  await panel.scrollIntoViewIfNeeded(); await shot('pr-repair-panel-desktop.png');
  await card.click();
  const dialog = page.locator('#pr-repair-dialog');
  await dialog.waitFor({ state: 'visible' });
  await dialog.locator('pre.job-detail-output').first().waitFor();
  assert.ok(f.requests.includes(`/api/pr-repair/attempts/${feed.taskId}/session`));
  assert.equal(await dialog.locator('h2').textContent(), 'Untrusted PR repair session');
  assert.equal(await dialog.locator('.pr-repair-notice').textContent(), 'Untrusted session transcripts. Private data; not acceptance evidence.');
  const link = dialog.getByRole('link', { name: 'View pull request', exact: true });
  assert.equal(await link.getAttribute('href'), 'https://github.com/owner/repo/pull/7');
  assert.equal(await link.getAttribute('target'), '_blank');
  assert.equal(await link.getAttribute('rel'), 'noopener noreferrer');
  assert.equal(await dialog.locator('.pr-repair-run-head h3').first().textContent(), `Run implementation, round 1, ${format(feed.original)} bytes`);
  assert.doesNotMatch(await dialog.textContent(), /Session runs/);
  const transcript = await dialog.locator('pre.job-detail-output').first().textContent();
  assert.ok(transcript.includes(feed.head.trimEnd()));
  assert.ok(transcript.includes(`Truncated: ${format(feed.omitted)} bytes omitted.`));
  assert.ok(transcript.includes(feed.tail.trimEnd()));
  assert.match(await dialog.textContent(), new RegExp(`Truncated: ${format(feed.scanOmitted)} bytes omitted\\.`));
  assert.equal(await dialog.locator('.pr-repair-run-head .job-status').nth(1).textContent(), 'scan limit');
  assert.equal(await dialog.locator('img').count(), 0);
  assert.equal(await page.evaluate(() => window.unsafe), undefined);
  await shot('pr-repair-session-desktop.png');
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth + 1), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
  await shot('pr-repair-session-mobile.png');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('#pr-repair-dialog').open && document.querySelector('#pr-repair-dialog').textContent === '');
  assert.deepEqual(f.mutations, []);
});

test('PR repair feed failures preserve retained attempts; session expiry clears private data', async (t) => {
  const feed = prRepairFeed(), f = await fixture(t, { prRepair: feed }), { page } = f;
  const panel = page.locator('#pr-repair-panel'), card = panel.locator(`[data-card-key="${feed.taskId}"]`), dialog = page.locator('#pr-repair-dialog');
  await card.waitFor();
  f.state.failPrRepair = true;
  await panel.getByRole('button', { name: 'Refresh', exact: true }).click();
  await panel.locator('.pr-repair-panel-notice').getByText('PR repair session feed is unavailable.', { exact: true }).waitFor();
  assert.equal(await card.count(), 1, 'A transient feed failure keeps the last retained snapshot');
  f.state.failPrRepairSession = true;
  await card.click();
  await dialog.waitFor({ state: 'visible' });
  await dialog.getByText('PR repair session is unavailable.', { exact: true }).waitFor();
  assert.equal(await dialog.locator('.pr-repair-notice').textContent(), 'Untrusted session transcripts. Private data; not acceptance evidence.');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('#pr-repair-dialog').open && document.querySelector('#pr-repair-dialog').textContent === '');
  f.state.authenticated = false;
  await page.locator('#open-access').click();
  await page.waitForSelector('#login-screen:not([hidden])');
  assert.equal(await panel.evaluate((node) => node.hidden), true);
  assert.equal(await panel.textContent(), '');
  assert.equal(await dialog.textContent(), '');
  await page.locator('#login-token').fill('fixture-only');
  await page.locator('#login-form [type=submit]').click();
  await page.waitForSelector('#app:not([hidden])');
  await panel.locator('.pr-repair-panel-notice').getByText('PR repair session feed is unavailable.', { exact: true }).waitFor();
  assert.equal(await page.locator('#pr-repair-count').textContent(), '0');
  assert.equal(await card.count(), 0);
  assert.deepEqual(f.mutations, ['/api/login']);
});

test('real reload aborts the departing read and the new document observes fresh state', async (t) => {
  const f = await fixture(t, { jobs: [], clock: true }), { page } = f;
  await page.waitForLoadState('networkidle');
  f.held.set('state', null);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await f.waitForHeld('state');
  const completeOldRead = f.held.get('state'); f.held.delete('state');
  const reads = f.requests.filter((path) => path === '/api/state').length;
  f.state.projects[0].name = 'Reloaded workspace';
  await page.reload(); await page.waitForSelector('#app:not([hidden])');
  assert.equal(f.state.cancelledStateReads, 1, 'The server observes the old read close before its response is sent');
  completeOldRead();
  assert.equal(f.requests.filter((path) => path === '/api/state').length, reads + 1, 'The new document gets a fresh state');
  assert.equal(await page.locator('#project-name').textContent(), 'Reloaded workspace');
  assert.deepEqual(f.mutations, []);
});

test('only the current cancelled navigation resumes polling; same-document navigation stays active', async (t) => {
  const f = await fixture(t, { jobs: [], clock: true }), { page } = f;
  await page.waitForLoadState('networkidle');
  if (!await page.evaluate(() => Boolean(window.navigation))) {
    const before = f.requests.filter((path) => path === '/api/state').length;
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
    await page.clock.runFor(60000);
    assert.equal(f.requests.filter((path) => path === '/api/state').length, before);
    await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
      page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })))]);
    assert.equal(f.requests.filter((path) => path === '/api/state').length, before + 1, 'Legacy browser restores through page lifecycle events');
    return;
  }
  const reads = () => f.requests.filter((path) => path === '/api/state').length;
  let before = reads();
  await page.evaluate(() => {
    window.navigationSignals = [];
    window.testNavigate = (sameDocument = false, downloadRequest = null) => {
      const controller = new AbortController(), event = new Event('navigate');
      Object.defineProperties(event, { destination: { value: { sameDocument } }, downloadRequest: { value: downloadRequest }, signal: { value: controller.signal } });
      window.navigationSignals.push(controller); window.navigation.dispatchEvent(event);
    };
    window.testNavigate(); window.testNavigate(); window.navigationSignals[0].abort();
  });
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.clock.runFor(60000);
  assert.equal(reads(), before, 'Superseded navigation cannot resume polling');
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
    page.evaluate(() => window.navigationSignals[1].abort())]);
  assert.equal(reads(), before + 1, 'Cancelling the current navigation resumes one read');
  before = reads();
  await page.evaluate(() => { window.testNavigate(true); window.testNavigate(false, 'fixture.txt'); });
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
    page.evaluate(() => window.dispatchEvent(new Event('online')))]);
  assert.equal(reads(), before + 1, 'Same-document and download navigations do not suspend observations');
  before = reads();
  let releaseAccess, accessArrived;
  const accessGate = new Promise((resolve) => { releaseAccess = resolve; });
  const accessStarted = new Promise((resolve) => { accessArrived = resolve; });
  await page.route('**/api/access', async (route) => { accessArrived(); await accessGate; await route.continue(); });
  await page.locator('#open-access').click(); await accessStarted;
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
    page.evaluate(() => { window.testNavigate(); window.navigationSignals.at(-1).abort(); })]);
  const accessResponse = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/access');
  releaseAccess(); await (await accessResponse).finished();
  await page.locator('#access-content:not([hidden])').waitFor();
  assert.equal(await page.locator('#access-error').isVisible(), false, 'Panel read survives navigation cancellation without a false timeout');
  assert.equal(reads(), before + 1);
  before = reads();
  const originalURL = page.url();
  await Promise.all([page.waitForResponse((response) => new URL(response.url()).pathname === '/api/state'),
    page.evaluate(() => {
      window.navigation.addEventListener('navigate', (event) => event.preventDefault(), { once: true });
      const navigation = window.navigation.navigate('/?cancelled-navigation');
      navigation.committed.catch(() => {}); navigation.finished.catch(() => {});
    })]);
  assert.equal(page.url(), originalURL, 'A real cancelled navigation keeps the existing document');
  assert.equal(reads(), before + 1, 'A real navigation cancellation resumes observations');
  assert.deepEqual(f.mutations, []);
});
