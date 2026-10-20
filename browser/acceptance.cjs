// Real MV3/controller acceptance in an ephemeral profile; native transport is synthetic.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const http = require('node:http')
const crypto = require('node:crypto')
const { once } = require('node:events')

async function main() {
  assert.equal(process.env.CI_BROWSER_ENGINE, 'chromium', 'MV3 requires Chromium')
  assert(!process.env.CI_BROWSER_CHANNEL, 'Branded side-loading is not qualified')
  const playwright = require(process.env.CI_PLAYWRIGHT_MODULE)
  const output = process.env.CI_BROWSER_DIAGNOSTICS
  fs.mkdirSync(output, { recursive: true })
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'extension-acceptance-'))
  const extension = path.join(temporary, 'extension')
  const original = path.join(__dirname, 'extension')
  fs.cpSync(original, extension, { recursive: true })
  const sourceHashes = Object.fromEntries(fs.readdirSync(original).sort().filter(name => fs.statSync(path.join(original, name)).isFile())
    .map(name => [name, crypto.createHash('sha256').update(fs.readFileSync(path.join(original, name))).digest('hex')]))
  const server = http.createServer((_request, response) => {
    response.writeHead(200, { 'Content-Type': 'text/html' })
    response.end(`<!doctype html><meta charset="utf-8"><title>Offline acceptance form</title>
      <h1>Synthetic form</h1><form id="form"><label id="field-label">Display name<input name="name" required></label>
      <label><span hidden>Hidden helper</span>Mode<select name="mode"><option value="one">One</option><option value="two">Two</option></select></label>
      <label><input type="checkbox" name="agreed">Accept fixture</label><button type="submit">Submit fixture</button></form>
      <button id="rename">Rename field</button><p id="result">Not submitted</p><div style="height:1800px"></div><p>Bottom marker</p>
      <script>form.onsubmit=e=>{e.preventDefault();result.textContent='Submitted '+form.elements.name.value+' '+form.elements.mode.value+' '+form.elements.agreed.checked};
      rename.onclick=()=>{document.getElementById('field-label').firstChild.textContent='Different purpose'}</script>`)
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const origin = `http://127.0.0.1:${server.address().port}`
  const manifest = JSON.parse(fs.readFileSync(path.join(extension, 'manifest.json')))
  // Grant only this disposable fixture, never a live account or arbitrary site.
  manifest.host_permissions = [`${origin}/*`]
  fs.writeFileSync(path.join(extension, 'manifest.json'), JSON.stringify(manifest))
  const shim = `
    self.__acceptanceNative = { listeners: [], replies: {}, disconnects: [] };
    Object.defineProperty(chrome.runtime, 'connectNative', { value(name) {
      if (name !== 'com.victron.claude_harness') throw Error('Unexpected native host');
      return { onMessage: { addListener(fn) { self.__acceptanceNative.listeners.push(fn); } },
        onDisconnect: { addListener(fn) { self.__acceptanceNative.disconnects.push(fn); } },
        postMessage(message) { self.__acceptanceNative.replies[message.id] = message; } };
    } });
  `
  fs.writeFileSync(path.join(extension, 'background.js'), shim + fs.readFileSync(path.join(original, 'background.js'), 'utf8'))
  let context
  const errors = [], blocked = [], scenarios = []
  let counter = 0
  try {
    context = await playwright.chromium.launchPersistentContext(path.join(temporary, 'profile'), {
      headless: true, channel: 'chromium',
      args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`],
    })
    context.setDefaultTimeout(10000)
    context.setDefaultNavigationTimeout(15000)
    await context.tracing.start({ screenshots: true, snapshots: true, sources: true })
    context.on('page', page => page.on('pageerror', error => errors.push(String(error))))
    await context.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin === origin || url.protocol === 'chrome-extension:') return route.continue()
      blocked.push(url.origin)
      return route.abort()
    })
    const worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker')
    assert(worker.url().startsWith('chrome-extension://'))
    const extensionId = worker.url().split('/')[2]
    const extensionOrigin = `chrome-extension://${extensionId}`
    async function rpc(method, args = {}, session = 'acceptance-a', profile = 'control') {
      const id = `fixture-${++counter}`
      const message = { id, method, arguments: args, session, profile, expiresAt: Date.now() + 9000 }
      const response = await worker.evaluate(async message => {
        const fixture = self.__acceptanceNative
        if (fixture.listeners.length !== 1) throw Error('Synthetic native boundary not active')
        fixture.listeners[0](message)
        const deadline = Date.now() + 10000
        while (!fixture.replies[message.id] && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 20))
        const response = fixture.replies[message.id]
        delete fixture.replies[message.id]
        if (!response) throw Error('Native request did not complete')
        return response
      }, message)
      if (response.error) throw Error(response.error)
      return response.result
    }
    async function scenario(name, action) {
      await action()
      assert.deepEqual(errors, [])
      scenarios.push(name)
      console.log(`PASS ${name}`)
    }
    let first, second, snapshot
    const personal = await context.newPage()
    await personal.goto(origin)
    const personalId = await worker.evaluate(async origin => (await chrome.tabs.query({})).find(tab => tab.url === `${origin}/`).id, origin)
    await scenario('real MV3 worker reports capabilities through native request dispatch', async () => {
      const status = await rpc('browser_status')
      assert.equal(status.extensionVersion, manifest.version)
      assert.equal(status.capabilities.formSubmit, true)
      assert.deepEqual(status.grantedOrigins, [`${origin}/*`])
    })
    await scenario('personal tabs and observe-only sessions cannot be mutated', async () => {
      await assert.rejects(rpc('browser_close', { tabId: personalId }), /not owned/)
      await assert.rejects(rpc('browser_open', { url: origin }, 'observer', 'observe'), /Observe/)
      assert(!personal.isClosed())
    })
    await scenario('task-owned tabs share a real Chrome tab group', async () => {
      first = await rpc('browser_open', { url: origin, groupTitle: 'Acceptance', color: 'cyan' })
      second = await rpc('browser_open', { url: `${origin}/second`, groupTitle: 'Acceptance', color: 'cyan' })
      assert.equal(first.groupId, second.groupId)
      assert.equal((await rpc('browser_tabs')).tabs.length, 2)
      await assert.rejects(rpc('browser_close', { tabId: first.id }, 'acceptance-b'), /not owned/)
    })
    await scenario('isolated content script reads real accessible form elements', async () => {
      snapshot = await rpc('browser_snapshot', { tabId: first.id })
      assert.equal(snapshot.title, 'Offline acceptance form')
      assert(snapshot.elements.some(element => element.name === 'Display name'))
      assert(snapshot.elements.some(element => element.name === 'Mode'))
    })
    async function action(method, name, extra = {}) {
      snapshot = await rpc('browser_snapshot', { tabId: first.id })
      const element = snapshot.elements.find(item => item.name === name)
      assert(element, `Missing real form element ${name}`)
      return rpc(method, { tabId: first.id, snapshotId: snapshot.snapshotId, elementId: element.elementId, ...extra })
    }
    await scenario('real input select checkbox and submit events update the fixture', async () => {
      assert.equal((await action('browser_fill', 'Display name', { value: 'Synthetic user' })).valueMatchesInput, true)
      assert.equal((await action('browser_select', 'Mode', { value: 'two' })).valueMatchesInput, true)
      assert.equal((await action('browser_check', 'Accept fixture', { checked: true })).matchesRequested, true)
      assert.equal((await action('browser_submit', 'Submit fixture')).submitEventObserved, true)
      assert.match((await rpc('browser_snapshot', { tabId: first.id })).text, /Submitted Synthetic user two true/)
    })
    await scenario('stale DOM identity is rejected before editing another field', async () => {
      const before = await rpc('browser_snapshot', { tabId: first.id })
      const field = before.elements.find(item => item.name === 'Display name')
      const taskPage = context.pages().find(page => page !== personal && page.url() === `${origin}/`)
      assert(taskPage, 'Task-owned fixture page exists')
      await taskPage.getByRole('button', { name: 'Rename field', exact: true }).click()
      await assert.rejects(rpc('browser_fill', { tabId: first.id, snapshotId: before.snapshotId, elementId: field.elementId, value: 'Wrong edit' }), /changed/)
    })
    await scenario('document scrolling changes the real browser position', async () => {
      const before = await rpc('browser_snapshot', { tabId: first.id })
      assert.equal((await rpc('browser_scroll', { tabId: first.id, snapshotId: before.snapshotId, direction: 'down', amount: 600 })).changed, true)
    })
    await scenario('privileged URLs and mixed-ownership groups are rejected', async () => {
      await assert.rejects(rpc('browser_navigate', { tabId: first.id, url: 'file:///fixture' }), /Only|Unsupported|http/i)
      await assert.rejects(rpc('browser_group', { tabIds: [first.id, personalId] }), /not owned/)
    })
    await scenario('production popup renders bridge state and safe unsupported-page controls', async () => {
      const popup = await context.newPage()
      await popup.goto(`chrome-extension://${extensionId}/popup.html`)
      await popup.getByText('Local bridge connected', { exact: true }).waitFor()
      assert.equal(await popup.locator('#allow').isDisabled(), true)
      assert.equal(await popup.locator('#adopt').isDisabled(), true)
      assert((await popup.locator('#session option').allTextContents()).includes('acceptance-a'))
      await popup.screenshot({ path: path.join(output, 'popup.png') })
    })
    await scenario('closing owned tabs preserves unrelated tabs and external isolation', async () => {
      await rpc('browser_close', { tabId: first.id })
      await rpc('browser_close', { tabId: second.id })
      assert.equal((await rpc('browser_tabs')).tabs.length, 0)
      assert(!personal.isClosed())
      assert.deepEqual(blocked, [])
    })
    const runtimePath = path.join(output, 'runtime.json')
    const runtime = fs.existsSync(runtimePath) ? JSON.parse(fs.readFileSync(runtimePath)) : { sourceSha: 'local' }
    fs.writeFileSync(process.env.CI_BROWSER_EVIDENCE, JSON.stringify({ ...runtime, engine: 'chromium',
      browserVersion: context.browser().version(), testsPassed: scenarios.length, testsFailed: 0, scenarios,
      extensionSource: sourceHashes, fixtureBoundaries: ['synthetic native host', 'loopback-only site permission'], extensionOrigin,
    }, null, 2))
  } catch (error) {
    fs.writeFileSync(path.join(output, 'failure.json'), JSON.stringify({ message: String(error), errors, blocked, scenarios }, null, 2))
    throw error
  } finally {
    if (context) {
      await context.tracing.stop({ path: path.join(output, 'trace.zip') }).catch(() => {})
      await context.close()
    }
    await new Promise(resolve => server.close(resolve))
    fs.rmSync(temporary, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
