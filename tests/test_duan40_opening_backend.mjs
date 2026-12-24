// DUAN-40 Node/JS tests: opening-modes policy parity, legacy compat, config wiring & UI static checks.
import assert from 'node:assert/strict'
import http from 'node:http'
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import {
  OPENING_MODES,
  OPENING_MODE_OFF,
  OPENING_MODE_HIGHLIGHT,
  OPENING_MODE_SUMMARY,
  normalizeOpeningMode,
  resolveOpeningPolicy
} from '../lib/opening-modes.js'
import { taskProjectConfig } from '../lib/tasks.js'

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))

function check(name, cond, detail = '') {
  assert.ok(cond, `${name}: ${detail}`)
  console.log('[PASS]', name)
}

// 1. opening-modes.js unit & legacy compat
check('提供 3 种片头模式且 id 准确',
  OPENING_MODES.map((m) => m.id).join(',') === `${OPENING_MODE_HIGHLIGHT},${OPENING_MODE_SUMMARY},${OPENING_MODE_OFF}`)
check('老项目 hotOpening=false 兼容为 off', normalizeOpeningMode({ hotOpening: false }) === OPENING_MODE_OFF)
check('老项目 hotOpening=true 兼容为 highlight_flashback', normalizeOpeningMode({ hotOpening: true }) === OPENING_MODE_HIGHLIGHT)
check('显式 openingMode=summary_hook 优先于旧 hotOpening=true',
  normalizeOpeningMode({ openingMode: 'summary_hook', hotOpening: true }) === OPENING_MODE_SUMMARY)

const pFullHi = resolveOpeningPolicy({ openingMode: 'highlight_flashback', narrationMode: 'full' })
check('全解说 + 高光原片开头：effectiveMode=off 且给出明确警告，不改用户选择',
  pFullHi.requestedMode === OPENING_MODE_HIGHLIGHT && pFullHi.effectiveMode === OPENING_MODE_OFF && pFullHi.isWarning && pFullHi.blockedBy === 'narrationMode=full')

const pFullSum = resolveOpeningPolicy({ openingMode: 'summary_hook', narrationMode: 'full' })
check('全解说 + 总结式开头：正常生效且不报错',
  pFullSum.effectiveMode === OPENING_MODE_SUMMARY && pFullSum.allowSummaryOpening && !pFullSum.allowOriginalTeaser && !pFullSum.isWarning)

const pLocked = resolveOpeningPolicy({ openingMode: 'highlight_flashback', timelineMode: 'source_locked' })
check('固定时长 source_locked 下自动按关处理并给出提示',
  pLocked.effectiveMode === OPENING_MODE_OFF && pLocked.blockedBy === 'timelineMode=source_locked' && pLocked.isWarning)

const pCoop = resolveOpeningPolicy({ openingMode: 'highlight_flashback', writingStyle: 'highlight_flashback', narrationMode: 'insert' })
check('高光原片开头 + 高光倒叙闭环写作手法有协同防重复开头提示',
  pCoop.effectiveMode === OPENING_MODE_HIGHLIGHT && pCoop.notice.includes('不会生成两次开头'))

const tcfg = taskProjectConfig()
check('tasks.js 默认配置带 openingMode=highlight_flashback', tcfg.openingMode === OPENING_MODE_HIGHLIGHT && tcfg.hotOpening === true)

// 2. Host & frontend wiring static checks
const server = readFileSync(join(ROOT, 'dsh', 'index.js'), 'utf8')
const studio = readFileSync(join(ROOT, 'dist', 'studio-a.js'), 'utf8')
const app = readFileSync(join(ROOT, 'dist', 'app.js'), 'utf8')
const html = readFileSync(join(ROOT, 'dist', 'index.html'), 'utf8')

check('dsh/index.js 引入 opening-modes 并在 reviewProjectSpec / run / update 同步 openingMode',
  server.includes("from '../lib/opening-modes.js'")
  && server.includes('openingMode: resolvedOpeningMode')
  && server.includes('nextConfig.openingMode = normalizedOpening'))

check('studio-a.js 渲染片头模式选择器 #a-opening-mode 并同步保存 openingMode 与 hotOpening',
  studio.includes("id: 'a-opening-mode'")
  && studio.includes("'highlight_flashback'")
  && studio.includes("'summary_hook'")
  && studio.includes("onConfig({ openingMode: v, hotOpening: v === 'highlight_flashback' })"))

check('app.js withDefaults / buildPanelReviewOptions / 面板控件透传 openingMode',
  app.includes('openingMode: "highlight_flashback"')
  && app.includes('openingMode: normalizeOpeningMode(config)')
  && app.includes('merged.openingMode = resolvedOpening'))

const studioScriptMatch = html.match(/<script\s+src="\.\/(studio-a\.js)(?:\?v=([^"&]+))?"/i)
const appScriptMatch = html.match(/<script\s+src="\.\/(app\.js)(?:\?v=([^"&]+))?"/i)
check('index.html 正常加载 studio-a.js 与 app.js（保留现场缓存版本号且对应脚本文件存在）',
  Boolean(studioScriptMatch && studioScriptMatch[2] && appScriptMatch && appScriptMatch[2])
  && existsSync(join(ROOT, 'dist', 'studio-a.js'))
  && existsSync(join(ROOT, 'dist', 'app.js')),
  `studio=${studioScriptMatch?.[0] || 'missing'}, app=${appScriptMatch?.[0] || 'missing'}`)

// 3. Isolated real dsh/index.js HTTP regression tests (legacy partial update + explicit mode switch)
const tempRoot = mkdtempSync(join(tmpdir(), 'duan40-legacy-reg-'))
process.env.DSH_AI_VIDEO_ROOT = tempRoot
const dshMod = await import(pathToFileURL(join(ROOT, 'dsh', 'index.js')).href)
const routes = []
const fakeCtx = {
  effect(fn) { fn() },
  webServer: {
    register(opts) { routes.push({ prefix: opts.path, handler: opts.handler }) }
  },
  logger: { info() {}, warn() {}, error() {} }
}
dshMod.apply(fakeCtx)
const srv = http.createServer(async (req, res) => {
  for (const r of routes) {
    if (req.url && req.url.startsWith(r.prefix)) return r.handler(req, res)
  }
  res.statusCode = 404
  res.end('not found')
})
await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve))
const base = `http://127.0.0.1:${srv.address().port}/api/ai-video`
async function reqJson(path, method = 'GET', body = null) {
  const res = await fetch(base + path, {
    method,
    headers: body ? { 'content-type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined
  })
  return { status: res.status, data: await res.json() }
}

try {
  // 3a. 老项目仅含 hotOpening=false（无 openingMode），部分更新仅传 config.title -> 必须保留 off & hotOpening=false
  const c1 = await reqJson('/projects', 'POST', { name: '老项目hotOpening关', config: { hotOpening: false } })
  assert.equal(c1.status, 200)
  const id1 = c1.data.project.id
  const u1 = await reqJson(`/projects/${id1}/update`, 'POST', { config: { title: '只改标题' } })
  assert.equal(u1.status, 200)
  const g1 = await reqJson(`/projects/${id1}`)
  check('回归：老项目 hotOpening=false 无 openingMode，update 仅传 config.title 后仍保留 off / hotOpening=false',
    g1.data.project.config.openingMode === OPENING_MODE_OFF && g1.data.project.config.hotOpening === false,
    JSON.stringify(g1.data.project.config))

  // 3b. 老项目仅含 videoBurstStart=false（无 openingMode / hotOpening），部分更新仅传 config.title -> 必须保留 off & hotOpening=false
  const c2 = await reqJson('/projects', 'POST', { name: '老项目videoBurstStart关', config: { videoBurstStart: false } })
  assert.equal(c2.status, 200)
  const id2 = c2.data.project.id
  const u2 = await reqJson(`/projects/${id2}/update`, 'POST', { config: { title: '只改标题2' } })
  assert.equal(u2.status, 200)
  const g2 = await reqJson(`/projects/${id2}`)
  check('回归：老项目 videoBurstStart=false 无 openingMode，update 仅传 config.title 后仍保留 off / hotOpening=false',
    g2.data.project.config.openingMode === OPENING_MODE_OFF && g2.data.project.config.hotOpening === false,
    JSON.stringify(g2.data.project.config))

  // 3c. 显式改模式（off -> summary_hook -> 部分更新 title -> highlight_flashback -> off）全部保持一致
  const u3 = await reqJson(`/projects/${id1}/update`, 'POST', { config: { openingMode: OPENING_MODE_SUMMARY } })
  assert.equal(u3.data.project.config.openingMode, OPENING_MODE_SUMMARY)
  assert.equal(u3.data.project.config.hotOpening, false)
  const u3b = await reqJson(`/projects/${id1}/update`, 'POST', { config: { title: '再次只改标题' } })
  assert.equal(u3b.data.project.config.openingMode, OPENING_MODE_SUMMARY)
  const g3 = await reqJson(`/projects/${id1}`)
  check('回归：显式切换至 summary_hook 后再次部分更新 title 仍保留 summary_hook',
    g3.data.project.config.openingMode === OPENING_MODE_SUMMARY && g3.data.project.config.hotOpening === false,
    JSON.stringify(g3.data.project.config))

  const u4 = await reqJson(`/projects/${id1}/update`, 'POST', { config: { openingMode: OPENING_MODE_HIGHLIGHT } })
  assert.equal(u4.data.project.config.openingMode, OPENING_MODE_HIGHLIGHT)
  assert.equal(u4.data.project.config.hotOpening, true)
  const u5 = await reqJson(`/projects/${id1}/update`, 'POST', { config: { openingMode: OPENING_MODE_OFF } })
  assert.equal(u5.data.project.config.openingMode, OPENING_MODE_OFF)
  assert.equal(u5.data.project.config.hotOpening, false)
  check('回归：显式改模式 summary_hook -> highlight_flashback -> off 同步 hotOpening 无误', true)
} finally {
  if (typeof srv.closeAllConnections === 'function') srv.closeAllConnections()
  await new Promise((resolve) => srv.close(resolve))
  rmSync(tempRoot, { recursive: true, force: true })
}

console.log('\nALL DUAN-40 NODE/JS TESTS PASSED!')
await new Promise((resolve) => setTimeout(resolve, 100))
process.exit(0)
