"""纯原片高光剪辑接线：宿主 /review/:id/highlight + 面板按钮。"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 宿主路由 ──────────────────────────────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "/highlight" in js:
    print("宿主已有 highlight 路由")
else:
    route = '''
    // ── 纯原片高光剪辑 ───────────────────────────────────────────────────
    if (path === `${PREFIX}/review-file` && method === 'GET') { /* 见下方统一处理 */ }
    if (path.endsWith('/highlight') && path.startsWith(`${PREFIX}/review/`) && method === 'POST') {
      const runId = path.slice(`${PREFIX}/review/`.length, -'/highlight'.length)
      const body = await readBody(req)
      const code = [
        'import json, sys, pathlib',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import review_flow as rf',
        'import highlight',
        'req = json.loads(sys.stdin.read())',
        'run_id = req["runId"]',
        'run = rf.run_dir(run_id, create=False)',
        'state = rf.load_state(run_id)',
        'story = json.loads((run / "03-assets.json").read_text(encoding="utf-8"))',
        'rows = highlight.plan(story, state["materials"], state.get("episodeOffsets") or [],',
        '                      target_seconds=float(req.get("target") or 60))',
        '(run / "06-highlight-plan.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")',
        'info = highlight.render(rows, run / "highlight", bgm=str(req.get("bgm") or ""),',
        '                        bgm_gain_db=float(req.get("bgmGainDb") if req.get("bgmGainDb") is not None else -26))',
        'print(json.dumps({"ok": True, **info, "plan": len(rows)}, ensure_ascii=False))'
      ].join('\\n')
      const specFile = join(DATA_ROOT, `.highlight-${Date.now()}.json`)
      await writeFile(specFile, JSON.stringify({ runId, ...body }), 'utf8')
      const result = await runPython(['-c', code, '<', specFile], { timeoutMs: 900000 })
      rm(specFile, { force: true }).catch(() => {})
      let payload = null
      try { payload = JSON.parse((result.out || '').trim().split('\\n').pop()) } catch { payload = null }
      if (!payload) {
        return sendJson(res, 500, { ok: false, error: String(result.err || '高光剪辑失败').slice(-600) })
      }
      return sendJson(res, 200, payload)
    }
'''
    anchor = "    // ── 本地 ASR 服务状态 ─────────────────────────────────────────────────"
    if anchor not in js:
        raise SystemExit("找不到 ASR 路由锚点")
    js = js.replace(anchor, route + "\n" + anchor, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主已加 /review/:id/highlight")

# ── 面板按钮 ──────────────────────────────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "纯原片高光" in ui:
    print("面板已有高光按钮")
else:
    old = """          <button type="button" className="fbtn primary" onClick={runAllStages} disabled={!data}>连续运行</button>"""
    new = """          <button type="button" className="fbtn primary" onClick={runAllStages} disabled={!data}>连续运行</button>
          <button type="button" className="fbtn ghost" disabled={!data} onClick={async () => {
            if (!data) return
            const seconds = Number(window.prompt('高光片目标时长（秒）', '60') || 60)
            setMsg(`纯原片高光：正在挑选精彩片段并渲染（约 1–3 分钟）…`)
            try {
              const result = await api(`/review/${encodeURIComponent(data.runId)}/highlight`, {
                method: 'POST',
                body: JSON.stringify({ target: seconds, bgm: config?.bgm || '' })
              })
              setMsg(`高光片完成：${result.seconds}s / ${result.plan} 段 → ${result.path}`)
            } catch (error) {
              setMsg(String(error.message || error))
            }
          }}>纯原片高光</button>"""
    if old not in ui:
        raise SystemExit("找不到连续运行按钮")
    ui = ui.replace(old, new, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板已加「纯原片高光」按钮")

print("done")
