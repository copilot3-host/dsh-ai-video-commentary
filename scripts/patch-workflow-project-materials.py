"""工作流「未选素材」修复：素材从项目读，不再依赖 App 的临时选择；并加项目下拉。

原因：工作流卡片用的是 App 的 `materials`（当前扫描/选择结果），刷新后它是空的，
      而项目 project.json 里其实有 18 个素材 → 显示「未选素材」且按钮禁用。
改法：
  1) ReviewPage 自己拉 /projects/:id，用 project.materials 作为素材真源；
  2) 顶部加项目下拉（默认当前项目），切换即切工作流；
  3) 创建按钮的可用条件改为「有素材 或 配了素材目录」。
"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

if "pickedId" in ui:
    print("已改过，跳过")
    raise SystemExit(0)


def sub(old: str, new: str, label: str) -> None:
    global ui
    if old not in ui:
        print(f"MISS {label}")
        return
    ui = ui.replace(old, new, 1)
    print(f"patched {label}")


# 1) 状态：项目下拉 + 项目素材
sub(
    """  const [autoRender, setAutoRender] = useState(true)""",
    """  const [autoRender, setAutoRender] = useState(true)
  const [projects, setProjects] = useState([])
  const [pickedId, setPickedId] = useState(projectId || '')
  const [projectMaterials, setProjectMaterials] = useState([])
  const [projectConfig, setProjectConfig] = useState(null)""",
    "state",
)

# 2) 拉项目详情（素材真源）+ 项目列表
sub(
    """  useEffect(() => { void refreshList() }, [])""",
    """  useEffect(() => { setPickedId(projectId || '') }, [projectId])

  useEffect(() => {
    void api('/projects')
      .then((payload) => setProjects(payload.projects || []))
      .catch(() => setProjects([]))
  }, [])

  useEffect(() => {
    if (!pickedId) { setProjectMaterials([]); setProjectConfig(null); return }
    void api(`/projects/${encodeURIComponent(pickedId)}`)
      .then((payload) => {
        const project = payload.project || {}
        setProjectMaterials(project.materials || [])
        setProjectConfig(project.config || null)
      })
      .catch(() => { setProjectMaterials([]); setProjectConfig(null) })
  }, [pickedId])

  useEffect(() => { void refreshList() }, [])""",
    "load-project",
)

# 3) 列表过滤 / 状态轮询 / 创建 / 运行 全部改用 pickedId
ui = ui.replace("const mine = projectId ? rows.find((run) => run.projectId === projectId) : null",
                "const mine = pickedId ? rows.find((run) => run.projectId === pickedId) : null", 1)
ui = ui.replace("if (!mine && data && projectId && data.projectId && data.projectId !== projectId) setData(null)",
                "if (!mine && data && pickedId && data.projectId && data.projectId !== pickedId) setData(null)", 1)
ui = ui.replace("""  useEffect(() => {
    if (!projectId) return undefined
    let alive = true""",
                """  useEffect(() => {
    if (!pickedId) return undefined
    let alive = true""", 1)
ui = ui.replace("const status = await api(`/projects/${encodeURIComponent(projectId)}/status`)",
                "const status = await api(`/projects/${encodeURIComponent(pickedId)}/status`)", 1)
ui = ui.replace("  }, [projectId])\n\n  useEffect(() => {\n    const anyRunning", "  }, [pickedId])\n\n  useEffect(() => {\n    const anyRunning", 1)

# 4) 创建条件：素材来自项目
sub(
    """  const createRun = async () => {
    if (!projectId) { setMsg('先在上面的项目里选/建一个项目（素材页扫描）'); return }
    try {
      const payload = await api('/review', {
        method: 'POST',
        body: JSON.stringify({ ...form, projectId })
      })""",
    """  const effectiveMaterials = projectMaterials.length ? projectMaterials : (materials || [])

  const createRun = async () => {
    if (!pickedId) { setMsg('先选一个项目'); return }
    if (!effectiveMaterials.length) { setMsg('这个项目还没有素材：去「素材」页扫描目录或添加文件后再回来'); return }
    try {
      const payload = await api('/review', {
        method: 'POST',
        body: JSON.stringify({ ...form, projectId: pickedId })
      })""",
    "create-condition",
)

# 5) 顶部加项目下拉 + 素材计数
sub(
    """          <span className="thint">完成 {counts.withArtifact}/{counts.total}</span>""",
    """          <select value={pickedId} onChange={(event) => setPickedId(event.target.value)}
            style={{ maxWidth: 260, padding: '2px 6px', fontSize: 12 }}>
            <option value="">选择项目…</option>
            {projects.map((item) => (
              <option key={item.id} value={item.id}>{item.name || item.id}</option>
            ))}
          </select>
          <span className="thint">素材 {effectiveMaterials.length} 个</span>
          <span className="thint">完成 {counts.withArtifact}/{counts.total}</span>""",
    "header-select",
)

# 6) 新建卡片里的项目行也用 pickedId 的数据
sub(
    """            当前项目：<b>{projectName || '（未选）'}</b> · 素材 {materials?.length || 0} 个
            {(!materials || !materials.length) ? ' → 先去「素材」页扫描/添加文件' : '（第 1 步会逐集转录）'}""",
    """            当前项目：<b>{projects.find((item) => item.id === pickedId)?.name || projectName || '（未选）'}</b>
            {' · '}素材 {effectiveMaterials.length} 个
            {effectiveMaterials.length ? '（第 1 步会逐集转录）'
              : (projectConfig?.sourceDir ? ' · 运行时会扫描素材目录' : ' → 先去「素材」页扫描/添加文件')}""",
    "card-project-line",
)

sub(
    """            <button type="button" className="fbtn" onClick={createRun} disabled={!projectId || !(materials || []).length}>
              创建审核流
            </button>""",
    """            <button type="button" className="fbtn" onClick={createRun}
              disabled={!pickedId || (!effectiveMaterials.length && !projectConfig?.sourceDir)}>
              创建工作流
            </button>""",
    "create-button",
)

# 7) 「用这份开渲」的 disabled 也看 pickedId
ui = ui.replace("disabled={!projectId}\n                          onClick={async () => {", "disabled={!pickedId}\n                          onClick={async () => {", 1)

MAIN.write_text(ui, encoding="utf-8")
print("done")
