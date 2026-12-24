"""ASR 服务状态提示：宿主 /asr/status、/asr/start + 工作流页顶部小徽标。"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 宿主路由 ──────────────────────────────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "/asr/status" in js:
    print("宿主已有 asr 路由")
else:
    routes = '''
    // ── 本地 ASR 服务状态 ─────────────────────────────────────────────────
    if (path === `${PREFIX}/asr/status` && method === 'GET') {
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import review_flow as rf',
        'ok = rf._asr_health()',
        'print(json.dumps({"ok": ok, "url": rf.ASR_URL}, ensure_ascii=False))'
      ].join('\\n')
      const result = await runPython(['-c', code], { timeoutMs: 20000 })
      let payload = { ok: false, url: 'http://127.0.0.1:7860' }
      try { payload = JSON.parse((result.out || '').trim().split('\\n').pop()) } catch { /* keep */ }
      return sendJson(res, 200, payload)
    }

    if (path === `${PREFIX}/asr/start` && method === 'POST') {
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import review_flow as rf',
        'ok, why = rf._ensure_asr_service()',
        'print(json.dumps({"ok": ok, "why": why}, ensure_ascii=False))'
      ].join('\\n')
      const result = await runPython(['-c', code], { timeoutMs: 90000 })
      let payload = { ok: false, why: '启动失败' }
      try { payload = JSON.parse((result.out || '').trim().split('\\n').pop()) } catch { /* keep */ }
      return sendJson(res, payload.ok ? 200 : 500, payload)
    }
'''
    anchor = "    // ── 音色克隆 ──────────────────────────────────────────────────────────"
    if anchor not in js:
        raise SystemExit("找不到音色克隆锚点")
    js = js.replace(anchor, routes + "\n" + anchor, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主已加 /asr/status 与 /asr/start")

# ── 面板徽标 ──────────────────────────────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "asrOk" in ui:
    print("面板已有 ASR 徽标")
else:
    ui = ui.replace(
        """  const [rendered, setRendered] = useState('')""",
        """  const [rendered, setRendered] = useState('')
  const [asrOk, setAsrOk] = useState(null)""",
        1,
    )
    ui = ui.replace(
        """  useEffect(() => { setPickedId(projectId || '') }, [projectId])""",
        """  useEffect(() => { setPickedId(projectId || '') }, [projectId])

  useEffect(() => {
    void api('/asr/status').then((payload) => setAsrOk(Boolean(payload.ok))).catch(() => setAsrOk(false))
  }, [])""",
        1,
    )
    # 徽标插在「素材 N 个」之前
    ui = ui.replace(
        """          <span className="thint">素材 {effectiveMaterials.length} 个</span>""",
        """          <span className="thint" style={{
            padding: '2px 8px', borderRadius: 999, fontSize: 11,
            border: `1px solid ${asrOk ? '#22c55e' : '#f59e0b'}`,
            color: asrOk ? '#22c55e' : '#f59e0b', cursor: asrOk ? 'default' : 'pointer'
          }} onClick={async () => {
            if (asrOk) return
            try {
              const result = await api('/asr/start', { method: 'POST' })
              setAsrOk(Boolean(result.ok))
              setMsg(result.ok ? 'ASR 服务已启动' : `ASR 启动失败：${result.why}`)
            } catch (error) {
              setMsg(String(error.message || error))
            }
          }}>
            ASR {asrOk === null ? '检测中' : asrOk ? '在线' : '离线 · 点此启动'}
          </span>
          <span className="thint">素材 {effectiveMaterials.length} 个</span>""",
        1,
    )
    MAIN.write_text(ui, encoding="utf-8")
    print("面板已加 ASR 徽标")

print("done")
