// 验证「选择文件夹」按钮 + 对话框起点：
//   1. 素材页输入框应预填原片；
//   2. 点「选择文件夹」时发给 Host 的 initial/defaultDir 必须是原片；
//   3. 点「添加文件」时 /choose-files 的 initial 也必须是原片。
// 原生对话框在 Headless 里弹不出来，所以这一层用 fetch 拦截，只看请求体。

import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const outDir = join(root, '.tmp', 'verify')
mkdirSync(outDir, { recursive: true })

const url = process.argv[2] || 'http://127.0.0.1:43129/api/ai-video/app/'
const port = 9344
const width = 1600
const height = 1000
const SRC = (process.env.USERPROFILE || process.env.HOME || '.') + '\\Desktop\\短剧解说\\原片'

const candidates = [
  join(root, '..', '.playwright-browsers', 'chromium_headless_shell-1243', 'chrome-headless-shell-win64', 'chrome-headless-shell.exe'),
  join(root, '..', '.playwright-browsers', 'chromium-1243', 'chrome-win', 'chrome.exe')
]
const chrome = candidates.find((p) => existsSync(p))
if (!chrome) {
  console.error('chrome-headless-shell.exe not found')
  process.exit(2)
}

const child = spawn(chrome, [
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
let log = ''
child.stderr.on('data', (d) => { log += d })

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
  const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails.text || result.exceptionDetails))
  return result.result?.value
}

await send('Page.enable')
await send('Runtime.enable')
await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
await send('Page.navigate', { url })
await sleep(3200)

// 切到素材 tab
await evaluate(`(() => {
  const tabs = Array.from(document.querySelectorAll('.tab'));
  const el = tabs.find((t) => t.textContent.trim() === '素材');
  if (el) el.click();
  return Boolean(el);
})()`)
await sleep(900)

// 记录 Host 请求体；原生对话框用假响应顶掉，避免在无人值守时弹窗
await evaluate(`(() => {
  window.__pickerCalls = [];
  const orig = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const requestUrl = typeof input === 'string' ? input : (input && input.url) || '';
    if (requestUrl.includes('/choose-folder')) {
      window.__pickerCalls.push({ route: 'choose-folder', body: init && init.body ? String(init.body) : '' });
      return new Response(JSON.stringify({ path: ${JSON.stringify(SRC + '\\重生七零，野性糙汉折腰宠2 卡点10')} }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    if (requestUrl.includes('/choose-files')) {
      window.__pickerCalls.push({ route: 'choose-files', body: init && init.body ? String(init.body) : '' });
      return new Response(JSON.stringify({ paths: [] }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    return orig(input, init);
  };
  return true;
})()`)

const before = await evaluate(`(() => {
  const input = document.querySelector('.ti.grow');
  const buttons = Array.from(document.querySelectorAll('.inlinerow button')).map((b) => b.textContent.trim());
  return { dirValue: input ? input.value : null, buttons };
})()`)

// 点「选择文件夹」
await evaluate(`(() => {
  const btn = Array.from(document.querySelectorAll('.inlinerow button')).find((b) => b.textContent.trim() === '选择文件夹');
  if (!btn) return false;
  btn.click();
  return true;
})()`)
await sleep(1200)
const afterFolder = await evaluate(`(() => {
  const input = document.querySelector('.ti.grow');
  return { dirValue: input ? input.value : null, calls: window.__pickerCalls.slice() };
})()`)

// 点「添加文件」
await evaluate(`(() => {
  const btn = Array.from(document.querySelectorAll('.inlinerow button')).find((b) => b.textContent.trim() === '添加文件');
  if (!btn) return false;
  btn.click();
  return true;
})()`)
await sleep(1000)
const afterFiles = await evaluate(`window.__pickerCalls.slice()`)

const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
const shotFile = join(outDir, 'materials-tab.png')
writeFileSync(shotFile, Buffer.from(shot.data, 'base64'))

// 窄视口（DSH 工作台真实业务区约 1100–1250px）：三个按钮不能挤出输入框
await send('Emulation.setDeviceMetricsOverride', { width: 1180, height: 900, deviceScaleFactor: 1, mobile: false })
await sleep(500)
const narrow = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
const narrowFile = join(outDir, 'materials-tab-1180.png')
writeFileSync(narrowFile, Buffer.from(narrow.data, 'base64'))
const narrowLayout = await evaluate(`(() => {
  const row = document.querySelector('.inlinerow');
  if (!row) return null;
  const buttons = Array.from(row.querySelectorAll('button'));
  const input = row.querySelector('input');
  return {
    rowWidth: Math.round(row.getBoundingClientRect().width),
    inputWidth: input ? Math.round(input.getBoundingClientRect().width) : 0,
    buttons: buttons.map((b) => Math.round(b.getBoundingClientRect().width)),
    overflow: Math.round(row.scrollWidth - row.clientWidth)
  };
})()`)

const folderCall = afterFolder.calls.find((c) => c.route === 'choose-folder')
const filesCall = afterFiles.find((c) => c.route === 'choose-files')
const parse = (raw) => { try { return JSON.parse(raw || '{}') } catch { return null } }

const report = {
  before,
  folderRequest: folderCall ? parse(folderCall.body) : null,
  dirAfterPick: afterFolder.dirValue,
  filesRequest: filesCall ? parse(filesCall.body) : null,
  narrowLayout
}

const checks = [
  ['素材页有「选择文件夹」按钮', before.buttons.includes('选择文件夹')],
  ['输入框预填原片', before.dirValue === SRC],
  ['选择文件夹 initial = 原片', report.folderRequest?.initial === SRC],
  ['选择文件夹 defaultDir = 原片', report.folderRequest?.defaultDir === SRC],
  ['选完回填到输入框', afterFolder.dirValue === SRC + '\\重生七零，野性糙汉折腰宠2 卡点10'],
  ['添加文件 initial = 当前素材目录', report.filesRequest?.initial === afterFolder.dirValue],
  ['添加文件 defaultDir = 原片', report.filesRequest?.defaultDir === SRC],
  ['窄屏 1180 不横向溢出', narrowLayout?.overflow === 0],
  ['窄屏输入框仍 ≥ 260px', (narrowLayout?.inputWidth || 0) >= 260]
]

let failed = 0
for (const [label, ok] of checks) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}`)
}
console.log('\nreport:', JSON.stringify(report, null, 2))
console.log('shot:', shotFile)

writeFileSync(join(outDir, 'report.json'), JSON.stringify({ checks, report }, null, 2), 'utf8')
ws.close()
child.kill()
process.exit(failed ? 1 : 0)
