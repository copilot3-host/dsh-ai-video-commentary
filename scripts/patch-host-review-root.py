"""修 /review-file 的「路径越界」：宿主的根与后端实际根不一致（ffmpeg 写不了 Documents）。

做法：
  1. 宿主新增 reviewRootDir()：读插件目录下的 .review-root 标记（后端探测后写入），
     再退回 DSH_AI_VIDEO_REVIEW_ROOT / DATA_ROOT/review；
  2. reviewEnv() 不再强行把根钉到 DATA_ROOT/review；
  3. serveReviewFile 用 path.relative 判包含（Windows 大小写不敏感）。
"""

from __future__ import annotations

import pathlib

HOST = pathlib.Path(__file__).resolve().parents[1] / 'dsh/index.js'
text = HOST.read_text(encoding="utf-8")

if "function reviewRootDir" in text:
    print("已修过，跳过")
    raise SystemExit(0)

# 1) import relative
old_import = "import { basename, dirname, extname, isAbsolute, join, normalize, resolve, sep } from 'node:path'"
new_import = "import { basename, dirname, extname, isAbsolute, join, normalize, relative, resolve, sep } from 'node:path'"
if old_import not in text:
    raise SystemExit("找不到 node:path 导入行")
text = text.replace(old_import, new_import, 1)

# 2) 用 marker 决定根；env 不再强推
old_block = """const REVIEW_ROOT = join(DATA_ROOT, 'review')

function reviewEnv() {
  return { ...pipelineEnv(), DSH_AI_VIDEO_REVIEW_ROOT: REVIEW_ROOT }
}"""
new_block = """const REVIEW_ROOT_FALLBACK = join(DATA_ROOT, 'review')
const REVIEW_ROOT_MARKER = join(PKG, '.review-root')

// 后端探测出「ffmpeg 能落盘」的目录后会写在 marker 里；这里跟着它走，
// 否则会出现：产物在 .review-runs、宿主却只认 Documents\\review → /review-file 403 路径越界。
function reviewRootDir() {
  try {
    const marked = readFileSync(REVIEW_ROOT_MARKER, 'utf8').trim()
    if (marked) return marked
  } catch { /* 还没探测过 */ }
  const fromEnv = String(process.env.DSH_AI_VIDEO_REVIEW_ROOT || '').trim()
  return fromEnv || REVIEW_ROOT_FALLBACK
}

function reviewEnv() {
  const env = { ...pipelineEnv() }
  // 只有用户显式指定时才钉死根；否则让后端自己探测并写 marker
  const explicit = String(process.env.DSH_AI_VIDEO_REVIEW_ROOT || '').trim()
  if (explicit) env.DSH_AI_VIDEO_REVIEW_ROOT = explicit
  return env
}"""
if old_block not in text:
    raise SystemExit("找不到 REVIEW_ROOT 定义块")
text = text.replace(old_block, new_block, 1)

# 3) serveReviewFile：按真实根判包含
old_serve = """async function serveReviewFile(req, res, url) {
  const runId = String(url.searchParams.get('runId') || '')
  const raw = String(url.searchParams.get('path') || '')
  const safeRun = runId.replace(/[^0-9A-Za-z_.-]/g, '')
  const root = join(REVIEW_ROOT, safeRun)
  let file = raw && isAbsolute(raw) ? normalize(raw) : normalize(join(root, raw))
  if (!file.startsWith(normalize(root))) return sendJson(res, 403, { ok: false, error: '路径越界' })"""
new_serve = """async function serveReviewFile(req, res, url) {
  const runId = String(url.searchParams.get('runId') || '')
  const raw = String(url.searchParams.get('path') || '')
  const safeRun = runId.replace(/[^0-9A-Za-z_.-]/g, '')
  const baseRoot = reviewRootDir()
  const root = join(baseRoot, safeRun)
  const file = raw && isAbsolute(raw) ? normalize(raw) : normalize(join(root, raw))
  // 允许的范围：本次 run 目录 或 整个审核根（绝对路径都落在这里）
  const inside = (parent) => {
    const rel = relative(normalize(parent), file)
    return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))
  }
  if (!inside(root) && !inside(baseRoot)) {
    return sendJson(res, 403, {
      ok: false,
      error: '路径越界',
      hint: `宿主只允许读 ${baseRoot} 以内的产物（当前请求 ${file}）`
    })
  }"""
if old_serve not in text:
    raise SystemExit("找不到 serveReviewFile 开头")
text = text.replace(old_serve, new_serve, 1)

HOST.write_text(text, encoding="utf-8")
print("宿主 /review-file 已跟随 marker，越界判定改为 relative()")
