"""宿主：审核流按项目走（materials 由 project.json 解析），并支持 apply 回填。

- POST /api/ai-video/review  {projectId, styles?}  → 自动取项目素材
- POST /api/ai-video/review/:id/apply {style}      → 写 output/script_review.json + config
"""

from __future__ import annotations

import pathlib

HOST = pathlib.Path(__file__).resolve().parents[1] / 'dsh/index.js'
text = HOST.read_text(encoding="utf-8")

if "reviewProjectSpec" in text:
    print("已打过补丁，跳过")
    raise SystemExit(0)

helper = '''
// 审核流与项目绑定：素材、名字、风格都从 project.json 取，前端不需要再填视频/字幕
async function reviewProjectSpec(body) {
  const projectId = String(body.projectId || '').trim()
  if (!projectId) return { ...body }
  const project = await loadProject(projectId)
  const config = project.config || {}
  const styles = Array.isArray(body.styles) && body.styles.length
    ? body.styles
    : [config.copyStyle || config.writingStyle || ''].filter(Boolean)
  return {
    ...body,
    projectId,
    projectDir: projectDir(projectId),
    materials: (project.materials || []).map((item) => item.path).filter(Boolean),
    name: body.name || project.name,
    genre: body.genre || config.genre || '',
    wordCount: Number(body.wordCount || config.narrationWords || config.wordCount || 500),
    styles,
    style: '',
    technique: body.technique || config.writingStyle || '',
    vlm: body.vlm === undefined ? true : Boolean(body.vlm),
    useFacts: body.useFacts === undefined ? true : Boolean(body.useFacts),
    sceneThreshold: Number(body.sceneThreshold || 0.3)
  }
}

'''

anchor = "async function runReviewJson(action, spec, { timeoutMs = 180000 } = {}) {"
if anchor not in text:
    raise SystemExit("找不到 runReviewJson")
text = text.replace(anchor, helper + anchor, 1)

# start 路由改成走 reviewProjectSpec
old_start = """    if (path === `${PREFIX}/review` && method === 'POST') {
      const body = await readBody(req)
      const result = await runReviewJson('start', body, { timeoutMs: 60000 })
      return sendJson(res, result.ok === false ? 400 : 200, result)
    }"""
new_start = """    if (path === `${PREFIX}/review` && method === 'POST') {
      const body = await readBody(req)
      try {
        const spec = await reviewProjectSpec(body)
        if (!(spec.materials || []).length && !spec.video) {
          return sendJson(res, 400, { ok: false, error: '这个项目还没有素材：先去「素材」页扫描或添加文件' })
        }
        const result = await runReviewJson('start', spec, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 400 : 200, result)
      } catch (error) {
        return sendJson(res, 400, { ok: false, error: String(error?.message ?? error) })
      }
    }"""
if old_start not in text:
    raise SystemExit("找不到 start 路由")
text = text.replace(old_start, new_start, 1)

# 新增 apply 路由
old_verdict = """      if (verb === 'verdict' && method === 'POST') {"""
new_apply = """      if (verb === 'apply' && method === 'POST') {
        const body = await readBody(req)
        try {
          const state = await runReviewJson('state', { runId }, { timeoutMs: 60000 })
          const projectId = state?.state?.projectId || body.projectId || ''
          const spec = {
            runId,
            style: body.style || '',
            projectDir: projectId ? projectDir(projectId) : ''
          }
          const applied = await runReviewJson('apply', spec, { timeoutMs: 60000 })
          if (applied.ok === false) return sendJson(res, 400, applied)
          if (projectId) {
            const project = await loadProject(projectId)
            project.config = project.config || {}
            project.config.sourceMode = 'custom'
            project.config.customScript = (applied.title ? '' : '') + (applied.scriptReview ? '' : '')
            project.updatedAt = new Date().toISOString()
            await saveProject(projectId, project)
          }
          return sendJson(res, 200, { ...applied, projectId, next: 'render-from-review' })
        } catch (error) {
          return sendJson(res, 400, { ok: false, error: String(String(error?.message ?? error)) })
        }
      }
      if (verb === 'verdict' && method === 'POST') {"""
if old_verdict not in text:
    raise SystemExit("找不到 verdict 路由")
text = text.replace(old_verdict, new_apply, 1)

HOST.write_text(text, encoding="utf-8")
print("host 已支持项目级审核流 + apply")
