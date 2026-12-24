// 验证「题材」下拉：存在、8 个选项、切换后说明文案跟着走。
import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const PKG = dirname(dirname(fileURLToPath(import.meta.url)))
const outDir = join(PKG, '.tmp', 'verify')
mkdirSync(outDir, { recursive: true })
const url = process.argv[2] || 'http://127.0.0.1:43129/api/ai-video/app/'
const cdpPort = 9401
const candidates = [
  join(PKG, '..', '.playwright-browsers', 'chromium_headless_shell-1243', 'chrome-headless-shell-win64', 'chrome-headless-shell.exe'),
  join(PKG, '..', '.playwright-browsers', 'chromium-1243', 'chrome-win', 'chrome.exe')
]
const chrome = candidates.find((p) => existsSync(p))
if (!chrome) { console.error('chrome not found'); process.exit(2) }

const child = spawn(chrome, [
  '--remote-debugging-port=' + cdpPort, '--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
  '--hide-scrollbars', '--no-first-run', '--no-default-browser-check', '--window-size=1400,1000', 'about:blank'
], { stdio: ['ignore', 'ignore', 'pipe'] })
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function target() {
  for (let i = 0; i < 40; i += 1) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json()
      const page = list.find((t) => t.type === 'page')
      if (page?.webSocketDebuggerUrl) return page
    } catch { /* not ready */ }
    await sleep(250)
  }
  throw new Error('devtools not ready')
}

const page = await target()
const ws = new WebSocket(page.webSocketDebuggerUrl)
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej })
let seq = 0
const pending = new Map()
ws.onmessage = (event) => {
  const msg = JSON.parse(event.data)
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id)
    pending.delete(msg.id)
    msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result)
  }
}
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq
  pending.set(id, { resolve, reject })
  ws.send(JSON.stringify({ id, method, params }))
})
const evaluate = async (expression) => {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails.text || r.exceptionDetails))
  return r.result?.value
}

await send('Page.enable')
await send('Runtime.enable')
await send('Emulation.setDeviceMetricsOverride', { width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false })
await send('Page.navigate', { url })
await sleep(3200)

const info = await evaluate(`(() => {
  const labels = Array.from(document.querySelectorAll('span.lbl, .lbl')).map((n) => n.textContent.trim());
  const sel = Array.from(document.querySelectorAll('select')).map((s) => ({
    label: s.getAttribute('aria-label') || '', value: s.value, count: s.options.length
  }));
  return { hasGenreLabel: labels.includes('题材'), selects: sel };
})()`)

const opened = await evaluate(`(() => Boolean(document.querySelector('select[aria-label="题材"]')))()`)
const options = await evaluate(`(() => Array.from(document.querySelectorAll('select[aria-label="题材"] option')).map((o) => o.textContent.trim()))()`)

const picked = await evaluate(`(() => {
  const sel = document.querySelector('select[aria-label="题材"]');
  if (!sel) return '';
  sel.value = 'ancient';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return sel.options[sel.selectedIndex].textContent.trim();
})()`)
await sleep(600)
const after = await evaluate(`(() => {
  const desc = Array.from(document.querySelectorAll('.descbox')).map((n) => n.textContent.trim());
  const combo = Array.from(document.querySelectorAll('button[role="combobox"]'))
    .map((b) => b.textContent.trim());
  return { desc: desc.slice(0, 2), combos: combo.slice(0, 4) };
})()`)

const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
writeFileSync(join(outDir, 'genre-select.png'), Buffer.from(shot.data, 'base64'))

const checks = [
  ['基本页有「题材」标签', info.hasGenreLabel === true],
  ['题材是原生 select', opened === true],
  ['下拉里有 8 个体裁', options.length >= 8],
  ['能选中古装/宅斗', String(picked).includes('古装')],
  ['选中后说明文案切换', after.desc.some((t) => t.includes('侯府'))]
]
let failed = 0
for (const [label, ok] of checks) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}`)
}
console.log('\noptions:', JSON.stringify(options.slice(0, 10)))
console.log('after:', JSON.stringify(after))
ws.close(); child.kill()
process.exit(failed ? 1 : 0)
