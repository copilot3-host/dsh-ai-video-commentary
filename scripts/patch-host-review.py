"""给 dsh-ai-video-commentary 宿主加六段式审核流路由。

插入点：handleApi 里 `/media` 分派之后。
路由：
    GET  /api/ai-video/review                     列表
    POST /api/ai-video/review                     新建（{video,srt?,name,genre,wordCount,style,technique,vlm...}）
    GET  /api/ai-video/review/:id                 状态
    POST /api/ai-video/review/:id/stage           跑一个节点（spawn 后台，立即返回）
    POST /api/ai-video/review/:id/verdict         人工结论
    POST /api/ai-video/review/:id/reset           重置节点
    GET  /api/ai-video/review/:id/file?path=      读产物文本/图片
"""

from __future__ import annotations

import pathlib

HOST = pathlib.Path(__file__).resolve().parents[1] / 'dsh/index.js'
text = HOST.read_text(encoding="utf-8")

if "/review" in text and "REVIEW_ROOT" in text:
    print("已存在审核流路由，跳过")
    raise SystemExit(0)

helpers = '''
// ── 六段式审核流（转录 → 校对 → 视觉片段 → 时间线 → 剧情 → 文案） ──────────
// 后端在 pipeline/review_flow.py：只用标准库 + ffmpeg + 本地 ASR + 本地网关，
// 不 import runner，避免把整条 pipeline 和 torch 拉进这个进程。
const REVIEW_SCRIPT = join(PKG, 'pipeline', 'review_flow.py')
const REVIEW_ROOT = join(DATA_ROOT, 'review')

function reviewEnv() {
  return { ...pipelineEnv(), DSH_AI_VIDEO_REVIEW_ROOT: REVIEW_ROOT }
}

async function runReviewJson(action, spec, { timeoutMs = 180000 } = {}) {
  const specFile = join(DATA_ROOT, `.review-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  await writeFile(specFile, JSON.stringify(spec || {}), 'utf8')
  try {
    const result = await runPython([REVIEW_SCRIPT, action, '--json', specFile], { timeoutMs, env: reviewEnv() })
    const lines = String(result.out || '').split(/\\r?\\n/).filter((line) => line.trim().startsWith('{'))
    let payload = null
    for (let index = lines.length - 1; index >= 0; index -= 1) {
      try { payload = JSON.parse(lines[index]); break } catch { /* 继续往上找 */ }
    }
    if (!payload) {
      return { ok: false, error: result.timeout ? '审核流命令超时' : '审核流没有返回 JSON', stderr: String(result.err || '').slice(-2000) }
    }
    return payload
  } finally {
    rm(specFile, { force: true }).catch(() => {})
  }
}

function spawnReviewStage(runId, stage, params) {
  const specFile = join(DATA_ROOT, `.review-stage-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  const spec = { action: 'stage', runId, stage, ...(params || {}) }
  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(() => {
    const child = spawn(PYTHON, [REVIEW_SCRIPT, 'stage', '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: true, stdio: 'ignore'
    })
    child.unref()
    return { ok: true, runId, stage, pid: child.pid }
  })
}

async function serveReviewFile(req, res, url) {
  const runId = String(url.searchParams.get('runId') || '')
  const raw = String(url.searchParams.get('path') || '')
  const safeRun = runId.replace(/[^0-9A-Za-z_.-]/g, '')
  const root = join(REVIEW_ROOT, safeRun)
  let file = raw && isAbsolute(raw) ? normalize(raw) : normalize(join(root, raw))
  if (!file.startsWith(normalize(root))) return sendJson(res, 403, { ok: false, error: '路径越界' })
  const info = await stat(file).catch(() => null)
  if (!info?.isFile()) return sendJson(res, 404, { ok: false, error: '产物不存在' })
  const ext = extname(file).toLowerCase()
  const type = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                 '.mp4': 'video/mp4', '.json': 'application/json; charset=utf-8' }[ext]
    || 'text/plain; charset=utf-8'
  res.statusCode = 200
  res.setHeader('content-type', type)
  res.setHeader('cache-control', 'no-store')
  createReadStream(file).pipe(res)
}

'''

anchor = """    if (path === `${PREFIX}/media`) {
      return serveMedia(req, res, url)
    }
"""
if anchor not in text:
    raise SystemExit("找不到 /media 分派锚点")

routes = anchor + '''
    // ── 审核流 ────────────────────────────────────────────────────────────
    if (path === `${PREFIX}/review` && method === 'GET') {
      return sendJson(res, 200, await runReviewJson('list', {}, { timeoutMs: 60000 }))
    }
    if (path === `${PREFIX}/review` && method === 'POST') {
      const body = await readBody(req)
      const result = await runReviewJson('start', body, { timeoutMs: 60000 })
      return sendJson(res, result.ok === false ? 400 : 200, result)
    }
    if (path === `${PREFIX}/review-file` && method === 'GET') {
      return serveReviewFile(req, res, url)
    }
    if (path.startsWith(`${PREFIX}/review/`)) {
      const [runId, verb] = path.slice(`${PREFIX}/review/`.length).split('/')
      if (!verb && method === 'GET') {
        const result = await runReviewJson('state', { runId }, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 404 : 200, result)
      }
      if (verb === 'stage' && method === 'POST') {
        const body = await readBody(req)
        if (!body.stage) return sendJson(res, 400, { ok: false, error: '缺少 stage' })
        try {
          return sendJson(res, 200, await spawnReviewStage(runId, body.stage, body.params || {}))
        } catch (error) {
          return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
        }
      }
      if (verb === 'verdict' && method === 'POST') {
        const body = await readBody(req)
        const result = await runReviewJson('verdict', { runId, ...body }, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 400 : 200, result)
      }
      if (verb === 'reset' && method === 'POST') {
        const body = await readBody(req)
        const result = await runReviewJson('reset', { runId, ...body }, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 400 : 200, result)
      }
      return sendJson(res, 405, { ok: false, error: `不支持的审核流操作: ${verb || method}` })
    }
'''

text = text.replace(anchor, routes, 1)

# 把 helpers 插到 runPython 之前（保证函数提升/常量可用）
marker = "function runPython(args, { timeoutMs = 60000, env = pipelineEnv() } = {}) {"
if marker not in text:
    raise SystemExit("找不到 runPython 锚点")
text = text.replace(marker, helpers + marker, 1)

HOST.write_text(text, encoding="utf-8")
print("host 已加审核流路由；REVIEW_ROOT =", "join(DATA_ROOT, 'review')" in text)
