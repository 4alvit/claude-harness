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
  const server = http.createServer((request, response) => {
    response.writeHead(200, { 'Content-Type': 'text/html' })
    if (request.url === '/compact') {
      response.end(`<!doctype html><meta charset="utf-8"><title>Compact snapshot acceptance</title>
        <style>body{margin:16px;font:14px sans-serif}form{width:800px}label{display:inline-block;margin:5px}button{margin:5px}
        #suggestions:empty{display:none}#suggestions{height:24px}#overlay{position:fixed;inset:0;z-index:10000;background:white}</style>
        <h1>Visible fixture heading</h1><form id="settings"><p id="account">Account A: allowed setting</p>
        <label>Route query<input id="query" role="combobox" aria-controls="suggestions" autocomplete="off"></label>
        <div id="suggestions" role="listbox"></div>
        <label>Private field<input id="private" type="password" value="SYNTHETIC_PASSWORD_DO_NOT_EXPOSE"></label>
        <label>Read-only note<input id="readonly" readonly value="SYNTHETIC_FIELD_VALUE_DO_NOT_EXPOSE"></label>
        <label>Hidden value<input type="hidden" value="SYNTHETIC_HIDDEN_DO_NOT_EXPOSE"></label>
        <label><input id="extra" type="checkbox">Extra filter</label>
        <label>Connection mode<select id="mode"><option value="one">One</option><option value="two">Two</option></select></label>
        <button id="save" type="submit">Save fixture</button><button id="ordinary" type="button">Ordinary action</button>
        <button id="disabled" type="button" disabled>Disabled action</button></form>
        <section role="region"><div id="editor" contenteditable="true">SYNTHETIC_EDITABLE_DO_NOT_EXPOSE</div></section>
        <p id="outside">Unrelated ticker: zero</p><p id="result">No action yet</p>
        <div style="height:1800px"></div><article id="long-copy">Offscreen article marker ${'Background reference text. '.repeat(900)}</article>
        <div><button id="offscreen">Offscreen action</button></div>
        <script>
          window.fixture={clicks:0,submits:0,delay:80,noSuggestions:false,replaceQuery:false};
          const query=document.getElementById('query'),suggestions=document.getElementById('suggestions');
          document.getElementById('ordinary').onclick=()=>{fixture.clicks++;document.getElementById('result').textContent='Action '+fixture.clicks};
          document.getElementById('offscreen').onclick=()=>fixture.clicks++;
          document.getElementById('settings').onsubmit=event=>{event.preventDefault();fixture.submits++};
          query.oninput=()=>{
            suggestions.replaceChildren();
            if(fixture.replaceQuery){query.replaceWith(query.cloneNode(true));return}
            if(!fixture.noSuggestions)setTimeout(()=>{
              const option=document.createElement('div');option.setAttribute('role','option');option.textContent='Alpha City';
              suggestions.replaceChildren(option);
            },fixture.delay);
          };
        </script>`)
      return
    }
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
  const errors = [], blocked = [], scenarios = [], measurements = {}
  let counter = 0
  try {
    context = await playwright.chromium.launchPersistentContext(path.join(temporary, 'profile'), {
      headless: true, channel: 'chromium',
      viewport: { width: 1000, height: 700 },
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
    await rpc('browser_navigate', { tabId: second.id, url: `${origin}/compact` })
    await rpc('browser_snapshot', { tabId: second.id })
    const compactPage = context.pages().find(page => page.url() === `${origin}/compact`)
    assert(compactPage, 'Compact fixture belongs to the second task tab')
    async function compactSnapshot(mode = 'interactive') {
      return rpc('browser_snapshot', { tabId: second.id, ...(mode === undefined ? {} : { mode }) })
    }
    function control(observation, name) {
      const row = observation.elements.find(element => element.name === name)
      assert(row, `Missing ${name} in ${observation.mode || 'default'} snapshot`)
      return { tabId: second.id, snapshotId: observation.snapshotId, elementId: row.elementId }
    }
    await scenario('compact viewport snapshots reduce payload while default remains full', async () => {
      const initial = await rpc('browser_snapshot', { tabId: second.id })
      const full = await compactSnapshot('full')
      const compact = await compactSnapshot()
      assert.equal(initial.text, full.text, 'Omitted mode must preserve the full text default')
      assert.deepEqual(initial.elements, full.elements, 'Omitted mode must preserve full element enumeration')
      assert.match(full.text, /Offscreen article marker/)
      assert(full.elements.some(element => element.name === 'Offscreen action'))
      assert.match(compact.text, /Visible fixture heading/)
      assert.doesNotMatch(compact.text, /Offscreen article marker|Background reference text/)
      assert.doesNotMatch(JSON.stringify(compact), /SYNTHETIC_EDITABLE_DO_NOT_EXPOSE/, 'Editable text must not leak through the element name fallback')
      assert(!compact.elements.some(element => element.name === 'Offscreen action'))
      assert(compact.text.length <= 6000)
      for (const snapshot of [initial, full, compact]) {
        assert.doesNotMatch(JSON.stringify(snapshot), /SYNTHETIC_(PASSWORD|FIELD_VALUE|HIDDEN)_DO_NOT_EXPOSE/)
      }
      const fullBytes = Buffer.byteLength(JSON.stringify(full))
      const interactiveBytes = Buffer.byteLength(JSON.stringify(compact))
      assert(interactiveBytes < fullBytes / 2, `Expected fixture payload reduction: ${interactiveBytes} / ${fullBytes}`)
      Object.assign(measurements, { fullBytes, interactiveBytes, reductionPercent: +(100 * (1 - interactiveBytes / fullBytes)).toFixed(1), fullElements: full.elements.length, interactiveElements: compact.elements.length })
      console.log(`MEASURE compact snapshot ${JSON.stringify(measurements)}`)
    })
    await scenario('operation hints describe executable control kinds without exposing field values', async () => {
      const observed = await compactSnapshot()
      const operations = name => observed.elements.find(row => row.name === name).supportedOperations
      assert(operations('Route query').includes('browser_fill'))
      assert(operations('Extra filter').includes('browser_check'))
      assert(!operations('Extra filter').includes('browser_fill'))
      assert(operations('Connection mode').includes('browser_select'))
      assert(!operations('Connection mode').includes('browser_fill'))
      assert(!operations('Read-only note').includes('browser_fill'))
      assert(!operations('Private field').includes('browser_fill'))
      assert(!operations('Private field').includes('browser_submit'))
      assert.deepEqual(operations('Disabled action'), [])
      assert(operations('Save fixture').includes('browser_submit'))
    })
    await scenario('offscreen and covered controls cannot be mutated from a snapshot', async () => {
      const full = await compactSnapshot('full')
      await assert.rejects(rpc('browser_click', control(full, 'Offscreen action')), /viewport|visible|covered|point|unavailable/i)
      const observed = await compactSnapshot()
      await compactPage.evaluate(() => {
        const overlay = document.createElement('div'); overlay.id = 'overlay'; document.body.append(overlay)
      })
      await assert.rejects(rpc('browser_click', control(observed, 'Ordinary action')), /covered|point|unavailable/i)
      assert.equal(await compactPage.evaluate(() => fixture.clicks), 0)
      await compactPage.locator('#overlay').evaluate(element => element.remove())
    })
    await scenario('identical replacement and changed nearby context reject stale mutations', async () => {
      const beforeClone = await compactSnapshot()
      await compactPage.locator('#extra').evaluate(element => element.replaceWith(element.cloneNode(true)))
      await assert.rejects(rpc('browser_check', { ...control(beforeClone, 'Extra filter'), checked: true }), /changed|unavailable/i)
      assert.equal(await compactPage.locator('#extra').isChecked(), false)
      const beforeContext = await compactSnapshot()
      await compactPage.locator('#account').evaluate(element => { element.textContent = 'Account B: different setting' })
      await assert.rejects(rpc('browser_click', control(beforeContext, 'Ordinary action')), /changed|context/i)
      assert.equal(await compactPage.evaluate(() => fixture.clicks), 0)
    })
    await scenario('unrelated updates and target movement preserve the observed node', async () => {
      const before = await compactSnapshot()
      await compactPage.evaluate(() => {
        document.getElementById('outside').textContent = 'Unrelated ticker: one'
        document.getElementById('ordinary').style.transform = 'translateX(20px)'
      })
      assert.equal((await rpc('browser_click', control(before, 'Ordinary action'))).dispatched, true)
      assert.equal(await compactPage.evaluate(() => fixture.clicks), 1)
      await assert.rejects(rpc('browser_click', control(before, 'Ordinary action')), /Snapshot|snapshot/)
      assert.equal(await compactPage.evaluate(() => fixture.clicks), 1, 'Consumed snapshot must not replay the click')
    })
    await scenario('combobox readback waits for a visible associated option without replaying input', async () => {
      const before = await compactSnapshot()
      await rpc('browser_fill', { ...control(before, 'Route query'), value: 'Alpha' })
      const after = await compactSnapshot()
      assert.equal(after.readiness.condition, 'autocomplete_options')
      assert.equal(after.readiness.status, 'ready')
      assert.match(after.text, /Alpha City/)
      assert.equal(await compactPage.locator('#query').inputValue(), 'Alpha')
      measurements.autocompleteReadyWaitedMs = after.readiness.waitedMs
      const again = await compactSnapshot()
      assert.equal(again.readiness.status, 'not_applicable', 'Only the next observation consumes pending readiness')
    })
    await scenario('missing combobox options return a bounded timeout rather than false readiness', async () => {
      await compactPage.evaluate(() => {
        fixture.noSuggestions = true
        const unrelated = document.createElement('div')
        unrelated.id = 'unrelated-option'; unrelated.setAttribute('role', 'option'); unrelated.textContent = 'Unrelated menu option'
        document.getElementById('outside').append(unrelated)
      })
      const before = await compactSnapshot()
      await rpc('browser_fill', { ...control(before, 'Route query'), value: 'No match' })
      const started = Date.now()
      const after = await compactSnapshot()
      assert.equal(after.readiness.status, 'timeout')
      assert.equal(after.readiness.condition, 'autocomplete_options')
      assert.doesNotMatch(after.text, /Alpha City/)
      assert.match(after.text, /Unrelated menu option/, 'An unrelated visible option must not satisfy combobox readiness')
      assert(Date.now() - started < 2500, 'Readiness must not hang the next observation')
      measurements.autocompleteTimeoutWaitedMs = after.readiness.waitedMs
      await compactPage.locator('#unrelated-option').evaluate(element => element.remove())
    })
    await scenario('combobox replacement while dispatching is reported without retrying input', async () => {
      await compactPage.evaluate(() => { fixture.replaceQuery = true })
      const before = await compactSnapshot()
      await rpc('browser_fill', { ...control(before, 'Route query'), value: 'Replacement' })
      const after = await compactSnapshot()
      assert.equal(after.readiness.status, 'target_changed')
      assert.equal(await compactPage.locator('#query').inputValue(), 'Replacement')
    })
    await scenario('a field becoming readonly is rejected before any text mutation', async () => {
      const before = await compactSnapshot()
      await compactPage.locator('#query').evaluate(element => { element.readOnly = true })
      await assert.rejects(rpc('browser_fill', { ...control(before, 'Route query'), value: 'Unexpected edit' }), /changed|unavailable|supported/i)
      assert.equal(await compactPage.locator('#query').inputValue(), 'Replacement')
      await compactPage.locator('#query').evaluate(element => { element.readOnly = false })
    })
    await scenario('viewport filtering precedes the element cap and reports actual truncation', async () => {
      await compactPage.evaluate(() => {
        const container = document.createElement('div'); container.id = 'many-offscreen'
        container.style.cssText = 'position:absolute;left:0;top:2000px'
        for (let index = 0; index < 230; index++) {
          const button = document.createElement('button'); button.textContent = `Offscreen cap ${index}`
          container.append(button)
        }
        document.body.prepend(container)
      })
      const full = await compactSnapshot('full')
      assert.equal(full.elements.length, 200)
      assert.equal(full.truncated, true)
      const compact = await compactSnapshot()
      assert(compact.elements.some(element => element.name === 'Route query'))
      assert(!compact.elements.some(element => element.name.startsWith('Offscreen cap ')))
      assert.equal(compact.truncated, false)
      await compactPage.locator('#many-offscreen').evaluate(element => element.remove())
    })
    await scenario('a late change beyond the private context limit cannot authorize a mutation', async () => {
      await compactPage.evaluate(() => {
        const form = document.createElement('form'); form.id = 'oversized-context'
        form.style.cssText = 'position:fixed;left:0;top:0;background:white'
        const button = document.createElement('button'); button.type = 'button'; button.textContent = 'Large context action'
        button.onclick = () => fixture.clicks++
        const text = document.createElement('p'); text.textContent = 'Large context reference. '.repeat(1000)
        const tail = document.createElement('p'); tail.id = 'context-tail'; tail.textContent = 'Account A: original instruction'
        form.append(button, text, tail); document.body.append(form)
      })
      const before = await compactSnapshot()
      const target = before.elements.find(element => element.name === 'Large context action')
      assert.equal(target.contextTruncated, true)
      assert.deepEqual(target.supportedOperations, [])
      await compactPage.locator('#context-tail').evaluate(element => { element.textContent = 'Account B: changed instruction' })
      await assert.rejects(rpc('browser_click', control(before, 'Large context action')), /context.*large/i)
      assert.equal(await compactPage.evaluate(() => fixture.clicks), 1)
      await compactPage.locator('#oversized-context').evaluate(element => element.remove())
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
      measurements,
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
