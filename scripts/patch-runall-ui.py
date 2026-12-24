"""宿主加 run-all 路由；清理已被污染的项目 script_review.json；面板加「连续运行」。"""

from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) 清理已污染的项目脚本（把 @bXX 去掉） ───────────────────────────────
cleaned = []
data_root = pathlib.Path.home() / "Documents" / "DSH AI视频解说"
for path in list(data_root.glob("*/output/script_review.json")) + list(
    (ROOT / ".review-runs").glob("*/script_review.json")
):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        continue
    before = json.dumps(payload, ensure_ascii=False)
    if "@b" not in before:
        continue
    payload["title"] = re.sub(r"\s*@b\d+", "", str(payload.get("title") or "")).strip()
    payload["lines"] = [re.sub(r"\s*@b\d+", "", str(line)).strip() for line in payload.get("lines") or []]
    payload["lines"] = [line for line in payload["lines"] if line]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    cleaned.append(str(path))
print("清理了", len(cleaned), "个 script_review.json")
for item in cleaned[:5]:
    print("  ", item)

# ── 2) 宿主：通用 spawn + run-all 路由 ────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "spawnReviewAction" in js:
    print("宿主已有 spawnReviewAction，跳过")
else:
    helper = '''
function spawnReviewAction(action, spec, tag) {
  const specFile = join(DATA_ROOT, `.review-${tag || action}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(() => {
    const child = spawn(PYTHON, [REVIEW_SCRIPT, action, '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false, stdio: 'ignore'
    })
    child.unref()
    return { ok: true, action, pid: child.pid, spec: specFile }
  })
}

'''
    anchor = "async function serveReviewFile(req, res, url) {"
    if anchor not in js:
        raise SystemExit("找不到 serveReviewFile")
    js = js.replace(anchor, helper + anchor, 1)

    old_route = """      if (verb === 'verdict' && method === 'POST') {"""
    new_route = """      if (verb === 'run' && method === 'POST') {
        const body = await readBody(req)
        try {
          const state = await runReviewJson('state', { runId }, { timeoutMs: 60000 })
          const projectId = state?.state?.projectId || body.projectId || ''
          const spec = {
            runId, force: Boolean(body.force), autoApply: true,
            style: body.style || '',
            projectDir: projectId ? projectDir(projectId) : ''
          }
          return sendJson(res, 200, await spawnReviewAction('run-all', spec, 'runall'))
        } catch (error) {
          return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
        }
      }
      if (verb === 'verdict' && method === 'POST') {"""
    if old_route not in js:
        raise SystemExit("找不到 verdict 路由")
    js = js.replace(old_route, new_route, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主已加 /review/:id/run（run-all）")

# ── 3) 面板：连续运行按钮 + 跑完自动开渲 ──────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "runAllStages" in ui:
    print("面板已有连续运行，跳过")
else:
    ui = ui.replace(
        """  const [pipe, setPipe] = useState(null)""",
        """  const [pipe, setPipe] = useState(null)
  const [autoRender, setAutoRender] = useState(true)
  const [rendered, setRendered] = useState('')""",
        1,
    )

    # 连续运行函数（放在 runStage 之前）
    ui = ui.replace(
        """  const runStage = async () => {""",
        """  const runAllStages = async () => {
    if (!data) return
    setMsg('连续运行：1→6 依次执行，完成后自动落脚本')
    try {
      await api(`/review/${encodeURIComponent(data.runId)}/run`, {
        method: 'POST', body: JSON.stringify({ force: false, style: form.styles[0] || '' })
      })
      setRendered('')
      setTimeout(() => { void openRun(data.runId) }, 800)
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  const runStage = async () => {""",
        1,
    )

    # 全部完成 → 自动开渲（只触发一次）
    ui = ui.replace(
        """  const stage = (data?.stages || []).find((item) => item.key === stageKey) || (data?.stages || [])[0]""",
        """  const stage = (data?.stages || []).find((item) => item.key === stageKey) || (data?.stages || [])[0]

  useEffect(() => {
    if (!data || !autoRender || !onRender) return
    const stages = data.stages || []
    const allDone = stages.length > 0 && stages.every((item) => item.status === 'done')
    if (allDone && rendered !== data.runId) {
      setRendered(data.runId)
      setMsg('六步全部完成 → 自动开始渲染成片')
      onRender('render-from-review')
    }
  }, [data, autoRender, onRender, rendered])""",
        1,
    )

    # 顶部按钮
    ui = ui.replace(
        """          <button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>""",
        """          <label className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
            <input type="checkbox" checked={autoRender} onChange={(event) => setAutoRender(event.target.checked)} />
            跑完自动开渲
          </label>
          <button type="button" className="fbtn primary" onClick={runAllStages} disabled={!data}>连续运行</button>
          <button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>""",
        1,
    )
    MAIN.write_text(ui, encoding="utf-8")
    print("面板已加连续运行 + 自动开渲")

print("done")
