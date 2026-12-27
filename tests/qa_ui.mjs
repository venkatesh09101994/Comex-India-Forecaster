/**
 * CDP E2E smoke test for the packaged Comex India Forecaster app.
 * Usage: node tests/qa_ui.mjs [port]
 * Launch app with --remote-debugging-port=<port> first.
 */
const PORT = Number(process.env.CDP_PORT || process.argv[2] || 9222)
let list
for (let i = 0; i < 40; i++) {
  try {
    list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()
    if (list.some(t => t.type === 'page' && t.url.includes('index.html'))) break
  } catch {}
  await new Promise(r => setTimeout(r, 1000))
}
const page = list?.find(t => t.type === 'page' && t.url.includes('index.html'))
if (!page) throw new Error('No renderer page found on port ' + PORT)
const ws = new WebSocket(page.webSocketDebuggerUrl)
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej })

let id = 0
const pending = new Map()
const logs = []
const exceptions = []
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const mid = ++id
    pending.set(mid, { resolve, reject })
    ws.send(JSON.stringify({ id: mid, method, params }))
  })
}
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data)
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id); pending.delete(msg.id)
    msg.error ? p.reject(new Error(JSON.stringify(msg.error))) : p.resolve(msg.result)
  } else if (msg.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(msg.params.type)) {
    logs.push(`[${msg.params.type}] ` + msg.params.args.map(a => a.value ?? a.description).join(' '))
  } else if (msg.method === 'Runtime.exceptionThrown') {
    exceptions.push(msg.params.exceptionDetails.text + ' ' + (msg.params.exceptionDetails.exception?.description || ''))
  }
}
await send('Runtime.enable')
await send('Page.enable')
const sleep = ms => new Promise(r => setTimeout(r, ms))
async function evalJS(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
  if (r.exceptionDetails) throw new Error('eval error: ' + JSON.stringify(r.exceptionDetails))
  return r.result.value
}
async function click(label) {
  await evalJS(`Array.from(document.querySelectorAll('button')).find(b => b.textContent.trim() === ${JSON.stringify(label)}).click()`)
}
async function waitReady(timeout = 30000) {
  const t0 = Date.now()
  while (Date.now() - t0 < timeout) {
    const s = await evalJS(`({
      dir: document.querySelector('.forecast-dir')?.textContent?.trim(),
      sync: document.querySelector('.status')?.textContent?.trim(),
      updated: document.body.innerText.includes('Updating...')
    })`)
    if (s.dir && s.dir !== 'Loading...' && !s.updated && !s.sync?.includes('Syncing')) return s
    await sleep(400)
  }
  throw new Error('Timed out waiting for UI ready')
}
let failed = 0
function check(name, cond, detail = '') {
  console.log((cond ? 'PASS' : 'FAIL'), name, detail)
  if (!cond) failed++
}
async function snapshot() {
  return evalJS(`({
    text: document.body.innerText,
    title: document.querySelector('.chart-panel .panel-title')?.textContent?.trim(),
    dir: document.querySelector('.forecast-dir')?.textContent?.trim(),
    zone: document.querySelector('.zone-pill')?.textContent?.trim(),
    canvas: document.querySelectorAll('canvas').length,
    status: document.querySelector('.status')?.textContent?.trim(),
    active: Array.from(document.querySelectorAll('.seg button.active')).map(b => b.textContent.trim())
  })`)
}

const s1 = await waitReady()
const v1 = await snapshot()
check('initial load: gold 30D title', v1.title === 'Gold implied Indian price & forecast', v1.title)
check('initial load: active controls', v1.active.join(',') === 'Gold,30D', v1.active.join(','))
check('initial load: direction', ['UP', 'DOWN', 'FLAT'].includes(v1.dir), v1.dir)
check('initial load: trade zone shown', /Low-confidence zone|Actionable signal/.test(v1.zone || ''), v1.zone)
check('initial load: no error panel', !v1.text.includes('Could not load data'))
check('initial load: status synced', /Synced|Cached data/.test(v1.status), v1.status)
check('initial load: accuracy panel', v1.text.includes('Prediction accuracy (realized outcomes)'))

// Rapid toggle race test
await click('Silver'); await click('7D'); await click('Gold'); await click('30D')
await sleep(3000)
await waitReady()
const v2 = await snapshot()
check('rapid toggle settles on Gold 30D', v2.active.join(',') === 'Gold,30D' && v2.title === 'Gold implied Indian price & forecast')
check('rapid toggle: drivers COMEX Gold', v2.text.includes('COMEX Gold 1D'))

// Silver 7D + settings + export presence
await click('Silver'); await click('7D')
await waitReady()
const v3 = await snapshot()
check('silver 7D: drivers COMEX Silver', v3.text.includes('COMEX Silver 1D') && !v3.text.includes('COMEX Gold 1D'))
check('silver 7D: unit 1kg', v3.text.includes('Unit: INR / 1kg'))
check('export CSV button present', v3.text.includes('Export CSV'))
check('settings button present', v3.text.includes('Settings'))

// Open settings modal, verify, close
await click('Settings')
await sleep(300)
const modal = await evalJS(`document.querySelector('[role="dialog"]')?.innerText || ''`)
check('settings modal opens', modal.includes('Settings & calibration') && modal.includes('India premium'))
await click('Close')

// Sync now
await click('Sync now')
await waitReady(45000)
const v4 = await snapshot()
check('sync completes', /Synced|Cached data/.test(v4.status), v4.status)
check('sync keeps Silver 7D', v4.active.join(',') === 'Silver,7D')
check('sync no error panel', !v4.text.includes('Could not load data'))

check('no console errors', logs.length === 0, logs.join(' | '))
check('no exceptions', exceptions.length === 0, exceptions.join(' | '))
ws.close()
if (failed) process.exit(1)
