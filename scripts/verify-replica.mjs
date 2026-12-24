// 端到端验收：起 dev Host（假 cordis）+ 真实管线，跑 plan 与 full 两轮，
// 断言产物与关键参数（画布 / EDL kind / 字幕 / 导出目录）。
//
// 用法：node scripts/verify-replica.mjs [--full]
//   --full   额外跑一轮完整成片（TTS + 渲染，约 1–3 分钟）
//
// 退出码 0 = 全 PASS。

import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { homedir } from 'node:os'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const port = Number(process.env.VERIFY_PORT || 47120)
const base = `http://127.0.0.1:${port}/api/ai-video`
const withFull = process.argv.includes('--full')

const sampleDir = join(root, '..', '.tmp', 'aiclip-test')
const dataRoot = join(root, '..', '.tmp', 'replica-verify-data')
const exportDir = join(root, '..', '.tmp', 'replica-verify-export')
mkdirSync(dataRoot, { recursive: true })
mkdirSync(exportDir, { recursive: true })

const results = []
const pass = (name, detail = '') => { results.push({ name, ok: true, detail }); console.log(`PASS  ${name}${detail ? '  ' + detail : ''}`) }
const fail = (name, detail = '') => { results.push({ name, ok: false, detail }); console.log(`FAIL  ${name}${detail ? '  ' + detail : ''}`) }
const check = (name, cond, detail = '') => (cond ? pass(name, detail) : fail(name, detail))

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function api(path, options = {}) {
  const response = await fetch(base + path, {
    headers: { 'content-type': 'application/json' },
    ...options
  })
  const text = await response.text()
  let body = null
  try { body = text ? JSON.parse(text) : null } catch { body = { raw: text } }
  if (!response.ok) throw new Error(`${path} -> ${response.status} ${JSON.stringify(body).slice(0, 300)}`)
  return body
}

// ── start dev host ─────────────────────────────────────────────────────────
const server = spawn(process.execPath, [join(root, 'scripts', 'serve-dev.mjs'), String(port)], {
  cwd: root,
  env: { ...process.env, DSH_AI_VIDEO_ROOT: dataRoot },
  stdio: ['ignore', 'pipe', 'pipe']
})
let serverLog = ''
server.stdout.on('data', (d) => { serverLog += d })
server.stderr.on('data', (d) => { serverLog += d })

async function waitHealthy(timeoutMs = 20000) {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    try { const h = await api('/health'); if (h?.ok) return h } catch { /* retry */ }
    await sleep(400)
  }
  throw new Error('host not healthy:\n' + serverLog)
}

async function poll(id, timeoutMs = 900000) {
  const started = Date.now()
  let last = ''
  while (Date.now() - started < timeoutMs) {
    const data = await api(`/projects/${encodeURIComponent(id)}/status`)
    const state = data.state || {}
    const line = `${state.phase} ${state.progress}% ${state.message || ''}`
    if (line !== last) { last = line; console.log('      ·', line) }
    if (['done', 'plan', 'failed'].includes(state.phase)) return state
    await sleep(1200)
  }
  throw new Error('poll timeout for ' + id)
}

const configBase = {
  title: '复刻验收',
  sourceMode: 'custom',
  customScript: '深夜的写字楼只剩下最后一盏灯。他盯着屏幕上那行字，手指停了很久。三年前，哥哥也是这样消失的。他按下回车，门外的脚步声突然停了。',
  narrationMode: 'insert',
  writingStyle: 'shortdrama_v2',
  copyStyle: '轻松口语化',
  hotOpening: true,
  autoRoleNames: true,
  titleMode: 'auto',
  titleChars: '20-25',
  contentGuide: '都市悬疑短剧，兄弟双线',
  sourceLang: 'zh',
  outputLang: 'zh',
  subtitleMode: 'auto',
  trimIntroOutro: true,
  indexQuality: 'normal',
  model: 'deepseek-account/deepseek-flash',
  highQuality: false,
  safetyReview: true,
  projectCount: 1,
  aspect: '9:16',
  resolution: '1080P',
  fps: 25,
  template: 'shortdrama',
  exportDir,
  targetChars: 0,
  whisperModel: 'small',
  voice: 'zh-CN-XiaoxiaoNeural',
  rate: '+0%',
  pitch: '+0Hz',
  volume: '+0%',
  narrationVolume: 1.0,
  ducking: true,
  subtitle: { burn: true, font: 'Microsoft YaHei', size: 'medium', color: '#FFFFFF', outline: 3, outlineColor: '#000000', position: 'top', maxChars: 10, bilingual: false },
  bgmMode: 'builtin',
  bgmPreset: 'tension',
  bgm: '',
  bgmVolume: 0.18,
  bgmFadeIn: 0.8,
  bgmFadeOut: 1.2,
  bgmDuck: true
}

async function probeFinal(path) {
  return new Promise((resolve, reject) => {
    const ffprobe = process.env.DSH_AI_VIDEO_FFPROBE || join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffprobe.exe')
    const child = spawn(ffprobe, ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', path], { stdio: ['ignore', 'pipe', 'pipe'] })
    let out = ''
    child.stdout.on('data', (d) => (out += d))
    child.on('error', reject)
    child.on('close', (code) => {
      if (code !== 0) return reject(new Error('ffprobe ' + code))
      try {
        const data = JSON.parse(out)
        const v = (data.streams || []).find((s) => s.codec_type === 'video') || {}
        resolve({ width: Number(v.width || 0), height: Number(v.height || 0), duration: Number(data.format?.duration || 0) })
      } catch (e) { reject(e) }
    })
  })
}

const readArtifact = async (id, name) => (await fetch(`${base}/projects/${encodeURIComponent(id)}/artifact/output/${name}`)).text()

let server_ok = true
try {
  await waitHealthy()
  pass('host health')

  const state = await api('/state')
  check('state.limits', state?.limits?.maxMaterials === 30, JSON.stringify(state?.limits || {}))

  const templates = await api('/templates').catch(() => null)
  check('templates', Array.isArray(templates?.templates) && templates.templates.length >= 5, `${templates?.templates?.length ?? 0} 项`)

  const models = await api('/models').catch(() => null)
  check('models.tiers', Array.isArray(models?.tiers) && models.tiers.length === 4)

  const scan = await api('/scan', { method: 'POST', body: JSON.stringify({ dir: sampleDir }) })
  const materials = scan.materials || []
  check('scan materials', materials.length > 0, `${materials.length} 个 · ${Math.round(scan.totalDuration || 0)}s`)
  check('scan thumb', Boolean(materials[0]?.thumb), materials[0]?.thumb || '')
  if (materials[0]?.thumb) {
    const thumb = await fetch(`http://127.0.0.1:${port}${materials[0].thumb}`)
    const bytes = (await thumb.arrayBuffer()).byteLength
    check('thumb bytes', thumb.ok && bytes > 200, `${thumb.status} ${bytes}B`)
  }

  // ── plan run ─────────────────────────────────────────────────────────────
  const created = await api('/projects', { method: 'POST', body: JSON.stringify({ name: '复刻验收-plan', config: configBase, materials }) })
  const projectId = created.project.id
  await api(`/projects/${encodeURIComponent(projectId)}/run`, { method: 'POST', body: JSON.stringify({ mode: 'plan', config: configBase, materials }) })
  const planState = await poll(projectId, 600000)
  check('plan phase', planState.phase === 'plan', `${planState.phase} ${planState.message}`)
  check('plan events have stage', Array.isArray(planState.log) && planState.log.some((l) => l.includes('"stage"')))

  const script = JSON.parse(await readArtifact(projectId, 'script.json'))
  check('script lines', (script.lines || []).length >= 4, `${(script.lines || []).length} 句 / ${script.chars} 字`)
  check('script title', Boolean(script.title), script.title)

  // ── full run ─────────────────────────────────────────────────────────────
  if (withFull) {
    const full = await api('/projects', { method: 'POST', body: JSON.stringify({ name: '复刻验收-full', config: configBase, materials }) })
    const fullId = full.project.id
    await api(`/projects/${encodeURIComponent(fullId)}/run`, { method: 'POST', body: JSON.stringify({ mode: 'full', config: configBase, materials }) })
    const done = await poll(fullId, 1800000)
    check('full phase', done.phase === 'done', `${done.phase} ${done.message}`)

    const finalPath = join(dataRoot, fullId, 'output', 'final.mp4')
    check('final.mp4 exists', existsSync(finalPath), `${existsSync(finalPath) ? statSync(finalPath).size : 0} B`)
    if (existsSync(finalPath)) {
      const info = await probeFinal(finalPath)
      check('final canvas 1080x1920', info.width === 1080 && info.height === 1920, `${info.width}x${info.height} ${info.duration.toFixed(1)}s`)
    }

    const ass = await readArtifact(fullId, 'subtitles.ass')
    check('ass PlayRes 1080', ass.includes('PlayResX: 1080') && ass.includes('PlayResY: 1920'))
    check('ass Alignment=8 (top)', /Style: Default,[^\n]*,8,/.test(ass))
    check('ass maxChars<=10', (ass.match(/Dialogue:[^\n]*?,([^,\n]+)$/gm) || []).every((row) => {
      const text = row.slice(row.lastIndexOf(',') + 1)
      return Array.from(text).length <= 10
    }))

    const edl = JSON.parse(await readArtifact(fullId, 'edl.json'))
    const kinds = new Set(edl.map((row) => row.kind))
    check('edl has narration+original', kinds.has('narration') && kinds.has('original'), JSON.stringify([...kinds]))
    const narr = edl.filter((row) => row.kind === 'narration')
    // 片头裁剪量 A = min(3s, 素材时长*0.1)，短素材（<30s）时 A 会小于 3s。
    const shortest = Math.min(...materials.map((m) => Number(m.duration) || 0))
    const minTrim = Math.min(3, shortest * 0.1)
    check('trim intro respected', narr.every((row) => Number(row.start) >= minTrim - 0.05), `min=${Math.min(...narr.map((r) => Number(r.start))).toFixed(2)} A=${minTrim.toFixed(2)}`)
    const materialsUsed = new Set(edl.map((row) => row.material)).size
    check('materials spread', materialsUsed >= Math.min(materials.length, 1), `${materialsUsed}/${materials.length} 个素材被用`)

    check('cover.jpg', existsSync(join(dataRoot, fullId, 'output', 'cover.jpg')))
    const { readdir } = await import('node:fs/promises')
    const exported = await readdir(exportDir).catch(() => [])
    check('exportDir copied', exported.length > 0, exported.join(', '))
  }

  // ── batch ────────────────────────────────────────────────────────────────
  const batch = await api('/batch', { method: 'POST', body: JSON.stringify({ name: '复刻验收-批量', config: { ...configBase, sourceMode: 'script_only' }, materials, count: 2 }) }).catch((e) => ({ error: String(e) }))
  check('batch creates 2', Array.isArray(batch.projects) && batch.projects.length === 2, JSON.stringify(batch.error || batch.projects?.map((p) => p.name)))
} catch (error) {
  server_ok = false
  fail('verify crashed', String(error?.stack || error))
} finally {
  server.kill()
  await sleep(300)
}

const failed = results.filter((r) => !r.ok)
const report = { at: new Date().toISOString(), withFull, results, failed: failed.length, serverLog: serverLog.slice(-4000) }
writeFileSync(join(root, '..', '.tmp', 'replica-verify-report.json'), JSON.stringify(report, null, 2), 'utf8')
console.log(`\n${results.length - failed.length}/${results.length} PASS`)
if (failed.length) { console.log('failures:', failed.map((f) => f.name).join(', ')); process.exit(1) }
process.exit(server_ok ? 0 : 1)
