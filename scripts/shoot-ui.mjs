// 用 CDP 给工作台 SPA 的 5 个 tab 各截一张图，并可指定视口尺寸。
//
// 用法：
//   node scripts/shoot-ui.mjs [--url=http://127.0.0.1:47101/api/ai-video/app/] [--out=.tmp/ui-shots] [--width=1600] [--height=1000]
//
// 依赖：chrome-headless-shell.exe（--remote-debugging-port）+ 全局 WebSocket（Node 22+）。

import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const args = Object.fromEntries(process.argv.slice(2).map((a) => {
  const [k, ...rest] = a.replace(/^--/, '').split('=')
  return [k, rest.join('=') || 'true']
}))

const url = args.url || 'http://127.0.0.1:47101/api/ai-video/app/'
const outDir = join(root, '..', args.out || '.tmp/ui-shots')
const width = Number(args.width || 1600)
const height = Number(args.height || 1000)
const port = Number(args.port || 9333)
const attach = Boolean(args.attach)

const candidates = [
  join(root, '..', '.playwright-browsers', 'chromium_headless_shell-1243', 'chrome-headless-shell-win64', 'chrome-headless-shell.exe'),
  join(root, '..', '.playwright-browsers', 'chromium-1243', 'chrome-win', 'chrome.exe')
]
const chrome = candidates.find((p) => existsSync(p))
mkdirSync(outDir, { recursive: true })

let child = null
let log = ''
if (!attach) {
  if (!chrome) { console.error('chrome-headless-shell.exe not found'); process.exit(2) }
  child = spawn(chrome, [
    '--remote-debugging-port=' + port,
    '--no-sandbox',
    '--disable-dev-shm-usage',
    '--disable-gpu',
    '--hide-scrollbars',
    '--no-first-run',
    '--no-default-browser-check',
    `--window-size=${width},${height}`,
    'about:blank'
  ], { stdio: ['ignore', 'ignore', 'pipe'] })
  child.stderr.on('data', (d) => { log += d })
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function targets() {
  for (let i = 0; i < 40; i += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/list`)
      const list = await response.json()
      const page = list.find((t) => t.type === 'page')
      if (page?.webSocketDebuggerUrl) return page
    } catch { /* not ready */ }
    await sleep(250)
  }
  throw new Error('devtools not ready:\n' + log.slice(-800))
}

const page = await targets()
const ws = new WebSocket(page.webSocketDebuggerUrl)
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject })

let seq = 0
const pending = new Map()
const events = []
ws.onmessage = (event) => {
  const msg = JSON.parse(event.data)
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id)
    pending.delete(msg.id)
    msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result)
  } else if (msg.method) {
    events.push(msg)
  }
}
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq
  pending.set(id, { resolve, reject })
  ws.send(JSON.stringify({ id, method, params }))
})

await send('Page.enable')
await send('Runtime.enable')
await send('Log.enable')
await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
await send('Page.navigate', { url })
await sleep(2600)
// 等 SPA 拉完 /state /models /projects 等首屏请求
await sleep(1600)

const errors = []
ws.addEventListener('message', (event) => {
  const msg = JSON.parse(event.data)
  if (msg.method === 'Log.entryAdded' && msg.params?.entry?.level === 'error') errors.push(msg.params.entry.text)
  if (msg.method === 'Runtime.exceptionThrown') errors.push(msg.params?.exceptionDetails?.text || 'exception')
})

const tabs = await send('Runtime.evaluate', {
  expression: `JSON.stringify(Array.from(document.querySelectorAll('.tab,.tabs [data-tab],.tab-item')).map(el => el.textContent.trim()))`,
  returnByValue: true
})
const labels = JSON.parse(tabs.result?.value || '[]')
console.log('tabs found:', labels)

const shots = []
async function shot(name) {
  const result = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
  const file = join(outDir, `${name}.png`)
  writeFileSync(file, Buffer.from(result.data, 'base64'))
  shots.push(file)
  console.log('shot', file)
}

const order = labels.length ? labels : ['基本', '配音', '字幕', '背景音乐', '素材']
for (let index = 0; index < order.length; index += 1) {
  await send('Runtime.evaluate', {
    expression: `(() => { const els = Array.from(document.querySelectorAll('.tab,.tabs [data-tab],.tab-item')); const el = els[${index}]; if (el) el.click(); return Boolean(el) })()`,
    returnByValue: true
  })
  await sleep(450)
  await shot(`tab-${index}-${order[index]}`)
}

// 窄视口复验（DSH 工作台真实业务区约 1100–1250px）
if (!args['no-narrow']) {
  await send('Emulation.setDeviceMetricsOverride', { width: 1180, height: 900, deviceScaleFactor: 1, mobile: false })
  await send('Runtime.evaluate', { expression: `(() => { const els = Array.from(document.querySelectorAll('.tab,.tabs [data-tab],.tab-item')); if (els[0]) els[0].click(); return true })()` })
  await sleep(600)
  await shot('narrow-1180')
}

const title = await send('Runtime.evaluate', { expression: 'document.title', returnByValue: true })
console.log('title:', title.result?.value)
console.log('console errors:', errors.length ? errors : 'none')
writeFileSync(join(outDir, 'report.json'), JSON.stringify({ url, width, height, labels, shots, errors }, null, 2), 'utf8')

ws.close()
child?.kill()
process.exit(errors.length ? 1 : 0)
