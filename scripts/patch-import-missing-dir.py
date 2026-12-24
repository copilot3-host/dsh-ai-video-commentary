"""修「导入失败：HTTP 500 · 缺少素材目录」。

根因：星图任务 flow 用 task.folder 当素材目录，任务里没解析出目录时 dir=''，
      直接 POST /scan → 宿主 scanMaterials 抛 Error → 路由兜底成 500。

改法：
  1) 宿主：/scan 空目录返回 400（不是 500）并给出可操作文案；支持 projectId 兜底取 sourceDir；
  2) 面板：startFlow 发现没有目录 → 弹「选择文件夹」让用户指定，选完写回任务再继续；
     取消则给明确提示，不再变成 500。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) 宿主：/scan 失败给 400 + 兜底 ──────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

old_scan = """    if (path === `${PREFIX}/scan` && method === 'POST') {
      const body = await readBody(req)
      return sendJson(res, 200, await scanMaterials(body))
    }"""
new_scan = """    if (path === `${PREFIX}/scan` && method === 'POST') {
      const body = await readBody(req)
      // 兜底：没传目录但给了项目 → 用项目的素材目录 / 已存素材的父目录
      let dir = String(body.dir || '').trim()
      if (!dir && body.projectId) {
        const project = await loadProject(slug(String(body.projectId))).catch(() => null)
        const config = project?.config || {}
        dir = String(config.sourceDir || '').trim()
        if (!dir) {
          const first = (project?.materials || [])[0]
          if (first?.path) dir = dirname(String(first.path))
        }
      }
      if (!dir) {
        return sendJson(res, 400, {
          ok: false,
          error: '缺少素材目录',
          hint: '这个任务里没有解析出原片目录，请先点「选择文件夹」指定一部剧的文件夹（里面放第1集.mp4 这样的文件）'
        })
      }
      try {
        return sendJson(res, 200, await scanMaterials({ ...body, dir }))
      } catch (error) {
        return sendJson(res, 400, { ok: false, error: String(error?.message ?? error), dir })
      }
    }"""
if old_scan not in js:
    raise SystemExit("找不到 /scan 路由")
js = js.replace(old_scan, new_scan, 1)
HOST.write_text(js, encoding="utf-8")
print("宿主：/scan 改 400 + 项目/素材父目录兜底")

# ── 2) 面板：没目录就弹选择文件夹 ─────────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

old_flow = """  const startFlow = async (task) => {
    const dir = task.folder || ''
    const selection = String(flows[task.id]?.select || '').trim()
    try {
      setFlow(task.id, { step: 'importing', message: '扫描原片目录…' })
      const scan = await api('/scan', { method: 'POST', body: JSON.stringify({ dir, recursive: true, limit: 80 }) })"""
new_flow = """  const startFlow = async (task) => {
    let dir = task.folder || ''
    const selection = String(flows[task.id]?.select || '').trim()
    try {
      if (!dir) {
        // 任务里没有原片目录 → 让用户直接选，别把 500 甩给他
        const picked = await chooseFolderDialog({
          title: '选择这部剧的原片文件夹',
          description: '里面放 第1集.mp4 / 第2集.mp4 这样的文件'
        })
        if (!picked) {
          setFlow(task.id, { step: '', message: '已取消：没有选择原片目录' })
          return
        }
        dir = picked
        setTasks((prev) => prev.map((item) => (item.id === task.id ? { ...item, folder: picked } : item)))
        try {
          await api('/tasks/save', { method: 'POST', body: JSON.stringify({ tasks: tasks.map((item) => (item.id === task.id ? { ...item, folder: picked } : item)) }) })
        } catch { /* 保存失败不影响本次导入 */ }
      }
      setFlow(task.id, { step: 'importing', message: '扫描原片目录…' })
      const scan = await api('/scan', { method: 'POST', body: JSON.stringify({ dir, recursive: true, limit: 80 }) })"""
if old_flow not in ui:
    raise SystemExit("找不到 startFlow 开头")
ui = ui.replace(old_flow, new_flow, 1)
MAIN.write_text(ui, encoding="utf-8")
print("面板：缺目录时改为弹「选择文件夹」")
