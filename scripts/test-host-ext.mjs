// Standalone contract test for the extended Host API of dsh-ai-video-commentary.
//
// Loads dsh/index.js with a minimal fake cordis context (same trick as
// scripts/test-host.mjs), captures the prefix route it registers on
// ctx.webServer, serves it on a real loopback port, then asserts the whole
// /api/ai-video contract the workbench UI depends on.
//
// Every project/thumbnail/preview artifact is written under
// DSH_AI_VIDEO_ROOT=<workspace>/.tmp/host-ext-data so the real data folder is
// never touched.
//
// Usage: node scripts/test-host-ext.mjs

import http from 'node:http'
import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, readdirSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const workspace = join(root, '..')
const dataRoot = join(workspace, '.tmp', 'host-ext-data')

// ── environment must be set before the plugin module is imported ───────────
process.env.DSH_AI_VIDEO_ROOT = dataRoot
process.env.DSH_AI_VIDEO_PYTHON ||= join(
  process.env.LOCALAPPDATA || '',
  'Programs',
  'DSH Desktop',
  'resources',
  'office-runtime',
  'primary-runtime',
  'dependencies',
  'python',
  'python.exe'
)
process.env.DSH_AI_VIDEO_FFMPEG ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffmpeg.exe')
process.env.DSH_AI_VIDEO_FFPROBE ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffprobe.exe')

// ── fake cordis context ────────────────────────────────────────────────────
const routes = []
const fakeCtx = {
  logger: {
    info: (...args) => console.log('[plugin]', ...args),
    warn: (...args) => console.warn('[plugin:warn]', ...args),
    error: (...args) => console.error('[plugin:error]', ...args)
  },
  webServer: {
    register(route) {
      routes.push(route)
      return () => {}
    }
  },
  effect(fn) {
    fn()
    return () => {}
  }
}

const mod = await import(pathToFileURL(join(root, 'dsh', 'index.js')).href)
mod.apply(fakeCtx, {})

const handler = (req, res) => {
  const route = routes.find((item) =>
    item.kind === 'exact' ? req.url?.split('?')[0] === item.path : req.url?.startsWith(item.path)
  )
  if (!route) {
    res.statusCode = 404
    res.end('no route')
    return
  }
  Promise.resolve(route.handler(req, res)).catch((error) => {
    res.statusCode = 500
    res.end(String(error))
  })
}

const server = http.createServer(handler)
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
const base = `http://127.0.0.1:${server.address().port}`
console.log('fake host listening at', base, '| routes:', routes.length)

// ── tiny assertion harness ─────────────────────────────────────────────────
const results = []
function check(name, ok, detail = '') {
  results.push({ name, ok: Boolean(ok), detail })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`)
  return ok
}

function finish(code) {
  const failed = results.filter((item) => !item.ok)
  console.log(`\n${'='.repeat(72)}`)
  console.log(`checks: ${results.length} | passed: ${results.length - failed.length} | failed: ${failed.length}`)
  if (failed.length) for (const item of failed) console.log(`  FAILED: ${item.name} ${item.detail}`)
  console.log(`exit code: ${code}`)
  server.close()
  process.exit(code)
}

const guard = setTimeout(() => {
  console.error('FAIL  global timeout (240s)')
  finish(1)
}, 240000)
guard.unref()

async function json(path, options) {
  const response = await fetch(base + path, {
    headers: { 'content-type': 'application/json' },
    ...options
  })
  const text = await response.text()
  let body = null
  try {
    body = JSON.parse(text)
  } catch {
    body = null
  }
  return { status: response.status, type: response.headers.get('content-type') ?? '', text, body }
}

async function raw(path, options) {
  const response = await fetch(base + path, options)
  const buffer = Buffer.from(await response.arrayBuffer())
  return { status: response.status, type: response.headers.get('content-type') ?? '', buffer }
}

const post = (path, body) => json(path, { method: 'POST', body: JSON.stringify(body ?? {}) })
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

const RUNNING_PHASES = new Set([
  'starting', 'running', 'probe', 'asr', 'script', 'tts', 'match', 'render', 'export'
])

// ── sample materials ───────────────────────────────────────────────────────
const SAMPLE_CANDIDATES = [
  process.env.DSH_AI_VIDEO_TEST_SAMPLE,
  join(workspace, '.tmp', 'aiclip-test'),
  join(workspace, '.tmp', 'host-test-materials')
].filter(Boolean)

function hasVideo(dir) {
  try {
    return readdirSync(dir).some((name) => /\.(mp4|mov|mkv|avi|wmv|flv|webm|m4v|ts|mts)$/i.test(name))
  } catch {
    return false
  }
}

function generateSample() {
  const dir = join(workspace, '.tmp', 'host-test-materials')
  const out = join(dir, 'testsrc10s.mp4')
  if (existsSync(out) && statSync(out).size > 1000) return dir
  mkdirSync(dir, { recursive: true })
  const ffmpeg = process.env.DSH_AI_VIDEO_FFMPEG
  const result = spawnSync(
    ffmpeg,
    ['-y', '-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=25', '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '10', '-shortest', out],
    { encoding: 'utf8' }
  )
  if (result.status !== 0) {
    console.error('ffmpeg sample generation failed:', (result.stderr || '').slice(-400))
    return ''
  }
  return dir
}

let sampleDir = SAMPLE_CANDIDATES.find((dir) => hasVideo(dir)) || generateSample()
if (sampleDir) console.log('sample materials dir:', sampleDir)

// ═══ 1. health ═════════════════════════════════════════════════════════════
const health = await json('/api/ai-video/health')
check('GET /health responds 200', health.status === 200, `status=${health.status}`)
check(
  'GET /health carries version',
  health.body?.ok === true && typeof health.body?.version === 'string' && health.body.version.length > 0,
  `version=${health.body?.version}`
)
check('GET /health carries dataRoot', typeof health.body?.dataRoot === 'string' && health.body.dataRoot.length > 0)

// ═══ 2. state ══════════════════════════════════════════════════════════════
const state = await json('/api/ai-video/state')
check('GET /state responds 200', state.status === 200, `status=${state.status}`)
check('GET /state limits.maxMaterials === 30', state.body?.limits?.maxMaterials === 30, `got=${state.body?.limits?.maxMaterials}`)
check('GET /state limits.maxMinutes === 180', state.body?.limits?.maxMinutes === 180, `got=${state.body?.limits?.maxMinutes}`)
check('GET /state carries version', typeof state.body?.version === 'string' && state.body.version.length > 0)

// ═══ 3. templates ══════════════════════════════════════════════════════════
const templates = await json('/api/ai-video/templates')
const templateList = templates.body?.templates ?? []
check('GET /templates responds 200', templates.status === 200, `status=${templates.status}`)
check('GET /templates length >= 5', templateList.length >= 5, `got=${templateList.length}`)
const templateIds = templateList.map((item) => item.id)
check(
  'GET /templates covers shortdrama/movie/doc/knowledge/none',
  ['shortdrama', 'movie', 'doc', 'knowledge', 'none'].every((id) => templateIds.includes(id)),
  templateIds.join(',')
)
const shortdrama = templateList.find((item) => item.id === 'shortdrama')
check(
  'templates.shortdrama has subtitle + bgm{tension,0.2}',
  shortdrama?.subtitle?.size === 'large' &&
    shortdrama?.bgm?.mode === 'builtin' &&
    shortdrama?.bgm?.preset === 'tension' &&
    shortdrama?.bgm?.volume === 0.2,
  JSON.stringify(shortdrama?.bgm ?? null)
)
const docTemplate = templateList.find((item) => item.id === 'doc')
check('templates.doc uses no BGM', docTemplate?.bgm?.mode === 'none', JSON.stringify(docTemplate?.bgm ?? null))

// ═══ 4. models ═════════════════════════════════════════════════════════════
const models = await json('/api/ai-video/models')
check('GET /models responds 200 (gateway down degrades)', models.status === 200, `status=${models.status}`)
check('GET /models tiers.length === 4', (models.body?.tiers ?? []).length === 4, `got=${(models.body?.tiers ?? []).length}`)
check(
  'GET /models tiers ids are flash/plus/pro/vip',
  ['flash', 'plus', 'pro', 'vip'].every((id) => (models.body?.tiers ?? []).some((tier) => tier.id === id)),
  JSON.stringify((models.body?.tiers ?? []).map((tier) => tier.id))
)
check(
  'GET /models every model carries a tier',
  Array.isArray(models.body?.models) && models.body.models.every((item) => typeof item.tier === 'string' && item.tier.length > 0),
  `models=${(models.body?.models ?? []).length} gatewayError=${models.body?.gatewayError ?? 'none'}`
)

// ═══ 4b. SPA bundle serving (MIME table incl. .woff2/.map) ═════════════════
const appIndex = await raw('/api/ai-video/app/')
check('GET /app/ serves the SPA shell', appIndex.status === 200 && appIndex.type.includes('text/html'), `${appIndex.status} ${appIndex.type}`)
if (existsSync(join(root, 'dist', 'app.js'))) {
  const appJs = await raw('/api/ai-video/app/app.js')
  check('GET /app/app.js serves javascript', appJs.status === 200 && appJs.type.includes('javascript'), `${appJs.status} ${appJs.type}`)
}
if (existsSync(join(root, 'dist', 'styles.css'))) {
  const appCss = await raw('/api/ai-video/app/styles.css')
  check('GET /app/styles.css serves css', appCss.status === 200 && appCss.type.includes('text/css'), `${appCss.status} ${appCss.type}`)
}

// ═══ 5. scan + thumb ═══════════════════════════════════════════════════════
// One scan request plus the first material's thumbnail. Kept together because a
// library fixture may be an all-black render: the frame extraction is still
// correct, but the JPEG compresses to a few hundred bytes, so the visible-sample
// retry below needs both halves of the evidence.
async function scanWithThumb(dir) {
  const scan = await post('/api/ai-video/scan', { dir })
  const list = scan.body?.materials ?? []
  const thumb = list.length ? await raw(list[0].thumb) : null
  return { scan, materials: list, thumb }
}

let scanned = sampleDir ? await scanWithThumb(sampleDir) : { scan: null, materials: [], thumb: null }
if (scanned.materials.length && scanned.thumb && scanned.thumb.buffer.length <= 1000) {
  const visibleDir = generateSample()
  if (visibleDir && visibleDir !== sampleDir) {
    console.log('NOTE  scan fixture renders black frames; retrying with a generated testsrc sample at', visibleDir)
    sampleDir = visibleDir
    scanned = await scanWithThumb(sampleDir)
  }
}

if (sampleDir) {
  const { scan, materials, thumb } = scanned
  check('POST /scan responds 200', scan?.status === 200, `status=${scan?.status}`)
  check('POST /scan returns materials', materials.length > 0, `count=${materials.length} dir=${sampleDir}`)
  check('POST /scan reports totalDuration', typeof scan?.body?.totalDuration === 'number' && scan.body.totalDuration > 0, String(scan?.body?.totalDuration))
  check('POST /scan reports truncated flag', typeof scan?.body?.truncated === 'boolean', `truncated=${scan?.body?.truncated}`)
  check(
    'POST /scan material[0].thumb is /api/ai-video/thumb?path=…',
    typeof materials[0]?.thumb === 'string' && materials[0].thumb.startsWith('/api/ai-video/thumb?path='),
    materials[0]?.thumb ?? 'missing'
  )
  check('POST /scan material[0].hasAudio is boolean', typeof materials[0]?.hasAudio === 'boolean', String(materials[0]?.hasAudio))
  check('POST /scan material[0].name/duration present', Boolean(materials[0]?.name) && Number(materials[0]?.duration) > 0)

  // ═══ 6. thumb ════════════════════════════════════════════════════════════
  check('GET /thumb responds 200', thumb?.status === 200, `status=${thumb?.status}`)
  check('GET /thumb content-type is image/jpeg', (thumb?.type ?? '').includes('image/jpeg'), thumb?.type)
  check('GET /thumb body > 1000 bytes', (thumb?.buffer?.length ?? 0) > 1000, `${thumb?.buffer?.length ?? 0} bytes`)

  const missing = await raw(`/api/ai-video/thumb?path=${encodeURIComponent(join(dataRoot, 'no-such-file.mp4'))}&t=0.5`)
  check('GET /thumb missing file responds 404 (not 500)', missing.status === 404, `status=${missing.status}`)

  const relativePath = await raw('/api/ai-video/thumb?path=relative%2Fcl%C3%ADp.mp4')
  check('GET /thumb rejects relative path', relativePath.status === 404, `status=${relativePath.status}`)

  // Cache reuse: a second request must hit the same file on disk.
  const repeat = await raw(materials[0].thumb)
  check('GET /thumb is stable across requests', repeat.buffer.length === thumb?.buffer.length && repeat.status === 200, `${repeat.buffer.length} bytes`)
}

// ═══ 6b. scan recursive / limit / truncated ════════════════════════════════
const sourceClip = join(workspace, '.tmp', 'host-test-materials', 'testsrc10s.mp4')
if (existsSync(sourceClip)) {
  const pairDir = join(workspace, '.tmp', 'host-ext-pair')
  const subDir = join(pairDir, 'sub')
  mkdirSync(subDir, { recursive: true })
  for (const target of [join(pairDir, 'a.mp4'), join(pairDir, 'b.mp4'), join(subDir, 'c.mp4')]) {
    if (!existsSync(target)) copyFileSync(sourceClip, target)
  }

  const flat = await post('/api/ai-video/scan', { dir: pairDir })
  check('POST /scan flat scan skips subdirectories', (flat.body?.materials ?? []).length === 2, `count=${(flat.body?.materials ?? []).length}`)

  const deep = await post('/api/ai-video/scan', { dir: pairDir, recursive: true })
  check('POST /scan recursive descends one level', (deep.body?.materials ?? []).length === 3, `count=${(deep.body?.materials ?? []).length}`)
  check('POST /scan recursive names subdir material', (deep.body?.materials ?? []).some((item) => item.name === 'c.mp4'))

  const clipped = await post('/api/ai-video/scan', { dir: pairDir, limit: 1 })
  check(
    'POST /scan honours limit and sets truncated:true',
    (clipped.body?.materials ?? []).length === 1 && clipped.body?.truncated === true && clipped.body?.total === 2,
    JSON.stringify({ count: (clipped.body?.materials ?? []).length, truncated: clipped.body?.truncated, total: clipped.body?.total })
  )
}

// ═══ 7. media ══════════════════════════════════════════════════════════════
const forbidden = await json(`/api/ai-video/media?path=${encodeURIComponent(join(dataRoot, 'project.json'))}`)
check('GET /media rejects non-whitelisted extension', forbidden.status === 403, `status=${forbidden.status}`)
const mediaMissing = await json(`/api/ai-video/media?path=${encodeURIComponent(join(dataRoot, 'nothing.mp3'))}`)
check('GET /media missing file responds 404', mediaMissing.status === 404, `status=${mediaMissing.status}`)

// ═══ 8. bgm preview ════════════════════════════════════════════════════════
const bgm = await post('/api/ai-video/bgm/preview', { preset: 'tension' })
check('POST /bgm/preview responds 200', bgm.status === 200, `status=${bgm.status} ${bgm.body?.error ?? ''}`)
check('POST /bgm/preview returns url', typeof bgm.body?.url === 'string' && bgm.body.url.startsWith('/api/ai-video/media?path='), bgm.body?.url ?? '')
if (bgm.body?.url) {
  const audio = await raw(bgm.body.url)
  check('GET bgm url responds 200', audio.status === 200, `status=${audio.status}`)
  check('GET bgm url content-type starts with audio/', audio.type.startsWith('audio/'), audio.type)
  check('GET bgm url body > 1000 bytes', audio.buffer.length > 1000, `${audio.buffer.length} bytes`)
}

const bgmWarm = await post('/api/ai-video/bgm/preview', { preset: 'warm', volume: 0.3, seconds: 4 })
check('POST /bgm/preview warm preset responds 200', bgmWarm.status === 200, `status=${bgmWarm.status} ${bgmWarm.body?.error ?? ''}`)

// ═══ 9. tts preview (network dependent — never fails the run) ══════════════
const tts = await post('/api/ai-video/tts/preview', {
  voice: 'zh-CN-XiaoxiaoNeural',
  rate: '-10%',
  pitch: '+0Hz',
  volume: '+0%'
})
if (tts.status === 200 && tts.body?.url) {
  const spoken = await raw(tts.body.url)
  check('POST /tts/preview responds 200', true, tts.body.url)
  check('GET tts url sends audio', spoken.status === 200 && spoken.type.startsWith('audio/'), `${spoken.status} ${spoken.type}`)
} else {
  console.log(`SKIP  POST /tts/preview (edge-tts unavailable offline): ${tts.status} ${tts.text.slice(0, 120)}`)
}

// ═══ 10. choose-* are not exercised (they open native dialogs) ═════════════
console.log('SKIP  POST /choose-folder, /choose-files (native dialogs — would block the run)')

// ═══ 11. batch ═════════════════════════════════════════════════════════════
const batch = await post('/api/ai-video/batch', {
  name: 'host-ext-batch',
  // The pipeline is not the subject here; a bogus whisper model makes the
  // child exit immediately instead of downloading a transcription model.
  config: {
    sourceMode: 'custom',
    customScript: '第一句。第二句。第三句。',
    subtitleMode: 'none',
    whisperModel: 'host-ext-test-stub',
    aspect: '16:9',
    resolution: '720P',
    fps: 25
  },
  materials: [],
  count: 2,
  mode: 'plan'
})
const batchProjects = batch.body?.projects ?? []
check('POST /batch responds 200', batch.status === 200, `status=${batch.status}`)
check('POST /batch returns 2 projects', batchProjects.length === 2, `got=${batchProjects.length}`)
check('POST /batch returns 2 jobIds', (batch.body?.jobIds ?? []).length === 2, JSON.stringify(batch.body?.jobIds ?? []))
check(
  'POST /batch names use Chinese parentheses （1）（2）',
  batchProjects[0]?.name === 'host-ext-batch（1）' && batchProjects[1]?.name === 'host-ext-batch（2）',
  batchProjects.map((item) => item.name).join(' , ')
)

if (batchProjects.length === 2) {
  const listing = await json('/api/ai-video/projects')
  const ids = new Set((listing.body?.projects ?? []).map((project) => project.id))
  check(
    'GET /projects lists both batch projects',
    batchProjects.every((project) => ids.has(project.id)),
    `projects=${(listing.body?.projects ?? []).length}`
  )
  const rows = (listing.body?.projects ?? []).filter((project) => batchProjects.some((item) => item.id === project.id))
  check(
    'GET /projects exposes phase for batch projects',
    rows.length === 2 && rows.every((row) => typeof row.phase === 'string'),
    rows.map((row) => `${row.name}:${row.phase}`).join(' , ')
  )

  const job = await json(`/api/ai-video/projects/${batchProjects[0].id}/status`)
  check(
    'GET /projects/:id/status readable for a batch job',
    job.status === 200 && typeof job.body?.state?.phase === 'string',
    `phase=${job.body?.state?.phase}`
  )

  // Serial queue: while the head is active the tail must still be 'created'.
  const during = await json('/api/ai-video/projects')
  const phases = (during.body?.projects ?? [])
    .filter((project) => batchProjects.some((item) => item.id === project.id))
    .map((project) => project.phase)
  const active = phases.filter((phase) => RUNNING_PHASES.has(phase)).length
  const waiting = phases.filter((phase) => phase === 'created').length
  check('batch queue never runs two projects at once', active <= 1, phases.join(','))
  if (active === 1) {
    check('batch queue keeps the tail queued while the head runs', waiting === 1, phases.join(','))
  } else {
    console.log('NOTE  head already finished before the first poll; serial hand-off not observable')
  }

  // Clean up: keep cancelling for a few rounds so the queued tail also dies.
  for (let round = 0; round < 8; round += 1) {
    for (const project of batchProjects) {
      await json(`/api/ai-video/projects/${project.id}/cancel`, { method: 'POST' }).catch(() => null)
    }
    await sleep(250)
  }
  // Then delete them so repeated runs keep .tmp/host-ext-data bounded.
  await sleep(300)
  for (const project of batchProjects) {
    await json(`/api/ai-video/projects/${project.id}`, { method: 'DELETE' }).catch(() => null)
  }
}

// ═══ 12. pre-existing project CRUD still works ═════════════════════════════
const created = await post('/api/ai-video/projects', { name: 'host-ext-crud', config: { aspect: '16:9', fps: 25 }, materials: [] })
const createdId = created.body?.project?.id
check('POST /projects creates a project', created.status === 200 && Boolean(createdId), createdId ?? created.text.slice(0, 120))
if (createdId) {
  const one = await json(`/api/ai-video/projects/${createdId}`)
  check('GET /projects/:id returns project + job slot', one.status === 200 && one.body?.project?.id === createdId, `status=${one.status}`)
  const updated = await post(`/api/ai-video/projects/${createdId}/update`, { config: { aspect: '9:16', fps: 30 } })
  check(
    'POST /projects/:id/update persists config',
    updated.status === 200 && updated.body?.project?.config?.aspect === '9:16',
    JSON.stringify(updated.body?.project?.config ?? null)
  )
  const removed = await json(`/api/ai-video/projects/${createdId}`, { method: 'DELETE' })
  check('DELETE /projects/:id removes the project', removed.status === 200 && removed.body?.ok === true, `status=${removed.status}`)
}

// ═══ summary ═══════════════════════════════════════════════════════════════
const failed = results.filter((item) => !item.ok).length
finish(failed === 0 ? 0 : 1)
